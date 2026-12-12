"""Оценка качества аудита на эталонной разметке.

Считаются:
* recall — доля эталонных замечаний, для которых система выдала замечание
  в том же документе (и на той же странице, если она указана);
* ложные срабатывания на заведомо корректных комплектах — главный
  показатель аккуратности, поскольку приёмлемый уровень ошибок — единичный.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field

from ..io.load import discover
from ..norm.ru import content_tokens
from ..runner import AuditReport, run_audit
from .gold import GoldItem, GoldSet, load_gold

ROLE_BY_KIND = {
    "act": {"act"},
    "upd": {"upd"},
    "invoice": {"invoice"},
    "content_report": {"content_report"},
    "financial_report": {"financial_report"},
}


@dataclass
class MatchResult:
    gold: GoldItem
    matched: bool
    finding_id: str = ""
    score: float = 0.0
    reason: str = ""


@dataclass
class PackageEval:
    package_id: str
    variant: str
    findings: int
    matches: list[MatchResult] = field(default_factory=list)
    unmatched_findings: list[str] = field(default_factory=list)

    @property
    def recall(self) -> float:
        if not self.matches:
            return 0.0
        return sum(1 for m in self.matches if m.matched) / len(self.matches)


# Одно и то же понятие в разметке и в выводе системы называется по-разному:
# «скриншот» и «изображение», «платёжка» и «платёжное поручение». Без приведения
# к общему знаменателю метрика занижает полноту на ровном месте.
CANON = {
    "скриншот": "изображение", "скрин": "изображение", "фото": "изображение",
    "картинка": "изображение", "фотоматериал": "изображение", "рисунок": "изображение",
    "платежка": "пп", "платежное": "пп", "поручение": "пп", "поручения": "пп",
    "пп": "пп", "поручение.": "пп",
    "табельный": "табель", "табеля": "табель",
    "записка": "пояснительный", "письмо": "пояснительный", "письме": "пояснительный",
    "пояснительная": "пояснительный", "пояснительное": "пояснительный",
    "оферта": "оферта", "оферты": "оферта",
    "стоимость": "сумма", "стоимости": "сумма", "итог": "сумма", "итого": "сумма",
    "месяц": "период", "месяца": "период", "периода": "период", "отчетный": "период",
    "отчетного": "период", "срок": "период",
    "заявка": "заявка", "заявке": "заявка", "заявки": "заявка",
}


def _canon(tokens: set[str]) -> set[str]:
    return {CANON.get(token, token) for token in tokens}


def _overlap(left: str, right: str) -> float:
    a = _canon(set(content_tokens(left)))
    b = _canon(set(content_tokens(right)))
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _finding_text(finding: dict) -> str:
    parts = [finding.get("title", ""), finding.get("explanation", "")]
    for evidence in finding.get("evidence", []):
        parts.append(evidence.get("quote", ""))
    return " ".join(parts)


def _finding_parts(finding: dict) -> list[str]:
    """Части замечания для сравнения: заголовок, объяснение, цитаты.

    Сравнивать склеенный текст неверно: длинное объяснение размывает
    совпадение, и точное по смыслу замечание не засчитывается.
    """
    parts = [finding.get("title", ""), finding.get("explanation", "")]
    parts.extend(evidence.get("quote", "") for evidence in finding.get("evidence", []))
    return [part for part in parts if part]


def _finding_roles(finding: dict) -> set[str]:
    return {e.get("role", "") for e in finding.get("evidence", [])}


def _finding_pages(finding: dict) -> set[int]:
    return {e.get("page", 0) for e in finding.get("evidence", [])}


def match_gold(report_payload: dict, gold: GoldSet, contract: str, threshold: float = 0.12) -> PackageEval:
    """Сопоставить замечания системы с эталонными пунктами.

    Пары выбираются по убыванию близости, а не в порядке следования эталона:
    иначе первое же замечание «забирает» не самый подходящий пункт разметки.
    """
    findings = report_payload.get("findings", [])
    items = gold.for_contract(contract)
    result = PackageEval(
        package_id=report_payload.get("package_id", ""),
        variant="errors" if "ошибками" in report_payload.get("package_id", "").lower() else "accepted",
        findings=len(findings),
    )

    scored: list[tuple[float, int, int]] = []
    for gold_index, item in enumerate(items):
        roles = ROLE_BY_KIND.get(item.doc_kind, set())
        for finding_index, finding in enumerate(findings):
            if roles and not (roles & _finding_roles(finding)):
                continue
            score = max(
                (_overlap(item.text, part) for part in _finding_parts(finding)), default=0.0
            )
            if item.page and item.page in _finding_pages(finding):
                score += 0.15
            if score > 0:
                scored.append((score, gold_index, finding_index))
    scored.sort(reverse=True)

    used_gold: set[int] = set()
    used_findings: set[int] = set()
    matches: dict[int, MatchResult] = {}
    for score, gold_index, finding_index in scored:
        if gold_index in used_gold or finding_index in used_findings:
            continue
        if score < threshold:
            continue
        item = items[gold_index]
        finding = findings[finding_index]
        used_gold.add(gold_index)
        used_findings.add(finding_index)
        matches[gold_index] = MatchResult(
            gold=item, matched=True, finding_id=finding["id"], score=round(score, 3)
        )

    for gold_index, item in enumerate(items):
        if gold_index in matches:
            continue
        matches[gold_index] = MatchResult(gold=item, matched=False)
    result.matches = [matches[i] for i in range(len(items))]
    result.unmatched_findings = [f["id"] for i, f in enumerate(findings) if i not in used_findings]
    return result


def run_evaluation(root: str, gold_path: str, out_dir: str = "out", vision=None) -> dict:
    """Полный прогон: аудит всех комплектов + сопоставление с эталоном.

    `vision` — необязательная сессия локальной VLM: с ней включаются
    проверки изображений, и метрики считаются для полного конвейера.
    """
    gold = load_gold(gold_path)
    packages, reference = discover(root)
    payloads: list[dict] = []
    evaluations: list[PackageEval] = []

    for package in packages:
        report = run_audit(package, vision=vision)
        payload = report.to_dict()
        payloads.append(payload)
        contract = package.meta.get("contract_dir", "")
        contract_name = os.path.basename(contract) if contract else ""
        evaluations.append(match_gold(payload, gold, contract_name))

    errors = [e for e in evaluations if e.variant == "errors"]
    accepted = [e for e in evaluations if e.variant == "accepted"]

    gold_total = sum(len(e.matches) for e in errors)
    gold_found = sum(1 for e in errors for m in e.matches if m.matched)
    accepted_findings = sum(e.findings for e in accepted)
    errors_findings = sum(e.findings for e in errors)

    metrics = {
        "gold_items": len(gold),
        "evaluated_gold_items": gold_total,
        "recall": round(gold_found / gold_total, 3) if gold_total else 0.0,
        "recall_found": gold_found,
        "findings_total_errors": errors_findings,
        "findings_total_accepted": accepted_findings,
        "precision_proxy": round(gold_found / errors_findings, 3) if errors_findings else 0.0,
        "packages": [
            {
                "package": e.package_id,
                "variant": e.variant,
                "findings": e.findings,
                "gold": len(e.matches),
                "found": sum(1 for m in e.matches if m.matched),
                "recall": round(e.recall, 3),
                "unmatched_findings": e.unmatched_findings,
                "missed": [m.gold.key for m in e.matches if not m.matched],
            }
            for e in evaluations
        ],
        "matches": [
            {
                "package": e.package_id,
                "gold": m.gold.key,
                "matched": m.matched,
                "finding": m.finding_id,
                "score": m.score,
            }
            for e in evaluations
            for m in e.matches
        ],
    }

    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "evaluation.json"), "w", encoding="utf-8") as fh:
        json.dump(metrics, fh, ensure_ascii=False, indent=2)
    with open(os.path.join(out_dir, "findings.json"), "w", encoding="utf-8") as fh:
        json.dump(payloads, fh, ensure_ascii=False, indent=2)
    return metrics


def print_metrics(metrics: dict) -> None:
    print("=" * 78)
    print("ОЦЕНКА КАЧЕСТВА НА ЭТАЛОННОЙ РАЗМЕТКЕ")
    print(f"  эталонных замечаний: {metrics['gold_items']} (сопоставимо: {metrics['evaluated_gold_items']})")
    print(f"  найдено: {metrics['recall_found']} → полнота {metrics['recall']:.0%}")
    print(
        f"  замечаний на комплектах с ошибками: {metrics['findings_total_errors']}, "
        f"на корректных комплектах: {metrics['findings_total_accepted']}"
    )
    print(f"  точность (доля найденного эталона среди замечаний): {metrics['precision_proxy']:.0%}")
    print("-" * 78)
    for package in metrics["packages"]:
        print(
            f"  {package['package']:32} {package['variant']:9} "
            f"замечаний {package['findings']:3} · эталон {package['found']}/{package['gold']}"
        )
    print("-" * 78)
    missed = [m for m in metrics["matches"] if not m["matched"]]
    if missed:
        print("ПРОПУЩЕНО (эталонные замечания без ответа системы):")
        for item in missed:
            print(f"  · {item['gold']}")
