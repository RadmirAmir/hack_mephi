FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app/src \
    LANG=C.UTF-8 \
    HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1 \
    REPORTAUDIT_CONTAINER=1

WORKDIR /app
COPY requirements.txt constraints.txt ./
RUN python -m pip install --no-cache-dir --only-binary=:all: -r requirements.txt -c constraints.txt

COPY src/reportaudit ./src/reportaudit
COPY examples ./examples
RUN mkdir -p /app/out /app/data && \
    python -c "from reportaudit.io.pdf import ocr_available; from reportaudit.norm.semantics import _runtime; assert ocr_available() and _runtime()"
ENTRYPOINT ["python", "-m", "reportaudit"]
CMD ["serve"]
