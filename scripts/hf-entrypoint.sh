#!/usr/bin/env sh
set -e

if [ -z "${DATABASE_URL:-}" ]; then
    echo "[hf-entrypoint] ERROR: DATABASE_URL is not set." >&2
    echo "[hf-entrypoint] Add a free PostgreSQL connection string (e.g. from Neon or Supabase) as a Secret named DATABASE_URL in your Hugging Face Space settings." >&2
    exit 1
fi

export APP_ENV="${APP_ENV:-production}"
export APP_DEBUG="${APP_DEBUG:-false}"
export API_BASE_URL="http://127.0.0.1:8000"
export CHECKPOINT_DATABASE_URL="${CHECKPOINT_DATABASE_URL:-$DATABASE_URL}"

echo "[hf-entrypoint] Waiting for PostgreSQL..."
python - <<'PY'
import os, sys, time
import psycopg

raw = os.environ.get("CHECKPOINT_DATABASE_URL") or os.environ.get("DATABASE_URL", "")
dsn = (
    raw.replace("postgresql+asyncpg://", "postgresql://", 1)
       .replace("postgresql+psycopg://", "postgresql://", 1)
       .replace("postgres://", "postgresql://", 1)
)
if not dsn.startswith("postgresql://"):
    print("[hf-entrypoint] Non-PostgreSQL DATABASE_URL detected; skipping DB wait.")
    sys.exit(0)

for attempt in range(1, 31):
    try:
        with psycopg.connect(dsn, connect_timeout=3) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
        print(f"[hf-entrypoint] PostgreSQL ready (attempt {attempt}).")
        sys.exit(0)
    except Exception as exc:
        print(f"[hf-entrypoint] Waiting for PostgreSQL ({attempt}/30): {exc}")
        time.sleep(2)

print("[hf-entrypoint] ERROR: PostgreSQL did not become ready in time.", file=sys.stderr)
sys.exit(1)
PY

echo "[hf-entrypoint] Running Alembic migrations..."
alembic upgrade head

if [ "${AUTO_SEED_DB:-true}" = "true" ]; then
    echo "[hf-entrypoint] Seeding vendors, purchase history, and demo users (idempotent)..."
    python -m scripts.seed_db
fi

if [ "${AUTO_INDEX_RAG:-true}" = "true" ]; then
    echo "[hf-entrypoint] Indexing procurement policies & vendor history into ChromaDB..."
    if ! python -m scripts.index_rag; then
        echo "[hf-entrypoint] WARNING: RAG indexing failed. Continuing startup." >&2
    fi
fi

echo "[hf-entrypoint] Starting FastAPI backend on 127.0.0.1:8000..."
uvicorn app.main:app --host 127.0.0.1 --port 8000 &
BACKEND_PID=$!

cleanup() {
    kill "$BACKEND_PID" 2>/dev/null || true
}
trap cleanup INT TERM EXIT

echo "[hf-entrypoint] Waiting for FastAPI health check..."
python - <<'PY'
import sys, time, urllib.request

for attempt in range(1, 61):
    try:
        with urllib.request.urlopen("http://127.0.0.1:8000/api/v1/health", timeout=2) as resp:
            if resp.status == 200:
                print(f"[hf-entrypoint] FastAPI ready (attempt {attempt}).")
                sys.exit(0)
    except Exception:
        time.sleep(1)

print("[hf-entrypoint] ERROR: FastAPI did not become healthy in time.", file=sys.stderr)
sys.exit(1)
PY

echo "[hf-entrypoint] Starting Streamlit frontend on 0.0.0.0:${PORT:-7860}..."
exec streamlit run frontend/dashboard.py \
    --server.port="${PORT:-7860}" \
    --server.address=0.0.0.0 \
    --server.headless=true
