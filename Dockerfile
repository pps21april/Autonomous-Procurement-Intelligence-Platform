# syntax=docker/dockerfile:1.7
# Multi-stage Dockerfile for ProcureAI (targets: backend, frontend)

# ── Shared uv builder base ──────────────────────────────────────────────────
FROM python:3.12-slim AS uv-base
COPY --from=ghcr.io/astral-sh/uv:0.6 /uv /uvx /bin/
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_NO_PROGRESS=1
WORKDIR /app

# ── Backend dependency stage (CPU-only PyTorch avoids ~1.5-2 GB CUDA bloat) ─
FROM uv-base AS backend-deps
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv export --frozen --no-dev --no-emit-project --no-hashes -o /tmp/backend-req.txt \
    && grep -Ev '^(nvidia-|triton|cuda-|torch==)' /tmp/backend-req.txt > /tmp/backend-req-cpu.txt \
    && uv pip install --python /usr/local/bin/python --no-cache \
       --index-url https://download.pytorch.org/whl/cpu "torch>=2.5" \
    && uv pip install --python /usr/local/bin/python --no-cache -r /tmp/backend-req-cpu.txt \
    && rm -f /tmp/backend-req.txt /tmp/backend-req-cpu.txt

# ── Backend runtime stage ───────────────────────────────────────────────────
FROM python:3.12-slim AS backend
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8000 \
    HF_HOME=/home/appuser/.cache/huggingface \
    SENTENCE_TRANSFORMERS_HOME=/home/appuser/.cache/huggingface/sentence_transformers
WORKDIR /app

RUN groupadd --system appuser && useradd --system --gid appuser --create-home appuser \
    && mkdir -p /app/data/uploads /app/data/chroma /home/appuser/.cache/huggingface \
    && chown -R appuser:appuser /app /home/appuser

COPY --from=backend-deps /usr/local/lib/python3.12/site-packages /usr/local/lib/python3.12/site-packages
COPY --from=backend-deps /usr/local/bin /usr/local/bin

COPY --chown=appuser:appuser alembic.ini pyproject.toml ./
COPY --chown=appuser:appuser alembic ./alembic
COPY --chown=appuser:appuser app ./app
COPY --chown=appuser:appuser scripts ./scripts
COPY --chown=appuser:appuser data/procurement_policies ./data/procurement_policies
COPY --chown=appuser:appuser data/vendor_history ./data/vendor_history
COPY --chown=appuser:appuser data/sample_quotations ./data/sample_quotations

RUN sed -i 's/\r$//' /app/scripts/docker-entrypoint.sh \
    && chmod +x /app/scripts/docker-entrypoint.sh

USER appuser
EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=60s --retries=5 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=4)" || exit 1

ENTRYPOINT ["/app/scripts/docker-entrypoint.sh"]

# ── Frontend dependency stage (lean: no PyTorch / ChromaDB / LangGraph) ─────
FROM uv-base AS frontend-deps
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv export --frozen --no-default-groups --group frontend --no-emit-project --no-hashes -o /tmp/frontend-req.txt \
    && uv pip install --python /usr/local/bin/python --no-cache -r /tmp/frontend-req.txt \
    && rm -f /tmp/frontend-req.txt

# ── Frontend runtime stage ──────────────────────────────────────────────────
FROM python:3.12-slim AS frontend
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    STREAMLIT_SERVER_PORT=8501 \
    STREAMLIT_SERVER_ADDRESS=0.0.0.0 \
    STREAMLIT_SERVER_HEADLESS=true \
    API_BASE_URL=http://backend:8000 \
    SHOW_DEMO_LOGIN=true
WORKDIR /app

RUN groupadd --system appuser && useradd --system --gid appuser --create-home appuser \
    && mkdir -p /app && chown -R appuser:appuser /app

COPY --from=frontend-deps /usr/local/lib/python3.12/site-packages /usr/local/lib/python3.12/site-packages
COPY --from=frontend-deps /usr/local/bin /usr/local/bin

COPY --chown=appuser:appuser .streamlit ./.streamlit
COPY --chown=appuser:appuser frontend ./frontend
COPY --chown=appuser:appuser data/sample_quotations ./data/sample_quotations

USER appuser
EXPOSE 8501

HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=5 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8501/_stcore/health', timeout=4)" || exit 1

CMD ["streamlit", "run", "frontend/dashboard.py", "--server.port=8501", "--server.address=0.0.0.0"]
