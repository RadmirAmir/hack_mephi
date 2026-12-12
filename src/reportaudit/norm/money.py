"""Разбор денежных сумм и количеств в русских документах.

Покрывает то, что реально встречается в комплекте: ``250 000,00``,
``250000,00``, ``180 000``, ``176 716,94``, ``24 тыс. руб.``, ``1 346 083``,
``-`` (прочерк), ``1,00``. Считать только Decimal.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from .ru import prepare

SPACE = "[ \\u00a0\\u202f\\u2009]"

# Число с разрядами через пробел и/или десятичной запятой либо дефисом («123 428-57»).
_NUMBER = (
    rf"(?:\d{{1,3}}(?:{SPACE}\d{{3}})+(?:[.,]\d{{1,2}}|-\d{{2}})?"
    rf"|\d+-\d{{2}}"
    rf"|\d+[.,]\d{{1,2}}"
    rf"|\d+)"
)

MONEY_RE = re.compile(_NUMBER)
MONEY_WITH_UNIT_RE = re.compile(
    rf"(?P<num>{_NUMBER})\s*(?P<mult>тыс\.?|млн\.?|млрд\.?)?\s*(?:руб(?:\.|лей|ля|ль)?|р\.|₽|RUB)?",
    re.IGNORECASE,
)

MULTIPLIERS = {
    "тыс": Decimal(1000),
    "тыс.": Decimal(1000),
    "млн": Decimal(1_000_000),
    "млн.": Decimal(1_000_000),
    "млрд": Decimal(1_000_000_000),
    "млрд.": Decimal(1_000_000_000),
}

DASHES = {"-", "—", "–", "−", "x", "х", ""}


@dataclass(frozen=True)
class MoneyToken:
    """Найденная сумма с позицией в тексте."""

    raw: str
    value: Decimal
    start: int
    end: int

    @property
    def has_kopecks(self) -> bool:
        return self.value != self.value.to_integral_value()


def _to_decimal(raw: str) -> Decimal | None:
    s = raw.strip()
    if not s or s in DASHES:
        return None
    s = re.sub(rf"[{SPACE[1:-1]}]", "", s)
    # Русская бухгалтерская запись «123 428-57»: дефис как десятичный разделитель.
    dash_dec = re.fullmatch(r"(\d+)-(\d{2})", s)
    if dash_dec:
        s = f"{dash_dec.group(1)}.{dash_dec.group(2)}"
    if "," in s and "." in s:
        # Последний разделитель — десятичный.
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return Decimal(s)
    except InvalidOperation:
        return None


def parse_money(text: str) -> Decimal | None:
    """Разобрать одну сумму. Возвращает None для прочерков и мусора."""
    if text is None:
        return None
    value = _to_decimal(text)
    return value


def parse_money_with_units(text: str) -> Decimal | None:
    """Разобрать сумму с учётом множителей: «24 тыс. руб.» → 24000."""
    prepared = prepare(text).strip()
    if prepared in DASHES:
        return None
    match = MONEY_WITH_UNIT_RE.fullmatch(prepared)
    if not match:
        return parse_money(prepared)
    value = _to_decimal(match.group("num"))
    if value is None:
        return None
    mult = (match.group("mult") or "").lower()
    if mult in MULTIPLIERS:
        value *= MULTIPLIERS[mult]
    # В десятичном представлении суммы в рублях обычно 2 знака.
    return value


def find_money(text: str, min_value: Decimal = Decimal(0)) -> list[MoneyToken]:
    """Все суммы в тексте (без множителей, только как написано)."""
    prepared = prepare(text)
    out: list[MoneyToken] = []
    for match in MONEY_RE.finditer(prepared):
        raw = match.group()
        value = _to_decimal(raw)
        if value is None or value < min_value:
            continue
        out.append(MoneyToken(raw=raw, value=value, start=match.start(), end=match.end()))
    return out


_QTY_RE = re.compile(r"^\s*(\d+(?:[.,]\d+)?)\s*$")


def parse_qty(text: str) -> Decimal | None:
    """Количество: целое или дробное; прочерк → None."""
    if text is None:
        return None
    s = prepare(text).strip()
    if not s or s in DASHES:
        return None
    match = _QTY_RE.match(s)
    if not match:
        return None
    return _to_decimal(match.group(1))


VAT_RE = re.compile(r"(?:НДС|ндс)\s*(\d{1,2})\s*%")
VAT_INCLUDED_RE = re.compile(r"в\s*(?:том\s*числе|т\.\s*ч\.)\s*НДС", re.IGNORECASE)


def vat_rate(text: str, default: Decimal = Decimal("0.20")) -> Decimal | None:
    """Ставка НДС, упомянутая в тексте («в т.ч. НДС 20%»)."""
    match = VAT_RE.search(prepare(text))
    if not match:
        return default
    try:
        return Decimal(match.group(1)) / Decimal(100)
    except InvalidOperation:
        return default


def vat_from_gross(gross: Decimal, rate: Decimal) -> Decimal:
    """НДС из суммы «в том числе»: gross * rate / (1 + rate)."""
    if rate <= 0:
        return Decimal(0)
    return (gross * rate / (Decimal(1) + rate)).quantize(Decimal("0.01"))


def q2(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"))
