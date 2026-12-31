"""Offline integration tests for Day 3 LangGraph workflow, tools, degradation, and API."""

import uuid
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from httpx import AsyncClient
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.agents.llm import AnalysisLLMError, get_analysis_llm
from app.api.analysis_routes import get_bg_session_factory
from app.core.config import Settings, get_settings
from app.core.security import create_access_token, hash_password
from app.database.base import Base
from app.database.models import AnalysisRun, PurchaseHistory, User, Vendor
from app.database.session import get_db_session
from app.main import create_app
from app.schemas.analysis import (
    EvaluationNarrative,
    IntentClassification,
    NegotiationPackageLLM,
    ReviewLLMOutput,
)
from app.schemas.extraction import LLMQuotationPayload, QuotationLineItem
from app.services.checkpointer import get_checkpointer
from app.services.extraction_service import ExtractionLLMError, get_extraction_llm
from app.services.retrieval_service import (
    IndexDocument,
    get_embedding_provider,
    get_vector_store,
)
from app.services.storage_service import LocalStorageService, get_storage_service

SAMPLE_DIR = Path("data/sample_quotations")


class FakeExtractionLLM:
    def __init__(self, payloads: dict[str, LLMQuotationPayload | Exception]) -> None:
        self._payloads = payloads

    @property
    def model_name(self) -> str:
        return "fake-gemini-extract"

    async def extract(self, *, filename: str, document_text: str) -> LLMQuotationPayload:
        val = self._payloads[filename]
        if isinstance(val, Exception):
            raise val
        return val


class FakeAnalysisLLM:
    def __init__(
        self,
        *,
        intent: IntentClassification | Exception | None = None,
        narrative: EvaluationNarrative | Exception | None = None,
        negotiation: NegotiationPackageLLM | Exception | None = None,
        review: ReviewLLMOutput | Exception | None = None,
    ) -> None:
        self._intent = intent
        self._narrative = narrative
        self._negotiation = negotiation
        self._review = review

    @property
    def model_name(self) -> str:
        return "fake-gemini-analysis"

    async def classify_intent(self, *, user_query: str) -> IntentClassification:
        if isinstance(self._intent, Exception):
            raise self._intent
        if self._intent is not None:
            return self._intent
        return IntentClassification(
            intent="compare_only",
            negotiation_requested=False,
            reasoning="Comparison requested.",
            source="llm",
        )

    async def generate_evaluation_narrative(
        self, *, context: dict[str, Any]
    ) -> EvaluationNarrative:
        if isinstance(self._narrative, Exception):
            raise self._narrative
        if self._narrative is not None:
            return self._narrative
        return EvaluationNarrative(
            executive_summary="Grounded summary recommending the top-ranked vendor.",
            recommended_vendor_code=context.get("recommended_vendor_code"),
            key_tradeoffs=["Price vs delivery and warranty trade-off verified."],
            risks_and_uncertainties=[],
            next_steps=["Route to required approver."],
            cited_evidence=["approval_thresholds.md", "vendor_compliance_sla.md"],
        )

    async def generate_negotiation_package(
        self, *, context: dict[str, Any]
    ) -> NegotiationPackageLLM:
        if isinstance(self._negotiation, Exception):
            raise self._negotiation
        if self._negotiation is not None:
            return self._negotiation
        targets = context["targets"]
        feedback = context.get("manager_feedback")
        return NegotiationPackageLLM(
            objective=(
                f"Secure volume discount toward {targets['currency']} "
                f"{targets['target_total_price']}."
            ),
            opening_position="Open collaboratively citing volume commitment and prior partnership.",
            target_concessions=list(targets.get("levers") or []),
            walk_away_constraints=["Maintain SLA delivery and warranty commitments."],
            historical_leverage_points=[
                f"Prior PO reference: {po}"
                for po in (targets.get("historical_po_references") or [])[:2]
            ],
            confidence_notes=["Grounded in deterministic targets."],
            email_subject=f"Revised Proposal Request - {targets['vendor_name']}",
            email_body=(
                f"Dear {targets['vendor_name']} Team,\n\n"
                f"Thank you for your proposal of {targets['currency']} "
                f"{targets['current_total_price']}. In line with our internal volume benchmarks, "
                "please consider a revised offer near "
                f"{targets['currency']} {targets['target_total_price']} with Net 45 payment terms."
                + (f"\nAdditional note: {feedback}" if feedback else "")
                + "\n\nBest regards,\nProcurement Team"
            ),
            email_tone="collaborative",
            key_asks=[f"Volume discount of {targets['recommended_discount_pct']}%"],
        )

    async def review_recommendation(
        self, *, context: dict[str, Any]
    ) -> ReviewLLMOutput:
        if isinstance(self._review, Exception):
            raise self._review
        if self._review is not None:
            return self._review
        return ReviewLLMOutput(
            summary="Evidence and policy review passed with no qualitative issues.",
            qualitative_warnings=[],
            evidence_alignment_ok=True,
        )


class FakeEmbedder:
    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [[1.0, 0.0, 0.0] for _ in texts]

    def embed_query(self, text: str) -> list[float]:
        return [1.0, 0.0, 0.0]


class FakeVectorStore:
    def upsert_and_prune(
        self,
        collection_name: str,
        docs: list[IndexDocument],
        embedder: Any,
    ) -> tuple[int, int]:
        return len(docs), 0

    def query(
        self,
        collection_name: str,
        query_text: str,
        embedder: Any,
        *,
        top_k: int,
        where: dict[str, Any] | None = None,
    ) -> list[tuple[str, str, float, dict[str, Any]]]:
        if collection_name == "procurement_policies":
            return [
                (
                    "policy:approval:matrix",
                    "Purchases above INR 25L up to 1 Cr require VP Ops & Finance Controller.",
                    0.12,
                    {"source_file": "approval_thresholds.md", "section": "Approval Thresholds"},
                )
            ]
        return [
            (
                "po:PO-APEX-1",
                "Apex Enterprise Systems delivered 200 laptops on time with 4.7/5 rating.",
                0.18,
                {"source_file": "database:purchase_history", "vendor_code": "VND-A-APEX"},
            )
        ]


def _default_payloads() -> dict[str, LLMQuotationPayload]:
    return {
        "vendor_a_apex_500_laptops.pdf": LLMQuotationPayload(
            quotation_number="APEX-501",
            vendor_name="Apex Enterprise Systems",
            vendor_code="VND-A-APEX",
            currency="INR",
            total_price=Decimal("3500000.00"),
            delivery_days=7,
            warranty_months=36,
            payment_terms="Net 30",
            line_items=[
                QuotationLineItem(
                    description="Enterprise Laptop",
                    quantity=500,
                    unit_price=Decimal("7000.00"),
                    extended_total=Decimal("3500000.00"),
                )
            ],
        ),
        "vendor_b_technova_500_laptops.xlsx": LLMQuotationPayload(
            quotation_number="TN-202",
            vendor_name="TechNova Solutions",
            vendor_code="VND-B-TECHNOVA",
            currency="INR",
            total_price=Decimal("3300000.00"),
            delivery_days=10,
            warranty_months=24,
            payment_terms="Net 45",
            line_items=[
                QuotationLineItem(
                    description="Business Laptop",
                    quantity=500,
                    unit_price=Decimal("6600.00"),
                    extended_total=Decimal("3300000.00"),
                )
            ],
        ),
        "vendor_c_vertex_500_laptops.docx": LLMQuotationPayload(
            quotation_number="VTX-303",
            vendor_name="Vertex Hardware Pvt Ltd",
            vendor_code="VND-C-VERTEX",
            currency="INR",
            total_price=Decimal("3700000.00"),
            delivery_days=15,
            warranty_months=36,
            payment_terms="Net 30",
            line_items=[
                QuotationLineItem(
                    description="Workstation Laptop",
                    quantity=500,
                    unit_price=Decimal("7400.00"),
                    extended_total=Decimal("3700000.00"),
                )
            ],
        ),
    }


async def _seed_vendors_and_pos(session: AsyncSession) -> None:
    apex = Vendor(
        code="VND-A-APEX",
        name="Apex Enterprise Systems",
        category="Laptops",
        contact_email="sales@apex.example.in",
        reliability_score=Decimal("93.5"),
        is_active=True,
        metadata_json={"iso_certified": True},
    )
    technova = Vendor(
        code="VND-B-TECHNOVA",
        name="TechNova Solutions",
        category="Laptops",
        contact_email="bids@technova.example.in",
        reliability_score=Decimal("86.0"),
        is_active=True,
        metadata_json={"iso_certified": True},
    )
    vertex = Vendor(
        code="VND-C-VERTEX",
        name="Vertex Hardware Pvt Ltd",
        category="Laptops",
        contact_email="quotes@vertex.example.in",
        reliability_score=Decimal("74.5"),
        is_active=True,
        metadata_json={"iso_certified": False},
    )
    session.add_all([apex, technova, vertex])
    await session.flush()

    session.add_all(
        [
            PurchaseHistory(
                vendor_id=apex.id,
                po_number="PO-APEX-101",
                item_name="Enterprise Laptop",
                item_category="Laptops",
                quantity=200,
                unit_price=Decimal("7100.00"),
                total_price=Decimal("1420000.00"),
                currency="INR",
                expected_delivery_days=7,
                actual_delivery_days=7,
                warranty_months=36,
                delivered_on_time=True,
                quality_rating=Decimal("4.8"),
                purchase_date=date(2026, 2, 10),
            ),
            PurchaseHistory(
                vendor_id=technova.id,
                po_number="PO-TN-201",
                item_name="Business Laptop",
                item_category="Laptops",
                quantity=150,
                unit_price=Decimal("6800.00"),
                total_price=Decimal("1020000.00"),
                currency="INR",
                expected_delivery_days=10,
                actual_delivery_days=12,
                warranty_months=24,
                delivered_on_time=False,
                quality_rating=Decimal("4.1"),
                purchase_date=date(2026, 1, 15),
                notes="2-day courier delay",
            ),
        ]
    )
    await session.commit()


async def _make_test_env(
    tmp_path: Path,
    *,
    extract_llm: FakeExtractionLLM,
    analysis_llm: FakeAnalysisLLM,
):
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'day3.db').as_posix()}"
    engine = create_async_engine(db_url, echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    storage = LocalStorageService(tmp_path / "uploads")
    settings = Settings(
        app_env="test",
        database_url=db_url,
        storage_dir=tmp_path / "uploads",
        enable_postgres_checkpointer=False,
        log_level="WARNING",
        jwt_secret_key="test-jwt-secret-key-at-least-32-chars-long!",
        retry_base_backoff_seconds=0.0,
        retry_max_backoff_seconds=0.0,
    )
    checkpointer = InMemorySaver()
    app = create_app()

    async def override_db():
        async with factory() as s:
            yield s

    app.dependency_overrides[get_db_session] = override_db
    app.dependency_overrides[get_bg_session_factory] = lambda: factory
    app.dependency_overrides[get_storage_service] = lambda: storage
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_extraction_llm] = lambda: extract_llm
    app.dependency_overrides[get_analysis_llm] = lambda: analysis_llm
    app.dependency_overrides[get_vector_store] = lambda: FakeVectorStore()
    app.dependency_overrides[get_embedding_provider] = lambda: FakeEmbedder()
    app.dependency_overrides[get_checkpointer] = lambda: checkpointer

    async with factory() as s:
        await _seed_vendors_and_pos(s)
        s.add_all(
            [
                User(
                    email="analyst@procureai.demo",
                    full_name="Priya Sharma",
                    hashed_password=hash_password("AnalystDemo123!"),
                    role="analyst",
                    is_active=True,
                ),
                User(
                    email="manager@procureai.demo",
                    full_name="Vikram Mehta",
                    hashed_password=hash_password("ManagerDemo123!"),
                    role="procurement_manager",
                    is_active=True,
                ),
                User(
                    email="admin@procureai.demo",
                    full_name="Ananya Rao",
                    hashed_password=hash_password("AdminDemo123!"),
                    role="admin",
                    is_active=True,
                ),
            ]
        )
        await s.commit()

    return app, engine, factory, checkpointer


async def _auth_headers(
    factory: async_sessionmaker[AsyncSession],
    role: str = "analyst",
) -> dict[str, str]:
    from sqlalchemy import select

    settings = Settings(
        app_env="test",
        jwt_secret_key="test-jwt-secret-key-at-least-32-chars-long!",
    )
    async with factory() as s:
        user = (await s.execute(select(User).where(User.role == role))).scalar_one()
    token, _ = create_access_token(user=user, settings=settings)
    return {"Authorization": f"Bearer {token}"}


async def _upload_three_laptop_quotes(client: AsyncClient) -> str:
    files = [
        ("files", (name, (SAMPLE_DIR / name).read_bytes(), "application/octet-stream"))
        for name in (
            "vendor_a_apex_500_laptops.pdf",
            "vendor_b_technova_500_laptops.xlsx",
            "vendor_c_vertex_500_laptops.docx",
        )
    ]
    resp = await client.post("/api/v1/quotations/upload", files=files)
    assert resp.status_code == 201
    return resp.json()["request_id"]


async def test_analyze_end_to_end_with_audit_log_and_negotiation_intent(tmp_path: Path) -> None:
    from httpx import ASGITransport

    app, engine, factory, checkpointer = await _make_test_env(
        tmp_path,
        extract_llm=FakeExtractionLLM(_default_payloads()),
        analysis_llm=FakeAnalysisLLM(
            intent=IntentClassification(
                intent="compare_and_negotiate",
                negotiation_requested=True,
                reasoning="User requested negotiation email.",
                source="llm",
            )
        ),
    )
    try:
        headers = await _auth_headers(factory, "analyst")
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers=headers,
        ) as client:
            req_id = await _upload_three_laptop_quotes(client)

            start = await client.post(
                "/api/v1/procurement/analyze",
                json={
                    "request_id": req_id,
                    "user_query": "Compare quotations and draft a negotiation email.",
                },
            )
            assert start.status_code == 202
            run_id = start.json()["id"]

            # BackgroundTasks executes before response finishes in ASGITransport.
            status_resp = await client.get(f"/api/v1/procurement/{run_id}/status")
            assert status_resp.status_code == 200
            assert status_resp.json()["status"] == "awaiting_approval"
            assert status_resp.json()["approval_status"] == "pending_approval"
            assert status_resp.json()["intent"] == "compare_and_negotiate"
            assert status_resp.json()["negotiation_requested"] is True
            assert status_resp.json()["degraded"] is False

            res = await client.get(f"/api/v1/procurement/{run_id}/result")
            assert res.status_code == 200
            body = res.json()
            assert body["recommendation"]["recommended_vendor_code"] == "VND-A-APEX"
            assert body["recommendation"]["runner_up_vendor_code"] == "VND-B-TECHNOVA"
            assert (
                body["recommendation"]["day4_next_action"]
                == "negotiation_agent_and_hitl_approval"
            )
            assert body["recommendation"]["narrative_status"] == "generated"
            assert body["negotiation_strategy"] is not None
            assert body["negotiation_email"]["requires_human_send"] is True
            assert body["review"]["passed"] is True
            assert len(body["negotiation_revisions"]) == 1

            tool_names = [t["tool_name"] for t in body["tool_calls"]]
            assert "extract_quotation_document" in tool_names
            assert "get_vendor_purchase_history_sql" in tool_names
            assert "search_policy_documents" in tool_names
            assert "search_vendor_history" in tool_names
            assert "calculate_vendor_scores" in tool_names
            assert "calculate_negotiation_targets" in tool_names
            assert "validate_recommendation" in tool_names
            assert "check_evidence" in tool_names
            assert "check_email_policy_compliance" in tool_names

            # Checkpoint persisted under thread_id == run_id.
            cp = await checkpointer.aget({"configurable": {"thread_id": run_id}})
            assert cp is not None

            # List RFQ runs returns the paused run.
            runs = await client.get(f"/api/v1/procurement-requests/{req_id}/runs")
            assert runs.status_code == 200
            assert len(runs.json()) == 1
            assert runs.json()[0]["status"] == "awaiting_approval"
            assert runs.json()[0]["recommended_vendor_code"] == "VND-A-APEX"
    finally:
        await engine.dispose()


async def test_graceful_degradation_when_analysis_llm_fails(tmp_path: Path) -> None:
    from httpx import ASGITransport

    app, engine, factory, _ = await _make_test_env(
        tmp_path,
        extract_llm=FakeExtractionLLM(_default_payloads()),
        analysis_llm=FakeAnalysisLLM(
            intent=AnalysisLLMError("timeout", code="LLM_TIMEOUT"),
            narrative=AnalysisLLMError("timeout", code="LLM_TIMEOUT"),
            negotiation=AnalysisLLMError("timeout", code="LLM_TIMEOUT"),
            review=AnalysisLLMError("timeout", code="LLM_TIMEOUT"),
        ),
    )
    try:
        headers = await _auth_headers(factory, "analyst")
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers=headers,
        ) as client:
            req_id = await _upload_three_laptop_quotes(client)
            start = await client.post(
                "/api/v1/procurement/analyze",
                json={
                    "request_id": req_id,
                    "user_query": "Please compare and prepare a negotiation email.",
                },
            )
            assert start.status_code == 202
            run_id = start.json()["id"]

            res = await client.get(f"/api/v1/procurement/{run_id}/result")
            body = res.json()
            assert body["status"] == "awaiting_approval"
            assert body["degraded"] is True
            assert body["intent"] == "compare_and_negotiate"  # Rule fallback worked
            assert body["recommendation"]["recommended_vendor_code"] == "VND-A-APEX"
            assert body["recommendation"]["narrative_status"] == "degraded_fallback"
            assert body["negotiation_email"]["source"] == "degraded_fallback"
            assert body["review"]["review_source"] == "degraded_fallback"
            assert len(body["errors"]) == 4
    finally:
        await engine.dispose()


async def test_partial_extraction_failure_continues_with_remaining_quotes(tmp_path: Path) -> None:
    from httpx import ASGITransport

    payloads: dict[str, LLMQuotationPayload | Exception] = dict(_default_payloads())
    payloads["vendor_c_vertex_500_laptops.docx"] = ExtractionLLMError(
        "Simulated Gemini timeout",
        code="LLM_API_ERROR",
    )

    app, engine, factory, _ = await _make_test_env(
        tmp_path,
        extract_llm=FakeExtractionLLM(payloads),
        analysis_llm=FakeAnalysisLLM(),
    )
    try:
        headers = await _auth_headers(factory, "analyst")
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers=headers,
        ) as client:
            req_id = await _upload_three_laptop_quotes(client)
            start = await client.post(
                "/api/v1/procurement/analyze",
                json={"request_id": req_id, "user_query": "Compare all laptop quotes."},
            )
            assert start.status_code == 202
            run_id = start.json()["id"]

            body = (await client.get(f"/api/v1/procurement/{run_id}/result")).json()
            assert body["status"] == "awaiting_approval"
            assert body["degraded"] is True
            assert body["recommendation"]["recommended_vendor_code"] == "VND-A-APEX"
            assert len(body["scores"]) == 3
            failed_score = next(
                s for s in body["scores"] if s["extraction_status"] == "extraction_failed"
            )
            assert failed_score["eligible_for_award"] is False
    finally:
        await engine.dispose()


async def test_all_extractions_failed_halts_cleanly_after_document_agent(tmp_path: Path) -> None:
    from httpx import ASGITransport

    payloads: dict[str, LLMQuotationPayload | Exception] = {
        k: ExtractionLLMError("Simulated outage", code="LLM_API_ERROR")
        for k in _default_payloads()
    }
    app, engine, factory, _ = await _make_test_env(
        tmp_path,
        extract_llm=FakeExtractionLLM(payloads),
        analysis_llm=FakeAnalysisLLM(),
    )
    try:
        headers = await _auth_headers(factory, "analyst")
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers=headers,
        ) as client:
            req_id = await _upload_three_laptop_quotes(client)
            start = await client.post(
                "/api/v1/procurement/analyze",
                json={"request_id": req_id, "user_query": "Compare all laptop quotes."},
            )
            assert start.status_code == 202
            run_id = start.json()["id"]

            body = (await client.get(f"/api/v1/procurement/{run_id}/result")).json()
            assert body["status"] == "failed"
            assert body["current_node"] == "document_agent"
            assert body["recommendation"] is None
            tool_names = [t["tool_name"] for t in body["tool_calls"]]
            assert "calculate_vendor_scores" not in tool_names
    finally:
        await engine.dispose()


async def test_conflict_when_analysis_run_already_running_for_rfq(tmp_path: Path) -> None:
    from httpx import ASGITransport

    app, engine, factory, _ = await _make_test_env(
        tmp_path,
        extract_llm=FakeExtractionLLM(_default_payloads()),
        analysis_llm=FakeAnalysisLLM(),
    )
    try:
        headers = await _auth_headers(factory, "analyst")
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers=headers,
        ) as client:
            req_id = await _upload_three_laptop_quotes(client)

            async with factory() as s:
                s.add(
                    AnalysisRun(
                        id=uuid.uuid4(),
                        request_id=uuid.UUID(req_id),
                        user_query="In-flight run",
                        status="running",
                    )
                )
                await s.commit()

            resp = await client.post(
                "/api/v1/procurement/analyze",
                json={"request_id": req_id, "user_query": "Trigger duplicate run"},
            )
            assert resp.status_code == 409
            assert resp.json()["error"]["code"] == "CONFLICT"
    finally:
        await engine.dispose()
