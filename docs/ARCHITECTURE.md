# ProcureAI — System Architecture & Engineering Design

This document captures the production-oriented architecture of **ProcureAI**, built across 7 days with **FastAPI**, **LangGraph**, **PostgreSQL 16**, **ChromaDB**, **Sentence Transformers**, **Gemini**, **ReportLab**, **Streamlit**, and **Docker**.

## 1. High-Level System Architecture

```mermaid
flowchart TD
    User["Procurement Manager / Analyst / Admin"] --> UI["Streamlit Dashboard (:8501)"]
    UI -->|"JWT Bearer REST API"| API["FastAPI Backend (:8000)"]

    subgraph Backend["FastAPI Modular Backend"]
        API --> Auth["JWT Auth & RBAC Middleware"]
        Auth --> Routes["Versioned REST Routes (/api/v1/*)"]
        Routes --> Services["Domain Services (Extraction, RAG, Report, Auth, Eval)"]
        Routes --> Orch["LangGraph Stateful Orchestrator"]
    end

    Orch --> Checkpoints["AsyncPostgresSaver (Checkpoints)"]
    Services --> PG[("PostgreSQL 16 (Vendors, POs, RFQs, Runs, Telemetry)")]
    Services --> Chroma[("ChromaDB (Policies & Vendor History Vectors)")]
    Services --> Storage["StorageService (Local / S3-ready)"]
    Orch --> Tools["Audited StructuredTool Registry"]
    Orch --> LLM["Gemini 3.5 Flash-Lite (Structured Outputs)"]
    Orch -.->|"Opt-in tags & metadata"| LS["LangSmith Observability"]
    Services --> PDF["ReportLab Executive PDF & Markdown Report"]
```

## 2. Stateful Multi-Agent LangGraph Workflow

Every analysis run maps 1:1 to a LangGraph `thread_id` (`analysis_runs.id`). Nodes read from and emit partial updates to `ProcurementState` (with `operator.add` reducers on `tool_calls`, `errors`, and `negotiation_history` so nodes never overwrite each other's audit trails).

```mermaid
flowchart LR
    S(["START"]) --> Sup["Supervisor Agent<br/>(Hybrid Intent Router)"]
    Sup --> Doc["Document Agent<br/>(Parse + LLM Extract + Validate)"]
    Doc -->|"usable == 0"| E(["END"])
    Doc -->|"usable > 0"| Res["Research Agent<br/>(SQL POs + ChromaDB RAG)"]
    Res --> Eval["Evaluation Agent<br/>(Deterministic Scoring + Narrative)"]
    Eval -->|"no eligible vendor"| Fin["Finalize Report"]
    Eval -->|"compare_only"| Rev["Quality Reviewer Agent"]
    Eval -->|"compare_and_negotiate"| Neg["Negotiation Agent<br/>(Targets + Draft Email)"]
    Neg --> Rev
    Rev -->|"blocking leak (auto_retry <= 1)"| Neg
    Rev -->|"passed / retry exhausted"| HITL["Human Approval<br/>(LangGraph interrupt)"]
    HITL -->|"request_changes (<= 3)"| Neg
    HITL -->|"approve / reject"| Fin
    Fin --> E
```

## 3. Human-in-the-Loop (HITL) Interrupt & Recovery Sequence

```mermaid
sequenceDiagram
    participant Analyst
    participant API as FastAPI Backend
    participant Graph as LangGraph + PostgresSaver
    participant Manager as Procurement Manager
    participant Admin

    Analyst->>API: POST /api/v1/procurement/analyze
    API-->>Analyst: 202 Accepted (run_id)
    API->>Graph: astream(initial_state, thread_id=run_id)
    Graph->>Graph: supervisor -> doc -> research -> eval -> neg -> review
    Graph-->>API: GraphInterrupt (awaiting_approval)
    Note over Graph: Checkpoint persisted in PostgreSQL

    Manager->>API: POST /api/v1/procurement/{run_id}/request-changes
    API->>Graph: astream(Command(resume={action: request_changes}))
    Graph->>Graph: negotiation_agent (rev 2) -> reviewer -> interrupt()

    Manager->>API: POST /api/v1/procurement/{run_id}/approve
    API->>Graph: astream(Command(resume={action: approve}))
    Graph->>Graph: finalize_report -> END (status=completed)

    Note over Admin,Graph: If a node crashed mid-run:
    Admin->>API: POST /api/v1/procurement/{run_id}/retry
    API->>Graph: astream(None, thread_id=run_id)
    Graph-->>API: Resumes from last saved checkpoint
```

## 4. Core Engineering Decisions

### 4.1 Deterministic Business Logic vs. LLM Reasoning
LLMs never compute prices, taxes, weighted scores, discount bands, or approval authority tiers.
- **Deterministic Python (`app/tools/`):**
  - Safe AST-based Excel formula evaluation (`document_parser.py`).
  - Line-item & grand-total arithmetic verification (INR 1.00 tolerance).
  - Weighted vendor scoring formula: `S = 0.4P + 0.2D + 0.15W + 0.15H + 0.1C` with automatic **weight re-normalization to 100%** when historical data is missing.
  - Hard-gating of deactivated vendors (e.g., `VND-G-LEGACYIT`) and exclusion of mismatched currencies (no silent FX guessing).
  - Approval threshold lookup (`approval_thresholds.md`), negotiation discount bands (`negotiation_guidelines.md`), and regex/token-based competitor-leak detection (`review_tools.py`).
- **Gemini LLM (Structured Outputs via Pydantic):**
  - Unstructured quotation field extraction (`LLMQuotationPayload`).
  - Supervisor intent classification (`compare_only` vs `compare_and_negotiate`) with deterministic keyword fallback.
  - Grounded executive recommendation narrative, negotiation email drafting, and qualitative compliance review — each strictly instructed never to invent PO numbers or alter deterministic winners.

### 4.2 Security & Separation of Duties (RBAC)
- Passwords hashed with **Argon2** (`pwdlib[argon2]`).
- Stateless **HS256 JWT** tokens (`PyJWT`) with enforced `>=32`-char secret in `staging`/`production`.
- Separation of duties:
  - `analyst`: upload quotations, extract, search RAG, trigger analyses, view reports.
  - `procurement_manager`: **only role** allowed to call `/approve`, `/reject`, and `/request-changes`. Actor identity comes strictly from the JWT (never from request body).
  - `admin`: **only role** allowed to reindex ChromaDB, retry failed runs from checkpoints, and manage users.

### 4.3 Reliability, Failure Recovery & Observability
- **Error classification (`app/core/resilience.py`):** distinguishes `transient` (timeouts, HTTP 429/5xx, DB connection errors) from `permanent` errors.
- **Bounded retries & timeouts:** exponential backoff with jitter on transient errors only; qualitative LLM nodes fall back gracefully (`degraded=true`) so business evaluation still completes.
- **Persistent checkpoint resume:** `AsyncPostgresSaver` persists graph state after every super-step. On restart, startup recovery marks orphaned `queued`/`running` runs as `failed` (`SERVER_RESTART_INTERRUPTED`, `transient`) so admins can resume via `POST /api/v1/procurement/{run_id}/retry`.
- **Telemetry:** normalized `node_executions` table + `tool_calls` JSON audit + structured JSON stdout logs correlated by `request_id`, `run_id`, and `node_name` + opt-in **LangSmith** tags/metadata (`app/core/observability.py`).

## 5. Production Scaling Roadmap (Beyond Day 7 MVP)
1. **Durable Worker Queue:** Replace FastAPI `BackgroundTasks` with Celery / ARQ / Temporal backed by Redis or PostgreSQL so worker pods scale independently of API pods.
2. **Object Storage & Remote Vector DB:** Swap `LocalStorageService` for S3/MinIO and embedded `ChromaVectorStore` for managed Chroma HTTP / Qdrant / pgvector behind the existing protocols.
3. **Authentication Hardening:** Add refresh tokens, OIDC/SSO integration, and per-tenant RFQ isolation.
4. **Live Evaluation in CI:** Run `--mode offline` on every PR and scheduled `--mode live` evaluations tracked in LangSmith datasets to catch prompt/model regressions.
5. **Async Rate Limiting & Cost Controls:** Response caching keyed by SHA-256 checksum (`force_extract=false` already skips duplicate LLM extraction) and per-route token budgets.

## 6. Key File Map

| Concern | Files |
| --- | --- |
| FastAPI app & lifecycle | [main.py](file:///app/main.py), [config.py](file:///app/core/config.py) |
| LangGraph orchestration | [orchestrator.py](file:///app/agents/orchestrator.py), [state.py](file:///app/agents/state.py) |
| Deterministic tools | [evaluation_tools.py](file:///app/tools/evaluation_tools.py), [negotiation_tools.py](file:///app/tools/negotiation_tools.py), [review_tools.py](file:///app/tools/review_tools.py) |
| Extraction & RAG | [document_parser.py](file:///app/services/document_parser.py), [extraction_service.py](file:///app/services/extraction_service.py), [retrieval_service.py](file:///app/services/retrieval_service.py) |
| Observability & resilience | [observability.py](file:///app/core/observability.py), [resilience.py](file:///app/core/resilience.py), [logging.py](file:///app/core/logging.py) |
| Evaluation benchmark | [eval_service.py](file:///app/services/eval_service.py), [run_eval.py](file:///scripts/run_eval.py), [scenarios.json](file:///data/eval/scenarios.json) |
| Reporting & dashboard | [report_service.py](file:///app/services/report_service.py), [dashboard.py](file:///frontend/dashboard.py) |
