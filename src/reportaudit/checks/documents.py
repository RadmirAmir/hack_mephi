"""Проверки оформления самих отчётов: титульные листы и шапки документов.

Требования заданы Регламентом подготовки отчётной документации:
п. 4.2 — титульный лист содержательного отчёта содержит подписи Сторон,
наименование предмета и реквизиты договора; п. 5.2 — титульный лист
финансового отчёта содержит подпись Исполнителя.
"""

from __future__ import annotations

import re

from ..audit import AuditContext
from ..findings import CheckResult, Evidence, Finding
from ..model import Document
from ..norm.ru import normalize, prepare

_APPENDIX_HEADER_RE = re.compile(
    r"приложение\s*(?:№|n[оo°]?)\s*(\d+)\s*к\s*договору", re.IGNORECASE
)
_CONTRACT_IN_TITLE_RE = re.compile(r"(?:№|n[оo°]?)\s*([\wА-Яа-я\-/]{3,})", re.IGNORECASE)


def _title_text(doc: Document) -> str:
    return " ".join(prepare(doc.page(1).text if doc.page(1) else "").split())


def _evidence(doc: Document, quote: str, label: str) -> Evidence:
    page = doc.page(1)
    bbox = None
    if page is not None:
        for line in page.lines:
            if quote and quote[:30].lower() in line.text.lower():
                bbox = (line.x0, line.y0, line.x1, line.y1)
                break
    return Evidence(
        doc_id=doc.doc_id,
        doc_name=doc.name,
        role=doc.grouped_as,
        page=1,
        quote=quote[:300],
        bbox=bbox,
        label=label,
    )


def check_report_titles(ctx: AuditContext) -> CheckResult:
    """Титульные листы отчётов содержат обязательные элементы."""
    result = CheckResult(check_id="C23_REPORT_TITLE", subject="Титульные листы отчётов")
    checked = 0

    content = ctx.content_doc
    # На распознанных страницах номера и реквизиты часто искажены OCR:
    # структурные выводы по таким титулам делать нельзя.
    if (
        content is not None
        and content.page(1) is not None
        and len(content.page(1).words) > 20
        and not content.page(1).ocr_used
    ):
        title = _title_text(content)
        checked += 1
        missing = []
        if "согласовано" not in normalize(title):
            missing.append("отметка «СОГЛАСОВАНО» (подпись Заказчика)")
        if "утверждаю" not in normalize(title):
            missing.append("отметка «УТВЕРЖДАЮ» (подпись Исполнителя)")
        if not re.search(r"договор", normalize(title)):
            missing.append("ссылка на договор")
        if ctx.contract_number and not _mentions_number(title, ctx.contract_number):
            missing.append(f"номер договора {ctx.contract_number}")
        if missing:
            result.findings.append(
                Finding(
                    check_id=result.check_id,
                    category="structure",
                    title="Титульный лист содержательного отчёта не соответствует требованиям п. 4.2 Регламента",
                    explanation=(
                        "По п. 4.2 Регламента подготовки отчётной документации титульный лист "
                        "содержательного отчёта включает подписи Сторон, наименование предмета "
                        f"и реквизиты договора. На титульном листе не найдено: {'; '.join(missing)}."
                    ),
                    severity="medium",
                    confidence=0.65,
                    evidence=[_evidence(content, title[:200], "титульный лист")],
                    values={"missing": missing},
                )
            )

    fin = ctx.fin_doc
    if (
        fin is not None
        and fin.page(1) is not None
        and len(fin.page(1).words) > 20
        and not fin.page(1).ocr_used
    ):
        title = _title_text(fin)
        checked += 1
        missing = []
        if "утверждаю" not in normalize(title) and "исполнитель" not in normalize(title):
            missing.append("подпись Исполнителя («УТВЕРЖДАЮ»)")
        if ctx.contract_number and not _mentions_number(title, ctx.contract_number):
            missing.append(f"номер договора {ctx.contract_number}")
        if missing:
            result.findings.append(
                Finding(
                    check_id=result.check_id,
                    category="structure",
                    title="Титульный лист финансового отчёта не соответствует требованиям п. 5.2 Регламента",
                    explanation=(
                        "По п. 5.2 Регламента подготовки отчётной документации титульный лист "
                        "финансового отчёта включает подпись Исполнителя, наименование предмета "
                        f"и реквизиты договора. Не найдено: {'; '.join(missing)}."
                    ),
                    severity="medium",
                    confidence=0.65,
                    evidence=[_evidence(fin, title[:200], "титульный лист")],
                    values={"missing": missing},
                )
            )

    if checked == 0:
        result.skipped_reason = "Титульные листы не содержат текстового слоя"
        return result
    result.ok = not result.findings
    return result


def check_act_header(ctx: AuditContext) -> CheckResult:
    """Акт не должен быть оформлен как приложение к договору."""
    result = CheckResult(check_id="C24_ACT_HEADER", subject="Шапка акта/УПД")
    act = ctx.act_doc
    if act is None or act.page(1) is None:
        result.skipped_reason = "Акт/УПД отсутствует"
        return result

    head = _title_text(act)
    match = _APPENDIX_HEADER_RE.search(head)
    if not match:
        result.ok = True
        return result

    result.findings.append(
        Finding(
            check_id=result.check_id,
            category="structure",
            title="В шапке акта ошибочно указана ссылка на приложение к договору",
            explanation=(
                f"Документ начинается с надписи «Приложение № {match.group(1)} к Договору», "
                f"хотя сам является актом сдачи-приёмки оказанных услуг, а не приложением "
                f"к договору. Такая шапка искажает вид документа при приёмке."
            ),
            severity="medium",
            confidence=0.8,
            evidence=[_evidence(act, match.group(0)[:120], "шапка документа")],
            values={"appendix_number": match.group(1)},
        )
    )
    result.ok = False
    return result


def _mentions_number(title: str, number: str) -> bool:
    from ..norm.ids import skeleton

    target = skeleton(number)
    if not target:
        return True
    for match in _CONTRACT_IN_TITLE_RE.finditer(title):
        candidate = skeleton(match.group(1))
        if candidate and (candidate == target or candidate.endswith(target)):
            return True
    return False


def check_invoice_date(ctx: AuditContext) -> CheckResult:
    """Счёт на оплату выставлен не раньше окончания отчётного периода."""
    result = CheckResult(check_id="C25_INVOICE_DATE", subject="Дата счёта на оплату")
    if ctx.inv is None or ctx.inv.invoice_date is None:
        result.skipped_reason = "Дата счёта не извлечена"
        return result
    period = ctx.period or ctx.inv.period
    if period is None or period.end is None:
        result.skipped_reason = "Отчётный период не определён"
        return result
    if ctx.inv.invoice_date >= period.end:
        result.ok = True
        return result

    quote = ctx.inv.anchor.quote if ctx.inv.anchor else "Счет на оплату"
    result.findings.append(
        Finding(
            check_id=result.check_id,
            category="period_mismatch",
            title="Дата счёта на оплату раньше окончания отчётного периода",
            explanation=(
                f"Счёт выставлен {ctx.inv.invoice_date:%d.%m.%Y}, а отчётный период "
                f"заканчивается {period.end:%d.%m.%Y}. Счёт за период не может быть выставлен "
                f"до завершения оказания услуг — вероятно, указана неверная дата или период."
            ),
            severity="high",
            confidence=0.75,
            evidence=[_evidence(ctx.inv_doc, quote, "дата счёта")],
            values={
                "invoice_date": ctx.inv.invoice_date.isoformat(),
                "period_end": period.end.isoformat(),
            },
        )
    )
    result.ok = False
    return result


def check_report_images(ctx: AuditContext) -> CheckResult:
    """Содержательный отчёт содержит фотоматериалы (п. 4.4 Регламента)."""
    result = CheckResult(check_id="C32_REPORT_IMAGES", subject="Фотоматериалы в отчёте")
    doc = ctx.content_doc
    if doc is None:
        result.skipped_reason = "Содержательный отчёт отсутствует"
        return result
    if doc.page_count < 4:
        result.skipped_reason = "Отчёт слишком короткий для оценки"
        return result

    images = sum(page.image_count for page in doc.pages)
    if images > 0:
        result.ok = True
        return result

    result.findings.append(
        Finding(
            check_id=result.check_id,
            category="structure",
            title="В содержательном отчёте отсутствуют фотоматериалы и подтверждающие изображения",
            explanation=(
                f"По п. 4.4 Регламента подготовки отчётной документации основная часть "
                f"содержательного отчёта содержит данные и фотоматериалы, отражающие "
                f"исполнение услуг. В отчёте «{doc.name}» ({doc.page_count} стр.) "
                f"изображений нет ни на одной странице."
            ),
            severity="high",
            confidence=0.7,
            evidence=[_evidence(doc, "Содержательный отчёт", "титульный лист")],
            values={"pages": doc.page_count, "images": images},
        )
    )
    result.ok = False
    return result


def check_content_structure(ctx: AuditContext) -> CheckResult:
    """Содержание отчёта повторяет нумерацию и последовательность пунктов ТЗ.

    Требование п. 4.3.1 Регламента. Проверка опирается на два независимых
    признака: совпадение номеров разделов с пунктами ТЗ и совпадение их
    названий. Замечание выдаётся, только если не сходится ни то, ни другое,
    иначе отчёт, организованный по услугам калькуляции, ложно считался бы
    несоответствующим.
    """
    from ..extract.structure import toc_sections, tz_sections
    from ..norm.ru import content_tokens

    result = CheckResult(check_id="C35_CONTENT_STRUCTURE", subject="Структура отчёта и ТЗ")
    if ctx.contract is None or ctx.content_doc is None:
        result.skipped_reason = "Нужны договор с ТЗ и содержательный отчёт"
        return result

    tz = tz_sections(ctx.contract)
    toc = toc_sections(ctx.content_doc)
    if len(tz) < 3 or len(toc) < 3:
        result.skipped_reason = "Структура ТЗ или оглавления не распознана"
        return result

    by_number = {section.number: section for section in tz}

    def overlap(left: str, right: str) -> float:
        a = set(content_tokens(left))
        b = set(content_tokens(right))
        return len(a & b) / len(a | b) if a and b else 0.0

    number_hits = 0
    title_scores: list[float] = []
    for entry in toc:
        best = max(tz, key=lambda section: overlap(entry.title, section.title))
        score = overlap(entry.title, best.title)
        title_scores.append(score)
        if entry.number in by_number and score >= 0.3:
            number_hits += 1
        elif entry.number == best.number and score >= 0.3:
            number_hits += 1

    numbering_ratio = number_hits / len(toc)
    mean_title = sum(title_scores) / len(title_scores)
    if numbering_ratio >= 0.5 or mean_title >= 0.25:
        result.ok = True
        return result

    result.findings.append(
        Finding(
            check_id=result.check_id,
            category="structure",
            title="Содержание отчёта не повторяет нумерацию и последовательность пунктов ТЗ",
            explanation=(
                f"По п. 4.3.1 Регламента подготовки отчётной документации содержание отчёта "
                f"должно в точности соответствовать последовательности пунктов Технического "
                f"задания и повторять их нумерацию. В оглавлении отчёта — "
                f"{', '.join('п. ' + entry.number for entry in toc[:8])}, а в ТЗ таких пунктов "
                f"нет или их названия не совпадают."
            ),
            severity="medium",
            confidence=0.75,
            evidence=[_evidence(ctx.content_doc, toc[0].title, "оглавление отчёта")],
            values={
                "report_toc": [entry.number for entry in toc],
                "tz_sections": [section.number for section in tz][:20],
                "numbering_match": round(numbering_ratio, 2),
                "title_similarity": round(mean_title, 2),
            },
        )
    )
    result.ok = False
    return result


_SUBJECT_RE = re.compile(r"оказани\w*\s+((?:[а-яёa-z]+\s*){1,4})", re.IGNORECASE)


def _subject_phrase(text: str) -> list[str]:
    """Слова после «оказание» — наименование услуги в документе."""
    match = _SUBJECT_RE.search(prepare(text))
    if not match:
        return []
    words = re.findall(r"[А-Яа-яЁёA-Za-z]+", match.group(1).lower())
    return words[:4]


def check_act_service_name(ctx: AuditContext) -> CheckResult:
    """Наименование услуги в акте совпадает с предметом договора.

    В акте встречается «оказание услуги» вместо «оказание услуг» — форма
    слова меняет смысл предмета, и такой акт формально относится к другой
    услуге.
    """
    result = CheckResult(check_id="C42_SERVICE_NAME", subject="Наименование услуги в акте")
    if ctx.act_doc is None or ctx.act_doc.grouped_as != "act" or ctx.contract is None:
        result.skipped_reason = "Нужны акт и договор"
        return result

    contract_words = _subject_phrase(ctx.contract.text[:6000])
    act_words = _subject_phrase(ctx.act_doc.text[:4000])
    if len(contract_words) < 2 or len(act_words) < 2:
        result.skipped_reason = "Предмет услуги не распознан"
        return result

    limit = min(len(contract_words), len(act_words))
    # Сравниваем только словоформы одного и того же слова: «услуги»/«услуг»,
    # «маркетингу»/«маркетинг». Разные слова — это другой контекст фразы,
    # а не ошибка в наименовании услуги.
    diffs = []
    for i in range(limit):
        left, right = contract_words[i], act_words[i]
        if left == right:
            continue
        prefix = 4
        if len(left) >= prefix and len(right) >= prefix and left[:prefix] == right[:prefix]:
            diffs.append((left, right))
    if not diffs:
        result.ok = True
        return result

    pairs = "; ".join(f"«{a}» вместо «{b}»" for a, b in diffs[:2])
    result.findings.append(
        Finding(
            check_id=result.check_id,
            category="id_mismatch",
            title="Наименование услуги в акте не совпадает с предметом договора",
            explanation=(
                f"В договоре предмет определён как «оказание {' '.join(contract_words)}», "
                f"а в акте — «оказание {' '.join(act_words)}» ({pairs}). "
                f"Наименование услуги в акте должно дословно соответствовать предмету договора."
            ),
            severity="medium",
            confidence=0.7,
            evidence=[_evidence(ctx.act_doc, "оказание", "наименование услуги")],
            values={"contract": " ".join(contract_words), "act": " ".join(act_words)},
        )
    )
    result.ok = False
    return result


ALL_DOCUMENT_CHECKS = (
    check_report_titles,
    check_act_header,
    check_invoice_date,
    check_report_images,
    check_content_structure,
    check_act_service_name,
)
