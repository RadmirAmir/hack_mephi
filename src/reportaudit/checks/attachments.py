"""Проверки вложений финансового отчёта: табелей, платёжек, справок.

Финансовый отчёт — это не только таблица затрат, но и десятки приложенных
первичных документов. Типовые нарушения: приложен документ за другой период,
в справке разные номера заявок, в расчёт включена прибыль, которой нет в
договоре, отсутствует упомянутое платёжное поручение.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from ..audit import AuditContext, doc_label
from ..findings import CheckResult, Evidence, Finding, money
from ..model import Anchor, Document
from ..norm.dates import Period, dates_in, find_periods, month_bounds, month_names_in, MONTH_NAME
from ..norm.ids import skeleton
from ..norm.money import parse_money
from ..norm.ru import normalize, prepare

_YEAR_RE = re.compile(r"20\d\d")
_APPLICATION_RE = re.compile(r"заявк[а-я]*\s*№\s*([\w\-/]{1,12})", re.IGNORECASE)
_PAYMENT_RE = re.compile(r"п\s*/\s*п\s*№?\s*(\d{2,6})", re.IGNORECASE)
_PERIOD_LABEL_RE = re.compile(r"отч[её]тный\s+период[^0-9]{0,30}", re.IGNORECASE)


def _ev(doc: Document | None, page: int, quote: str, label: str) -> Evidence | None:
    if doc is None:
        return None
    line = None
    page_model = doc.page(page)
    if page_model is not None:
        for candidate in page_model.lines:
            if quote and quote[:40].lower() in candidate.text.lower():
                line = candidate
                break
    bbox = (line.x0, line.y0, line.x1, line.y1) if line else None
    return Evidence(
        doc_id=doc.doc_id,
        doc_name=doc.name,
        role=doc.grouped_as,
        page=page,
        quote=quote[:300],
        bbox=bbox,
        label=label,
    )


def _page_period(doc: Document, page_number: int, report_year: int) -> tuple[Period | None, str]:
    """Период, к которому относится приложенный документ на странице.

    Учитываются только явные указания периода — реквизит «отчётный период»
    и обороты «за <месяц>». Случайные месяцы из реквизитов бланка
    («утверждена постановлением от 5 января 2004 г.») игнорируются.
    """
    page = doc.page(page_number)
    if page is None:
        return None, ""
    text = prepare(page.text)

    def _acceptable(period: Period) -> bool:
        return bool(period.start) and period.start.year >= report_year - 1

    label_match = _PERIOD_LABEL_RE.search(text)
    if label_match:
        tail = text[label_match.start(): label_match.start() + 140]
        for period in find_periods(tail):
            if period.start and period.end and period.start != period.end and _acceptable(period):
                return period, tail.split("\n")[0][:160]

    service = re.search(
        r"за\s+((?:январ|феврал|март|апрел|ма[йя]|июн|июл|август|сентябр|октябр|ноябр|декабр)[а-я]*"
        r"(?:\s*[-–]\s*(?:январ|феврал|март|апрел|ма[йя]|июн|июл|август|сентябр|октябр|ноябр|декабр)[а-я]*)?"
        r"\s+20\d\d)",
        text,
        re.IGNORECASE,
    )
    if service:
        periods = find_periods(service.group(1))
        if periods and _acceptable(periods[0]):
            return periods[0], service.group(0)[:160]

    return None, ""


def check_attached_periods(ctx: AuditContext) -> CheckResult:
    """Приложенные первичные документы относятся к отчётному периоду."""
    result = CheckResult(check_id="C18_ATTACHED_PERIOD", subject="Вложения: период первичных документов")
    if ctx.fin_doc is None or ctx.period is None or ctx.period.start is None:
        result.skipped_reason = "Нужны финансовый отчёт и отчётный период"
        return result

    report_period = ctx.period
    checked = 0
    for page in ctx.fin_doc.pages:
        if page.number in (1,) or (ctx.fin and page.number in ctx.fin.pages):
            continue
        period, quote = _page_period(ctx.fin_doc, page.number, report_period.start.year)
        if period is None or period.end is None:
            continue
        checked += 1
        page_text = normalize(ctx.fin_doc.page(page.number).text)
        is_timesheet = "табель" in page_text
        # Табель должен относиться строго к отчётному периоду.
        # Платёжное поручение может закрывать счёт прошлого месяца — это нормальная
        # практика расчётов, поэтому для платёжек допускаем один предыдущий месяц.
        if is_timesheet:
            too_early = period.end < report_period.start
        else:
            earlier = report_period.start.month - 1 or 12
            earlier_year = report_period.start.year - (1 if report_period.start.month == 1 else 0)
            cutoff_start, _ = month_bounds(earlier, earlier_year)
            order = next((d for d in ctx.primary or [] if d.page == page.number and d.kind == "payment_order"), None)
            too_early = (period.end < cutoff_start or bool(order and order.doc_date
                         and order.doc_date < report_period.start and period.end < report_period.start))
        if too_early:
            result.findings.append(
                Finding(
                    check_id=result.check_id,
                    category="period_mismatch",
                    title=f"В финансовом отчёте приложен документ за другой период (стр. {page.number})",
                    explanation=(
                        f"Отчётный период комплекта — {report_period.label}, "
                        f"а приложенный на стр. {page.number} документ относится к периоду "
                        f"{period.label}. Первичный документ должен подтверждать расходы "
                        f"именно отчётного периода."
                    ),
                    severity="high",
                    confidence=0.7,
                    evidence=[e for e in [_ev(ctx.fin_doc, page.number, quote or page.text[:160], f"стр. {page.number}")] if e],
                    values={"report_period": report_period.to_dict(), "document_period": period.to_dict()},
                )
            )
    if checked == 0:
        result.skipped_reason = "Периоды вложений не определены"
        return result
    result.ok = not result.findings
    return result


def check_application_numbers(ctx: AuditContext) -> CheckResult:
    """В одном документе не должно быть разных номеров заявок."""
    result = CheckResult(check_id="C19_APPLICATION_IDS", subject="Номера заявок во вложениях")
    if ctx.fin_doc is None:
        result.skipped_reason = "Нужен финансовый отчёт"
        return result

    for page in ctx.fin_doc.pages:
        text = prepare(page.text)
        numbers = {skeleton(m.group(1)) for m in _APPLICATION_RE.finditer(text)}
        numbers.discard("")
        if len(numbers) < 2:
            continue
        found = sorted(numbers)
        first_match = _APPLICATION_RE.search(text)
        result.findings.append(
            Finding(
                check_id=result.check_id,
                category="id_mismatch",
                title=f"В документе указаны разные номера заявок (стр. {page.number})",
                explanation=(
                    f"На стр. {page.number} финансового отчёта встречаются номера заявок "
                    f"{', '.join('№ ' + n for n in found)}. Один документ должен ссылаться "
                    f"на одну заявку — иначе непонятно, к чему относится расход."
                ),
                severity="high",
                confidence=0.8,
                evidence=[e for e in [_ev(ctx.fin_doc, page.number, first_match.group(0) if first_match else "", "номер заявки")] if e],
                values={"application_numbers": found},
            )
        )
    result.ok = not result.findings
    return result


def check_profit_in_calculation(ctx: AuditContext) -> CheckResult:
    """В расчёте не должно быть прибыли, не предусмотренной договором."""
    result = CheckResult(check_id="C20_PROFIT_ITEM", subject="Прибыль в расчёте стоимости")
    if ctx.fin_doc is None:
        result.skipped_reason = "Нужен финансовый отчёт"
        return result

    contract_text = normalize(ctx.contract.text) if ctx.contract is not None else ""
    if "прибыл" in contract_text:
        result.skipped_reason = "Договор допускает прибыль в составе цены"
        return result

    for page in ctx.fin_doc.pages:
        text = prepare(page.text)
        match = re.search(r"прибыл[а-я]*\s*\(?\s*(\d{1,2})\s*%", text, re.IGNORECASE)
        if not match:
            continue
        amount = parse_money(match.group(0).split("%")[-1].strip()[:20])
        result.findings.append(
            Finding(
                check_id=result.check_id,
                category="extra_item",
                title=f"В расчёт стоимости включена прибыль ({match.group(1)}%), не предусмотренная договором",
                explanation=(
                    f"На стр. {page.number} финансового отчёта в расчёте стоимости указана "
                    f"прибыль {match.group(1)}%. Договор не предусматривает прибыль в составе "
                    f"цены, поэтому такая строка завышает фактически понесённые затраты."
                ),
                severity="high",
                confidence=0.8,
                evidence=[e for e in [_ev(ctx.fin_doc, page.number, match.group(0)[:120], "строка «Прибыль»")] if e],
                values={"profit_percent": match.group(1), "amount": str(amount)},
            )
        )
    result.ok = not result.findings
    return result


def check_missing_payment_orders(ctx: AuditContext) -> CheckResult:
    """Все упомянутые в таблице платёжные поручения приложены."""
    result = CheckResult(check_id="C21_PAYMENT_ORDERS", subject="Платёжные поручения в приложении")
    if ctx.fin_doc is None or ctx.fin is None:
        result.skipped_reason = "Нужны финансовый отчёт и его таблица"
        return result

    attached = set()
    for page in ctx.fin_doc.pages:
        if page.number <= 2:
            continue
        text = normalize(page.text)
        if "платежное поручение" in text or "платёжное поручение" in text or "0401060" in text:
            for match in _PAYMENT_RE.finditer(prepare(page.text)):
                attached.add(match.group(1))

    if not attached:
        result.skipped_reason = "Платёжные поручения в отчёте не найдены"
        return result

    missing: list[tuple[str, str]] = []
    for row in ctx.fin.rows:
        for match in _PAYMENT_RE.finditer(row.docs or ""):
            number_value = match.group(1)
            if number_value not in attached and number_value not in {n.lstrip("0") for n in attached}:
                missing.append((number_value, row.number))

    for number_value, row_number in missing:
        result.findings.append(
            Finding(
                check_id=result.check_id,
                category="unconfirmed",
                title=f"Платёжное поручение № {number_value} не приложено к отчёту",
                explanation=(
                    f"В строке {row_number} финансовой таблицы указано платёжное поручение "
                    f"№ {number_value}, но такое поручение в отчёте отсутствует. "
                    f"Расход без подтверждающего документа не может быть принят."
                ),
                severity="high",
                confidence=0.6,
                evidence=[e for e in [_ev(ctx.fin_doc, ctx.fin.page, f"п/п № {number_value}", f"строка {row_number}")] if e],
                values={"payment_order": number_value, "row": row_number},
            )
        )
    result.ok = not result.findings
    return result


def check_currency_rate(ctx: AuditContext) -> CheckResult:
    """При пересчёте валютных расходов должен быть указан курс."""
    result = CheckResult(check_id="C22_CURRENCY_RATE", subject="Курс валюты при пересчёте")
    if ctx.fin_doc is None:
        result.skipped_reason = "Нужен финансовый отчёт"
        return result

    text = prepare(ctx.fin_doc.text)
    norm = normalize(text)
    has_currency = any(token in norm for token in ("usd", "eur", "cny", "юан", "доллар", "евро", "валюте"))
    if not has_currency:
        result.skipped_reason = "Валютные расходы не обнаружены"
        return result
    if re.search(r"курс\w*\s*(?:цб|банка|валют|пересчета)?\s*[:=–-]?\s*\d+[.,]\d+|"
                 r"официальные курсы валют|единиц\w*\s+валюта\s+курс|"
                 r"(?:usd|cny|eur)\s*[=:]\s*\d+[.,]\d+", norm):
        result.ok = True
        return result

    first_page = next((p.number for p in ctx.fin_doc.pages if re.search(
        r"^(?:\d+\.\s*)?поручение на перевод иностранной валюты", normalize(p.text))),
        next((p.number for p in ctx.fin_doc.pages if "валют" in normalize(p.text)), 1))
    result.findings.append(
        Finding(
            check_id=result.check_id,
            category="unconfirmed",
            title="Не указан курс валюты при пересчёте расходов в рубли",
            explanation=(
                "В финансовом отчёте есть валютные расходы, но курс пересчёта в рубли "
                "не указан. Без курса невозможно проверить правильность рублёвой суммы."
            ),
            severity="medium",
            confidence=0.6,
            evidence=[e for e in [_ev(ctx.fin_doc, first_page, "валютные расходы", "курс не указан")] if e],
            values={},
        )
    )
    result.ok = False
    return result


ALL_ATTACHMENT_CHECKS = (
    check_attached_periods,
    check_application_numbers,
    check_profit_in_calculation,
    check_missing_payment_orders,
    check_currency_rate,
)
