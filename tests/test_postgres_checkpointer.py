"""Optional Postgres checkpointer test verifying AsyncPostgresSaver setup & persistence.

Run explicitly when Docker PostgreSQL is running:
    uv run pytest -m postgres -v
"""

import asyncio
import selectors
import sys
import uuid
from typing import Any, TypedDict

import pytest
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.graph import END, START, StateGraph
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.core.config import get_settings


class _SimpleState(TypedDict):
    value: str


async def _run_roundtrip(dsn: str) -> None:
    pool = AsyncConnectionPool(
        conninfo=dsn,
        min_size=1,
        max_size=2,
        open=False,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
    )
    try:
        await pool.open(wait=True, timeout=3.0)
    except Exception as exc:
        await pool.close()
        pytest.skip(f"PostgreSQL is not reachable locally: {exc}")

    try:
        saver = AsyncPostgresSaver(pool)
        await saver.setup()

        graph = StateGraph(_SimpleState)
        graph.add_node("step", lambda s: {"value": f"{s['value']}_checked"})
        graph.add_edge(START, "step")
        graph.add_edge("step", END)
        compiled = graph.compile(checkpointer=saver)

        thread_id = f"test-{uuid.uuid4()}"
        config: dict[str, Any] = {"configurable": {"thread_id": thread_id}}
        await compiled.ainvoke({"value": "day3"}, config=config)

        # Reload state through a fresh graph instance backed by the same Postgres saver.
        reloaded = graph.compile(checkpointer=saver)
        snapshot = await reloaded.aget_state(config)
        assert snapshot.values["value"] == "day3_checked"

        # Verify Day 4 HITL interrupt() + Command(resume=...) across fresh graph instances.
        from langgraph.types import Command, interrupt

        class _HITLState(TypedDict, total=False):
            draft: str
            decision: str

        def _pause_node(state: _HITLState) -> dict[str, str]:
            d = interrupt({"draft": state["draft"]})
            return {"decision": d["action"]}

        hitl_graph = StateGraph(_HITLState)
        hitl_graph.add_node("pause", _pause_node)
        hitl_graph.add_edge(START, "pause")
        hitl_graph.add_edge("pause", END)

        hitl_thread = f"hitl-{uuid.uuid4()}"
        hitl_cfg: dict[str, Any] = {"configurable": {"thread_id": hitl_thread}}
        await hitl_graph.compile(checkpointer=saver).ainvoke({"draft": "v1"}, config=hitl_cfg)

        fresh_compiled = hitl_graph.compile(checkpointer=saver)
        paused_snap = await fresh_compiled.aget_state(hitl_cfg)
        assert paused_snap.next == ("pause",)

        await fresh_compiled.ainvoke(Command(resume={"action": "approve"}), config=hitl_cfg)
        done_snap = await fresh_compiled.aget_state(hitl_cfg)
        assert not done_snap.next
        assert done_snap.values["decision"] == "approve"
    finally:
        await pool.close()


@pytest.mark.postgres
def test_async_postgres_checkpointer_roundtrip() -> None:
    dsn = get_settings().psycopg_checkpoint_url
    if not dsn:
        pytest.skip("No PostgreSQL DSN configured")

    # psycopg v3 async requires SelectorEventLoop on Windows.
    if sys.platform == "win32":
        asyncio.run(
            _run_roundtrip(dsn),
            loop_factory=lambda: asyncio.SelectorEventLoop(selectors.SelectSelector()),
        )
    else:
        asyncio.run(_run_roundtrip(dsn))
