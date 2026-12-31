#!/usr/bin/env sh
set -e

echo "[entrypoint] Waiting for PostgreSQL..."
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
    print("[entrypoint] Non-PostgreSQL DATABASE_URL detected; skipping DB wait.")
    sys.exit(0)

for attempt in range(1, 31):
    try:
        with psycopg.connect(dsn, connect_timeout=3) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
        print(f"[entrypoint] PostgreSQL ready (attempt {attempt}).")
        sys.exit(0)
    except Exception as exc:
        print(f"[entrypoint] Waiting for PostgreSQL ({attempt}/30): {exc}")
        time.sleep(2)

print("[entrypoint] ERROR: PostgreSQL did not become ready in time.", file=sys.stderr)
sys.exit(1)
PY

echo "[entrypoint] Running Alembic migrations..."
alembic upgrade head

if [ "${AUTO_SEED_DB:-true}" = "true" ]; then
    echo "[entrypoint] Seeding vendors, purchase history, and demo users (idempotent)..."
    python -m scripts.seed_db
fi

if [ "${AUTO_INDEX_RAG:-true}" = "true" ]; then
    echo "[entrypoint] Indexing procurement policies & vendor history into ChromaDB..."
    if ! python -m scripts.index_rag; then
        echo "[entrypoint] WARNING: RAG indexing failed (offline or model download unavailable). Continuing startup." >&2
    fi
fi

echo "[entrypoint] Starting FastAPI server..."
exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}"
