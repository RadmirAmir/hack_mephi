"""Локальная визуально-языковая модель (VLM) для чтения изображений.

Часть замечаний в комплекте относится не к тексту, а к картинкам: на
скриншотах и фотоматериалах видны даты, периоды и суммы, которых нет в
текстовом слое PDF. Такие страницы читает локальная VLM (по умолчанию
Qwen2.5-VL-3B): модель не считает и не делает выводов, она только
возвращает то, что видит, а решение принимает детерминированная проверка.

Модель опциональна: если torch/transformers недоступны или веса не найдены,
``LocalVLM.available`` равен False, и все зависящие от неё проверки
помечаются как «проверить невозможно».
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field

DEFAULT_MODEL_DIR = os.environ.get(
    "REPORTAUDIT_VLM_MODEL", os.path.join(os.getcwd(), "models", "Qwen2.5-VL-3B")
)

PROMPT = (
    "Ты помогаешь аудитору проверять отчётную документацию.\n"
    "На изображении — страница документа или скриншот интерфейса.\n"
    "Извлеки только то, что реально видно на изображении:\n"
    "1) даты в формате ДД.ММ.ГГГГ;\n"
    "2) названия месяцев с годом (например «октябрь 2025»);\n"
    "3) денежные суммы в рублях;\n"
    "4) время в формате ЧЧ:ММ ровно так, как оно напечатано.\n"
    "Ничего не придумывай. Если значения нет — не добавляй его.\n"
    "Ответ строго в формате JSON без пояснений:\n"
    '{"dates": [], "months": [], "amounts": [], "times": []}'
)

_DATE_RE = re.compile(r"\b(\d{1,2})[.\-/](\d{1,2})[.\-/](\d{2,4})\b")
_MONTH_RE = re.compile(
    r"(январ[ья]|феврал[ья]|март[а]?|апрел[ья]|ма[йя]|июн[ья]|июл[ья]|август[а]?|"
    r"сентябр[ья]|октябр[ья]|ноябр[ья]|декабр[ья])\s*(\d{4})?",
    re.IGNORECASE,
)
_AMOUNT_RE = re.compile(r"\b\d{1,3}(?:[ \u00a0]\d{3})+(?:[.,]\d{2})?\b|\b\d+[.,]\d{2}\b")


@dataclass
class VisionFacts:
    """Что модель увидела на странице."""

    dates: list[str] = field(default_factory=list)
    months: list[str] = field(default_factory=list)
    amounts: list[str] = field(default_factory=list)
    raw: str = ""
    seconds: float = 0.0
    ok: bool = False

    def to_dict(self) -> dict:
        return {
            "dates": self.dates,
            "months": self.months,
            "amounts": self.amounts,
            "seconds": round(self.seconds, 1),
        }


def _extract_json(text: str) -> dict | None:
    """Достать JSON из ответа модели, даже если он обёрнут в текст."""
    start = text.find("{")
    while start != -1:
        depth = 0
        for index in range(start, len(text)):
            char = text[index]
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(text[start:index + 1])
                    except json.JSONDecodeError:
                        break
        start = text.find("{", start + 1)
    return None


def _fallback_parse(text: str) -> VisionFacts:
    facts = VisionFacts(raw=text)
    facts.dates = [".".join(m.group(1, 2, 3)) for m in _DATE_RE.finditer(text)][:40]
    facts.months = [
        f"{m.group(1).lower()} {m.group(2)}".strip() for m in _MONTH_RE.finditer(text)
    ][:40]
    facts.amounts = _AMOUNT_RE.findall(text)[:40]
    return facts


class LocalVLM:
    """Обёртка над локальной моделью Qwen2.5-VL."""

    def __init__(self, model_dir: str | None = None, max_side: int = 1400, max_new_tokens: int = 220):
        self.model_dir = model_dir or DEFAULT_MODEL_DIR
        self.max_side = max_side
        self.max_new_tokens = max_new_tokens
        self._model = None
        self._processor = None
        self._torch = None
        self.error = ""
        self.load_seconds = 0.0

    @property
    def available(self) -> bool:
        return os.path.isdir(self.model_dir) and os.path.exists(
            os.path.join(self.model_dir, "config.json")
        )

    def load(self) -> bool:
        """Загрузить модель. Возвращает False, если это невозможно."""
        if self._model is not None:
            return True
        if not self.available:
            self.error = f"веса модели не найдены: {self.model_dir}"
            return False
        started = time.time()
        try:
            import torch
            from transformers import AutoProcessor, Qwen2_5_VLForConditionalGeneration

            self._torch = torch
            self._processor = AutoProcessor.from_pretrained(
                self.model_dir, local_files_only=True, min_pixels=256 * 28 * 28, max_pixels=self.max_side * self.max_side
            )
            self._model = Qwen2_5_VLForConditionalGeneration.from_pretrained(
                self.model_dir, local_files_only=True, dtype=torch.float32, low_cpu_mem_usage=True
            )
            self._model.eval()
            self.load_seconds = time.time() - started
            return True
        except Exception as exc:  # pragma: no cover - зависит от окружения
            self.error = f"{type(exc).__name__}: {exc}"
            self._model = None
            return False

    def read_image(self, image_bytes: bytes) -> VisionFacts:
        """Прочитать одну страницу (PNG/JPEG) и вернуть даты, месяцы и суммы."""
        if not self.load():
            return VisionFacts(ok=False, raw=self.error)
        import io

        from PIL import Image

        started = time.time()
        try:
            image = Image.open(io.BytesIO(image_bytes)).convert("RGB")
            if max(image.size) > self.max_side:
                ratio = self.max_side / max(image.size)
                image = image.resize((int(image.width * ratio), int(image.height * ratio)))

            messages = [
                {
                    "role": "user",
                    "content": [
                        {"type": "image", "image": image},
                        {"type": "text", "text": PROMPT},
                    ],
                }
            ]
            text_prompt = self._processor.apply_chat_template(
                messages, tokenize=False, add_generation_prompt=True
            )
            inputs = self._processor(text=[text_prompt], images=[image], return_tensors="pt")
            with self._torch.no_grad():
                generated = self._model.generate(
                    **inputs, max_new_tokens=self.max_new_tokens, do_sample=False
                )
            trimmed = generated[:, inputs["input_ids"].shape[1]:]
            answer = self._processor.batch_decode(
                trimmed, skip_special_tokens=True, clean_up_tokenization_spaces=False
            )[0]
            facts = self._facts_from_answer(answer)
            facts.seconds = time.time() - started
            return facts
        except Exception as exc:  # pragma: no cover
            return VisionFacts(ok=False, raw=f"{type(exc).__name__}: {exc}")

    def _facts_from_answer(self, answer: str) -> VisionFacts:
        data = _extract_json(answer)
        if not data:
            facts = _fallback_parse(answer)
            facts.ok = bool(facts.dates or facts.months or facts.amounts)
            return facts
        facts = VisionFacts(raw=answer, ok=True)
        facts.dates = [str(x) for x in data.get("dates", [])][:40]
        facts.months = [str(x) for x in data.get("months", [])][:40]
        facts.amounts = [str(x) for x in data.get("amounts", [])][:40]
        return facts

    def close(self) -> None:
        self._model = None
        self._processor = None
