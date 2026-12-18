# Practice Desk backend image: API (default command) and ingestion worker (`python -m app.worker`).
FROM python:3.13-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# OCR engine + shared libraries needed by OpenCV / PyMuPDF. No compilers in the final image.
RUN apt-get update \
 && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng libgl1 libglib2.0-0 \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app ./app
COPY migrations ./migrations
# Demo documents are only needed for `python -m app.seed --with-fixtures`.
COPY tests/fixtures/demo ./tests/fixtures/demo

RUN useradd --system --uid 10001 --home-dir /app --shell /usr/sbin/nologin pd \
 && mkdir -p /app/var/storage \
 && chown -R pd:pd /app/var
USER pd

ENV PD_ENV=production \
    PD_STORAGE_LOCAL_DIR=/app/var/storage

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4).status == 200 else 1)"

# Run migrations once per deploy (e.g. `docker compose run api python -m app.db.migrate`), not on every boot.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*", "--no-server-header"]
