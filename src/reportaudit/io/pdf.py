"""Загрузка PDF: текстовый слой через PyMuPDF, OCR-фолбэк для сканов."""

from __future__ import annotations

import os
import shutil
from typing import Callable

import pymupdf  # noqa: F401  (PyMuPDF)

from ..model import Document, Page, Word


def _words_from_page(page: "pymupdf.Page") -> list[Word]:
    words: list[Word] = []
    for x0, y0, x1, y1, text, _block, _line, _wordno in page.get_text("words"):
        text = text.strip()
        if not text:
            continue
        words.append(Word(text=text, bbox=(float(x0), float(y0), float(x1), float(y1))))
    return words


def ocr_available() -> bool:
    """Проверка наличия tesseract и русского языкового пакета."""
    if shutil.which("tesseract") is None:
        return False
    try:
        import pytesseract  # noqa: F401
    except Exception:
        return False
    return True


def _ocr_words(pix, lang: str = "rus") -> list[Word]:
    import pytesseract
    from PIL import Image
    import io as _io

    img = Image.open(_io.BytesIO(pix.tobytes("png")))
    data = pytesseract.image_to_data(img, lang=lang, output_type=pytesseract.Output.DICT)
    words: list[Word] = []
    scale = 72.0 / pix.xres if getattr(pix, "xres", 0) else 1.0
    n = len(data["text"])
    for i in range(n):
        text = (data["text"][i] or "").strip()
        if not text:
            continue
        try:
            conf = float(data["conf"][i])
        except (TypeError, ValueError):
            conf = -1.0
        if conf < 40:
            continue
        x, y, w, h = data["left"][i], data["top"][i], data["width"][i], data["height"][i]
        words.append(
            Word(
                text=text,
                bbox=(x * scale, y * scale, (x + w) * scale, (y + h) * scale),
            )
        )
    return words


def load_pdf(
    path: str,
    doc_id: str | None = None,
    allow_ocr: bool = True,
    progress: Callable[[str], None] | None = None,
) -> Document:
    """Загрузить PDF в модель документа.

    Страницы без текстового слоя распознаются OCR (если доступен tesseract
    с языком rus), иначе помечаются как нетекстовые.
    """
    pdf = pymupdf.open(path)
    doc_id = doc_id or os.path.splitext(os.path.basename(path))[0]
    doc = Document(doc_id=doc_id, path=path, name=os.path.basename(path), kind="pdf")
    ocr_ok = allow_ocr and ocr_available()

    for index, page in enumerate(pdf, start=1):
        words = _words_from_page(page)
        images = len(page.get_images(full=True))
        drawings: list[tuple[float, float, float, float]] = []
        try:
            for dr in page.get_drawings():
                rect = dr.get("rect")
                if rect is not None:
                    drawings.append((float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1)))
        except Exception:  # pragma: no cover - на экзотических PDF
            drawings = []
        page_model = Page(
            number=index,
            width=float(page.rect.width),
            height=float(page.rect.height),
            words=words,
            image_count=images,
            ocr_used=False,
            drawings=drawings,
        )
        if len(words) < 10 and ocr_ok:
            try:
                pix = page.get_pixmap(dpi=300)
                ocr_words = _ocr_words(pix)
                if len(ocr_words) > len(words):
                    page_model.words = ocr_words
                    page_model.ocr_used = True
                    if progress:
                        progress(f"{doc.name}: стр. {index} распознана OCR ({len(ocr_words)} слов)")
            except Exception as exc:  # pragma: no cover - зависит от окружения
                if progress:
                    progress(f"{doc.name}: стр. {index} OCR не удался: {exc}")
        doc.pages.append(page_model)

    pdf.close()
    return doc


def render_page_png(path: str, page_number: int, dpi: int = 150) -> bytes:
    """Отрисовать страницу в PNG (для подсветки фрагментов в отчёте)."""
    pdf = pymupdf.open(path)
    try:
        page = pdf[page_number - 1]
        return page.get_pixmap(dpi=dpi).tobytes("png")
    finally:
        pdf.close()
