"""Модель документа: страницы, строки, слова с координатами и спаны-якоря.

Ключевая идея: любой вывод системы обязан ссылаться на ``Anchor`` — участок
страницы исходного документа. Никакие сущности не создаются "из воздуха":
у каждой есть список спанов, где она упомянута.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from functools import cached_property
from typing import Iterable, Sequence


@dataclass(frozen=True)
class Word:
    """Слово с координатами на странице."""

    text: str
    bbox: tuple[float, float, float, float]  # x0, y0, x1, y1

    @property
    def x0(self) -> float:
        return self.bbox[0]

    @property
    def x1(self) -> float:
        return self.bbox[2]

    @property
    def y0(self) -> float:
        return self.bbox[1]

    @property
    def y1(self) -> float:
        return self.bbox[3]

    @property
    def cx(self) -> float:
        return (self.bbox[0] + self.bbox[2]) / 2

    @property
    def cy(self) -> float:
        return (self.bbox[1] + self.bbox[3]) / 2


@dataclass
class Line:
    """Визуальная строка страницы (слова, выровненные по вертикали)."""

    words: list[Word] = field(default_factory=list)

    @property
    def text(self) -> str:
        return join_words(self.words)

    @property
    def y0(self) -> float:
        return min(w.y0 for w in self.words)

    @property
    def y1(self) -> float:
        return max(w.y1 for w in self.words)

    @property
    def x0(self) -> float:
        return min(w.x0 for w in self.words)

    @property
    def x1(self) -> float:
        return max(w.x1 for w in self.words)


@dataclass
class Page:
    """Страница документа."""

    number: int  # 1-based
    width: float
    height: float
    words: list[Word] = field(default_factory=list)
    image_count: int = 0
    ocr_used: bool = False
    # Прямоугольники рисованных линий: нужны для восстановления сетки таблиц.
    drawings: list[tuple[float, float, float, float]] = field(default_factory=list)

    @property
    def has_text_layer(self) -> bool:
        return len(self.words) >= 10

    @cached_property
    def text(self) -> str:
        """Текст страницы в порядке строк (для чтения человеком и regex)."""
        return "\n".join(line.text for line in self.lines)

    @cached_property
    def lines(self) -> list[Line]:
        """Кластеризация слов в визуальные строки по координате y."""
        return cluster_lines(self.words)

    def anchor(self, quote: str, bbox: Sequence[float] | None = None) -> "Anchor":
        return Anchor(
            page=self.number,
            bbox=tuple(bbox) if bbox is not None else (0.0, 0.0, self.width, self.height),
            quote=quote,
        )


@dataclass(frozen=True)
class Anchor:
    """Ссылка на участок исходного документа — основа объяснимости."""

    page: int
    bbox: tuple[float, float, float, float]
    quote: str

    def to_dict(self) -> dict:
        return {
            "page": self.page,
            "bbox": [round(v, 1) for v in self.bbox],
            "quote": self.quote,
        }


@dataclass
class Record:
    """Строка таблицы или абзац со стабильным адресом в исходном документе."""
    address: str
    cells: tuple[str, ...]
    table: str = ""
    page: int = 0
    bbox: tuple[float, float, float, float] | None = None

    @property
    def text(self) -> str:
        return " | ".join(c for c in self.cells if c)


@dataclass
class Document:
    """Один документ комплекта."""

    doc_id: str
    path: str
    name: str
    pages: list[Page] = field(default_factory=list)
    doc_type: str = "unknown"
    doc_type_confidence: float = 0.0
    kind: str = "pdf"  # pdf | docx | xlsx
    grouped_as: str = ""  # логическая роль в комплекте (например, "Содержательный отчёт")
    records: list[Record] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    digest: str = ""
    images: list[bytes] = field(default_factory=list, repr=False)

    @property
    def text(self) -> str:
        return "\n".join(p.text for p in self.pages) if self.pages else "\n".join(r.text for r in self.records)

    @property
    def page_count(self) -> int:
        return len(self.pages)

    def page(self, n: int) -> Page | None:
        for p in self.pages:
            if p.number == n:
                return p
        return None

    def anchors_for(self, quote: str, page: int | None = None) -> list[Anchor]:
        """Все места на страницах, где дословно встречается quote."""
        found: list[Anchor] = []
        pages = [self.page(page)] if page else self.pages
        for p in pages:
            if p is None:
                continue
            for line in p.lines:
                if quote and quote.lower() in line.text.lower():
                    found.append(Anchor(p.number, (line.x0, line.y0, line.x1, line.y1), line.text))
        return found


@dataclass
class Package:
    """Комплект документов по одному договору/периоду."""

    package_id: str
    root: str
    documents: list[Document] = field(default_factory=list)
    meta: dict = field(default_factory=dict)

    def by_role(self, role: str) -> list[Document]:
        return [d for d in self.documents if d.grouped_as == role]

    def first(self, role: str) -> Document | None:
        docs = self.by_role(role)
        return docs[0] if docs else None

    def of_type(self, doc_type: str) -> list[Document]:
        return [d for d in self.documents if d.doc_type == doc_type]


def join_words(words: Iterable[Word]) -> str:
    """Склейка слов строки в текст без лишних пробелов."""
    out: list[str] = []
    prev: Word | None = None
    for w in words:
        if prev is not None:
            gap = w.x0 - prev.x1
            # Разрыв шире пробела — разделяем пробелом, иначе склеиваем.
            if gap > 0.12 * max(1.0, (prev.y1 - prev.y0)):
                out.append(" ")
            elif prev.text.endswith("-") or w.text.startswith("-"):
                pass
        out.append(w.text)
        prev = w
    return "".join(out)


def cluster_lines(words: Sequence[Word], tolerance_factor: float = 0.55) -> list[Line]:
    """Группировка слов в строки по вертикальному перекрытию.

    Слова сортируются по y, затем объединяются, если вертикальные центры
    отличаются не более чем на долю высоты строки. Устойчиво к надстрочным
    и подстрочным индексам.
    """
    if not words:
        return []
    heights = sorted(max(1.0, w.y1 - w.y0) for w in words)
    median_h = heights[len(heights) // 2]
    tol = max(1.5, median_h * tolerance_factor)

    ordered = sorted(words, key=lambda w: (w.cy, w.x0))
    lines: list[Line] = []
    current: list[Word] = [ordered[0]]
    current_cy = ordered[0].cy
    for w in ordered[1:]:
        if abs(w.cy - current_cy) <= tol:
            current.append(w)
        else:
            lines.append(Line(sorted(current, key=lambda x: x.x0)))
            current = [w]
        current_cy = sum(x.cy for x in current) / len(current)
    lines.append(Line(sorted(current, key=lambda x: x.x0)))
    return lines


def stable_id(*parts: str, length: int = 10) -> str:
    h = hashlib.sha1("\x1f".join(parts).encode("utf-8")).hexdigest()
    return h[:length]
