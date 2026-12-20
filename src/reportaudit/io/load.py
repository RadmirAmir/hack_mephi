"""Единая загрузка одного файла, комплекта или каталога с вариантами."""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Callable, Iterator

from ..model import Document, Package, stable_id
from ..norm.ru import normalize
from .office import load_office
from .pdf import load_pdf

IMAGES = {".jpg", ".jpeg", ".png", ".tif", ".tiff"}
SUPPORTED = IMAGES | {".pdf", ".xlsx", ".docx", ".csv", ".tsv", ".txt", ".md"}
REFERENCE_ROLES = {"regulation", "reference"}
ROLES = {
    "regulation": r"регламент подготовки|методические рекомендации|^регламент\b",
    "reference": r"^комментарии по договорам|^потребности к инструментам|^разметка\b",
    "content_report": r"содержательн\w* отчет|отчет о (?:выполнении|выполненных|проделанных)|итоговый отчет",
    "financial_report": r"финансов\w* отчет",
    "upd": r"\bупд\b|счет[ -]фактура|универсальный передаточный",
    "invoice": r"счет на оплату|^счет\b|начало счета",
    "act": r"^акт\b|\bакт сдачи",
    "contract": r"^договор\b|^контракт\b",
    "specification": r"техническ\w* задани|техзадани|постановк|^тз\b|^требования\b",
    "application": r"^заявк[аи]\b|^запрос на|^заказ на",
    "calculation": r"калькуляц|смета|стоимость работ|расчет стоимости|расценки|бюджет",
    "expenses": r"реестр расходов|расход[ыаов]*\b|затраты|авансовый отчет",
    "receipt": r"\bчеки?\b|\bчек\b|квитанци|выписка|подтверждени",
    "content": r"\bотчет\b|выполненные работы|результаты|^факт\b",
}


def role_for_path(path: str) -> str:
    name = normalize(Path(path).stem.replace("_", " "))
    for role, pattern in ROLES.items():
        if re.search(pattern, name):
            return role
    return "receipt" if Path(path).suffix.lower() in IMAGES else "other"


def _classify(doc: Document) -> str:
    role = role_for_path(doc.name)
    if role != "other":
        return role
    head = normalize(doc.pages[0].text if doc.pages else " ".join(r.text for r in doc.records[:5]))
    header = re.sub(r"^(?:\d+\s+)?(?:конфиденциально\s+)?", "", head)
    for role, pattern in ROLES.items():
        if role not in REFERENCE_ROLES and re.search(pattern, header[:350]):
            return role
    if re.search(r"\bрезультат\w*|выполнено|фактически", header):
        return "content"
    if re.search(r"ставка|стоимость часа|чел[. /-]*час", header):
        return "calculation"
    return "other"


def _load(path: str, *, allow_ocr=True, cache_dir=None, progress=None) -> Document:
    file = Path(path)
    if progress:
        progress(f"Чтение · {file.name}")
    if file.suffix.lower() in IMAGES | {".pdf"}:
        doc = load_pdf(str(file), allow_ocr=allow_ocr, cache_dir=cache_dir, progress=progress)
    else:
        doc = load_office(file)
    doc.grouped_as = _classify(doc)
    return doc


def discover(root: str, *, allow_ocr: bool = True, cache_dir: str | None = None,
             progress: Callable[[str], None] | None = None,
             name_filter: str | None = None) -> tuple[list[Package], list[Document]]:
    """Общие документы наследуются подкаталогами. Каталоги вложений остаются в комплекте."""
    base = Path(root)
    if not base.exists():
        raise FileNotFoundError(f"Путь не найден · {root}")
    packages, refs, loaded = [], [], {}

    def read(item: Path):
        if item not in loaded:
            try:
                loaded[item] = _load(str(item), allow_ocr=allow_ocr, cache_dir=cache_dir, progress=progress)
            except Exception as exc:
                loaded[item] = Document(item.stem, str(item), item.name, kind="unreadable",
                                        grouped_as="other", warnings=[f"Не удалось прочитать файл ({exc})"])
        return loaded[item]

    def walk(folder: Path, inherited: list[Path]):
        files, children = [], []
        for p in sorted(folder.iterdir(), key=lambda x: x.name.casefold()):
            if p.is_symlink() or p.name.startswith((".", "~$")):
                continue
            if p.is_dir():
                if re.search("вложени|скрин|чеки|подтверждени|приложени|фото|изображени", normalize(p.name)):
                    files.extend(q for q in sorted(p.rglob("*")) if q.is_file() and not q.is_symlink()
                                 and q.suffix.lower() in SUPPORTED and q.resolve().is_relative_to(folder.resolve()))
                else:
                    children.append(p)
            elif p.suffix.lower() in SUPPORTED:
                role = role_for_path(p.name)
                if role in REFERENCE_ROLES:
                    # Эталонные ответы и списки пожеланий не попадают в аудит.
                    if role == "regulation":
                        refs.append(read(p))
                else:
                    files.append(p)
        if files and (not children or any(role_for_path(p.name) not in
                      {"contract", "specification", "calculation", "application"} for p in files)):
            yield folder, inherited + files
            files = []
        for sub in children:
            yield from walk(sub, inherited + files)

    groups = walk(base, []) if base.is_dir() else [(base.parent, [base])]
    for folder, paths in groups:
        if base.is_file():
            name = base.stem
        elif folder == base:
            name = base.resolve().name
        else:
            parts = list(folder.relative_to(base).parts)
            if len(parts) == 1 and any(p.parent == base for p in paths):
                parts.insert(0, base.resolve().name)
            name = " / ".join(parts)
        if name_filter and name_filter.casefold() not in name.casefold():
            continue
        docs = [read(p) for p in paths]
        ids = set()
        for doc in docs:
            if doc.doc_id in ids:
                doc.doc_id += "-" + stable_id(str(doc.path))
            ids.add(doc.doc_id)
        packages.append(Package(name, str(folder), docs,
                                {"variant": folder.name, "contract_dir": str(folder.parent)}))
    return packages, refs


def _load_package_tree(folder: str) -> list[Package]:
    return discover(folder)[0]


def document_text(doc: Document, max_pages: int | None = None) -> str:
    return "\n".join(p.text for p in doc.pages[:max_pages]) if doc.pages else doc.text


def iter_pdf_files(root: str) -> Iterator[str]:
    for dirpath, _, files in os.walk(root):
        for name in sorted(files):
            if name.lower().endswith(".pdf"):
                yield os.path.join(dirpath, name)


def package_key(package: Package) -> str:
    return re.sub(r"\s+", " ", package.package_id).strip()
