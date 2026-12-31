"""RAG indexing and semantic retrieval API endpoints."""

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.security import ALL_ROLES, require_roles
from app.database.models import User
from app.database.session import get_db_session
from app.schemas.retrieval import (
    ReindexResponse,
    RetrievalSearchRequest,
    RetrievalSearchResponse,
)
from app.services import retrieval_service
from app.services.retrieval_service import (
    EmbeddingProvider,
    VectorStore,
    get_embedding_provider,
    get_vector_store,
)

router = APIRouter(prefix="/retrieval", tags=["Retrieval & RAG"])


@router.post(
    "/search",
    response_model=RetrievalSearchResponse,
    summary="Semantic search across procurement policies and/or vendor history",
)
async def search_knowledge_base(
    payload: RetrievalSearchRequest,
    _user: User = Depends(require_roles(*ALL_ROLES)),
    vector_store: VectorStore = Depends(get_vector_store),
    embedder: EmbeddingProvider = Depends(get_embedding_provider),
) -> RetrievalSearchResponse:
    return retrieval_service.search_knowledge_base(
        query=payload.query,
        scope=payload.scope,
        top_k=payload.top_k,
        vector_store=vector_store,
        embedder=embedder,
        category=payload.category,
        vendor_code=payload.vendor_code,
        only_active=payload.only_active,
    )


@router.post(
    "/reindex",
    response_model=ReindexResponse,
    summary="Idempotently rebuild ChromaDB collections from policy docs and live SQL DB (admin)",
)
async def reindex_knowledge_base(
    _admin: User = Depends(require_roles("admin")),
    session: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
    vector_store: VectorStore = Depends(get_vector_store),
    embedder: EmbeddingProvider = Depends(get_embedding_provider),
) -> ReindexResponse:
    return await retrieval_service.reindex_knowledge_base(
        session,
        settings=settings,
        vector_store=vector_store,
        embedder=embedder,
    )
