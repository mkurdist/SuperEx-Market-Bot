"""FxTwitter -> Supabase (seen_tweets) -> Telegram. One Render instance; no Apify.

Every TWEETS_POLL_SECONDS (default 30 min) the latest tweets of TWEETS_HANDLE are
read from the public FxTwitter API v2, new ones are claimed in the existing
`seen_tweets` table and sent to Telegram.
"""
import asyncio
import json
import logging
import os
import random
import re
import time
from datetime import datetime, timezone
from urllib.parse import quote, urlsplit

import aiohttp
from aiohttp import web
try:  # optional: only needed for socks4/socks5 proxies
    from aiohttp_socks import ProxyConnector
except ImportError:  # pragma: no cover
    ProxyConnector = None
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter

log = logging.getLogger(__name__)

HANDLE = os.getenv('TWEETS_HANDLE', 'SuperExPersian').strip().lstrip('@')
_ALLOWED = {HANDLE.lower()}
API_URL = 'https://api.fxtwitter.com/2/profile/{}/statuses'
USER_AGENT = os.getenv('TWEETS_USER_AGENT', '').strip() or (
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
    '(KHTML, like Gecko) Chrome/124.0 Safari/537.36')
FAIL_ALERT_AFTER = 3          # consecutive failed polls before alerting the admin
ALERT_REPEAT_SECONDS = 10800  # repeat the alert at most every 3 hours


def _env_int(name, default, lo, hi):
    try:
        value = int(os.getenv(name, '').strip() or default)
    except ValueError:
        value = default
    return max(lo, min(hi, value))


def _env_bool(name, default):
    raw = os.getenv(name, '').strip().lower()
    if not raw:
        return default
    return raw in ('1', 'true', 'yes', 'on')


def _mask(text):
    """Hide proxy credentials (user:pass@) in anything we log or send."""
    return re.sub(r'//[^/@\s]+@', '//***@', str(text))


def _normalize_proxy(item):
    """Accepts URL form, user:pass@host:port, host:port and host:port:user:pass."""
    if '://' in item:
        return item
    if '@' in item:
        return 'http://' + item
    parts = item.split(':')
    if len(parts) == 2:
        return 'http://' + item
    if len(parts) == 4:
        host, port, user, password = parts
        return f'http://{quote(user, safe="")}:{quote(password, safe="")}@{host}:{port}'
    return None


def _load_proxies():
    """Reads TWEETS_PROXY, TWEETS_PROXY_LIST and TWEETS_PROXY_1 ... TWEETS_PROXY_20."""
    raw = [os.getenv('TWEETS_PROXY', ''), os.getenv('TWEETS_PROXY_LIST', '')]
    raw += [os.getenv(f'TWEETS_PROXY_{i}', '') for i in range(1, 21)]
    proxies = []
    for item in re.split(r'[\s,;]+', ' '.join(filter(None, raw))):
        if not item:
            continue
        proxy = _normalize_proxy(item)
        if proxy is None:
            log.warning('Unrecognised proxy format, skipped: %s', _mask(item)[:60])
            continue
        if proxy.lower().startswith(('socks4', 'socks5')) and ProxyConnector is None:
            log.warning('SOCKS proxy skipped (pip install aiohttp-socks): %s', _mask(proxy))
            continue
        if proxy not in proxies:
            proxies.append(proxy)
    return proxies


def first_photo(row):
    media = row.get('media')
    if not isinstance(media, dict):
        return None
    photos = media.get('photos')
    if not isinstance(photos, list):
        return None
    for entry in photos:
        if not isinstance(entry, dict):
            continue
        url = entry.get('url')
        if isinstance(url, str):
            parsed = urlsplit(url)
            if (parsed.scheme == 'https' and parsed.hostname == 'pbs.twimg.com'
                    and not parsed.username and not parsed.password):
                # "orig" can exceed Telegram's 5 MB limit for URL photos.
                return url.replace('name=orig', 'name=large')
    return None


def utf16_length(text):
    return len(text.encode('utf-16-le')) // 2


def truncate_utf16(text, limit):
    return text.encode('utf-16-le')[:limit * 2].decode('utf-16-le', errors='ignore')


def parse_item(row, skip_quotes=False):
    """Return a tweet dict, None for rows that must be ignored, or raise ValueError."""
    if not isinstance(row, dict):
        raise ValueError('Row is not an object')
    if row.get('type') != 'status':
        return None
    author = row.get('author')
    if not isinstance(author, dict) or not isinstance(author.get('screen_name'), str):
        raise ValueError('Missing author.screen_name')
    username = author['screen_name']
    if username.lower() not in _ALLOWED:
        return None
    # Reposts and replies are not relayed (same as the old Apify filter).
    if row.get('reposted_by') or row.get('replying_to'):
        return None
    if skip_quotes and row.get('quote'):
        return None
    tweet_id, text, stamp = row.get('id'), row.get('text'), row.get('created_timestamp')
    if (not isinstance(tweet_id, str) or not tweet_id.isdigit() or not isinstance(text, str)
            or type(stamp) is not int):
        raise ValueError('Invalid tweet id, text, or timestamp')
    return {'id': tweet_id, 'text': text, 'username': username,
            'time': datetime.fromtimestamp(stamp, timezone.utc), 'photo': first_photo(row),
            'url': f'https://x.com/{username}/status/{tweet_id}'}


def message_for(item, max_units=3900):
    suffix = '\n\n' + item['url']
    prefix = 'تویت جدید پیج فارسی\n\n'
    text = item['text'].strip()
    limit = max_units - utf16_length(prefix) - utf16_length(suffix)
    if utf16_length(text) > limit:
        text = truncate_utf16(text, limit - 1) + '…'
    return prefix + text + suffix


class TweetsFeature:
    def __init__(self, bot, session):
        self.bot, self.http = bot, session
        self.url = os.getenv('SUPABASE_URL', '').strip().rstrip('/')
        self.key = os.getenv('SUPABASE_KEY', '').strip()
        self.chat = int(os.environ['TWEETS_CHAT_ID'])
        self.admin = int(os.environ['ADMIN_CHAT_ID'])
        if not (self.url and self.key):
            raise ValueError('Missing tweet configuration')
        self.headers = {'apikey': self.key, 'Authorization': 'Bearer ' + self.key}
        self.interval = _env_int('TWEETS_POLL_SECONDS', 1800, 300, 86400)
        self.count = _env_int('TWEETS_COUNT', 5, 1, 100)
        self.max_age = _env_int('TWEETS_MAX_AGE_HOURS', 72, 1, 24 * 30)
        self.skip_quotes = _env_bool('TWEETS_SKIP_QUOTES', False)
        self.proxies = _load_proxies()
        self.good_proxy = None  # last proxy that worked; tried first next time
        self.task = None
        self.failures = 0
        self.last_alert = None
        self.alerted = False

    # ---------- Supabase ----------
    async def db(self, path, method='GET', **kwargs):
        headers = dict(self.headers)
        headers.update(kwargs.pop('headers', {}))
        timeout = aiohttp.ClientTimeout(total=12)
        async with self.http.request(method, self.url + '/rest/v1/' + path,
                                     headers=headers, timeout=timeout, **kwargs) as r:
            body = await r.text()
            if r.status >= 300:
                raise RuntimeError(f'Supabase HTTP {r.status}')
            return await r.json(content_type=None) if body else None

    # ---------- Telegram ----------
    async def alert(self, message):
        try:
            await self.bot.send_message(self.admin, message, parse_mode=None)
            return True
        except Exception:
            log.exception('Failed to send admin alert')
            return False

    async def send_tweet(self, tweet):
        photo = tweet.get('photo')
        if photo:
            try:
                # Telegram fetches the image URL; Render does not download it.
                await self.bot.send_photo(self.chat, photo=photo,
                                          caption=message_for(tweet, max_units=1000),
                                          parse_mode=None)
                return
            except TelegramBadRequest:
                # Explicit rejection: safe to fall back to a text message.
                log.warning('Photo rejected for tweet %s; sending text', tweet['id'])
        await self.bot.send_message(self.chat, message_for(tweet), parse_mode=None)

    # ---------- FxTwitter ----------
    async def _request(self, url, params, headers, timeout, proxy):
        if proxy and proxy.lower().startswith(('socks4', 'socks5')):
            connector = ProxyConnector.from_url(proxy)
            async with aiohttp.ClientSession(connector=connector) as session:
                async with session.get(url, params=params, headers=headers, timeout=timeout) as r:
                    return r.status, await r.text()
        async with self.http.get(url, params=params, headers=headers,
                                 timeout=timeout, proxy=proxy) as r:
            return r.status, await r.text()

    async def fetch(self):
        headers = {'User-Agent': USER_AGENT, 'Accept': 'application/json'}
        url = API_URL.format(HANDLE)
        # A small "count" (5) is what works reliably on FxTwitter.
        params = {'count': str(self.count)}
        if self.proxies:
            # Last working proxy first, then the others in random order (max 5 tries).
            others = [p for p in self.proxies if p != self.good_proxy]
            random.shuffle(others)
            plan = ([self.good_proxy] if self.good_proxy in self.proxies else []) + others
            plan = plan[:5]
            timeout = aiohttp.ClientTimeout(total=20)
        else:
            plan = [None] * 3
            timeout = aiohttp.ClientTimeout(total=25)
        last = None
        for attempt, proxy in enumerate(plan):
            if attempt and not self.proxies:
                await asyncio.sleep(5 * attempt)
            try:
                status, body = await self._request(url, params, headers, timeout, proxy)
                if status != 200:
                    last = RuntimeError(f'FxTwitter HTTP {status}: {body[:150]!r}')
                    log.warning('FxTwitter attempt %d failed: %s', attempt + 1, last)
                    continue
                data = json.loads(body)
                if (not isinstance(data, dict) or data.get('code') != 200
                        or not isinstance(data.get('results'), list)):
                    raise ValueError(f'Unexpected FxTwitter response: {body[:150]!r}')
                if proxy:
                    self.good_proxy = proxy
                    log.info('FxTwitter fetched via proxy #%d of %d', self.proxies.index(proxy) + 1, len(self.proxies))
                return data['results']
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                last = RuntimeError(_mask(f'{type(exc).__name__}: {exc}'))
                log.warning('FxTwitter attempt %d failed: %s', attempt + 1, last)
        self.good_proxy = None
        raise last

    async def poll(self):
        rows = await self.fetch()
        # The account always has tweets, so an empty list means something is wrong.
        if not rows:
            raise RuntimeError('FxTwitter returned no tweets')
        cutoff = time.time() - self.max_age * 3600
        tweets, bad = [], 0
        for row in rows:
            try:
                tweet = parse_item(row, self.skip_quotes)
            except ValueError:
                bad += 1
                continue
            if tweet and tweet['time'].timestamp() >= cutoff:
                tweets.append(tweet)
        if bad == len(rows):
            raise RuntimeError('FxTwitter rows could not be parsed')
        tweets.sort(key=lambda t: (t['time'], int(t['id'])))
        sent = 0
        for tweet in tweets:
            claimed = await self.db('seen_tweets?on_conflict=tweet_id', 'POST',
                json={'tweet_id': tweet['id']},
                headers={'Prefer': 'resolution=ignore-duplicates,return=representation'})
            if not claimed:
                continue
            try:
                await self.send_tweet(tweet)
                sent += 1
            except (TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter) as exc:
                # Explicit Telegram rejection: no message was accepted; release claim.
                await self.db('seen_tweets', 'DELETE', params={'tweet_id': 'eq.' + tweet['id']},
                              headers={'Prefer': 'return=minimal'})
                await self.alert('⚠️ ارسال توییت رد شد؛ در اجرای بعدی دوباره تلاش می‌شود. ID: ' + tweet['id'])
                log.warning('Telegram rejected tweet %s: %s', tweet['id'], type(exc).__name__)
            except Exception:
                # Unknown result (including timeout): keep claim to avoid duplicates.
                log.exception('Telegram result uncertain for tweet %s', tweet['id'])
                await self.alert('⚠️ نتیجه ارسال این توییت نامشخص است؛ برای جلوگیری از تکرار، خودکار دوباره ارسال نمی‌شود. ID: ' + tweet['id'])
        log.info('Tweets poll OK: %d rows, %d recent, %d sent', len(rows), len(tweets), sent)

    # ---------- health / alerts ----------
    async def on_success(self):
        if self.alerted:
            await self.alert('✅ دریافت تویت‌ها دوباره به حالت عادی برگشت.')
        self.failures, self.alerted, self.last_alert = 0, False, None

    async def on_failure(self, exc):
        self.failures += 1
        now = time.time()
        if self.failures >= FAIL_ALERT_AFTER and (
                self.last_alert is None or now - self.last_alert >= ALERT_REPEAT_SECONDS):
            sent = await self.alert(
                f'⚠️ دریافت تویت‌های {HANDLE} {self.failures} بار پشت‌سر‌هم ناموفق بود.\n'
                f'{type(exc).__name__}: {str(exc)[:200]}')
            if sent:
                self.last_alert, self.alerted = now, True

    async def run(self):
        log.info('Tweets feature started: @%s every %ds (FxTwitter, %d proxies)', HANDLE, self.interval, len(self.proxies))
        await asyncio.sleep(20)
        while True:
            try:
                await self.poll()
                await self.on_success()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.exception('Tweets poll failed')
                await self.on_failure(exc)
            await asyncio.sleep(self.interval)

    async def legacy_webhook(self, request):
        # Old Apify schedule may still call this; answer 200 so it does not keep retrying.
        return web.Response(status=200, text='Apify is no longer used')

    async def start(self, app):
        self.task = asyncio.create_task(self.run())

    async def stop(self, app):
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass


def setup_tweets_feature(app, bot, session):
    feature = TweetsFeature(bot, session)
    app.router.add_post('/apify-webhook', feature.legacy_webhook)
    app.on_startup.append(feature.start)
    app.on_cleanup.append(feature.stop)
