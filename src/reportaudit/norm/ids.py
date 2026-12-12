"""Идентификаторы документов: номера договоров, заявок, счетов, УПД.

Один и тот же номер встречается в разных начертаниях: ``К25-174``, ``№ К25-174``,
``К 25-174``, ``25-174``. Сравнение идёт по «скелету» (буквы+цифры без
разделителей), но исходное написание сохраняется для объяснения.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .ru import normalize, prepare

ID_CONTEXT_RE = re.compile(
    r"(?P<kind>договор[а-я]*|заявк[а-я]*|счет[а-я]*|счёт[а-я]*|упд|акт[а-я]*|"
    r"счет-оферт[а-я]*|счёт-оферт[а-я]*|контракт[а-я]*)\s*(?:от|№|N)?\s*"
    r"(?P<number>[№N]?\s*[A-Za-zА-Яа-я]{0,6}[\s/\-]?\d[\wА-Яа-я\-/]{2,})",
    re.IGNORECASE,
)
NUMBER_RE = re.compile(r"[№N]?\s*([A-Za-zА-Яа-я]{0,6}[\s/\-]?\d[\wА-Яа-я\-/]{2,})")


@dataclass(frozen=True)
class DocId:
    """Номер документа с указанием типа и исходного написания."""

    kind: str
    raw: str
    skeleton: str
    start: int = 0
    end: int = 0

    def to_dict(self) -> dict:
        return {"kind": self.kind, "raw": self.raw, "skeleton": self.skeleton}


def skeleton(value: str) -> str:
    """Скелет номера: только буквы и цифры, верхний регистр, ё→е."""
    norm = normalize(value, lowercase=False).upper()
    return re.sub(r"[^0-9A-ZА-Я]", "", norm)


def comparable(a: str, b: str) -> bool:
    """Сравнение номеров: равны либо один — суффикс другого без ведущих нулей."""
    sa, sb = skeleton(a), skeleton(b)
    if not sa or not sb:
        return False
    if sa == sb:
        return True
    # «К25-174» и «25-174»: сравниваем хвост после общих разделителей.
    if sa.endswith(sb) or sb.endswith(sa):
        shorter, longer = (sa, sb) if len(sa) < len(sb) else (sb, sa)
        return len(shorter) >= 5 and longer.endswith(shorter)
    return False


def extract_ids(text: str) -> list[DocId]:
    """Найти номера документов с контекстом («Заявка № 5», «Счет-оферта № БПСС-004377»)."""
    prepared = prepare(text)
    out: list[DocId] = []
    for match in ID_CONTEXT_RE.finditer(prepared):
        kind = normalize(match.group("kind"))
        raw = match.group("number").strip()
        sk = skeleton(raw)
        if len(sk) < 3:
            continue
        out.append(DocId(kind=kind, raw=raw, skeleton=sk, start=match.start(), end=match.end()))
    return out


def ids_of_kind(text: str, *kinds: str) -> list[DocId]:
    wanted = {normalize(k) for k in kinds}
    return [i for i in extract_ids(text) if any(i.kind.startswith(k) for k in wanted)]


def find_contract_number(text: str) -> str | None:
    """Номер договора из шапки/титула документа."""
    prepared = prepare(text)
    match = re.search(
        r"договор[а-я]*\s*(?:от\s*[^,\n]{0,30}?\s*)?(?:№|N)\s*([A-Za-zА-Яа-я0-9][\wА-Яа-я\-/]{2,})",
        prepared,
        re.IGNORECASE,
    )
    if match:
        return match.group(1).strip()
    return None
