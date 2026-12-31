"""Pydantic schemas for RAG indexing and semantic retrieval endpoints."""

from typing import Any, Literal

from pydantic import BaseModel, Field

CollectionScope = Literal["policies", "vendor_history", "both"]


class RetrievalSearchRequest(BaseModel):
    """Semantic search query against indexed procurement knowledge."""

    query: str = Field(..., min_length=2, max_length=1000)
    scope: CollectionScope = "both"
    top_k: int = Field(default=5, ge=1, le=20)
    category: str | None = Field(
        default=None, description="Optional item/vendor category filter (vendor_history only)"
    )
    vendor_code: str | None = Field(
        default=None, description="Optional vendor code filter e.g. VND-A-APEX"
    )
    only_active: bool = Field(
        default=False,
        description="If true, exclude deactivated vendors from vendor_history results",
    )


class RetrievalHit(BaseModel):
    """Single retrieved chunk with similarity distance and source metadata."""

    id: str
    collection: Literal["policies", "vendor_history"]
    document: str
    distance: float
    metadata: dict[str, Any] = Field(default_factory=dict)


class RetrievalSearchResponse(BaseModel):
    query: str
    scope: CollectionScope
    total_hits: int
    results: list[RetrievalHit]


class ReindexCollectionStats(BaseModel):
    collection: str
    indexed_count: int
    pruned_count: int


class ReindexResponse(BaseModel):
    policies: ReindexCollectionStats
    vendor_history: ReindexCollectionStats
