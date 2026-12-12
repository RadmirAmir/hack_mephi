"""Числа прописью → число (русский язык).

В отчётных документах сумма дублируется словами («7 671 500 (семь миллионов
шестьсот семьдесят одна тысяча пятьсот) рублей 00 копеек»). Расхождение
между цифрами и словами — типовое замечание, которое проверяется только при
умении читать числительные.
"""

from __future__ import annotations

import re
from decimal import Decimal

from .ru import normalize

UNITS = {
    "ноль": 0, "один": 1, "одна": 1, "одно": 1, "два": 2, "две": 2, "три": 3,
    "четыре": 4, "пять": 5, "шесть": 6, "семь": 7, "восемь": 8, "девять": 9,
    "десять": 10, "одиннадцать": 11, "двенадцать": 12, "тринадцать": 13,
    "четырнадцать": 14, "пятнадцать": 15, "шестнадцать": 16, "семнадцать": 17,
    "восемнадцать": 18, "девятнадцать": 19,
}

TENS = {
    "двадцать": 20, "тридцать": 30, "сорок": 40, "пятьдесят": 50,
    "шестьдесят": 60, "семьдесят": 70, "восемьдесят": 80, "девяносто": 90,
}

HUNDREDS = {
    "сто": 100, "двести": 200, "триста": 300, "четыреста": 400, "пятьсот": 500,
    "шестьсот": 600, "семьсот": 700, "восемьсот": 800, "девятьсот": 900,
}

SCALES = {
    "тысяча": 1_000, "тысячи": 1_000, "тысяч": 1_000,
    "миллион": 1_000_000, "миллиона": 1_000_000, "миллионов": 1_000_000,
    "миллиард": 1_000_000_000, "миллиарда": 1_000_000_000, "миллиардов": 1_000_000_000,
}

_RUB_RE = re.compile(r"рубл[а-яё]*", re.IGNORECASE)
_KOP_RE = re.compile(r"(\d{1,2})\s*копе[йе][а-яё]*", re.IGNORECASE)
_NUM_WORD_RE = re.compile(r"[а-яё]+")


def _words_to_int(text: str) -> int | None:
    """Целое число из последовательности числительных."""
    tokens = _NUM_WORD_RE.findall(normalize(text).replace("ё", "е"))
    total = 0
    current = 0
    seen = False
    for token in tokens:
        if token in UNITS:
            current += UNITS[token]
            seen = True
        elif token in TENS:
            current += TENS[token]
            seen = True
        elif token in HUNDREDS:
            current += HUNDREDS[token]
            seen = True
        elif token in SCALES:
            scale = SCALES[token]
            total += (current or 1) * scale
            current = 0
            seen = True
    if not seen:
        return None
    return total + current


def parse_numwords(text: str) -> Decimal | None:
    """Разобрать сумму прописью. Возвращает None, если чисел не найдено."""
    prepared = normalize(text).replace("ё", "е")
    kop_match = _KOP_RE.search(prepared)
    kopecks = Decimal(kop_match.group(1)) if kop_match else None

    # Рубли — часть строки до слова «рублей» (иначе целая часть съест копейки).
    rub_match = _RUB_RE.search(prepared)
    rub_part = prepared[: rub_match.start()] if rub_match else prepared
    value = _words_to_int(rub_part)
    if value is None:
        # Бывает запись «<число> рублей <копейки> копеек» без слов перед рублями.
        value = _words_to_int(prepared)
        if value is None:
            return None
        # Вычитаем копейки, если они случайно попали в целую часть.
        if kopecks is not None and value > kopecks:
            value = value - kopecks
    if kopecks is not None:
        return Decimal(value) + kopecks / Decimal(100)
    return Decimal(value)


def words_match_amount(words: str, value: Decimal) -> bool:
    """Сходится ли сумма, записанная словами, с числом."""
    parsed = parse_numwords(words)
    if parsed is None:
        return False
    return abs(parsed - value) < Decimal("0.5")
