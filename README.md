# ProcureAI – Autonomous Procurement Intelligence Platform

ProcureAI is an AI-powered multi-agent procurement intelligence platform designed to streamline and automate enterprise procurement workflows. Built using Python, FastAPI, LangGraph, and Retrieval-Augmented Generation (RAG), the platform leverages specialized AI agents to analyse vendor quotations, retrieve historical procurement information, evaluate supplier performance, generate purchasing recommendations, and assist with vendor negotiations.

Unlike traditional AI chatbots, ProcureAI uses a stateful, tool-driven agent architecture where specialized agents collaborate to execute complex procurement tasks, interact with databases and external tools, and make evidence-backed recommendations.

## Key Features

- **Multi-Agent Orchestration:** Uses LangGraph to coordinate specialized agents through stateful workflows and conditional execution.
- **Intelligent Document Processing:** Extracts and structures procurement information from PDF, Excel (XLSX), and Word (DOCX) vendor quotations (up to 10 MB per file by default, configured via `MAX_UPLOAD_SIZE_MB` in backend settings and `maxUploadSize` in `.streamlit/config.toml`).
- **RAG-Based Knowledge Retrieval:** Retrieves relevant procurement policies, historical purchase records, and vendor information using semantic search.
- **Automated Vendor Evaluation:** Compares vendors based on pricing, delivery timelines, warranty, historical performance, and compliance using configurable weighted scoring.
- **AI-Powered Negotiation Assistance:** Generates vendor-specific negotiation strategies and professional negotiation email drafts.
- **Human-in-the-Loop Approval:** Incorporates human review and approval checkpoints before executing sensitive procurement actions.
- **Evidence-Based Recommendations:** Provides transparent vendor comparisons, scoring breakdowns, and supporting information.
- **Backend API Integration:** Exposes procurement operations through RESTful APIs using FastAPI.
- **Workflow Reliability:** Supports structured error handling, retry mechanisms, workflow checkpoints, and execution tracking.
- **Agent Observability:** Integrates agent tracing and execution monitoring to inspect workflow behaviour and troubleshoot failures.

## Technology Stack

| Category | Technologies |
|---|---|
| Programming Language | Python |
| Backend | FastAPI |
| Agent Framework | LangGraph |
| LLM | Gemini / OpenAI |
| Data Validation | Pydantic |
| Relational Database | PostgreSQL |
| Vector Database | ChromaDB |
| Embeddings | Sentence Transformers |
| Document Processing | PyMuPDF, OpenPyXL, python-docx |
| Frontend | Streamlit (bundled Manrope font, Plotly) |
| Monitoring | LangSmith |
| Deployment | Docker |

## System Architecture

The platform follows a modular multi-agent architecture consisting of the following specialized agents:

1. **Document Analysis Agent:** Extracts and validates structured information from vendor quotations.
2. **Research Agent:** Retrieves relevant vendor history, procurement policies, and historical purchasing information using RAG.
3. **Vendor Evaluation Agent:** Performs comparative analysis and calculates vendor scores using deterministic business rules.
4. **Negotiation Agent:** Develops negotiation strategies and generates context-aware vendor communication drafts.
5. **Review Agent:** Validates recommendations, checks supporting evidence, and identifies inconsistencies.

A central LangGraph orchestrator manages agent execution, shared workflow state, conditional routing, and human approval checkpoints.

## Example Use Case

A procurement manager uploads multiple vendor quotations for purchasing 500 laptops and requests an evaluation based on pricing, delivery timelines, warranty coverage, and historical vendor performance.

ProcureAI processes the request by:

1. Extracting structured information from uploaded quotations.
2. Retrieving relevant vendor history and procurement policies.
3. Comparing quotations and calculating weighted vendor scores.
4. Identifying the most suitable supplier based on the evaluation criteria.
5. Generating a negotiation strategy and email draft.
6. Requesting human approval before proceeding with sensitive actions.
7. Generating a comprehensive procurement analysis report.

## Running the Application

### 1. Configure Environment Variables

Create a `.env` file from the provided template and set at least your `GEMINI_API_KEY`:

```bash
cp .env.example .env
```

On Windows PowerShell:

```powershell
Copy-Item .env.example .env
```

For staging or production, also replace `JWT_SECRET_KEY` with a strong random secret (at least 32 characters).

---

### 2. Option A: Run with Docker Compose (Recommended)

**Prerequisites:** Docker and Docker Compose.

Build and start PostgreSQL, the FastAPI backend, and the Streamlit frontend:

```bash
docker compose up --build
```

To run in the background (detached mode):

```bash
docker compose up --build -d
```

On startup, the backend container automatically:
1. Waits for PostgreSQL to become healthy.
2. Runs Alembic database migrations (`alembic upgrade head`).
3. Seeds vendors, purchase history, and demo users (`AUTO_SEED_DB=true`).
4. Indexes procurement policies and vendor history into ChromaDB (`AUTO_INDEX_RAG=true`).

To stop the containers:

```bash
docker compose down
```

To stop and remove persisted volumes (database, uploads, vector store, and model cache):

```bash
docker compose down -v
```

---

### 3. Option B: Run Locally (Without Docker)

**Prerequisites:**
- Python `>= 3.12`
- [`uv`](https://docs.astral.sh/uv/) package manager
- A running PostgreSQL 16 instance matching `DATABASE_URL` in `.env` (default: `postgresql+asyncpg://procureai:procureai_dev_password@localhost:5432/procureai`)

**Step 1: Install dependencies**

```bash
uv sync --group frontend
```

*(Optionally include `--group dev` to install test and lint tooling such as `pytest` and `ruff`.)*

**Step 2: Run database migrations**

```bash
uv run alembic upgrade head
```

**Step 3: Seed initial data and demo users (idempotent)**

```bash
uv run python -m scripts.seed_db
```

**Step 4: Index procurement policies and vendor history into ChromaDB**

```bash
uv run python -m scripts.index_rag
```

**Step 5: Start the FastAPI backend**

```bash
uv run uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

**Step 6: Start the Streamlit frontend** (in a separate terminal)

```bash
uv run streamlit run frontend/dashboard.py --server.port 8501
```

*(By default the frontend connects to `API_BASE_URL=http://localhost:8000`.)*

---

### Service URLs

| Service | URL |
|---|---|
| Streamlit Dashboard | http://localhost:8501 |
| FastAPI Backend | http://localhost:8000 |
| Interactive API Docs (Swagger) | http://localhost:8000/docs |
| Health Check | http://localhost:8000/api/v1/health |

### Dashboard Pages & Demo Accounts

The Streamlit dashboard includes 4 pages (**Analysis Studio**, **Runs & History**, **Vendor & Policy Explorer**, and **Admin Panel**) with bundled Manrope `.woff2` fonts copied into the frontend Docker image (`frontend/assets/fonts/` + `.streamlit/config.toml`).

When `SHOW_DEMO_LOGIN=true` (default in local/dev), quick role-switcher buttons authenticate against `POST /api/v1/auth/login`:

| Role | Demo Email | Default Password | Capabilities |
|---|---|---|---|
| Analyst (`analyst`) | `analyst@procureai.demo` | `AnalystDemo123!` | Upload quotations, run analyses, inspect reports |
| Manager (`procurement_manager`) | `manager@procureai.demo` | `ManagerDemo123!` | Approve, reject, or request changes on paused runs |
| Admin (`admin`) | `admin@procureai.demo` | `AdminDemo123!` | Reindex ChromaDB, retry failed runs, manage users |

### Running Tests

```bash
uv sync --group dev
uv run pytest
```

## Project Objective

The primary objective of ProcureAI is to demonstrate how agentic AI, RAG, structured tool calling, and backend engineering can be combined to build reliable, scalable, and business-oriented AI applications.

The project focuses on practical implementation of multi-agent orchestration, intelligent document processing, enterprise data integration, workflow automation, human oversight, and production-oriented AI system design.

---

**Author:** Prashant Pratap Singh
