# -*- coding: utf-8 -*-
"""
متن فارسی و ترکیبی: شکل‌دهی (arabic-reshaper) + BiDi (python-bidi) + فونت جایگزین.

چیدمان Pillow عمداً روی BASIC است (نه libraqm) تا نتیجه روی هر سروری یکسان باشد و
متن دوبار شکل‌دهی/برعکس نشود. بنابراین پارامترهای direction/language استفاده نمی‌شوند.
"""
import os
import unicodedata
from functools import lru_cache

import arabic_reshaper
from bidi.algorithm import get_display
from fontTools.ttLib import TTFont
from PIL import ImageFont

FONT_DIR = os.path.join(os.path.dirname(__file__), "fonts")
_FILES = {
    False: ("Vazirmatn-Regular.ttf", "DejaVuSans.ttf"),
    True: ("Vazirmatn-Bold.ttf", "DejaVuSans-Bold.ttf"),
}
_reshaper = arabic_reshaper.ArabicReshaper()
_FA = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
# حروف داخل دایره/مربع (🅝🅘🅜🅐، 🅼🆁) ایموجی حساب می‌شوند ولی در نام‌ها نقش حرف دارند
_ENCLOSED = {base + i: chr(ord("A") + i) for base in (0x1F150, 0x1F170) for i in range(26)}


def fa(value) -> str:
    return str(value).translate(_FA)


def fa_int(value) -> str:
    return fa(f"{int(round(value)):,}").replace(",", "٬")


def fa_dec(value: float, places: int = 1) -> str:
    text = f"{value:,.{places}f}"
    if places:
        text = text.rstrip("0").rstrip(".")
    return fa(text).replace(",", "٬").replace(".", "٫")


@lru_cache(maxsize=None)
def _cmap(filename: str) -> frozenset:
    with TTFont(os.path.join(FONT_DIR, filename), lazy=True) as font:
        return frozenset(font.getBestCmap())


@lru_cache(maxsize=256)
def font(filename: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(os.path.join(FONT_DIR, filename), size, layout_engine=ImageFont.Layout.BASIC)


def shape(text: str, base_dir: str = "R") -> str:
    """متن منطقی → رشته‌ی دیداری (چپ‌به‌راست) آماده‌ی رسم."""
    visual = get_display(_reshaper.reshape(text), base_dir=base_dir)
    return "".join(c for c in visual if unicodedata.category(c) != "Cf")


def direction_of(text: str) -> str:
    """جهت از روی اولین حرف قوی (برای نام‌ها: «R.L» چپ‌به‌راست، «علی M» راست‌به‌چپ)."""
    for ch in text:
        kind = unicodedata.bidirectional(ch)
        if kind == "L":
            return "L"
        if kind in ("R", "AL"):
            return "R"
    return "R"


def runs(visual: str, bold: bool):
    """رشته را بر اساس فونتی که هر نویسه را دارد تکه می‌کند؛ نویسه‌ی بدون گلیف حذف می‌شود."""
    primary, fallback = _FILES[bold]
    out = []
    for ch in visual:
        if ord(ch) in _cmap(primary):
            name = primary
        elif ord(ch) in _cmap(fallback):
            name = fallback
        else:
            continue
        if out and out[-1][0] == name:
            out[-1][1] += ch
        else:
            out.append([name, ch])
    return out


def clean_name(raw: str) -> str:
    """
    نام تلگرامی → متن قابل رسم: حروف تزئینی ریاضی/تمام‌عرض عادی می‌شوند (NFKC)،
    ایموجی و علامت‌های تزئینی بدون گلیف حذف می‌شوند. نام بدون هیچ حرف/عدد → «کاربر بی‌نام».
    """
    text = unicodedata.normalize("NFKC", (raw or "").translate(_ENCLOSED))
    primary, fallback = _FILES[False]
    covered = _cmap(primary) | _cmap(fallback)
    kept = []
    for ch in text:
        cat = unicodedata.category(ch)
        if ch == "\u200c":
            kept.append(ch)
        elif cat in ("So", "Sk"):
            kept.append(" ")          # ایموجی حذف می‌شود ولی کلمه‌های دو طرفش به هم نمی‌چسبند
        elif cat[0] in "CM" or ch in "\u115f\u1160\u3164\uffa0\u2800":
            continue
        elif ch.isspace():
            kept.append(" ")
        elif ord(ch) in covered:
            kept.append(ch)
    result = " ".join("".join(kept).split()).strip(" \u200c")
    if not any(unicodedata.category(c)[0] in "LN" for c in result):
        return "کاربر بی‌نام"
    return result
