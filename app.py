"""ProcureAI — Free Hugging Face Spaces entry point (Gradio SDK, no Docker).

Starts the FastAPI backend on 127.0.0.1:8000 (using Neon/PostgreSQL from
DATABASE_URL), runs Alembic migrations, seeds sample data, indexes ChromaDB,
and exposes the platform through a Gradio web UI on port 7860.
"""

from __future__ import annotations

import atexit
import json
import mimetypes
import os
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

# Disable Gradio's Node.js SSR proxy before importing gradio
# (HF Spaces enables it by default on Gradio 6).
os.environ["GRADIO_SSR_MODE"] = "false"

import gradio as gr  # noqa: E402

_ROOT = Path(__file__).resolve().parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from frontend.api_client import APIError, ProcureAIAPIClient  # noqa: E402

_BACKEND_URL = "http://127.0.0.1:8000"
_HEALTH_URL = f"{_BACKEND_URL}/api/v1/health"
_STARTUP_LOCK = threading.Lock()
_STARTUP_DONE = threading.Event()
_BACKEND_STATE = "idle"  # idle | starting | ready | error
_BACKEND_ERROR: str | None = None
_BACKEND_PROC: subprocess.Popen[bytes] | None = None

DEMO_ACCOUNTS = {
    "Analyst": ("analyst@procureai.demo", os.getenv("DEMO_ANALYST_PASSWORD", "AnalystDemo123!")),
    "Manager": ("manager@procureai.demo", os.getenv("DEMO_MANAGER_PASSWORD", "ManagerDemo123!")),
    "Admin": ("admin@procureai.demo", os.getenv("DEMO_ADMIN_PASSWORD", "AdminDemo123!")),
}
SHOW_DEMO_LOGIN = os.getenv("SHOW_DEMO_LOGIN", "true").strip().lower() in {"1", "true", "yes"}

DEFAULT_QUERY = (
    "Compare these vendor quotations for 500 laptops. Consider price, delivery timeline, "
    "warranty, vendor reliability, and our historical purchasing data. Recommend the best "
    "vendor and prepare a negotiation email."
)


def _is_backend_healthy(timeout: float = 1.5) -> bool:
    try:
        with urllib.request.urlopen(_HEALTH_URL, timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        return False


def _run_step(label: str, cmd: list[str], *, fatal: bool = True) -> None:
    print(f"[hf-gradio] {label}...", flush=True)
    result = subprocess.run(cmd, cwd=str(_ROOT), check=False)
    if result.returncode != 0:
        msg = f"{label} failed with exit code {result.returncode}."
        print(f"[hf-gradio] {msg}", file=sys.stderr, flush=True)
        if fatal:
            raise RuntimeError(msg)


def _shutdown_backend() -> None:
    """Terminate the FastAPI child process cleanly when Gradio exits."""
    global _BACKEND_PROC
    proc = _BACKEND_PROC
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
    finally:
        _BACKEND_PROC = None


atexit.register(_shutdown_backend)


def _start_backend_worker() -> None:
    """Run migrations, seeding, RAG indexing, and launch FastAPI on 127.0.0.1:8000."""
    global _BACKEND_STATE, _BACKEND_ERROR, _BACKEND_PROC
    try:
        if _is_backend_healthy():
            _BACKEND_ERROR = None
            _BACKEND_STATE = "ready"
            return

        database_url = os.environ.get("DATABASE_URL", "").strip()
        if not database_url:
            _BACKEND_ERROR = (
                "DATABASE_URL is not set. Add your Neon PostgreSQL connection string as a "
                "Secret named `DATABASE_URL` in this Space's Settings, then restart the Space."
            )
            _BACKEND_STATE = "error"
            return

        os.environ.setdefault("APP_ENV", "staging")
        os.environ.setdefault("APP_DEBUG", "false")
        os.environ.setdefault("CHECKPOINT_DATABASE_URL", database_url)

        _run_step(
            "Running Alembic migrations",
            [sys.executable, "-m", "alembic", "upgrade", "head"],
        )
        if os.environ.get("AUTO_SEED_DB", "true").strip().lower() in {"1", "true", "yes"}:
            _run_step(
                "Seeding vendors, purchase history, and demo users",
                [sys.executable, "-m", "scripts.seed_db"],
            )
        if os.environ.get("AUTO_INDEX_RAG", "true").strip().lower() in {"1", "true", "yes"}:
            _run_step(
                "Indexing procurement policies & vendor history into ChromaDB",
                [sys.executable, "-m", "scripts.index_rag"],
                fatal=False,
            )

        print("[hf-gradio] Starting FastAPI backend on 127.0.0.1:8000...", flush=True)
        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                "8000",
            ],
            cwd=str(_ROOT),
        )
        _BACKEND_PROC = proc

        for attempt in range(1, 91):
            if _is_backend_healthy(timeout=2.0):
                print(f"[hf-gradio] FastAPI ready (attempt {attempt}).", flush=True)
                _BACKEND_ERROR = None
                _BACKEND_STATE = "ready"
                return
            if proc.poll() is not None:
                _BACKEND_ERROR = f"FastAPI backend exited unexpectedly with code {proc.returncode}."
                _BACKEND_STATE = "error"
                return
            time.sleep(1)

        _BACKEND_ERROR = "FastAPI backend did not become healthy within 90 seconds."
        _BACKEND_STATE = "error"
    except Exception as exc:
        _BACKEND_ERROR = f"Backend startup failed: {exc}"
        _BACKEND_STATE = "error"
    finally:
        _STARTUP_DONE.set()


def start_backend_background() -> None:
    """Kick off backend startup once in a daemon thread so port 7860 binds immediately."""
    global _BACKEND_STATE
    with _STARTUP_LOCK:
        if _BACKEND_STATE in {"starting", "ready", "error"}:
            return
        _BACKEND_STATE = "starting"
        _STARTUP_DONE.clear()
        threading.Thread(
            target=_start_backend_worker,
            name="hf-backend-startup",
            daemon=True,
        ).start()


def ensure_backend_started(wait: bool = True, timeout: float = 120.0) -> str | None:
    """Ensure backend startup has been triggered; optionally wait for completion."""
    start_backend_background()
    if wait and _BACKEND_STATE == "starting":
        _STARTUP_DONE.wait(timeout=timeout)
    if _BACKEND_STATE == "error":
        return _BACKEND_ERROR
    if _BACKEND_STATE == "starting":
        return "FastAPI backend is still starting up. Please try again in a moment."
    return None


def _client(token: str | None = None) -> ProcureAIAPIClient:
    return ProcureAIAPIClient(_BACKEND_URL, token=token)


def _health_status() -> str:
    if _is_backend_healthy():
        try:
            data = _client().health()
            return f"### Backend Status: Healthy\n```json\n{json.dumps(data, indent=2)}\n```"
        except Exception as exc:
            return f"### Backend Status: Unreachable\n{exc}"
    start_backend_background()
    if _BACKEND_STATE == "error":
        return f"### Backend Status: Error\n{_BACKEND_ERROR}"
    if _BACKEND_STATE == "starting":
        return (
            "### Backend Status: Starting...\n"
            "FastAPI backend is initializing (migrations, seeding, RAG indexing). "
            "Click **Refresh Backend Status** in a moment."
        )
    return "### Backend Status: Unreachable\nBackend is not responding yet."


def _login(email: str, password: str) -> tuple[str | None, str]:
    err = ensure_backend_started()
    if err:
        return None, f"Backend not ready: {err}"
    try:
        resp = _client().login(email, password)
        token = resp.get("access_token")
        user = resp.get("user") or {}
        role = user.get("role", "unknown")
        full_name = user.get("full_name", email)
        return token, f"Signed in as **{full_name}** (`{role}`)"
    except APIError as exc:
        return None, f"Login failed: {exc}"


def _use_demo(role: str) -> tuple[str, str]:
    return DEMO_ACCOUNTS[role]


def _run_analysis(
    token: str | None,
    title: str,
    query: str,
    files: list[str] | None,
    use_samples: bool,
) -> tuple[str, str, str]:
    if not token:
        return "", "Please sign in first on the **Sign In** tab.", ""

    client = _client(token)
    upload_payload: list[tuple[str, bytes, str]] = []

    if files:
        for fpath in files:
            p = Path(fpath)
            mime = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
            upload_payload.append((p.name, p.read_bytes(), mime))
    elif use_samples:
        sample_dir = _ROOT / "data" / "sample_quotations"
        if sample_dir.exists():
            for p in sorted(sample_dir.iterdir()):
                if p.suffix.lower() in {".pdf", ".xlsx", ".docx"}:
                    mime = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
                    upload_payload.append((p.name, p.read_bytes(), mime))

    if not upload_payload:
        return "", "Please upload at least one PDF/XLSX/DOCX quotation or enable sample quotations.", ""

    try:
        rfq = client.create_procurement_request(
            title=title.strip() or "Procurement Evaluation",
            user_query=query.strip() or DEFAULT_QUERY,
        )
        request_id = rfq["id"]
        client.upload_quotations(files=upload_payload, request_id=request_id, user_query=query)
        run = client.start_analysis(request_id=request_id, user_query=query)
        run_id = run["run_id"]

        for _ in range(120):
            status_resp = client.get_run_status(run_id)
            status = status_resp.get("status", "")
            if status in {"completed", "awaiting_approval", "failed", "approved", "rejected"}:
                break
            time.sleep(1.5)

        result = client.get_run_result(run_id)
        summary = _format_result_markdown(result)
        return run_id, summary, json.dumps(result, indent=2, default=str)
    except APIError as exc:
        return "", f"API error: {exc}", ""
    except Exception as exc:
        return "", f"Unexpected error: {exc}", ""


def _format_result_markdown(result: dict[str, Any]) -> str:
    status = result.get("status", "unknown")
    rec = result.get("recommendation") or {}
    lines = [
        f"### Run Status: `{status}`",
        f"- **Run ID:** `{result.get('run_id', '')}`",
    ]
    if isinstance(rec, dict) and rec.get("recommended_vendor"):
        lines.append(f"- **Recommended Vendor:** **{rec['recommended_vendor']}**")
        if rec.get("summary") or rec.get("rationale"):
            lines.append(f"- **Rationale:** {rec.get('summary') or rec.get('rationale')}")
    neg = result.get("negotiation") or result.get("negotiation_draft") or {}
    if isinstance(neg, dict) and neg.get("email_body"):
        lines.append("\n#### Draft Negotiation Email")
        if neg.get("email_subject"):
            lines.append(f"**Subject:** {neg['email_subject']}")
        lines.append(f"\n```\n{neg['email_body']}\n```")
    return "\n".join(lines)


def _approval_action(token: str | None, run_id: str, action: str, comment: str) -> str:
    if not token:
        return "Please sign in first."
    if not run_id.strip():
        return "No active Run ID. Run an analysis first or paste a Run ID."
    client = _client(token)
    try:
        if action == "approve":
            resp = client.approve_run(run_id.strip(), comment=comment or "Approved via HF UI")
        else:
            resp = client.reject_run(run_id.strip(), comment=comment or "Rejected via HF UI")
        return f"Action `{action}` succeeded:\n```json\n{json.dumps(resp, indent=2, default=str)}\n```"
    except APIError as exc:
        return f"Action failed: {exc}"


def _list_vendors(token: str | None) -> str:
    if not token:
        return "Please sign in first."
    try:
        data = _client(token).list_vendors(limit=50)
        items = data.get("items", data) if isinstance(data, dict) else data
        return f"```json\n{json.dumps(items, indent=2, default=str)}\n```"
    except APIError as exc:
        return f"Error loading vendors: {exc}"


def _rag_search(token: str | None, query: str, scope: str, top_k: int) -> str:
    if not token:
        return "Please sign in first."
    if not query.strip():
        return "Enter a search query."
    try:
        res = _client(token).search_rag(query=query, scope=scope, top_k=int(top_k))  # type: ignore[arg-type]
        return f"```json\n{json.dumps(res, indent=2, default=str)}\n```"
    except APIError as exc:
        return f"Search error: {exc}"


with gr.Blocks(title="ProcureAI — Autonomous Procurement Intelligence Platform") as demo:
    token_state = gr.State(value=None)
    run_id_state = gr.State(value="")

    gr.Markdown(
        "# ProcureAI — Autonomous Procurement Intelligence Platform\n"
        "Multi-agent procurement analysis powered by **FastAPI + LangGraph + ChromaDB + Neon PostgreSQL**."
    )

    with gr.Tab("1. Sign In & Status"):
        status_md = gr.Markdown(
            "### Backend Status: Starting...\n"
            "FastAPI backend is initializing (migrations, seeding, RAG indexing). "
            "Click **Refresh Backend Status** in a moment."
        )
        refresh_btn = gr.Button("Refresh Backend Status")
        refresh_btn.click(fn=_health_status, outputs=[status_md])
        demo.load(fn=_health_status, outputs=[status_md])

        gr.Markdown("### Account Login")
        email_in = gr.Textbox(label="Email", placeholder="analyst@procureai.demo")
        password_in = gr.Textbox(label="Password", type="password")
        if SHOW_DEMO_LOGIN:
            with gr.Row():
                btn_analyst = gr.Button("Fill Analyst Demo")
                btn_manager = gr.Button("Fill Manager Demo")
                btn_admin = gr.Button("Fill Admin Demo")
            btn_analyst.click(lambda: _use_demo("Analyst"), outputs=[email_in, password_in])
            btn_manager.click(lambda: _use_demo("Manager"), outputs=[email_in, password_in])
            btn_admin.click(lambda: _use_demo("Admin"), outputs=[email_in, password_in])

        login_btn = gr.Button("Sign In", variant="primary")
        login_msg = gr.Markdown("Not signed in.")
        login_btn.click(fn=_login, inputs=[email_in, password_in], outputs=[token_state, login_msg])

    with gr.Tab("2. Quotation Analysis & Approval"):
        rfq_title = gr.Textbox(label="RFQ Title", value="500 Enterprise Laptops RFQ")
        rfq_query = gr.Textbox(label="Evaluation Query", value=DEFAULT_QUERY, lines=3)
        use_samples = gr.Checkbox(label="Use built-in sample quotations if no files uploaded", value=True)
        files_in = gr.File(
            label="Upload Vendor Quotations (PDF / XLSX / DOCX)",
            file_count="multiple",
            file_types=[".pdf", ".xlsx", ".docx"],
            type="filepath",
        )
        analyze_btn = gr.Button("Run Multi-Agent Analysis", variant="primary")
        result_md = gr.Markdown()
        run_id_box = gr.Textbox(label="Active Run ID (for approval actions)")
        result_json = gr.Code(label="Full JSON Result", language="json")

        analyze_btn.click(
            fn=_run_analysis,
            inputs=[token_state, rfq_title, rfq_query, files_in, use_samples],
            outputs=[run_id_box, result_md, result_json],
        )

        gr.Markdown("### Human-in-the-Loop Approval")
        comment_in = gr.Textbox(label="Reviewer Comment", placeholder="Looks good, proceed.")
        with gr.Row():
            approve_btn = gr.Button("Approve Recommendation", variant="primary")
            reject_btn = gr.Button("Reject Recommendation", variant="stop")
        approval_md = gr.Markdown()
        approve_btn.click(
            fn=lambda t, r, c: _approval_action(t, r, "approve", c),
            inputs=[token_state, run_id_box, comment_in],
            outputs=[approval_md],
        )
        reject_btn.click(
            fn=lambda t, r, c: _approval_action(t, r, "reject", c),
            inputs=[token_state, run_id_box, comment_in],
            outputs=[approval_md],
        )

    with gr.Tab("3. Vendors"):
        vendors_btn = gr.Button("Load Seeded Vendors")
        vendors_md = gr.Markdown()
        vendors_btn.click(fn=_list_vendors, inputs=[token_state], outputs=[vendors_md])

    with gr.Tab("4. RAG Policy & History Search"):
        rag_query = gr.Textbox(label="Semantic Search Query", placeholder="approval threshold over 50 lakhs")
        with gr.Row():
            rag_scope = gr.Dropdown(
                label="Scope",
                choices=["both", "policies", "vendor_history"],
                value="both",
            )
            rag_topk = gr.Slider(label="Top K", minimum=1, maximum=10, step=1, value=5)
        rag_btn = gr.Button("Search Knowledge Base", variant="primary")
        rag_md = gr.Markdown()
        rag_btn.click(
            fn=_rag_search,
            inputs=[token_state, rag_query, rag_scope, rag_topk],
            outputs=[rag_md],
        )

if __name__ == "__main__":
    start_backend_background()
    demo.launch(
        server_name="0.0.0.0",
        server_port=int(os.getenv("PORT", "7860")),
        ssr_mode=False,
        prevent_thread_lock=False,
    )
