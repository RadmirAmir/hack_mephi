"""Единая схема работ из заявки, постановки, калькуляции и отчёта."""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal

from ..findings import Evidence
from ..io.load import role_for_path
from ..model import Document, Package, Record
from ..norm.money import MULTIPLIERS, parse_money_with_units
from ..norm.ru import normalize, prepare
from .tables import build_grid

PLAN = ("application", "specification", "calculation")
ROLES = PLAN + ("content", "expenses")
HEADERS = (
    ("stage", r"^(?:(?:номер|№|название|наименование)\s*)?(?:этап[аы]?|част[ьи]|подзадач[аи])(?: работ[ы]?)?$"),
    ("rate", r"ставк|тариф|цена.*(?:час|ед)|стоимость.*(?:часа|ч/ч|1 ч\b)|руб\W*/\W*ч|^цена$"),
    ("hours", r"трудоем|чел[./ -]*ч|часы|часов|час[аы]?$|^ч$|^кол-?во ч"),
    ("category", r"категор|тип работ|вид работ|направлени|специализац"),
    ("deadline", r"срок|дедлайн|окончан|завершен|дата выполнения|дата сдачи|^дата$|период"),
    ("receipt", r"подтвержд|чек\b|номер платеж|файл|квитанц"),
    ("amount", r"стоимост|сумм|затраты|итого|бюджет|всего|к оплате"),
    ("name", r"наименован|названи|описание задач|содержание раб|^работа$|^статья|^услуга|^задача$|^расход$"),
    ("id", r"^№|^n\b|^id\b|^код\b|номер|идентификатор|^пункт|^п/п|^шифр"),
    ("detail", r"требован|результат|описани|выполнен|критери|что сделано|постановк|функционал"),
)
ID = r"(?:[A-Za-zА-Яа-яЁё]{1,16}[-/]?)?\d+(?:[./-][\w]+)*"
TASK_START = re.compile(
    rf"^(?:[-•]\s*)?(?:(?:задача|работа|пункт|задание|требование)\s*[:№#-]*\s*|[№#]\s*)?"
    rf"(?P<key>{ID})(?:[.):]\s*|\s+[-–—]\s*|\s+)(?P<name>.+)$", re.I)
META = re.compile(rf"\b(заявк\w*|договор\w*)\s*(?:от\s+[\d./-]+\s+)?(?:№|N[o°]?|#)\s*({ID})\b", re.I)


@dataclass
class Task:
    role: str
    key: str
    name: str
    source: Evidence
    category: str = ""
    deadline: str = ""
    detail: str = ""
    hours: Decimal | None = None
    rate: Decimal | None = None
    amount: Decimal | None = None
    receipt: str = ""
    group: str = ""
    details: list[Evidence] = field(default_factory=list)
    stage: str = ""
    parts: tuple[Task, ...] = ()

    @property
    def label(self):
        return f"{self.key} {self.name}".strip()

    def to_dict(self):
        return {
            "role": self.role, "id": self.key, "name": self.name,
            "category": self.category, "deadline": self.deadline, "detail": self.detail,
            **{k: str(v) if v is not None else None for k, v in
               (("hours", self.hours), ("rate", self.rate), ("amount", self.amount))},
            "receipt": self.receipt, "source": self.source.to_dict(),
            **({"stage": self.stage} if self.stage else {}),
            "detail_sources": [s.to_dict() for s in self.details],
        }


@dataclass
class TaskSet:
    rows: list[Task] = field(default_factory=list)
    totals: list[tuple[str, Decimal, Evidence]] = field(default_factory=list)
    numbers: dict[str, list[tuple[str, Evidence]]] = field(default_factory=lambda: defaultdict(list))
    links: list[dict] = field(default_factory=list)
    mode: str = ""
    warnings: list[str] = field(default_factory=list)


def _source(doc: Document, row: Record, label: str) -> Evidence:
    return Evidence(doc.doc_id, doc.name, doc.grouped_as, row.page,
                    row.text[:1200], row.bbox, label, row.address)


def _num(raw: str, header: str = "") -> Decimal | None:
    s = normalize(raw)
    s = re.sub(r"\s*(?:/ч(?:ас)?|чел[./ -]*ч|ч(?:ас(?:а|ов|ы)?)?)\.?\s*$", "", s)
    neg = s.startswith("-") or (s.startswith("(") and s.endswith(")"))
    s = s.strip("-() ")
    val = parse_money_with_units(s)
    if val is None or not val.is_finite() or abs(val) >= Decimal("1e18"):
        return None
    unit = re.search(r"\b(тыс|млн|млрд)\b", header)
    if unit and not re.search(r"(тыс|млн|млрд)\b", s):
        val *= MULTIPLIERS[unit[1]]
    return -val if neg else val


def _header(cells):
    fields = {}
    for col, text in enumerate(cells):
        s = normalize(text).strip(" .:")
        if len(s) > 70:
            continue
        for field_name, pattern in HEADERS:
            if re.search(pattern, s):
                fields.setdefault(field_name, col)
                break
    if len(fields) >= 2 and ({"name", "id"} & fields.keys()):
        return fields
    return {}


def _records(doc: Document):
    if doc.records:
        yield from doc.records
        return
    for page in doc.pages:
        grid = build_grid(page, min_rows=2, min_vert_height=9)
        if grid and any(_header(row.values()) for row in grid.rows[:6]):
            for row in grid.rows:
                cells = tuple(row.text(i) for i in range(max(row.cells, default=0) + 1))
                yield Record(f"Стр. {page.number}, строка {row.index + 1}", cells,
                             "PDF", page.number, row.bbox)
        else:
            for line in page.lines:
                cells = tuple(t.strip() for t in line.text.split("|"))
                yield Record(f"Стр. {page.number}", cells, "PDF" if len(cells) > 1 else "",
                             page.number, (line.x0, line.y0, line.x1, line.y1))


def _text_tasks(doc: Document, recs: list[Record], role: str, result: TaskSet):
    last = None
    for row in recs:
        text = row.text
        if not text or META.match(text):
            continue
        # Поля свободной формы вида «Задача T-17. Выгрузка. Трудоёмкость: 8 ч».
        parts = re.split(r"\s*(?:;|\||(?<!\d)\.\s+(?=[А-ЯЁ])|,\s+(?=[а-яА-ЯёЁ ]+:))\s*", text)
        match = TASK_START.match(parts[0])
        if match and not re.fullmatch(r"\d{1,2}[./]\d{1,2}[./]\d{2,4}", match["key"]):
            last = Task(role, match["key"], match["name"].strip(" ."), _source(doc, row, "Задача"),
                        group=doc.doc_id)
            parts = parts[1:]
            result.rows.append(last)
        elif last is None:
            continue
        if row.address != last.source.location or row.text != last.source.quote:
            last.details.append(_source(doc, row, "Описание"))
        for part in parts:
            key, sep, value = part.partition(":")
            if sep and (name := next((k for k, pat in HEADERS if re.search(pat, normalize(key))), None)):
                if name in ("rate", "hours", "amount"):
                    setattr(last, name, _num(value, normalize(key)))
                elif name in ("deadline", "category", "receipt", "name", "stage"):
                    setattr(last, name, value.strip())
                else:
                    last.detail = (last.detail + " " + value.strip()).strip()
            elif part:
                last.detail = (last.detail + " " + part).strip()


def _table(doc: Document, table: str, rows: list[Record], role: str, result: TaskSet):
    columns = {}
    headers = []
    group = f"{doc.doc_id}/{table}"
    for row in rows:
        cells = row.cells
        if not any(cells):
            continue
        # Распознаём шапку по сочетанию полей. Значения данных не меняют схему.
        candidate = _header(cells)
        if candidate and (not columns or cells == headers) and not any(_num(v) is not None for v in cells):
            columns, headers = candidate, cells
            if role not in ROLES:
                role = "calculation" if "rate" in columns else "content"
            continue
        if not columns:
            continue
        values = {key: cells[i] if i < len(cells) else "" for key, i in columns.items()}
        if re.match(r"^(?:всего|итого|итоговая стоимость|к оплате)\b", normalize(row.text)):
            if "amount" in columns:
                total = _num(values.get("amount", ""), normalize(headers[columns["amount"]]))
                if total is not None:
                    result.totals.append((group, total, _source(doc, row, "Заявленный итог")))
            continue
        name = values.get("name", "") or values.get("detail", "")
        key = values.get("id", "").strip("№ #.")
        if not name and not key:
            continue
        if not key and not values.get("name") and values.get("detail") and result.rows and result.rows[-1].group == group:
            last = result.rows[-1]
            last.detail = f"{last.detail} {values['detail']}".strip()
            last.details.append(_source(doc, row, "Продолжение"))
            continue
        kwargs = {attr: values.get(attr, "") for attr in ("category", "deadline", "detail", "receipt", "stage")}
        for attr in ("hours", "rate", "amount"):
            if attr not in columns:
                continue
            raw = values[attr]
            kwargs[attr] = _num(raw, normalize(headers[columns[attr]]))
            if raw and kwargs[attr] is None and raw not in {"—", "–", "-"}:
                result.warnings.append(f"{doc.name} · {row.address} · не распознано число «{raw[:35]}»")
        task = Task(role, key, name, _source(doc, row, "Строка таблицы"), group=group, **kwargs)
        result.rows.append(task)


def extract_tasks(package: Package) -> TaskSet:
    result = TaskSet()
    dedicated = any(d.grouped_as in PLAN for d in package.documents)
    for doc in package.documents:
        role = doc.grouped_as
        if role == "content_report" and (dedicated or doc.records):
            role = "content"
        if role not in ROLES and not (role == "other" and doc.records):
            continue
        if role == "other" and doc.records:
            role = "content"
        recs = list(_records(doc))
        for r in recs[:20]:
            for m in META.finditer(prepare(r.text)):
                kind = "заявка" if m[1].lower().startswith("заяв") else "договор"
                result.numbers[kind].append((m[2], _source(doc, r, "Реквизиты")))
        by_table = defaultdict(list)
        for r in recs:
            by_table[r.table].append(r)
        before = len(result.rows)
        for table, rows in by_table.items():
            if not table:
                _text_tasks(doc, rows, role, result)
                continue
            sheet_role = role_for_path(table + ".xlsx") if doc.kind == "xlsx" else "other"
            _table(doc, table, rows, sheet_role if sheet_role in ROLES else role, result)
        if before == len(result.rows) and role in ROLES:
            result.warnings.append(f"{doc.name} · не удалось выделить строки задач")
    return result
