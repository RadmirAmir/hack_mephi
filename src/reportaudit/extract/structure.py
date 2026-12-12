"""Извлечение структуры Технического задания и содержательного отчёта.

Регламент подготовки отчётной документации требует, чтобы содержание
содержательного отчёта повторяло нумерацию и последовательность пунктов
Технического задания (п. 4.3.1), а основная часть отражала исполнение
каждого пункта (п. 4.4). Для этих проверок нужны перечни пунктов.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..model import Anchor, Document
from ..norm.ru import normalize, prepare

_SECTION_RE = re.compile(r"^\s*(\d{1,2}(?:\.\d{1,2}){0,2})\.?\s+(\S.{2,90})$")
_TZ_TITLE_RE = re.compile(r"техническ\w*\s+задани", re.IGNORECASE)
_APPENDIX1_RE = re.compile(r"приложение\s*№\s*1", re.IGNORECASE)
_APPENDIX2_RE = re.compile(r"приложение\s*№\s*2", re.IGNORECASE)
_TOC_RE = re.compile(r"^\s*содержани[ея]\s*$", re.IGNORECASE)


@dataclass
class Section:
    """Пункт документа с заголовком и ссылкой на источник."""

    number: str
    title: str
    anchor: Anchor

    @property
    def level(self) -> int:
        return self.number.count(".") + 1


_JUNK_TITLES = ("конфиденциально", "декабря", "января", "февраля", "марта", "апреля",
                "мая", "июня", "июля", "августа", "сентября", "октября", "ноября")


def _good_title(title: str) -> bool:
    """Отсеять колонтитулы и даты, попавшие в разбор пунктов."""
    if not title or len(title) < 8:
        return False
    low = normalize(title)
    if any(low.startswith(junk) for junk in _JUNK_TITLES):
        return False
    if re.fullmatch(r"[\d\s.,]+", title):
        return False
    words = [w for w in re.findall(r"[А-Яа-яA-Za-z]{2,}", title)]
    return len(words) >= 2


def _clean_title(text: str) -> str:
    title = prepare(text).strip()
    title = re.sub(r"^[\d.\s]+", "", title)
    return title.rstrip(" .:;").strip()


def tz_pages(contract: Document) -> list[int]:
    """Страницы Приложения № 1 (Техническое задание).

    Начало — страница, в шапке которой «Приложение № 1 к Договору» и
    «Техническое задание»; конец — следующее приложение договора.
    """
    started = False
    pages: list[int] = []
    for page in contract.pages:
        head = normalize(prepare(page.text[:300]))
        if not started:
            # Начало приложения — только в шапке страницы, а не в ссылке
            # посреди текста договора.
            is_start = (
                re.search(r"^(?:\d{1,3}\s+)?конфиденциально\s+приложение\s*№\s*1\s*к\s*договору", head)
                is not None
                or re.search(r"^приложение\s*№\s*1\s*к\s*договору", head) is not None
            ) and re.search(r"техническ\w*\s+задани", head) is not None
            if is_start:
                started = True
                pages.append(page.number)
            continue
        if re.search(r"приложение\s*№\s*[2-9]\s*к\s*договору", head):
            break
        pages.append(page.number)
    return pages


def tz_sections(contract: Document, max_level: int = 2) -> list[Section]:
    """Пункты Технического задания (по умолчанию до второго уровня)."""
    pages = tz_pages(contract)
    if not pages:
        return []
    sections: list[Section] = []
    seen: set[str] = set()
    for page in contract.pages:
        if page.number not in pages:
            continue
        for line in page.lines:
            text = prepare(line.text).strip()
            match = _SECTION_RE.match(text)
            if not match:
                continue
            number, rest = match.group(1), match.group(2)
            if number.count(".") + 1 > max_level:
                continue
            title = _clean_title(rest)
            if not _good_title(title):
                continue
            key = f"{number}|{normalize(title)[:40]}"
            if key in seen:
                continue
            seen.add(key)
            sections.append(
                Section(
                    number=number,
                    title=title,
                    anchor=Anchor(page.number, (line.x0, line.y0, line.x1, line.y1), line.text),
                )
            )
    return sections


def toc_sections(report: Document) -> list[Section]:
    """Оглавление содержательного отчёта."""
    for page in report.pages[:6]:
        text = normalize(page.text)
        if "содержание" not in text:
            continue
        sections: list[Section] = []
        for line in page.lines:
            match = _SECTION_RE.match(prepare(line.text).strip())
            if not match:
                continue
            title = _clean_title(match.group(2))
            if not re.search(r"[А-Яа-яA-Za-z]{3,}", title):
                continue
            sections.append(
                Section(
                    number=match.group(1),
                    title=title,
                    anchor=Anchor(page.number, (line.x0, line.y0, line.x1, line.y1), line.text),
                )
            )
        if len(sections) >= 3:
            return sections
    return []


def body_headings(report: Document) -> list[Section]:
    """Пункты, встречающиеся как заголовки в основной части отчёта."""
    sections: list[Section] = []
    seen: set[str] = set()
    for page in report.pages:
        for line in page.lines:
            text = prepare(line.text).strip()
            match = _SECTION_RE.match(text)
            if not match:
                continue
            title = _clean_title(match.group(2))
            if not re.search(r"[А-Яа-яA-Za-z]{3,}", title):
                continue
            if len(title) > 120:
                continue
            key = match.group(1)
            if key in seen:
                continue
            seen.add(key)
            sections.append(
                Section(
                    number=key,
                    title=title,
                    anchor=Anchor(page.number, (line.x0, line.y0, line.x1, line.y1), line.text),
                )
            )
    return sections
