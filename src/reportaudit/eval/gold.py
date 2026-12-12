"""Разбор эталонной разметки из «Комментарии по договорам.docx».

Документ содержит перечень заранее известных несоответствий по каждому
договору с указанием документа и страницы. Он используется как эталон
для оценки полноты (recall) и как ориентир при настройке порогов.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

DOC_KINDS = {
    "акт": "act",
    "упд": "upd",
    "счет": "invoice",
    "счёт": "invoice",
    "содержательный": "content_report",
    "финансовый": "financial_report",
}

_PAGE_RE = re.compile(r"с\.\s*(\d{1,3})")
_CONTRACT_RE = re.compile(r"^договор\s+(\d+)\s*$", re.IGNORECASE)


@dataclass
class GoldItem:
    """Одно эталонное несоответствие."""

    contract: str
    doc_kind: str
    page: int | None
    text: str
    raw: str = ""

    @property
    def key(self) -> str:
        page = f"с.{self.page}" if self.page else "без стр."
        return f"{self.contract} / {self.doc_kind} / {page}: {self.text[:70]}"


@dataclass
class GoldSet:
    items: list[GoldItem] = field(default_factory=list)

    def for_contract(self, contract: str) -> list[GoldItem]:
        return [i for i in self.items if i.contract == contract]

    def __len__(self) -> int:
        return len(self.items)


def _doc_kind(text: str) -> str | None:
    lowered = text.lower()
    for key, kind in DOC_KINDS.items():
        if lowered.startswith(key):
            return kind
    return None


def load_gold(path: str) -> GoldSet:
    """Прочитать разметку из docx."""
    import docx

    document = docx.Document(path)
    paragraphs = [p.text.strip() for p in document.paragraphs if p.text.strip()]

    gold = GoldSet()
    contract = ""
    doc_kind = ""
    last_page: int | None = None
    for raw in paragraphs:
        match = _CONTRACT_RE.match(raw)
        if match:
            contract = f"Договор {match.group(1)}"
            doc_kind = ""
            continue

        kind = _doc_kind(raw)
        if kind is not None and contract:
            doc_kind = kind
            page_match = _PAGE_RE.search(raw)
            last_page = int(page_match.group(1)) if page_match else None
            remainder = raw.split(":", 1)[1].strip() if ":" in raw else ""
            if remainder:
                _add(gold, contract, doc_kind, raw, remainder)
            continue

        if contract and doc_kind and raw.lower().startswith(("-", "–", "—")):
            page_match = _PAGE_RE.search(raw)
            if page_match:
                last_page = int(page_match.group(1))
            body = raw.lstrip("-–— ").strip()
            if last_page and not page_match and not _PAGE_RE.search(body):
                body = f"с. {last_page} – {body}"
            _add(gold, contract, doc_kind, body, body.split("–", 1)[-1].strip() if "–" in body else body)
    return gold


def _add(gold: GoldSet, contract: str, doc_kind: str, raw: str, body: str) -> None:
    page_match = _PAGE_RE.search(raw)
    page = int(page_match.group(1)) if page_match else None
    # Одна строка разметки может содержать несколько замечаний через «;».
    parts = [p.strip(" .") for p in re.split(r";\s*(?=[а-яё])", body) if len(p.strip()) > 25]
    for part in parts or [body]:
        gold.items.append(
            GoldItem(contract=contract, doc_kind=doc_kind, page=page, text=part, raw=raw)
        )
