"""Первичные документы внутри финансового отчёта.

Финансовый отчёт — это не одна таблица, а таблица плюс десятки приложенных
документов: табели, платёжные поручения, счета-оферты, акты, бухгалтерские
справки, пояснительные письма. Замечания эталонной разметки адресованы именно
им («на с. 7 приложено платёжное поручение по зарплате за октябрь»), поэтому
страницы нужно сегментировать по типам и извлекать реквизиты каждого
экземпляра.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from ..model import Anchor, Document
from ..norm.dates import MONTH_NAME, Period, dates_in, find_periods, month_bounds, parse_date
from ..norm.money import parse_money
from ..norm.ru import normalize, prepare

# Типы первичных документов.
TIMESHEET = "timesheet"
PAYMENT_ORDER = "payment_order"
INVOICE_OFFER = "invoice_offer"
INVOICE = "invoice"
ACT = "act"
UPD = "upd"
ACCOUNTING_NOTE = "accounting_note"
EXPLANATORY = "explanatory"
CALCULATION_SHEET = "calculation_sheet"
UNKNOWN = "unknown"

KIND_LABEL = {
    TIMESHEET: "табель учёта рабочего времени",
    PAYMENT_ORDER: "платёжное поручение",
    INVOICE_OFFER: "счёт-оферта",
    INVOICE: "счёт на оплату",
    ACT: "акт сдачи-приёмки",
    UPD: "УПД",
    ACCOUNTING_NOTE: "бухгалтерская справка",
    EXPLANATORY: "пояснительное письмо",
    CALCULATION_SHEET: "расчёт стоимости",
    UNKNOWN: "документ",
}


@dataclass
class PrimaryDoc:
    """Один приложенный первичный документ (страница или группа страниц)."""

    kind: str
    page: int
    pages: list[int] = field(default_factory=list)
    number: str = ""
    doc_date: date | None = None
    amount: Decimal | None = None
    period: Period | None = None
    purpose: str = ""
    refs: dict[str, str] = field(default_factory=dict)
    quote: str = ""

    @property
    def label(self) -> str:
        name = KIND_LABEL.get(self.kind, "документ")
        parts = [name]
        if self.number:
            parts.append(f"№ {self.number}")
        if self.doc_date:
            parts.append(f"от {self.doc_date:%d.%m.%Y}")
        return " ".join(parts)

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "label": self.label,
            "pages": self.pages or [self.page],
            "number": self.number,
            "date": self.doc_date.isoformat() if self.doc_date else None,
            "amount": str(self.amount) if self.amount is not None else None,
            "period": self.period.to_dict() if self.period else None,
            "purpose": self.purpose[:200],
            "refs": self.refs,
        }


_SIGNATURES = (
    (TIMESHEET, r"унифицированн\w*\s+форм\w*\s*№?\s*т-?13|табель\s+учета\s+рабочего\s+времени"),
    (PAYMENT_ORDER, r"0401060|платежное\s+поручение"),
    (ACCOUNTING_NOTE, r"бухгалтерская\s+справка"),
    (EXPLANATORY, r"пояснительное\s+письмо|пояснительная\s+записка"),
    (INVOICE_OFFER, r"счет-?оферт"),
    (UPD, r"универсальн\w*\s+передаточн\w*|упд"),
    (INVOICE, r"счет\s+на\s+оплату"),
    (ACT, r"акт\s+сдачи-?приемки"),
    (CALCULATION_SHEET, r"расчет\s+стоимости|по\s+указанной\s+заявке\s+был\s+произведен\s+расчет"),
)

_NUMBER_PATTERNS = {
    PAYMENT_ORDER: re.compile(r"поручение\s*(?:№|n[оo°]?)?\s*(\d{2,6})", re.IGNORECASE),
    INVOICE: re.compile(r"сч[её]т\s*на\s*оплату\s*(?:№|n[оo°]?)\s*([\w\-/]+)", re.IGNORECASE),
    INVOICE_OFFER: re.compile(r"оферт\w*\s*(?:№|n[оo°]?)\s*([\w\-/]+)\s*от\s*([\d.]{8,10})", re.IGNORECASE),
    ACT: re.compile(r"акт\s+сдачи-?приемки\s*(?:№|n[оo°]?)\s*(\d{1,6})\s*от\s*([\d.]{8,10})", re.IGNORECASE),
    UPD: re.compile(r"сч[её]т[ -]?фактура\s*№\s*([\w\-/]+)\s*от\s*([\d.]{8,10})", re.IGNORECASE),
}

_AMOUNT_PATTERNS = tuple(re.compile(
    label + r"[:\s]*(\d+(?:[ \u00a0]\d{3})*[.,-]\d{2})(?!\d)", re.IGNORECASE
) for label in (r"(?:всего|итого) к оплате", r"\bитого", r"\bсумма платежа"))

_PURPOSE_RE = re.compile(
    r"(?:назначение\s+платежа|наз\.\s*пл\.?)\s*[:\s]*(.{20,400})", re.IGNORECASE
)
_SERVICE_PERIOD_RE = re.compile(
    r"за\s+((?:январ|феврал|март|апрел|ма[йя]|июн|июл|август|сентябр|октябр|ноябр|декабр)[а-я]*"
    r"(?:\s*[-–]\s*(?:январ|феврал|март|апрел|ма[йя]|июн|июл|август|сентябр|октябр|ноябр|декабр)[а-я]*)?"
    r"\s*(?:20\d\d)?)",
    re.IGNORECASE,
)
_APPLICATION_RE = re.compile(r"заявк[а-я]*\s*№\s*(\d+)", re.IGNORECASE)
_ACCOUNT_RE = re.compile(r"сч[её]т[уа]?\s*№\s*([\w\-/]+)", re.IGNORECASE)


def _page_text(doc: Document, page_number: int) -> str:
    page = doc.page(page_number)
    return " ".join(prepare(page.text).split()) if page else ""


_HEAD_PATTERNS = (
    (ACCOUNTING_NOTE, r"бухгалтерская\s+справка"),
    (EXPLANATORY, r"пояснительное\s+письмо|пояснительная\s+записка"),
    (PAYMENT_ORDER, r"платежное\s+поручение|0401060"),
    (TIMESHEET, r"унифицированн\w*\s+форм\w*\s*№?\s*т-?13|табель\s+учета\s+рабочего\s+времени"),
    (UPD, r"универсальн\w*\s+передаточн|счет-?фактура\s*(?:и|№)"),
    (ACT, r"акт\s+сдачи-?приемки\s*(?:№|n[оo°]?)"),
    (ACT, r"акт\s+сдачи-?приемки"),
    # Счёт на оплату идёт раньше счёт-оферты: последняя упоминается в нём
    # как основание, и поиск по шапке иначе выбирает неверный тип.
    (INVOICE, r"счет\s+на\s+оплату\s*(?:№|n[оo°]?)"),
    (INVOICE, r"внимание\s*[!.]?\s*оплата\s+данного\s+сч[её]та"),
    (INVOICE_OFFER, r"счет-?оферт\w*\s*№"),
    (CALCULATION_SHEET, r"по\s+указанной\s+заявке\s+был\s+произведен\s+расчет|расчет\s+стоимости"),
)


def classify_page(text: str) -> str:
    """Определить тип первичного документа.

    Сначала смотрим на шапку страницы: счёт на оплату может ссылаться на
    счёт-оферту, а бухгалтерская справка — упоминать табель, поэтому поиск по
    всему тексту даёт ложную типизацию.
    """
    head = normalize(text[:300])
    if "фактическ" in normalize(text[:800]) and "калькуляци" in normalize(text[:800]):
        return UNKNOWN
    for kind, pattern in _HEAD_PATTERNS:
        if re.search(pattern, head):
            return kind
    norm = normalize(text)
    for kind, pattern in _SIGNATURES:
        if re.search(pattern, norm):
            return kind
    return UNKNOWN


def segment(doc: Document) -> list[PrimaryDoc]:
    """Разбить финансовый отчёт на первичные документы по страницам."""
    if doc is None:
        return []
    docs: list[PrimaryDoc] = []
    current: PrimaryDoc | None = None

    for page in doc.pages:
        text = _page_text(doc, page.number)
        if not text:
            if current is not None:
                current.pages.append(page.number)
            continue
        kind = classify_page(text)
        if (current and current.kind == UPD and kind in (UNKNOWN, INVOICE_OFFER)
                and "всего к оплате" in normalize(text)):
            current.pages.append(page.number)
            values = _amount_candidates(text)
            if values:
                current.amount = max(values)
            continue
        # Продолжение документа: страница без собственных реквизитов формы.
        if kind == UNKNOWN and current is not None and current.kind in (TIMESHEET, ACT, UPD):
            current.pages.append(page.number)
            continue
        current = PrimaryDoc(
            kind=kind,
            page=page.number,
            pages=[page.number],
            quote=text[:300],
        )
        _fill(current, text)
        docs.append(current)
    return docs


def _fill(doc: PrimaryDoc, text: str) -> None:
    """Извлечь реквизиты из текста страницы по типу документа."""
    norm = normalize(text)

    if doc.kind == PAYMENT_ORDER:
        match = _NUMBER_PATTERNS[PAYMENT_ORDER].search(text)
        if match:
            doc.number = match.group(1)
        purpose = re.search(r"(оплата\s+по\s+сч.{2,220}?)(?:назначение|подписи|$)", text, re.I) or _PURPOSE_RE.search(text)
        if purpose:
            doc.purpose = purpose.group(1).strip()
    elif doc.kind in (INVOICE, INVOICE_OFFER, ACT, UPD):
        pattern = _NUMBER_PATTERNS.get(doc.kind)
        if pattern:
            match = pattern.search(text)
            if match:
                doc.number = match.group(1)
                if len(match.groups()) > 1 and match.group(2):
                    doc.doc_date = parse_date(match.group(2))
        if doc.kind == INVOICE and not doc.number:
            # Номер счёта встречается в теле документа, а не в шапке страницы.
            body = re.search(r"счет\s+на\s+оплату\s*(?:№|n[оo°]?)\s*([\w\-/]+)\s*от\s*([\d.]{8,10})", text, re.IGNORECASE)
            if body:
                doc.number = body.group(1)
                doc.doc_date = parse_date(body.group(2))
    elif doc.kind == ACCOUNTING_NOTE:
        match = _APPLICATION_RE.search(text)
        if match:
            doc.refs["application"] = match.group(1)

    if doc.doc_date is None and doc.kind != UPD:
        found = dates_in(text)
        if found:
            doc.doc_date = found[0][0]

    # В плоском тексте количество и цена могут слиться в одно число.
    # Например, «1 120 000,00» в таблице может означать 1 × 120 000.
    for pattern in _AMOUNT_PATTERNS:
        if match := pattern.search(norm):
            doc.amount = parse_money(match[1])
            # На одной строке могут стоять три колонки итога — база, НДС, сумма
            # с налогом. Переходим к последней только при выполнении равенства.
            pair = re.match(r"(?:\s+(\d+(?: \d{3})*[.,]\d{2}))\s+(\d+(?: \d{3})*[.,]\d{2})",
                            norm[match.end():])
            if pair and doc.amount is not None:
                vat, gross = map(parse_money, pair.groups())
                if vat is not None and gross is not None and doc.amount + vat == gross:
                    doc.amount = gross
            break
    if doc.amount is None and doc.kind in (INVOICE, INVOICE_OFFER, ACT, UPD,
                                            PAYMENT_ORDER, EXPLANATORY, CALCULATION_SHEET):
        candidates = [value for value in _amount_candidates(text) if 100 < value <= 50_000_000]
        if candidates:
            doc.amount = max(candidates)

    period_match = _SERVICE_PERIOD_RE.search(text)
    if period_match:
        doc.period = _period_from_phrase(period_match.group(1), doc.doc_date, text)
    if doc.period is None and doc.kind == TIMESHEET:
        doc.period = _timesheet_period(text)
        doc.doc_date = doc.period.end if doc.period else None
        table_id = re.search(r"табель\s*(?:№\s*)?([А-ЯA-Z0-9]{2,12}-\d{2,12})", text, re.I)
        if table_id:
            doc.number = table_id[1]

    account = _ACCOUNT_RE.search(text)
    if account:
        doc.refs["invoice"] = account.group(1)


def _amount_candidates(text: str) -> list[Decimal]:
    """Все денежные значения на странице."""
    values: list[Decimal] = []
    for match in re.finditer(r"\d{1,3}(?:[ \u00a0]\d{3})+[.,]\d{2}|\d{4,}[.,]\d{2}|\d+[.,]\d{2}", text):
        value = parse_money(match.group())
        if value is not None:
            values.append(value)
    for match in re.finditer(r"(\d{3,} \u00a0?\d{0,3})-\d{2}|(\d{3,})-\d{2}", text):
        value = parse_money(match.group())
        if value is not None:
            values.append(value)
    return values


def _period_from_phrase(phrase: str, doc_date: date | None, text: str) -> Period | None:
    """«за октябрь 2025», «за сентябрь-октябрь 2025», «за октябрь» → период."""
    norm = normalize(phrase).replace("ё", "е")
    year = None
    for token in norm.split():
        if token.isdigit() and len(token) == 4:
            year = int(token)
    if year is None:
        if doc_date is not None:
            year = doc_date.year
        else:
            years = re.findall(r"20\d\d", text)
            year = int(years[0]) if years else None
    if year is None:
        return None

    months: list[int] = []
    for token in re.split(r"[-–\s]+", norm):
        for month, name in MONTH_NAME.items():
            if len(token) >= 4 and token.startswith(name.rstrip("ьй")[:4]):
                months.append(month)
                break
    if not months:
        return None
    start_month = months[0]
    end_month = months[-1]
    start, _ = month_bounds(start_month, year)
    _, end = month_bounds(end_month, year)
    if end_month < start_month:  # переход через год
        end = month_bounds(end_month, year + 1)[1]
    label = MONTH_NAME[start_month] if start_month == end_month else f"{MONTH_NAME[start_month]}–{MONTH_NAME[end_month]}"
    return Period(start, end, f"{label} {year}", phrase)


def _timesheet_period(text: str) -> Period | None:
    """Период табеля: «Отчетный период с X по Y» или три даты в шапке."""
    match = re.search(r"отч[её]тный\s+период\s*с?\s*([\d.]{8,10})\s*по\s*([\d.]{8,10})", text, re.IGNORECASE)
    if match:
        start, end = parse_date(match.group(1)), parse_date(match.group(2))
        if start and end:
            return Period(start, end, f"{start:%d.%m.%Y}–{end:%d.%m.%Y}", match.group(0))
    header = re.split("учета рабочего времени|отметки о|оператор эдо", normalize(text), maxsplit=1)[0]
    found = [value for value, _start, _end in dates_in(header) if value.year >= 2020]
    if len(found) < 2:
        found = [value for value, _start, _end in dates_in(text[:600]) if value.year >= 2020]
    if len(found) >= 2:
        start, end = min(found), max(found)
        # Табель — это один месяц; всё, что длиннее двух, относится к реквизитам бланка.
        if start <= end and 20 <= (end - start).days <= 62:
            return Period(start, end, f"{start:%d.%m.%Y}–{end:%d.%m.%Y}", text[:80])
    return None


def extract_primary(doc: Document) -> list[PrimaryDoc]:
    """Все первичные документы финансового отчёта с якорями."""
    return segment(doc)


def anchors_for(doc: Document, primary: PrimaryDoc) -> Anchor:
    """Якорь на страницу первичного документа."""
    page = doc.page(primary.page)
    if page is None:
        return Anchor(primary.page, (0.0, 0.0, 0.0, 0.0), primary.quote)
    lines = page.lines
    line = lines[0] if lines else None
    bbox = (line.x0, line.y0, line.x1, line.y1) if line else (0.0, 0.0, page.width, page.height)
    return Anchor(primary.page, bbox, primary.quote[:200])
