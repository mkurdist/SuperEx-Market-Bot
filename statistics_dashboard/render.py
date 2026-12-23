# -*- coding: utf-8 -*-
"""رندر تصویر داشبورد با Pillow (بدون pyplot؛ thread-safe و بدون فایل موقت)."""
import io
import math
from datetime import date, datetime
from typing import Optional

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from group_tools import TEHRAN_TZ, _FA_MONTHS, _FA_WEEKDAYS, gregorian_to_jalali

from . import analytics as an
from . import text as tx

W, H, S = 1200, 1080, 2      # مختصات منطقی و ضریب وضوح (خروجی ۲۴۰۰×۲۱۶۰)

WHITE = (244, 246, 255)
MUTED = (163, 172, 214)
BLUE = (48, 170, 255)
PURPLE = (139, 92, 246)
GREEN = (54, 214, 137)
RED = (255, 107, 122)
GOLD = (255, 201, 74)
SILVER = (196, 207, 230)
BRONZE = (232, 146, 86)
PANEL = (21, 27, 66)
BORDER = (64, 76, 146)

RANGE_NAMES = {"d": "امروز", "w": "۷ روز اخیر", "m": "۳۰ روز اخیر", "a": "کل آمار"}
WEEK_ORDER = [5, 6, 0, 1, 2, 3, 4]      # شنبه تا جمعه (date.weekday)


def jalali(d: date, year: bool = False) -> str:
    jy, jm, jd = gregorian_to_jalali(d.year, d.month, d.day)
    return tx.fa(f"{jd} {_FA_MONTHS[jm - 1]}" + (f" {jy}" if year else ""))


def weekday_name(d: date) -> str:
    return _FA_WEEKDAYS[d.weekday()]


class Canvas:
    def __init__(self):
        self.img = self._background()
        self.d = ImageDraw.Draw(self.img)

    # ---------- پایه ----------
    @staticmethod
    def _gradient(size, c1, c2, horizontal=False):
        mask = Image.linear_gradient("L")
        if horizontal:
            mask = mask.rotate(90)
        mask = mask.resize(size)
        return Image.composite(Image.new("RGB", size, c2), Image.new("RGB", size, c1), mask)

    def _background(self):
        img = self._gradient((W * S, H * S), (16, 19, 52), (9, 11, 32))
        small = Image.new("RGB", (W // 4, H // 4), (0, 0, 0))
        g = ImageDraw.Draw(small)
        g.ellipse((-60, -70, 130, 60), fill=(66, 36, 140))
        g.ellipse((200, -60, 370, 50), fill=(20, 62, 140))
        g.ellipse((90, 220, 260, 340), fill=(38, 24, 96))
        glow = small.filter(ImageFilter.GaussianBlur(24)).resize(img.size)
        return ImageChops.screen(img, glow)

    def box(self, x, y, w, h, r=18, fill=PANEL, border=BORDER, shadow=True, gradient=None):
        rect = (x * S, y * S, (x + w) * S, (y + h) * S)
        size = (int(w * S), int(h * S))
        if shadow:
            pad = 30
            sh = Image.new("L", (size[0] + pad * 2, size[1] + pad * 2), 0)
            ImageDraw.Draw(sh).rounded_rectangle((pad, pad, pad + size[0], pad + size[1]), r * S, fill=110)
            sh = sh.filter(ImageFilter.GaussianBlur(12))
            self.img.paste((2, 3, 14), (int(x * S) - pad, int(y * S) - pad + 8), sh)
        mask = Image.new("L", size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, size[0] - 1, size[1] - 1), r * S, fill=255)
        c1, c2 = gradient or (fill, tuple(int(v * 0.78) for v in fill))
        self.img.paste(self._gradient(size, c1, c2), (int(x * S), int(y * S)), mask)
        self.d = ImageDraw.Draw(self.img)
        if border:
            self.d.rounded_rectangle(rect, r * S, outline=border, width=S)

    def rect(self, x, y, w, h, fill, r=0):
        self.d.rounded_rectangle((x * S, y * S, (x + w) * S, (y + h) * S), r * S, fill=fill)

    def bar(self, x, y, w, h, c1, c2, r=6, horizontal=False):
        size = (max(1, int(w * S)), max(1, int(h * S)))
        mask = Image.new("L", size, 0)
        rad = min(r * S, size[0] // 2, size[1] // 2)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, size[0] - 1, size[1] - 1), rad, fill=255)
        self.img.paste(self._gradient(size, c1, c2, horizontal), (int(x * S), int(y * S)), mask)
        self.d = ImageDraw.Draw(self.img)

    # ---------- متن ----------
    def measure(self, value: str, size: int, bold=False, base_dir="R") -> float:
        return sum(tx.font(f, size * S).getlength(t) for f, t in tx.runs(tx.shape(value, base_dir), bold)) / S

    def text(self, x, y, value, size, color=WHITE, bold=False, align="r", max_w=None, base_dir="R"):
        """y = وسط عمودی متن؛ align: r (x لبه‌ی راست) / l / c."""
        if max_w and self.measure(value, size, bold, base_dir) > max_w:
            while value and self.measure(value + "…", size, bold, base_dir) > max_w:
                value = value[:-1]
            value = value.rstrip() + "…"
        width = self.measure(value, size, bold, base_dir)
        left = x - width if align == "r" else x - width / 2 if align == "c" else x
        cursor, baseline = left * S, (y + size * 0.34) * S
        for file, piece in tx.runs(tx.shape(value, base_dir), bold):
            f = tx.font(file, size * S)
            self.d.text((cursor, baseline), piece, font=f, fill=color, anchor="ls")
            cursor += f.getlength(piece)
        return width

    # ---------- آیکون‌های برداری ----------
    def _p(self, *pts):
        return [(x * S, y * S) for x, y in pts]

    def icon(self, name, cx, cy, size=30, color=BLUE):
        k = size / 30.0
        d = self.d

        def box(x0, y0, x1, y1):
            return ((cx + x0 * k) * S, (cy + y0 * k) * S, (cx + x1 * k) * S, (cy + y1 * k) * S)

        def poly(pts, fill):
            d.polygon(self._p(*[(cx + x * k, cy + y * k) for x, y in pts]), fill=fill)

        def line(pts, fill, width):
            d.line(self._p(*[(cx + x * k, cy + y * k) for x, y in pts]), fill=fill,
                   width=max(1, int(width * k * S)), joint="curve")

        if name == "chat":
            d.rounded_rectangle(box(-15, -13, 15, 8), 7 * k * S, fill=color)
            poly([(-9, 6), (-10, 15), (0, 7)], color)
            for x in (-7, 0, 7):
                d.ellipse(box(x - 2, -5, x + 2, -1), fill=WHITE)
        elif name == "people":
            for dx, s in ((8, 0.8), (-5, 1.0)):
                d.ellipse(box(dx - 6 * s, -13 * s, dx + 6 * s, -1 * s), fill=color)
                d.pieslice(box(dx - 11 * s, 1, dx + 11 * s, 23 * s), 180, 360, fill=color)
        elif name == "calendar":
            d.rounded_rectangle(box(-14, -11, 14, 15), 5 * k * S, outline=color, width=int(3 * k * S))
            d.rectangle(box(-13, -10, 13, -3), fill=color)
            for x in (-7, 7):
                line([(x, -15), (x, -9)], color, 3.5)
            for x in (-7, 0, 7):
                for y in (2, 8):
                    d.rectangle(box(x - 2, y - 2, x + 2, y + 2), fill=color)
        elif name == "fire":
            poly([(1, -16), (8, -7), (12, -2), (13, 5), (9, 12), (0, 15), (-9, 12), (-13, 4), (-10, -4),
                  (-6, -1), (-5, -9)], (255, 122, 46))
            poly([(1, -1), (6, 5), (6, 10), (0, 13), (-6, 10), (-5, 4)], GOLD)
        elif name == "trophy":
            poly([(-10, -13), (10, -13), (8, 0), (3, 4), (-3, 4), (-8, 0)], GOLD)
            d.arc(box(-15, -12, -5, -1), 90, 270, fill=GOLD, width=int(2.5 * k * S))
            d.arc(box(5, -12, 15, -1), 270, 90, fill=GOLD, width=int(2.5 * k * S))
            d.rectangle(box(-2, 3, 2, 10), fill=GOLD)
            d.rounded_rectangle(box(-8, 9, 8, 14), 2 * k * S, fill=GOLD)
        elif name == "bars":
            for i, h in enumerate((10, 18, 27)):
                x = -13 + i * 10
                d.rounded_rectangle(box(x, 14 - h, x + 7, 14), 2 * k * S, fill=color)
        elif name == "trend":
            line([(-15, 9), (-5, -1), (2, 5), (13, -8)], color, 4)
            poly([(15, -11), (15, 0), (4, -11)], color)
        elif name == "trend_down":
            line([(-15, -9), (-5, 1), (2, -5), (13, 8)], color, 4)
            poly([(15, 11), (15, 0), (4, 11)], color)
        elif name == "crown":
            poly([(-15, -8), (-7, 0), (0, -13), (7, 0), (15, -8), (11, 11), (-11, 11)], GOLD)
            d.rounded_rectangle(box(-11, 12, 11, 16), 2 * k * S, fill=GOLD)
        elif name == "clock":
            d.ellipse(box(-13, -13, 13, 13), outline=color, width=int(3 * k * S))
            line([(0, -7), (0, 0), (6, 4)], color, 3)

    def medal(self, cx, cy, rank):
        color = {1: GOLD, 2: SILVER, 3: BRONZE}.get(rank)
        if color:
            for dx in (-1, 1):
                self.d.polygon(self._p((cx + dx * 3, cy), (cx + dx * 13, cy - 19), (cx + dx * 5, cy - 19),
                                       (cx - dx * 3, cy - 4)), fill=BLUE if dx < 0 else PURPLE)
            self.d.ellipse(((cx - 14) * S, (cy - 10) * S, (cx + 14) * S, (cy + 18) * S), fill=color,
                           outline=WHITE, width=S)
            self.text(cx, cy + 4, tx.fa(rank), 17, (40, 30, 20), True, "c")
        else:
            self.d.ellipse(((cx - 14) * S, (cy - 14) * S, (cx + 14) * S, (cy + 14) * S),
                           outline=BORDER, width=S)
            self.text(cx, cy, tx.fa(rank), 17, MUTED, True, "c")

    def avatar(self, cx, cy, r, photo: Optional[bytes]):
        self.d.ellipse(((cx - r - 4) * S, (cy - r - 4) * S, (cx + r + 4) * S, (cy + r + 4) * S),
                       outline=PURPLE, width=3 * S)
        if photo:
            try:
                size = (r * 2 * S, r * 2 * S)
                pic = Image.open(io.BytesIO(photo)).convert("RGB").resize(size, Image.LANCZOS)
                mask = Image.new("L", size, 0)
                ImageDraw.Draw(mask).ellipse((0, 0, size[0] - 1, size[1] - 1), fill=255)
                self.img.paste(pic, ((cx - r) * S, (cy - r) * S), mask)
                self.d = ImageDraw.Draw(self.img)
                return
            except Exception:
                pass
        self.d.ellipse(((cx - r) * S, (cy - r) * S, (cx + r) * S, (cy + r) * S), fill=(24, 20, 48))
        self.icon("crown", cx, cy, r * 1.15)

    def png(self) -> bytes:
        buf = io.BytesIO()
        self.img.save(buf, "PNG", compress_level=6)
        self.img.close()
        return buf.getvalue()


# ===========================================================
def _header(c: Canvas, title: str, subtitle: str, photo):
    for i, color in enumerate(((92, 60, 190), (52, 92, 200), (40, 48, 120))):
        c.d.arc((-200 * S, (138 + i * 12) * S, 1400 * S, (440 + i * 30) * S), 200, 340, fill=color, width=S)
    c.avatar(92, 78, 44, photo)
    c.icon("trend", 1092, 62, 72, BLUE)
    c.icon("bars", 1095, 92, 62, PURPLE)
    c.text(600, 60, title, 46, WHITE, True, "c")
    c.text(600, 116, subtitle, 23, MUTED, False, "c")


def _delta(c: Canvas, cx, y, value: Optional[float], fallback: str):
    if value is None:
        c.text(cx, y, fallback, 18, MUTED, align="c", max_w=250)
        return
    color = GREEN if value >= 0 else RED
    label = tx.fa_dec(abs(value)) + "٪"
    width = c.measure(label, 20, True)
    x = cx - (width + 22) / 2
    tri = [(x, y + 6), (x + 14, y + 6), (x + 7, y - 6)] if value >= 0 else [(x, y - 6), (x + 14, y - 6), (x + 7, y + 6)]
    c.d.polygon(c._p(*tri), fill=color)
    c.text(x + 22, y, label, 20, color, True, "l")


def _card(c: Canvas, x, y, title, icon, value, value_color, delta, fallback, gradient=None):
    w, h = 268, 158
    c.box(x, y, w, h, gradient=gradient)
    c.icon(icon, x + w - 34, y + 34, 30)
    c.text(x + w - 62, y + 34, title, 21, WHITE, max_w=w - 76)
    c.text(x + w / 2, y + 87, value, 42 if len(value) < 9 else 34, value_color, True, "c", max_w=w - 24)
    _delta(c, x + w / 2, y + 133, delta, fallback)


def _axis_value(v: float) -> str:
    return tx.fa_int(v) if v < 10000 else tx.fa_dec(v / 1000) + " هزار"


def _activity_chart(c: Canvas, x, y, w, h, series, today: date, title: str):
    c.box(x, y, w, h)
    c.icon("bars", x + w - 34, y + 36, 30)
    c.text(x + w - 62, y + 36, title, 24, WHITE, True)
    if not series:
        c.text(x + w / 2, y + h / 2, "داده‌ای برای این بازه ثبت نشده است", 22, MUTED, align="c")
        return
    bucket = 1
    if len(series) > 45:                 # بازه‌ی بلند: تجمیع هفتگی
        bucket = 7
        rest = len(series) % 7
        groups = ([series[:rest]] if rest else []) + [series[i:i + 7] for i in range(rest, len(series), 7)]
        if len(groups) > 60:
            bucket = 30
            groups = [series[i:i + 30] for i in range(0, len(series), 30)]
        series = [(g[0][0], sum(v for _, v in g)) for g in groups]
    peak = max(v for _, v in series) or 1
    top, bottom = y + 96, y + h - 76
    left, right = x + 30, x + w - 30
    for i in range(5):
        gy = bottom - (bottom - top) * i / 4
        c.d.line(c._p((left, gy), (right, gy)), fill=(38, 46, 96), width=S)
    n = len(series)
    slot = (right - left) / n
    bw = min(56, slot * 0.68)
    few = n <= 8
    every = 1 if n <= 8 else math.ceil(n / 7)
    for i, (day, v) in enumerate(series):
        cx = left + slot * (i + 0.5)
        bh = (bottom - top) * v / peak
        if v:
            is_today = bucket == 1 and day == today
            c.bar(cx - bw / 2, bottom - bh, bw, bh,
                  (110, 220, 255) if is_today else BLUE, PURPLE, r=8)
        if few:
            c.text(cx, bottom - bh - 18, tx.fa_int(round(v * 100 / peak)) + "٪", 19, WHITE, True, "c")
            c.text(cx, bottom + 22, weekday_name(day), 17, WHITE, align="c", max_w=slot - 4)
            c.text(cx, bottom + 48, tx.fa_int(v), 16, MUTED, align="c")
        else:
            if v == peak:
                c.text(cx, bottom - bh - 16, _axis_value(v), 17, WHITE, True, "c")
            if (n - 1 - i) % every == 0:
                c.text(min(max(cx, x + 48), x + w - 48), bottom + 24, jalali(day), 16, MUTED, align="c")
    if not few:
        unit = {1: "هر ستون یک روز", 7: "هر ستون یک هفته", 30: "هر ستون ۳۰ روز"}[bucket]
        c.text(x + w / 2, bottom + 52, unit, 16, MUTED, align="c")


def _ranking(c: Canvas, x, y, w, h, report: an.Report, page: int, size: int):
    pages = an.page_count(report, size)
    c.box(x, y, w, h)
    c.icon("trophy", x + w - 34, y + 36, 32)
    c.text(x + w - 62, y + 36, "برترین اعضای گروه", 24, WHITE, True)
    c.text(x + 20, y + 36, f"صفحه {tx.fa(page + 1)} از {tx.fa(pages)}", 17, MUTED, align="l")
    members = report.ranking[page * size:(page + 1) * size]
    if not members:
        c.text(x + w / 2, y + h / 2, "در این بازه پیامی ثبت نشده است", 21, MUTED, align="c")
        return
    peak = report.ranking[0].messages
    row_h = (h - 78) / size
    colors = [PURPLE, BLUE, GREEN, GOLD, (160, 170, 210)]
    for i, m in enumerate(members):
        cy = y + 68 + row_h * i + row_h / 2
        c.medal(x + w - 32, cy, m.rank)
        name = tx.clean_name(m.name)
        c.text(x + w - 58, cy - 9, name, 20, WHITE, True, max_w=w - 208, base_dir=tx.direction_of(name))
        c.text(x + 18, cy - 9, f"{tx.fa_int(m.messages)} پیام", 17, WHITE, align="l")
        share = tx.fa_dec(m.share * 100) + "٪"
        share_w = c.text(x + 18, cy + 14, share, 14, MUTED, align="l")
        track_x = x + 18 + max(share_w, 44) + 10
        track_w = x + w - 58 - track_x
        c.rect(track_x, cy + 11, track_w, 7, (41, 50, 104), 3)
        fill = max(7, track_w * m.messages / peak)
        color = colors[min(m.rank - 1, 4)]
        c.bar(track_x + track_w - fill, cy + 11, fill, 7, color, color, r=3)


def _banner(c: Canvas, x, y, w, h, message: str, status=None):
    c.box(x, y, w, h, r=16, fill=(30, 39, 92), shadow=False)
    kind = status[0] if status else None
    icon, color = {"up": ("trend", GREEN), "down": ("trend_down", RED)}.get(kind, ("bars", BLUE))
    c.icon(icon, x + w - 36, y + h / 2, 32, color)
    c.text(x + w - 66, y + h / 2, message, 21, WHITE, max_w=w - 90)


def _footer(c: Canvas, report: an.Report, updated: float, stale: bool, with_delta: bool = False):
    span = f"{jalali(report.start)} تا {jalali(report.today, True)}" if report.start else jalali(report.today, True)
    c.text(1160, 1052, f"بازه: {RANGE_NAMES[report.key]} ({span})", 17, MUTED)
    if with_delta and report.delta_total is not None:
        n = tx.fa(an.RANGES[report.key])
        c.text(600, 1052, f"درصدها: {n} روز کامل اخیر نسبت به {n} روز قبل", 16, MUTED, align="c")
    stamp = datetime.fromtimestamp(updated, TEHRAN_TZ).strftime("%H:%M")
    label = "آخرین داده‌ی ذخیره‌شده" if stale else "به‌روزرسانی"
    c.text(40, 1052, f"{label}: {tx.fa(stamp)} به وقت تهران", 17, GOLD if stale else MUTED, align="l")


def status_sentence(report: an.Report) -> str:
    if not report.status:
        return "برای ارزیابی روند گروه هنوز داده‌ی کافی ثبت نشده است"
    kind, change = report.status
    word = {"up": "رو به رشد", "flat": "پایدار", "down": "کم‌تحرک‌تر از قبل"}[kind]
    sign = "بیشتر" if change >= 0 else "کمتر"
    return f"وضعیت گروه: {word}؛ میانگین ۷ روز اخیر {tx.fa_dec(abs(change))}٪ {sign} از ۳۰ روز پیش از آن"


def render_main(report: an.Report, page: int, size: int, updated: float,
                stale: bool = False, photo: Optional[bytes] = None) -> bytes:
    c = Canvas()
    _header(c, "مرکز تحلیل گروه", "گزارش جامع فعالیت و آمار اعضای گروه", photo)

    y = 165
    first_note = "امروز (تا این لحظه)" if report.key == "d" else RANGE_NAMES[report.key]
    total_note = first_note
    if report.key == "d" and report.yesterday_total is not None:
        total_note = f"دیروز کامل: {tx.fa_int(report.yesterday_total)}"
    _card(c, 40, y, "مجموع پیام‌ها", "chat", tx.fa_int(report.total), WHITE, report.delta_total, total_note)
    _card(c, 324, y, "اعضای فعال", "people", tx.fa_int(report.active), WHITE, report.delta_active, first_note)
    _card(c, 608, y, "میانگین روزانه", "calendar", tx.fa_dec(report.avg_daily), WHITE, report.delta_avg,
          f"بر پایه‌ی {tx.fa_int(report.days)} روز")
    busy = report.busiest
    busy_title = "شلوغ‌ترین روز هفته" if report.key == "d" else "بیشترین فعالیت"
    _card(c, 892, y, busy_title, "fire", weekday_name(busy[0]) if busy else "—", GOLD, None,
          f"{jalali(busy[0])} • {tx.fa_int(busy[1])} پیام" if busy else "بدون داده",
          gradient=((55, 34, 70), (32, 22, 54)))

    c.box(40, 338, 1120, 66, r=16, shadow=False)
    stats = [("پیام‌های امروز", tx.fa_int(report.today_total)),
             ("اعضای ثبت‌شده", tx.fa_int(report.registered)),
             ("بدون پیام در بازه", tx.fa_int(report.inactive)),
             ("میانگین هر عضو فعال", tx.fa_dec(report.avg_per_active))]
    for i, (label, value) in enumerate(stats):
        right = 1160 - i * 280
        width = c.text(right - 18, 371, label, 19, MUTED)
        c.text(right - 34 - width, 371, value, 25, WHITE, True)
        if i:
            c.d.line(c._p((right, 352), (right, 390)), fill=BORDER, width=S)

    title = {"d": "فعالیت ۷ روز منتهی به امروز", "w": "نمودار فعالیت هفتگی",
             "m": "فعالیت روزانه در ۳۰ روز", "a": "روند کل فعالیت"}[report.key]
    _activity_chart(c, 40, 420, 690, 540, report.series, report.today, title)
    _ranking(c, 746, 420, 414, 540, report, page, size)

    if report.key == "a" or not busy:
        _banner(c, 40, 975, 1120, 56, status_sentence(report), report.status)
    else:
        message = f"بیشترین فعالیت در روز {weekday_name(busy[0])} {jalali(busy[0])} ثبت شده است"
        if report.status:
            message += "  |  " + {"up": "روند گروه: رو به رشد", "flat": "روند گروه: پایدار",
                                  "down": "روند گروه: کاهشی"}[report.status[0]]
        _banner(c, 40, 975, 1120, 56, message, report.status)
    _footer(c, report, updated, stale, with_delta=True)
    return c.png()


def render_details(report: an.Report, updated: float, stale: bool = False,
                   photo: Optional[bytes] = None) -> bytes:
    c = Canvas()
    _header(c, "جزئیات فعالیت گروه", f"تحلیل تکمیلی • {RANGE_NAMES[report.key]}", photo)

    since = f"از {jalali(report.data_since, True)}" if report.data_since else "بدون داده"
    tiles = [("امروز", report.today_total, "تا این لحظه"), ("۷ روز اخیر", report.last7_total, "شامل امروز"),
             ("۳۰ روز اخیر", report.last30_total, "شامل امروز"), ("کل پیام‌ها", report.all_total, since)]
    for i, (label, value, note) in enumerate(tiles):
        x = 892 - i * 284
        c.box(x, 165, 268, 132)
        c.text(x + 134, 192, label, 21, MUTED, align="c")
        c.text(x + 134, 235, tx.fa_int(value), 40, WHITE, True, "c")
        c.text(x + 134, 275, note, 17, MUTED, align="c", max_w=250)

    # مقایسه‌ی روزهای هفته
    c.box(40, 315, 690, 455)
    c.icon("calendar", 696, 350, 30)
    c.text(668, 351, "میانگین پیام در هر روز هفته", 24, WHITE, True)
    peak = max(report.weekday_avg.values(), default=0) or 1
    for i, wd in enumerate(WEEK_ORDER):
        cy = 408 + i * 51
        c.text(700, cy, _FA_WEEKDAYS[wd], 20, WHITE)
        c.rect(150, cy - 9, 440, 18, (41, 50, 104), 9)
        value = report.weekday_avg.get(wd)
        if value is None:
            c.text(60, cy, "—", 19, MUTED, align="l")
            continue
        length = max(18, 440 * value / peak)
        c.bar(590 - length, cy - 9, length, 18, PURPLE, BLUE, r=9, horizontal=True)
        c.text(60, cy, tx.fa_dec(value), 19, WHITE, True, "l")

    # شاخص‌ها
    c.box(746, 315, 414, 455)
    c.icon("trend", 1126, 350, 30, GREEN)
    c.text(1098, 351, "شاخص‌های کلیدی", 24, WHITE, True)

    def day_value(p):
        return f"{weekday_name(p[0])} {jalali(p[0])}: {tx.fa_int(p[1])}" if p else "داده کافی نیست"

    facts = [("شلوغ‌ترین روز", day_value(report.busiest), GOLD),
             ("خلوت‌ترین روز", day_value(report.quietest), BLUE),
             ("میانه‌ی پیام هر عضو فعال", tx.fa_dec(report.median_per_active), WHITE),
             ("سهم ۱۰ عضو برتر", tx.fa_dec(report.top10_share * 100) + "٪", WHITE),
             ("پیام کانال و ادمین ناشناس", tx.fa_int(report.channel_messages), WHITE)]
    for i, (label, value, color) in enumerate(facts):
        cy = 402 + i * 74
        c.text(1138, cy, label, 18, MUTED)
        c.text(1138, cy + 32, value, 23, color, True, max_w=375)

    # مشارکت
    c.box(40, 788, 1120, 110)
    c.icon("people", 1126, 824, 30)
    c.text(1098, 824, "میزان مشارکت اعضای ثبت‌شده", 23, WHITE, True)
    ratio = report.active / report.registered if report.registered else 0
    c.text(60, 824, f"{tx.fa_int(report.active)} فعال از {tx.fa_int(report.registered)} عضو "
                    f"({tx.fa_dec(ratio * 100)}٪)", 21, WHITE, align="l")
    c.rect(60, 856, 1080, 18, (41, 50, 104), 9)
    if ratio:
        length = max(18, 1080 * ratio)
        c.bar(1140 - length, 856, length, 18, GREEN, BLUE, r=9, horizontal=True)

    _banner(c, 40, 915, 1120, 56, status_sentence(report), report.status)
    c.icon("clock", 1124, 1004, 24, MUTED)
    c.text(1102, 1004, "آمار ساعتی و ۲۴ ساعت اخیر موجود نیست: دیتابیس فقط شمارش روزانه‌ی پیام‌ها را نگه می‌دارد",
           18, MUTED)
    _footer(c, report, updated, stale)
    return c.png()
