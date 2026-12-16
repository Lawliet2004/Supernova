# syntax=docker/dockerfile:1.7
# Single production image: builds the React UI, then serves it and the API from FastAPI.

# ---- 1. frontend build ---------------------------------------------------------
FROM node:24-alpine AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ---- 2. python dependencies ----------------------------------------------------
FROM python:3.12-slim AS deps
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /build
COPY backend/pyproject.toml ./
COPY backend/app ./app
# Install runtime deps only; the app itself is copied as source in the final stage.
RUN python -m venv /opt/venv \
 && /opt/venv/bin/pip install . \
 && /opt/venv/bin/pip uninstall -y jarvis-backend

# ---- 3. runtime ----------------------------------------------------------------
FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/venv/bin:$PATH \
    JARVIS_ENV=production \
    JARVIS_STATIC_DIR=/app/static \
    JARVIS_DATABASE_URL=sqlite+aiosqlite:////data/jarvis.db
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin jarvis \
 && mkdir -p /data && chown jarvis:jarvis /data
WORKDIR /app
COPY --from=deps /opt/venv /opt/venv
COPY backend/alembic.ini ./
COPY backend/alembic ./alembic
COPY backend/app ./app
COPY --from=web /web/dist ./static
USER jarvis
EXPOSE 8000
VOLUME ["/data"]
HEALTHCHECK --interval=30s --timeout=3s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2).status == 200 else 1)"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-server-header"]
