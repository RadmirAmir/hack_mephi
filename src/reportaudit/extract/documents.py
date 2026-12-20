"""Извлечение реквизитов и таблиц из документов комплекта.

Каждый извлечённый факт несёт ``Anchor`` — страницу, координаты и цитату,
чтобы замечание можно было проверить в исходнике.

Таблицы позиций в этих документах занимают несколько страниц, а итоги
оформлены отдельными строками сетки. Поэтому разбор идёт не по тексту, а по
сетке строк с продолжением на следующих страницах.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal

from ..model import Anchor, Document, Page
from ..norm.dates import Period, find_periods, parse_period
from ..norm.ids import skeleton
from ..norm.money import parse_money, q2
from ..norm.ru import normalize, prepare
from .tables import GridRow, TableGrid, build_grid


@dataclass
class ItemRow:
    """Строка позиции услуги/работы в таблице."""

    number: str
    name: str
    unit: str = ""
    qty: Decimal | None = None
    price: Decimal | None = None
    cost: Decimal | None = None
    qty_fact: Decimal | None = None
    price_fact: Decimal | None = None
    cost_fact: Decimal | None = None
    page: int = 0
    anchor: Anchor | None = None
    net_price: Decimal | None = None
    net_cost: Decimal | None = None
    tax: Decimal | None = None

    @property
    def label(self) -> str:
        return f"п. {self.number} «{self.name}»" if self.number else f"«{self.name}»"


@dataclass
class TotalRow:
    """Итоговая строка таблицы («ИТОГО», «ВСЕГО», «Неподтвержденные расходы»)."""

    label: str
    values: list[Decimal]
    page: int
    anchor: Anchor
    cells: dict[int, Decimal] = field(default_factory=dict)

    def by_col(self, col: int | None) -> Decimal | None:
        if col is None:
            return None
        return self.cells.get(col)


@dataclass
class TableScan:
    """Результат разбора таблицы позиций документа."""

    items: list[ItemRow] = field(default_factory=list)
    totals: dict[str, TotalRow] = field(default_factory=dict)
    colmap: dict[str, int] = field(default_factory=dict)
    pages: list[int] = field(default_factory=list)
    header_anchor: Anchor | None = None

    def total(self, *labels: str) -> TotalRow | None:
        for label in labels:
            for key, row in self.totals.items():
                if key.startswith(normalize(label)):
                    return row
        return None

    def total_value(self, *labels: str, index: int = 0) -> Decimal | None:
        row = self.total(*labels)
        if row and len(row.values) > index:
            return row.values[index]
        return None


# --------------------------------------------------------------------------
# Разбор таблиц позиций
# --------------------------------------------------------------------------

_QTY_RE = re.compile(r"кол\s*-?\s*во|количеств")
_PRICE_RE = re.compile(r"цена")
_COST_RE = re.compile(r"стоимост")
_NAME_RE = re.compile(r"наименован")
_UNIT_RE = re.compile(r"^\s*ед\b|ед\.?\s*изм")
_NUMBER_RE = re.compile(r"^\s*(№|номер|№\s*п/п)")
_TOTAL_START_RE = re.compile(
    r"^\s*(итого|всего|неподтвержд|в\s*том\s*числе|ндс|\(в\s*т\.ч\.)", re.IGNORECASE
)
_ITEM_NUMBER_RE = re.compile(r"^\s*(\d{1,2}(?:\.\d{1,2}){0,3})\.?\s*$")


_HEADER_ROW_RE = re.compile(r"наименован|кол\s*-?\s*во|количеств|цена|стоимост|ед\.?\s*изм|№")


def _column_headers(grid: TableGrid, header_index: int, span: int = 2) -> dict[int, str]:
    """Текст шапки по колонкам.

    Основой служит сама строка шапки: соседние строки добавляются только для
    колонок, где в ней нет текста. Иначе в шапку попадают абзацы преамбулы
    («... №К25-174 (далее ... Кол-во ...»), и колонки определяются неверно.
    """
    if not (0 <= header_index < len(grid.rows)):
        return {}
    headers: dict[int, list[str]] = {
        col: [cell.text] for col, cell in grid.rows[header_index].cells.items()
    }
    for row in reversed(grid.rows[max(0, header_index - span): header_index]):
        if not _HEADER_ROW_RE.search(normalize(row.joined())):
            continue
        for col, cell in row.cells.items():
            if col not in headers:
                headers[col] = [cell.text]
    return {col: " ".join(parts).strip() for col, parts in headers.items()}


def _find_header_row(grid: TableGrid) -> int | None:
    for row in grid.rows:
        text = normalize(row.joined())
        if _NAME_RE.search(text) and (_QTY_RE.search(text) or _COST_RE.search(text)):
            return row.index
    return None


def _build_colmap(headers: dict[int, str]) -> dict[str, int]:
    qty_cols: list[int] = []
    price_cols: list[int] = []
    cost_cols: list[int] = []
    colmap: dict[str, int] = {}
    for col in sorted(headers):
        text = normalize(headers[col])
        if not text:
            continue
        if "name" not in colmap and _NAME_RE.search(text):
            colmap["name"] = col
        elif "unit" not in colmap and _UNIT_RE.search(text):
            colmap["unit"] = col
        elif "number" not in colmap and _NUMBER_RE.search(text):
            colmap["number"] = col
        if _QTY_RE.search(text):
            qty_cols.append(col)
        elif _PRICE_RE.search(text):
            price_cols.append(col)
        elif _COST_RE.search(text):
            cost_cols.append(col)
    if qty_cols:
        colmap["qty"] = qty_cols[0]
    if price_cols:
        colmap["price"] = price_cols[0]
    if cost_cols:
        colmap["cost"] = cost_cols[0]
    if len(qty_cols) > 1 and len(cost_cols) > 1:
        colmap["qty_fact"] = qty_cols[1]
        colmap["cost_fact"] = cost_cols[1]
        if len(price_cols) > 1:
            colmap["price_fact"] = price_cols[1]
    return colmap


def _row_quote(row: GridRow, grid: TableGrid) -> str:
    parts = [row.text(c) for c in sorted(row.cells)]
    return " | ".join(p for p in parts if p)[:300]


def _dec(text: str) -> Decimal | None:
    if not text:
        return None
    cleaned = prepare(text).strip().replace(" ", "")
    if not cleaned or not re.fullmatch(r"\d+(?:[.,]\d+)?", cleaned):
        return None
    return parse_money(cleaned)


def _money_in_row(row: GridRow, skip_cols: set[int]) -> list[Decimal]:
    values: list[Decimal] = []
    for col in sorted(row.cells):
        if col in skip_cols:
            continue
        text = row.text(col)
        if not re.search(r"\d", text):
            continue
        value = parse_money(text)
        if value is not None:
            values.append(value)
    return values


def _cells_money(row: GridRow) -> dict[int, Decimal]:
    cells: dict[int, Decimal] = {}
    for col in sorted(row.cells):
        value = parse_money(row.text(col))
        if value is not None:
            cells[col] = value
    return cells


def _grid_for(page: Page) -> TableGrid | None:
    """Сетка с подбором порогов: плотные формы (УПД) требуют мелких линий."""
    for min_vert, min_horiz in ((20.0, 40.0), (8.0, 15.0), (4.0, 8.0)):
        grid = build_grid(page, min_vert_height=min_vert, min_horiz_width=min_horiz)
        if grid is not None and len(grid.rows) >= 2:
            return grid
    return None


_GRID_VARIANTS = ((20.0, 40.0), (8.0, 15.0), (4.0, 8.0))


def _find_table_start(doc: Document):
    """Найти страницу, сетку и шапку таблицы позиций (с подбором порогов)."""
    for page in doc.pages:
        for min_vert, min_horiz in _GRID_VARIANTS:
            grid = build_grid(page, min_vert_height=min_vert, min_horiz_width=min_horiz)
            if grid is None:
                continue
            idx = _find_header_row(grid)
            if idx is None:
                continue
            colmap = _build_colmap(_column_headers(grid, idx))
            if "cost" not in colmap and "qty" not in colmap:
                continue
            return page, grid, idx, colmap, (min_vert, min_horiz)
    return None


def scan_item_table(doc: Document, max_pages: int = 6) -> TableScan | None:
    """Разобрать таблицу позиций, продолжая её на следующих страницах."""
    found = _find_table_start(doc)
    if found is None:
        return None
    start_page, grid_start, header_index, colmap, params = found

    scan = TableScan(colmap=colmap)
    header_row = grid_start.rows[header_index]
    scan.header_anchor = Anchor(
        start_page.number,
        (header_row.bbox[0], header_row.y0, header_row.bbox[2], header_row.y1),
        _row_quote(header_row, grid_start),
    )
    scan.pages.append(start_page.number)

    started = doc.pages.index(start_page)
    for offset, page in enumerate(doc.pages[started: started + max_pages]):
        if offset == 0:
            grid = grid_start
        else:
            grid = build_grid(page, min_vert_height=params[0], min_horiz_width=params[1])
        if grid is None:
            break
        rows = grid.rows[header_index + 1:] if offset == 0 else grid.rows
        page_items = 0
        for row in rows:
            first_col = min(row.cells) if row.cells else 0
            first_text = row.text(first_col)
            joined_norm = normalize(row.joined())
            if _TOTAL_START_RE.search(first_text) or _TOTAL_START_RE.search(joined_norm[:40]):
                values = _money_in_row(row, {first_col})
                if values or "ндс" in joined_norm:
                    key = normalize(first_text)[:40]
                    scan.totals.setdefault(
                        key,
                        TotalRow(
                            label=first_text.strip(),
                            values=values,
                            page=page.number,
                            anchor=Anchor(
                                page.number,
                                (row.bbox[0], row.y0, row.bbox[2], row.y1),
                                _row_quote(row, grid),
                            ),
                            cells=_cells_money(row),
                        ),
                    )
                continue
            item = _parse_item_row(row, colmap, page, grid)
            if item is not None:
                scan.items.append(item)
                page_items += 1
        if offset > 0:
            if page_items == 0:
                break
            scan.pages.append(page.number)
        if scan.totals and page_items == 0:
            break
    return scan if scan.items else None


def _parse_item_row(row: GridRow, colmap: dict[str, int], page: Page, grid: TableGrid) -> ItemRow | None:
    number = row.text(colmap["number"]).strip().rstrip(".") if "number" in colmap else ""
    if not number and row.cells:
        first = row.text(min(row.cells)).strip().rstrip(".")
        if _ITEM_NUMBER_RE.match(first):
            number = first
    name = row.text(colmap["name"]).strip() if "name" in colmap else ""
    qty = _dec(row.text(colmap["qty"])) if "qty" in colmap else None
    price = parse_money(row.text(colmap["price"])) if "price" in colmap else None
    cost = parse_money(row.text(colmap["cost"])) if "cost" in colmap else None
    qty_fact = _dec(row.text(colmap["qty_fact"])) if "qty_fact" in colmap else None
    price_fact = parse_money(row.text(colmap["price_fact"])) if "price_fact" in colmap else None
    cost_fact = parse_money(row.text(colmap["cost_fact"])) if "cost_fact" in colmap else None

    # Строка-раздел («4. Разработка и запуск форм лидогенерации») не имеет чисел
    # и позицией не является; служебные подписи вроде «(НДС не облагается)» — тоже.
    numbers_present = any(
        v is not None for v in (qty, price, cost, qty_fact, price_fact, cost_fact)
    )
    if not numbers_present:
        return None
    if not re.search(r"[А-Яа-яA-Za-z]{2,}", name or ""):
        return None
    if re.search(r"ндс|не облагается|в том числе|всего|итого", normalize(name)):
        return None
    bbox = row.bbox
    return ItemRow(
        number=number,
        name=name,
        unit=row.text(colmap["unit"]).strip() if "unit" in colmap else "",
        qty=qty,
        price=price,
        cost=cost,
        qty_fact=qty_fact,
        price_fact=price_fact,
        cost_fact=cost_fact,
        page=page.number,
        anchor=Anchor(page.number, (bbox[0], row.y0, bbox[2], row.y1), _row_quote(row, grid)),
    )


# --------------------------------------------------------------------------
# Калькуляция (Приложение № 2 к договору)
# --------------------------------------------------------------------------

@dataclass
class Calculation:
    items: list[ItemRow]
    declared_total: Decimal | None
    total_anchor: Anchor | None
    table_anchor: Anchor | None
    contract_price: Decimal | None
    contract_words: str
    vat_rate: Decimal = Decimal("0.20")
    pages: list[int] = field(default_factory=list)

    def sum_items(self) -> Decimal:
        return q2(sum((i.cost or Decimal(0)) for i in self.items))


_CALC_TITLE_RE = re.compile(r"калькуляци", re.IGNORECASE)


def extract_calculation(contract: Document) -> Calculation | None:
    """Калькуляция из договора: страницы приложения № 2."""
    candidates = _calculation_pages(contract)
    if not candidates:
        return None

    first = candidates[0]
    scan = scan_item_table_for_pages(contract, [first] + candidates[1:])
    if scan is None or not scan.items:
        return None

    total_row = scan.total("итого", "всего")
    declared = None
    if total_row and total_row.values:
        # В строке «ИТОГО 245 (раб. дней) 1 440 000,00» берём наибольшее значение.
        declared = max(total_row.values)
    if declared is None:
        declared = _total_from_text(contract, candidates)
    price, words = extract_contract_price(contract)
    vat = _vat_rate(contract.text)
    return Calculation(
        items=scan.items,
        declared_total=declared,
        total_anchor=scan.total("итого", "всего").anchor if scan.total("итого", "всего") else None,
        table_anchor=scan.header_anchor,
        contract_price=price,
        contract_words=words,
        vat_rate=vat,
        pages=scan.pages,
    )


def _calculation_pages(contract: Document) -> list[int]:
    """Страницы калькуляции: заголовок «Калькуляция» и таблица с ценой."""
    pages: list[int] = []
    started = False
    for page in contract.pages:
        text = normalize(page.text[:600])
        if not started:
            if _CALC_TITLE_RE.search(text) and ("цена" in text or "стоимост" in text):
                started = True
                pages.append(page.number)
        else:
            grid = build_grid(page)
            if grid is None:
                break
            joined = normalize(page.text[:400])
            if "итого" in normalize(page.text) or "стоимост" in joined or _ITEM_NUMBER_RE.match(
                (grid.rows[0].text(min(grid.rows[0].cells)) if grid.rows else "")
            ):
                pages.append(page.number)
                if "итого" in normalize(page.text):
                    break
            else:
                break
    return pages


def scan_item_table_for_pages(doc: Document, pages: list[int]) -> TableScan | None:
    """Разбор таблицы, ограниченный указанными страницами."""
    if not pages:
        return None
    subset = Document(
        doc_id=doc.doc_id,
        path=doc.path,
        name=doc.name,
        pages=[p for p in doc.pages if p.number in pages],
        kind=doc.kind,
    )
    scan = scan_item_table(subset, max_pages=len(pages))
    return scan


def _total_from_text(contract: Document, pages: list[int]) -> Decimal | None:
    pattern = re.compile(r"итого[^\n]{0,60}?([\d]{1,3}(?:[ \u00a0]\d{3})+[.,]\d{2})", re.IGNORECASE)
    for page in contract.pages:
        if pages and page.number not in pages:
            continue
        for line in page.lines:
            match = pattern.search(prepare(line.text))
            if match:
                return parse_money(match.group(1))
    return None


_PRICE_RE_CONTRACT = re.compile(r"цена\s+договора\s+составляет\s+([\d\s\u00a0]+)", re.IGNORECASE)
_PRICE_WORDS_RE = re.compile(r"цена\s+договора\s+составляет\s+[\d\s\u00a0]+\(([^)]{5,160})\)", re.IGNORECASE)


def extract_contract_price(contract: Document) -> tuple[Decimal | None, str]:
    """Цена договора и её запись прописью."""
    for page in contract.pages[:10]:
        text = prepare(page.text)
        match = _PRICE_RE_CONTRACT.search(text)
        if match:
            value = parse_money(match.group(1))
            words = _PRICE_WORDS_RE.search(text)
            return value, words.group(1).strip() if words else ""
    return None, ""


def _vat_rate(text: str) -> Decimal:
    match = re.search(r"НДС\s*(\d{1,2})\s*%", prepare(text))
    if match:
        return Decimal(match.group(1)) / Decimal(100)
    return Decimal("0.20")


# --------------------------------------------------------------------------
# Акт сдачи-приёмки / УПД
# --------------------------------------------------------------------------

@dataclass
class ActData:
    items: list[ItemRow]
    total_plan: Decimal | None = None
    total_fact: Decimal | None = None
    vsego_fact: Decimal | None = None
    unconfirmed: Decimal | None = None
    vat: Decimal | None = None
    period: Period | None = None
    contract_number: str = ""
    contract_price: Decimal | None = None
    contract_price_words: str = ""
    payable: Decimal | None = None
    payable_words: str = ""
    confirmed: Decimal | None = None
    table_anchor: Anchor | None = None
    totals_anchor: Anchor | None = None
    periods: list[Period] = field(default_factory=list)
    tax_rate: Decimal | None = None


_ACT_PRICE_RE = re.compile(
    r"договором\s+предусмотрена\s+оплата[^\n]{0,160}?([\d]{1,3}(?:[ \u00a0]\d{3})+[.,]\d{2})",
    re.IGNORECASE,
)
_ACT_PAYABLE_RE = re.compile(
    r"сумма,\s*подлежащая\s*уплате[^\n]{0,160}?([\d]{1,3}(?:[ \u00a0]\d{3})+[.,]\d{2})",
    re.IGNORECASE,
)
_PAREN_WORDS_RE = re.compile(r"\(([^)]{5,160})\)")


def _upd(doc: Document) -> ActData | None:
    """Позиции УПД на нескольких страницах. Внутри граф возможны разрывы сетки."""
    data = ActData(items=[])
    rates = set()
    for page in doc.pages:
        grid = build_grid(page, min_vert_height=7)
        if not grid:
            continue
        for row in grid.rows:
            values = [v for v in row.values() if v]
            text = " ".join(values)
            anchor = Anchor(page.number, row.bbox, row.joined())
            if "всего к оплате" in normalize(text):
                amounts = [a for v in values if (a := parse_money(v)) is not None]
                if len(amounts) >= 3:
                    data.total_fact = data.payable = amounts[-1]
                    data.vat = amounts[-2]
                    data.totals_anchor = anchor
                continue
            excise = next((i for i, v in enumerate(values) if "без акциз" in normalize(v)), None)
            if excise is None or excise < 6 or len(values) <= excise + 3:
                continue
            rate = re.fullmatch(r"(\d+(?:[.,]\d+)?)\s*%", values[excise+1])
            if not rate:
                continue
            rates.add(parse_money(rate[1]) / 100)
            qty, price, net = map(parse_money, values[excise-3:excise])
            tax, gross = map(parse_money, values[excise+2:excise+4])
            if None in (qty, price, net, tax, gross):
                continue
            position = next((i for i, v in enumerate(values[:3]) if v.isdigit()), None)
            if position is None:
                continue
            name = values[position + 1]
            # PDF переносит части слов в узкой графе отдельными строками.
            name = re.sub(r"\b(\w{5,}) (ции|ние|ных|ния)\b(?= \w)", r"\1\2", name)
            name = re.sub(r"\b(комплек) с\b", r"\1с", name, flags=re.I)
            data.items.append(ItemRow(values[position], name, unit=values[excise-4],
                                      qty_fact=qty, cost_fact=gross, page=page.number, anchor=anchor,
                                      net_price=price, net_cost=net, tax=tax))
            data.table_anchor = data.table_anchor or anchor
    if len(rates) == 1:
        data.tax_rate = next(iter(rates))
    ref = re.search(r"(?:основани\w* передачи|договор)[^\n]{0,160}?№\s*([\w/-]+)\s+от\s+\d", doc.text, re.I)
    if ref:
        data.contract_number = ref[1]
    return data if data.items else None


def extract_act(doc: Document) -> ActData | None:
    """Данные акта/УПД: позиции, итоги, сроки, цена договора."""
    if doc.grouped_as == "upd":
        parsed = _upd(doc)
        if parsed:
            return parsed
    scan = scan_item_table(doc, max_pages=4)
    if scan is None:
        return None

    text = prepare(doc.text)
    data = ActData(items=scan.items, table_anchor=scan.header_anchor)

    vsego = scan.total("всего")
    itogo = scan.total("итого")

    def _pair(row: TotalRow | None) -> tuple[Decimal | None, Decimal | None]:
        if row is None:
            return None, None
        plan = row.by_col(scan.colmap.get("cost"))
        fact = row.by_col(scan.colmap.get("cost_fact"))
        if plan is None and row.values:
            big = [v for v in row.values if v >= Decimal(100)]
            if len(big) >= 2:
                plan, fact = big[0], big[1]
            elif big:
                plan, fact = big[0], None
        return plan, fact

    plan_v, fact_v = _pair(vsego)
    plan_i, fact_i = _pair(itogo)
    # «ВСЕГО» — сумма оказанных услуг, «ИТОГО» — к оплате после вычета
    # неподтверждённых расходов. Это разные величины, их нельзя смешивать.
    data.total_plan = plan_i if plan_i is not None else plan_v
    data.vsego_fact = fact_v
    data.total_fact = fact_i if fact_i is not None else fact_v
    # Для подсветки в отчёте нужен якорь именно строки итога, а не шапки.
    for key in ("итого", "всего"):
        row = scan.total(key)
        if row is not None:
            data.totals_anchor = row.anchor
            break

    unconfirmed = scan.total("неподтвержд")
    if unconfirmed and unconfirmed.values:
        data.unconfirmed = unconfirmed.values[-1]
    vat_row = scan.total("ндс", "(в т.ч.")
    if vat_row and vat_row.values:
        data.vat = vat_row.values[-1]

    price_match = _ACT_PRICE_RE.search(text)
    if price_match:
        data.contract_price = parse_money(price_match.group(1))
        words = _PAREN_WORDS_RE.search(text[price_match.start(): price_match.start() + 400])
        data.contract_price_words = words.group(1).strip() if words else ""

    payable_match = _ACT_PAYABLE_RE.search(text)
    if payable_match:
        data.payable = parse_money(payable_match.group(1))
        words = _PAREN_WORDS_RE.search(text[payable_match.start(): payable_match.start() + 400])
        data.payable_words = words.group(1).strip() if words else ""

    confirmed = re.search(
        r"подтверждены\s+расходы[\s\S]{0,160}?сумму\s*([\d]{1,3}(?:[ \u00a0]\d{3})+[.,]\d{2})",
        text,
        re.IGNORECASE,
    )
    if confirmed:
        data.confirmed = parse_money(confirmed.group(1))

    period_match = re.search(r"фактический\s+срок\s+оказания[^\n]{0,80}", text, re.IGNORECASE)
    if period_match:
        data.period = parse_period(period_match.group())
        if data.period:
            data.periods.append(data.period)
    for period in find_periods(text):
        data.periods.append(period)
    if data.period is None and data.periods:
        data.period = data.periods[0]

    flat = " ".join(text.split())
    contract_no = re.search(
        r"договора\s+от\s+.{0,60}?(?:№|N[оo°]?)\s*([\wА-Яа-я\-/]{3,})", flat, re.IGNORECASE
    )
    if contract_no:
        data.contract_number = _clean_id(contract_no.group(1))
    return data


def _clean_id(value: str) -> str:
    cleaned = re.sub(r"^[^0-9A-Za-zА-Яа-я]+", "", value.strip())
    return cleaned.rstrip(".,;")


# --------------------------------------------------------------------------
# Финансовая таблица (финансовый отчёт)
# --------------------------------------------------------------------------

@dataclass
class FinRow:
    number: str
    name: str
    unit: str
    qty: Decimal | None
    calc_cost: Decimal | None
    docs: str
    fact_cost: Decimal | None
    pages: str
    contractor: str
    anchor: Anchor
    page: int = 0
    currency: str = "RUB"


@dataclass
class FinTable:
    rows: list[FinRow]
    total_calc: Decimal | None
    total_fact: Decimal | None
    page: int
    header: str
    anchor: Anchor | None
    totals_anchor: Anchor | None = None
    pages: list[int] = field(default_factory=list)
    accepted: Decimal | None = None


# Колонки финансовой таблицы по Регламенту: № | Услуга | ед. | кол-во |
# Стоимость по калькуляции | Реквизиты первичных документов | Фактически | Стр. | Соисполнитель
_FIN_COLS = {"number": 0, "name": 1, "unit": 2, "qty": 3, "calc": 4, "docs": 5, "fact": 6, "pages": 7, "contractor": 8}

# Порядок важен: «Наименование компании соисполнителя» не должно попасть
# в колонку услуги, а «Страницы отчета» — в наименование.
_FIN_HEADER_RULES = (
    ("contractor", re.compile(r"соисполнител")),
    ("pages", re.compile(r"^\s*стр")),
    ("docs", re.compile(r"реквизит")),
    ("number", re.compile(r"номер|^\s*№")),
    ("unit", re.compile(r"\bед\b|ед\.?\s*изм")),
    ("qty", re.compile(r"кол\s*-?\s*во|количеств")),
    ("cost", re.compile(r"стоимост")),
    ("name", re.compile(r"наимен|услуг")),
)


def _fin_colmap(grid: TableGrid, header_index: int) -> dict[str, int]:
    """Сопоставить колонки финансовой таблицы смысловым полям по шапке.

    У разных договоров таблица свёрстана по-разному: в одном «№ п/п» и
    «Номер пункта» — две колонки, в другом одна. Позиционная раскладка на
    таких документах сдвигается, поэтому поля берутся из текста шапки.
    Колонок «стоимость» две: первая — по калькуляции, вторая — фактическая.
    """
    headers: dict[int, list[str]] = {}
    for row in grid.rows[max(0, header_index - 2): header_index + 2]:
        for col, cell in row.cells.items():
            headers.setdefault(col, []).append(cell.text)

    cols: dict[str, int] = {}
    cost_cols: list[int] = []
    for col in sorted(headers):
        text = normalize(" ".join(headers[col]))
        if not text:
            continue
        for field, pattern in _FIN_HEADER_RULES:
            if not pattern.search(text):
                continue
            if field == "cost":
                cost_cols.append(col)
            elif field not in cols:
                cols[field] = col
            break

    if len(cost_cols) >= 2:
        cols["calc"], cols["fact"] = cost_cols[0], cost_cols[1]
    elif cost_cols:
        cols["fact"] = cost_cols[0]
    return cols


def _fin_colmap_positional(grid: TableGrid) -> dict[str, int]:
    offset = 1 if grid.col_bounds and abs(grid.col_bounds[0]) < 0.01 else 0
    return {key: value + offset for key, value in _FIN_COLS.items()}


def _wide_table(page: Page, grid: TableGrid) -> FinTable | None:
    """Форма с 11 подписанными графами и общим блоком фактических затрат."""
    indices = next((i for i, r in enumerate(grid.rows)
                    if r.values() == [str(n) for n in range(1, 12)]), None)
    if indices is None:
        return None
    base = min(grid.rows[indices].cells)
    body = grid.rows[indices + 1:]
    end = next((i for i, r in enumerate(body) if "итого" in normalize(r.joined())), len(body))
    data = body[:end]
    markers = [i for i, r in enumerate(data) if r.text(base) and parse_money(r.text(base + 4)) is not None]
    if not markers:
        return None
    rows = []
    header = grid.rows[indices - 1]
    for pos, index in enumerate(markers):
        row = data[index]
        left = (markers[pos-1] + index) // 2 + 1 if pos else 0
        right = (index + markers[pos+1]) // 2 + 1 if pos + 1 < len(markers) else len(data)
        block = data[left:right]
        def values(col, source):
            return " ".join(r.text(base + col) for r in source if r.text(base + col))
        actual = values(7, block) if len(markers) == 1 else ""
        iso = re.search(r"\b(CNY|USD|EUR|RUB)\b", actual)
        box = (header.bbox[0], block[0].y0, header.bbox[2], block[-1].y1)
        rows.append(FinRow(
            row.text(base), values(1, block), row.text(base+2), _dec(row.text(base+3)),
            parse_money(row.text(base+4)), values(5, data), parse_money(actual.split(iso[0])[0] if iso else actual),
            values(8, data), values(9, data), Anchor(page.number, box, " ".join(r.joined() for r in block)),
            page.number, iso[0] if iso else "RUB"))
    total = body[end] if end < len(body) else None
    return FinTable(rows, parse_money(total.text(base+4)) if total else None,
                    parse_money(total.text(base+7)) if total else None, page.number, header.joined(),
                    Anchor(page.number, header.bbox, header.joined()),
                    Anchor(page.number, total.bbox, total.joined()) if total else None, [page.number],
                    next((parse_money(r.text(base+10)) for r in data if parse_money(r.text(base+10)) is not None), None))


def extract_fin_table(doc: Document) -> FinTable | None:
    """Финансовая таблица отчёта (часто продолжается на следующей странице)."""
    start_page = None
    header_index = None
    for page in doc.pages:
        grid = build_grid(page)
        if grid is None:
            continue
        if "реквизит" in normalize(page.text) and "калькуляц" in normalize(page.text):
            wide = _wide_table(page, grid)
            if wide:
                return wide
        for row in grid.rows:
            # Начало шапки — строка со словом «Реквизиты»; остальные её части
            # («Стоимость») могут быть в следующих двух строках.
            if "реквизит" not in normalize(row.joined()):
                continue
            position = row.index
            window = normalize(" ".join(part.joined() for part in grid.rows[position: position + 3]))
            if "стоимост" in window or "калькуляц" in window:
                start_page, header_index = page, position
                break
        if start_page is not None:
            break
    if start_page is None or header_index is None:
        return None

    start_grid = build_grid(start_page)
    cols = _fin_colmap(start_grid, header_index) if start_grid else {}
    if (
        "name" not in cols
        or "number" not in cols
        or ("fact" not in cols and "calc" not in cols)
    ):
        cols = _fin_colmap_positional(start_grid)

    rows: list[FinRow] = []
    total_calc = total_fact = None
    header_quote = ""
    header_anchor = None
    totals_anchor = None
    used_pages: list[int] = []

    started = doc.pages.index(start_page)
    for offset, page in enumerate(doc.pages[started: started + 3]):
        grid = build_grid(page)
        if grid is None:
            break
        if offset == 0:
            header_row = grid.rows[header_index]
            header_quote = _row_quote(header_row, grid)
            header_anchor = Anchor(
                page.number,
                (header_row.bbox[0], header_row.y0, header_row.bbox[2], header_row.y1),
                header_quote,
            )
            page_rows = grid.rows[header_index + 1:]
        else:
            page_rows = grid.rows
        count = 0
        stop = False
        for row in page_rows:
            texts = {c: row.text(c) for c in sorted(row.cells)}
            joined = normalize(" ".join(texts.values()))
            if "итого" in joined or "всего" in joined:
                row_bbox = row.bbox
                totals_anchor = Anchor(
                    page.number,
                    (row_bbox[0], row.y0, row_bbox[2], row.y1),
                    _row_quote(row, grid),
                )
                numbers = [parse_money(v) for v in texts.values()]
                numbers = [n for n in numbers if n is not None]
                if len(numbers) >= 2:
                    total_calc, total_fact = numbers[0], numbers[1]
                elif numbers:
                    total_fact = numbers[-1]
                stop = True
                continue
            number = texts.get(cols.get("number", -1), "").strip().rstrip(".")
            if not re.fullmatch(r"\d{1,2}(?:\.\d{1,2}){0,3}", number or ""):
                continue
            # Строки-разделы («4.», «7.1.») не содержат сумм — это не позиции затрат.
            if parse_money(texts.get(cols.get("calc", -1), "")) is None and parse_money(
                texts.get(cols.get("fact", -1), "")
            ) is None:
                continue
            if not re.search(r"[А-Яа-яA-Za-z]{2,}", texts.get(cols.get("name", -1), "")):
                continue
            bbox = row.bbox
            rows.append(
                FinRow(
                    number=number,
                    name=texts.get(cols.get("name", -1), "").strip(),
                    unit=texts.get(cols.get("unit", -1), "").strip(),
                    qty=_dec(texts.get(cols.get("qty", -1), "")),
                    calc_cost=parse_money(texts.get(cols.get("calc", -1), "")),
                    docs=texts.get(cols.get("docs", -1), "").strip(),
                    fact_cost=parse_money(texts.get(cols.get("fact", -1), "")),
                    pages=texts.get(cols.get("pages", -1), "").strip(),
                    contractor=texts.get(cols.get("contractor", -1), "").strip(),
                    anchor=Anchor(page.number, (bbox[0], row.y0, bbox[2], row.y1), _row_quote(row, grid)),
                    page=page.number,
                )
            )
            count += 1
        if stop:
            if count:
                used_pages.append(page.number)
            break
        if count:
            used_pages.append(page.number)
        elif offset > 0:
            break

    if not rows:
        return None
    # Если половина строк не имеет ни одной суммы, раскладка колонок неверна:
    # лучше честно сказать «не разобрано», чем выдать ложные расхождения.
    with_money = sum(1 for r in rows if r.calc_cost is not None or r.fact_cost is not None)
    if with_money < max(1, len(rows) // 2):
        return None

    # Мало строк при расхождении с итогом — признак того, что таблица
    # разобрана частично (сложная вёрстка, многострочные ячейки). В этом
    # случае проверки сумм не запускаются, иначе система сообщит о
    # несуществующем расхождении.
    if len(rows) < 3:
        declared = total_fact if total_fact is not None else total_calc
        part = total_fact if total_fact is not None else total_calc
        if declared:
            got = sum(
                (r.fact_cost if r.fact_cost is not None else (r.calc_cost or Decimal(0)))
                for r in rows
            )
            if abs(got - declared) > declared * Decimal(0.01):
                return None
    return FinTable(
        rows=rows,
        total_calc=total_calc,
        total_fact=total_fact,
        page=start_page.number,
        header=header_quote,
        anchor=header_anchor,
        totals_anchor=totals_anchor,
        pages=used_pages,
    )


# --------------------------------------------------------------------------
# Счёт на оплату
# --------------------------------------------------------------------------

@dataclass
class Invoice:
    number: str = ""
    date: str = ""
    amount: Decimal | None = None
    vat: Decimal | None = None
    amount_words: str = ""
    period: Period | None = None
    contract_number: str = ""
    basis: str = ""
    anchor: Anchor | None = None
    item_amounts: list[Decimal] = field(default_factory=list)
    invoice_date: object | None = None


_NUM_SIGN = r"(?:№|N[оo°]?|N)"
_INVOICE_NO_RE = re.compile(
    rf"сч[её]т\s+на\s+оплату\s*{_NUM_SIGN}\s*([\w\-/]+)\s*от\s*"
    r"([«\"]?\d{1,2}[»\"]?(?:\s+[а-яё]+\s+|[./-]\d{1,2}[./-])\d{2,4})", re.IGNORECASE
)
_INVOICE_TOTAL_RE = re.compile(r"всего\s+к\s+оплате[:\s]*([\d\s\u00a0]+[.,]\d{2})", re.IGNORECASE)
_INVOICE_SUM_RE = re.compile(r"на\s+сумму\s*([\d\s\u00a0]+[.,]\d{2})\s*руб", re.IGNORECASE)
_INVOICE_ITOGO_RE = re.compile(r"итого[:\s]*([\d\s\u00a0]+[.,]\d{2})", re.IGNORECASE)
_INVOICE_VAT_RE = re.compile(r"ндс\s*(\d{1,2})\s*%[:\s]*([\d\s\u00a0]+[.,]\d{2})", re.IGNORECASE)


def extract_invoice(doc: Document) -> Invoice | None:
    """Реквизиты счёта на оплату."""
    text = prepare(doc.text)
    flat = " ".join(text.split())
    invoice = Invoice()

    match = _INVOICE_NO_RE.search(flat)
    if match:
        invoice.number = match.group(1).strip()
        invoice.date = match.group(2).strip().rstrip(",")
        from ..norm.dates import parse_date

        invoice.invoice_date = parse_date(invoice.date)
    if not invoice.number:
        alt = re.search(r"сч[её]т[^\n]{0,20}?№\s*([\w\-/]+)", flat, re.IGNORECASE)
        if alt:
            invoice.number = alt.group(1)

    value = _INVOICE_TOTAL_RE.search(flat) or _INVOICE_SUM_RE.search(flat) or _INVOICE_ITOGO_RE.search(flat)
    if value:
        invoice.amount = parse_money(value.group(1))

    vat = _INVOICE_VAT_RE.search(flat)
    if vat:
        invoice.vat = parse_money(vat.group(2))

    words = re.search(r"([А-ЯЁ][а-яё]+(?:\s+[а-яё]+){1,12}\s+рубл[а-яё]*\s+\d{2}\s+копе[йе][а-яё]*)", text)
    if words:
        invoice.amount_words = words.group(1).strip()

    basis = re.search(r"основание[:\s]*([^\n]{5,150})", text, re.IGNORECASE)
    if basis:
        invoice.basis = basis.group(1).strip()
    contract_no = re.search(r"договор[уа]?\s+от\s+[\d.]+\s*г?\.?\s*(?:№|N)\s*([\wА-Яа-я\-/]{3,})", text, re.IGNORECASE)
    if contract_no:
        invoice.contract_number = _clean_id(contract_no.group(1))

    # Период берём только из явных конструкций: дата выставления счёта
    # периодом не является и не должна вызывать ложных расхождений.
    period = re.search(r"\(\s*за\s+([^)]{3,40})\)", flat, re.IGNORECASE)
    if period:
        invoice.period = parse_period(period.group(1))
        if invoice.period is None:
            # «(за октябрь)» без года — год берём из даты счёта.
            from ..norm.dates import month_bounds, _month_from_stem

            month = _month_from_stem(normalize(period.group(1)).split()[0])
            year_match = re.search(r"20\d\d", invoice.date or "")
            if month and year_match:
                start, end = month_bounds(month, int(year_match.group()))
                from ..norm.dates import MONTH_NAME, Period

                invoice.period = Period(start, end, MONTH_NAME[month], period.group(1), year_inferred=True)
    if invoice.period is None:
        period = re.search(
            r"за\s+((?:январ|феврал|март|апрел|ма[йя]|июн|июл|август|сентябр|октябр|ноябр|декабр)[а-я]*\s+20\d\d)",
            flat,
            re.IGNORECASE,
        )
        if period:
            invoice.period = parse_period(period.group(1))

    first = doc.pages[0]
    for line in first.lines:
        low = normalize(line.text)
        if "счет на оплату" in low or "счёт на оплату" in low:
            invoice.anchor = Anchor(first.number, (line.x0, line.y0, line.x1, line.y1), line.text)
            break
    return invoice


def ids_equal(a: str, b: str) -> bool:
    """Сравнение номеров документов по скелету."""
    sa, sb = skeleton(a), skeleton(b)
    if not sa or not sb:
        return False
    if sa == sb:
        return True
    shorter, longer = (sa, sb) if len(sa) <= len(sb) else (sb, sa)
    return len(shorter) >= 4 and longer.endswith(shorter)
