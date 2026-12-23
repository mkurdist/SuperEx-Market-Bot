# -*- coding: utf-8 -*-
"""
محاسبات آماری (توابع خالص؛ بدون شبکه و بدون تلگرام).

تعریف‌ها:
  * «روز» همان روز تهران است که group_tools در ستون day ثبت می‌کند.
  * مجموع پیام = همه‌ی پیام‌های ثبت‌شده (کاربران + کانال/ادمین ناشناس)، مثل /stats متنی.
  * اعضای فعال/رتبه‌بندی = فقط کاربران واقعی (is_channel = false).
  * میانگین روزانه = مجموع ÷ روزهای بازه که داده‌برداری در آن‌ها فعال بوده (امروز هم شمرده می‌شود).
  * درصد تغییر = n روز «کامل» اخیر (تا دیروز) نسبت به n روز قبل از آن.
  * شلوغ‌ترین/خلوت‌ترین روز فقط از روزهای کامل انتخاب می‌شوند (امروز ناتمام است).
"""
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import median
from typing import Dict, List, Optional, Tuple

RANGES = {"d": 1, "w": 7, "m": 30, "a": None}


@dataclass(frozen=True)
class Member:
    rank: int
    user_id: int
    name: str
    messages: int
    share: float        # سهم از کل پیام‌های بازه (۰ تا ۱)


@dataclass(frozen=True)
class Report:
    key: str
    today: date
    start: Optional[date]              # اولین روزِ دارای پوشش در بازه
    data_since: Optional[date]
    days: int
    total: int
    channel_messages: int
    active: int
    registered: int
    inactive: int
    avg_daily: float
    avg_per_active: float
    median_per_active: float
    top10_share: float
    today_total: int
    yesterday_total: Optional[int]
    last7_total: int
    last30_total: int
    all_total: int
    series: List[Tuple[date, int]]     # سری نمودار (برای «امروز»: ۷ روز اخیر)
    busiest: Optional[Tuple[date, int]]
    quietest: Optional[Tuple[date, int]]
    weekday_avg: Dict[int, float]      # date.weekday() -> میانگین
    ranking: List[Member]
    delta_total: Optional[float]
    delta_active: Optional[float]
    delta_avg: Optional[float]
    status: Optional[Tuple[str, float]]   # (up|flat|down, درصد)


def _pct(new: float, old: float) -> Optional[float]:
    return None if not old else (new - old) * 100.0 / old


def build_report(rows, users, today: date, key: str = "w") -> Report:
    n = RANGES[key]
    rows = [r for r in rows if r[1] <= today and r[2] > 0]
    daily: Dict[date, int] = {}
    for _, d, c in rows:
        daily[d] = daily.get(d, 0) + c
    first = min(daily) if daily else None

    def is_channel(uid: int) -> bool:
        return users.get(uid, ("", False))[1] or uid < 0

    def days_between(a: date, b: date) -> List[date]:
        return [a + timedelta(i) for i in range((b - a).days + 1)] if a <= b else []

    def total_between(a: date, b: date) -> int:
        return sum(daily.get(d, 0) for d in days_between(a, b))

    def people_between(a: date, b: date) -> int:
        return len({u for u, d, _ in rows if a <= d <= b and not is_channel(u)})

    start = None
    if first:
        start = first if n is None else max(first, today - timedelta(n - 1))
    in_range = days_between(start, today) if start else []

    per_user: Dict[int, int] = {}
    total = channel_messages = 0
    for u, d, c in rows:
        if start and d >= start:
            total += c
            if is_channel(u):
                channel_messages += c
            else:
                per_user[u] = per_user.get(u, 0) + c

    everyone = {u for u in users if not is_channel(u)} | {u for u, _, _ in rows if not is_channel(u)}
    ordered = sorted(per_user.items(), key=lambda x: (-x[1], x[0]))
    ranking = [Member(i, u, users.get(u, ("", False))[0], c, c / total) for i, (u, c) in enumerate(ordered, 1)]

    # سری نمودار و روزهای کامل
    chart_days = in_range
    if key == "d" and first:
        chart_days = days_between(max(first, today - timedelta(6)), today)
    series = [(d, daily.get(d, 0)) for d in chart_days]
    complete = [p for p in series if p[0] < today] or series
    busiest = max(complete, key=lambda p: (p[1], p[0])) if complete else None
    quietest = min(complete, key=lambda p: (p[1], -p[0].toordinal())) if len(complete) > 1 else None

    by_weekday: Dict[int, List[int]] = {}
    for d, c in complete:
        by_weekday.setdefault(d.weekday(), []).append(c)
    weekday_avg = {w: sum(v) / len(v) for w, v in by_weekday.items()}

    # مقایسه با دوره‌ی قبل فقط وقتی داده، کل هر دو دوره را پوشش می‌دهد
    delta_total = delta_active = delta_avg = None
    if n and n > 1 and first and first <= today - timedelta(2 * n):
        cur = (today - timedelta(n), today - timedelta(1))
        prev = (today - timedelta(2 * n), today - timedelta(n + 1))
        delta_total = _pct(total_between(*cur), total_between(*prev))
        delta_active = _pct(people_between(*cur), people_between(*prev))
        delta_avg = delta_total

    status = None
    if first and first <= today - timedelta(37):
        recent = total_between(today - timedelta(7), today - timedelta(1)) / 7
        base = total_between(today - timedelta(37), today - timedelta(8)) / 30
        change = _pct(recent, base)
        if change is not None:
            status = ("up" if change >= 10 else "down" if change <= -10 else "flat", change)

    yesterday = today - timedelta(1)
    return Report(
        key=key, today=today, start=start, data_since=first, days=len(in_range),
        total=total, channel_messages=channel_messages,
        active=len(per_user), registered=len(everyone), inactive=len(everyone) - len(per_user),
        avg_daily=total / len(in_range) if in_range else 0.0,
        avg_per_active=sum(per_user.values()) / len(per_user) if per_user else 0.0,
        median_per_active=float(median(per_user.values())) if per_user else 0.0,
        top10_share=sum(c for _, c in ordered[:10]) / total if total else 0.0,
        today_total=daily.get(today, 0),
        yesterday_total=daily.get(yesterday, 0) if first and first <= yesterday else None,
        last7_total=total_between(today - timedelta(6), today),
        last30_total=total_between(today - timedelta(29), today),
        all_total=sum(daily.values()),
        series=series, busiest=busiest, quietest=quietest, weekday_avg=weekday_avg,
        ranking=ranking, delta_total=delta_total, delta_active=delta_active, delta_avg=delta_avg,
        status=status,
    )


def page_count(report: Report, size: int) -> int:
    return max(1, (len(report.ranking) + size - 1) // size)
