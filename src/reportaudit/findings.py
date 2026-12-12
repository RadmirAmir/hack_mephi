"""Модель замечания аудитора.

Замечание — это не приговор, а сигнал: система не принимает решения о
корректности отчётности, она показывает место, требующее внимания, и даёт
возможность проверить основание.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

RULE_VERSION = "0.1.0"

# Критичность: насколько сильно замечание влияет на приёмку отчётности.
SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}

SEVERITY_LABEL = {
    "critical": "Критично",
    "high": "Высокая",
    "medium": "Средняя",
    "low": "Низкая",
    "info": "Информация",
}

# Категории соответствуют этапам проверки из задания.
CATEGORY_LABEL = {
    "arithmetic": "Проверка расчётов",
    "amount_mismatch": "Расхождение сумм",
    "period_mismatch": "Несоответствие периода",
    "id_mismatch": "Расхождение реквизитов",
    "missing_item": "Отсутствующая позиция",
    "extra_item": "Лишняя позиция",
    "hours_mismatch": "Расхождение объёма",
    "structure": "Структура документа",
    "unconfirmed": "Неподтверждённые расходы",
    "duplicate": "Дублирование",
    "content": "Содержательное расхождение",
    "extraction": "Ограничение проверки",
}


@dataclass
class Evidence:
    """Ссылка на исходный фрагмент: страница, координаты, цитата."""

    doc_id: str
    doc_name: str
    role: str
    page: int
    quote: str
    bbox: tuple[float, float, float, float] | None = None
    # Короткая подпись, что именно здесь находится: «сумма», «период», «позиция 3».
    label: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "doc_id": self.doc_id,
            "doc_name": self.doc_name,
            "role": self.role,
            "page": self.page,
            "quote": self.quote,
            "bbox": [round(v, 1) for v in self.bbox] if self.bbox else None,
            "label": self.label,
        }


@dataclass
class CheckResult:
    """Результат одной проверки: либо замечания, либо «проверено, нарушений нет»."""

    check_id: str
    subject: str
    findings: list["Finding"] = field(default_factory=list)
    ok: bool = False
    note: str = ""
    skipped_reason: str = ""


@dataclass
class Finding:
    """Замечание аудитора."""

    check_id: str
    category: str
    title: str
    explanation: str
    severity: str
    confidence: float
    evidence: list[Evidence] = field(default_factory=list)
    recommendation: str = "manual_review"
    values: dict[str, Any] = field(default_factory=dict)
    finding_id: str = ""
    rule_version: str = RULE_VERSION

    def sort_key(self) -> tuple[int, float, str]:
        return (SEVERITY_ORDER.get(self.severity, 9), -self.confidence, self.check_id)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.finding_id,
            "check_id": self.check_id,
            "category": self.category,
            "category_label": CATEGORY_LABEL.get(self.category, self.category),
            "title": self.title,
            "severity": self.severity,
            "severity_label": SEVERITY_LABEL.get(self.severity, self.severity),
            "confidence": round(self.confidence, 2),
            "explanation": self.explanation,
            "recommendation": self.recommendation,
            "values": self.values,
            "evidence": [e.to_dict() for e in self.evidence],
            "rule_version": self.rule_version,
        }


def money(value: Decimal | None) -> str:
    """Сумма в русском формате: 7 671 500,00 ₽."""
    if value is None:
        return "—"
    formatted = f"{value:,.2f}".replace(",", " ").replace(".", ",")
    return f"{formatted} ₽"


def number(value: Decimal | None) -> str:
    if value is None:
        return "—"
    if value == value.to_integral_value():
        return f"{int(value):,}".replace(",", " ")
    return f"{value:,.2f}".replace(",", " ").replace(".", ",")
