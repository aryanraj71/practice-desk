# syntax=docker/dockerfile:1.7
# Single-image deployment: Next.js (standalone) + FastAPI API + background worker.
# Only the Next.js port is exposed; the API listens on 127.0.0.1 and is reached through
# the same-origin /api rewrite, so the browser never talks to the API host directly.

# ---------- 1. frontend build ----------
FROM node:22-bookworm-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json* ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
ENV NEXT_TELEMETRY_DISABLED=1 BACKEND_URL=http://127.0.0.1:8000
RUN mkdir -p public && npm run build

# ---------- 2. runtime ----------
FROM python:3.13-slim-bookworm AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    NEXT_TELEMETRY_DISABLED=1 NODE_ENV=production OMP_THREAD_LIMIT=1 OPENBLAS_NUM_THREADS=1
RUN apt-get update && apt-get install -y --no-install-recommends \
        tesseract-ocr tesseract-ocr-eng libgl1 libglib2.0-0 libstdc++6 tini ca-certificates \
    && rm -rf /var/lib/apt/lists/*
# Node runtime for the Next.js standalone server
COPY --from=web /usr/local/bin/node /usr/local/bin/node

RUN useradd --create-home --uid 1000 app
WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install -r backend/requirements.txt
COPY backend/ backend/
COPY --from=web /web/.next/standalone web/
COPY --from=web /web/.next/static web/.next/static
COPY --from=web /web/public web/public
COPY deploy/start.sh /app/start.sh
RUN chmod +x /app/start.sh && mkdir -p /app/var && chown -R app:app /app
USER app

ENV PORT=7860 PD_ENV=production PD_COOKIE_SECURE=true PD_STORAGE_LOCAL_DIR=/app/var/storage \
    PD_TRUSTED_PROXY_HOPS=1
EXPOSE 7860
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s \
  CMD python -c "import urllib.request,sys;urllib.request.urlopen('http://127.0.0.1:8000/api/health',timeout=4);sys.exit(0)"
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["/app/start.sh"]
