# ProcureAI — Autonomous Procurement Intelligence Platform

Enterprise AI procurement backend built with **FastAPI**, **Async SQLAlchemy 2.0**, **PostgreSQL 16**, **Alembic**, and **uv** — designed as the foundation for a stateful **LangGraph** multi-agent workflow with RAG, deterministic scoring, negotiation drafting, and human-in-the-loop approval.

## Day 1 Deliverable: Backend Foundation

- **Async FastAPI + Pydantic v2** modular REST API with OpenAPI/Swagger docs (`/docs`)
- **PostgreSQL 16** via Docker Compose + **Alembic** async migrations
- **Core relational schema** (UUID primary keys, UTC audit timestamps, `Numeric(14,2)` money fields, INR-first ISO `currency` column, `JSON`/`JSONB` extraction slot):
  - `procurement_requests` — RFQ grouping for uploaded quotations
  - `vendors` — vendor master directory with reliability metadata
  - `purchase_history` — historical PO records (price, SLA, warranty, quality rating)
  - `quotations` — validated document metadata, SHA-256 checksum, and storage key
- **Hardened multi-file quotation upload (`POST /api/v1/quotations/upload`)**:
  - Allowed formats: `.pdf`, `.xlsx`, `.docx` (max 10 MB per file, configurable)
  - Magic-byte and OOXML ZIP structure validation (`xl/` for XLSX, `word/` for DOCX)
  - All-or-nothing batch validation before writing any file or DB row
  - Path-traversal-safe `StorageService` protocol (`LocalStorageService`, ready to swap for S3/MinIO)
  - Idempotent SHA-256 deduplication per RFQ (`deduplicated: true`, returns `200 OK` on pure retries)
  - Optional `request_id` (auto-creates a draft `ProcurementRequest` when omitted)
- **Observability & Error Handling**:
  - Structured JSON logging on stdout
  - `X-Request-ID` correlation header middleware
  - Consistent JSON error envelope (`{"error": {"code", "message", "request_id", "details"}}`)
- **Sample Datasets & Idempotent Seeder**:
  - 7 vendors (`data/vendor_history/vendors.json`) and 21 historical POs (`data/vendor_history/purchase_history.csv`)
  - 3 generated sample quotations (`data/sample_quotations/`) for the **500 laptops** demo scenario:
    - Vendor A (`Apex Enterprise Systems`, PDF): INR 35,00,000 | 7-day delivery | 36-mo warranty
    - Vendor B (`TechNova Solutions`, XLSX): INR 33,00,000 | 10-day delivery | 24-mo warranty
    - Vendor C (`Vertex Hardware Pvt Ltd`, DOCX): INR 37,00,000 | 15-day delivery | 36-mo warranty

## Day 2 Deliverable: Document Intelligence & RAG

- **Deterministic document parsers (`app/services/document_parser.py`)**:
  - **PDF (`pymupdf`)**: page-by-page text extraction; flags scanned/image-only PDFs explicitly with `NO_EXTRACTABLE_TEXT` (OCR intentionally deferred from MVP).
  - **XLSX (`openpyxl`)**: reads both cached values and formulas, with a **safe AST-based formula evaluator** (cell references, ranges, `+ - * /`, `SUM`) for uncached spreadsheets like `vendor_b_technova_500_laptops.xlsx`. Unsupported formulas are recorded as warnings instead of silently ignored.
  - **DOCX (`python-docx`)**: extracts paragraphs and all tables cleanly.
- **Hybrid extraction & deterministic validation (`app/services/extraction_service.py`)**:
  - Uses `langchain-google-genai` (`gemini-3.5-flash-lite` default, configurable via `GEMINI_MODEL`, Pydantic structured output) behind an `ExtractionLLM` protocol (reusable directly in Day 3 LangGraph agents).
  - Post-extraction Python validator verifies required fields (`vendor_name`, `total_price`, `currency`, `delivery_days`, `warranty_months`, `>=1 line_item`), checks line-item and grand-total arithmetic (₹1.00 tolerance), and auto-links `vendor_id` only on exact `vendor_code` or normalized `vendor_name` match.
  - Explicit status lifecycle persisted in `quotations.extracted_data`: `uploaded` → `extracted` | `needs_review` | `extraction_failed` (no silent hallucinated fallback on LLM errors; idempotent unless `force=true`).
- **Corporate policy documents & ChromaDB RAG (`app/services/retrieval_service.py`)**:
  - Three realistic Markdown policy docs in `data/procurement_policies/` (`approval_thresholds.md`, `vendor_compliance_sla.md`, `negotiation_guidelines.md`), chunked deterministically by heading.
  - Embedded persistent **ChromaDB** (`data/chroma`) behind a `VectorStore` protocol with local **Sentence Transformers** (`all-MiniLM-L6-v2`) behind an `EmbeddingProvider` protocol.
  - Two collections: `procurement_policies` and `vendor_history` (live SQL `vendors` + `purchase_history`), with deterministic IDs, upsert, stale-doc pruning, and metadata filters (`category`, `vendor_code`, `only_active`).

## Day 3 Deliverable: LangGraph Multi-Agent Workflow

- **Stateful LangGraph orchestrator (`app/agents/`)**:
  - `START → supervisor → document_agent → research_agent → evaluation_agent → END` with conditional edges (`negotiation_requested` seam prepared for Day 4's Negotiation Agent + HITL interrupt).
  - Hybrid Supervisor routing: lightweight Gemini intent classifier (`compare_only` vs `compare_and_negotiate`) with deterministic keyword fallback if the LLM fails or is unconfigured (`degraded: true`).
  - Shared `ProcurementState` using `operator.add` reducers for append-only `tool_calls` and `errors` audit trails.
  - Persistent **`AsyncPostgresSaver`** checkpointing (`langgraph-checkpoint-postgres` + `psycopg` v3 alongside `asyncpg`), initialized via `setup()` in FastAPI lifespan; fast SQLite tests swap in `InMemorySaver` via DI.
- **Structured tool registry (`app/tools/`)**:
  - LangChain `StructuredTool` wrappers called deterministically inside nodes with latency/status audit logging: `extract_quotation_document`, `get_vendor_purchase_history_sql`, `search_policy_documents`, `search_vendor_history`, and `calculate_vendor_scores`.
- **Deterministic weighted scoring engine (`app/tools/evaluation_tools.py`)**:
  - Configurable weights (default **40% Price, 20% Delivery, 15% Warranty, 15% Historical Performance, 10% Compliance**).
  - Hard-gates inactive vendors (e.g., `VND-G-LEGACYIT`) even when cheapest, excludes mismatched currencies from relative price scoring (no silent FX guessing), blends live SQL PO stats with `vendor.reliability_score`, and **re-normalizes remaining weights to 100%** when vendor history is missing.
  - Derives approval authority tier from `approval_thresholds.md`, and layers a strictly grounded Gemini narrative (with deterministic fallback when unavailable).
- **Async execution & persistence (`alembic/versions/0002_analysis_runs.py`)**:
  - `analysis_runs` table (`id` doubles as LangGraph `thread_id`) persisted across repeated re-weighted runs, with `409 Conflict` protection when another run is already `queued`/`running` for the same RFQ.
  - Executed via FastAPI `BackgroundTasks` (`202 Accepted` + polling status/result endpoints).

## Day 4 Deliverable: Negotiation Agent, Quality Reviewer & HITL Approval

- **Negotiation Agent (`app/agents/negotiation_agent.py`, `app/tools/negotiation_tools.py`)**: computes deterministic discount bands, target prices, savings, payment terms, and warranty upgrade asks from `negotiation_guidelines.md` and live PO history before drafting a structured strategy + email (never sent autonomously).
- **Quality Reviewer Agent (`app/agents/reviewer_agent.py`, `app/tools/review_tools.py`)**: deterministic validation of winner alignment, PO reference grounding, and outbound email confidentiality (flags competitor name/price leaks and autonomous-send claims with one auto-retry).
- **Human-in-the-Loop Interrupt/Resume (`app/agents/orchestrator.py`, `app/api/approval_routes.py`)**: pauses via LangGraph `interrupt()` and persists `negotiation_revisions` + `approval_decisions` (`alembic/versions/0003_day4_negotiation_hitl.py`) with up to 3 manager modification cycles and finalized Markdown report generation.

## Day 5 Deliverable: Security, RBAC, Reliability & Observability

- **JWT Authentication & Argon2 Hashing (`app/core/security.py`, `app/services/auth_service.py`, `app/api/auth_routes.py`)**:
  - `PyJWT` HS256 Bearer tokens (60-min expiry; `JWT_SECRET_KEY` enforced >=32 chars in `staging`/`production`) and `pwdlib[argon2]` hashing.
  - Endpoints: `POST /api/v1/auth/login`, `GET /api/v1/auth/me`, and admin-only `GET/POST /api/v1/auth/users` + `PATCH /api/v1/auth/users/{id}`.
  - Seeded demo accounts (dev/test only via `scripts/seed_db.py`; configurable via env):
    - `analyst@procureai.demo` (`AnalystDemo123!`) — `analyst`
    - `manager@procureai.demo` (`ManagerDemo123!`) — `procurement_manager`
    - `admin@procureai.demo` (`AdminDemo123!`) — `admin`
- **RBAC with Separation of Duties**:
  - `analyst`, `procurement_manager`, `admin`: RFQ CRUD/extract, vendors read, quotation upload/extract, RAG search, `/procurement/analyze`, `/status`, `/result`, `/report`, `/runs`.
  - **`procurement_manager` only**: `/approve`, `/reject`, `/request-changes` (`actor_name`/`actor_role` derived solely from the authenticated JWT, never spoofed in request bodies).
  - **`admin` only**: `/retrieval/reindex`, `/procurement/{id}/retry`, `/auth/users/*`.
- **Classified Retries, Timeouts & Checkpoint Resume (`app/core/resilience.py`, `app/tools/__init__.py`)**:
  - Distinguishes `transient` (timeouts, 429/5xx, DB connection errors) vs `permanent` failures.
  - Applies configurable tool/node timeouts and exponential backoff with jitter to transient errors only; qualitative LLM nodes retain deterministic degraded fallbacks after retries exhaust.
  - `POST /api/v1/procurement/{run_id}/retry` (`admin`, `202 Accepted`) resumes a failed run from its last saved LangGraph checkpoint without re-running completed nodes.
- **Execution Telemetry & Startup Recovery (`alembic/versions/0004_day5_auth_and_observability.py`)**:
  - Normalized `node_executions` table (per-node `attempt`, `status`, `duration_ms`, `error_class`, `error_message`) plus `retry_count` and `last_error_class` on `analysis_runs`.
  - `run_id` and `node_name` context variables emitted in structured JSON logs alongside `request_id`.
  - FastAPI lifespan startup recovery marks orphaned `queued`/`running` runs as `failed` (`SERVER_RESTART_INTERRUPTED`, `transient`) so admins can resume them via `/retry`.
- **Report Download & CORS**:
  - `GET /api/v1/procurement/{run_id}/report` returns downloadable `text/markdown` on `completed` and `awaiting_approval` runs (draft banner included while awaiting approval).
  - Configurable `CORSMiddleware` via `CORS_ALLOWED_ORIGINS` (ready for Day 6 Streamlit).

## Day 6 Deliverable: Streamlit Dashboard, PDF Report Export & Full Dockerization

- **Executive PDF Report Export (`app/services/report_service.py`, `GET /api/v1/procurement/{run_id}/report?format=pdf`)**:
  - Pure-Python **ReportLab** renderer (zero native OS deps) producing styled A4 PDFs with KPI summary strip, recommendation & cited evidence, vendor comparison table, **embedded native bar chart**, scoring weights transparency, framed negotiation email draft (**Human Send Required**), quality review findings, approval audit trail, node telemetry appendix, INR-safe formatting (`INR 35,00,000.00`), and diagonal **DRAFT — AWAITING APPROVAL** watermark on paused runs.
  - Default `?format=md` preserves backward compatibility with Day 5.
- **Interactive Streamlit Dashboard (`frontend/`)**:
  - Corporate theme (`.streamlit/config.toml`), typed `httpx` client (`frontend/api_client.py`), reusable KPI cards and 7-stage LangGraph pipeline stepper (`frontend/components/ui.py`), and Plotly visualizations (`frontend/components/charts.py`).
  - Sidebar JWT login + optional one-click **Analyst / Manager / Admin** demo role switcher (`SHOW_DEMO_LOGIN=true`, calls real `POST /api/v1/auth/login` to demonstrate RBAC separation of duties live).
  - 4 tabs: **Analysis Studio** (file upload + one-click 500-laptop sample pack loader + live weight sliders + auto-polling stepper + vendor charts + negotiation email + HITL approval/reject/request-changes + PDF/MD download), **Runs & History** (re-weighted run comparison), **Vendor & Policy Explorer** (SQL vendors/POs + live ChromaDB semantic search), and **Admin Panel** (KB reindex, `/retry` from checkpoint, user management).
- **Full-Stack Dockerization (`Dockerfile`, `docker-compose.yml`, `scripts/docker-entrypoint.sh`)**:
  - Single multi-stage `Dockerfile` (`backend` and `frontend` targets) built from frozen `uv.lock`, non-root users, healthchecks, and **CPU-only PyTorch** in `backend` (~1.5–2 GB smaller image).
  - Lean `frontend` dependency group in `pyproject.toml` (`streamlit`, `plotly`, `pandas`, `httpx`) so the dashboard image excludes PyTorch/ChromaDB/LangGraph.
  - Auto-bootstrap entrypoint waits for PostgreSQL, runs `alembic upgrade head` + idempotent `seed_db`, and runs `index_rag` with graceful offline fallback.
  - Persistent named volumes: `postgres_data`, `uploads_data`, `chroma_data`, `hf_cache`.

## Day 7 Deliverable: Evaluation Benchmark, LangSmith Observability & Interview Docs

- **18-scenario golden evaluation benchmark (`data/eval/scenarios.json`, `app/services/eval_service.py`, `scripts/run_eval.py`)**:
  - Exercises the **real compiled LangGraph workflow**, real SQLite vendor/PO history, real document parsers (`PDF`, `XLSX` with safe AST formula evaluation, `DOCX`), real deterministic scoring/negotiation/review tools, real HITL `interrupt()` / `Command(resume=...)` flows, and injected faults (`competitor_leak_once`, `llm_unavailable`).
  - Supports `--mode offline` (reproducible, zero-API CI benchmark) and `--mode live` (real Gemini + ChromaDB RAG).
  - Publishes measured JSON & Markdown reports to `reports/eval_results_offline.json` and [`reports/eval_summary.md`](reports/eval_summary.md).
- **Opt-in LangSmith observability (`app/core/observability.py`, `scripts/verify_langsmith.py`)**:
  - Enriches every LangGraph run (`analyze`, `hitl_resume`, `retry`) with `run_name`, `tags` (`procure-ai`, `env:*`, `phase:*`, `intent:*`, `negotiation:*`), and structured `metadata` (`run_id`, `request_id`, `model`).
  - Secret-free readiness check via `uv run python -m scripts.verify_langsmith`.
- **Interview & Demo Documentation (`docs/`)**:
  - [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — Mermaid system, graph, and HITL recovery diagrams, engineering trade-offs, and scaling roadmap.
  - [`docs/DEMO_SCRIPT.md`](docs/DEMO_SCRIPT.md) — Timed 3–5 minute walkthrough for the 500-laptops scenario (including RBAC switch & PDF export).
  - [`docs/INTERVIEW_GUIDE.md`](docs/INTERVIEW_GUIDE.md) — Structured answers for core AI Engineer & system design interview questions.

### Measured Benchmark Results (`--mode offline`)

Executed via `uv run python -m scripts.run_eval --mode offline` (full breakdown in [`reports/eval_summary.md`](reports/eval_summary.md)):

| Metric | Measured Value | Detail |
| --- | --- | --- |
| Scenario pass rate | **100.0%** | 18 / 18 scenarios |
| Sample document parse check | **100.0%** | 3 / 3 files (PDF, XLSX w/ 3 formula evals, DOCX) |
| Extraction field accuracy | **100.0%** | 175 / 175 fields (offline scenario adapters) |
| Intent routing accuracy | **100.0%** | 18 / 18 scenarios |
| Top-1 winner accuracy | **100.0%** | 18 / 18 scenarios |
| Exact ranking accuracy | **100.0%** | 18 / 18 scenarios |
| Policy & hard-gate accuracy | **100.0%** | 18 / 18 scenarios |
| Tool execution success | **100.0%** | 190 / 190 audited tool calls |
| Evidence grounding | **100.0%** | 18 / 18 scenarios (0 hallucinated POs) |
| Confidentiality compliance | **100.0%** | 18 / 18 final drafts clean |
| Workflow completion | **100.0%** | 18 / 18 completed end-to-end |
| Fault recovery scenarios | **100.0%** | 2 / 2 injected faults recovered |
| Latency (avg / p50 / p95) | **323.12 / 85.25 / 4319.23 ms** | `p95` reflects real backoff retries in fault scenario |

> **Transparency note:** `offline` mode runs the real LangGraph workflow, SQL database, parsers, scoring/negotiation/review tools, and HITL resume loop using scenario-backed LLM stubs so CI stays deterministic and free. To benchmark live Gemini extraction and reasoning (and capture live LangSmith traces), run `uv run python -m scripts.run_eval --mode live` with `GEMINI_API_KEY` set in `.env`.

## Quickstart

### Option A: Full Stack via Docker Compose (Recommended for Demo)
Copy `.env.example` to `.env` and set `GEMINI_API_KEY` (optional — deterministic fallback works without it).
```bash
docker compose up --build
```
- **Streamlit Dashboard:** http://localhost:8501
- **FastAPI Swagger UI:** http://localhost:8000/docs

### Option B: Local Development

### 1. Install dependencies
```bash
uv sync
```

### 2. Start PostgreSQL 16
Copy `.env.example` to `.env` if you don't already have one (do not overwrite an existing `.env` containing your API keys).
```bash
docker compose up -d postgres
```

### 3. Run Alembic migrations
```bash
uv run alembic upgrade head
```

### 4. Seed sample vendors and purchase history (idempotent)
```bash
uv run python -m scripts.seed_db
```

### 5. (Re)generate sample quotation files (PDF, XLSX, DOCX)
```bash
uv run python -m scripts.generate_sample_quotations
```

### 6. Index policies and vendor history into ChromaDB (idempotent)
```bash
uv run python -m scripts.index_rag
```

### 7. Start the API server
```bash
uv run uvicorn app.main:app --reload
```
Open Swagger UI at http://127.0.0.1:8000/docs

### 8. Start the Streamlit dashboard (in a second terminal)
```bash
uv run streamlit run frontend/dashboard.py
```
Open dashboard at http://127.0.0.1:8501

## API Endpoints

| Method | Endpoint | Description |
| --- | --- | --- |
| `GET` | `/api/v1/health` | Service liveness and DB connectivity check (public) |
| `POST` | `/api/v1/auth/login` | Authenticate with email/password and obtain JWT Bearer token (public) |
| `GET` | `/api/v1/auth/me` | Return authenticated user profile |
| `GET/POST/PATCH` | `/api/v1/auth/users` | Admin-only user listing, creation, and role/active updates |
| `POST` | `/api/v1/procurement-requests` | Create a new procurement request (RFQ) |
| `GET` | `/api/v1/procurement-requests` | List RFQs with quotation counts |
| `GET` | `/api/v1/procurement-requests/{id}` | Fetch single RFQ details |
| `POST` | `/api/v1/procurement-requests/{id}/extract` | Batch-extract all quotations for an RFQ (`?force=false`) |
| `GET` | `/api/v1/vendors` | List vendors (filterable by `category`, `is_active`) |
| `GET` | `/api/v1/vendors/{id}` | Fetch vendor details |
| `GET` | `/api/v1/vendors/{id}/purchase-history` | Paginated historical POs for a vendor |
| `POST` | `/api/v1/quotations/upload` | Multi-file upload (PDF/XLSX/DOCX) with SHA-256 deduplication |
| `GET` | `/api/v1/quotations` | List uploaded quotations (filterable by `request_id`, `vendor_id`) |
| `GET` | `/api/v1/quotations/{id}` | Fetch quotation metadata and `extracted_data` |
| `POST` | `/api/v1/quotations/{id}/extract` | Extract structured data & validate a single quotation (`?force=false`) |
| `POST` | `/api/v1/retrieval/search` | Semantic search over `policies`, `vendor_history`, or `both` |
| `POST` | `/api/v1/retrieval/reindex` | Rebuild ChromaDB collections from `.md` policies & live DB (`admin`) |
| `POST` | `/api/v1/procurement/analyze` | Trigger async LangGraph multi-agent analysis (`202 Accepted`, `409` if busy) |
| `GET` | `/api/v1/procurement/{run_id}/status` | Poll execution status, `current_node`, `retry_count`, and errors |
| `GET` | `/api/v1/procurement/{run_id}/result` | Fetch vendor scores, recommendation, drafts, and `node_executions` |
| `GET` | `/api/v1/procurement/{run_id}/report` | Download procurement decision report (`?format=md` default or `?format=pdf`) |
| `POST` | `/api/v1/procurement/{run_id}/approve` | Approve paused run and finalize report (`procurement_manager` only) |
| `POST` | `/api/v1/procurement/{run_id}/reject` | Reject paused run and finalize audit report (`procurement_manager` only) |
| `POST` | `/api/v1/procurement/{run_id}/request-changes` | Request draft revisions asynchronously (`procurement_manager` only) |
| `POST` | `/api/v1/procurement/{run_id}/retry` | Resume failed run from last LangGraph checkpoint (`admin` only) |
| `GET` | `/api/v1/procurement-requests/{id}/runs` | List all analysis runs for an RFQ (compare re-weighted runs) |

## Testing, Evaluation & Linting

Tests run fast against isolated in-memory/temp SQLite (`aiosqlite`) and temporary local storage:
```bash
uv run pytest -v
uv run python -m scripts.run_eval --mode offline
uv run python -m scripts.verify_langsmith
uv run ruff check .
```

*(With `GEMINI_API_KEY` configured, run `uv run python -m scripts.run_eval --mode live` to evaluate live LLM extraction and reasoning.)*

## 7-Day Roadmap

- **Day 1 (Done):** FastAPI backend, PostgreSQL 16 + Alembic, validated upload pipeline, sample data, tests
- **Day 2 (Done):** PDF/XLSX/DOCX extraction pipeline (safe formula eval + Gemini structured output) + ChromaDB RAG indexing & semantic retrieval
- **Day 3 (Done):** LangGraph orchestration (Supervisor, Document, Research, Evaluation agents), typed tool audit logs, deterministic scoring, `analysis_runs` migration, and `AsyncPostgresSaver` checkpointing
- **Day 4 (Done):** Negotiation Agent, Quality Reviewer Agent, HITL `interrupt()`/`resume()`, `negotiation_revisions` + `approval_decisions` migration
- **Day 5 (Done):** JWT auth/RBAC with separation of duties, classified retries & timeouts, `node_executions` telemetry, `run_id` JSON logs, `/retry` checkpoint resume, startup stale-run recovery, `/report` download, CORS
- **Day 6 (Done):** Streamlit dashboard (Analysis Studio, Runs & History, Vendor & Policy Explorer, Admin Panel), executive ReportLab PDF export (`?format=pdf`), multi-stage Dockerization (`backend` + `frontend` + `postgres`)
- **Day 7 (Done):** 18-scenario evaluation benchmark (`offline` + `live`), published measured results, opt-in LangSmith run-config enrichment & check script, architecture diagram, demo script, and interview preparation guide
