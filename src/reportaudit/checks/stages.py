"""Сведение явных этапов к работе. Для арифметики сохраняем исходные строки."""
from __future__ import annotations

from dataclasses import replace
from datetime import date
from decimal import Decimal

from ..extract.tasks import Task
from ..norm.dates import parse_date
from ..norm.ru import normalize


def date_value(raw: str):
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return parse_date(raw)


def merge_stages(rows: list[Task], warnings: list[str]) -> Task | None:
    """При неоднозначном составе оставляем обычную проверку дублей."""
    first = rows[0]
    if len(rows) < 2 or first.role != "content" or not first.key or not first.name:
        return None
    names = {normalize(row.name) for row in rows}
    stages = {normalize(row.stage).strip(" .№#") for row in rows}
    if len(names) != 1 or len(stages) != len(rows) or stages & {"", "-", "нет"}:
        return None

    def warn(label):
        warnings.append(f"{first.source.doc_name} · {first.label} · {label} по этапам "
                        "нельзя сверить целиком. Проверьте исходные строки.")

    def total(attr, label):
        values = [getattr(row, attr) for row in rows]
        if None in values:
            if any(v is not None for v in values):
                warn(label)
            return None
        return sum(values, Decimal(0))

    def common(attr, label, default):
        values = {getattr(row, attr) for row in rows}
        if len(values) == 1:
            return values.pop()
        warn(label)
        return default

    latest = ""
    if any(r.deadline for r in rows):
        dates = [date_value(r.deadline) if r.deadline else None for r in rows]
        if None in dates:
            warn("Срок")
        else:
            latest = rows[dates.index(max(dates))].deadline
    return replace(first, parts=tuple(rows), stage="", details=[],
                   hours=total("hours", "Часы"), amount=total("amount", "Стоимость"),
                   rate=common("rate", "Ставку", None), category=common("category", "Категорию", ""),
                   detail="\n".join(row.detail for row in rows if row.detail), deadline=latest)
