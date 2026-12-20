"""Разбор дат и отчётных периодов в русских документах.

Отдельно решается задача «отчётный период»: он бывает задан тремя способами —
названием месяца («за ноябрь 2025»), диапазоном дат («с 01.11.2025 по
30.11.2025») и неявно, из титульного листа. Расхождение между этими
представлениями — типовое замечание комплекта.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Iterable

from .ru import prepare

MONTHS = {
    "январ": 1, "феврал": 2, "март": 3, "апрел": 4, "ма": 5, "июн": 6,
    "июл": 7, "август": 8, "сентябр": 9, "октябр": 10, "ноябр": 11, "декабр": 12,
}

# Склонения: «марта», «мая», «сентября» и т.п.
MONTH_STEMS = {
    1: ("январ",), 2: ("феврал",), 3: ("март",), 4: ("апрел",),
    5: ("ма",), 6: ("июн",), 7: ("июл",), 8: ("август",),
    9: ("сентябр",), 10: ("октябр",), 11: ("ноябр",), 12: ("декабр",),
}

MONTH_NAME = {
    1: "январь", 2: "февраль", 3: "март", 4: "апрель", 5: "май", 6: "июнь",
    7: "июль", 8: "август", 9: "сентябрь", 10: "октябрь", 11: "ноябрь", 12: "декабрь",
}

_MONTH_ALT = "|".join(
    sorted({stem + suffix for stems in MONTH_STEMS.values() for stem in stems
            for suffix in ("я", "а", "ь", "")}, key=len, reverse=True)
)

DATE_NUM_RE = re.compile(r"(?<!\d)(\d{1,2})[.\-/](\d{1,2})[.\-/](\d{2,4})(?!\d)")
DATE_WORD_RE = re.compile(
    rf"(?<!\d)(\d{{1,2}})\s*[\"«»']?\s*(?P<mon>{_MONTH_ALT})[а-я]*\s*(?P<year>\d{{4}})",
    re.IGNORECASE,
)
MONTH_YEAR_RE = re.compile(
    rf"(?<![а-яa-z])(?P<mon>{_MONTH_ALT})[а-я]*\s*(?P<year>\d{{4}})(?![а-я0-9])",
    re.IGNORECASE,
)
MONTH_ONLY_RE = re.compile(rf"(?<![а-яa-z])(?P<mon>{_MONTH_ALT})[а-я]*(?![а-я])", re.IGNORECASE)

RANGE_RE = re.compile(
    r"с\s*(?P<a>[^;]{1,40}?)\s*по\s*(?P<b>[^;,\n]{1,40})",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Period:
    """Отчётный период: границы и подпись."""

    start: date | None
    end: date | None
    label: str
    raw: str = ""
    year_inferred: bool = False

    def overlaps(self, other: "Period") -> bool:
        if not (self.start and self.end and other.start and other.end):
            return False
        return self.start <= other.end and other.start <= self.end

    def same_month(self, other: "Period") -> bool:
        if not (self.start and other.start):
            return self.label.lower() == other.label.lower()
        return (self.start.year, self.start.month) == (other.start.year, other.start.month)

    def to_dict(self) -> dict:
        return {
            "start": self.start.isoformat() if self.start else None,
            "end": self.end.isoformat() if self.end else None,
            "label": self.label,
            "year_inferred": self.year_inferred,
        }


def _month_from_stem(stem: str) -> int | None:
    s = stem.lower()
    if s in {"май", "мая", "мае", "маю", "маем", "ма"}:
        return 5
    for month, stems in MONTH_STEMS.items():
        for cand in stems:
            if month != 5 and s.startswith(cand):
                return month
    return None


def month_bounds(month: int, year: int) -> tuple[date, date]:
    import calendar

    last = calendar.monthrange(year, month)[1]
    return date(year, month, 1), date(year, month, last)


def parse_date(text: str) -> date | None:
    """Разобрать одну дату: 12.03.2026, 12.03.26, «01» ноября 2025 г."""
    prepared = prepare(text)
    match = DATE_NUM_RE.search(prepared)
    if match:
        day, month, year = match.groups()
        year_int = int(year)
        if year_int < 100:
            year_int += 2000
        try:
            return date(year_int, int(month), int(day))
        except ValueError:
            return None
    match = DATE_WORD_RE.search(prepared)
    if match:
        day = int(match.group(1))
        month = _month_from_stem(match.group("mon"))
        year_int = int(match.group("year"))
        if month:
            try:
                return date(year_int, month, day)
            except ValueError:
                return None
    return None


def parse_period(text: str) -> Period | None:
    """Понять отчётный период из свободной формулировки."""
    prepared = prepare(text)
    pair = re.search(r"(\d{1,2}\.\d{1,2}\.\d{2,4})\s*-\s*(\d{1,2}\.\d{1,2}\.\d{2,4})", prepared)
    if pair:
        start, end = parse_date(pair[1]), parse_date(pair[2])
        if start and end and start <= end:
            return Period(start, end, f"{start:%d.%m.%Y}–{end:%d.%m.%Y}", pair[0])

    match = RANGE_RE.search(prepared)
    if match:
        start, end = parse_date(match.group("a")), parse_date(match.group("b"))
        if start and end:
            return Period(start, end, f"{start:%d.%m.%Y}–{end:%d.%m.%Y}", match.group())

    match = DATE_WORD_RE.search(prepared) or DATE_NUM_RE.search(prepared)
    explicit = parse_date(prepared)
    if explicit and MONTH_YEAR_RE.fullmatch(prepared.strip()):
        start, end = month_bounds(explicit.month, explicit.year)
        return Period(start, end, MONTH_NAME[explicit.month] + f" {explicit.year}", prepared)

    match = MONTH_YEAR_RE.search(prepared)
    if match:
        month = _month_from_stem(match.group("mon"))
        if month:
            start, end = month_bounds(month, int(match.group("year")))
            return Period(start, end, f"{MONTH_NAME[month]} {match.group('year')}", match.group())

    if explicit:
        return Period(explicit, explicit, f"{explicit:%d.%m.%Y}", prepared)
    return None


def find_periods(text: str) -> list[Period]:
    """Все периоды в тексте: сначала диапазоны, затем месяц-год."""
    prepared = prepare(text)
    out: list[Period] = []
    for match in RANGE_RE.finditer(prepared):
        start, end = parse_date(match.group("a")), parse_date(match.group("b"))
        if start and end:
            out.append(Period(start, end, f"{start:%d.%m.%Y}–{end:%d.%m.%Y}", match.group()))
    for match in MONTH_YEAR_RE.finditer(prepared):
        month = _month_from_stem(match.group("mon"))
        if not month:
            continue
        start, end = month_bounds(month, int(match.group("year")))
        out.append(Period(start, end, f"{MONTH_NAME[month]} {match.group('year')}", match.group()))
    return out


def month_names_in(text: str) -> set[int]:
    """Номера месяцев, упомянутых в тексте (для поиска «октябрь вместо ноября»)."""
    prepared = prepare(text).lower()
    found: set[int] = set()
    for match in MONTH_ONLY_RE.finditer(prepared):
        month = _month_from_stem(match.group("mon"))
        if month:
            found.add(month)
    return found


def dates_in(text: str) -> list[tuple[date, int, int]]:
    """Все даты с позициями в тексте."""
    prepared = prepare(text)
    out: list[tuple[date, int, int]] = []
    for match in DATE_NUM_RE.finditer(prepared):
        parsed = parse_date(match.group())
        if parsed:
            out.append((parsed, match.start(), match.end()))
    for match in DATE_WORD_RE.finditer(prepared):
        parsed = parse_date(match.group())
        if parsed:
            out.append((parsed, match.start(), match.end()))
    return sorted(out, key=lambda item: item[1])


def period_label(period: Period | None) -> str:
    return period.label if period else "не определён"


def months_between(start: date, end: date) -> Iterable[tuple[int, int]]:
    """Пары (год, месяц), покрытые диапазоном."""
    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month):
        yield year, month
        month += 1
        if month > 12:
            month = 1
            year += 1
