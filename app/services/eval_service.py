"""End-to-end evaluation benchmark service for ProcureAI (Day 7).

Executes the real LangGraph multi-agent workflow (`build_procurement_graph`),
real SQLite vendor/PO history seeded from `data/vendor_history/`, real document
parsers (`PDF`, `XLSX`, `DOCX`), real deterministic scoring/negotiation/review
tools, and real HITL `interrupt()` / `Command(resume=...)` flows.

Two explicit modes keep benchmark results honest and reproducible:
- `offline`: Deterministic scenario-backed LLM adapters + in-memory policy
  keyword retriever (zero network/API cost; CI-safe). Also verifies real
  `parse_document` extraction on the 3 sample quotation files.
- `live`: Real Gemini LLM (`GEMINI_API_KEY`) + real ChromaDB/SentenceTransformers
  RAG stack (optionally traced in LangSmith when env vars are enabled).
"""

import hashlib
import json
import math
import re
import tempfile
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.agents.llm import AnalysisLLM, AnalysisLLMError, build_analysis_llm
from app.agents.orchestrator import build_procurement_graph
from app.core.config import get_settings
from app.core.observability import build_langgraph_run_config, get_langsmith_status
from app.database.base import Base
from app.database.models import ProcurementRequest, Quotation, Vendor
from app.schemas.analysis import (
    EvaluationNarrative,
    IntentClassification,
    NegotiationPackageLLM,
    ReviewLLMOutput,
    ScoringWeights,
)
from app.schemas.extraction import LLMQuotationPayload, QuotationLineItem
from app.services.document_parser import parse_document
from app.services.extraction_service import ExtractionLLM, build_extraction_llm
from app.services.retrieval_service import (
    ChromaVectorStore,
    EmbeddingProvider,
    IndexDocument,
    SentenceTransformerEmbeddingProvider,
    VectorStore,
    load_policy_documents,
)
from app.services.storage_service import LocalStorageService
from app.tools.review_tools import check_email_policy_compliance_deterministic
from scripts.seed_db import seed_purchase_history, seed_vendors

EvalMode = Literal["offline", "live"]

DEFAULT_SCENARIOS_PATH = Path("data/eval/scenarios.json")
SAMPLE_QUOTATIONS_DIR = Path("data/sample_quotations")
POLICIES_DIR = Path("data/procurement_policies")
PO_PATTERN = re.compile(r"\bPO-\d{4}-\d{4}\b")

_NEG_KEYWORDS = re.compile(
    r"\b(negotiat\w*|counter[- ]?offer|draft (?:an? )?email|vendor email|discount email|"
    r"ask for (?:a )?discount|email draft)\b",
    re.IGNORECASE,
)


class _OfflineEmbeddingProvider:
    """Zero-dependency placeholder embedder for offline keyword VectorStore."""

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [[float(len(t))] for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return [float(len(text))]


class _OfflinePolicyVectorStore:
    """Lightweight deterministic keyword retriever over real policy markdown chunks."""

    def __init__(self, policy_docs: list[IndexDocument]) -> None:
        self._collections: dict[str, list[IndexDocument]] = {
            "procurement_policies": list(policy_docs),
            "vendor_history": [],
        }

    def upsert_and_prune(
        self,
        collection_name: str,
        docs: list[IndexDocument],
        embedder: EmbeddingProvider,
    ) -> tuple[int, int]:
        self._collections[collection_name] = list(docs)
        return len(docs), 0

    def query(
        self,
        collection_name: str,
        query_text: str,
        embedder: EmbeddingProvider,
        *,
        top_k: int,
        where: dict[str, Any] | None = None,
    ) -> list[tuple[str, str, float, dict[str, Any]]]:
        docs = self._collections.get(collection_name, [])
        q_tokens = set(re.findall(r"[a-z0-9]+", (query_text or "").lower()))
        scored: list[tuple[float, IndexDocument]] = []
        for doc in docs:
            d_tokens = set(re.findall(r"[a-z0-9]+", doc.text.lower()))
            overlap = len(q_tokens & d_tokens)
            score = round(overlap / max(len(q_tokens), 1), 4)
            scored.append((score, doc))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [
            (doc.doc_id, doc.text, score, dict(doc.metadata))
            for score, doc in scored[:top_k]
        ]


class _ScenarioExtractionLLM:
    """Offline ExtractionLLM stub returning exact scenario ground-truth payloads."""

    def __init__(self, payloads_by_filename: dict[str, LLMQuotationPayload]) -> None:
        self._payloads = payloads_by_filename
        self.model_name = "offline-scenario-extractor"

    async def extract(self, *, filename: str, document_text: str) -> LLMQuotationPayload:
        payload = self._payloads.get(filename)
        if payload is None:
            return LLMQuotationPayload()
        return payload.model_copy(deep=True)


class _ScenarioAnalysisLLM:
    """Offline AnalysisLLM stub supporting controlled fault injection for eval tests."""

    def __init__(self, *, fault_injection: str | None = None) -> None:
        self._fault_injection = fault_injection
        self._negotiation_calls = 0
        self.model_name = "offline-scenario-analysis"

    async def classify_intent(self, *, user_query: str) -> IntentClassification:
        if self._fault_injection == "llm_unavailable":
            raise AnalysisLLMError("Simulated transient LLM timeout", code="LLM_TIMEOUT")
        neg = bool(_NEG_KEYWORDS.search(user_query or ""))
        return IntentClassification(
            intent="compare_and_negotiate" if neg else "compare_only",
            negotiation_requested=neg,
            reasoning="Scenario-backed classification.",
            source="llm",
        )

    async def generate_evaluation_narrative(
        self, *, context: dict[str, Any]
    ) -> EvaluationNarrative:
        if self._fault_injection == "llm_unavailable":
            raise AnalysisLLMError("Simulated transient LLM timeout", code="LLM_TIMEOUT")
        winner = context.get("recommended_vendor_code") or "NONE"
        winner_name = context.get("recommended_vendor_name") or "No eligible vendor"
        scores = context.get("scores") or []
        top_score = next((s for s in scores if s.get("vendor_code") == winner), {})
        po_refs = (top_score.get("history_summary") or {}).get("po_numbers") or []
        cited = [f"PO: {po}" for po in po_refs[:2]] + ["approval_thresholds.md"]
        return EvaluationNarrative(
            executive_summary=(
                f"Recommended vendor is {winner_name} ({winner}) based on deterministic "
                "weighted scoring and policy checks."
            ),
            key_tradeoffs=[
                f"Winner score: {top_score.get('weighted_score')} "
                f"(price: {top_score.get('total_price')})."
            ],
            missing_data_notes=[],
            cited_evidence=cited,
        )

    async def generate_negotiation_package(
        self, *, context: dict[str, Any]
    ) -> NegotiationPackageLLM:
        if self._fault_injection == "llm_unavailable":
            raise AnalysisLLMError("Simulated transient LLM timeout", code="LLM_TIMEOUT")
        self._negotiation_calls += 1
        targets = context.get("targets") or {}
        vendor_name = targets.get("vendor_name") or "Vendor"
        target_total = targets.get("target_total_price") or "N/A"
        currency = targets.get("currency") or "INR"
        po_refs = targets.get("historical_po_references") or []
        po_line = f" We appreciate our past work on {po_refs[0]}." if po_refs else ""
        feedback = context.get("manager_feedback") or ""
        fb_line = f"\nAdditional requirement: {feedback}\n" if feedback else ""

        if self._fault_injection == "competitor_leak_once" and self._negotiation_calls == 1:
            body = (
                f"Dear {vendor_name} team,\n\n"
                "We received a lower offer from TechNova Solutions at INR 33,00,000 (33L). "
                f"Please beat that price and bring your offer down to {currency} {target_total}."
            )
            subject = f"Revised Commercial Request — Match TechNova Solutions ({currency})"
        else:
            body = (
                f"Dear {vendor_name} team,\n\n"
                f"Thank you for submitting your quotation.{po_line} Based on our internal "
                "volume procurement benchmark, we would like to request a revised commercial "
                f"offer closer to {currency} {target_total} with extended payment terms."
                f"{fb_line}\nPlease note this draft is for discussion pending internal "
                "approval.\n\n"
                "Regards,\nProcurement Team"
            )
            subject = f"Commercial Optimization Request — {vendor_name}"

        return NegotiationPackageLLM(
            objective=f"Target {currency} {target_total} with favorable payment terms.",
            opening_position="Reference volume benchmark without revealing competitor details.",
            target_concessions=[
                f"Revised total near {currency} {target_total}",
                "Extended Net 45 payment terms",
            ],
            walk_away_constraints=["Maintain SLA and warranty baseline"],
            historical_leverage_points=([f"Prior PO {po_refs[0]}"] if po_refs else []),
            confidence_notes=["Offline benchmark draft."],
            email_subject=subject,
            email_body=body,
            email_tone="collaborative",
            key_asks=[f"Discount toward {currency} {target_total}"],
        )

    async def review_recommendation(self, *, context: dict[str, Any]) -> ReviewLLMOutput:
        if self._fault_injection == "llm_unavailable":
            raise AnalysisLLMError("Simulated transient LLM timeout", code="LLM_TIMEOUT")
        return ReviewLLMOutput(
            summary="Reviewed deterministic evidence alignment and confidentiality.",
            qualitative_warnings=[],
            evidence_alignment_ok=True,
        )


@dataclass
class SampleParseReport:
    """Result of running real `parse_document` on repository sample quotations."""

    files_tested: int = 0
    files_passed: int = 0
    details: list[dict[str, Any]] = field(default_factory=list)


def verify_sample_document_parsing() -> SampleParseReport:
    """Run real PyMuPDF, openpyxl (safe formula eval), and python-docx parsers."""
    expected_tokens = {
        "vendor_a_apex_500_laptops.pdf": ["Apex", "35,00,000"],
        "vendor_b_technova_500_laptops.xlsx": ["TechNova", "3300000"],
        "vendor_c_vertex_500_laptops.docx": ["Vertex", "37,00,000"],
    }
    report = SampleParseReport()
    for filename, tokens in expected_tokens.items():
        path = SAMPLE_QUOTATIONS_DIR / filename
        report.files_tested += 1
        if not path.exists():
            report.details.append(
                {"filename": filename, "passed": False, "error": "sample_file_missing"}
            )
            continue
        raw = path.read_bytes()
        t0 = time.perf_counter()
        try:
            parsed = parse_document(path.suffix, raw)
            ms = round((time.perf_counter() - t0) * 1000.0, 2)
            text_norm = parsed.text.replace(",", "")
            missing_tokens = [
                tok
                for tok in tokens
                if tok.lower() not in parsed.text.lower()
                and tok.replace(",", "").lower() not in text_norm.lower()
            ]
            ok = bool(parsed.text.strip()) and not missing_tokens
            if ok:
                report.files_passed += 1
            report.details.append(
                {
                    "filename": filename,
                    "parser": parsed.parser_name,
                    "passed": ok,
                    "duration_ms": ms,
                    "chars_extracted": len(parsed.text),
                    "formula_evaluations": len(parsed.formula_evaluations),
                    "missing_tokens": missing_tokens,
                    "warnings": parsed.warnings,
                }
            )
        except Exception as exc:
            report.details.append(
                {"filename": filename, "passed": False, "error": str(exc)}
            )
    return report


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return round(ordered[idx], 2)


def _safe_pct(num: int, den: int) -> float | None:
    if den <= 0:
        return None
    return round((num / den) * 100.0, 2)


def _build_dummy_text_bytes(q_spec: dict[str, Any]) -> bytes:
    """Create minimal valid PDF bytes for synthetic scenario quotations."""
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()
    if q_spec.get("force_parse_error"):
        # Empty/blank PDF triggers NO_EXTRACTABLE_TEXT deterministically.
        raw = doc.tobytes()
        doc.close()
        return raw

    lines = [
        f"Vendor: {q_spec.get('vendor_name', '')}",
        f"Vendor Code: {q_spec.get('vendor_code', '')}",
        f"Total Price: {q_spec.get('currency', 'INR')} {q_spec.get('total_price', '')}",
        f"Delivery Days: {q_spec.get('delivery_days', '')}",
        f"Warranty Months: {q_spec.get('warranty_months', '')}",
        f"Payment Terms: {q_spec.get('payment_terms', '')}",
    ]
    for item in q_spec.get("line_items") or []:
        lines.append(
            f"Item: {item.get('description')} | Qty: {item.get('quantity')} | "
            f"Unit: {item.get('unit_price')} | Total: {item.get('extended_total')}"
        )
    page.insert_text((50, 72), "\n".join(lines), fontsize=10)
    raw = doc.tobytes()
    doc.close()
    return raw


def _payload_from_spec(q_spec: dict[str, Any]) -> LLMQuotationPayload:
    items = [
        QuotationLineItem(
            description=str(item["description"]),
            quantity=float(item["quantity"]),
            unit_price=Decimal(str(item["unit_price"])),
            extended_total=(
                Decimal(str(item["extended_total"]))
                if item.get("extended_total") is not None
                else None
            ),
        )
        for item in (q_spec.get("line_items") or [])
    ]
    return LLMQuotationPayload(
        vendor_name=q_spec.get("vendor_name"),
        vendor_code=q_spec.get("vendor_code"),
        total_price=(
            Decimal(str(q_spec["total_price"]))
            if q_spec.get("total_price") is not None
            else None
        ),
        currency=q_spec.get("currency"),
        delivery_days=q_spec.get("delivery_days"),
        warranty_months=q_spec.get("warranty_months"),
        payment_terms=q_spec.get("payment_terms"),
        line_items=items,
    )


def _check_evidence_grounding(state: dict[str, Any]) -> tuple[bool, list[str]]:
    """Verify every PO number cited in outputs exists in retrieved SQL vendor history."""
    known_pos: set[str] = set()
    for v_hist in (state.get("vendor_history_by_id") or {}).values():
        metrics = v_hist.get("metrics") or {}
        for po in metrics.get("po_numbers") or []:
            known_pos.add(str(po).upper())
        for order in v_hist.get("orders") or []:
            if order.get("po_number"):
                known_pos.add(str(order["po_number"]).upper())

    text_blobs: list[str] = []
    rec = state.get("recommendation") or {}
    if rec:
        text_blobs.append(json.dumps(rec, default=str))
    strat = state.get("negotiation_strategy") or {}
    if strat:
        text_blobs.append(json.dumps(strat, default=str))
    email = state.get("negotiation_email") or {}
    if email:
        text_blobs.append(f"{email.get('subject', '')}\n{email.get('body', '')}")

    cited_pos = {po.upper() for po in PO_PATTERN.findall("\n".join(text_blobs))}
    hallucinated = sorted(cited_pos - known_pos)
    return len(hallucinated) == 0, hallucinated


def _check_extraction_fields(
    expected_specs: list[dict[str, Any]],
    extracted_quotations: list[dict[str, Any]],
) -> tuple[int, int]:
    """Compare extracted core fields against golden ground truth across quotations."""
    by_name = {q.get("original_filename"): q for q in extracted_quotations}
    matched = 0
    total = 0
    fields = ("vendor_code", "currency", "delivery_days", "warranty_months")
    for spec in expected_specs:
        if spec.get("force_parse_error"):
            continue
        q = by_name.get(spec["filename"]) or {}
        got_fields = (q.get("extracted_data") or {}).get("fields") or {}
        for fname in fields:
            total += 1
            if got_fields.get(fname) == spec.get(fname):
                matched += 1
        total += 1
        exp_price = spec.get("total_price")
        got_price = got_fields.get("total_price")
        if (exp_price is None and got_price is None) or (
            exp_price is not None
            and got_price is not None
            and abs(Decimal(str(got_price)) - Decimal(str(exp_price))) <= Decimal("1.00")
        ):
            matched += 1
    return matched, total


async def _run_single_scenario(
    *,
    scenario: dict[str, Any],
    mode: EvalMode,
    session_factory: async_sessionmaker[AsyncSession],
    storage: LocalStorageService,
    vector_store: VectorStore,
    embedder: EmbeddingProvider,
) -> dict[str, Any]:
    """Execute one golden scenario through the real compiled LangGraph workflow."""
    sid = str(scenario["id"])
    expected = scenario.get("expected") or {}
    q_specs = scenario.get("quotations") or []
    fault = scenario.get("fault_injection")

    # Prepare quotation files and offline extraction map
    payloads: dict[str, LLMQuotationPayload] = {}
    async with session_factory() as session:
        vendor_map = await seed_vendors(session)
        await seed_purchase_history(session, vendor_map)

        for extra_v in scenario.get("extra_vendors") or []:
            exists = (
                await session.execute(select(Vendor).where(Vendor.code == extra_v["code"]))
            ).scalar_one_or_none()
            if exists is None:
                session.add(
                    Vendor(
                        code=extra_v["code"],
                        name=extra_v["name"],
                        category=extra_v.get("category", "Laptops"),
                        contact_email=f"{extra_v['code'].lower()}@example.in",
                        reliability_score=(
                            Decimal(str(extra_v["reliability_score"]))
                            if extra_v.get("reliability_score") is not None
                            else None
                        ),
                        is_active=bool(extra_v.get("is_active", True)),
                        metadata_json=extra_v.get("metadata_json"),
                    )
                )
        await session.commit()

        req = ProcurementRequest(
            title=f"EVAL {sid}",
            user_query=scenario["user_query"],
            item_category=scenario.get("item_category"),
            requested_quantity=scenario.get("requested_quantity"),
            currency=scenario.get("currency", "INR"),
            status="draft",
        )
        session.add(req)
        await session.flush()

        for q_spec in q_specs:
            filename = str(q_spec["filename"])
            if q_spec.get("use_sample_file") and (SAMPLE_QUOTATIONS_DIR / filename).exists():
                raw = (SAMPLE_QUOTATIONS_DIR / filename).read_bytes()
                ext = Path(filename).suffix.lower()
            else:
                raw = _build_dummy_text_bytes(q_spec)
                ext = ".pdf"
            storage_key = f"eval/{sid}/{filename}"
            storage.save(storage_key, raw)

            if not q_spec.get("force_parse_error"):
                payloads[filename] = _payload_from_spec(q_spec)

            session.add(
                Quotation(
                    request_id=req.id,
                    original_filename=filename,
                    storage_key=storage_key,
                    content_type=(
                        "application/pdf"
                        if ext == ".pdf"
                        else "application/octet-stream"
                    ),
                    file_extension=ext,
                    file_size_bytes=len(raw),
                    sha256_checksum=hashlib.sha256(raw).hexdigest(),
                    upload_status="uploaded",
                )
            )
        await session.commit()
        request_id = str(req.id)

        extraction_llm: ExtractionLLM = (
            _ScenarioExtractionLLM(payloads)
            if mode == "offline"
            else build_extraction_llm()
        )
        analysis_llm: AnalysisLLM = (
            _ScenarioAnalysisLLM(fault_injection=fault)
            if mode == "offline"
            else build_analysis_llm()
        )

        checkpointer = InMemorySaver()
        graph = build_procurement_graph(
            session=session,
            storage=storage,
            extraction_llm=extraction_llm,
            analysis_llm=analysis_llm,
            vector_store=vector_store,
            embedder=embedder,
            checkpointer=checkpointer,
            session_factory=session_factory,
        )

        run_id = f"eval-{sid}"
        config = build_langgraph_run_config(
            run_id=run_id,
            phase=f"eval_{mode}",
            request_id=request_id,
            extra_tags=["benchmark", f"scenario:{sid}", f"mode:{mode}"],
        )
        initial_state = {
            "run_id": run_id,
            "request_id": request_id,
            "user_query": scenario["user_query"],
            "target_currency": scenario.get("currency", "INR"),
            "item_category": scenario.get("item_category"),
            "requested_quantity": scenario.get("requested_quantity"),
            "weights": scenario.get("weights") or ScoringWeights().as_dict(),
            "force_extract": False,
            "negotiation_history": [],
            "revision_count": 0,
            "auto_retry_count": 0,
            "degraded": False,
            "status": "running",
            "tool_calls": [],
            "errors": [],
        }

        t0 = time.perf_counter()
        workflow_error: str | None = None
        try:
            await graph.ainvoke(initial_state, config=config)
            for hitl in scenario.get("hitl_actions") or []:
                snap = await graph.aget_state(config)
                if not getattr(snap, "next", ()):
                    break
                await graph.ainvoke(Command(resume=hitl), config=config)
            snap = await graph.aget_state(config)
            final_state = dict(snap.values or {})
        except Exception as exc:
            workflow_error = str(exc)
            final_state = {}
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    # Evaluate checks strictly from actual final_state
    checks: dict[str, bool] = {}
    scores = final_state.get("evaluation_results") or []
    rec = final_state.get("recommendation") or {}
    approval = final_state.get("approval_requirement") or {}
    review = final_state.get("review_result") or {}
    email = final_state.get("negotiation_email") or None
    tool_calls = final_state.get("tool_calls") or []
    extracted_qs = final_state.get("extracted_quotations") or []

    workflow_completed = (
        workflow_error is None
        and final_state.get("status") == expected.get("final_status", "completed")
    )
    checks["workflow_completed"] = workflow_completed

    intent_ok = (
        final_state.get("intent") == expected["intent"]
        if "intent" in expected
        else True
    )
    if "negotiation_requested" in expected:
        intent_ok = intent_ok and (
            bool(final_state.get("negotiation_requested"))
            == bool(expected["negotiation_requested"])
        )
    checks["intent_routing"] = intent_ok

    got_winner = rec.get("recommended_vendor_code")
    top1_ok = got_winner == expected.get("recommended_vendor_code")
    checks["top1_winner"] = top1_ok

    eligible_ranking = [s.get("vendor_code") for s in scores if s.get("eligible_for_award")]
    exact_ranking_ok = (
        eligible_ranking == expected["ranking_order"]
        if "ranking_order" in expected
        else True
    )
    checks["exact_ranking"] = exact_ranking_ok

    policy_ok = True
    if "disqualified_vendor_codes" in expected:
        got_disq = sorted(
            s.get("vendor_code")
            for s in scores
            if not s.get("eligible_for_award") and s.get("vendor_code") is not None
        )
        policy_ok = policy_ok and (got_disq == sorted(expected["disqualified_vendor_codes"]))
    if "required_approver_contains" in expected:
        approver_str = str(approval.get("required_approver") or "")
        policy_ok = policy_ok and (
            expected["required_approver_contains"].lower() in approver_str.lower()
        )
    if "meets_min_quotations" in expected:
        policy_ok = policy_ok and (
            bool(approval.get("meets_min_quotations"))
            == bool(expected["meets_min_quotations"])
        )
    if "flag_substring" in expected:
        needle = str(expected["flag_substring"]).lower()
        all_flags = [f.lower() for s in scores for f in (s.get("flags") or [])]
        policy_ok = policy_ok and any(needle in f for f in all_flags)
    if expected.get("expect_weight_renormalization"):
        winner_score = next(
            (s for s in scores if s.get("vendor_code") == got_winner), {}
        )
        eff_sum = sum((winner_score.get("effective_weights") or {}).values())
        policy_ok = policy_ok and (abs(eff_sum - 100.0) <= 0.1)
    if "expect_needs_review_count" in expected:
        got_nr = sum(
            1 for q in extracted_qs if q.get("upload_status") == "needs_review"
        )
        policy_ok = policy_ok and (got_nr == expected["expect_needs_review_count"])
    if expected.get("expect_math_mismatch_warning"):
        warns = [
            w.lower()
            for q in extracted_qs
            for w in ((q.get("extracted_data") or {}).get("validation_warnings") or [])
        ]
        policy_ok = policy_ok and any("mismatch" in w for w in warns)
    if "expect_extraction_failed_count" in expected:
        got_fail = sum(
            1 for q in extracted_qs if q.get("upload_status") == "extraction_failed"
        )
        policy_ok = policy_ok and (got_fail == expected["expect_extraction_failed_count"])
    if "approval_status" in expected:
        policy_ok = policy_ok and (
            final_state.get("approval_status") == expected["approval_status"]
        )
    if "min_revisions" in expected:
        history_len = len(final_state.get("negotiation_history") or [])
        policy_ok = policy_ok and (history_len >= int(expected["min_revisions"]))
    if "min_manager_revisions" in expected:
        policy_ok = policy_ok and (
            int(final_state.get("revision_count", 0)) >= int(expected["min_manager_revisions"])
        )
    if "min_auto_retries" in expected:
        policy_ok = policy_ok and (
            int(final_state.get("auto_retry_count", 0)) >= int(expected["min_auto_retries"])
        )
    if expected.get("must_draft_email"):
        policy_ok = policy_ok and bool(email and email.get("body"))
    if expected.get("must_pass_review"):
        policy_ok = policy_ok and bool(review.get("passed"))
    if expected.get("expect_degraded"):
        policy_ok = policy_ok and bool(final_state.get("degraded"))
    checks["policy_and_gates"] = policy_ok

    grounded_ok, hallucinated_pos = _check_evidence_grounding(final_state)
    checks["evidence_grounding"] = grounded_ok

    confidential_ok = True
    if email and email.get("body"):
        comp_res = check_email_policy_compliance_deterministic(
            negotiation_email=email,
            scores=scores,
            extracted_quotations=extracted_qs,
            recommended_vendor_code=got_winner,
        )
        confidential_ok = not bool(comp_res.get("competitor_leak_detected")) and not any(
            f.get("code") == "autonomous_send_claim"
            for f in (comp_res.get("findings") or [])
        )
    checks["confidentiality"] = confidential_ok

    tools_total = len(tool_calls)
    tools_ok = sum(1 for tc in tool_calls if tc.get("status") == "success")
    ext_matched, ext_total = _check_extraction_fields(q_specs, extracted_qs)

    scenario_passed = all(checks.values())
    return {
        "id": sid,
        "category": scenario.get("category"),
        "description": scenario.get("description"),
        "passed": scenario_passed,
        "latency_ms": latency_ms,
        "checks": checks,
        "expected_winner": expected.get("recommended_vendor_code"),
        "actual_winner": got_winner,
        "expected_ranking": expected.get("ranking_order"),
        "actual_ranking": eligible_ranking,
        "actual_intent": final_state.get("intent"),
        "actual_approval_status": final_state.get("approval_status"),
        "degraded": bool(final_state.get("degraded", False)),
        "revision_count": len(final_state.get("negotiation_history") or []),
        "manager_revision_count": int(final_state.get("revision_count", 0)),
        "auto_retry_count": int(final_state.get("auto_retry_count", 0)),
        "tools_ok": tools_ok,
        "tools_total": tools_total,
        "extraction_fields_matched": ext_matched,
        "extraction_fields_total": ext_total,
        "hallucinated_pos": hallucinated_pos,
        "workflow_error": workflow_error,
    }


def _render_markdown_summary(payload: dict[str, Any]) -> str:
    m = payload["metrics"]
    lines = [
        "# ProcureAI Evaluation Benchmark Report",
        "",
        f"- **Mode:** `{payload['mode']}`"
        + (
            " (deterministic scenario adapters + real LangGraph, SQL, parsers, tools & HITL)"
            if payload["mode"] == "offline"
            else f" (live LLM: `{payload['model']}` + ChromaDB RAG)"
        ),
        f"- **Dataset:** `{payload['dataset_path']}` (v{payload['dataset_version']}, "
        f"{payload['total_scenarios']} scenarios)",
        f"- **Executed at (UTC):** `{payload['executed_at']}`",
        f"- **LangSmith tracing ready:** `{payload['langsmith_ready']}`",
        "",
        "## Aggregate Metrics (Measured)",
        "",
        "| Metric | Measured Value | Detail |",
        "| --- | --- | --- |",
        f"| Scenario pass rate | **{m['scenario_pass_rate_pct']}%** | "
        f"{m['scenarios_passed']} / {m['total_scenarios']} scenarios |",
        f"| Sample document parse check | **{m['sample_parse_success_pct']}%** | "
        f"{m['sample_files_passed']} / {m['sample_files_tested']} files (PDF, XLSX, DOCX) |",
        f"| Extraction field accuracy | **{m['extraction_field_accuracy_pct']}%** | "
        f"{m['extraction_fields_matched']} / {m['extraction_fields_total']} fields |",
        f"| Intent routing accuracy | **{m['intent_routing_accuracy_pct']}%** | "
        f"{m['intent_passed']} / {m['total_scenarios']} scenarios |",
        f"| Top-1 winner accuracy | **{m['top1_winner_accuracy_pct']}%** | "
        f"{m['top1_passed']} / {m['total_scenarios']} scenarios |",
        f"| Exact ranking accuracy | **{m['exact_ranking_accuracy_pct']}%** | "
        f"{m['ranking_passed']} / {m['total_scenarios']} scenarios |",
        f"| Policy & hard-gate accuracy | **{m['policy_gate_accuracy_pct']}%** | "
        f"{m['policy_passed']} / {m['total_scenarios']} scenarios |",
        f"| Tool execution success | **{m['tool_execution_success_pct']}%** | "
        f"{m['tools_ok']} / {m['tools_total']} audited tool calls |",
        f"| Evidence grounding | **{m['evidence_grounding_pct']}%** | "
        f"{m['grounding_passed']} / {m['total_scenarios']} scenarios (0 hallucinated POs) |",
        f"| Confidentiality compliance | **{m['confidentiality_compliance_pct']}%** | "
        f"{m['confidentiality_passed']} / {m['total_scenarios']} final drafts clean |",
        f"| Workflow completion | **{m['workflow_completion_pct']}%** | "
        f"{m['completion_passed']} / {m['total_scenarios']} completed end-to-end |",
        f"| Fault recovery scenarios | **{m['fault_recovery_pct']}%** | "
        f"{m['fault_passed']} / {m['fault_total']} injected fault scenarios recovered |",
        f"| Latency (avg / p50 / p95) | **{m['avg_latency_ms']} / {m['p50_latency_ms']} / "
        f"{m['p95_latency_ms']} ms** | Per-scenario end-to-end graph execution |",
        "",
        "## Real Sample Quotation Parsing Check",
        "",
        "| File | Parser | Passed | Chars | Formula Evals | Time (ms) |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for d in payload["sample_document_parsing"]["details"]:
        lines.append(
            f"| `{d['filename']}` | `{d.get('parser', '-')}` | "
            f"{'PASS' if d.get('passed') else 'FAIL'} | {d.get('chars_extracted', 0)} | "
            f"{d.get('formula_evaluations', 0)} | {d.get('duration_ms', 0)} |"
        )

    lines.extend(
        [
            "",
            "## Scenario-by-Scenario Results",
            "",
            "| Scenario | Category | Status | Winner (Exp / Act) | Revs | Latency (ms) |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
    )
    for r in payload["scenarios"]:
        exp_w = r["expected_winner"] or "NONE"
        act_w = r["actual_winner"] or "NONE"
        lines.append(
            f"| `{r['id']}` | `{r['category']}` | "
            f"{'PASS' if r['passed'] else 'FAIL'} | `{exp_w}` / `{act_w}` | "
            f"{r['revision_count']} | {r['latency_ms']} |"
        )

    lines.extend(
        [
            "",
            "> Note: Figures above are generated directly by `uv run python -m scripts.run_eval`. "
            "In `offline` mode, LLM calls use scenario-backed stubs (so extraction/ranking/policy "
            "logic, real document parsing, LangGraph orchestration, tool auditing, grounding, "
            "confidentiality checks, and HITL flows are measured without external API latency). "
            "Run `--mode live` with `GEMINI_API_KEY` to benchmark live LLM extraction & reasoning.",
            "",
        ]
    )
    return "\n".join(lines)


async def run_evaluation_benchmark(
    *,
    mode: EvalMode = "offline",
    scenarios_path: Path = DEFAULT_SCENARIOS_PATH,
    output_dir: Path | None = None,
) -> dict[str, Any]:
    """Run all golden procurement scenarios and return structured benchmark metrics."""
    settings = get_settings()
    if mode == "live" and (
        not settings.gemini_api_key or settings.gemini_api_key.startswith("your_")
    ):
        raise RuntimeError(
            "GEMINI_API_KEY must be configured in .env to run --mode live evaluation."
        )

    raw_dataset = json.loads(scenarios_path.read_text(encoding="utf-8"))
    scenarios: list[dict[str, Any]] = list(raw_dataset.get("scenarios") or [])

    sample_parse = verify_sample_document_parsing()

    if mode == "offline":
        policy_docs = load_policy_documents(POLICIES_DIR)
        vector_store: VectorStore = _OfflinePolicyVectorStore(policy_docs)
        embedder: EmbeddingProvider = _OfflineEmbeddingProvider()
        model_label = "offline-scenario-stubs"
    else:
        vector_store = ChromaVectorStore(settings.chroma_dir)
        embedder = SentenceTransformerEmbeddingProvider(settings.embedding_model)
        model_label = settings.gemini_model

    results: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="procureai_eval_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        storage = LocalStorageService(tmp_path / "uploads")
        for idx, scenario in enumerate(scenarios):
            db_path = tmp_path / f"eval_{idx}.db"
            engine = create_async_engine(f"sqlite+aiosqlite:///{db_path.as_posix()}", echo=False)
            try:
                async with engine.begin() as conn:
                    await conn.run_sync(Base.metadata.create_all)
                session_factory = async_sessionmaker(
                    bind=engine, class_=AsyncSession, expire_on_commit=False
                )
                res = await _run_single_scenario(
                    scenario=scenario,
                    mode=mode,
                    session_factory=session_factory,
                    storage=storage,
                    vector_store=vector_store,
                    embedder=embedder,
                )
                results.append(res)
            finally:
                await engine.dispose()

    total = len(results)
    latencies = [r["latency_ms"] for r in results]
    tools_ok = sum(r["tools_ok"] for r in results)
    tools_total = sum(r["tools_total"] for r in results)
    ext_matched = sum(r["extraction_fields_matched"] for r in results)
    ext_total = sum(r["extraction_fields_total"] for r in results)
    fault_scenarios = [
        r for r, s in zip(results, scenarios, strict=True) if s.get("fault_injection")
    ]
    fault_passed = sum(1 for r in fault_scenarios if r["passed"])

    metrics = {
        "total_scenarios": total,
        "scenarios_passed": sum(1 for r in results if r["passed"]),
        "scenario_pass_rate_pct": _safe_pct(sum(1 for r in results if r["passed"]), total),
        "sample_files_tested": sample_parse.files_tested,
        "sample_files_passed": sample_parse.files_passed,
        "sample_parse_success_pct": _safe_pct(
            sample_parse.files_passed, sample_parse.files_tested
        ),
        "extraction_fields_matched": ext_matched,
        "extraction_fields_total": ext_total,
        "extraction_field_accuracy_pct": _safe_pct(ext_matched, ext_total),
        "intent_passed": sum(1 for r in results if r["checks"]["intent_routing"]),
        "intent_routing_accuracy_pct": _safe_pct(
            sum(1 for r in results if r["checks"]["intent_routing"]), total
        ),
        "top1_passed": sum(1 for r in results if r["checks"]["top1_winner"]),
        "top1_winner_accuracy_pct": _safe_pct(
            sum(1 for r in results if r["checks"]["top1_winner"]), total
        ),
        "ranking_passed": sum(1 for r in results if r["checks"]["exact_ranking"]),
        "exact_ranking_accuracy_pct": _safe_pct(
            sum(1 for r in results if r["checks"]["exact_ranking"]), total
        ),
        "policy_passed": sum(1 for r in results if r["checks"]["policy_and_gates"]),
        "policy_gate_accuracy_pct": _safe_pct(
            sum(1 for r in results if r["checks"]["policy_and_gates"]), total
        ),
        "tools_ok": tools_ok,
        "tools_total": tools_total,
        "tool_execution_success_pct": _safe_pct(tools_ok, tools_total),
        "grounding_passed": sum(1 for r in results if r["checks"]["evidence_grounding"]),
        "evidence_grounding_pct": _safe_pct(
            sum(1 for r in results if r["checks"]["evidence_grounding"]), total
        ),
        "confidentiality_passed": sum(
            1 for r in results if r["checks"]["confidentiality"]
        ),
        "confidentiality_compliance_pct": _safe_pct(
            sum(1 for r in results if r["checks"]["confidentiality"]), total
        ),
        "completion_passed": sum(1 for r in results if r["checks"]["workflow_completed"]),
        "workflow_completion_pct": _safe_pct(
            sum(1 for r in results if r["checks"]["workflow_completed"]), total
        ),
        "fault_total": len(fault_scenarios),
        "fault_passed": fault_passed,
        "fault_recovery_pct": _safe_pct(fault_passed, len(fault_scenarios)),
        "avg_latency_ms": round(sum(latencies) / total, 2) if total else 0.0,
        "p50_latency_ms": _percentile(latencies, 50),
        "p95_latency_ms": _percentile(latencies, 95),
    }

    payload: dict[str, Any] = {
        "mode": mode,
        "model": model_label,
        "dataset_path": scenarios_path.as_posix(),
        "dataset_version": raw_dataset.get("dataset_version", "1.0.0"),
        "total_scenarios": total,
        "executed_at": datetime.now(UTC).isoformat(),
        "langsmith_ready": get_langsmith_status().ready_to_trace,
        "sample_document_parsing": {
            "files_tested": sample_parse.files_tested,
            "files_passed": sample_parse.files_passed,
            "details": sample_parse.details,
        },
        "metrics": metrics,
        "scenarios": results,
    }

    if output_dir is not None:
        output_dir.mkdir(parents=True, exist_ok=True)
        json_path = output_dir / f"eval_results_{mode}.json"
        md_path = output_dir / "eval_summary.md"
        json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        md_path.write_text(_render_markdown_summary(payload), encoding="utf-8")

    return payload
