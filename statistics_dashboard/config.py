# -*- coding: utf-8 -*-
import os


def _flag(name: str, default: str = "1") -> bool:
    return os.getenv(name, default).strip().lower() not in ("0", "false", "no", "off", "")


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "").strip())
    except ValueError:
        return default


ENABLED = _flag("DASHBOARD_ENABLED")
CHAT_ID = _int("DASHBOARD_CHAT_ID", -1001582523652)   # فقط همین گروه
USE_STATS_COMMAND = _flag("DASHBOARD_USE_STATS")       # /stats بدون عدد → داشبورد
CACHE_TTL = _int("DASHBOARD_CACHE_TTL", 60)
STALE_LIMIT = 900            # ثانیه: اگر دیتابیس قطع بود، تا این مدت دیتای قبلی نشان داده می‌شود
FORCE_REFRESH_MIN_AGE = 10   # ثانیه: کلیک‌های پشت‌سرهم «بروزرسانی» دیتابیس را نکوبد
COMMAND_COOLDOWN = 10
PAGE_SIZE = 10
