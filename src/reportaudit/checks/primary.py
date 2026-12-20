"""Сверки финансовой таблицы с приложенными первичными документами.

Основная часть замечаний в комплектах — не про таблицу, а про то, что к ней
приложено: нет платёжного поручения, сумма не совпадает со счётом, табель
оформлен за другой месяц, в пояснительном письме другая сумма. Эти проверки
сопоставляют строки таблицы с конкретными страницами-документами.
"""

from __future__ import annotations

import re
from decimal import Decimal

from ..audit import AuditContext, document_period
from ..extract.primary import (
    ACCOUNTING_NOTE,
    ACT,
    EXPLANATORY,
    INVOICE,
    INVOICE_OFFER,
    KIND_LABEL,
    PAYMENT_ORDER,
    TIMESHEET,
    UPD,
    PrimaryDoc,
    anchors_for,
)
from ..findings import CheckResult, Evidence, Finding, money
from ..model import Document
from ..norm.ru import normalize, prepare

TOLERANCE = Decimal("0.01")

_PP_REF_RE = re.compile(r"п\s*/\s*п\s*№?\s*(\d{2,6})", re.IGNORECASE)
_INVOICE_REF_RE = re.compile(r"сч(?:[её]т)?\s*\.?\s*№\s*([\w\-/]{3,})", re.IGNORECASE)
_OFFER_REF_RE = re.compile(r"оферт\w*\s*№\s*([\w\-/]{4,})", re.IGNORECASE)
_ACT_REF_RE = re.compile(r"акт\s*№\s*(\d{1,6})", re.IGNORECASE)
_DOC_NUMBER_RE = re.compile(r"№\s*([\w\-/]{3,})")


def _ev(doc: Document, primary: PrimaryDoc, label: str) -> Evidence:
    anchor = anchors_for(doc, primary)
    return Evidence(
        doc_id=doc.doc_id,
        doc_name=doc.name,
        role=doc.grouped_as,
        page=primary.page,
        quote=anchor.quote,
        bbox=anchor.bbox,
        label=label,
    )


def _docs_of(ctx: AuditContext, *kinds: str) -> list[PrimaryDoc]:
    if ctx.primary is None:
        return []
    return [d for d in ctx.primary if d.kind in kinds]


def check_primary_present(ctx: AuditContext) -> CheckResult:
    """Упомянутые в таблице документы действительно приложены."""
    result = CheckResult(check_id="C27_PRIMARY_PRESENT", subject="Наличие первичных документов")
    if ctx.fin is None or ctx.primary is None:
        result.skipped_reason = "Нужны финансовая таблица и первичные документы"
        return result

    payments = {d.number for d in _docs_of(ctx, PAYMENT_ORDER) if d.number}
    acts = {d.number for d in _docs_of(ctx, ACT, UPD) if d.number}
    invoices = {d.number for d in _docs_of(ctx, INVOICE, INVOICE_OFFER) if d.number}

    checked = 0
    for row in ctx.fin.rows:
        docs_text = row.docs or ""
        for ref in _PP_REF_RE.findall(docs_text):
            checked += 1
            if _number_present(ref, payments):
                continue
            result.findings.append(
                Finding(
                    check_id=result.check_id,
                    category="unconfirmed",
                    title=f"Платёжное поручение № {ref} не приложено к отчёту",
                    explanation=(
                        f"В строке {row.number} финансовой таблицы указано платёжное поручение "
                        f"№ {ref}, но среди приложенных документов такого поручения нет. "
                        f"Расход без подтверждающего документа не может быть принят."
                    ),
                    severity="high",
                    confidence=0.65,
                    evidence=[
                        Evidence(
                            doc_id=ctx.fin_doc.doc_id,
                            doc_name=ctx.fin_doc.name,
                            role=ctx.fin_doc.grouped_as,
                            page=row.anchor.page,
                            quote=row.docs[:200],
                            bbox=row.anchor.bbox,
                            label=f"строка {row.number}",
                        )
                    ],
                    values={"payment_order": ref, "row": row.number},
                )
            )
        for ref in _ACT_REF_RE.findall(docs_text):
            checked += 1
            if _number_present(ref, acts):
                continue
            result.findings.append(
                Finding(
                    check_id=result.check_id,
                    category="unconfirmed",
                    title=f"Акт № {ref} не приложен к отчёту",
                    explanation=(
                        f"Строка {row.number} ссылается на акт № {ref}, но такого документа "
                        f"среди приложений нет."
                    ),
                    severity="medium",
                    confidence=0.6,
                    evidence=[Evidence(ctx.fin_doc.doc_id, ctx.fin_doc.name, ctx.fin_doc.grouped_as,
                                       row.page, row.docs, row.anchor.bbox, f"Строка {row.number}")],
                    values={"act": ref, "row": row.number},
                )
            )
    if checked == 0:
        result.skipped_reason = "В таблице нет ссылок на первичные документы"
        return result
    result.ok = not result.findings
    return result


def _number_present(reference: str, numbers: set[str]) -> bool:
    """Сравнение номеров с учётом ведущих нулей и разделителей."""
    ref = re.sub(r"[^0-9A-Za-zА-Яа-я]", "", reference).upper()
    for number in numbers:
        candidate = re.sub(r"[^0-9A-Za-zА-Яа-я]", "", number).upper()
        if not candidate:
            continue
        if candidate == ref or candidate.lstrip("0") == ref.lstrip("0"):
            return True
    return False


def check_primary_amount(ctx: AuditContext) -> CheckResult:
    """Сумма фактических затрат в строке совпадает с приложенным документом.

    Связка идёт по конкретному типу реквизита: «Акт № 10937» ищет акт с этим
    номером, «счёт № 11095» — счёт. Так исключаются ложные связки, когда в
    строке перечислены сразу пять номеров.
    """
    result = CheckResult(check_id="C28_PRIMARY_AMOUNT", subject="Сверка сумм таблицы и первички")
    if ctx.fin is None or ctx.primary is None:
        result.skipped_reason = "Нужны финансовая таблица и первичные документы"
        return result

    by_kind: dict[str, dict[str, PrimaryDoc]] = {}
    for doc in ctx.primary:
        if doc.number and doc.amount is not None:
            by_kind.setdefault(doc.kind, {})[doc.number] = doc
    if not by_kind:
        result.skipped_reason = "Приложенные документы не распознаны"
        return result

    checked = 0
    for row in ctx.fin.rows:
        if row.fact_cost is None:
            continue
        docs_text = row.docs or ""
        pairs: list[tuple[str, PrimaryDoc]] = []
        for ref in _ACT_REF_RE.findall(docs_text):
            for kind in (ACT, UPD):
                doc = by_kind.get(kind, {}).get(ref)
                if doc is not None:
                    pairs.append((kind, doc))
                    break
        for ref in _INVOICE_REF_RE.findall(docs_text):
            doc = by_kind.get(INVOICE, {}).get(ref)
            if doc is not None:
                pairs.append((INVOICE, doc))
        if not pairs:
            continue
        # Сумма акта отражает стоимость оказанных услуг. Счёт может включать аванс.
        acts = [(k, d) for k, d in pairs if k in (ACT, UPD)]
        if acts:
            pairs = acts
        unique = {(kind, doc.number): doc for kind, doc in pairs}
        if len(unique) != 1:
            continue
        doc = next(iter(unique.values()))
        checked += 1
        if abs(doc.amount - row.fact_cost) <= TOLERANCE:
            continue
        result.findings.append(
            Finding(
                check_id=result.check_id,
                category="amount_mismatch",
                title=(
                    f"Сумма в строке {row.number} не совпадает с приложенным документом "
                    f"({KIND_LABEL.get(doc.kind, 'документ')} № {doc.number})"
                ),
                explanation=(
                    f"В строке {row.number} фактических затрат указано {money(row.fact_cost)}, "
                    f"а в приложенном документе «{doc.label}» — {money(doc.amount)}. "
                    f"Разница {money(abs(doc.amount - row.fact_cost))}."
                ),
                severity="high",
                confidence=0.8,
                evidence=[
                    Evidence(
                        doc_id=ctx.fin_doc.doc_id,
                        doc_name=ctx.fin_doc.name,
                        role=ctx.fin_doc.grouped_as,
                        page=row.anchor.page,
                        quote=row.anchor.quote,
                        bbox=row.anchor.bbox,
                        label=f"строка {row.number}",
                    ),
                    _ev(ctx.fin_doc, doc, f"{KIND_LABEL.get(doc.kind, 'документ')} № {doc.number}"),
                ],
                values={
                    "row": row.number,
                    "table_amount": str(row.fact_cost),
                    "document_amount": str(doc.amount),
                },
            )
        )
    if checked == 0:
        result.skipped_reason = "Не удалось связать строки таблицы с документами"
        return result
    result.ok = not result.findings
    return result


def check_timesheet_period(ctx: AuditContext) -> CheckResult:
    """Табель учёта рабочего времени оформлен за отчётный период."""
    result = CheckResult(check_id="C29_TIMESHEET_PERIOD", subject="Табель: отчётный период")
    timesheets = _docs_of(ctx, TIMESHEET)
    if not timesheets:
        result.skipped_reason = "Табели не найдены"
        return result

    period = document_period(ctx.fin_doc) or ctx.period
    if period is None or period.start is None:
        result.skipped_reason = "Отчётный период не определён"
        return result

    checked = 0
    for doc in timesheets:
        if doc.period is None or doc.period.start is None:
            continue
        checked += 1
        if doc.period.start.month == period.start.month:
            continue
        result.findings.append(
            Finding(
                check_id=result.check_id,
                category="period_mismatch",
                title="Табель учёта рабочего времени оформлен за другой период",
                explanation=(
                    f"В финансовом отчёте за {period.label} приложен табель за "
                    f"{doc.period.label} (стр. {doc.page}). Табель должен подтверждать "
                    f"затраты отчётного периода."
                ),
                severity="high",
                confidence=0.8,
                evidence=[_ev(ctx.fin_doc, doc, "табель учёта рабочего времени")],
                values={"report_period": period.to_dict(), "timesheet_period": doc.period.to_dict()},
            )
        )
    if checked == 0:
        result.skipped_reason = "Период табеля не определён"
        return result
    result.ok = not result.findings
    return result


def check_primary_references(ctx: AuditContext) -> CheckResult:
    """Номера счетов-оферт из таблицы есть среди приложенных документов."""
    result = CheckResult(check_id="C30_PRIMARY_REFS", subject="Реквизиты приложенных счетов")
    if ctx.fin is None or ctx.primary is None:
        result.skipped_reason = "Нужны финансовая таблица и первичные документы"
        return result

    attached = {n for d in _docs_of(ctx, INVOICE_OFFER) if (n := d.number)}
    referenced: dict[str, str] = {}
    for row in ctx.fin.rows:
        for ref in _OFFER_REF_RE.findall(row.docs or ""):
            referenced.setdefault(ref, row.number)
    if not referenced or not attached:
        result.skipped_reason = "Счета-оферты не распознаны"
        return result

    missing = [ref for ref in referenced if not _number_present(ref, attached)]
    if missing and len(missing) == len(referenced):
        row_number = referenced[missing[0]]
        result.findings.append(
            Finding(
                check_id=result.check_id,
                category="id_mismatch",
                title="Приложенный счёт-оферта не соответствует указанному в таблице",
                explanation=(
                    f"Финансовая таблица ссылается на счёт-оферту "
                    f"{', '.join('№ ' + r for r in missing)}, а среди приложенных документов "
                    f"такого счёта нет (есть: {', '.join('№ ' + a for a in sorted(attached))})."
                ),
                severity="high",
                confidence=0.7,
                evidence=[
                    _ev(ctx.fin_doc, doc, "счёт-оферта")
                    for doc in _docs_of(ctx, INVOICE_OFFER)[:2]
                ],
                values={"referenced": missing, "attached": sorted(attached), "row": row_number},
            )
        )
    result.ok = not result.findings
    return result


def check_explanatory_amount(ctx: AuditContext) -> CheckResult:
    """Сумма в пояснительном письме встречается в финансовой таблице."""
    result = CheckResult(check_id="C31_EXPLANATORY", subject="Пояснительное письмо")
    letters = _docs_of(ctx, EXPLANATORY)
    if not letters or ctx.fin is None:
        result.skipped_reason = "Пояснительное письмо не найдено"
        return result

    table_amounts = {row.fact_cost for row in ctx.fin.rows if row.fact_cost is not None}
    if not table_amounts:
        result.skipped_reason = "Суммы финансовой таблицы не извлечены"
        return result

    for letter in letters:
        if letter.amount is None:
            continue
        if any(abs(letter.amount - value) <= TOLERANCE for value in table_amounts):
            continue
        result.findings.append(
            Finding(
                check_id=result.check_id,
                category="amount_mismatch",
                title="Сумма в пояснительном письме не соответствует финансовой таблице",
                explanation=(
                    f"В пояснительном письме указана сумма {money(letter.amount)}, "
                    f"а в финансовой таблице такой суммы нет. Пояснения должны "
                    f"относиться к фактическим затратам отчётного периода."
                ),
                severity="medium",
                confidence=0.6,
                evidence=[_ev(ctx.fin_doc, letter, "пояснительное письмо")],
                values={"letter_amount": str(letter.amount)},
            )
        )
    result.ok = not result.findings
    return result


_NOTE_DATE_RE = re.compile(r"бух\.?\s*справк\w*\s*от\s*([\d.]{8,10})", re.IGNORECASE)
_PURPOSE_INVOICE_RE = re.compile(r"сч(?:[её]т)?\s*\.?\s*№\s*([\w\-/]{3,})", re.IGNORECASE)


def check_note_date(ctx: AuditContext) -> CheckResult:
    """Дата бухгалтерской справки в таблице совпадает с самой справкой."""
    result = CheckResult(check_id="C33_NOTE_DATE", subject="Реквизиты бухгалтерской справки")
    notes = _docs_of(ctx, ACCOUNTING_NOTE)
    if not notes or ctx.fin is None:
        result.skipped_reason = "Бухгалтерская справка не найдена"
        return result
    note = next((n for n in notes if n.doc_date is not None), None)
    if note is None:
        result.skipped_reason = "Дата бухгалтерской справки не определена"
        return result

    checked = 0
    from ..norm.dates import parse_date

    # Одна и та же справка указывается в нескольких строках: замечание
    # агрегируется, иначе один дефект превращается в шесть находок.
    mismatches: dict = {}
    for row in ctx.fin.rows:
        match = _NOTE_DATE_RE.search(row.docs or "")
        if not match:
            continue
        declared = parse_date(match.group(1))
        if declared is None:
            continue
        checked += 1
        if declared == note.doc_date:
            continue
        mismatches.setdefault(declared, []).append(row.number)

    for declared, rows in mismatches.items():
        result.findings.append(
            Finding(
                check_id=result.check_id,
                category="id_mismatch",
                title="В реквизитах строк указана неверная дата бухгалтерской справки",
                explanation=(
                    f"В реквизитах строк {', '.join(rows)} указано «Бух. справка от "
                    f"{declared:%d.%m.%Y}», а приложенная бухгалтерская справка "
                    f"(стр. {note.page}) датирована {note.doc_date:%d.%m.%Y}."
                ),
                severity="medium",
                confidence=0.7,
                evidence=[_ev(ctx.fin_doc, note, "бухгалтерская справка")],
                values={
                    "rows": rows,
                    "declared_date": declared.isoformat(),
                    "document_date": note.doc_date.isoformat(),
                },
            )
        )
    if checked == 0:
        result.skipped_reason = "В таблице нет ссылок на бухгалтерскую справку"
        return result
    result.ok = not result.findings
    return result


def check_purpose_invoice(ctx: AuditContext) -> CheckResult:
    """Счёт из назначения платежа действительно есть в комплекте."""
    result = CheckResult(check_id="C34_PURPOSE_INVOICE", subject="Счёт в назначении платежа")
    orders = _docs_of(ctx, PAYMENT_ORDER)
    if not orders or ctx.fin_doc is None:
        result.skipped_reason = "Платёжные поручения не найдены"
        return result

    # Упоминание номера в самом платеже не подтверждает наличие счёта.
    known = {re.sub(r"\W", "", d.number).lstrip("0") for d in _docs_of(ctx, INVOICE, INVOICE_OFFER)
             if d.number}

    checked = 0
    for order in orders:
        purpose = order.purpose or ""
        match = _PURPOSE_INVOICE_RE.search(purpose)
        if not match or len(match[1]) > 14:
            continue
        if order.doc_date and ctx.period and ctx.period.start and order.doc_date < ctx.period.start:
            continue  # Платёж целиком за прошлый период проверяет C18.
        checked += 1
        number = re.sub(r"[^0-9A-Za-zА-Яа-я]", "", match.group(1)).lstrip("0")
        if number in known:
            continue
        result.findings.append(
            Finding(
                check_id=result.check_id,
                category="unconfirmed",
                title=f"В назначении платежа указан счёт № {match.group(1)}, которого нет в отчёте",
                explanation=(
                    f"Платёжное поручение № {order.number} (стр. {order.page}) содержит ссылку "
                    f"на счёт № {match.group(1)}, но такой счёт к отчёту не приложен. "
                    f"Расход нельзя проверить без первичного документа."
                ),
                severity="medium",
                confidence=0.6,
                evidence=[_ev(ctx.fin_doc, order, "платёжное поручение")],
                values={"payment_order": order.number, "invoice": match.group(1)},
            )
        )
    if checked == 0:
        result.skipped_reason = "В назначении платежей нет ссылок на счета"
        return result
    result.ok = not result.findings
    return result


def check_invoice_payment(ctx: AuditContext) -> CheckResult:
    """К приложенному счёту есть платёжное поручение на его оплату."""
    result = CheckResult(check_id="C39_INVOICE_PAYMENT", subject="Оплата приложенных счетов")
    invoices = _docs_of(ctx, INVOICE)
    orders = _docs_of(ctx, PAYMENT_ORDER)
    if not invoices or not orders:
        result.skipped_reason = "Счета или платёжные поручения не распознаны"
        return result

    paid: set[str] = set()
    for order in orders:
        for match in _PURPOSE_INVOICE_RE.finditer(order.purpose or ""):
            paid.add(re.sub(r"[^0-9A-Za-zА-Яа-я]", "", match.group(1)).lstrip("0"))

    checked = 0
    for invoice in invoices:
        if not invoice.number:
            continue
        checked += 1
        number = re.sub(r"[^0-9A-Za-zА-Яа-я]", "", invoice.number).lstrip("0")
        if number in paid:
            continue
        result.findings.append(
            Finding(
                check_id=result.check_id,
                category="unconfirmed",
                title=f"К счёту № {invoice.number} не приложено платёжное поручение",
                explanation=(
                    f"В финансовом отчёте приложен счёт № {invoice.number} "
                    f"(стр. {invoice.page}) на сумму {money(invoice.amount)}, но ни одно "
                    f"платёжное поручение в отчёте на этот счёт не ссылается. "
                    f"Расход не подтверждён оплатой."
                ),
                severity="high",
                confidence=0.65,
                evidence=[_ev(ctx.fin_doc, invoice, f"счёт № {invoice.number}")],
                values={"invoice": invoice.number, "amount": str(invoice.amount)},
            )
        )
    if checked == 0:
        result.skipped_reason = "Номера счетов не распознаны"
        return result
    result.ok = not result.findings
    return result


ALL_PRIMARY_CHECKS = (
    check_primary_present,
    check_primary_amount,
    check_timesheet_period,
    check_primary_references,
    check_explanatory_amount,
    check_note_date,
    check_purpose_invoice,
    check_invoice_payment,
)
