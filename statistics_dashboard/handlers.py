# -*- coding: utf-8 -*-
"""دستورها، دکمه‌ها و ارسال تصویر. دسترسی مطابق /stats فعلی: فقط ادمین‌های گروه."""
import asyncio
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

from aiogram import Bot, F, Router, types
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.filters.callback_data import CallbackData
from aiogram.types import BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto

import group_tools as gt

from . import analytics, config, render, test_group
from .data import DataUnavailable, DatasetCache
from .text import fa

logger = logging.getLogger("statistics_dashboard")
dashboard_router = Router(name="statistics_dashboard")

cache = DatasetCache()
_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="dashboard-render")
_images: dict = {}            # کلید -> PNG (کوچک؛ فقط برای کلیک‌های تکراری)
_IMAGE_LIMIT = 8
_busy: set = set()            # (chat_id, message_id) هایی که همین الان در حال رندرند
_last_command: dict = {}      # chat_id -> زمان آخرین دستور (هر گروه جدا)
_photo: dict = {"at": 0.0, "bytes": None}

ERROR_TEXT = "⚠️ آمار در حال حاضر در دسترس نیست. کمی بعد دوباره تلاش کنید."


class DashboardCallback(CallbackData, prefix="gsd"):
    a: str      # s=show, f=refresh, n=noop
    v: str      # m=main, x=details
    r: str      # d / w / m / a
    p: int
    o: int      # صاحب داشبورد (۰ = ادمین ناشناس؛ هر ادمینی می‌تواند)


def keyboard(view: str, rng: str, page: int, pages: int, owner: int) -> InlineKeyboardMarkup:
    def btn(text, a="s", v=view, r=rng, p=page):
        return InlineKeyboardButton(text=text, callback_data=DashboardCallback(a=a, v=v, r=r, p=p, o=owner).pack())

    labels = {"d": "امروز", "w": "۷ روز", "m": "۳۰ روز", "a": "کل آمار"}
    rows = [[btn(("✅ " if key == rng else "") + label, r=key, p=0) for key, label in labels.items()]]
    if view == "m" and pages > 1:
        nav = []
        if page + 1 < pages:
            nav.append(btn("⬅️ بعدی", p=page + 1))
        nav.append(btn(f"صفحه {fa(page + 1)} از {fa(pages)}", a="n"))
        if page > 0:
            nav.append(btn("قبلی ➡️", p=page - 1))
        rows.append(nav)
    other = btn("📊 جزئیات بیشتر", v="x", p=0) if view == "m" else btn("🔙 داشبورد اصلی", v="m", p=0)
    rows.append([btn("🔄 بروزرسانی", a="f"), other])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _group_photo(bot: Bot) -> Optional[bytes]:
    """عکس خود گروه برای سربرگ (هر ساعت یک بار). نبودنش مشکلی ایجاد نمی‌کند."""
    if time.time() - _photo["at"] < 3600:
        return _photo["bytes"]
    _photo["at"] = time.time()
    try:
        chat = await bot.get_chat(config.CHAT_ID)
        if chat.photo:
            buf = await bot.download(chat.photo.big_file_id, timeout=10)
            _photo["bytes"] = buf.read()
    except Exception as e:
        logger.info(f"[dashboard] group photo unavailable: {type(e).__name__}")
    return _photo["bytes"]


async def build(bot: Bot, view: str, rng: str, page: int, force: bool = False):
    """(png, page, pages)"""
    data, stale = await cache.get(config.CHAT_ID, force=force)
    today = gt._now_tehran().date()
    report = analytics.build_report(data.rows, data.users, today, rng)
    pages = analytics.page_count(report, config.PAGE_SIZE)
    page = min(max(page, 0), pages - 1)
    key = (view, rng, page, data.fetched_at, today, stale)
    png = _images.get(key)
    if png is None:
        photo = await _group_photo(bot)
        loop = asyncio.get_running_loop()
        if view == "x":
            png = await loop.run_in_executor(
                _executor, render.render_details, report, data.fetched_at, stale, photo)
        else:
            png = await loop.run_in_executor(
                _executor, render.render_main, report, page, config.PAGE_SIZE, data.fetched_at, stale, photo)
        _images[key] = png
        while len(_images) > _IMAGE_LIMIT:
            _images.pop(next(iter(_images)))
    return png, page, pages


async def _is_allowed(bot: Bot, user: Optional[types.User], sender_chat=None) -> bool:
    if sender_chat is not None and sender_chat.id == config.CHAT_ID:   # ادمین ناشناس
        return True
    return user is not None and await gt._is_group_admin(bot, config.CHAT_ID, user.id)


def _enabled(_) -> bool:
    return config.ENABLED


def _stats_taken(_) -> bool:
    return config.ENABLED and config.USE_STATS_COMMAND


def _dashboard_chat(message: types.Message) -> bool:
    """گروه اصلی، یا گروه تست وقتی خود ادمین تست دستور داده."""
    return message.chat.id == config.CHAT_ID or test_group.is_tester(
        message.chat.id, message.from_user, message.sender_chat)


@dashboard_router.message(_dashboard_chat, _enabled, Command("dashboard"))
@dashboard_router.message(_dashboard_chat, _enabled, F.text.regexp(r"^داشبورد(\s+آمار)?\s*$"))
@dashboard_router.message(_dashboard_chat, _stats_taken, Command("stats"))
@dashboard_router.message(_dashboard_chat, _stats_taken, F.text.regexp(r"^(آمار|امار)\s*(\d+)?\s*$"))
async def on_dashboard_command(message: types.Message):
    chat_id = message.chat.id
    if chat_id == config.CHAT_ID and not await _is_allowed(message.bot, message.from_user, message.sender_chat):
        return                                   # مثل /stats فعلی: بی‌صدا
    if time.time() - _last_command.get(chat_id, 0.0) < config.COMMAND_COOLDOWN:
        return
    _last_command[chat_id] = time.time()
    owner = 0 if message.sender_chat is not None else message.from_user.id
    try:
        number = re.search(r"\d+", message.text)
        days = int(number.group()) if number else 7
        rng = "d" if days <= 1 else "w" if days <= 7 else "m" if days <= 30 else "a"
        png, page, pages = await build(message.bot, "m", rng, 0)
        await message.answer_photo(
            BufferedInputFile(png, filename="group-dashboard.png"),
            reply_markup=keyboard("m", rng, page, pages, owner))
    except DataUnavailable as e:
        logger.warning(f"[dashboard] database unavailable: {e}")
        await message.answer(ERROR_TEXT)
    except Exception as e:
        logger.error(f"[dashboard] failed to send: {type(e).__name__}", exc_info=True)
        _last_command.pop(chat_id, None)
        try:
            await message.answer(ERROR_TEXT)
        except Exception:
            pass


async def _answer(query: types.CallbackQuery, text: str = None, alert: bool = False):
    try:
        await query.answer(text, show_alert=alert)
    except TelegramBadRequest:
        pass                                     # کلیک قدیمی/منقضی


@dashboard_router.callback_query(DashboardCallback.filter())
async def on_dashboard_button(query: types.CallbackQuery, callback_data: DashboardCallback):
    cb = callback_data
    msg = query.message
    if (not config.ENABLED or msg is None
            or not (msg.chat.id == config.CHAT_ID or test_group.is_test_chat(msg.chat.id))
            or not isinstance(msg, types.Message)
            or cb.a not in ("s", "f", "n") or cb.v not in ("m", "x") or cb.r not in analytics.RANGES):
        await _answer(query, "این دکمه دیگر معتبر نیست؛ دوباره /dashboard بفرستید.", True)
        return
    if cb.o and query.from_user.id != cb.o:
        await _answer(query, "این داشبورد برای شما نیست؛ خودتان /dashboard بفرستید.", True)
        return
    if test_group.is_test_chat(msg.chat.id):
        allowed = test_group.is_tester(msg.chat.id, query.from_user)
    else:
        allowed = await _is_allowed(query.bot, query.from_user)
    if not allowed:
        await _answer(query, "آمار گروه فقط برای مدیران است.", True)
        return
    if cb.a == "n":
        await _answer(query)
        return
    busy_key = (msg.chat.id, msg.message_id)
    if busy_key in _busy:
        await _answer(query, "در حال ساخت تصویر…")
        return
    _busy.add(busy_key)
    try:
        await _answer(query, "⏳ در حال آماده‌سازی…")
        png, page, pages = await build(query.bot, cb.v, cb.r, cb.p, force=cb.a == "f")
        await msg.edit_media(
            InputMediaPhoto(media=BufferedInputFile(png, filename="group-dashboard.png")),
            reply_markup=keyboard(cb.v, cb.r, page, pages, cb.o))
    except DataUnavailable as e:
        logger.warning(f"[dashboard] database unavailable: {e}")
        await msg.answer(ERROR_TEXT)
    except TelegramBadRequest as e:
        if "not modified" not in str(e):
            logger.warning(f"[dashboard] edit failed: {e}")
    except Exception as e:
        logger.error(f"[dashboard] callback failed: {type(e).__name__}", exc_info=True)
    finally:
        _busy.discard(busy_key)


# بعد از هندلرهای داشبورد بررسی می‌شود (گزارش متنی در گروه تست)
dashboard_router.include_router(test_group.test_router)
