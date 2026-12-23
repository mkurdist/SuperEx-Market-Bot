# -*- coding: utf-8 -*-
"""
خواندن داده از همان دیتابیسی که group_tools در آن می‌نویسد (Supabase یا SQLite).
فقط SELECT؛ هیچ نوشتن، حذف یا flush انجام نمی‌شود.
"""
import asyncio
import time
from dataclasses import dataclass
from datetime import date
from typing import Dict, List, Optional, Tuple

import requests

import group_tools as gt

from . import config

PAGE = 1000


@dataclass(frozen=True)
class Dataset:
    rows: Tuple[Tuple[int, date, int], ...]      # (user_id, day, cnt)
    users: Dict[int, Tuple[str, bool]]           # user_id -> (name, is_channel)
    fetched_at: float


class DataUnavailable(RuntimeError):
    pass


def _select_all(table: str, params: dict) -> List[dict]:
    """صفحه‌بندی کامل با ترتیب ثابت. خطا هرگز به‌صورت «داده‌ی ناقص» برنمی‌گردد."""
    out: List[dict] = []
    while True:
        resp = requests.get(
            f"{gt.SUPABASE_URL}/rest/v1/{table}",
            params={**params, "limit": str(PAGE), "offset": str(len(out))},
            headers=gt._supabase_headers(), timeout=(5, 15))
        if resp.status_code not in (200, 206):
            # متن پاسخ و آدرس عمداً در خطا نمی‌آیند تا چیز حساسی لاگ نشود
            raise DataUnavailable(f"{table}: HTTP {resp.status_code}")
        page = resp.json()
        if not page:
            return out
        out.extend(page)


def load_sync(chat_id: int) -> Dataset:
    if gt._use_supabase():
        counts = _select_all("msg_counts", {
            "chat_id": f"eq.{chat_id}", "select": "user_id,day,cnt", "order": "day.asc,user_id.asc"})
        people = _select_all("group_users", {
            "chat_id": f"eq.{chat_id}", "select": "user_id,name,is_channel", "order": "user_id.asc"})
        raw_rows = [(r["user_id"], r["day"], r["cnt"]) for r in counts]
        raw_users = [(r["user_id"], r.get("name"), r.get("is_channel")) for r in people]
    else:
        with gt._db_lock:
            conn = gt._get_conn()
            raw_rows = conn.execute(
                "SELECT user_id, day, cnt FROM msg_counts WHERE chat_id = ?", (chat_id,)).fetchall()
            raw_users = conn.execute(
                "SELECT user_id, name, is_channel FROM users WHERE chat_id = ?", (chat_id,)).fetchall()

    rows = tuple((int(u), date.fromisoformat(str(d)[:10]), int(c)) for u, d, c in raw_rows)
    users = {int(u): (n or "", bool(ch)) for u, n, ch in raw_users}
    return Dataset(rows, users, time.time())


class DatasetCache:
    """کش کوتاه‌مدت؛ درخواست‌های هم‌زمان فقط یک بار دیتابیس را می‌خوانند."""

    def __init__(self, loader=load_sync):
        self._loader = loader
        self._data: Optional[Dataset] = None
        self._lock = asyncio.Lock()

    async def get(self, chat_id: int, force: bool = False) -> Tuple[Dataset, bool]:
        """(داده، stale). stale=True یعنی دیتابیس در دسترس نبود و داده‌ی قبلی برگشت."""
        async with self._lock:
            max_age = config.FORCE_REFRESH_MIN_AGE if force else config.CACHE_TTL
            if self._data and time.time() - self._data.fetched_at < max_age:
                return self._data, False
            try:
                self._data = await asyncio.to_thread(self._loader, chat_id)
                return self._data, False
            except Exception as e:
                if self._data and time.time() - self._data.fetched_at < config.STALE_LIMIT:
                    return self._data, True
                raise DataUnavailable(type(e).__name__) from None
