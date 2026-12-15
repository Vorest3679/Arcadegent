FROM ghcr.io/astral-sh/uv:0.6.14 AS uv_bin

FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_NO_CACHE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/backend/.venv/bin:$PATH"

COPY --from=uv_bin /uv /usr/local/bin/uv

WORKDIR /app/backend

# Install locked runtime dependencies before copying app sources for better layer caching.
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY backend/plugins.yaml ./
COPY backend/app ./app
RUN uv sync --frozen --no-dev \
    && groupadd --system appuser \
    && useradd --system --gid appuser --no-create-home appuser \
    && mkdir -p /app/data \
    && chown -R appuser:appuser /app

USER appuser

EXPOSE 8000

# Bound the wait for open connections (SSE) on shutdown; runs are drained on the signal.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--access-log", "--timeout-graceful-shutdown", "15"]
