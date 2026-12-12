"""Сборка данных аудита: что удалось извлечь из каждого документа комплекта."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .extract.documents import (
    ActData,
    Calculation,
    FinTable,
    Invoice,
    extract_act,
    extract_calculation,
    extract_fin_table,
    extract_invoice,
)
from .model import Document, Package
from .norm.dates import Period, parse_period
from .norm.ru import normalize, prepare


@dataclass
class AuditContext:
    """Извлечённые данные комплекта, готовые для проверок."""

    package: Package
    contract: Document | None = None
    calc: Calculation | None = None
    act_doc: Document | None = None
    act: ActData | None = None
    fin_doc: Document | None = None
    fin: FinTable | None = None
    primary: list | None = None
    inv_doc: Document | None = None
    inv: Invoice | None = None
    content_doc: Document | None = None
    contract_number: str = ""
    contract_price: object | None = None
    period: Period | None = None
    vision: object | None = None
    warnings: list[str] = field(default_factory=list)


def build_context(package: Package, vision: object | None = None) -> AuditContext:
    """Извлечь всё, что нужно для проверок, из документов комплекта."""
    ctx = AuditContext(package=package, vision=vision)

    ctx.contract = package.first("contract")
    if ctx.contract is not None:
        ctx.calc = extract_calculation(ctx.contract)
        if ctx.calc is not None:
            ctx.contract_number = _contract_number_from_calc_page(ctx.contract) or ""
            ctx.contract_price = ctx.calc.contract_price
        if not ctx.contract_number:
            ctx.contract_number = _contract_number_from_contract(ctx.contract)

    act_doc = package.first("act") or package.first("upd")
    if act_doc is not None:
        ctx.act_doc = act_doc
        ctx.act = extract_act(act_doc)
        if ctx.act is not None and not ctx.contract_number:
            ctx.contract_number = ctx.act.contract_number

    fin_doc = package.first("financial_report")
    if fin_doc is not None:
        ctx.fin_doc = fin_doc
        ctx.fin = extract_fin_table(fin_doc)
        try:
            from .extract.primary import extract_primary

            ctx.primary = extract_primary(fin_doc)
        except Exception:
            ctx.primary = []

    inv_doc = package.first("invoice")
    if inv_doc is not None:
        ctx.inv_doc = inv_doc
        ctx.inv = extract_invoice(inv_doc)
        if ctx.inv is not None and not ctx.contract_number:
            ctx.contract_number = ctx.inv.contract_number

    ctx.content_doc = package.first("content_report")

    ctx.period = _resolve_period(ctx)

    if ctx.calc is None:
        ctx.warnings.append("Калькуляция не найдена или не разобрана")
    if ctx.act is None:
        ctx.warnings.append("Акт/УПД не содержит таблицы позиций")
    if ctx.fin is None:
        ctx.warnings.append("Финансовая таблица не разобрана")
    return ctx


def _contract_number_from_contract(contract: Document) -> str:
    """Номер договора из его шапки."""
    flat = " ".join(prepare(contract.text[:4000]).split())
    match = re.search(
        r"договор[а-я]*\s+[^\n]{0,60}?(?:№|N[оo°]?)\s*([\wА-Яа-я\-/]{4,})", flat, re.IGNORECASE
    )
    if match:
        return match.group(1).strip(".,;")
    return ""


def _contract_number_from_calc_page(contract: Document) -> str:
    """В шапке калькуляции договор часто не указан — возвращаем пусто."""
    return ""


_MONTH_TITLE_RE = re.compile(r"за\s+([а-яё]+\s+20\d\d)", re.IGNORECASE)


def _resolve_period(ctx: AuditContext) -> Period | None:
    """Отчётный период комплекта: из акта, иначе из титулов отчётов."""
    if ctx.act is not None and ctx.act.period is not None:
        return ctx.act.period
    for doc in (ctx.fin_doc, ctx.content_doc):
        if doc is None:
            continue
        head = " ".join(prepare(doc.text[:2500]).split())
        match = _MONTH_TITLE_RE.search(head)
        if match:
            period = parse_period(match.group(1))
            if period is not None:
                return period
    if ctx.inv is not None and ctx.inv.period is not None:
        return ctx.inv.period
    return None


def document_period(doc: Document | None, limit: int = 2500) -> Period | None:
    """Отчётный период из титульной части документа."""
    if doc is None:
        return None
    head = " ".join(prepare(doc.text[:limit]).split())
    match = _MONTH_TITLE_RE.search(head)
    if match:
        return parse_period(match.group(1))
    return None


def doc_label(doc: Document | None, default: str = "документ") -> str:
    if doc is None:
        return default
    role_names = {
        "contract": "Договор",
        "content_report": "Содержательный отчёт",
        "financial_report": "Финансовый отчёт",
        "act": "Акт сдачи-приёмки",
        "upd": "УПД",
        "invoice": "Счёт на оплату",
    }
    return role_names.get(doc.grouped_as, default)


def normalize_name(text: str) -> str:
    return normalize(text).strip(" .;:")
