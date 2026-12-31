"""Offline unit and integration tests for policy chunking and RAG retrieval."""

import hashlib
import math
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.database.models import PurchaseHistory, Vendor
from app.services.retrieval_service import (
    IndexDocument,
    chunk_markdown_by_heading,
    get_embedding_provider,
    get_vector_store,
)


class FakeEmbeddingProvider:
    """Deterministic bag-of-words hashed embedding provider for fast offline tests."""

    def __init__(self, dim: int = 32) -> None:
        self.dim = dim

    def _embed(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        tokens = [t.strip(".,:;()[]{}\"'").lower() for t in text.split() if len(t) > 1]
        for token in tokens:
            digest = hashlib.sha256(token.encode("utf-8")).digest()
            idx = digest[0] % self.dim
            vec[idx] += 1.0
        norm = math.sqrt(sum(v * v for v in vec))
        return [v / norm for v in vec] if norm > 0 else vec

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._embed(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._embed(text)


class InMemoryVectorStore:
    """In-memory VectorStore mirroring ChromaDB upsert/prune/cosine-query semantics."""

    def __init__(self) -> None:
        self.collections: dict[str, dict[str, tuple[str, list[float], dict[str, Any]]]] = {}

    def upsert_and_prune(
        self,
        collection_name: str,
        docs: list[IndexDocument],
        embedder: FakeEmbeddingProvider,
    ) -> tuple[int, int]:
        bucket = self.collections.setdefault(collection_name, {})
        existing_ids = set(bucket.keys())
        new_ids = {d.doc_id for d in docs}
        if docs:
            vectors = embedder.embed_documents([d.text for d in docs])
            for doc, vec in zip(docs, vectors, strict=True):
                bucket[doc.doc_id] = (doc.text, vec, dict(doc.metadata))
        stale = existing_ids - new_ids
        for doc_id in stale:
            bucket.pop(doc_id, None)
        return len(docs), len(stale)

    @staticmethod
    def _matches(metadata: dict[str, Any], where: dict[str, Any] | None) -> bool:
        if not where:
            return True
        if "$and" in where:
            return all(InMemoryVectorStore._matches(metadata, cond) for cond in where["$and"])
        return all(metadata.get(k) == v for k, v in where.items())

    def query(
        self,
        collection_name: str,
        query_text: str,
        embedder: FakeEmbeddingProvider,
        *,
        top_k: int,
        where: dict[str, Any] | None = None,
    ) -> list[tuple[str, str, float, dict[str, Any]]]:
        bucket = self.collections.get(collection_name, {})
        q_vec = embedder.embed_query(query_text)
        scored: list[tuple[str, str, float, dict[str, Any]]] = []
        for doc_id, (text, vec, meta) in bucket.items():
            if not self._matches(meta, where):
                continue
            sim = sum(a * b for a, b in zip(q_vec, vec, strict=True))
            scored.append((doc_id, text, 1.0 - sim, dict(meta)))
        scored.sort(key=lambda item: item[2])
        return scored[:top_k]


def test_chunk_markdown_by_heading_creates_deterministic_ids(tmp_path: Path) -> None:
    policy = tmp_path / "sample_policy.md"
    policy.write_text(
        "# Sample Policy\n\n## Approval Thresholds\nOrders above 25 Lakhs need VP approval.\n\n"
        "## Payment Terms\nStandard is Net 30 days.\n",
        encoding="utf-8",
    )
    chunks = chunk_markdown_by_heading(policy)
    assert len(chunks) == 2
    assert chunks[0].doc_id == "policy:sample_policy:approval-thresholds"
    assert chunks[1].doc_id == "policy:sample_policy:payment-terms"
    assert chunks[0].metadata["source_file"] == "sample_policy.md"
    assert chunks[0].metadata["doc_type"] == "policy"


async def test_reindex_search_filters_and_pruning(
    client: AsyncClient,
    db_session: AsyncSession,
    test_settings: Settings,
    admin_headers: dict[str, str],
) -> None:
    v_active = Vendor(
        code="VND-A-APEX",
        name="Apex Enterprise Systems",
        category="Laptops",
        contact_email="sales@apex.example.in",
        reliability_score=Decimal("93.5"),
        is_active=True,
        metadata_json={"iso_certified": True, "preferred_tier": "Tier 1"},
    )
    v_inactive = Vendor(
        code="VND-G-LEGACYIT",
        name="LegacyIT Traders",
        category="Laptops",
        contact_email="info@legacyit.example.in",
        reliability_score=Decimal("58.0"),
        is_active=False,
        metadata_json={"iso_certified": False, "deactivation_reason": "SLA breaches"},
    )
    db_session.add_all([v_active, v_inactive])
    await db_session.flush()

    po1 = PurchaseHistory(
        vendor_id=v_active.id,
        po_number="PO-2025-1001",
        item_name="ThinkBook 14 Gen 6",
        item_category="Laptops",
        quantity=150,
        unit_price=Decimal("72000.00"),
        total_price=Decimal("10800000.00"),
        currency="INR",
        expected_delivery_days=7,
        actual_delivery_days=6,
        warranty_months=36,
        delivered_on_time=True,
        quality_rating=Decimal("4.8"),
        purchase_date=date(2025, 2, 14),
        notes="Zero DOA units",
    )
    db_session.add(po1)
    await db_session.commit()

    embedder = FakeEmbeddingProvider()
    store = InMemoryVectorStore()
    app = client._transport.app  # type: ignore[attr-defined]
    app.dependency_overrides[get_embedding_provider] = lambda: embedder
    app.dependency_overrides[get_vector_store] = lambda: store

    # Seed a stale record to verify pruning.
    store.collections["vendor_history"] = {
        "po:STALE-999": ("stale", [0.0] * 32, {"doc_type": "purchase_order"})
    }

    reindex_resp = await client.post("/api/v1/retrieval/reindex", headers=admin_headers)
    assert reindex_resp.status_code == 200
    stats = reindex_resp.json()
    assert stats["policies"]["indexed_count"] >= 3
    assert stats["vendor_history"]["indexed_count"] == 3  # 2 vendors + 1 PO
    assert stats["vendor_history"]["pruned_count"] == 1

    # Query policies only.
    policy_resp = await client.post(
        "/api/v1/retrieval/search",
        json={"query": "ISO certification warranty approval thresholds", "scope": "policies"},
    )
    assert policy_resp.status_code == 200
    policy_hits = policy_resp.json()["results"]
    assert policy_hits
    assert all(h["collection"] == "policies" for h in policy_hits)

    # Query active laptop vendors only — deactivated LegacyIT must be excluded.
    vendor_resp = await client.post(
        "/api/v1/retrieval/search",
        json={
            "query": "laptop SLA breaches vendor reliability",
            "scope": "vendor_history",
            "category": "Laptops",
            "only_active": True,
            "top_k": 10,
        },
    )
    assert vendor_resp.status_code == 200
    v_hits = vendor_resp.json()["results"]
    assert v_hits
    assert all(h["metadata"]["is_active"] is True for h in v_hits)
    assert all(h["metadata"]["vendor_code"] != "VND-G-LEGACYIT" for h in v_hits)

    # Idempotent second reindex prunes 0.
    reindex_resp_2 = await client.post("/api/v1/retrieval/reindex", headers=admin_headers)
    assert reindex_resp_2.status_code == 200
    assert reindex_resp_2.json()["vendor_history"]["pruned_count"] == 0
