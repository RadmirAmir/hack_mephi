"""Проверка изображений: даты и периоды на скриншотах и фотоматериалах.

Часть несоответствий видна только на картинках: на скриншоте интерфейса
указан октябрь вместо ноября, на фотографии — дата вне срока оказания услуг.
Текстовый слой PDF такие значения не содержит, поэтому страницы читает
локальная VLM. Она возвращает только то, что видит, а решение принимает
детерминированная проверка: дата сравнивается с отчётным периодом.

Модель опциональна. Без неё проверка помечается как «проверить невозможно»,
и это не считается нарушением.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from datetime import date, timedelta

from ..audit import AuditContext, document_period
from ..findings import CheckResult, Evidence, Finding
from ..model import Document
from ..norm.dates import MONTH_NAME, Period, month_bounds, parse_date
from ..norm.ru import normalize, prepare

CACHE_DEFAULT = os.path.join("out", "vision_cache.json")


@dataclass
class PageReading:
    """Что VLM увидела на странице."""

    page: int
    dates: list[str] = field(default_factory=list)
    months: list[str] = field(default_factory=list)
    amounts: list[str] = field(default_factory=list)
    seconds: float = 0.0

    def to_dict(self) -> dict:
        return {
            "page": self.page,
            "dates": self.dates,
            "months": self.months,
            "amounts": self.amounts,
            "seconds": round(self.seconds, 1),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "PageReading":
        return cls(
            page=int(data.get("page", 0)),
            dates=list(data.get("dates", [])),
            months=list(data.get("months", [])),
            amounts=list(data.get("amounts", [])),
            seconds=float(data.get("seconds", 0.0)),
        )


class VisionSession:
    """Обёртка над VLM с кэшем на диске.

    Инференс на CPU занимает минуты, поэтому результат сохраняется и
    переиспользуется при повторных прогонах.
    """

    def __init__(self, vlm, cache_path: str | None = CACHE_DEFAULT, max_pages: int = 40):
        self.vlm = vlm
        self.cache_path = cache_path
        self.max_pages = max_pages
        self.processed = 0
        self.skipped_budget = False
        self._cache: dict[str, dict] = {}
        self._load_cache()

    @property
    def available(self) -> bool:
        return self.vlm is not None and getattr(self.vlm, "available", False)

    def _load_cache(self) -> None:
        if not self.cache_path or not os.path.exists(self.cache_path):
            return
        try:
            with open(self.cache_path, encoding="utf-8") as fh:
                self._cache = json.load(fh)
        except Exception:
            self._cache = {}

    def save(self) -> None:
        if not self.cache_path:
            return
        directory = os.path.dirname(self.cache_path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        try:
            with open(self.cache_path, "w", encoding="utf-8") as fh:
                json.dump(self._cache, fh, ensure_ascii=False, indent=1)
        except Exception:
            pass

    def _key(self, doc: Document, page: int) -> str:
        try:
            mtime = int(os.path.getmtime(doc.path))
        except OSError:
            mtime = 0
        model = os.path.basename(getattr(self.vlm, "model_dir", "vlm"))
        raw = f"{doc.path}|{mtime}|{page}|{model}"
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]

    def read(self, doc: Document, page: int) -> PageReading | None:
        """Прочитать страницу (из кэша или моделью)."""
        if not self.available:
            return None
        key = self._key(doc, page)
        cached = self._cache.get(key)
        if cached:
            return PageReading.from_dict(cached)
        if self.processed >= self.max_pages:
            self.skipped_budget = True
            return None
        if not self.vlm.load():
            return None

        png = _render(doc.path, page)
        if png is None:
            return None
        facts = self.vlm.read_image(png)
        self.processed += 1
        if not facts.ok:
            return None
        reading = PageReading(
            page=page,
            dates=facts.dates,
            months=facts.months,
            amounts=facts.amounts,
            seconds=facts.seconds,
        )
        self._cache[key] = reading.to_dict()
        self.save()
        return reading


def _render(path: str, page: int, dpi: int = 150) -> bytes | None:
    try:
        import pymupdf

        document = pymupdf.open(path)
        pixmap = document[page - 1].get_pixmap(dpi=dpi)
        data = pixmap.tobytes("png")
        document.close()
        return data
    except Exception:
        return None


def candidate_pages(doc: Document | None, limit: int = 12) -> list[int]:
    """Страницы, где даты может видеть только зрение.

    Это сканы (нет текстового слоя) и страницы с изображениями, в тексте
    которых даты не встречаются.
    """
    if doc is None:
        return []
    pages: list[int] = []
    for page in doc.pages:
        if page.number == 1:
            continue
        text = prepare(page.text)
        has_date = bool(
            __import__("re").search(r"\d{1,2}[.\-/]\d{1,2}[.\-/]\d{2,4}", text)
        )
        if page.ocr_used or not page.has_text_layer or (page.image_count > 0 and not has_date):
            pages.append(page.number)
        if len(pages) >= limit:
            break
    return pages


_MONTH_IN_NAME = {
    1: ("январ",), 2: ("феврал",), 3: ("март",), 4: ("апрел",), 5: ("май", "мая"),
    6: ("июн",), 7: ("июл",), 8: ("август",), 9: ("сентябр",), 10: ("октябр",),
    11: ("ноябр",), 12: ("декабр",),
}


def _period_from_name(doc: Document, default_year: int | None = None) -> Period | None:
    """Период отчёта по имени файла.

    Сканированный отчёт не содержит текстового слоя, поэтому период из его
    титула не прочитать. Имя файла в комплектах отражает период
    («Содержательный отчет ноябрь.pdf»), и это единственный доступный признак.
    """
    name = normalize(doc.name).replace("_", " ")
    for month, stems in _MONTH_IN_NAME.items():
        if any(stem in name for stem in stems):
            year = None
            for part in name.split():
                if part.isdigit() and len(part) == 4:
                    year = int(part)
            if year is None:
                year = default_year
            start, end = month_bounds(month, year)
            return Period(start, end, f"{MONTH_NAME[month]} {year}", doc.name)
    return None


def _parse_dates(values: list[str]) -> list[date]:
    result: list[date] = []
    for value in values:
        parsed = parse_date(str(value))
        if parsed is not None:
            result.append(parsed)
    return result


def _parse_months(values: list[str]) -> list[tuple[int, int]]:
    result: list[tuple[int, int]] = []
    for value in values:
        text = normalize(str(value))
        parts = text.replace("ё", "е").split()
        if not parts:
            continue
        for month in range(1, 13):
            name = MONTH_NAME[month].rstrip("ьй")
            if parts[0].startswith(name[:4]):
                year = None
                for part in parts[1:]:
                    if part.isdigit() and len(part) == 4:
                        year = int(part)
                if year:
                    result.append((year, month))
                break
    return result


def check_screenshot_dates(ctx: AuditContext) -> CheckResult:
    """Даты на скриншотах и фотоматериалах попадают в отчётный период."""
    result = CheckResult(check_id="C26_SCREENSHOT_DATES", subject="Даты на изображениях")
    session = getattr(ctx, "vision", None)
    if session is None or not session.available:
        result.skipped_reason = "Локальная VLM не подключена"
        return result
    if ctx.period is None:
        result.skipped_reason = "Отчётный период не определён"
        return result

    checked = 0
    for doc in (ctx.content_doc, ctx.fin_doc):
        if doc is None:
            continue
        # Скриншоты сверяются с периодом того отчёта, в котором они находятся:
        # содержательный отчёт за ноябрь не может подтверждать декабрьские даты,
        # даже если акт в комплекте оформлен на другой период.
        period = (
            document_period(doc)
            or _period_from_name(doc, ctx.period.start.year if ctx.period else None)
            or ctx.period
        )
        if period is None or period.start is None or period.end is None:
            continue
        for page_number in candidate_pages(doc):
            reading = session.read(doc, page_number)
            if reading is None:
                continue
            checked += 1
            dates = _parse_dates(reading.dates)
            months = _parse_months(reading.months)

            # Ошибки распознавания цифр дают даты далёких лет (например,
            # 2029 вместо 2025). Такие значения отбрасываются: опираться на
            # них нельзя, иначе проверка начнёт «находить» несуществующее.
            plausible = [
                value for value in dates if abs(value.year - period.start.year) <= 1
            ]
            plausible_months = [
                (year, month)
                for year, month in months
                if abs(year - period.start.year) <= 1
            ]

            # Если страница упоминает сам отчётный период или показывает
            # диапазон, который его покрывает (например, год целиком на
            # графике), это нормально и замечанием не является.
            # Период считается упомянутым только при точном попадании:
            # 31 октября для ноябрьского отчёта — это всё-таки октябрь.
            mentions_period = any(
                period.start <= value <= period.end for value in plausible
            )
            covers_period = bool(plausible) and (
                min(plausible) <= period.start and max(plausible) >= period.end
            )
            if mentions_period or covers_period:
                continue

            outside: list[date] = [
                value for value in plausible if value < period.start or value > period.end
            ]
            bad_months = [
                (year, month)
                for year, month in plausible_months
                if month != period.start.month
            ]

            # Одиночное значение — скорее артефакт распознавания, чем факт.
            # Замечание выдаётся, только если страница даёт повторяющийся
            # сигнал: две даты вне периода или дважды один и тот же месяц.
            month_counts: dict[tuple[int, int], int] = {}
            for year, month in bad_months:
                month_counts[(year, month)] = month_counts.get((year, month), 0) + 1
            repeated_month = any(count >= 2 for count in month_counts.values())
            if len(set(outside)) < 2 and not repeated_month:
                continue
            signals = max(len(set(outside)), max(month_counts.values()) if month_counts else 0)
            if not outside and not bad_months:
                continue

            parts: list[str] = []
            if outside:
                parts.append("даты " + ", ".join(f"{d:%d.%m.%Y}" for d in sorted(set(outside))[:4]))
            if bad_months:
                names = sorted({f"{MONTH_NAME[m]} {y}" for y, m in bad_months})
                parts.append("период " + ", ".join(names[:3]))
            quote = "; ".join(parts)
            result.findings.append(
                Finding(
                    check_id=result.check_id,
                    category="period_mismatch",
                    title=f"На изображении указан период вне отчётного (стр. {page_number})",
                    explanation=(
                        f"Отчётный период документа «{doc.name}» — {period.label}. "
                        f"На изображении на стр. {page_number} видно: {quote}. "
                        f"Материалы отчёта должны подтверждать работы отчётного периода."
                    ),
                    severity="high",
                    confidence=0.65 if signals == 2 else 0.75,
                    evidence=[
                        Evidence(
                            doc_id=doc.doc_id,
                            doc_name=doc.name,
                            role=doc.grouped_as,
                            page=page_number,
                            quote=quote,
                            bbox=None,
                            label="изображение на странице",
                        )
                    ],
                    values={
                        "report_period": period.to_dict(),
                        "found_dates": reading.dates[:10],
                        "found_months": reading.months[:10],
                    },
                )
            )

    if checked == 0:
        result.skipped_reason = "Страницы с изображениями не обработаны"
        return result
    result.ok = not result.findings
    return result


ALL_VISION_CHECKS = (check_screenshot_dates,)
