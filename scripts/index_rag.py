"""Idempotent CLI script to index procurement policies and live DB vendor history into ChromaDB.

Usage:
    uv run python -m scripts.index_rag
"""

import asyncio

from app.core.config import get_settings
from app.database.session import dispose_engine, get_session_factory
from app.services.retrieval_service import (
    build_embedding_provider,
    build_vector_store,
    reindex_knowledge_base,
)


async def run_index() -> None:
    settings = get_settings()
    embedder = build_embedding_provider(settings)
    vector_store = build_vector_store(settings)

    factory = get_session_factory()
    async with factory() as session:
        result = await reindex_knowledge_base(
            session,
            settings=settings,
            vector_store=vector_store,
            embedder=embedder,
        )
    await dispose_engine()

    print(
        f"RAG indexing complete:\n"
        f"  - {result.policies.collection}: "
        f"{result.policies.indexed_count} indexed, {result.policies.pruned_count} pruned\n"
        f"  - {result.vendor_history.collection}: "
        f"{result.vendor_history.indexed_count} indexed, "
        f"{result.vendor_history.pruned_count} pruned"
    )


if __name__ == "__main__":
    asyncio.run(run_index())
