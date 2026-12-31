FROM python:3.13-slim AS builder

COPY --from=ghcr.io/astral-sh/uv:0.11.21 /uv /uvx /bin/

ARG INSTALL_CV=false
ARG INSTALL_TENSORRT=false

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

WORKDIR /app

COPY pyproject.toml uv.lock ./

RUN if [ "$INSTALL_CV" = "true" ]; then \
        uv sync --locked --no-dev --no-install-project --no-build --extra cv; \
    else \
        uv sync --locked --no-dev --no-install-project --no-build; \
    fi \
    && if [ "$INSTALL_TENSORRT" = "true" ]; then \
        if [ "$INSTALL_CV" != "true" ]; then \
            echo "INSTALL_TENSORRT=true requires INSTALL_CV=true" >&2; \
            exit 1; \
        fi; \
        uv pip install --python /app/.venv/bin/python --no-cache \
            "tensorrt==11.5.0.63" "onnx==1.21.0" "onnxruntime-gpu[cuda]==1.30.0" \
            "onnxslim==0.1.101" "nvidia-modelopt[onnx]==0.49.0"; \
    fi

COPY src ./src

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
COPY --from=builder --chown=hoopstats:hoopstats /app/src /app/src

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONPATH=/app/src \
    HOOPSTATS_DATA_DIR=/app/data \
    PYTHONUNBUFFERED=1 \
    HOOPSTATS_TRACK_TENSORRT=true

USER hoopstats

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=5)"]

CMD ["uvicorn", "hoopstats.api.app:app", "--host", "0.0.0.0", "--port", "8000"]
