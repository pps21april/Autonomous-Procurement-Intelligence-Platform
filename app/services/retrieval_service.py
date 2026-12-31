"""RAG indexing and semantic retrieval service backed by ChromaDB and Sentence Transformers."""

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

from fastapi import Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.database.models import PurchaseHistory, Vendor
from app.schemas.retrieval import (
    CollectionScope,
    ReindexCollectionStats,
    ReindexResponse,
    RetrievalHit,
    RetrievalSearchResponse,
)

logger = logging.getLogger(__name__)

POLICIES_COLLECTION = "procurement_policies"
VENDOR_HISTORY_COLLECTION = "vendor_history"


@dataclass(frozen=True)
class IndexDocument:
    """Single document ready for embedding and upsert into a vector collection."""

    doc_id: str
    text: str
    metadata: dict[str, Any] = field(default_factory=dict)


class EmbeddingProvider(Protocol):
    """Protocol abstracting text embeddings so tests run deterministically offline."""

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


class SentenceTransformerEmbeddingProvider:
    """Local Sentence Transformers embedder (default: all-MiniLM-L6-v2)."""

    def __init__(self, model_name: str = "all-MiniLM-L6-v2") -> None:
        self.model_name = model_name
        self._model: Any | None = None

    def _get_model(self) -> Any:
        if self._model is None:
            from sentence_transformers import SentenceTransformer

            self._model = SentenceTransformer(self.model_name)
        return self._model

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        model = self._get_model()
        vectors = model.encode(texts, normalize_embeddings=True)
        return [vec.tolist() for vec in vectors]

    def embed_query(self, text: str) -> list[float]:
        return self.embed_documents([text])[0]


class VectorStore(Protocol):
    """Protocol abstracting embedded ChromaDB so HTTP Chroma/Qdrant can be swapped later."""

    def upsert_and_prune(
        self,
        collection_name: str,
        docs: list[IndexDocument],
        embedder: EmbeddingProvider,
    ) -> tuple[int, int]: ...

    def query(
        self,
        collection_name: str,
        query_text: str,
        embedder: EmbeddingProvider,
        *,
        top_k: int,
        where: dict[str, Any] | None = None,
    ) -> list[tuple[str, str, float, dict[str, Any]]]: ...


class ChromaVectorStore:
    """Embedded persistent ChromaDB vector store."""

    def __init__(self, persist_dir: Path) -> None:
        import chromadb

        self.persist_dir = persist_dir.resolve()
        self.persist_dir.mkdir(parents=True, exist_ok=True)
        self._client = chromadb.PersistentClient(path=str(self.persist_dir))

    def _get_collection(self, name: str) -> Any:
        return self._client.get_or_create_collection(
            name=name,
            metadata={"hnsw:space": "cosine"},
        )

    def upsert_and_prune(
        self,
        collection_name: str,
        docs: list[IndexDocument],
        embedder: EmbeddingProvider,
    ) -> tuple[int, int]:
        collection = self._get_collection(collection_name)
        existing_ids = set(collection.get(include=[]).get("ids", []))
        new_ids = {d.doc_id for d in docs}

        if docs:
            embeddings = embedder.embed_documents([d.text for d in docs])
            collection.upsert(
                ids=[d.doc_id for d in docs],
                documents=[d.text for d in docs],
                metadatas=[d.metadata for d in docs],
                embeddings=embeddings,
            )

        stale_ids = sorted(existing_ids - new_ids)
        if stale_ids:
            collection.delete(ids=stale_ids)

        return len(docs), len(stale_ids)

    def query(
        self,
        collection_name: str,
        query_text: str,
        embedder: EmbeddingProvider,
        *,
        top_k: int,
        where: dict[str, Any] | None = None,
    ) -> list[tuple[str, str, float, dict[str, Any]]]:
        collection = self._get_collection(collection_name)
        count = collection.count()
        if count == 0:
            return []

        n_results = min(top_k, count)
        query_vec = embedder.embed_query(query_text)
        kwargs: dict[str, Any] = {
            "query_embeddings": [query_vec],
            "n_results": n_results,
            "include": ["documents", "metadatas", "distances"],
        }
        if where:
            kwargs["where"] = where

        raw = collection.query(**kwargs)
        ids = (raw.get("ids") or [[]])[0]
        documents = (raw.get("documents") or [[]])[0]
        distances = (raw.get("distances") or [[]])[0]
        metadatas = (raw.get("metadatas") or [[]])[0]

        hits: list[tuple[str, str, float, dict[str, Any]]] = []
        for doc_id, doc_text, dist, meta in zip(ids, documents, distances, metadatas, strict=True):
            hits.append((doc_id, doc_text, float(dist), dict(meta or {})))
        return hits


def _slugify(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-") or "section"


def chunk_markdown_by_heading(path: Path) -> list[IndexDocument]:
    """Split a Markdown policy document into deterministic heading-based chunks."""
    content = path.read_text(encoding="utf-8")
    doc_title = path.stem.replace("_", " ").title()
    current_section = "Overview"
    current_lines: list[str] = []
    chunks: list[IndexDocument] = []

    def _flush() -> None:
        body = "\n".join(current_lines).strip()
        if not body:
            return
        doc_id = f"policy:{path.stem}:{_slugify(current_section)}"
        text = f"Policy Document: {doc_title}\nSection: {current_section}\n\n{body}"
        chunks.append(
            IndexDocument(
                doc_id=doc_id,
                text=text,
                metadata={
                    "doc_type": "policy",
                    "source_file": path.name,
                    "policy_title": doc_title,
                    "section": current_section,
                },
            )
        )

    for line in content.splitlines():
        if line.startswith("# "):
            _flush()
            doc_title = line[2:].strip()
            current_lines = []
            current_section = "Overview"
        elif line.startswith("## "):
            _flush()
            current_section = line[3:].strip()
            current_lines = []
        else:
            current_lines.append(line)
    _flush()
    return chunks


def load_policy_documents(policies_dir: Path) -> list[IndexDocument]:
    """Load and chunk all *.md procurement policy files."""
    if not policies_dir.exists():
        return []
    docs: list[IndexDocument] = []
    for md_file in sorted(policies_dir.glob("*.md")):
        docs.extend(chunk_markdown_by_heading(md_file))
    return docs


async def load_vendor_history_documents(session: AsyncSession) -> list[IndexDocument]:
    """Build vendor profile + per-PO documents from live SQL tables."""
    vendors = list((await session.execute(select(Vendor).order_by(Vendor.code))).scalars().all())
    pos = list(
        (await session.execute(select(PurchaseHistory).order_by(PurchaseHistory.po_number)))
        .scalars()
        .all()
    )
    pos_by_vendor: dict[Any, list[PurchaseHistory]] = {}
    for po in pos:
        pos_by_vendor.setdefault(po.vendor_id, []).append(po)

    vendor_by_id = {v.id: v for v in vendors}
    docs: list[IndexDocument] = []

    for v in vendors:
        v_pos = pos_by_vendor.get(v.id, [])
        on_time_count = sum(1 for p in v_pos if p.delivered_on_time)
        on_time_pct = (on_time_count / len(v_pos) * 100.0) if v_pos else 0.0
        rated = [float(p.quality_rating) for p in v_pos if p.quality_rating is not None]
        avg_quality = (sum(rated) / len(rated)) if rated else None
        meta_json = v.metadata_json or {}
        iso_cert = meta_json.get("iso_certified", "unknown")
        tier = meta_json.get("preferred_tier", "unclassified")
        annual_contract = meta_json.get("annual_contract_active", False)
        deactivation_reason = meta_json.get("deactivation_reason")

        rel_score = v.reliability_score if v.reliability_score is not None else "N/A"
        lines = [
            f"Vendor Profile: {v.name} ({v.code})",
            f"Category: {v.category}",
            f"Status: {'Active' if v.is_active else 'Inactive'}",
            f"Location: {v.location or 'N/A'}",
            f"Payment Terms: {v.payment_terms or 'N/A'}",
            f"Reliability Score: {rel_score}",
            f"ISO Certified: {iso_cert} | Preferred Tier: {tier} | "
            f"Annual Contract: {annual_contract}",
            f"Historical Orders: {len(v_pos)} | On-Time Delivery Rate: {on_time_pct:.1f}%",
        ]
        if avg_quality is not None:
            lines.append(f"Average Quality Rating: {avg_quality:.2f}/5.0")
        if deactivation_reason:
            lines.append(f"Deactivation Reason: {deactivation_reason}")

        docs.append(
            IndexDocument(
                doc_id=f"vendor:{v.code}",
                text="\n".join(lines),
                metadata={
                    "doc_type": "vendor_profile",
                    "source_file": "database:vendors",
                    "vendor_code": v.code,
                    "vendor_name": v.name,
                    "category": v.category,
                    "is_active": bool(v.is_active),
                },
            )
        )

    for po in pos:
        v = vendor_by_id.get(po.vendor_id)
        if v is None:
            continue
        delay_days = po.actual_delivery_days - po.expected_delivery_days
        text = (
            f"Purchase Order: {po.po_number} | Date: {po.purchase_date.isoformat()}\n"
            f"Vendor: {v.name} ({v.code}) | Active: {'Yes' if v.is_active else 'No'}\n"
            f"Item: {po.item_name} | Category: {po.item_category}\n"
            f"Quantity: {po.quantity} | Unit Price: {po.currency} {po.unit_price} | "
            f"Total Price: {po.currency} {po.total_price}\n"
            f"Delivery SLA: expected {po.expected_delivery_days} days, "
            f"actual {po.actual_delivery_days} days (delta {delay_days:+d} days, "
            f"on_time={po.delivered_on_time})\n"
            f"Warranty: {po.warranty_months} months | "
            f"Quality Rating: {po.quality_rating if po.quality_rating is not None else 'N/A'}/5.0\n"
            f"Notes: {po.notes or 'None'}"
        )
        docs.append(
            IndexDocument(
                doc_id=f"po:{po.po_number}",
                text=text,
                metadata={
                    "doc_type": "purchase_order",
                    "source_file": "database:purchase_history",
                    "po_number": po.po_number,
                    "vendor_code": v.code,
                    "vendor_name": v.name,
                    "category": po.item_category,
                    "is_active": bool(v.is_active),
                },
            )
        )

    return docs


async def reindex_knowledge_base(
    session: AsyncSession,
    *,
    settings: Settings,
    vector_store: VectorStore,
    embedder: EmbeddingProvider,
) -> ReindexResponse:
    """Idempotently rebuild both ChromaDB collections and prune stale documents."""
    policy_docs = load_policy_documents(settings.policies_dir)
    policy_indexed, policy_pruned = vector_store.upsert_and_prune(
        POLICIES_COLLECTION, policy_docs, embedder
    )

    history_docs = await load_vendor_history_documents(session)
    history_indexed, history_pruned = vector_store.upsert_and_prune(
        VENDOR_HISTORY_COLLECTION, history_docs, embedder
    )

    logger.info(
        "rag_reindexed",
        extra={
            "policies_indexed": policy_indexed,
            "policies_pruned": policy_pruned,
            "vendor_history_indexed": history_indexed,
            "vendor_history_pruned": history_pruned,
        },
    )
    return ReindexResponse(
        policies=ReindexCollectionStats(
            collection=POLICIES_COLLECTION,
            indexed_count=policy_indexed,
            pruned_count=policy_pruned,
        ),
        vendor_history=ReindexCollectionStats(
            collection=VENDOR_HISTORY_COLLECTION,
            indexed_count=history_indexed,
            pruned_count=history_pruned,
        ),
    )


def _build_vendor_where_filter(
    *,
    category: str | None,
    vendor_code: str | None,
    only_active: bool,
) -> dict[str, Any] | None:
    conditions: list[dict[str, Any]] = []
    if category:
        conditions.append({"category": category.strip()})
    if vendor_code:
        conditions.append({"vendor_code": vendor_code.strip().upper()})
    if only_active:
        conditions.append({"is_active": True})

    if not conditions:
        return None
    if len(conditions) == 1:
        return conditions[0]
    return {"$and": conditions}


def search_knowledge_base(
    *,
    query: str,
    scope: CollectionScope,
    top_k: int,
    vector_store: VectorStore,
    embedder: EmbeddingProvider,
    category: str | None = None,
    vendor_code: str | None = None,
    only_active: bool = False,
) -> RetrievalSearchResponse:
    """Semantic search over procurement policies, vendor history, or both."""
    hits: list[RetrievalHit] = []

    targets: list[tuple[Literal["policies", "vendor_history"], str, dict[str, Any] | None]] = []
    if scope in {"policies", "both"}:
        targets.append(("policies", POLICIES_COLLECTION, None))
    if scope in {"vendor_history", "both"}:
        where = _build_vendor_where_filter(
            category=category,
            vendor_code=vendor_code,
            only_active=only_active,
        )
        targets.append(("vendor_history", VENDOR_HISTORY_COLLECTION, where))

    for label, collection_name, where in targets:
        raw_hits = vector_store.query(
            collection_name,
            query,
            embedder,
            top_k=top_k,
            where=where,
        )
        for doc_id, doc_text, distance, metadata in raw_hits:
            hits.append(
                RetrievalHit(
                    id=doc_id,
                    collection=label,
                    document=doc_text,
                    distance=round(distance, 4),
                    metadata=metadata,
                )
            )

    hits.sort(key=lambda h: h.distance)
    final_hits = hits[:top_k] if scope == "both" else hits
    return RetrievalSearchResponse(
        query=query,
        scope=scope,
        total_hits=len(final_hits),
        results=final_hits,
    )


_EMBEDDER_CACHE: dict[str, SentenceTransformerEmbeddingProvider] = {}
_VECTOR_STORE_CACHE: dict[str, ChromaVectorStore] = {}


def build_embedding_provider(settings: Settings | None = None) -> EmbeddingProvider:
    cfg = settings or get_settings()
    if cfg.embedding_model not in _EMBEDDER_CACHE:
        _EMBEDDER_CACHE[cfg.embedding_model] = SentenceTransformerEmbeddingProvider(
            cfg.embedding_model
        )
    return _EMBEDDER_CACHE[cfg.embedding_model]


def build_vector_store(settings: Settings | None = None) -> VectorStore:
    cfg = settings or get_settings()
    key = str(cfg.chroma_dir.resolve())
    if key not in _VECTOR_STORE_CACHE:
        _VECTOR_STORE_CACHE[key] = ChromaVectorStore(cfg.chroma_dir)
    return _VECTOR_STORE_CACHE[key]


def get_embedding_provider(settings: Settings = Depends(get_settings)) -> EmbeddingProvider:
    """FastAPI dependency factory returning the configured embedding provider."""
    return build_embedding_provider(settings)


def get_vector_store(settings: Settings = Depends(get_settings)) -> VectorStore:
    """FastAPI dependency factory returning the configured vector store."""
    return build_vector_store(settings)
