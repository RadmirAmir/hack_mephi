"""Загрузка комплекта: обход файлов, определение ролей документов."""

from __future__ import annotations

import os
import re
from typing import Iterator

from ..model import Document, Package
from ..norm.ru import normalize
from .pdf import load_pdf

# Роли документов в комплекте отчётной документации.
ROLES = {
    "contract": ("договор",),
    "content_report": ("содержательный отчет", "содержательный отчёт"),
    "financial_report": ("финансовый отчет", "финансовый отчёт"),
    "act": ("акт_сдачи", "акт сдачи", "акт_", "акт "),
    "invoice": ("счет на оплату", "счёт на оплату"),
    "upd": ("упд", "счет-фактура", "счёт-фактура"),
    "regulation": ("регламент", "методические рекомендации"),
}

REFERENCE_ROLES = {"regulation"}


def role_for_path(path: str) -> str:
    """Роль документа по его расположению и имени файла."""
    name = normalize(os.path.basename(path))
    if "регламент" in name or "методические рекомендации" in name:
        return "regulation"
    if name.startswith("договор") and "содержательный" not in name:
        return "contract"
    if "содержательный" in name:
        return "content_report"
    if "финансовый" in name:
        return "financial_report"
    if "счет на оплату" in name or "счёт на оплату" in name or "начало счета" in name:
        return "invoice"
    if "упд" in name or "счет-фактура" in name or "счёт-фактура" in name:
        return "upd"
    if "акт" in name:
        return "act"
    return "other"


def discover(root: str) -> tuple[list[Package], list[Document]]:
    """Разобрать дерево комплектов.

    Ожидаемая раскладка: ``<корень>/<Договор N>/<Вариант>/файлы`` и файлы
    в корне (договоры, регламент, разметка).

    Возвращает (комплекты, справочные_документы).
    """
    packages: list[Package] = []
    reference: list[Document] = []

    root_files: list[str] = []
    for entry in sorted(os.listdir(root)):
        full = os.path.join(root, entry)
        if os.path.isdir(full):
            packages.extend(_load_package_tree(full))
        elif entry.lower().endswith(".pdf"):
            root_files.append(full)

    for path in root_files:
        role = role_for_path(path)
        doc = _load(path)
        if role == "regulation":
            reference.append(doc)
        elif role == "contract":
            # Договор относится ко всем комплектам своего каталога — храним отдельно.
            reference.append(doc)

    return packages, reference


def _load_package_tree(folder: str) -> list[Package]:
    """Каталог договора со вложенными вариантами комплекта."""
    packages: list[Package] = []
    subdirs = [
        os.path.join(folder, name)
        for name in sorted(os.listdir(folder))
        if os.path.isdir(os.path.join(folder, name))
    ]
    if not subdirs:
        docs = [_load(os.path.join(folder, f)) for f in sorted(os.listdir(folder))
                if f.lower().endswith((".pdf", ".docx", ".xlsx"))]
        if docs:
            packages.append(
                Package(package_id=os.path.basename(folder), root=folder, documents=docs)
            )
        return packages

    contract_path = None
    for name in sorted(os.listdir(folder)):
        candidate = os.path.join(folder, name)
        if os.path.isfile(candidate) and name.lower().endswith(".pdf") and role_for_path(candidate) == "contract":
            contract_path = candidate
            break
    contract = _load(contract_path) if contract_path else None

    for sub in subdirs:
        docs: list[Document] = []
        if contract is not None:
            docs.append(contract)
        for name in sorted(os.listdir(sub)):
            path = os.path.join(sub, name)
            if name.lower().endswith(".pdf"):
                docs.append(_load(path))
        variant = os.path.basename(sub)
        package = Package(
            package_id=f"{os.path.basename(folder)} / {variant}",
            root=folder,
            documents=docs,
            meta={"variant": variant, "contract_dir": folder},
        )
        packages.append(package)
    return packages


def _load(path: str) -> Document:
    doc = load_pdf(path)
    role = role_for_path(path)
    doc.grouped_as = role
    return doc


def document_text(doc: Document, max_pages: int | None = None) -> str:
    pages = doc.pages if max_pages is None else doc.pages[:max_pages]
    return "\n".join(p.text for p in pages)


def iter_pdf_files(root: str) -> Iterator[str]:
    for dirpath, _dirnames, files in os.walk(root):
        for name in sorted(files):
            if name.lower().endswith(".pdf"):
                yield os.path.join(dirpath, name)


def package_key(package: Package) -> str:
    """Короткий идентификатор вида ``Договор 1/Принятый``."""
    return re.sub(r"\s+", " ", package.package_id).strip()
