"""Structured RAG retrieval tools wrapping Day 2 ChromaDB retrieval_service."""

from typing import Any

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field

from app.services import retrieval_service
from app.services.retrieval_service import EmbeddingProvider, VectorStore


class PolicySearchArgs(BaseModel):
    query: str = Field(..., min_length=2, max_length=1000)
    top_k: int = Field(default=5, ge=1, le=20)


class VendorHistorySearchArgs(BaseModel):
    query: str = Field(..., min_length=2, max_length=1000)
    top_k: int = Field(default=5, ge=1, le=20)
    vendor_code: str | None = Field(default=None)
    category: str | None = Field(default=None)
    only_active: bool = Field(default=False)


def build_search_policy_documents_tool(
    *,
    vector_store: VectorStore,
    embedder: EmbeddingProvider,
) -> StructuredTool:
    """Build a StructuredTool for semantic search over procurement policy chunks."""

    async def _search(query: str, top_k: int = 5) -> dict[str, Any]:
        resp = retrieval_service.search_knowledge_base(
            query=query,
            scope="policies",
            top_k=top_k,
            vector_store=vector_store,
            embedder=embedder,
        )
        return resp.model_dump(mode="json")

    return StructuredTool.from_function(
        coroutine=_search,
        name="search_policy_documents",
        description=(
            "Semantically retrieve relevant corporate procurement policies (approval thresholds, "
            "compliance/SLA requirements, warranty rules, and negotiation guidelines)."
        ),
        args_schema=PolicySearchArgs,
    )


def build_search_vendor_history_tool(
    *,
    vector_store: VectorStore,
    embedder: EmbeddingProvider,
) -> StructuredTool:
    """Build a StructuredTool for semantic search over vendor profiles and PO notes."""

    async def _search(
        query: str,
        top_k: int = 5,
        vendor_code: str | None = None,
        category: str | None = None,
        only_active: bool = False,
    ) -> dict[str, Any]:
        resp = retrieval_service.search_knowledge_base(
            query=query,
            scope="vendor_history",
            top_k=top_k,
            vector_store=vector_store,
            embedder=embedder,
            vendor_code=vendor_code,
            category=category,
            only_active=only_active,
        )
        return resp.model_dump(mode="json")

    return StructuredTool.from_function(
        coroutine=_search,
        name="search_vendor_history",
        description=(
            "Semantically search indexed vendor profiles and historical purchase order records "
            "for SLA issues, quality ratings, pricing context, and notes."
        ),
        args_schema=VendorHistorySearchArgs,
    )
