"""Цепочки подтверждений от строки расходов до первичного документа и ТЗ."""
from __future__ import annotations

import calendar
import re
from datetime import date, timedelta
from decimal import Decimal

from ..findings import CheckResult, Finding, money
from ..norm.dates import parse_date
from ..norm.money import parse_money
from ..norm.ru import normalize
from ..norm.semantics import terms
from .evidence import anchored, locate, period_source
from .illustrations import _finish


def check_cost_sheet(ctx):
    result = CheckResult("C46_STAFF_TOTAL", "Затраты штатных сотрудников и расчёт справки")
    if not ctx.fin:
        return _finish(result, False, "Нет таблицы фактических затрат")
    rows = [r for r in ctx.fin.rows if re.search("бух.*справк", normalize(r.docs))]
    if not rows or any(r.fact_cost is None for r in rows):
        return _finish(result, False, "Нет полной группы строк со ссылкой на справку")
    doc = ctx.fin_doc
    references = [a for a in ctx.primary or [] if a.kind == "accounting_note"]
    targets = [(p.number, line.text) for p in doc.pages for line in p.lines
               if re.search(r"итого стоимость\s*\(с ндс\)", normalize(line.text))]
    if len(references) != 1 or len(targets) != 1:
        return _finish(result, False, "Нужен однозначный расчёт одной бухгалтерской справки")
    page, text = targets[0]
    token = re.search(r"(\d[\d ]*[,.]\d\d)\s*$", text)
    amount = parse_money(token[1]) if token else None
    if amount is None:
        return _finish(result, False, "Сумма расчёта не прочитана")
    cost = sum(r.fact_cost for r in rows)
    if abs(amount-cost) >= Decimal(".01"):
        nums = ", ".join(r.number for r in rows)
        result.findings.append(Finding(result.check_id, "amount_mismatch",
            "Расходы по справке не сходятся с таблицей",
            f"Строки {nums} ссылаются на одну справку. Сумма по ним {money(cost)}, "
            f"в её расчёте с НДС {money(amount)}. Разница {money(cost-amount)}.", "high", .94,
            [anchored(doc, r.anchor, "Строка " + r.number) for r in (rows[0], rows[-1])]
            + [locate(doc, r"итого стоимость\s*\(с ндс\)", "Расчёт по справке", page, before=3)],
            values={"rows": nums, "table": str(cost), "sheet": str(amount)}))
    return _finish(result, True, "")


def check_references(ctx):
    result = CheckResult("C47_PAGE_REFERENCES", "Страницы первичных документов в таблице")
    if not ctx.fin or not ctx.primary:
        return _finish(result, False, "Нет таблицы со страницами приложений")
    doc, errors, tested = ctx.fin_doc, [], 0
    for row in ctx.fin.rows:
        if not row.pages.isdigit():
            continue
        links = [d for d in ctx.primary if d.page > row.page and (
            (d.kind == "timesheet" and "табел" in normalize(row.docs)) or
            (d.kind == "accounting_note" and "справк" in normalize(row.docs)) or
            (d.kind in ("invoice", "invoice_offer", "act", "payment_order") and d.number and
             re.search(r"(?<!\d)" + re.escape(d.number) + r"(?!\d)", row.docs)))]
        if not links:
            continue
        tested += 1
        pages = sorted({n for d in links for n in d.pages})
        if int(row.pages) not in pages:
            errors.append((row, pages))
    if errors:
        example, pages = errors[0]
        sample = locate(doc, r"счет на оплату|акт сдачи|табель|бухгалтерская справка|поручение",
                        "Ссылка в приложениях", pages[0])
        proof = [anchored(doc, r.anchor, f"Строка {r.number}") for r, _ in errors]
        if sample:
            proof.append(sample)
        result.findings.append(Finding(result.check_id, "structure", "Ссылки на страницы не ведут к первичке",
            "Возможные ошибки в графе «Стр. отчёта» — " + ", ".join(f"строка {r.number} → стр. {r.pages}"
            for r, _ in errors) + f". Для строки {example.number} подходящие приложения найдены на стр. "
            + ", ".join(map(str, pages)) + ".", "medium", .88, proof,
            values={"references": [{"row": r.number, "given": r.pages, "detected": pp} for r, pp in errors]}))
    return _finish(result, tested, "Нет однозначных ссылок на страницы")


def check_timesheet_key(ctx):
    result = CheckResult("C48_TIMESHEET_ID", "Номер табеля в реквизитах и в приложении")
    sheets = [p for p in ctx.primary or [] if p.kind == "timesheet" and p.number]
    if not ctx.fin or len(sheets) != 1:
        return _finish(result, False, "Нужен единственный табель с распознанным номером")
    tab = sheets[0]
    tested = 0
    for row in ctx.fin.rows:
        ref = re.search(r"табел\w*.{0,40}?\s([0-9А-ЯA-Z]{2,12}-\s*\d{3,10})", row.docs, re.I)
        if not ref:
            continue
        tested += 1
        expected = ref[1].replace(" ", "")
        # Ведущие нули значимы. OCR часто заменяет буквы З и О на 3 и 0.
        def key(value):
            return value.upper().translate(str.maketrans("ЗОK", "30К"))
        if key(expected) != key(tab.number):
            result.findings.append(Finding(result.check_id, "id_mismatch", "Разные номера табеля",
                f"В таблице указан № {expected}, в приложении распознано «{tab.number}». "
                "Проверьте ведущие нули и похожие символы З/3 в оригинале.", "medium", .81,
                [anchored(ctx.fin_doc, row.anchor, "Реквизиты в таблице"),
                 locate(ctx.fin_doc, r"табель\s*№?\s*\w+-", "Номер на бланке", tab.page)],
                values={"table": expected, "ocr": tab.number}))
    return _finish(result, tested, "Ссылка на номер табеля в таблице не найдена")


def check_payroll_period(ctx):
    """Октябрь не напечатан на платёжках. Выводим только риск по связи с табелем."""
    result = CheckResult("C49_PAYMENT_BASIS", "Период платежей по справке и связанному табелю")
    if not ctx.period or not ctx.fin_doc:
        return _finish(result, False, "Не определён период")
    tabs = [p for p in ctx.primary or [] if p.kind == "timesheet" and p.period]
    notes = [p for p in ctx.primary or [] if p.kind == "accounting_note"]
    if len(tabs) != 1 or len(notes) != 1:
        return _finish(result, False, "Нет однозначной связки справки и табеля")
    tab, note, doc = tabs[0], notes[0], ctx.fin_doc
    checked = 0
    for order in ctx.primary:
        if order.kind != "payment_order" or not order.number:
            continue
        refs = locate(doc, rf"п\s*/\s*п\s*№?\s*{order.number}\b", "Ссылка в справке", note.page)
        target = locate(doc, r"заработная плата|единый налоговый платеж", "Назначение", order.page)
        if not (refs and target):
            continue
        checked += 1
        if tab.period.same_month(ctx.period):
            continue
        kind = "зарплате" if "заработн" in normalize(target.quote) else "налоговому платежу"
        result.findings.append(Finding(result.check_id, "unconfirmed",
            f"Уточните период по {kind} · поручение № {order.number}",
            f"Справка ссылается на платёж № {order.number}. Приложенный к ней табель относится к "
            f"{tab.period.label}, а отчёт — к {ctx.period.label}. В назначении платежа месяц начисления "
            "не назван. Запросите реестр начислений, чтобы проверить связь с отчётом.", "medium", .61,
            [target, refs, locate(doc, "табель", "Период табеля", tab.page, 1), period_source(ctx)],
            values={"order": order.number, "indirect": True, "timesheet": tab.period.label}))
    return _finish(result, checked, "Нет ссылок на зарплатные и налоговые платежи")


def check_spec_evidence(ctx):
    result = CheckResult("C50_SPEC_EVIDENCE", "Подтверждение оплачиваемых результатов ТЗ")
    ctr, doc, fin = ctx.contract, ctx.content_doc, ctx.fin_doc
    if not (ctr and doc and ctx.fin and ctx.period):
        return _finish(result, False, "Нет ТЗ, отчёта, финансовых строк или периода")
    headings = []
    for p in ctr.pages:
        for line in p.lines:
            match = re.match(r"^(\d+\.\d+)\.\s*([А-ЯЁ].{5,90})$", line.text)
            if match:
                headings.append((match[1], match[2], p.number))
    checked = 0
    for row in ctx.fin.rows:
        if not row.fact_cost:
            continue
        matched = [(n, t, page) for n, t, page in headings if normalize(t) == normalize(row.name)]
        if len(matched) != 1:
            continue
        key, name, page = matched[0]
        required = locate(ctr, "^" + re.escape(key) + r"\.", "Пункт ТЗ " + key, page, 2)
        if not required:
            continue
        checked += 1
        # Два окна работ, если ТЗ назначает первый срок от даты заключения и повтор через N месяцев.
        rule = re.search(r"в течение (\d+) дн\w* с даты заключения договора и через (\d+) месяц",
                         normalize(required.quote))
        basis = locate(fin, r"по договору от", "Дата заключения", 1)
        start = parse_date(basis.quote) if basis else None
        if rule and start:
            unit = start.month - 1 + int(rule[2])
            y, m = start.year + unit // 12, unit % 12 + 1
            repeat = date(y, m, min(start.day, calendar.monthrange(y, m)[1]))
            initial = start + timedelta(days=int(rule[1]))
            if initial < ctx.period.start and ctx.period.end < repeat:
                result.findings.append(Finding(result.check_id, "extra_item",
                    f"Услуга вне графика · {name}",
                    f"Договор заключён {start:%d.%m.%Y}. По п. {key} первую работу ожидают "
                    f"в течение {rule[1]} дней, повтор через {rule[2]} мес. "
                    f"Отчётный период {ctx.period.label} находится между этими сроками. "
                    "Уточните основание переноса или дополнительного заказа.", "high", .88,
                    [required, basis, anchored(fin, row.anchor, f"Строка {row.number}"), period_source(ctx)],
                    values={"section": key, "repeat": repeat.isoformat(), "amount": str(row.fact_cost)}))
                continue
        # Требуем явное описание результата, если ТЗ определяет состав передаваемого материала.
        scope = " ".join(p.text for p in ctr.pages[page-1:page+1])
        spec = re.split(r"\n\d+\.\d+\.\s*[А-ЯЁ]", scope.partition(name)[2], maxsplit=1)[0]
        if not re.search("должна включать|должен включать|должны содержать", normalize(spec)):
            continue
        present = any(re.match(r"^" + re.escape(key) + r"\b", normalize(line.text))
                      or (terms(name) <= terms(line.text) and len(terms(name)) >= 2)
                      for p in doc.pages[2:] for line in p.lines)
        if not present and len(doc.pages) >= 3 and all(p.words for p in doc.pages):
            sample = locate(doc, r"^содержание", "Оглавление отчёта", after=6)
            result.findings.append(Finding(result.check_id, "missing_item",
                f"Не найден результат по п. {key} · {name}",
                f"В строке {row.number} отражено {money(row.fact_cost)}. Среди распознанных разделов "
                f"отчёта не удалось найти п. {key} или полное описание «{name}». "
                "Проверьте наличие самого результата в приложениях.", "high", .79,
                [required, anchored(fin, row.anchor, "Заявленные затраты"), sample],
                values={"section": key, "amount": str(row.fact_cost)}))
    return _finish(result, checked, "Точные связи расходов и пунктов ТЗ не установлены")


def check_section_coverage(ctx):
    result = CheckResult("C51_COVERAGE", "Полнота иллюстрации разделов ТЗ")
    ctr, doc = ctx.contract, ctx.content_doc
    if not (ctr and doc and len(doc.pages) >= 3):
        return _finish(result, False, "Нужны ТЗ и основной текст отчёта")
    contents = locate(ctr, r"^\d+\.\s*состав услуг", "Состав услуг по ТЗ", after=6)
    if not contents:
        return _finish(result, False, "Не найден раздел состава услуг")
    parent = contents.quote.split(".")[0]
    sections = []
    for page in ctr.pages[contents.page-1:contents.page+2]:
        for l in page.lines:
            m = re.match(rf"^({parent}\.\d+)\.\s*([А-ЯЁ].+)", l.text)
            if m and len(m[2]) >= 12:
                sections.append((m[1], m[2]))
    if len(sections) < 3:
        return _finish(result, False, "Распознано меньше трёх подпунктов ТЗ")
    body = [normalize(l.text) for p in doc.pages[1:] for l in p.lines]
    matches = [n for n, title in sections if any(
        re.match(rf"^{re.escape(n)}\b", line) or len(terms(title) & terms(line)) >= max(3, .75 * len(terms(title)))
        for line in body)]
    if not matches and not any(p.image_count for p in doc.pages[2:]):
        result.findings.append(Finding(result.check_id, "content",
            "Отчёт не раскрывает состав услуг по ТЗ",
            f"По п. 4.7 регламента требуется полное описание оказанных услуг. В тексте отчёта "
            f"нет разделов, сопоставимых по номеру или названию с {len(sections)} подпунктами ТЗ "
            f"({', '.join(n for n, _ in sections[:8])}). Проверьте, какие работы входили в этот период.",
            "medium", .76, [contents, locate(doc, r"^содержание", "Содержание", after=6),
                             locate(ctr, r"^4\.7\..*содержательный отчет", "Пункт 4.7", after=1)],
            values={"required": [n for n, _ in sections], "matched": matches}))
    return _finish(result, True, "")


ALL_RECONCILIATION_CHECKS = (
    check_cost_sheet, check_references, check_timesheet_key, check_payroll_period,
    check_spec_evidence, check_section_coverage,
)
