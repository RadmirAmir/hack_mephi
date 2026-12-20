"""Проверки комплекта: расчёты, реквизиты, структура, сверки между документами.

Каждая проверка возвращает ``CheckResult``: список замечаний либо отметку
«проверено, нарушений нет». Если данных для проверки не хватает, это
фиксируется как пропуск с причиной, а не как нарушение.
"""

from __future__ import annotations

import re
from decimal import Decimal

from ..audit import AuditContext, doc_label, document_period, normalize_name
from ..findings import CheckResult, Evidence, Finding, money, number
from ..model import Anchor, Document
from ..norm.dates import Period
from ..norm.ids import skeleton
from ..norm.money import q2, vat_from_gross
from ..norm.numwords import words_match_amount
from ..norm.ru import content_tokens, normalize

TOLERANCE = Decimal("0.01")


def _ev(doc: Document | None, anchor: Anchor | None, label: str) -> Evidence | None:
    if doc is None or anchor is None:
        return None
    return Evidence(
        doc_id=doc.doc_id,
        doc_name=doc.name,
        role=doc.grouped_as,
        page=anchor.page,
        quote=anchor.quote,
        bbox=anchor.bbox,
        label=label,
    )


def _clean(evidence: list[Evidence | None]) -> list[Evidence]:
    return [e for e in evidence if e is not None]


VAT_FACTORS = (Decimal("1"), Decimal("1.05"), Decimal("1.07"), Decimal("1.10"), Decimal("1.20"))


def _price_matches(act_price: Decimal, calc_price: Decimal) -> bool:
    """Совпадают ли цены с точностью до включения НДС.

    Калькуляция может быть составлена с НДС, а акт/УПД — без него (или
    наоборот). Поэтому цена считается согласованной, если она совпадает
    напрямую либо после применения одной из стандартных ставок.
    """
    for factor in VAT_FACTORS:
        if abs(act_price * factor - calc_price) <= TOLERANCE:
            return True
        if abs(calc_price * factor - act_price) <= TOLERANCE:
            return True
    return False


def _name_overlap(left: str, right: str) -> float:
    """Доля общих значимых слов в двух наименованиях (0..1)."""
    a = set(content_tokens(left))
    b = set(content_tokens(right))
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _coverage(part: Decimal, whole: Decimal) -> float:
    if whole == 0:
        return 1.0
    return float(part / whole)


# --------------------------------------------------------------------------
# Калькуляция
# --------------------------------------------------------------------------

def check_calc_row_arithmetic(ctx: AuditContext) -> CheckResult:
    """Стоимость позиции = количество × цена (калькуляция)."""
    result = CheckResult(check_id="C01_CALC_ROW_ARITH", subject="Калькуляция: арифметика строк")
    if ctx.calc is None:
        result.skipped_reason = "Калькуляция не разобрана"
        return result

    for item in ctx.calc.items:
        if item.qty is None or item.price is None or item.cost is None:
            continue
        expected = q2(item.qty * item.price)
        if abs(expected - item.cost) > TOLERANCE:
            result.findings.append(
                Finding(
                    check_id=result.check_id,
                    category="arithmetic",
                    title=f"Стоимость позиции не равна количеству × цене: {item.label}",
                    explanation=(
                        f"В калькуляции по позиции п. {item.number} указано "
                        f"{number(item.qty)} × {money(item.price)} = {money(expected)}, "
                        f"а в документе стоит {money(item.cost)}. "
                        f"Расхождение {money(abs(item.cost - expected))}."
                    ),
                    severity="high",
                    confidence=0.99,
                    evidence=_clean([_ev(ctx.contract, item.anchor, f"позиция {item.number}")]),
                    values={
                        "position": item.number,
                        "name": item.name,
                        "qty": str(item.qty),
                        "price": str(item.price),
                        "declared": str(item.cost),
                        "expected": str(expected),
                    },
                    recommendation="manual_review",
                )
            )
    result.ok = not result.findings
    return result


def check_calc_total(ctx: AuditContext) -> CheckResult:
    """Сумма позиций калькуляции = итог документа и = цена договора."""
    result = CheckResult(check_id="C02_CALC_TOTAL", subject="Калькуляция: итоговая сумма")
    if ctx.calc is None:
        result.skipped_reason = "Калькуляция не разобрана"
        return result

    total = ctx.calc.sum_items()
    declared = ctx.calc.declared_total
    if declared is None or declared == 0:
        result.skipped_reason = "Не найден итог калькуляции в документе"
        return result
    if _coverage(total, declared) < 0.9:
        result.skipped_reason = (
            f"Извлечены не все строки калькуляции ({money(total)} из {money(declared)})"
        )
        return result
    if abs(total - declared) > TOLERANCE:
        result.findings.append(
            Finding(
                check_id=result.check_id,
                category="arithmetic",
                title="Итог калькуляции не равен сумме позиций",
                explanation=(
                    f"Сумма извлечённых позиций калькуляции — {money(total)}, "
                    f"а в документе указано {money(declared)}. "
                    f"Разница {money(abs(declared - total))}."
                ),
                severity="high",
                confidence=0.95,
                evidence=_clean([_ev(ctx.contract, ctx.calc.total_anchor, "строка «Итого»")]),
                values={"sum_items": str(total), "declared_total": str(declared)},
            )
        )

    price = ctx.calc.contract_price
    if price is not None and abs(price - declared) > TOLERANCE:
        result.findings.append(
            Finding(
                check_id=result.check_id,
                category="amount_mismatch",
                title="Итог калькуляции не совпадает с ценой договора",
                explanation=(
                    f"Цена договора — {money(price)}, итог калькуляции — {money(declared)}. "
                    f"Расхождение {money(abs(price - declared))}."
                ),
                severity="high",
                confidence=0.9,
                evidence=_clean([_ev(ctx.contract, ctx.calc.total_anchor, "итог калькуляции")]),
                values={"contract_price": str(price), "calc_total": str(declared)},
            )
        )
    result.ok = not result.findings
    return result


def check_amount_words(ctx: AuditContext) -> CheckResult:
    """Сумма прописью совпадает с суммой в цифрах."""
    result = CheckResult(check_id="C07_AMOUNT_WORDS", subject="Суммы прописью")
    checks_done = 0

    if ctx.calc is not None and ctx.calc.contract_price and ctx.calc.contract_words:
        checks_done += 1
        if not words_match_amount(ctx.calc.contract_words, ctx.calc.contract_price):
            result.findings.append(
                Finding(
                    check_id=result.check_id,
                    category="arithmetic",
                    title="Цена договора прописью не совпадает с цифрами",
                    explanation=(
                        f"В договоре указана цена {money(ctx.calc.contract_price)}, "
                        f"а прописью — «{ctx.calc.contract_words}»."
                    ),
                    severity="medium",
                    confidence=0.75,
                    evidence=_clean([_ev(ctx.contract, ctx.calc.total_anchor, "цена договора")]),
                    values={
                        "digits": str(ctx.calc.contract_price),
                        "words": ctx.calc.contract_words,
                    },
                )
            )

    if ctx.act is not None and ctx.act.contract_price and ctx.act.contract_price_words:
        checks_done += 1
        if not words_match_amount(ctx.act.contract_price_words, ctx.act.contract_price):
            result.findings.append(
                Finding(
                    check_id=result.check_id,
                    category="arithmetic",
                    title="Сумма прописью в акте не совпадает с цифрами",
                    explanation=(
                        f"В акте указана сумма {money(ctx.act.contract_price)}, "
                        f"а прописью — «{ctx.act.contract_price_words}»."
                    ),
                    severity="medium",
                    confidence=0.75,
                    evidence=_clean([_ev(ctx.act_doc, _first_anchor(ctx.act_doc, "договором предусмотрена"), "п. 5.1 акта")]),
                    values={"digits": str(ctx.act.contract_price), "words": ctx.act.contract_price_words},
                )
            )

    if ctx.act is not None and ctx.act.payable and ctx.act.payable_words:
        checks_done += 1
        if not words_match_amount(ctx.act.payable_words, ctx.act.payable):
            result.findings.append(
                Finding(
                    check_id=result.check_id,
                    category="arithmetic",
                    title="Сумма к уплате прописью не совпадает с цифрами",
                    explanation=(
                        f"К уплате указано {money(ctx.act.payable)}, "
                        f"а прописью — «{ctx.act.payable_words}»."
                    ),
                    severity="medium",
                    confidence=0.75,
                    evidence=_clean([_ev(ctx.act_doc, _first_anchor(ctx.act_doc, "подлежащая"), "п. 5.4 акта")]),
                    values={"digits": str(ctx.act.payable), "words": ctx.act.payable_words},
                )
            )

    if ctx.inv is not None and ctx.inv.amount and ctx.inv.amount_words:
        checks_done += 1
        if not words_match_amount(ctx.inv.amount_words, ctx.inv.amount):
            result.findings.append(
                Finding(
                    check_id=result.check_id,
                    category="arithmetic",
                    title="Сумма счёта прописью не совпадает с цифрами",
                    explanation=(
                        f"В счёте указано {money(ctx.inv.amount)}, "
                        f"а прописью — «{ctx.inv.amount_words}»."
                    ),
                    severity="medium",
                    confidence=0.75,
                    evidence=_clean([_ev(ctx.inv_doc, ctx.inv.anchor, "итог счёта")]),
                    values={"digits": str(ctx.inv.amount), "words": ctx.inv.amount_words},
                )
            )

    if checks_done == 0:
        result.skipped_reason = "Суммы прописью не найдены"
        return result
    result.ok = not result.findings
    return result


def _first_anchor(doc: Document | None, keyword: str) -> Anchor | None:
    """Первое место документа, где встречается ключевое слово.

    Поиск идёт по полной фразе, затем по первому слову (например, только по
    названию месяца), затем — по титульной строке документа. Замечание без
    ссылки на фрагмент недопустимо, поэтому пустой результат не возвращается.
    """
    if doc is None:
        return None
    key = normalize(keyword)
    candidates = [key]
    parts = [part for part in key.split() if len(part) > 3]
    if parts:
        candidates.append(parts[0])
    for candidate in candidates:
        for page in doc.pages:
            for line in page.lines:
                if candidate and candidate in normalize(line.text):
                    return Anchor(page.number, (line.x0, line.y0, line.x1, line.y1), line.text)
    for page in doc.pages[:2]:
        for line in page.lines:
            if len(line.text.strip()) > 8:
                return Anchor(page.number, (line.x0, line.y0, line.x1, line.y1), line.text)
    return None


# --------------------------------------------------------------------------
# Акт / УПД
# --------------------------------------------------------------------------

def check_act_row_arithmetic(ctx: AuditContext) -> CheckResult:
    """Стоимость строки акта = количество × цена (план и факт)."""
    result = CheckResult(check_id="C04_ACT_ROW_ARITH", subject="Акт/УПД: арифметика строк")
    if ctx.act is None:
        result.skipped_reason = "Акт/УПД не разобран"
        return result

    for label, qty, price, cost, suffix in (
        ("план", "qty", "price", "cost", ""),
        ("факт", "qty_fact", "price_fact", "cost_fact", " (фактически оказано)"),
        ("УПД", "qty_fact", "net_price", "net_cost", " (без НДС)"),
    ):
        for item in ctx.act.items:
            q = getattr(item, qty)
            p = getattr(item, price)
            c = getattr(item, cost)
            if q is None or p is None or c is None:
                continue
            expected = q2(q * p)
            # Цена за единицу округлена до копеек, поэтому при большом
            # количестве расхождение в несколько копеек — нормальный артефакт.
            row_tolerance = TOLERANCE + abs(q) * Decimal("0.005")
            if abs(expected - c) > row_tolerance:
                result.findings.append(
                    Finding(
                        check_id=result.check_id,
                        category="arithmetic",
                        title=f"Стоимость позиции акта не равна количеству × цене: {item.label}",
                        explanation=(
                            f"В акте по позиции п. {item.number}{suffix} указано "
                            f"{number(q)} × {money(p)} = {money(expected)}, "
                            f"а в документе стоит {money(c)}."
                        ),
                        severity="high",
                        confidence=0.99,
                        evidence=_clean([_ev(ctx.act_doc, item.anchor, f"позиция {item.number}")]),
                        values={
                            "position": item.number,
                            "kind": label,
                            "qty": str(q),
                            "price": str(p),
                            "declared": str(c),
                            "expected": str(expected),
                        },
                    )
                )
    result.ok = not result.findings
    return result


def check_act_total(ctx: AuditContext) -> CheckResult:
    """Сумма строк акта = «ВСЕГО», а «ИТОГО» = «ВСЕГО» минус неподтверждённые расходы."""
    result = CheckResult(check_id="C05_ACT_TOTAL", subject="Акт/УПД: итоговые суммы")
    if ctx.act is None:
        result.skipped_reason = "Акт/УПД не разобран"
        return result

    plan_rows = [i.cost for i in ctx.act.items if i.cost is not None]
    fact_rows = [i.cost_fact for i in ctx.act.items if i.cost_fact is not None]

    if plan_rows and ctx.act.total_plan:
        total_plan = q2(sum(plan_rows))
        if _coverage(total_plan, ctx.act.total_plan) >= 0.9 and abs(total_plan - ctx.act.total_plan) > TOLERANCE:
            result.findings.append(
                Finding(
                    check_id=result.check_id,
                    category="arithmetic",
                    title="Сумма строк акта не совпадает с итогом «ВСЕГО»",
                    explanation=(
                        f"Сумма извлечённых строк акта — {money(total_plan)}, "
                        f"в документе указано {money(ctx.act.total_plan)}. "
                        f"Разница {money(abs(ctx.act.total_plan - total_plan))}."
                    ),
                    severity="high",
                    confidence=0.9,
                    evidence=_clean([_ev(ctx.act_doc, ctx.act.totals_anchor or ctx.act.table_anchor, "строка итога акта")]),
                    values={"sum_rows": str(total_plan), "declared": str(ctx.act.total_plan)},
                )
            )

    if fact_rows and ctx.act.vsego_fact:
        total_fact = q2(sum(fact_rows))
        if _coverage(total_fact, ctx.act.vsego_fact) >= 0.9 and abs(total_fact - ctx.act.vsego_fact) > TOLERANCE:
            result.findings.append(
                Finding(
                    check_id=result.check_id,
                    category="arithmetic",
                    title="Сумма фактически оказанных услуг не совпадает с итогом «ВСЕГО»",
                    explanation=(
                        f"Сумма фактических затрат по строкам — {money(total_fact)}, "
                        f"в итоге акта указано {money(ctx.act.vsego_fact)}."
                    ),
                    severity="high",
                    confidence=0.85,
                    evidence=_clean([_ev(ctx.act_doc, ctx.act.totals_anchor or ctx.act.table_anchor, "строка итога акта")]),
                    values={"sum_rows": str(total_fact), "declared": str(ctx.act.vsego_fact)},
                )
            )

    # ИТОГО = ВСЕГО − неподтверждённые расходы.
    if ctx.act.vsego_fact and ctx.act.total_fact and ctx.act.unconfirmed is not None:
        expected = q2(ctx.act.vsego_fact - ctx.act.unconfirmed)
        if abs(expected - ctx.act.total_fact) > TOLERANCE:
            result.findings.append(
                Finding(
                    check_id=result.check_id,
                    category="arithmetic",
                    title="Итог акта не равен «ВСЕГО» минус неподтверждённые расходы",
                    explanation=(
                        f"Оказано услуг на {money(ctx.act.vsego_fact)}, "
                        f"неподтверждённые расходы — {money(ctx.act.unconfirmed)}, "
                        f"значит к оплате {money(expected)}, а в акте указано {money(ctx.act.total_fact)}."
                    ),
                    severity="high",
                    confidence=0.9,
                    evidence=_clean([_ev(ctx.act_doc, ctx.act.totals_anchor or ctx.act.table_anchor, "строка итога акта")]),
                    values={
                        "vsego": str(ctx.act.vsego_fact),
                        "unconfirmed": str(ctx.act.unconfirmed),
                        "expected": str(expected),
                        "declared": str(ctx.act.total_fact),
                    },
                )
            )
    result.ok = not result.findings
    return result


def check_vat(ctx: AuditContext) -> CheckResult:
    """НДС в сумме = сумма × ставка / (1 + ставка)."""
    result = CheckResult(check_id="C06_VAT", subject="Расчёт НДС")
    rate = ctx.calc.vat_rate if ctx.calc is not None else Decimal("0.20")

    pairs: list[tuple[str, Decimal | None, Decimal | None, Document | None, Anchor | None]] = []
    if ctx.act is not None:
        pairs.append(("акт", ctx.act.total_fact or ctx.act.total_plan, ctx.act.vat, ctx.act_doc, ctx.act.table_anchor))
    if ctx.inv is not None:
        pairs.append(("счёт", ctx.inv.amount, ctx.inv.vat, ctx.inv_doc, ctx.inv.anchor))

    checked = 0
    for label, gross, vat, doc, anchor in pairs:
        if gross is None or vat is None or gross == 0:
            continue
        if "не облагается" in normalize(doc.text[:4000] if doc else ""):
            continue
        checked += 1
        if ctx.act and doc is ctx.act_doc and ctx.act.tax_rate is not None:
            rate = ctx.act.tax_rate
        expected = vat_from_gross(gross, rate)
        if abs(expected - vat) > Decimal("0.02"):
            result.findings.append(
                Finding(
                    check_id=result.check_id,
                    category="arithmetic",
                    title=f"НДС в {label}е не соответствует ставке {rate * 100:.0f}%",
                    explanation=(
                        f"При сумме {money(gross)} и ставке {rate * 100:.0f}% "
                        f"НДС должен быть {money(expected)}, а указано {money(vat)}."
                    ),
                    severity="medium",
                    confidence=0.9,
                    evidence=_clean([_ev(doc, anchor, f"НДС в {label}е")]),
                    values={"gross": str(gross), "declared_vat": str(vat), "expected_vat": str(expected)},
                )
            )
    if checked == 0:
        result.skipped_reason = "НДС не облагается или не найден"
        return result
    result.ok = not result.findings
    return result


# --------------------------------------------------------------------------
# Реквизиты и периоды
# --------------------------------------------------------------------------

def check_period_consistency(ctx: AuditContext) -> CheckResult:
    """Отчётный период одинаков во всех документах комплекта."""
    result = CheckResult(check_id="C08_PERIOD", subject="Отчётный период")
    sources: list[tuple[str, Period | None, Document | None]] = []

    if ctx.act is not None:
        sources.append(("акт", ctx.act.period, ctx.act_doc))
    if ctx.inv is not None:
        sources.append(("счёт", ctx.inv.period, ctx.inv_doc))
    fin_period = document_period(ctx.fin_doc)
    if fin_period is not None:
        sources.append(("финансовый отчёт", fin_period, ctx.fin_doc))
    content_period = document_period(ctx.content_doc)
    if content_period is not None:
        sources.append(("содержательный отчёт", content_period, ctx.content_doc))

    known = [(label, period, doc) for label, period, doc in sources if period is not None and period.start]
    if len(known) < 2:
        result.skipped_reason = "Период указан менее чем в двух документах"
        return result

    # Та же опора, что используется для первички и содержательного отчёта.
    reference = ctx.period if ctx.period and ctx.period.start else known[0][1]
    _, base_period, base_doc = next((item for item in known if item[1] == reference), known[0])

    def matches(p):
        # Если в назначении указан только месяц, год выставления счёта не
        # доказывает год оказания услуги.
        if p.year_inferred or base_period.year_inferred:
            return p.start.month == base_period.start.month
        return p.same_month(base_period)

    votes = sum(matches(period) for _, period, _ in known)
    for _, period, doc in known:
        if matches(period):
            continue
        result.findings.append(
            Finding(
                check_id=result.check_id,
                category="period_mismatch",
                title=f"Отчётный период в документе «{doc_label(doc)}» не совпадает с остальными",
                explanation=(
                    f"В документе «{doc_label(doc)}» отчётный период — {period.label}, "
                    f"а в документе «{doc_label(base_doc)}» — {base_period.label}. "
                    "Сверьте оба периода с условиями договора."
                ),
                severity="high",
                confidence=0.85,
                evidence=_clean([
                    _ev(doc, _first_anchor(doc, period.label), f"период: {period.label}"),
                    _ev(base_doc, _first_anchor(base_doc, base_period.label), f"период: {base_period.label}"),
                ]),
                values={
                    "document_period": period.to_dict(),
                    "reference_period": base_period.to_dict(),
                    "documents_in_period": votes,
                },
            )
        )
    result.ok = not result.findings
    return result


def check_contract_number(ctx: AuditContext) -> CheckResult:
    """Номер договора одинаков во всех документах комплекта."""
    result = CheckResult(check_id="C09_DOC_NUMBER", subject="Реквизиты договора")
    numbers: list[tuple[str, str, Document | None]] = []
    if ctx.contract_number:
        numbers.append(("договор", ctx.contract_number, ctx.contract))
    if ctx.act is not None and ctx.act.contract_number:
        numbers.append(("акт", ctx.act.contract_number, ctx.act_doc))
    if ctx.inv is not None and ctx.inv.contract_number:
        numbers.append(("счёт", ctx.inv.contract_number, ctx.inv_doc))

    if len(numbers) < 2:
        result.skipped_reason = "Номер договора указан менее чем в двух документах"
        return result

    reference = None
    for label, value, doc in numbers:
        if skeleton(value) and reference is None and doc is ctx.contract:
            reference = (label, value, doc)
    if reference is None:
        reference = numbers[0]

    ref_skeleton = skeleton(reference[1])
    for label, value, doc in numbers:
        if doc is reference[2]:
            continue
        sk = skeleton(value)
        if not sk or sk == ref_skeleton:
            continue
        if sk.endswith(ref_skeleton) or ref_skeleton.endswith(sk):
            continue
        result.findings.append(
            Finding(
                check_id=result.check_id,
                category="id_mismatch",
                title=f"Номер договора в документе «{doc_label(doc)}» отличается",
                explanation=(
                    f"В документе «{doc_label(doc)}» указан договор № {value}, "
                    f"а в «{doc_label(reference[2])}» — № {reference[1]}. "
                    f"Проверьте, что документы относятся к одному договору."
                ),
                severity="high",
                confidence=0.8,
                evidence=_clean([
                    _ev(doc, _first_anchor(doc, value), f"№ {value}"),
                    _ev(reference[2], _first_anchor(reference[2], reference[1]), f"№ {reference[1]}"),
                ]),
                values={"document_number": value, "reference_number": reference[1]},
            )
        )
    result.ok = not result.findings
    return result


# --------------------------------------------------------------------------
# Финансовая таблица и сверки
# --------------------------------------------------------------------------

def check_fin_sums(ctx: AuditContext) -> CheckResult:
    """Сумма строк финансовой таблицы = её итог (по калькуляции и по факту)."""
    result = CheckResult(check_id="C11_FIN_SUMS", subject="Финансовая таблица: итоги")
    if ctx.fin is None:
        result.skipped_reason = "Финансовая таблица не разобрана"
        return result

    calc_rows = [r.calc_cost for r in ctx.fin.rows if r.calc_cost is not None]
    fact_rows = [r.fact_cost for r in ctx.fin.rows if r.fact_cost is not None]

    for label, rows, declared in (
        ("по калькуляции", calc_rows, ctx.fin.total_calc),
        ("фактических затрат", fact_rows, ctx.fin.total_fact),
    ):
        if not rows or not declared:
            continue
        total = q2(sum(rows))
        if _coverage(total, declared) < 0.9:
            result.skipped_reason = (
                f"Извлечены не все строки финансовой таблицы ({money(total)} из {money(declared)})"
            )
            continue
        if abs(total - declared) > TOLERANCE:
            result.findings.append(
                Finding(
                    check_id=result.check_id,
                    category="arithmetic",
                    title=f"Итог финансовой таблицы не равен сумме строк ({label})",
                    explanation=(
                        f"Сумма строк {label} — {money(total)}, "
                        f"а в итоге таблицы указано {money(declared)}. "
                        f"Разница {money(abs(declared - total))}."
                    ),
                    severity="high",
                    confidence=0.9,
                    evidence=_clean([_ev(ctx.fin_doc, ctx.fin.totals_anchor or ctx.fin.anchor, "финансовая таблица")]),
                    values={"sum_rows": str(total), "declared": str(declared), "basis": label},
                )
            )
    result.ok = not result.findings
    return result


def check_fin_positions(ctx: AuditContext) -> CheckResult:
    """Позиции финансовой таблицы соответствуют калькуляции и её порядку."""
    result = CheckResult(check_id="C12_FIN_POSITIONS", subject="Финансовая таблица: состав и порядок")
    if ctx.fin is None or ctx.calc is None:
        result.skipped_reason = "Нужны финансовая таблица и калькуляция"
        return result
    if len(ctx.fin.rows) < 2:
        if (ctx.fin.rows and re.fullmatch(r"\d+(?:\.\d+)*\s*[-–]\s*\d+(?:\.\d+)*", ctx.fin.rows[0].number)
                and len(ctx.calc.items) >= 2):
            row = ctx.fin.rows[0]
            result.findings.append(Finding(
                result.check_id, "structure", "В финансовой таблице объединены позиции калькуляции",
                f"Вместо {len(ctx.calc.items)} позиций указана одна строка «{row.name}» "
                f"с диапазоном {row.number} и единицей «{row.unit}». "
                "По п. 5.3.2 регламента проверьте нумерацию, единицы и разбивку стоимости.",
                "high", .94, _clean([_ev(ctx.fin_doc, row.anchor, "Объединённая позиция")]),
                values={"row": row.number, "planned": len(ctx.calc.items), "unit": row.unit}))
            return result
        result.skipped_reason = "Финансовая таблица разобрана частично"
        return result

    calc_numbers = [normalize_name(i.number) for i in ctx.calc.items if i.number]
    if not calc_numbers:
        result.skipped_reason = "В калькуляции нет нумерованных позиций"
        return result
    calc_set = set(calc_numbers)
    fin_numbers = [normalize_name(r.number) for r in ctx.fin.rows if r.number]

    missing = [n for n in calc_numbers if n not in set(fin_numbers)]
    extra = [n for n in fin_numbers if n not in calc_set]

    rows_by_number = {normalize_name(r.number): r for r in ctx.fin.rows if r.number}
    calc_by_number = {normalize_name(i.number): i for i in ctx.calc.items if i.number}

    # Номер есть в калькуляции, но строка под ним — про другую услугу:
    # значит, нумерация таблицы сдвинута относительно калькуляции.
    misnumbered = 0
    for row in ctx.fin.rows:
        key = normalize_name(row.number)
        calc_item = calc_by_number.get(key)
        if calc_item is None or not row.name:
            continue
        overlap = _name_overlap(row.name, calc_item.name)
        if overlap < 0.3:
            misnumbered += 1

    # Массовое несовпадение нумерации — это не набор «лишних позиций»,
    # а дефект структуры таблицы: она не повторяет нумерацию калькуляции.
    if misnumbered >= 2 or len(extra) > 2 or (fin_numbers and len(extra) > 0.4 * len(fin_numbers)):
        result.findings.append(
            Finding(
                check_id=result.check_id,
                category="structure",
                title="Нумерация строк финансовой таблицы не соответствует калькуляции",
                explanation=(
                    f"Из {len(fin_numbers)} строк финансовой таблицы {len(extra)} имеют номера, "
                    f"которых нет в калькуляции. По п. 5.3.2 Регламента подготовки отчётной "
                    f"документации нумерация и последовательность строк должны повторять калькуляцию."
                ),
                severity="medium",
                confidence=0.8,
                evidence=_clean([_ev(ctx.fin_doc, ctx.fin.totals_anchor or ctx.fin.anchor, "финансовая таблица")]),
                values={
                    "report_numbers": fin_numbers[:20],
                    "calc_numbers": calc_numbers[:20],
                    "misnumbered_rows": misnumbered,
                },
            )
        )
    else:
        for number_value in extra:
            row = rows_by_number[number_value]
            result.findings.append(
                Finding(
                    check_id=result.check_id,
                    category="extra_item",
                    title=f"В финансовой таблице есть позиция вне калькуляции: п. {number_value}",
                    explanation=(
                        f"Строка «{row.name}» (п. {number_value}, {money(row.fact_cost)}) "
                        f"отсутствует в калькуляции к договору. "
                        f"Расход по позиции, которой нет в смете, требует обоснования."
                    ),
                    severity="high",
                    confidence=0.85,
                    evidence=_clean([_ev(ctx.fin_doc, row.anchor, f"п. {number_value}")]),
                    values={"position": number_value, "name": row.name, "amount": str(row.fact_cost)},
                )
            )

    # Отсутствие позиции калькуляции в финансовой таблице само по себе не
    # нарушение: отчёт составляется за конкретный период, и часть позиций
    # может быть не задействована. Поэтому такие строки не порождают замечаний.
    # Порядок строк должен повторять нумерацию калькуляции (п. 5.3.2 Регламента).
    common = [n for n in fin_numbers if n in calc_set]
    calc_order = [n for n in calc_numbers if n in set(common)]
    if len(common) >= 3 and common != calc_order:
        first_divergence = next(
            (i for i in range(min(len(common), len(calc_order))) if common[i] != calc_order[i]),
            None,
        )
        detail = ""
        if first_divergence is not None:
            detail = (
                f" Первое расхождение — строка {first_divergence + 1}: "
                f"в отчёте п. {common[first_divergence]}, "
                f"в калькуляции п. {calc_order[first_divergence]}."
            )
        result.findings.append(
            Finding(
                check_id=result.check_id,
                category="structure",
                title="Порядок строк финансовой таблицы не совпадает с последовательностью калькуляции",
                explanation=(
                    "По п. 5.3.2 Регламента подготовки отчётной документации порядок указания "
                    "затрат должен в точности соответствовать последовательности пунктов "
                    f"калькуляции.{detail}"
                ),
                severity="medium",
                confidence=0.8,
                evidence=_clean([_ev(ctx.fin_doc, ctx.fin.totals_anchor or ctx.fin.anchor, "финансовая таблица")]),
                values={"report_order": common, "calc_order": calc_order},
                recommendation="manual_review",
            )
        )
    result.ok = not result.findings
    return result


def check_act_vs_fin(ctx: AuditContext) -> CheckResult:
    """Сумма факта в акте = итог фактических затрат финансового отчёта."""
    result = CheckResult(check_id="C13_ACT_VS_FIN", subject="Сверка акта и финансового отчёта")
    if ctx.act is None or ctx.fin is None:
        result.skipped_reason = "Нужны акт и финансовая таблица"
        return result
    if len(ctx.fin.rows) < 2:
        result.skipped_reason = "Финансовая таблица разобрана частично"
        return result
    act_fact = ctx.act.total_fact or ctx.act.payable
    fin_fact = ctx.fin.accepted if ctx.fin.accepted is not None else ctx.fin.total_fact
    if act_fact is None or fin_fact is None:
        result.skipped_reason = "Не удалось определить фактические суммы"
        return result
    if abs(act_fact - fin_fact) > TOLERANCE:
        result.findings.append(
            Finding(
                check_id=result.check_id,
                category="amount_mismatch",
                title="Фактическая сумма в акте не совпадает с итогом финансового отчёта",
                explanation=(
                    f"В акте фактически оказано услуг на {money(act_fact)}, "
                    f"а итог фактических затрат в финансовом отчёте — {money(fin_fact)}. "
                    f"Разница {money(abs(act_fact - fin_fact))}."
                ),
                severity="high",
                confidence=0.85,
                evidence=_clean([
                    _ev(ctx.act_doc, ctx.act.totals_anchor or ctx.act.table_anchor, "строка итога акта"),
                    _ev(ctx.fin_doc, ctx.fin.totals_anchor or ctx.fin.anchor, "итог финансовой таблицы"),
                ]),
                values={"act_total": str(act_fact), "fin_total": str(fin_fact)},
            )
        )
    result.ok = not result.findings
    return result


def check_invoice_vs_act(ctx: AuditContext) -> CheckResult:
    """Сумма счёта = сумма, подлежащая уплате по акту."""
    result = CheckResult(check_id="C14_INVOICE_VS_ACT", subject="Сверка счёта и акта")
    if ctx.inv is None or ctx.act is None:
        result.skipped_reason = "Нужны счёт и акт"
        return result
    if ctx.inv.amount is None:
        result.skipped_reason = "Сумма счёта не извлечена"
        return result
    reference = ctx.act.payable or ctx.act.total_fact
    if reference is None:
        result.skipped_reason = "Сумма к уплате по акту не извлечена"
        return result
    if abs(ctx.inv.amount - reference) > TOLERANCE:
        result.findings.append(
            Finding(
                check_id=result.check_id,
                category="amount_mismatch",
                title="Сумма счёта не совпадает с суммой к оплате по акту",
                explanation=(
                    f"Счёт выставлен на {money(ctx.inv.amount)}, "
                    f"а по акту к уплате — {money(reference)}. "
                    f"Разница {money(abs(ctx.inv.amount - reference))}."
                ),
                severity="high",
                confidence=0.85,
                evidence=_clean([
                    _ev(ctx.inv_doc, ctx.inv.anchor, "сумма счёта"),
                    _ev(ctx.act_doc, ctx.act.totals_anchor or ctx.act.table_anchor, "сумма к уплате"),
                ]),
                values={"invoice": str(ctx.inv.amount), "act": str(reference)},
            )
        )
    result.ok = not result.findings
    return result


def check_act_vs_calc(ctx: AuditContext) -> CheckResult:
    """Цены и объёмы позиций акта соответствуют калькуляции."""
    result = CheckResult(check_id="C15_ACT_VS_CALC", subject="Сверка акта и калькуляции")
    if ctx.act is None or ctx.calc is None:
        result.skipped_reason = "Нужны акт и калькуляция"
        return result

    calc_by_number = {normalize_name(i.number): i for i in ctx.calc.items if i.number}
    compared = 0
    for item in ctx.act.items:
        key = normalize_name(item.number)
        calc_item = calc_by_number.get(key)
        if calc_item is None or calc_item.price is None:
            continue
        if item.price is None:
            continue
        compared += 1
        if not _price_matches(item.price, calc_item.price):
            result.findings.append(
                Finding(
                    check_id=result.check_id,
                    category="amount_mismatch",
                    title=f"Цена позиции в акте не совпадает с калькуляцией: п. {item.number}",
                    explanation=(
                        f"В акте по позиции п. {item.number} «{item.name}» цена {money(item.price)}, "
                        f"а в калькуляции — {money(calc_item.price)}."
                    ),
                    severity="high",
                    confidence=0.9,
                    evidence=_clean([
                        _ev(ctx.act_doc, item.anchor, f"п. {item.number}"),
                        _ev(ctx.contract, calc_item.anchor, f"п. {calc_item.number}"),
                    ]),
                    values={"act_price": str(item.price), "calc_price": str(calc_item.price)},
                )
            )
    if compared == 0:
        result.skipped_reason = "Не удалось сопоставить позиции акта и калькуляции"
        return result
    result.ok = not result.findings
    return result


def check_act_names_vs_calc(ctx: AuditContext) -> CheckResult:
    """Состав услуг в акте/УПД соответствует калькуляции.

    Применяется только к документам, таблица которых не разобралась: там
    состав приходится восстанавливать по тексту. Если таблица разобрана,
    работают построчные сверки, и счёт позиций может законно отличаться
    (акт за месяц против калькуляции на весь срок).
    """
    result = CheckResult(check_id="C40_ACT_NAMES", subject="Состав услуг в акте и калькуляции")
    if ctx.calc is None or ctx.act_doc is None:
        result.skipped_reason = "Нужны калькуляция и акт/УПД"
        return result
    if ctx.act is not None and len(ctx.act.items) >= 2:
        result.skipped_reason = "Таблица акта разобрана — работают построчные сверки"
        return result

    calc_names = [item.name for item in ctx.calc.items if item.name and len(item.name) > 8]
    if len(calc_names) < 3:
        result.skipped_reason = "В калькуляции мало позиций для сравнения"
        return result

    act_text = normalize(ctx.act_doc.text)
    matched = sum(1 for name in calc_names if _name_overlap(name, act_text) > 0.0 and _text_contains(act_text, name))
    if matched >= 2:
        result.ok = True
        return result

    result.findings.append(
        Finding(
            check_id=result.check_id,
            category="content",
            title="Состав услуг в акте/УПД не соответствует калькуляции",
            explanation=(
                f"В калькуляции {len(calc_names)} позиций, а в документе «{ctx.act_doc.name}» "
                f"найдено совпадающих наименований — {matched}. "
                "Проверьте единицы измерения, количество и разбивку сумм по позициям."
            ),
            severity="high",
            confidence=0.65,
            evidence=[_ev(ctx.act_doc, _first_anchor(ctx.act_doc, "услуг"), "документ о приёмке")],
            values={"calc_positions": len(calc_names), "matched": matched},
        )
    )
    result.ok = False
    return result


def _text_contains(haystack: str, phrase: str) -> bool:
    """Встречаются ли в тексте все значимые слова наименования."""
    tokens = [t for t in content_tokens(phrase) if len(t) > 3]
    if not tokens:
        return False
    return all(token in haystack for token in tokens)


ALL_CHECKS = (
    check_calc_row_arithmetic,
    check_calc_total,
    check_act_row_arithmetic,
    check_act_total,
    check_vat,
    check_amount_words,
    check_period_consistency,
    check_contract_number,
    check_fin_sums,
    check_fin_positions,
    check_act_vs_fin,
    check_invoice_vs_act,
    check_act_vs_calc,
    check_act_names_vs_calc,
)
