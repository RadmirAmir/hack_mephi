"""Воспроизводимое покрытие тем экспертных замечаний.

Правила соответствия объявлены отдельно от аудитора. Они не используются
при извлечении фактов, не добавляют замечаний и не меняют их порядок.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from ..io.load import discover
from ..norm.ru import normalize
from ..runner import run_audit
from .gold import GoldItem, GoldSet, load_gold


# Толкование проверяемых тем для выданного частичного эталона.
# Одна составная запись засчитывается при обнаружении хотя бы одной её проблемы.
# Простое совпадение документа, страницы, номера или цитаты баллов не даёт.
TOPICS = (
    (r"неверно указаны количество и, как следствие", ("C45_DELIVERIES",)),
    (r"неверно указаны сумма, отчетный период", ("C14_INVOICE_VS_ACT", "C08_PERIOD", "C25_INVOICE_DATE")),
    (r"отсутствует подтверждение выполнения пункта", ("C50_SPEC_EVIDENCE",)),
    (r"количество рассылок", ("C45_DELIVERIES",)),
    (r"скриншоте.*время", ("C43_SCAN_DATES", "C26_SCREENSHOT_DATES")),
    (r"скриншоте.*(?:период|дат)", ("C43_SCAN_DATES", "C26_SCREENSHOT_DATES")),
    (r"неверно указаны страницы размещения", ("C47_PAGE_REFERENCES",)),
    (r"строка \d+.*стоимость фактических затрат", ("C28_PRIMARY_AMOUNT",)),
    (r"дата бухгалтерской справки", ("C33_NOTE_DATE",)),
    (r"не предусмотрена техническим заданием", ("C50_SPEC_EVIDENCE",)),
    (r"сумма фактических затрат по строкам", ("C46_STAFF_TOTAL",)),
    (r"табель.*за другой отчетный период", ("C29_TIMESHEET_PERIOD", "C18_ATTACHED_PERIOD")),
    (r"разные номера заявок", ("C19_APPLICATION_IDS",)),
    (r"прибыль", ("C20_PROFIT_ITEM",)),
    (r"поручение по (?:зарплате|единому налоговому)", ("C49_PAYMENT_BASIS", "C18_ATTACHED_PERIOD")),
    (r"неверный счет-оферта", ("C30_PRIMARY_REFS",)),
    (r"отсутствует платежное поручение", ("C39_INVOICE_PAYMENT", "C27_PRIMARY_PRESENT")),
    (r"комментариях платежного поручения", ("C34_PURPOSE_INVOICE",)),
    (r"поручение по оплате подписки", ("C18_ATTACHED_PERIOD",)),
    (r"в пояснительной записке", ("C31_EXPLANATORY",)),
    (r"приложение.*в шапке", ("C24_ACT_HEADER",)),
    (r"ошибка в наименовании услуги", ("C42_SERVICE_NAME",)),
    (r"титульный лист", ("C23_REPORT_TITLE",)),
    (r"п\. 4\.3\.1", ("C35_CONTENT_STRUCTURE",)),
    (r"п\. 4\.4", ("C32_REPORT_IMAGES",)),
    (r"п\. 4\.7", ("C51_COVERAGE",)),
    (r"неверно указан номер табеля", ("C48_TIMESHEET_ID",)),
    (r"наименование услуг, единицы измерения", ("C40_ACT_NAMES",)),
    (r"фото.*неверно указана дата", ("C44_EVENT_PHOTOS",)),
    (r"п\. 5\.3\.2", ("C12_FIN_POSITIONS",)),
    (r"отсутствует курс валют", ("C22_CURRENCY_RATE",)),
)


def _topic(item):
    return next((checks for pattern, checks in TOPICS if re.search(pattern, normalize(item.text))), ())


def _fits(item: GoldItem, finding: dict) -> bool:
    if finding["check_id"] not in _topic(item):
        return False
    evidence = [e for e in finding["evidence"] if e["role"] == item.doc_kind and e.get("quote")]
    if not evidence:
        return False
    if finding["check_id"] == "C45_DELIVERIES":
        # В одной проверке две самостоятельные проблемы: акт и перечисление работ.
        if evidence[0] != finding["evidence"][0]:
            return False
    if finding["check_id"] == "C48_TIMESHEET_ID":
        # В DOCX указана с. 2, но в PDF это оглавление. Реквизиты на с. 3,
        # сам табель — с. 5. Требуем ссылку именно на указанный в эталоне бланк.
        m = re.search(r"представленного на [сc]\.\s*(\d+)", normalize(item.text))
        if m:
            return any(e["page"] == int(m[1]) for e in evidence)
    if finding["check_id"] == "C50_SPEC_EVIDENCE":
        if "отсутствует подтверждение" in normalize(item.text):
            if finding["category"] != "missing_item" or finding["values"]["section"] not in item.text:
                return False
        elif finding["category"] != "extra_item":
            return False
    if item.page and all(e["page"] != item.page for e in evidence):
        return False
    if "скриншоте" in normalize(item.text):
        if ("время" in normalize(item.text)) != ("врем" in normalize(finding["title"])):
            return False
    return True


def score_payloads(payloads: list[dict], gold: GoldSet) -> dict:
    packages, matches = [], []
    for p in payloads:
        name = p["package_id"]
        contract, _, variant = name.rpartition(" / ")
        contract = contract.split(" / ")[-1]
        role = {"с ошибками": "errors", "принятый": "accepted"}.get(normalize(variant), "unlabelled")
        items = gold.for_contract(contract) if role == "errors" else []
        used = set()
        current = []
        for item in items:
            finding = next((f for f in p["findings"] if f["id"] not in used and _fits(item, f)), None)
            status = "missed"
            if finding:
                used.add(finding["id"])
                status = "indirect" if finding["values"].get("indirect") else "direct"
            current.append({
                "package": name, "gold": item.text, "role": item.doc_kind, "page": item.page,
                "status": status, "matched": status == "direct",
                "finding": finding["id"] if finding else None, "check": finding["check_id"] if finding else None,
                "evidence_pages": [e["page"] for e in finding["evidence"]
                                   if e["role"] == item.doc_kind] if finding else [],
                "topic_known": bool(_topic(item)),
            })
        matches.extend(current)
        packages.append({
            "package": name, "variant": role, "findings": len(p["findings"]),
            "gold": len(items), "found": sum(m["matched"] for m in current),
            "indirect": sum(m["status"] == "indirect" for m in current),
            "unmatched_findings": [f["id"] for f in p["findings"] if f["id"] not in used],
        })
    found = sum(m["matched"] for m in matches)
    indirect = sum(m["status"] == "indirect" for m in matches)
    return {
        "method": "Тема + тип документа + место в источнике. Один сигнал на пункт. "
                  "Для составного пункта достаточно одной подтверждаемой проблемы. "
                  "Косвенные сигналы не входят в полноту. Разметка частичная, precision не оценивается.",
        "gold_items": len(gold), "evaluated_gold_items": len(matches), "recall_found": found,
        "recall": round(found / len(matches), 4) if matches else None,
        "indirect": indirect, "missed": len(matches)-found-indirect,
        "findings_total_errors": sum(p["findings"] for p in packages if p["variant"] == "errors"),
        "findings_total_accepted": sum(p["findings"] for p in packages if p["variant"] == "accepted"),
        "packages": packages, "matches": matches,
    }


def run_evaluation(root: str, gold_path: str, out_dir: str = "out", vision=None) -> dict:
    packages, _ = discover(root)
    payloads = [run_audit(p, vision=vision).to_dict() for p in packages]
    metrics = score_payloads(payloads, load_gold(gold_path))
    if not metrics["evaluated_gold_items"]:
        raise ValueError("Нет размеченных комплектов для сопоставления. Проверьте названия каталогов.")
    os.makedirs(out_dir, exist_ok=True)
    for name, data in (("evaluation", metrics), ("findings", payloads)):
        Path(out_dir, name + ".json").write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf8")
    return metrics


def print_metrics(metrics: dict) -> None:
    print(metrics["method"])
    print(f"Прямое покрытие {metrics['recall_found']}/{metrics['evaluated_gold_items']} "
          f"({metrics['recall']:.1%}), косвенных сигналов {metrics['indirect']}, пропущено {metrics['missed']}")
    for p in metrics["packages"]:
        print(f"{p['package']} · замечаний {p['findings']} · прямое покрытие {p['found']}/{p['gold']}")
    for item in metrics["matches"]:
        if not item["matched"]:
            print(f"{item['status']} · {item['package']} · {item['gold']}")
