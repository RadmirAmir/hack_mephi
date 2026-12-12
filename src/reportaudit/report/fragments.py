"""Рендер фрагментов исходных документов для отчёта.

Замечание должно быть проверяемым: пользователь видит не только цитату, но и
сам участок страницы с подсветкой. Фрагмент вырезается с запасом контекста,
чтобы было понятно, в какой строке и каком столбце находится значение.
"""

from __future__ import annotations

import base64
import io
from dataclasses import dataclass

import pymupdf  # noqa: F401  (PyMuPDF)
from PIL import Image, ImageDraw

# Подсветка: жёлтая заливка с оранжевой рамкой — заметно на любом фоне.
FILL = (255, 214, 0, 84)
OUTLINE = (230, 120, 0, 255)

PAD_X = 36.0
PAD_Y = 22.0
DPR = 150.0 / 72.0


@dataclass
class Fragment:
    """Готовое изображение фрагмента и его размеры в пикселях."""

    data_uri: str
    width: int
    height: int


class FragmentRenderer:
    """Кэширующий рендерер вырезок страниц."""

    def __init__(self, dpi: int = 150, max_width: int = 980, max_bytes: int = 260_000):
        self.scale = dpi / 72.0
        self.max_width = max_width
        self.max_bytes = max_bytes
        self._docs: dict[str, object] = {}
        self._cache: dict[tuple, Fragment | None] = {}
        self.failures: list[str] = []

    def close(self) -> None:
        for doc in self._docs.values():
            try:
                doc.close()  # type: ignore[attr-defined]
            except Exception:
                pass
        self._docs.clear()
        self._cache.clear()

    def __enter__(self) -> "FragmentRenderer":
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    def _document(self, path: str):
        if path not in self._docs:
            try:
                self._docs[path] = pymupdf.open(path)
            except Exception as exc:  # pragma: no cover - зависит от файла
                self.failures.append(f"{path}: {exc}")
                self._docs[path] = None
        return self._docs[path]

    def render(
        self,
        path: str,
        page: int,
        bbox: tuple[float, float, float, float] | None,
    ) -> Fragment | None:
        """Вырезать участок страницы с подсветкой области bbox."""
        key = (path, page, tuple(round(v, 1) for v in bbox) if bbox else None)
        if key in self._cache:
            return self._cache[key]

        document = self._document(path)
        if document is None:
            self._cache[key] = None
            return None

        try:
            page_obj = document[page - 1]  # type: ignore[index]
        except Exception:
            self._cache[key] = None
            return None

        rect = page_obj.rect
        if bbox:
            x0, y0, x1, y1 = bbox
            clip = pymupdf.Rect(
                max(rect.x0, x0 - PAD_X),
                max(rect.y0, y0 - PAD_Y),
                min(rect.x1, x1 + PAD_X),
                min(rect.y1, y1 + PAD_Y),
            )
        else:
            clip = rect

        if clip.width < 1 or clip.height < 1:
            clip = rect

        try:
            pixmap = page_obj.get_pixmap(dpi=int(self.scale * 72), clip=clip)
            image = Image.open(io.BytesIO(pixmap.tobytes("png"))).convert("RGB")
        except Exception as exc:  # pragma: no cover
            self.failures.append(f"{path}#{page}: {exc}")
            self._cache[key] = None
            return None

        if bbox:
            left = (bbox[0] - clip.x0) * self.scale
            top = (bbox[1] - clip.y0) * self.scale
            right = (bbox[2] - clip.x0) * self.scale
            bottom = (bbox[3] - clip.y0) * self.scale
            overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
            draw = ImageDraw.Draw(overlay)
            box = [max(0, left), max(0, top), min(image.width, right), min(image.height, bottom)]
            if box[2] > box[0] and box[3] > box[1]:
                draw.rectangle(box, fill=FILL, outline=OUTLINE, width=2)
                image = Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB")

        if image.width > self.max_width:
            ratio = self.max_width / image.width
            image = image.resize((self.max_width, max(1, int(image.height * ratio))))

        data_uri = _encode(image, self.max_bytes)
        fragment = Fragment(data_uri=data_uri, width=image.width, height=image.height)
        self._cache[key] = fragment
        return fragment


def _encode(image: Image.Image, max_bytes: int) -> str:
    """PNG для текстовых фрагментов, JPEG — если PNG слишком тяжёлый."""
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    if buffer.tell() <= max_bytes:
        return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")

    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=85, optimize=True)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
