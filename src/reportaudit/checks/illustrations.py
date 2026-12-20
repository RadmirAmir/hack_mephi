"""Проверка дат, подписей и количества представленных результатов."""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date
from decimal import Decimal

from ..findings import CheckResult, Finding, money, number
from ..norm.dates import MONTH_NAME, parse_date
from ..norm.ru import normalize
from .evidence import anchored, lines_at, locate, period_source


def _finish(check, done, reason):
    if not done and not check.findings:
        check.skipped_reason = reason
    else:
        check.ok = not check.findings
    return check


def check_scan_dates(ctx):
    check = CheckResult("C43_SCAN_DATES", "Даты и время на сканах отчёта")
    doc = ctx.content_doc
    period = ctx.period
    if not doc or not period or not period.start:
        return _finish(check, False, "Нужны отчёт и период")
    scanned = 0
    for page in doc.pages:
        if not page.ocr_used:
            continue
        scanned += 1
        groups = defaultdict(list)
        for line in page.lines:
            raw = line.text
            # Контроль показаний часов только рядом с датой.
            if match := re.search(r"\d{1,2}\.\d{1,2}\.20\d\d\s+(\d{1,2}):(\d{2,3})\b", raw):
                if int(match[1]) > 23 or int(match[2]) > 59 or len(match[2]) == 3:
                    check.findings.append(Finding(
                        check.check_id, "anomaly", "Некорректное время на изображении",
                        f"Распознано «{match[1]}:{match[2]}». Время должно содержать часы от 00 до 23 "
                        "и две цифры минут от 00 до 59. Проверьте подпись на оригинале.",
                        "medium", .87, [lines_at(doc, page.number, [line], "Дата и время на снимке")],
                        values={"time": f"{match[1]}:{match[2]}"}))
            for token in re.findall(r"\d{2}\.\d{2}\.20\d\d|(?<!\d)20\d{6}(?!\d)", raw):
                if "." in token:
                    dt = parse_date(token)
                else:
                    try:
                        dt = date(int(token[:4]), int(token[4:6]), int(token[6:]))
                    except ValueError:
                        continue
                if dt and dt.year == period.start.year and dt.month != period.start.month:
                    groups[dt.month].append((dt, line, "." in token))
        for month, data in groups.items():
            dates = sorted({item[0] for item in data})
            # Повторяемое расхождение внутри страницы сильнее одиночной ошибки OCR.
            if len(dates) < 2 or (len(dates) < 3 and not any(item[2] for item in data)):
                continue
            if any(item[2] for item in data):
                data.sort(key=lambda item: not item[2])
            source = lines_at(doc, page.number, [data[0][1]], "Дата на скане")
            evidence = [source]
            other = next((v for v in data if v[1] != data[0][1]), None)
            if other:
                evidence.append(lines_at(doc, page.number, [other[1]], "Вторая дата на скане"))
            if base := period_source(ctx):
                evidence.append(base)
            check.findings.append(Finding(
                check.check_id, "period_mismatch", f"На скане другой месяц · {MONTH_NAME[month]}",
                f"Отчётный период — {period.label}. На странице {page.number} распознаны даты "
                + ", ".join(f"{d:%d.%m.%Y}" for d in dates[:5]) + ". "
                + ("Часть дат извлечена из идентификаторов в формате ГГГГММДД. "
                   if not all(v[2] for v in data) else "")
                + "Проверьте период, выбранный в интерфейсе на снимке.",
                "medium", .82 if data[0][2] else .73, evidence,
                values={"month": month, "dates": [v.isoformat() for v in dates], "ocr": True}))
    return _finish(check, scanned, "В содержательном отчёте нет страниц, прочитанных OCR")


def check_event_dates(ctx):
    check = CheckResult("C44_EVENT_PHOTOS", "Даты на фотографиях и календарь мероприятия в ТЗ")
    doc, ctr = ctx.content_doc, ctx.contract
    if not doc or not ctr:
        return _finish(check, False, "Нужны договор с расписанием и отчёт")
    # Находим конкретные дни мероприятия, отдельно от монтажа и демонтажа.
    schedule = locate(ctr, r"^(?:выставка|форум|конференция|мероприятие)\s*:\s*\d", "Сроки мероприятия", after=1)
    if not schedule:
        return _finish(check, False, "Календарь мероприятия не распознан")
    days = []
    for a, b, month, year in re.findall(r"(?:(\d{1,2})\s*-\s*)?(\d{1,2}) ([а-я]+) (20\d\d)",
                                       normalize(schedule.quote)):
        days.extend(d for n in [a, b] if n and (d := parse_date(f"{n} {month} {year}")))
    if not days:
        return _finish(check, False, "Период проведения не прочитан")
    start, end = min(days), max(days)
    found = 0
    for page in doc.pages:
        if not page.image_count:
            continue
        captions = [l for l in page.lines if re.search(r"(?:рисунок|фото).*во время", normalize(l.text))]
        for word in page.words:
            if not re.fullmatch(r"\d\d\.\d\d\.20\d\d", word.text):
                continue
            stamp = parse_date(word.text)
            caption = next((l for l in captions if 0 <= l.y0 - word.y0 <= 65), None)
            if not stamp or not caption:
                continue
            found += 1
            if start <= stamp <= end:
                continue
            from ..model import Line
            check.findings.append(Finding(
                check.check_id, "period_mismatch", "На фотографии дата вне срока мероприятия",
                f"В подписи указано «во время» мероприятия, на снимке стоит {stamp:%d.%m.%Y}. "
                f"По ТЗ мероприятие проходит с {start:%d.%m.%Y} по {end:%d.%m.%Y}.",
                "high", .97, [lines_at(doc, page.number, [Line([word])], "Дата снимка"),
                              lines_at(doc, page.number, [caption], "Подпись рисунка"), schedule],
                values={"actual": stamp.isoformat(), "from": start.isoformat(), "to": end.isoformat()}))
    check.note = f"Сопоставлено подписей · {found}"
    return _finish(check, found, "Не найдены подписи с датами проведения мероприятия")


def check_deliveries(ctx):
    check = CheckResult("C45_DELIVERIES", "Количество рассылок, детализация и акт")
    doc = ctx.content_doc
    if not doc:
        return _finish(check, False, "Нет содержательного отчёта")
    declaration = locate(doc, r"осуществлено\s+\d+\s+рассыл", "Заявленное количество")
    if not declaration:
        return _finish(check, False, "Нет заявления о числе рассылок")
    reported = int(re.search(r"осуществлено\s+(\d+)", normalize(declaration.quote))[1])
    examples = []
    for p in doc.pages[declaration.page:]:
        if re.search(r"отправку тестовых рассылок|после финального согласования", normalize(p.text)):
            break
        for i, line in enumerate(p.lines):
            if re.search(r"^(?:письмо на основе|кастомный дизайн).*разработк", normalize(line.text)):
                examples.append(lines_at(doc, p.number, p.lines[max(0, i-1):i+1], "Пример рассылки"))
    n = len(examples)
    if not n:
        return _finish(check, False, "Нет распознанной детализации рассылок")
    if n != reported:
        period = ""
        if ctx.period and ctx.period.start:
            period = f" Период комплекта — {ctx.period.label}. Проверьте также месяц в строке с итогом."
        check.findings.append(Finding(
            check.check_id, "hours_mismatch", f"Заявлено {reported} рассылок, найдено подтверждений · {n}",
            f"После итоговой строки в разделе рассылок найдено {n} описаний писем. "
            f"В самом отчёте указано {reported}.{period}", "high", .89,
            [declaration, examples[0], examples[-1]] + ([period_source(ctx)] if period_source(ctx) else []),
            values={"declared": reported, "documented": n}))
    if ctx.act and ctx.act_doc:
        rows = [row for row in ctx.act.items if row.qty_fact and "письм" in normalize(row.name)]
        if len(rows) == 1 and rows[0].qty_fact != n:
            row = rows[0]
            price = row.price_fact
            price_text = (f" При цене {money(price)} за письмо стоимость {n} подтверждений составила бы "
                          f"{money(price * n)}. В акте указано {money(row.cost_fact)}." if price else "")
            check.findings.append(Finding(
                check.check_id, "hours_mismatch", "Объём в акте расходится с подтверждениями",
                f"В акте указано {number(row.qty_fact)} писем. В детализации отчёта найдено {n}."
                + price_text, "high", .89,
                [anchored(ctx.act_doc, row.anchor, f"Позиция {row.number}"), examples[0], examples[-1]],
                values={"quantity": str(row.qty_fact), "documented": n,
                        "expected": str(price * Decimal(n)) if price else None}))
    return _finish(check, True, "")


ALL_ILLUSTRATION_CHECKS = (check_scan_dates, check_event_dates, check_deliveries)
