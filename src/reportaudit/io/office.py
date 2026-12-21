"""Чтение таблиц и абзацев с адресами. Макросы и внешние связи не запускаются."""
from __future__ import annotations

import ast
import csv
import hashlib
import io
import re
import zipfile
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from ..model import Document, Record


def _value(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (date, datetime)):
        return value.strftime("%d.%m.%Y")
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return " ".join(str(value).split())


def _cell_value(cell, cells, memo, depth=0):
    """Минимальный безопасный расчёт арифметических формул без кэша Office."""
    if cell.data_type != "f":
        return cell.value
    if cell.coordinate in memo:
        return memo[cell.coordinate]
    if depth > 20 or len(str(cell.value)) > 512:
        raise ValueError

    def fetch(address):
        child = cells.get(address)
        if not child:
            return None
        return _cell_value(child, cells, memo, depth + 1)

    def add_range(match):
        from openpyxl.utils import get_column_letter, range_boundaries
        x1, y1, x2, y2 = range_boundaries(match[1])
        if (x2 - x1 + 1) * (y2 - y1 + 1) > 50000 or y2 < y1 or x2 < x1:
            raise ValueError
        values = (fetch(f"{get_column_letter(x)}{y}")
                  for y in range(y1, y2 + 1) for x in range(x1, x2 + 1))
        return str(sum(Decimal(str(v)) for v in values if v is not None))

    expr = str(cell.value)[1:].upper().replace("$", "")
    expr = re.sub(r"SUM\(([A-Z]+\d+:[A-Z]+\d+)\)", add_range, expr)
    tree = ast.parse(expr, mode="eval")

    def calculate(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return Decimal(str(node.value))
        if isinstance(node, ast.Name) and re.fullmatch("[A-Z]{1,3}[1-9][0-9]*", node.id):
            return Decimal(str(fetch(node.id)))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return -calculate(node.operand)
        if isinstance(node, ast.BinOp):
            a, b = calculate(node.left), calculate(node.right)
            if isinstance(node.op, ast.Add):
                return a + b
            if isinstance(node.op, ast.Sub):
                return a - b
            if isinstance(node.op, ast.Mult):
                return a * b
            if isinstance(node.op, ast.Div) and b:
                return a / b
        raise ValueError

    result = calculate(tree.body)
    if not result.is_finite() or abs(result) > Decimal("1e20"):
        raise ValueError
    memo[cell.coordinate] = result
    return result


def _xlsx(doc: Document):
    import openpyxl
    from openpyxl.utils import get_column_letter

    book = openpyxl.load_workbook(doc.path, read_only=True, keep_links=False)
    try:
        for sheet in book:
            sheet.reset_dimensions()
            rows, cells, memo = {}, {}, {}
            for i, row in enumerate(sheet.rows, 1):
                if i > 50000 or len(cells) > 250000 or len(row) > 1024:
                    raise ValueError("Слишком большая таблица")
                nonempty = [c for c in row if c.value is not None]
                if nonempty:
                    rows[i] = nonempty
                    cells.update((c.coordinate, c) for c in nonempty)
            for i, row in rows.items():
                values = [""] * row[-1].column
                for cell in row:
                    try:
                        val = _cell_value(cell, cells, memo)
                        if cell.data_type == "e":
                            raise ValueError
                        values[cell.column - 1] = _value(val)
                    except (ValueError, TypeError, SyntaxError, ArithmeticError, RecursionError):
                        doc.warnings.append(f"{sheet.title}!{cell.coordinate} · значение формулы недоступно")
                address = f"{sheet.title}!A{i}:{get_column_letter(len(values))}{i}"
                doc.records.append(Record(address, tuple(values), sheet.title))
    finally:
        book.close()


def _docx(doc: Document):
    import docx
    from docx.table import Table

    book = docx.Document(doc.path)
    table_no = para_no = 0
    for block in book.iter_inner_content():
        if isinstance(block, Table):
            table_no += 1
            table = f"Таблица {table_no}"
            for i, row in enumerate(block.rows, 1):
                values = tuple(_value(c.text) for c in row.cells)
                if any(values):
                    doc.records.append(Record(f"{table}, строка {i}", values, table))
        else:
            para_no += 1
            if block.text.strip():
                doc.records.append(Record(f"Абзац {para_no}", (_value(block.text),)))


def _plain(doc: Document, raw: bytes):
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1251")
    if doc.kind in ("txt", "md"):
        for i, line in enumerate(text.splitlines(), 1):
            if line.strip():
                doc.records.append(Record(f"Строка {i}", (line.strip(),)))
        return
    # Sniffer предпочитает запятую даже при совпадении запятой в шапке
    # с десятичной запятой в каждой строке. Оцениваем ширину с учётом кавычек.
    sample = text[:32768]

    def score(delimiter):
        rows = csv.reader(io.StringIO(sample), delimiter=delimiter)
        widths = [len(row) for row in rows if any(row)]
        if not widths or widths[0] < 2:
            return (0, 0)
        return (widths.count(widths[0]), widths[0])

    delim = max(";\t,|", key=score)
    if score(delim) == (0, 0):
        try:
            delim = csv.Sniffer().sniff(sample, delimiters=";\t,|").delimiter
        except csv.Error:
            delim = max(";\t,|", key=sample.count)
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    for row in reader:
        if any(row):
            doc.records.append(Record(f"Строка {reader.line_num}", tuple(map(_value, row)), "CSV"))


def load_office(path: Path) -> Document:
    raw = path.read_bytes()
    kind = path.suffix[1:].lower()
    doc = Document(path.stem, str(path), path.name, kind=kind, digest=hashlib.sha256(raw).hexdigest())
    if kind in ("docx", "xlsx"):
        with zipfile.ZipFile(path) as z:
            if sum(f.file_size for f in z.infolist()) > 128 * 1024**2:
                raise ValueError("Содержимое Office превышает 128 МБ")
            for entry in z.namelist():
                if re.fullmatch(r"(?:word|xl)/media/[^/]+\.(?:jpe?g|png)", entry, re.I):
                    doc.images.append(z.read(entry))
        (_docx if kind == "docx" else _xlsx)(doc)
    else:
        _plain(doc, raw)
    if not doc.records:
        doc.warnings.append("Нет доступных текстовых строк")
    return doc
