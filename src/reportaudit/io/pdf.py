"""PDF и изображения. Система координат совпадает с видимой страницей."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Callable

import pymupdf as mup

from ..model import Document, Page, Word

TESSDATA = Path(__file__).resolve().parents[1] / "tessdata"
MAX_PIXELS = 14_000_000


def ocr_available() -> bool:
    return all((TESSDATA / f"{lang}.traineddata").is_file() for lang in ("rus", "eng"))


def _words_from_page(page: mup.Page) -> list[Word]:
    matrix = page.rotation_matrix
    return [Word(t.strip(), tuple(mup.Rect(x0, y0, x1, y1) * matrix))
            for x0, y0, x1, y1, t, *_ in page.get_text("words") if t.strip()]


def _ocr(page: mup.Page, cache: Path | None) -> list[Word]:
    if cache and cache.is_file():
        try:
            return [Word(t, tuple(box)) for t, box in json.loads(cache.read_text("utf8"))]
        except (ValueError, TypeError, OSError):
            pass
    # Tesseract должен видеть повёрнутый скан так же, как человек.
    area = max(1, page.rect.get_area())
    dpi = min(300, int(72 * (MAX_PIXELS / area) ** .5))
    if dpi < 25 or max(page.rect.width, page.rect.height) * dpi / 72 > 20000:
        raise ValueError("Слишком крупная страница для распознавания")
    pix = page.get_pixmap(dpi=dpi, alpha=False)
    raw = pix.pdfocr_tobytes(language="rus+eng", tessdata=str(TESSDATA))
    with mup.open("pdf", raw) as temp:
        scan = temp[0]
        matrix = scan.rect.torect(page.rect)
        words = [Word(w.text, tuple(mup.Rect(w.bbox) * matrix)) for w in _words_from_page(scan)]
    if cache:
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            tmp = cache.with_suffix(f".{os.getpid()}.tmp")
            tmp.write_text(json.dumps([(w.text, w.bbox) for w in words], ensure_ascii=False), "utf8")
            tmp.replace(cache)
        except OSError:
            pass
    return words


def load_pdf(path: str, doc_id: str | None = None, allow_ocr: bool = True,
             progress: Callable[[str], None] | None = None, cache_dir: str | None = None) -> Document:
    file = Path(path)
    digest = hashlib.sha256(file.read_bytes()).hexdigest()
    kind = "pdf" if file.suffix.lower() == ".pdf" else "image"
    doc = Document(doc_id or file.stem, str(file), file.name, kind=kind, digest=digest)
    allow_ocr = allow_ocr and os.getenv("REPORTAUDIT_OCR", "1") != "0"
    if cache_dir is None:
        cache_dir = os.getenv("REPORTAUDIT_OCR_CACHE")
    with mup.open(str(file)) as pdf:
        if pdf.needs_pass:
            raise ValueError("Требуется PDF без пароля")
        if len(pdf) > 800:
            raise ValueError("В одном файле допускается до 800 страниц")
        for index, page in enumerate(pdf, 1):
            words = _words_from_page(page)
            images = len(page.get_images()) if pdf.is_pdf else 1
            model = Page(index, page.rect.width, page.rect.height, words, images)
            if pdf.is_pdf:
                matrix = page.rotation_matrix
                model.drawings = [tuple(d["rect"] * matrix) for d in page.get_drawings() if "rect" in d]
            start = " ".join(w.text.lower() for w in words[:30])
            signature = "оператор эдо" in start or "подписан электронной подписью" in start
            if (len(words) < 10 or (signature and len(words) < 60)) and images:
                if allow_ocr and ocr_available():
                    if progress:
                        progress(f"OCR · {file.name} · {index}/{len(pdf)}")
                    cache = (Path(cache_dir) / f"v1-{mup.__version__}-{digest}-{index}.json"
                             if cache_dir else None)
                    try:
                        scanned = _ocr(page, cache)
                        if len(scanned) > len(words):
                            model.words, model.ocr_used = scanned, True
                        elif not words:
                            doc.warnings.append(f"Стр. {index} · текст не распознан")
                    except Exception as err:
                        doc.warnings.append(f"Стр. {index} · сбой OCR ({err})")
                else:
                    doc.warnings.append(f"Стр. {index} · скан без распознавания")
            doc.pages.append(model)
    return doc


def render_page_png(path: str, page_number: int, dpi: int = 150) -> bytes:
    with mup.open(path) as pdf:
        return pdf[page_number - 1].get_pixmap(dpi=dpi).tobytes("png")
