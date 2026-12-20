"""Сопоставление реестра расходов с локальными подтверждениями и поиск повторов."""
from __future__ import annotations

import hashlib
import io
import re
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from ..findings import CheckResult, Evidence, Finding, money
from ..model import Document
from ..norm.money import parse_money_with_units
from ..norm.ru import normalize
from .evidence import lines_at
from .illustrations import _finish

TOTAL = re.compile(
    r"(?:^|\b)(итого(?: к оплате)?|к оплате|всего к оплате|сумма(?: перевода| операции| платежа)?)"
    r"\s*[:=|]?\s*(?:руб\.?|₽)?\s*(\d+(?:[ \u00a0]\d{3})*(?:[.,]\d\d)?)(?![\d.,])", re.I)


def receipt_amount(doc):
    candidates = []
    for page in doc.pages:
        for line in page.lines:
            for match in TOTAL.finditer(normalize(line.text)):
                candidates.append((match[1], parse_money_with_units(match[2]),
                                   lines_at(doc, page.number, [line], "Итог в подтверждении")))
    for record in doc.records:
        for match in TOTAL.finditer(normalize(record.text)):
            candidates.append((match[1], parse_money_with_units(match[2]),
                               Evidence(doc.doc_id, doc.name, doc.grouped_as, 0, record.text, None,
                                        "Итог в подтверждении", record.address)))
    totals = [a for a in candidates if "итог" in a[0] or "оплате" in a[0]] or candidates
    if len({amount for _, amount, _ in totals}) == 1:
        return totals[-1][1:]
    return None, None


@dataclass
class Signature:
    digest: str
    thumb: np.ndarray
    source: Evidence
    amount: Decimal | None


def _signature(raw, source, amount=None):
    with Image.open(io.BytesIO(raw)) as img:
        if img.width * img.height > 40_000_000 or min(img.size) < 72:
            return None
        grey = ImageOps.exif_transpose(img).convert("L")
        thumb = np.asarray(grey.resize((64, 64), Image.Resampling.LANCZOS), dtype=np.float32)
        if thumb.std() < 9:
            return None
        return Signature(hashlib.sha256(raw).hexdigest(), (thumb - thumb.mean()) / thumb.std(), source, amount)


def check_images(ctx):
    check = CheckResult("E01_IMAGES", "Повторные и визуально близкие изображения")
    signatures = []
    for doc in ctx.package.documents:
        if doc.kind == "image":
            entries = [(Path(doc.path).read_bytes(), "Изображение", 1)]
        else:
            entries = [(raw, f"Встроенное изображение {i}", 0) for i, raw in enumerate(doc.images, 1)]
        for raw, caption, page in entries:
            if len(signatures) >= 200:
                ctx.warnings.append("Для сравнения изображений использованы первые 200 вложений")
                break
            proof = Evidence(doc.doc_id, doc.name, doc.grouped_as, page,
                             caption, None, "Подтверждающий материал", "Стр. 1" if page else caption)
            try:
                signature = _signature(raw, proof, receipt_amount(doc)[0] if page else None)
            except (OSError, ValueError, Image.DecompressionBombError):
                ctx.warnings.append(f"{doc.name} · не удалось сравнить изображение")
                continue
            if not signature:
                continue
            for prev in signatures:
                same = signature.digest == prev.digest
                if not same and None not in (prev.amount, signature.amount) and prev.amount != signature.amount:
                    continue
                similarity = min(1., float(np.mean(prev.thumb * signature.thumb)))
                if same or similarity >= .992:
                    check.findings.append(Finding(
                        check.check_id, "duplicate",
                        "Повторяется одно изображение" if same else "Изображения визуально похожи",
                        ("Совпали контрольные суммы файлов." if same else
                         f"Сходство миниатюр по яркости {similarity:.1%}. Возможны изменение размера или сжатие.")
                        + " Проверьте, относятся ли они к разным операциям. У чеков возможен общий шаблон.",
                        "medium", 1. if same else .74, [prev.source, proof],
                        values={"identical": same, "similarity": round(similarity, 4)}))
                    break
            signatures.append(signature)
    return _finish(check, len(signatures) > 1, "Меньше двух пригодных изображений")


def check_expenses(ctx):
    result = CheckResult("E02_RECEIPTS", "Суммы, отсутствие и повторное использование подтверждений")
    rows = [r for r in ctx.tasks.rows if r.role == "expenses"]
    if not rows:
        return _finish(result, False, "Нет строк реестра расходов")
    docs, references, digests = defaultdict(list), defaultdict(list), defaultdict(list)
    for doc in ctx.package.documents:
        if doc.grouped_as in ("receipt", "invoice", "other") and doc.kind != "unreadable":
            docs[normalize(doc.name)].append(doc)
            docs[normalize(Path(doc.name).stem)].append(doc)
    for row in rows:
        name = normalize(row.receipt)
        if not name:
            if not re.search(r"чек|квитанц|подтвержд|файл", normalize(
                    next((d.text[:600] for d in ctx.package.documents if d.doc_id == row.source.doc_id), ""))):
                ctx.warnings.append("В реестре расходов не найдена колонка с именем подтверждения")
                continue
        match = docs.get(name, [])
        if len(match) != 1:
            reason = "не указан" if not name else "не найден" if not match else "неоднозначен"
            result.findings.append(Finding(
                result.check_id, "unconfirmed", f"Нужно подтверждение · {row.label}",
                f"Файл {row.receipt or 'для этой строки'} {reason}. Расход на {money(row.amount)} "
                "требует проверки.", "high", .9, [row.source], values={"file": row.receipt}))
            continue
        doc = match[0]
        references[doc.doc_id].append(row)
        if doc.digest:
            digests[doc.digest].append(row)
        amount, source = receipt_amount(doc)
        if amount is None:
            ctx.warnings.append(f"{doc.name} · однозначный итог чека не распознан")
        elif row.amount is not None and abs(amount-row.amount) >= Decimal(".01"):
            result.findings.append(Finding(
                result.check_id, "amount_mismatch", f"Сумма чека отличается · {row.label}",
                f"В таблице {money(row.amount)}, в приложении «{doc.name}» {money(amount)}. "
                f"Разница {money(abs(amount-row.amount))}.", "high", .87 if doc.kind == "image" else .97,
                [row.source, source], values={"expected": str(row.amount), "actual": str(amount)}))
    for group in digests.values():
        if len(group) > 1:
            result.findings.append(Finding(result.check_id, "duplicate", "Одно подтверждение у нескольких расходов",
                   f"У {len(group)} строк совпадает содержимое приложенного документа. "
                   "Проверьте, разделён ли один платёж между статьями обоснованно.", "high", .94,
                   [r.source for r in group], values={"count": len(group)}))
    return _finish(result, len(references), "Нет ссылок на доступные подтверждения")


def expense_checks(ctx):
    checks = []
    if any(row.role == "expenses" for row in ctx.tasks.rows):
        checks.append(check_expenses(ctx))
    if any(doc.kind == "image" or doc.images for doc in ctx.package.documents):
        checks.append(check_images(ctx))
    return checks
