"""Восстановление таблиц по линиям сетки PDF.

Текстовый слой PDF не сохраняет порядок ячеек: ``get_text()`` может выдать
«3 Штатные сотрудники» раньше строки 4.1. Поэтому сетка строится по
рисованным линиям (горизонтальные — границы строк, вертикальные — границы
колонок), а слова раскладываются по ячейкам по своим координатам.

Если линий нет, используется резервный путь: строки — по кластеризации y,
колонки — по разрывам в x.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..model import Page, Word


@dataclass
class Cell:
    """Ячейка таблицы."""

    col: int
    text: str
    bbox: tuple[float, float, float, float]


@dataclass
class GridRow:
    """Строка таблицы."""

    index: int
    y0: float
    y1: float
    cells: dict[int, Cell] = field(default_factory=dict)

    def text(self, col: int) -> str:
        cell = self.cells.get(col)
        return cell.text if cell else ""

    def values(self) -> list[str]:
        return [self.cells[c].text for c in sorted(self.cells)]

    def joined(self) -> str:
        return " | ".join(self.text(c) for c in sorted(self.cells))

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        xs = [c.bbox[0] for c in self.cells.values()] + [c.bbox[2] for c in self.cells.values()]
        if not xs:
            return (0.0, self.y0, 0.0, self.y1)
        return (min(xs), self.y0, max(xs), self.y1)


@dataclass
class TableGrid:
    """Сетка таблицы на странице."""

    page: int
    rows: list[GridRow]
    col_bounds: list[float]

    def __len__(self) -> int:
        return len(self.rows)

    def header_text(self, max_rows: int = 4) -> str:
        return " ".join(r.joined() for r in self.rows[:max_rows])

    def to_text(self) -> str:
        return "\n".join(r.joined() for r in self.rows)


def _cluster(values: list[float], tolerance: float = 1.5) -> list[float]:
    if not values:
        return []
    ordered = sorted(values)
    groups: list[list[float]] = [[ordered[0]]]
    for value in ordered[1:]:
        if value - groups[-1][-1] <= tolerance:
            groups[-1].append(value)
        else:
            groups.append([value])
    return [sum(g) / len(g) for g in groups]


def page_rules(
    page: Page, min_vert_height: float = 20.0, min_horiz_width: float = 40.0
) -> tuple[list[float], list[float]]:
    """Координаты горизонтальных и вертикальных линий страницы."""
    horiz: list[float] = []
    vert: list[float] = []
    for rect in getattr(page, "drawings", []) or []:
        x0, y0, x1, y1 = rect
        width, height = x1 - x0, y1 - y0
        if height <= 2.0 and width > min_horiz_width:
            horiz.append((y0 + y1) / 2)
        elif width <= 2.0 and height > min_vert_height:
            vert.append((x0 + x1) / 2)
    return _cluster(horiz), _cluster(vert)


def build_grid(
    page: Page,
    min_rows: int = 3,
    min_vert_height: float = 20.0,
    min_horiz_width: float = 40.0,
) -> TableGrid | None:
    """Построить сетку таблицы на странице (или None, если таблицы нет)."""
    if not page.words:
        return None
    horiz, vert = page_rules(page, min_vert_height, min_horiz_width)

    if len(horiz) >= min_rows and len(vert) >= 2:
        return _grid_from_rules(page, horiz, vert)
    return _grid_from_clusters(page)


def _band(value: float, bounds: list[float]) -> int | None:
    """Индекс интервала, в который попадает координата."""
    for i in range(len(bounds) - 1):
        if bounds[i] - 0.6 <= value <= bounds[i + 1] + 0.6:
            return i
    return None


def _grid_from_rules(page: Page, horiz: list[float], vert: list[float]) -> TableGrid:
    # Границы расширяются до краёв страницы: строки, попавшие выше первой
    # горизонтальной линии или левее первой вертикальной, иначе теряются.
    horiz = [0.0] + [y for y in horiz if y > 1.0] + [page.height]
    vert = [0.0] + [x for x in vert if x > 1.0] + [page.width]

    rows: dict[int, list[Word]] = {}
    for word in page.words:
        row_index = _band(word.cy, horiz)
        if row_index is None:
            continue
        rows.setdefault(row_index, []).append(word)

    grid_rows: list[GridRow] = []
    for index in sorted(rows):
        words = rows[index]
        by_col: dict[int, list[Word]] = {}
        for word in words:
            col = _band(word.cx, vert)
            if col is None:
                # Слово вне колонок — прикрепляем к ближайшей.
                col = min(range(len(vert) - 1), key=lambda i: abs(vert[i] - word.cx))
            by_col.setdefault(col, []).append(word)
        cells: dict[int, Cell] = {}
        for col, col_words in by_col.items():
            col_words.sort(key=lambda w: (round(w.cy, 1), w.x0))
            text = _join_cell(col_words)
            x0 = min(w.x0 for w in col_words)
            x1 = max(w.x1 for w in col_words)
            y0 = min(w.y0 for w in col_words)
            y1 = max(w.y1 for w in col_words)
            cells[col] = Cell(col=col, text=text, bbox=(x0, y0, x1, y1))
        if not cells:
            continue
        # index — позиция строки в списке, а не номер интервала сетки:
        # так срезы вида rows[header_index + 1:] работают предсказуемо.
        grid_rows.append(
            GridRow(index=len(grid_rows), y0=horiz[index], y1=horiz[index + 1], cells=cells)
        )
    return TableGrid(page=page.number, rows=grid_rows, col_bounds=vert)


def _join_cell(words: list[Word]) -> str:
    """Склейка слов ячейки: переводы строк внутри ячейки → пробел."""
    out: list[str] = []
    prev: Word | None = None
    for word in words:
        if prev is not None:
            same_line = abs(word.cy - prev.cy) <= max(2.0, (prev.y1 - prev.y0) * 0.6)
            gap = word.x0 - prev.x1
            if not same_line:
                out.append(" ")
            elif gap > 0.15 * max(1.0, (prev.y1 - prev.y0)):
                out.append(" ")
            elif prev.text.endswith("-"):
                pass
        out.append(word.text)
        prev = word
    return " ".join("".join(out).split())


def _grid_from_clusters(page: Page) -> TableGrid | None:
    """Резервный путь: строки по y, колонки по разрывам x."""
    lines = page.lines
    if len(lines) < 4:
        return None
    centers = sorted(w.x0 for line in lines for w in line.words)
    gaps: list[float] = []
    for a, b in zip(centers, centers[1:]):
        if b - a > 15:
            gaps.append((a + b) / 2)
    bounds = [0.0] + gaps + [page.width]
    rows: list[GridRow] = []
    for index, line in enumerate(lines):
        by_col: dict[int, list[Word]] = {}
        for word in line.words:
            col = _band(word.cx, bounds) or 0
            by_col.setdefault(col, []).append(word)
        cells = {
            col: Cell(col, _join_cell(ws), (min(w.x0 for w in ws), min(w.y0 for w in ws),
                                          max(w.x1 for w in ws), max(w.y1 for w in ws)))
            for col, ws in by_col.items()
        }
        rows.append(GridRow(index=index, y0=line.y0, y1=line.y1, cells=cells))
    return TableGrid(page=page.number, rows=rows, col_bounds=bounds)


def merge_row_lines(grid: TableGrid, start_pattern) -> list[GridRow]:
    """Склеить визуальные строки в логические по признаку начала строки.

    Нужно для таблиц без внутренних линий, где одна позиция занимает
    несколько визуальных строк.
    """
    merged: list[GridRow] = []
    current: GridRow | None = None
    for row in grid.rows:
        first = row.text(min(row.cells)) if row.cells else ""
        is_start = bool(start_pattern.search(first)) if first else False
        if is_start or current is None:
            if current is not None:
                merged.append(current)
            current = GridRow(index=len(merged), y0=row.y0, y1=row.y1, cells=dict(row.cells))
        else:
            for col, cell in row.cells.items():
                if col in current.cells:
                    prev = current.cells[col]
                    current.cells[col] = Cell(
                        col=col,
                        text=(prev.text + " " + cell.text).strip(),
                        bbox=(min(prev.bbox[0], cell.bbox[0]), min(prev.bbox[1], cell.bbox[1]),
                              max(prev.bbox[2], cell.bbox[2]), max(prev.bbox[3], cell.bbox[3])),
                    )
                else:
                    current.cells[col] = cell
            current.y1 = row.y1
    if current is not None:
        merged.append(current)
    return merged
