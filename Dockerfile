FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app/src \
    LANG=C.UTF-8

# tesseract с русским языком нужен только для сканированных страниц;
# без него основной сценарий продолжает работать, а такие проверки
# помечаются как «невозможно проверить».
RUN apt-get update && apt-get install -y --no-install-recommends \
        tesseract-ocr tesseract-ocr-rus \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir pymupdf python-docx openpyxl pymorphy3 pymorphy3-dicts-ru pytesseract Pillow

COPY src ./src
COPY docs ./docs
COPY README.md ./
COPY docker-entrypoint.sh ./
RUN chmod +x docker-entrypoint.sh

RUN mkdir -p /app/out /app/data

ENTRYPOINT ["./docker-entrypoint.sh"]
CMD ["analyze", "data/raw", "--out", "out"]
