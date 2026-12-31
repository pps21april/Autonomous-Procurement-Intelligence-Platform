# ProcureAI — Technical Interview Preparation Guide

Use these structured, concise answers grounded in **actual code in this repository**.

---

### 1. Why did you choose LangGraph instead of CrewAI or a plain chain?
- **Stateful cyclic graphs:** Our workflow isn't strictly linear — the Quality Reviewer can loop back to the Negotiation Agent on a competitor leak (`auto_retry_recommended`), and a human manager can loop back via `request_changes` up to 3 times.
- **First-class checkpointing & HITL:** `AsyncPostgresSaver` persists state after every node, and `interrupt()` / `Command(resume=...)` pauses execution durably across restarts until a manager approves or rejects.
- **Explicit control:** Conditional edges keep routing deterministic and auditable (e.g., halting cleanly when zero usable quotations exist, or skipping negotiation when `intent == "compare_only"`).

### 2. How do agents communicate with each other?
- Through a shared `TypedDict` (`ProcurementState` in `app/agents/state.py`).
- Each node reads only the slice it needs and returns partial dict updates for its own fields.
- Append-only audit logs (`tool_calls`, `errors`, `negotiation_history`) use `Annotated[list[dict], operator.add]` reducers so concurrent or retried updates never clobber prior records.

### 3. How do you prevent hallucinations (especially around prices and vendor history)?
Four layers of defense:
1. **Deterministic Python for all math:** Line-item/grand-total checks (`extraction_service.py`), safe AST Excel formula evaluation (`document_parser.py`), weighted scoring & weight re-normalization (`evaluation_tools.py`), and discount bands (`negotiation_tools.py`).
2. **Strict Pydantic structured outputs:** All LLM outputs are validated against schemas (`LLMQuotationPayload`, `IntentClassification`, `EvaluationNarrative`, `NegotiationPackageLLM`, `ReviewLLMOutput`) where missing fields stay `null` rather than being guessed.
3. **Explicit missing-data handling:** When vendor history is absent, `Research Agent` reports it explicitly and `Evaluation Agent` re-normalizes remaining weights to 100% instead of inventing a score.
4. **Automated Quality Reviewer (`review_tools.py`):** Verifies winner alignment, checks cited `PO-...` references against SQL history, scans outbound emails for competitor names/price leaks (including Indian lakh shorthand like `33L` / `33,00,000`), and flags autonomous-send claims.

### 4. How do you handle agent or LLM failures in production?
- **Error classification (`app/core/resilience.py`):** Separates `transient` errors (timeouts, 429/5xx, DB connection blips) from `permanent` errors (invalid payloads, auth failures).
- **Bounded retries + timeouts:** Exponential backoff with jitter retries only transient errors, bounded by `TRANSIENT_MAX_RETRIES` and per-tool/node timeouts.
- **Graceful degradation:** If the LLM is unavailable during intent routing, narrative writing, negotiation drafting, or review, nodes emit an audited `AgentError` and fall back to deterministic rule/template outputs with `degraded=true`.
- **Checkpoint recovery:** `POST /api/v1/procurement/{run_id}/retry` (admin-only) resumes a failed run from its last saved LangGraph checkpoint without re-running completed nodes. On server restart, startup recovery marks orphaned `queued`/`running` runs as `failed` (`SERVER_RESTART_INTERRUPTED`).

### 5. Why use both SQL and RAG (ChromaDB) here?
- **SQL (PostgreSQL):** Best for exact structured aggregations — historical PO unit prices, exact on-time delivery %, average quality rating, active/inactive status, and ISO flags. You never want semantic search calculating an average price.
- **RAG (ChromaDB + Sentence Transformers):** Best for unstructured policy retrieval (`approval_thresholds.md`, `vendor_compliance_sla.md`, `negotiation_guidelines.md`) and free-text PO notes (e.g., *"repeated SLA breaches"*, *"charger mismatch replaced in 48h"*).
- Both are abstracted behind protocols (`VectorStore`, `EmbeddingProvider`) so Qdrant/pgvector or managed Chroma HTTP can drop in cleanly.

### 6. How do you control permissions and prevent unauthorized AI actions?
- **Authentication:** `PyJWT` HS256 Bearer tokens + `Argon2` password hashing (`pwdlib`).
- **RBAC with Separation of Duties:** Analysts can upload/analyze, **only `procurement_manager`** can approve/reject/request changes (identity extracted from JWT, never request body), and **only `admin`** can reindex ChromaDB, retry failed runs, or manage users.
- **Tool-level & policy guardrails:** Negotiation agents **cannot send emails or issue POs** — every draft has `requires_human_send=true` and pauses at LangGraph `interrupt()`.

### 7. How do you handle concurrent requests safely?
- Async FastAPI + `AsyncSession` (`asyncpg`) throughout.
- `409 Conflict` guard prevents two concurrent active analyses on the same RFQ.
- SHA-256 checksum deduplication on upload (`uq_quotations_request_checksum`) makes retries idempotent.
- Per-node telemetry (`node_executions`) writes in isolated short-lived committed transactions so failures never lose audit logs.

### 8. How do you evaluate agent quality?
- Built a **18-scenario golden benchmark** (`data/eval/scenarios.json`) executed via `app/services/eval_service.py` / `uv run python -m scripts.run_eval`.
- Measures real outcomes across: sample PDF/XLSX/DOCX parsing, extraction field accuracy, intent routing, Top-1 winner & exact ranking, policy/hard-gate enforcement, tool success rate, PO evidence grounding (zero hallucinated POs), competitor-leak compliance, HITL workflow completion, fault recovery, and p50/p95 latency.
- Supports `--mode offline` (deterministic CI gate, zero API cost) and `--mode live` (real Gemini + ChromaDB + LangSmith).
- Publish **only measured numbers** from `reports/eval_summary.md` — never guessed claims.

### 9. How do you optimize LLM cost and latency?
- Use a single fast/cheap model (`gemini-3.5-flash-lite`) with role-specific prompts and structured schemas rather than heavy models for every node.
- **Idempotent extraction caching:** `extract_quotation` skips already-extracted quotations unless `force_extract=true`.
- **Conditional routing:** Skip Negotiation Agent completely on `compare_only` requests.
- **Deterministic offloading:** Scoring, math verification, target bands, and leak scanning cost zero tokens and run in milliseconds.

### 10. How would you scale this to thousands of RFQs/day?
- Run stateless FastAPI API replicas behind a load balancer.
- Move background graph execution from `BackgroundTasks` to a durable worker queue (Celery / ARQ / Temporal) with horizontal autoscaling.
- Swap `LocalStorageService` → S3/MinIO and embedded ChromaDB → Qdrant/pgvector/Chroma server.
- Add PostgreSQL read replicas, connection pooling (PgBouncer), OpenTelemetry/LangSmith alerting on latency & fallback rate, and tenant-scoped RBAC.

---

## Tough Follow-Up Questions to Expect
- *"What happens if an Excel file has formulas with no cached values?"* → `document_parser.py` runs a **safe AST-based formula evaluator** (cell refs, ranges, `+ - * /`, `SUM`) instead of `eval()`.
- *"What if a vendor submits a USD quote alongside INR quotes?"* → Rather than silently guessing an FX rate, `evaluation_tools.py` flags `currency_mismatch`, excludes it from relative price comparison, and marks it ineligible for automated award.
- *"What if all submitted vendors are inactive?"* → Graph routes straight to `finalize_report` with `recommended_vendor_code=null`, zero crashes, and zero hallucinated recommendations.
- *"What if the LLM ignores your confidentiality prompt and leaks a competitor price?"* → The deterministic Reviewer scans outbound text for competitor vendor names, codes, and exact/formatted/lakh-shorthand prices, flags a blocking warning, and triggers an automatic retry.
