"""Проверки рабочих заданий. Текст связывает строки, числа сверяются точно."""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from ..extract.tasks import PLAN, Task, TaskSet
from ..findings import CheckResult, Finding, money, number
from ..norm.dates import parse_date
from ..norm.ru import normalize
from ..norm.semantics import Similarity, assign, incompatible, negated, terms

LABELS = {"application": "заявка", "specification": "ТЗ", "calculation": "калькуляция",
          "content": "отчёт", "expenses": "расходы"}


def _id(value):
    return normalize(value).replace(" ", "").replace("№", "").upper()


def _finding(result, category, title, message, sources, *, severity="high", confidence=.97, **values):
    result.findings.append(Finding(result.check_id, category, title, message, severity, confidence,
                                   sources, values={k: str(v) for k, v in values.items()}))


def _finish(check, examined, reason):
    if not examined and not check.findings:
        check.skipped_reason = reason
    else:
        check.ok = not check.findings
        check.note = f"Проверено объектов · {examined}"
    return check


def _product(row):
    if row.hours is not None and row.rate is not None:
        return (row.hours * row.rate).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
    return None


def math_checks(tasks: TaskSet):
    arithmetic = CheckResult("T01_PRODUCTS", "Трудоёмкость × ставка")
    totals = CheckResult("T02_TOTAL", "Итоги по строкам и независимый пересчёт")
    anomaly = CheckResult("T03_NUMBERS", "Допустимость чисел и выбросы")
    groups = defaultdict(list)
    products = examined = summed = 0
    for row in tasks.rows:
        groups[row.group].append(row)
        expected = _product(row)
        if expected is not None and row.amount is not None:
            products += 1
            if abs(expected - row.amount) >= Decimal(".01"):
                _finding(arithmetic, "arithmetic", f"Ошибка в стоимости · {row.label}",
                         f"{number(row.hours)} ч × {money(row.rate)}/ч = {money(expected)}. "
                         f"В строке указано {money(row.amount)}. Разница {money(row.amount - expected)}.",
                         [row.source], severity="critical", confidence=1., expected=expected,
                         actual=row.amount, delta=row.amount-expected, hours=row.hours, rate=row.rate)
        for field, title in (("hours", "Трудоёмкость"), ("rate", "Ставка"), ("amount", "Стоимость")):
            value = getattr(row, field)
            if value is None:
                continue
            examined += 1
            if value < 0 or (not value and (field == "rate" and row.hours or field == "hours" and row.amount)):
                _finding(anomaly, "anomaly", f"{title} требует проверки · {row.label}",
                         f"{title} в строке «{row.label}» составляет {number(value)}. "
                         "Проверьте знак, единицу измерения и основание для корректировки.",
                         [row.source], field=field, value=value)
    for rows in groups.values():
        positive = sorted(r.rate for r in rows if r.rate and r.rate > 0)
        if len(positive) >= 4:
            median = positive[len(positive)//2]
            for r in rows:
                if r.rate and r.rate > 0 and (r.rate >= 10 * median or 10 * r.rate <= median):
                    _finding(anomaly, "anomaly", f"Нетипичная ставка · {r.label}",
                             f"Ставка {money(r.rate)} отличается от медианы таблицы {money(median)} "
                             "в десять раз или больше.", [r.source, next(a.source for a in rows if a.rate == median)],
                             severity="medium", confidence=.72, rate=r.rate, median=median)
    for group, claimed, source in tasks.totals:
        rows = groups[group]
        if not rows or any(r.amount is None and _product(r) is None for r in rows):
            tasks.warnings.append(f"{source.doc_name} · {source.location} · для итога не хватает сумм строк")
            continue
        summed += 1
        written = sum(r.amount if r.amount is not None else _product(r) for r in rows)
        independent = sum(_product(r) if _product(r) is not None else r.amount for r in rows)
        if abs(written - claimed) >= Decimal(".01") or abs(independent - claimed) >= Decimal(".01"):
            detail = f"В документе {money(claimed)}. Сумма {len(rows)} строк составляет {money(written)}."
            if independent != written:
                detail += f" С учётом произведений часов на ставки получается {money(independent)}."
            _finding(totals, "arithmetic", f"Требуется сверить итог · {source.doc_name}", detail,
                     [source, rows[0].source] + ([rows[-1].source] if len(rows) > 1 else []),
                     severity="critical", confidence=1., claimed=claimed, row_sum=written, expected=independent,
                     delta=claimed-independent, positions=len(rows))
    return [_finish(arithmetic, products, "Нет строк с часами, ставкой и стоимостью"),
            _finish(totals, summed, "Нет итога с полным набором значений"),
            _finish(anomaly, examined, "Числовые значения задач не найдены")]


def _date_value(raw):
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return parse_date(raw)


def _different(left, right):
    return bool(left and right and normalize(left) != normalize(right))


def _requirements(text: str):
    """Проверяем явные перечисления полей и форматов по отдельности."""
    spec = re.search(r"\b(?:поля|полями|атрибуты|колонки|столбцы|реквизиты|включает|содержать|состав)\s*[:–-]?\s*([^.;\n]+)", text, re.I)
    if spec:
        for part in re.split(r"\s*(?:,|\s+и\s+)\s*", spec[1]):
            clean = part.strip(" «»\"-")
            if clean and len(clean) < 70 and terms(clean):
                yield clean
    yield from re.findall(r"\b(?:pdf|docx|xlsx|csv|xml|json|xls)\b", text, re.I)


def _compare(a: Task, b: Task, sim: Similarity, check: CheckResult, seen: set):
    score = sim.score(a.name, b.name)
    sources = [a.source, b.source]
    label = a.label[:130]

    def issue(category, title, why, field, x, y, confidence=.96, severity="high", extras=None):
        key = (field, _id(a.key) or normalize(a.name), "" if field == "status" else str(x), str(y), b.source.doc_id)
        if key in seen:
            return
        seen.add(key)
        _finding(check, category, f"{title} · {label}", why, sources + (extras or []),
                 severity=severity, confidence=confidence, field=field, expected=x, actual=y,
                 similarity=round(score, 3))

    if a.key and b.key and _id(a.key) != _id(b.key):
        issue("id_mismatch", "Разные номера одной задачи",
              f"Похожая работа обозначена как «{a.key}» и «{b.key}». Проверьте соответствие строк.",
              "id", a.key, b.key, .85)
    if _different(a.name, b.name) and (incompatible(a.name, b.name) or
                                        (score < .47 and not (terms(a.name) & terms(b.name)))):
        issue("name_mismatch", "Различается смысл задачи",
              f"Под одним номером указаны «{a.name}» и «{b.name}».", "name", a.name, b.name, .83)
    if _different(a.category, b.category) and sim.score(a.category, b.category) < .77:
        issue("category_mismatch", "Разные категории работ", f"Сопоставлены категории «{a.category}» "
              f"и «{b.category}».", "category", a.category, b.category, .87, "medium")
    for field, category, title, display in (
        ("hours", "hours_mismatch", "Расходятся часы", lambda v: number(v) + " ч"),
        ("rate", "rate_mismatch", "Расходятся ставки", lambda v: money(v) + "/ч"),
        ("amount", "amount_mismatch", "Различается стоимость", money),
    ):
        x, y = getattr(a, field), getattr(b, field)
        if x is not None and y is not None and x != y:
            issue(category, title, f"В документе «{a.source.doc_name}» указано {display(x)}, "
                  f"в «{b.source.doc_name}» — {display(y)}. Разница {display(y-x)}.", field, x, y)
    if _different(a.deadline, b.deadline):
        first, last = _date_value(a.deadline), _date_value(b.deadline)
        if not (first and last and (first == last or (b.role == "content" and last < first and
                                                       re.match("до |не позднее", normalize(a.deadline))))):
            issue("deadline", "Различаются сроки", f"Указаны «{a.deadline}» и «{b.deadline}».",
                  "deadline", a.deadline, b.deadline, .91, "medium")
    if b.role != "content":
        return
    actual = b.name + " " + b.detail
    required = a.detail or a.name
    missing = [t for t in dict.fromkeys(_requirements(required)) if not terms(t) <= terms(actual)]
    if negated(actual) and not negated(required):
        issue("content", "Нет подтверждения выполнения",
              f"В описании результата указано ограничение или невыполнение работы «{label}».",
              "status", required, actual, .9, extras=b.details)
    elif missing:
        issue("content", "В результате не найдены обязательные поля или форматы",
              "Проверьте наличие в результате следующих элементов — " + ", ".join(missing) + ".",
              "requirements", ", ".join(missing), actual, .84, extras=a.details+b.details)
    elif a.detail and not b.detail and a.role == "specification" and not terms(required) <= terms(b.name):
        issue("content", "Не описан результат по требованию",
              f"В постановке требуется «{required[:220]}». Отчёт содержит только название работы.",
              "result", required, "", .74, "medium", a.details)
    elif a.detail and b.detail and (incompatible(a.detail, b.detail) or
           (a.role == "specification" and sim.score(a.detail, b.detail) < .42
            and len(terms(a.detail)) >= 2 and not terms(a.detail) & terms(b.detail))):
        issue("content", "Результат расходится с постановкой",
              f"В ТЗ указано «{a.detail[:180]}». В отчёте — «{b.detail[:180]}».",
              "result", a.detail, b.detail, .77, "medium", a.details+b.details)


def _links(left, right, sim):
    def weight(a, b):
        if a.key and _id(a.key) == _id(b.key):
            return 2. + .1 * sim.score(a.name, b.name)
        return sim.score(a.name, b.name)

    weights = [[weight(row, target) for target in right] for row in left]
    return assign(weights, .63)


def check_task_set(tasks: TaskSet) -> list[CheckResult]:
    if not tasks.rows and not tasks.numbers:
        return []
    checks = math_checks(tasks)
    numbers = CheckResult("T04_DOCUMENT_IDS", "Номера договоров и заявок")
    duplicates = CheckResult("T05_DUPLICATES", "Повторяющиеся задачи")
    match = CheckResult("T06_SCOPE", "Состав работ по документам")
    comparison = CheckResult("T07_FIELDS", "Реквизиты, сроки, стоимость и результат каждой задачи")
    count = 0
    for kind, refs in tasks.numbers.items():
        first, src = refs[0]
        visited = {_id(first)}
        for value, where in refs[1:]:
            count += 1
            if _id(value) not in visited:
                _finding(numbers, "id_mismatch", f"Не совпадает номер · {kind}",
                         f"В документах встречаются номера {first} и {value}.", [src, where],
                         expected=first, actual=value)
                visited.add(_id(value))
    checks.append(_finish(numbers, count, "Одноимённых реквизитов меньше двух"))
    rows = defaultdict(list)
    visited = {}
    for row in tasks.rows:
        key = (row.role, row.group, _id(row.key) or normalize(row.name))
        if key in visited:
            previous = visited[key]
            _finding(duplicates, "duplicate", f"Повтор позиции · {row.label}",
                     "В одной таблице повторяется номер или наименование позиции. "
                     "Проверьте, не задвоена ли стоимость.", [previous.source, row.source],
                     confidence=.88, task_id=row.key)
        else:
            visited[key] = row
            rows[row.role].append(row)
    checks.append(_finish(duplicates, len(tasks.rows), "Нет задач"))
    if len(tasks.rows) > 1000:
        match.skipped_reason = "Для содержательного сопоставления разделите комплект на части до 1000 строк"
        return checks + [match]
    sim = Similarity([s for r in tasks.rows for s in (r.name, r.category, r.detail)])
    tasks.mode = sim.mode
    plans, seen = [], set()
    pairs = 0
    for role in PLAN:
        candidates = rows[role]
        if not candidates:
            continue
        links = _links([cluster[0] for cluster in plans], candidates, sim)
        for i, j in links:
            for other in plans[i]:
                _compare(other, candidates[j], sim, comparison, seen)
                pairs += 1
            plans[i].append(candidates[j])
        matched = {j for _, j in links}
        plans.extend([r] for j, r in enumerate(candidates) if j not in matched)
    reports = rows["content"]
    linked = []
    if plans and reports:
        representatives = [max(cluster, key=lambda t: (bool(t.key), len(t.name))) for cluster in plans]
        linked = _links(representatives, reports, sim)
        for i, j in linked:
            a, b = representatives[i], reports[j]
            tasks.links.append({"plan": [r.source.to_dict() for r in plans[i]], "report": b.source.to_dict(),
                                "name": a.label, "matched_name": b.label,
                                "method": "Номер" if a.key and _id(a.key) == _id(b.key) else "Смысл",
                                "similarity": round(sim.score(a.name, b.name), 3)})
            for source in sorted(plans[i], key=lambda t: t.role != "specification"):
                _compare(source, b, sim, comparison, seen)
                pairs += 1
        for i, row in enumerate(representatives):
            if not any(k == i for k, _ in linked):
                _finding(match, "missing_item", f"Не найдена в отчёте · {row.label}",
                         f"Среди {len(reports)} распознанных работ нет надёжного соответствия "
                         f"для «{row.label}». Проверьте полноту описания.", [r.source for r in plans[i]],
                         confidence=.84, task_id=row.key)
        for j, row in enumerate(reports):
            if not any(k == j for _, k in linked):
                _finding(match, "extra_item", f"Работа вне исходного перечня · {row.label}",
                         f"У работы нет надёжной пары среди {len(plans)} запланированных задач.",
                         [row.source], confidence=.82, task_id=row.key)
    checks.append(_finish(match, len(linked), "Нужны исходный перечень работ и распознанный отчёт"))
    checks.append(_finish(comparison, pairs, "Нет сопоставленных пар задач"))
    return checks
