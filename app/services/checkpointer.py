"""LangGraph checkpointer lifecycle (`AsyncPostgresSaver` in runtime, `InMemorySaver` fallback)."""

import asyncio
import logging
import sys
from typing import Any

from langgraph.checkpoint.memory import InMemorySaver

from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)

_pool: Any | None = None
_checkpointer: Any | None = None
_memory_fallback = InMemorySaver()


def _is_windows_proactor_loop() -> bool:
    if sys.platform != "win32":
        return False
    loop = asyncio.get_running_loop()
    return isinstance(loop, getattr(asyncio, "ProactorEventLoop", ()))


async def init_checkpointer(settings: Settings | None = None) -> Any:
    """Initialize and run `setup()` for `AsyncPostgresSaver` when Postgres is configured.

    Falls back to `InMemorySaver` for SQLite URLs or when Postgres checkpointing is disabled.
    Note: LangGraph checkpoint tables are intentionally managed by `AsyncPostgresSaver.setup()`
    rather than Alembic migrations.
    """
    global _pool, _checkpointer
    cfg = settings or get_settings()

    dsn = cfg.psycopg_checkpoint_url
    if not cfg.enable_postgres_checkpointer or dsn is None:
        logger.info("langgraph_checkpointer_memory_mode")
        _checkpointer = _memory_fallback
        return _checkpointer

    if _is_windows_proactor_loop():
        raise RuntimeError(
            "psycopg async requires SelectorEventLoop on Windows (current loop is "
            "ProactorEventLoop). Start uvicorn with a SelectorEventLoop policy or run "
            "via Docker/Linux for AsyncPostgresSaver."
        )

    if _checkpointer is not None and _pool is not None:
        return _checkpointer

    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
    from psycopg.rows import dict_row
    from psycopg_pool import AsyncConnectionPool

    pool = AsyncConnectionPool(
        conninfo=dsn,
        min_size=1,
        max_size=10,
        open=False,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
    )
    await pool.open(wait=True, timeout=10.0)
    saver = AsyncPostgresSaver(pool)
    await saver.setup()

    _pool = pool
    _checkpointer = saver
    logger.info("langgraph_postgres_checkpointer_ready")
    return _checkpointer


async def close_checkpointer() -> None:
    """Cleanly close the psycopg connection pool on application shutdown."""
    global _pool, _checkpointer
    if _pool is not None:
        await _pool.close()
        _pool = None
    _checkpointer = None


def get_checkpointer() -> Any:
    """FastAPI dependency returning the active LangGraph checkpointer."""
    if _checkpointer is not None:
        return _checkpointer
    return _memory_fallback
