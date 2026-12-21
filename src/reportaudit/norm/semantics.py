"""Сопоставление коротких русских формулировок. Только локальные файлы."""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

import numpy as np

from .ru import normalize

MODEL = Path(__file__).resolve().parents[1] / "encoder"
_STOP = set("для от за под или при без на что по до как и из к не во в со с из это был быть было были должен нужно необходимо выполнено выполнить работу работ работы работа услуга услуги оказание".split())
_CONCEPTS = {
    "экспорт": "выгруз экспорт скачив выгруж скачат",
    "импорт": "загруз импорт загруж",
    "удаление": "удал убра исключ",
    "создание": "созда добави добавл разработ внедр реализа реализов подготов сформир",
    "изменение": "дорабо модифиц обнов измен модерниз",
    "проверка": "проверк проверит проверен тестир испыт",
    "исправление": "исправ устран почин",
    "ошибка": "ошибк сбо дефект баг неисправ",
    "пароль": "парол",
    "вход": "авторизац аутентифик вход логин",
    "регистрация": "регистрац зарегистри",
    "клиент": "клиент заказчик",
    "пользователь": "пользовател юзер",
    "уведомление": "уведом оповещ извещ",
    "отправка": "отправ рассыл посыл",
    "показ": "отображ показ вывод выводит",
    "поиск": "поиск находи найти",
    "фильтр": "фильтр отбор",
    "телефон": "телефон",
    "дата": "дата дату датой даты дате",
    "фамилия": "фамили",
    "установка": "установ инсталл",
    "восстановление": "восстанов сброс",
    "включение": "включ активир",
    "отключение": "отключ деактивир",
    "почта": "почт email мейл",
    "заказ": "заказ",
    "техподдержка": "поддержк сопровождени",
}
_CONFLICTS = (
    {"экспорт", "импорт"}, {"создание", "удаление"}, {"включ", "отключ"},
    {"разреш", "запрет"}, {"откры", "закры"}, {"вход", "выход"},
    {"покупк", "продаж"}, {"получ", "отправка"},
    {"проверка", "создание"}, {"мобильн", "веб"}, {"установка", "удаление"},
)


@lru_cache(maxsize=8192)
def _term(word: str) -> str:
    for canonical, roots in _CONCEPTS.items():
        if word.startswith(tuple(roots.split())):
            return canonical
    if len(word) <= 4:
        return word
    return re.sub(r"(?:иями|ями|ами|ого|его|ому|ему|ыми|ими|ить|ать|ены|ено|ый|ой|ий|ая|ие|ом|ые|ов|ев|ую|ам|ах|ия|ию|ей|ы|у|а|е|и|я|ь)$", "", word)


def terms(text: str) -> set[str]:
    text = re.sub(r"\be[- ]?mail\b|электронн\w* почт\w*", "email", normalize(text))
    text = re.sub(r"\bлк\b|личн\w* кабинет\w*", "личныйкабинет", text)
    text = re.sub(r"восстанов\w+ доступ\w*|сброс\w* (?:забыт\w* )?парол\w*", "восстановление пароля", text)
    return {_term(t) for t in re.findall(r"[a-zа-я0-9]+", text) if t not in _STOP and len(t) > 1}


def incompatible(a: str, b: str) -> bool:
    x, y = terms(a), terms(b)
    for opposites in _CONFLICTS:
        left = {o for o in opposites if any(t.startswith(o) for t in x)}
        right = {o for o in opposites if any(t.startswith(o) for t in y)}
        if left and right and left.isdisjoint(right):
            return True
    if "поиск" in x and "поиск" in y or "фильтр" in x and "фильтр" in y:
        fields = {"телефон", "почта", "номер", "фамилия", "дата", "сумм", "статус", "адрес", "инн", "снилс"}
        if x & fields and y & fields and (x & fields).isdisjoint(y & fields):
            return True
    if any(t.startswith("резервн") for t in x & y) and "восстановление" in x ^ y:
        return True
    for pattern in (r"\b(?:pdf|csv|xml|xlsx|json|docx|html|xls)\b", r"\b\d+\b"):
        l = set(re.findall(pattern, normalize(a)))
        r = set(re.findall(pattern, normalize(b)))
        if l and r and l.isdisjoint(r):
            return True
    return False


def negated(text: str) -> bool:
    return bool(re.search(r"\b(?:не\s+(?:был[аои]?\s+)?(?:реализ|выполн|сделан|добав|разраб|внедр|провер|поддерж|предостав|готов|работает|заверш|создан|настро|успел|вош|будет|отправ|выгруж|пройден|запущ|установ|отображ)|отсутству|отложен|отменен|не\s+начат|в процессе|в планах|не готов)", normalize(text)))


@lru_cache(maxsize=1)
def _runtime():
    if not (MODEL / "rubert.onnx").is_file():
        return None
    try:
        import onnxruntime as ort
        from tokenizers import Tokenizer
    except ImportError:
        return None
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    session = ort.InferenceSession(str(MODEL / "rubert.onnx"), sess_options=options,
                                   providers=["CPUExecutionProvider"])
    tokenizer = Tokenizer.from_file(str(MODEL / "tokenizer.json"))
    tokenizer.enable_truncation(max_length=128)
    tokenizer.enable_padding()
    return tokenizer, session


class Similarity:
    """Векторы хранятся лишь в рамках текущего комплекта."""
    def __init__(self, labels: list[str], *, use_model: bool = True):
        self.vectors: dict[str, np.ndarray] = {}
        self.mode = "Лексика и словарь"
        labels = sorted({label for label in labels if label}, key=lambda s: (len(s), s))
        if not use_model or not labels or not (runtime := _runtime()):
            return
        self.mode = "RuBERT-tiny2 + словарь"
        tok, session = runtime
        for i in range(0, len(labels), 32):
            batch = labels[i:i+32]
            encoded = tok.encode_batch([s[:1000] for s in batch])
            data = {"ids": np.array([t.ids for t in encoded], dtype=np.int64),
                    "mask": np.array([t.attention_mask for t in encoded], dtype=np.int64)}
            features = session.run(None, data)[0]
            self.vectors.update(zip(batch, features))

    def explain(self, a: str, b: str) -> dict:
        """Компоненты решения для уже выбранной пары в HTML и JSON."""
        lexical, cosine, conflict = self._features(a, b)
        return {"lexical": round(lexical, 3), "cosine": round(cosine, 3) if cosine is not None else None,
                "conflict": conflict}

    def _features(self, a: str, b: str):
        if not a or not b:
            return 0., None, False
        if normalize(a) == normalize(b):
            return 1., None, False
        t, u = terms(a), terms(b)
        lexical = 2 * len(t & u) / max(1, len(t) + len(u))
        cosine = None
        if a in self.vectors and b in self.vectors:
            cosine = float(self.vectors[a] @ self.vectors[b])
        return lexical, cosine, incompatible(a, b)

    def score(self, a: str, b: str) -> float:
        lexical, cosine, conflict = self._features(a, b)
        if cosine is not None:
            lexical = max(lexical, .8 * cosine + .2 * lexical)
        if conflict:
            lexical *= .25
        return min(1., max(0., lexical))


def assign(weights: list[list[float]], threshold: float) -> list[tuple[int, int]]:
    """Максимальная по сумме взаимно однозначная привязка с правом пропуска."""
    if not weights or not weights[0]:
        return []
    from scipy.optimize import linear_sum_assignment
    scores = np.array(weights)
    rows, cols = linear_sum_assignment(np.where(scores >= threshold, scores, 0.), maximize=True)
    return [(int(i), int(j)) for i, j in zip(rows, cols) if scores[i, j] >= threshold]
