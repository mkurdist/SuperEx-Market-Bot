"""FxTwitter -> Supabase (seen_tweets) -> Telegram. One Render instance; no Apify.

Every TWEETS_POLL_SECONDS (default 30 min) the latest tweets of TWEETS_HANDLE are
read from the public FxTwitter API v2, new ones are claimed in the existing
`seen_tweets` table and sent to Telegram.
"""
import asyncio
import json
import logging
import os
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit

import aiohttp
from aiohttp import web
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
