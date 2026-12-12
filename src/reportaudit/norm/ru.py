"""Нормализация русского текста для сравнения.

Внимание: нормализованный вариант используется ТОЛЬКО для сопоставления.
В отчёт всегда попадает исходная цитата — иначе пользователь не найдёт
фрагмент в документе.
"""

from __future__ import annotations

import re
import unicodedata

# Невидимые и типографские пробелы, которые в PDF встречаются повсеместно.
_SPACES = "\u00a0\u202f\u2009\u200a\u2007\u2060\ufeff\u200b"
_SPACES_RE = re.compile(f"[{_SPACES}]")
_QUOTES = str.maketrans({"«": '"', "»": '"', "“": '"', "”": '"', "„": '"', "‟": '"', "’": "'", "‘": "'"})
_DASHES = str.maketrans({"—": "-", "–": "-", "−": "-", "‐": "-", "‑": "-", "‒": "-"})
_WS_RE = re.compile(r"[ \t\u00a0]+")


def prepare(text: str) -> str:
    """Убрать артефакты вёрстки, сохранив длину текста.

    Замены идут «символ в символ», поэтому индексы остаются валидными и
    ссылки на фрагменты не сдвигаются.
    """
    # NFKC превращает «№» в «No» и ломает номера документов: «№ К25-174»
    # становится «No К25-174». Символ временно уводится в область
    # частного использования, которая нормализацию не меняет.
    text = text.replace("№", "\ue000")
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("\ue000", "№")
    text = _SPACES_RE.sub(" ", text)
    text = text.translate(_QUOTES).translate(_DASHES)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return text


def normalize(text: str, *, lowercase: bool = True, fold_yo: bool = True) -> str:
    """Строка для сравнения: без типографики, регистра и различий ё/е."""
    out = prepare(text)
    if fold_yo:
        out = out.replace("ё", "е").replace("Ё", "Е")
    if lowercase:
        out = out.lower()
    out = re.sub(r"\s+", " ", out)
    return out.strip()


_YO_RE = re.compile("[ёЁ]")


def normalize_with_map(text: str) -> tuple[str, list[int]]:
    """Нормализация с картой соответствия индексов исходному тексту.

    Возвращает (нормализованный_текст, map), где map[i] — индекс символа в
    исходном тексте, из которого получен символ i нормализованного.
    """
    prepared = prepare(text)
    folded = _YO_RE.sub(lambda m: "е" if m.group() == "ё" else "Е", prepared)
    lowered = folded.lower()
    out_chars: list[str] = []
    index_map: list[int] = []
    prev_space = True
    for i, ch in enumerate(lowered):
        if ch.isspace():
            if prev_space:
                continue
            out_chars.append(" ")
            index_map.append(i)
            prev_space = True
        else:
            out_chars.append(ch)
            index_map.append(i)
            prev_space = False
    return "".join(out_chars), index_map


# Слова, которые в русских деловых документах пишут по-разному, но означают одно.
SYNONYMS: dict[str, str] = {
    "тз": "техническое задание",
    "техзадание": "техническое задание",
    "тех задание": "техническое задание",
    "пнр": "пусконаладочные работы",
    "пусконаладка": "пусконаладочные работы",
    "чч": "человеко-час",
    "чел.-ч": "человеко-час",
    "чел/ч": "человеко-час",
    "чел.час": "человеко-час",
    "руб": "рубль",
    "р.": "рубль",
    "₽": "рубль",
    "счет": "счёт",
    "смета": "калькуляция",
    "спецификация": "калькуляция",
}

_STOPWORDS = {
    "и", "в", "во", "на", "по", "с", "со", "к", "ко", "о", "об", "от", "до", "за",
    "из", "для", "при", "не", "или", "а", "но", "как", "что", "это", "его", "ее",
    "их", "же", "ли", "бы", "то", "так", "также", "№", "п.", "п", "шт", "услуга",
}


def content_tokens(text: str) -> list[str]:
    """Значимые токены: без стоп-слов, с лемматизацией (если доступна)."""
    norm = normalize(text)
    tokens = re.findall(r"[a-zа-я0-9]+(?:-[a-zа-я0-9]+)*", norm)
    tokens = [t for t in tokens if t not in _STOPWORDS and len(t) > 1]
    return [lemmatize(t) for t in tokens]


_LEMMATIZER = None
_LEMMATIZER_TRIED = False


def _get_lemmatizer():
    global _LEMMATIZER, _LEMMATIZER_TRIED
    if not _LEMMATIZER_TRIED:
        _LEMMATIZER_TRIED = True
        try:
            import pymorphy3

            _LEMMATIZER = pymorphy3.MorphAnalyzer()
        except Exception:
            _LEMMATIZER = None
    return _LEMMATIZER


def lemmatize(token: str) -> str:
    """Лемма слова; при отсутствии pymorphy3 — простая эвристика."""
    morph = _get_lemmatizer()
    if morph is not None and re.fullmatch(r"[а-я-]+", token):
        try:
            return morph.parse(token)[0].normal_form
        except Exception:
            return token
    return token
