"""Сборка данных аудита: что удалось извлечь из каждого документа комплекта."""

from __future__ import annotations

import re
from collections import Counter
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
from .extract.tasks import TaskSet, extract_tasks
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
    tasks: TaskSet = field(default_factory=TaskSet)


def build_context(package: Package, vision: object | None = None) -> AuditContext:
    """Извлечь всё, что нужно для проверок, из документов комплекта."""
    ctx = AuditContext(package=package, vision=vision)
    ctx.tasks = extract_tasks(package)
    for doc in package.documents:
        ctx.warnings.extend(f"{doc.name} · {msg}" for msg in doc.warnings)
        if doc.grouped_as == "other" and not doc.records:
            ctx.warnings.append(f"{doc.name} · роль документа не определена")

    ctx.contract = package.first("contract")
    if ctx.contract is not None:
        ctx.calc = extract_calculation(ctx.contract)
        if ctx.calc is not None:
            ctx.contract_price = ctx.calc.contract_price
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
        except Exception as exc:
            ctx.primary = []
            ctx.warnings.append(f"Не удалось извлечь первичные документы ({exc})")

    inv_doc = package.first("invoice")
    if inv_doc is not None:
        ctx.inv_doc = inv_doc
        ctx.inv = extract_invoice(inv_doc)
        if ctx.inv is not None and not ctx.contract_number:
            ctx.contract_number = ctx.inv.contract_number

    ctx.content_doc = package.first("content_report")

    ctx.period = _resolve_period(ctx)

    if ctx.contract and ctx.calc is None:
        ctx.warnings.append("Калькуляция не найдена или не разобрана")
    if ctx.act_doc and (ctx.act is None or not ctx.act.items):
        ctx.warnings.append("Акт/УПД не содержит таблицы позиций")
    if ctx.fin_doc and ctx.fin is None:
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


_MONTH_TITLE_RE = re.compile(r"за\s+([а-яё]+\s+20\d\d)", re.IGNORECASE)


def _resolve_period(ctx: AuditContext) -> Period | None:
    """Большинство источников. При равенстве приоритет у титула отчёта."""
    candidates = [document_period(ctx.fin_doc), document_period(ctx.content_doc),
                  ctx.act.period if ctx.act else None, ctx.inv.period if ctx.inv else None]
    periods = [p for p in candidates if p and p.start]
    periods = [p for p in periods if not p.year_inferred] or periods
    votes = Counter((p.start.year, p.start.month) for p in periods)
    return max(periods, key=lambda p: votes[p.start.year, p.start.month], default=None)


def document_period(doc: Document | None, limit: int = 2500) -> Period | None:
    """Отчётный период из титульной части документа."""
    if doc is None:
        return None
    head = " ".join(prepare((doc.pages[0].text if doc.pages else doc.text)[:limit]).split())
    match = _MONTH_TITLE_RE.search(head)
    if match:
        return parse_period(match.group(1))
    if match := re.search(r"(?:период|за период)\s*[:\-]?\s*(.{15,60})", head, re.I):
        return parse_period(match[1])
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
