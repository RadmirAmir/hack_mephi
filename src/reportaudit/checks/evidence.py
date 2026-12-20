"""Цитаты с координатами. Для PDF сохраняем исходный текст, включая ошибки OCR."""
from __future__ import annotations

import re

from ..findings import Evidence
from ..model import Document, Line
from ..norm.ru import normalize


def lines_at(doc: Document, page: int, lines: list[Line], label: str) -> Evidence:
    bbox = (min(l.x0 for l in lines), min(l.y0 for l in lines),
            max(l.x1 for l in lines), max(l.y1 for l in lines))
    return Evidence(doc.doc_id, doc.name, doc.grouped_as, page,
                    " ".join(l.text for l in lines)[:580], bbox, label)


def locate(doc: Document | None, pattern: str, label: str, page: int | None = None,
           after: int = 0, before: int = 0, start: int = 1) -> Evidence | None:
    if doc is None:
        return None
    regex = re.compile(pattern, re.I)
    for p in doc.pages:
        if p.number < start or (page and p.number != page):
            continue
        for i, line in enumerate(p.lines):
            if regex.search(normalize(line.text)):
                return lines_at(doc, p.number, p.lines[max(0, i-before):i+1+after], label)
    return None


def anchored(doc, anchor, label):
    if not (doc and anchor):
        return None
    return Evidence(doc.doc_id, doc.name, doc.grouped_as, anchor.page, anchor.quote, anchor.bbox, label)


def period_source(ctx):
    from ..norm.dates import MONTH_NAME
    if ctx.period and ctx.period.start:
        d = ctx.period.start
        pattern = rf"(?:за |период.*)(?:{MONTH_NAME[d.month][:4]}\w*\s+{d.year}|\d\d\.{d:%m.%Y})"
        for doc in (ctx.fin_doc, ctx.content_doc, ctx.act_doc):
            if found := locate(doc, pattern, "Отчётный период", page=1):
                return found
    return None


def amount_regex(value):
    whole, cents = f"{value:.2f}".split(".")
    return r"(?<!\d)" + r"\s*".join(whole) + r"[,.-]" + cents + r"(?!\d)"


def enrich(ctx, finding):
    """Дополняем старые правила точными местами сравнения с обеих сторон."""
    key = finding.check_id.split("_")[0]
    fin, ctr, act, report = ctx.fin_doc, ctx.contract, ctx.act_doc, ctx.content_doc
    evidence = finding.evidence
    if not evidence:
        return
    first = evidence[0]
    p = first.page
    extras = []
    if key in ("C18", "C25", "C29", "C26"):
        extras.append(period_source(ctx))
    if key == "C08":
        target = next((d for d in ctx.package.documents if d.doc_id == first.doc_id), None)
        period = finding.values["document_period"]
        month = int(period["start"][5:7])
        from ..norm.dates import MONTH_NAME
        actual = locate(target, rf"(?:фактический срок|за |период).*{MONTH_NAME[month][:4]}",
                        "Период документа")
        evidence = [actual or first, period_source(ctx) or evidence[-1]]
    if key in ("C12", "C40") and ctx.calc:
        extras.append(anchored(ctr, ctx.calc.table_anchor or ctx.calc.items[0].anchor, "Калькуляция"))
        if key == "C40":
            evidence = [locate(act, r"комплек\w*\s+\d+|усл\.\s*ед", "Строка УПД", after=6, before=1) or first]
    if key == "C19":
        evidence = [locate(fin, r"заявк\w*\s*№", "Номер в заголовке и в тексте", p, 4) or first]
    if key == "C20":
        extras.append(locate(ctr, r"цен[аы] договора включа", "Состав цены", after=3))
        evidence = [locate(fin, r"прибыл", "Прибыль в расчёте", p) or first]
    if key == "C22":
        evidence = [locate(fin, r"поручение на перевод|валют", "Валютный перевод", p, 1) or first]
        extras.append(locate(fin, r"\d\s*(cny|usd|eur)\b", "Сумма в валюте"))
    if key in ("C23", "C32", "C35") and ctr:
        clause = ("5.2" if first.role == "financial_report" else "4.2") if key == "C23" else (
            "4.4" if key == "C32" else "4.3.1")
        extras.append(locate(ctr, rf"^{re.escape(clause)}\..*(?:титуль|основная часть|содержание отчет)",
                             f"Регламент, п. {clause}", after=2))
    if key == "C35":
        evidence = [locate(report, r"^содержание", "Оглавление", after=7) or first]
        extras.append(locate(ctr, r"^\d+\.\s*состав услуг", "Разделы ТЗ", after=6))
    if key == "C42":
        extras.append(locate(ctr, "оказани[ея] услуг", "Предмет договора", after=1))
        evidence = [locate(act, "оказани[ея] услуг", "Наименование в акте", after=1) or first]
    if key == "C28" and len(evidence) > 1:
        old = evidence[1]
        evidence[1] = locate(fin, "всего к оплате", "Сумма по акту", old.page) or old
        for d in ctx.primary or []:
            if d.kind == "upd" and len(d.pages) > 1 and any(
                d.amount == a.amount and a.page == old.page for a in ctx.primary):
                extras.append(locate(fin, "всего к оплате", "Счёт-фактура", d.pages[-1]))
    if key == "C29":
        evidence = [locate(fin, r"0?1\.\d\d\.20\d\d", "Период табеля", p, 1, 1) or first]
    if key in ("C30", "C33", "C39", "C31"):
        by_rule = {"C30": (r"оферт\w*\s*№", "Счёт-оферта", r"оферт"),
                   "C33": (r"^дата", "Дата справки", r"бух\W+справ"),
                   "C39": (r"счет на оплату", "Счёт", r"счет\s*№"),
                   "C31": (r"фактически затрачено", "Сумма в письме", r"сервис")}
        pattern, label, ref = by_rule[key]
        evidence = [locate(fin, pattern, label, p, 1) or first]
        if ctx.fin:
            for row in ctx.fin.rows:
                if re.search(ref, normalize(row.docs if key != "C31" else row.name)):
                    extras.append(anchored(fin, row.anchor, f"Финансовая таблица, строка {row.number}"))
                    break
    if key in ("C34", "C18"):
        evidence = [locate(fin, r"оплата по сч|за (?:сент|окт|ноя|дек)", "Назначение платежа", p, 1) or first]
    if key == "C14":
        evidence = [locate(ctx.inv_doc, r"всего к оплате", "Сумма счёта") or first,
                    locate(act, r"к оплате|к перечислению|подлежит оплате|итого:", "Сумма в акте")
                    or evidence[-1]]
    finding.evidence = [e for e in evidence + extras if e]
