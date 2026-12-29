FROM python:3.13-slim AS builder

COPY --from=ghcr.io/astral-sh/uv:0.11.21 /uv /uvx /bin/

ARG INSTALL_CV=false

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

WORKDIR /app

COPY pyproject.toml uv.lock ./
COPY src ./src

RUN if [ "$INSTALL_CV" = "true" ]; then \
        uv sync --locked --no-dev --no-editable --extra cv; \
    else \
        uv sync --locked --no-dev --no-editable; \
    fi

FROM python:3.13-slim AS runtime

RUN apt-get update && apt-get install -y --no-install-recommends \
        ffmpeg \
        tesseract-ocr \
        tesseract-ocr-eng \
        libglib2.0-0 \
        libgomp1 \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --system --uid 10001 --create-home --home-dir /home/hoopstats hoopstats \
    && mkdir -p /app/data \
    && chown -R hoopstats:hoopstats /app

WORKDIR /app

COPY --from=builder /app/.venv /app/.venv

ENV PATH="/app/.venv/bin:$PATH" \
    HOOPSTATS_DATA_DIR=/app/data \
    PYTHONUNBUFFERED=1

USER hoopstats

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=5)"]

CMD ["uvicorn", "hoopstats.api.app:app", "--host", "0.0.0.0", "--port", "8000"]
