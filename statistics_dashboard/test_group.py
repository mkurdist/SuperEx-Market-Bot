# -*- coding: utf-8 -*-
"""
گروه تست (ایزوله): فقط TEST_ADMIN_ID در گروه TEST_GROUP_ID آمار «گروه اصلی» را می‌بیند.
اگر هر کدام از دو متغیر خالی یا نامعتبر باشد، این بخش کاملاً خاموش است.
"""
import logging
from typing import Optional

from aiogram import F, Router, types
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command

import group_tools as gt
import premium_emoji as pe

from . import config

logger = logging.getLogger("statistics_dashboard")

GROUP_ID = config._int("TEST_GROUP_ID", 0)      # آیدی گروه منفی است
ADMIN_ID = config._int("TEST_ADMIN_ID", 0)      # آیدی عددی اکانت شما


def enabled() -> bool:
    return GROUP_ID < 0 and ADMIN_ID > 0 and GROUP_ID != config.CHAT_ID


def is_test_chat(chat_id: int) -> bool:
    return enabled() and chat_id == GROUP_ID


def is_tester(chat_id: int, user: Optional[types.User], sender_chat=None) -> bool:
    # ادمین ناشناس (sender_chat) قابل تشخیص نیست، پس دسترسی ندارد
    return is_test_chat(chat_id) and sender_chat is None and user is not None and user.id == ADMIN_ID


def allow_group_features() -> None:
    """اگر GROUP_IDS محدود شده، گروه تست هم اضافه شود تا شمارش و عضویت اجباری در آن کار کند."""
    if enabled() and gt.ALLOWED_GROUP_IDS:
        gt.ALLOWED_GROUP_IDS.add(GROUP_ID)


allow_group_features()
if not enabled() and (config.os.getenv("TEST_GROUP_ID") or config.os.getenv("TEST_ADMIN_ID")):
    logger.warning("[test_group] خاموش است: TEST_GROUP_ID (عدد منفی) و TEST_ADMIN_ID (عدد مثبت) را درست تنظیم کنید")

test_router = Router(name="statistics_test_group")


def _from_tester(message: types.Message) -> bool:
    return is_tester(message.chat.id, message.from_user, message.sender_chat)


@test_router.message(_from_tester, Command("stats"))
@test_router.message(_from_tester, F.text.regexp(r"^(آمار|امار)(\s*متنی)?\s*(\d+)?$"))
async def on_test_text_stats(message: types.Message):
    """همان گزارش متنی، ولی از داده‌ی گروه اصلی."""
    parts = message.text.replace("متنی", " ").replace("آمار", "آمار ").replace("امار", "امار ").split()
    days = int(parts[1]) if len(parts) > 1 and parts[1].isdecimal() else gt.STATS_WINDOW_DAYS
    days = min(max(days, 1), 400)
    # عمداً از _deliver_stats استفاده نمی‌شود: رد شدن ایموجی در گروه تست نباید روی گروه اصلی اثر بگذارد
    for premium in ([True, False] if pe.active() else [False]):
        text = await gt.build_stats_for_chat(config.CHAT_ID, days, premium=premium)
        if not text:
            return
        try:
            await message.answer(text, parse_mode="HTML", disable_web_page_preview=True)
            return
        except TelegramBadRequest:
            if not premium:
                raise
