"""ProcureAI — Streamlit Executive Dashboard (Day 6).

Run locally:
    uv run streamlit run frontend/dashboard.py
"""

from __future__ import annotations

import mimetypes
import os
import sys
import time
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

# Ensure repo root is importable regardless of working directory.
_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from frontend.api_client import APIError, ProcureAIAPIClient  # noqa: E402
from frontend.components.charts import (  # noqa: E402
    build_component_score_chart,
    build_node_latency_chart,
    build_price_vs_score_scatter,
    build_run_comparison_chart,
    build_vendor_radar_chart,
)
from frontend.components.ui import (  # noqa: E402
    format_indian_money,
    inject_custom_css,
    render_agent_stepper,
    render_hero,
    render_kpi_card,
    status_badge_html,
)

# ── Runtime configuration ────────────────────────────────────────────────────

API_BASE_URL = os.getenv("API_BASE_URL", "http://localhost:8000").rstrip("/")
SHOW_DEMO_LOGIN = os.getenv("SHOW_DEMO_LOGIN", "true").strip().lower() in {"1", "true", "yes"}
SAMPLE_DIR = Path(os.getenv("SAMPLE_QUOTATIONS_DIR", str(_ROOT / "data" / "sample_quotations")))
POLL_INTERVAL_SECONDS = 1.5
MAX_POLL_ITERATIONS = 160  # ~4 minutes safety cap

DEMO_ACCOUNTS: list[tuple[str, str, str]] = [
    ("Analyst", "analyst@procureai.demo", os.getenv("DEMO_ANALYST_PASSWORD", "AnalystDemo123!")),
    ("Manager", "manager@procureai.demo", os.getenv("DEMO_MANAGER_PASSWORD", "ManagerDemo123!")),
    ("Admin", "admin@procureai.demo", os.getenv("DEMO_ADMIN_PASSWORD", "AdminDemo123!")),
]

DEFAULT_SAMPLE_QUERY = (
    "Compare these vendor quotations for 500 laptops. Consider price, delivery timeline, "
    "warranty, vendor reliability, and our historical purchasing data. Recommend the best "
    "vendor and prepare a negotiation email."
)


# ── Session helpers ──────────────────────────────────────────────────────────


def _init_session_state() -> None:
    defaults: dict[str, Any] = {
        "auth_token": None,
        "auth_user": None,
        "active_request_id": None,
        "active_run_id": None,
        "active_query": DEFAULT_SAMPLE_QUERY,
        "last_upload_summary": None,
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value


def _get_client(*, require_token: bool = True) -> ProcureAIAPIClient:
    token = st.session_state.get("auth_token") if require_token else None
    return ProcureAIAPIClient(API_BASE_URL, token=token)


def _handle_api_error(exc: APIError) -> None:
    if exc.status_code == 401:
        st.session_state["auth_token"] = None
        st.session_state["auth_user"] = None
        st.error(f"Session expired or unauthorized: {exc.message}. Please sign in again.")
    elif exc.status_code == 403:
        st.warning(f"Permission denied (RBAC): {exc.message}")
    elif exc.status_code == 409:
        st.warning(f"Conflict: {exc.message}")
    else:
        st.error(f"API error: {exc}")
    if exc.request_id:
        st.caption(f"Request ID: `{exc.request_id}`")


def _do_login(email: str, password: str) -> None:
    client = _get_client(require_token=False)
    try:
        token_resp = client.login(email, password)
        st.session_state["auth_token"] = token_resp["access_token"]
        st.session_state["auth_user"] = token_resp.get("user") or _get_client().get_me()
        st.rerun()
    except APIError as exc:
        _handle_api_error(exc)


def _load_sample_files() -> list[tuple[str, bytes, str]]:
    if not SAMPLE_DIR.exists():
        return []
    files: list[tuple[str, bytes, str]] = []
    for path in sorted(SAMPLE_DIR.iterdir()):
        if path.is_file() and path.suffix.lower() in {".pdf", ".xlsx", ".docx"}:
            mime, _ = mimetypes.guess_type(path.name)
            if path.suffix.lower() == ".xlsx":
                mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            elif path.suffix.lower() == ".docx":
                mime = (
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                )
            files.append((path.name, path.read_bytes(), mime or "application/octet-stream"))
    return files


# ── Sidebar (Health + Auth / RBAC switcher) ──────────────────────────────────


def _render_sidebar() -> dict[str, Any] | None:
    with st.sidebar:
        st.markdown("## ProcureAI")
        st.caption("Enterprise AI Procurement Intelligence")

        # Live backend health ping
        try:
            health = _get_client(require_token=False).health()
            db_ok = health.get("database") == "healthy"
            st.success(f"Backend: **Online** | DB: **{'OK' if db_ok else 'Degraded'}**")
        except APIError:
            st.error(f"Backend offline ({API_BASE_URL})")

        st.divider()
        user: dict[str, Any] | None = st.session_state.get("auth_user")

        if user:
            role_label = str(user.get("role", "")).replace("_", " ").upper()
            st.markdown(f"**Signed in as:** {user.get('full_name')}")
            st.caption(f"{user.get('email')} · `{role_label}`")
            if st.button("Sign out", use_container_width=True):
                st.session_state["auth_token"] = None
                st.session_state["auth_user"] = None
                st.rerun()

            if SHOW_DEMO_LOGIN:
                st.markdown("##### Quick Role Switch (Demo)")
                st.caption("Calls real `POST /api/v1/auth/login` to demonstrate RBAC.")
                cols = st.columns(3)
                for col, (label, email, pwd) in zip(cols, DEMO_ACCOUNTS, strict=True):
                    with col:
                        if st.button(
                            label,
                            key=f"switch_{label}",
                            use_container_width=True,
                            disabled=(user.get("email") == email),
                        ):
                            _do_login(email, pwd)
        else:
            st.markdown("### Sign In")
            with st.form("login_form"):
                email = st.text_input("Email", value="analyst@procureai.demo")
                password = st.text_input("Password", type="password")
                submitted = st.form_submit_button(
                    "Sign in", type="primary", use_container_width=True
                )
                if submitted:
                    _do_login(email, password)

            if SHOW_DEMO_LOGIN:
                st.divider()
                st.markdown("##### One-Click Demo Roles")
                st.caption("Switch between roles to inspect separation of duties.")
                for label, demo_email, demo_pwd in DEMO_ACCOUNTS:
                    if st.button(
                        f"Login as {label}",
                        key=f"demo_login_{label}",
                        use_container_width=True,
                    ):
                        _do_login(demo_email, demo_pwd)

        st.divider()
        st.caption(f"API: `{API_BASE_URL}`")
        return user


# ── Analysis Studio helpers ──────────────────────────────────────────────────


def _render_result_view(
    result: dict[str, Any],
    *,
    user_role: str,
    client: ProcureAIAPIClient,
) -> None:
    run_id = str(result["id"])
    status = str(result.get("status") or "unknown")
    approval_status = result.get("approval_status") or status
    scores: list[dict[str, Any]] = list(result.get("scores") or [])
    recommendation: dict[str, Any] | None = result.get("recommendation")
    neg_strategy: dict[str, Any] | None = result.get("negotiation_strategy")
    neg_email: dict[str, Any] | None = result.get("negotiation_email")
    review: dict[str, Any] | None = result.get("review")
    node_execs: list[dict[str, Any]] = list(result.get("node_executions") or [])
    revisions: list[dict[str, Any]] = list(result.get("negotiation_revisions") or [])
    decisions: list[dict[str, Any]] = list(result.get("approval_decisions") or [])
    tool_calls: list[dict[str, Any]] = list(result.get("tool_calls") or [])
    errors: list[dict[str, Any]] = list(result.get("errors") or [])

    completed_nodes = {
        str(ne["node_name"]) for ne in node_execs if ne.get("status") == "completed"
    }
    failed_nodes = {str(ne["node_name"]) for ne in node_execs if ne.get("status") == "failed"}

    # Header status row + downloads
    h_left, h_right = st.columns([3, 2])
    with h_left:
        st.markdown(
            f"**Run:** `{run_id[:8]}…` &nbsp; "
            f"{status_badge_html(status)} &nbsp; "
            f"Approval: {status_badge_html(approval_status)}",
            unsafe_allow_html=True,
        )
        if result.get("degraded"):
            st.caption("⚠ Executed in degraded fallback mode (deterministic rules used).")
    with h_right:
        if status in {"completed", "awaiting_approval"}:
            d1, d2 = st.columns(2)
            with d1:
                if st.button(
                    "Prepare PDF Report", key=f"prep_pdf_{run_id}", use_container_width=True
                ):
                    try:
                        pdf_bytes, pdf_name = client.download_report(run_id, fmt="pdf")
                        st.session_state[f"pdf_{run_id}"] = (pdf_bytes, pdf_name)
                    except APIError as exc:
                        _handle_api_error(exc)
                if f"pdf_{run_id}" in st.session_state:
                    pdf_bytes, pdf_name = st.session_state[f"pdf_{run_id}"]
                    st.download_button(
                        label="Download PDF",
                        data=pdf_bytes,
                        file_name=pdf_name,
                        mime="application/pdf",
                        type="primary",
                        key=f"dl_pdf_{run_id}",
                        use_container_width=True,
                    )
            with d2:
                if st.button("Prepare Markdown", key=f"prep_md_{run_id}", use_container_width=True):
                    try:
                        md_bytes, md_name = client.download_report(run_id, fmt="md")
                        st.session_state[f"md_{run_id}"] = (md_bytes, md_name)
                    except APIError as exc:
                        _handle_api_error(exc)
                if f"md_{run_id}" in st.session_state:
                    md_bytes, md_name = st.session_state[f"md_{run_id}"]
                    st.download_button(
                        label="Download MD",
                        data=md_bytes,
                        file_name=md_name,
                        mime="text/markdown",
                        key=f"dl_md_{run_id}",
                        use_container_width=True,
                    )

    # 7-stage LangGraph pipeline stepper
    render_agent_stepper(
        status=status,
        current_node=result.get("current_node"),
        negotiation_requested=bool(result.get("negotiation_requested")),
        completed_nodes=completed_nodes,
        failed_nodes=failed_nodes,
    )

    # Failed run recovery banner (Admin only)
    if status == "failed":
        st.error(
            f"Run failed at `{result.get('current_node')}` "
            f"(error class: `{result.get('last_error_class')}`, "
            f"retries: {result.get('retry_count', 0)})."
        )
        if user_role == "admin":
            if st.button(
                "Retry from Last Saved Checkpoint",
                type="primary",
                key=f"retry_{run_id}",
            ):
                try:
                    client.retry_run(run_id)
                    st.success("Retry scheduled from LangGraph checkpoint. Polling...")
                    st.rerun()
                except APIError as exc:
                    _handle_api_error(exc)
        else:
            st.info("Switch to **Admin** role to resume this run from its saved checkpoint.")

    # Recommendation KPI hero
    if recommendation and recommendation.get("recommended_vendor_code"):
        rec_cur = recommendation.get("currency") or "INR"
        c1, c2, c3, c4, c5 = st.columns(5)
        with c1:
            render_kpi_card(
                "Recommended Vendor",
                str(recommendation.get("recommended_vendor_code")),
                str(recommendation.get("recommended_vendor_name") or ""),
            )
        with c2:
            ws = recommendation.get("weighted_score")
            render_kpi_card("Weighted Score", f"{ws:.1f}/100" if ws is not None else "N/A")
        with c3:
            render_kpi_card(
                "Quoted Total",
                format_indian_money(recommendation.get("total_price"), rec_cur),
            )
        with c4:
            render_kpi_card(
                "Delivery / Warranty",
                f"{recommendation.get('delivery_days')}d / "
                f"{recommendation.get('warranty_months')}mo",
            )
        with c5:
            render_kpi_card(
                "Confidence",
                str(recommendation.get("confidence") or "N/A").upper(),
                f"Revisions: {result.get('revision_count', 0)}",
            )

        narr = recommendation.get("narrative") or {}
        if narr.get("executive_summary"):
            st.markdown(
                f'<div class="pai-rec-banner"><b>Executive Summary:</b> '
                f'{narr["executive_summary"]}</div>',
                unsafe_allow_html=True,
            )

        appr_req = recommendation.get("approval_requirement") or {}
        if appr_req.get("required_approver"):
            st.caption(
                f"Policy Approval Requirement: **{appr_req['required_approver']}** "
                f"(Quotes evaluated: {appr_req.get('quotations_evaluated')} / "
                f"min required: {appr_req.get('min_quotations_required')})"
            )

    # Sub-tabs for detailed inspection
    sub_comp, sub_neg, sub_rev, sub_hitl, sub_tel = st.tabs(
        [
            "Vendor Comparison & Charts",
            "Negotiation & Email Draft",
            "Quality Review",
            "Human Approval (HITL)",
            "Execution Telemetry",
        ]
    )

    with sub_comp:
        if scores:
            table_rows = [
                {
                    "Rank": s.get("rank") if s.get("rank") is not None else "-",
                    "Vendor": s.get("vendor_name") or s.get("original_filename"),
                    "Code": s.get("vendor_code") or "N/A",
                    "Total Price": format_indian_money(s.get("total_price"), s.get("currency")),
                    "Delivery (d)": s.get("delivery_days"),
                    "Warranty (mo)": s.get("warranty_months"),
                    "Price": s.get("price_score"),
                    "Delivery": s.get("delivery_score"),
                    "Warranty": s.get("warranty_score"),
                    "History": s.get("history_score"),
                    "Compliance": s.get("compliance_score"),
                    "Weighted Score": s.get("weighted_score"),
                    "Eligible": "Yes" if s.get("eligible_for_award") else "No",
                    "Flags": "; ".join(
                        (s.get("disqualification_reasons") or []) + (s.get("flags") or [])
                    )
                    or "-",
                }
                for s in scores
            ]
            st.dataframe(pd.DataFrame(table_rows), use_container_width=True, hide_index=True)

            w = result.get("weights") or {}
            st.caption(
                f"Formula Weights — Price: **{w.get('price', 40):.0f}%** · "
                f"Delivery: **{w.get('delivery', 20):.0f}%** · "
                f"Warranty: **{w.get('warranty', 15):.0f}%** · "
                f"History: **{w.get('history', 15):.0f}%** · "
                f"Compliance: **{w.get('compliance', 10):.0f}%**"
            )

            ct1, ct2, ct3 = st.tabs(["Component Breakdown", "Vendor Radar", "Price vs. Score"])
            with ct1:
                fig_bar = build_component_score_chart(scores)
                if fig_bar:
                    st.plotly_chart(fig_bar, use_container_width=True)
            with ct2:
                fig_radar = build_vendor_radar_chart(scores)
                if fig_radar:
                    st.plotly_chart(fig_radar, use_container_width=True)
            with ct3:
                fig_scatter = build_price_vs_score_scatter(scores)
                if fig_scatter:
                    st.plotly_chart(fig_scatter, use_container_width=True)
        else:
            st.info("No vendor scores available yet for this run.")

    with sub_neg:
        if not neg_strategy and not neg_email:
            st.info(
                "Negotiation was skipped for this run (Supervisor routed to `compare_only`). "
                "Include a negotiation request in your query to generate strategy and email drafts."
            )
        else:
            if neg_strategy:
                st.markdown("#### Negotiation Strategy")
                st.write(neg_strategy.get("objective") or "")
                targets = neg_strategy.get("targets") or {}
                if targets:
                    cur = targets.get("currency") or "INR"
                    tc1, tc2, tc3, tc4 = st.columns(4)
                    with tc1:
                        render_kpi_card(
                            "Current Total",
                            format_indian_money(targets.get("current_total_price"), cur),
                        )
                    with tc2:
                        render_kpi_card(
                            "Target Total",
                            format_indian_money(targets.get("target_total_price"), cur),
                            f"{targets.get('recommended_discount_pct')}% discount",
                        )
                    with tc3:
                        render_kpi_card(
                            "Est. Savings",
                            format_indian_money(targets.get("recommended_savings"), cur),
                        )
                    with tc4:
                        render_kpi_card(
                            "Target Terms",
                            str(targets.get("target_payment_terms") or "N/A"),
                            f"Warranty: {targets.get('target_warranty_months')} mo",
                        )
                concessions = neg_strategy.get("target_concessions") or []
                if concessions:
                    st.markdown("**Target Concessions**")
                    for item in concessions:
                        st.markdown(f"- {item}")

            if neg_email:
                st.markdown("#### Draft Vendor Email")
                st.warning("Human send required — ProcureAI never dispatches emails autonomously.")
                st.markdown(
                    f"**To:** {neg_email.get('to_vendor_name')} "
                    f"(`{neg_email.get('to_email') or 'email pending'}`) &nbsp;|&nbsp; "
                    f"**Tone:** `{neg_email.get('tone')}`\n\n"
                    f"**Subject:** {neg_email.get('subject')}"
                )
                st.markdown(
                    f'<div class="pai-email-box">{neg_email.get("body") or ""}</div>',
                    unsafe_allow_html=True,
                )

            if revisions:
                with st.expander(f"Negotiation Revision History ({len(revisions)})"):
                    for rev in revisions:
                        st.markdown(
                            f"**Rev #{rev['revision_number']}** — trigger: `{rev['trigger']}` "
                            f"({rev['created_at']})"
                        )
                        if rev.get("manager_feedback"):
                            st.caption(f"Manager feedback: {rev['manager_feedback']}")

    with sub_rev:
        if not review:
            st.info("No quality review data recorded for this run.")
        else:
            rc1, rc2, rc3 = st.columns(3)
            with rc1:
                render_kpi_card("Review Passed", "YES" if review.get("passed") else "NO")
            with rc2:
                render_kpi_card(
                    "Blocking Warnings",
                    "YES" if review.get("has_blocking_warnings") else "NO",
                )
            with rc3:
                render_kpi_card(
                    "Competitor Leak",
                    "DETECTED" if review.get("competitor_leak_detected") else "CLEAN",
                )
            st.write(review.get("summary") or "")
            findings = review.get("findings") or []
            if findings:
                f_df = pd.DataFrame(
                    [
                        {
                            "Severity": str(f.get("severity", "info")).upper(),
                            "Code": f.get("code"),
                            "Message": f.get("message"),
                            "Source": f.get("source"),
                        }
                        for f in findings
                    ]
                )
                st.dataframe(f_df, use_container_width=True, hide_index=True)

    with sub_hitl:
        if status == "awaiting_approval":
            if user_role != "procurement_manager":
                st.warning(
                    "Separation of Duties (RBAC): Only a **Procurement Manager** can approve, "
                    "reject, or request changes on a paused run. Use the **Quick Role Switch** "
                    "in the sidebar to sign in as Manager."
                )
            else:
                st.success("Authorized as **Procurement Manager** — review and submit decision.")
                has_blocking = bool(review and review.get("has_blocking_warnings"))

                a_col, r_col, c_col = st.columns(3)
                with a_col, st.form(f"approve_form_{run_id}"):
                    st.markdown("##### Approve Recommendation")
                    comment = st.text_area("Approval comment (optional)", height=90)
                    override = False
                    if has_blocking:
                        override = st.checkbox(
                            "Override blocking reviewer warnings",
                            value=False,
                        )
                    if st.form_submit_button(
                        "Approve", type="primary", use_container_width=True
                    ):
                        try:
                            client.approve_run(
                                run_id,
                                comment=comment,
                                override_warnings=override,
                            )
                            st.success("Run approved and final report generated.")
                            st.rerun()
                        except APIError as exc:
                            _handle_api_error(exc)

                with r_col, st.form(f"reject_form_{run_id}"):
                    st.markdown("##### Reject Recommendation")
                    rej_comment = st.text_area("Rejection reason (required)", height=90)
                    if st.form_submit_button("Reject", use_container_width=True):
                        if len(rej_comment.strip()) < 3:
                            st.error("Please enter at least 3 characters for rejection reason.")
                        else:
                            try:
                                client.reject_run(run_id, comment=rej_comment)
                                st.warning("Run rejected and audit record saved.")
                                st.rerun()
                            except APIError as exc:
                                _handle_api_error(exc)

                with c_col, st.form(f"changes_form_{run_id}"):
                    st.markdown("##### Request Draft Changes")
                    fb = st.text_area(
                        "Feedback for Negotiation Agent (min 5 chars)",
                        height=90,
                    )
                    if st.form_submit_button("Request Changes", use_container_width=True):
                        if len(fb.strip()) < 5:
                            st.error("Please provide at least 5 characters of feedback.")
                        else:
                            try:
                                client.request_changes(run_id, feedback=fb)
                                st.info("Revision queued asynchronously. Polling...")
                                st.rerun()
                            except APIError as exc:
                                _handle_api_error(exc)
        else:
            st.info(f"Run is currently `{status}` (approval status: `{approval_status}`).")

        if decisions:
            st.markdown("#### Approval Audit Trail")
            d_df = pd.DataFrame(
                [
                    {
                        "Action": str(d.get("action", "")).upper(),
                        "Actor": d.get("actor_name"),
                        "Role": d.get("actor_role"),
                        "Override": "Yes" if d.get("override_warnings") else "No",
                        "Comment": d.get("comment") or "-",
                        "Timestamp": d.get("created_at"),
                    }
                    for d in decisions
                ]
            )
            st.dataframe(d_df, use_container_width=True, hide_index=True)

    with sub_tel:
        if node_execs:
            fig_lat = build_node_latency_chart(node_execs)
            if fig_lat:
                st.plotly_chart(fig_lat, use_container_width=True)
            st.markdown("#### Node Executions")
            ne_df = pd.DataFrame(
                [
                    {
                        "Node": ne.get("node_name"),
                        "Attempt": ne.get("attempt"),
                        "Status": ne.get("status"),
                        "Duration (ms)": ne.get("duration_ms"),
                        "Error Class": ne.get("error_class") or "-",
                        "Error": ne.get("error_message") or "-",
                    }
                    for ne in node_execs
                ]
            )
            st.dataframe(ne_df, use_container_width=True, hide_index=True)
        else:
            st.info("No node execution telemetry recorded yet.")

        if tool_calls:
            with st.expander(f"Tool Call Audit Log ({len(tool_calls)})"):
                tc_df = pd.DataFrame(
                    [
                        {
                            "Node": t.get("node"),
                            "Tool": t.get("tool_name"),
                            "Status": t.get("status"),
                            "Duration (ms)": t.get("duration_ms"),
                            "Attempt": t.get("attempt", 1),
                            "Summary": t.get("summary"),
                        }
                        for t in tool_calls
                    ]
                )
                st.dataframe(tc_df, use_container_width=True, hide_index=True)

        if errors:
            with st.expander(f"Recorded Agent Errors ({len(errors)})", expanded=True):
                st.json(errors)


def _render_analysis_studio(client: ProcureAIAPIClient, user: dict[str, Any]) -> None:
    user_role = str(user.get("role", "analyst"))

    with st.expander("1. Upload Quotations & Configure Procurement Analysis", expanded=True):
        c_left, c_right = st.columns([3, 2])
        with c_left:
            uploaded_files = st.file_uploader(
                "Upload Vendor Quotations (PDF, XLSX, DOCX)",
                type=["pdf", "xlsx", "docx"],
                accept_multiple_files=True,
                help="Max 10 MB per file. SHA-256 deduplication prevents duplicate inserts.",
            )
            sample_col, upload_col = st.columns(2)
            with sample_col:
                if st.button("Load 500-Laptop Sample Pack", use_container_width=True):
                    sample_files = _load_sample_files()
                    if not sample_files:
                        st.error(f"No sample quotations found in `{SAMPLE_DIR}`.")
                    else:
                        try:
                            resp = client.upload_quotations(
                                files=sample_files,
                                user_query=st.session_state["active_query"],
                            )
                            st.session_state["active_request_id"] = resp["request_id"]
                            st.session_state["active_run_id"] = None
                            st.session_state["last_upload_summary"] = resp
                            st.success(
                                f"Loaded {len(sample_files)} sample files into RFQ "
                                f"`{resp['request_id'][:8]}…` "
                                f"(new: {resp['uploaded_count']}, "
                                f"deduped: {resp['deduplicated_count']})."
                            )
                        except APIError as exc:
                            _handle_api_error(exc)
            with upload_col:
                if st.button(
                    "Upload Selected Files",
                    disabled=not uploaded_files,
                    use_container_width=True,
                ):
                    payload_files = [
                        (f.name, f.getvalue(), f.type or "application/octet-stream")
                        for f in (uploaded_files or [])
                    ]
                    try:
                        resp = client.upload_quotations(
                            files=payload_files,
                            request_id=None,
                            user_query=st.session_state["active_query"],
                        )
                        st.session_state["active_request_id"] = resp["request_id"]
                        st.session_state["active_run_id"] = None
                        st.session_state["last_upload_summary"] = resp
                        st.success(
                            f"Uploaded into RFQ `{resp['request_id'][:8]}…` "
                            f"(new: {resp['uploaded_count']}, "
                            f"deduped: {resp['deduplicated_count']})."
                        )
                    except APIError as exc:
                        _handle_api_error(exc)

            # Active RFQ selector / manual UUID
            active_req = st.session_state.get("active_request_id") or ""
            req_input = st.text_input(
                "Active RFQ Request ID",
                value=active_req,
                placeholder="Upload quotations or select an RFQ in Runs & History",
            )
            if req_input.strip() != active_req:
                st.session_state["active_request_id"] = req_input.strip() or None

            user_query = st.text_area(
                "Business Question",
                value=st.session_state["active_query"],
                height=90,
            )
            st.session_state["active_query"] = user_query

        with c_right:
            st.markdown("##### Scoring Weights (must sum to 100%)")
            w_price = st.slider("Price (%)", 0, 100, 40, 5)
            w_delivery = st.slider("Delivery (%)", 0, 100, 20, 5)
            w_warranty = st.slider("Warranty (%)", 0, 100, 15, 5)
            w_history = st.slider("Historical Performance (%)", 0, 100, 15, 5)
            w_compliance = st.slider("Compliance (%)", 0, 100, 10, 5)
            total_w = w_price + w_delivery + w_warranty + w_history + w_compliance
            if total_w == 100:
                st.caption(f"Total weight: **{total_w}%** ✓")
            else:
                st.error(f"Weights must sum to 100% (currently **{total_w}%**).")

            force_extract = st.checkbox("Force re-extract documents", value=False)
            can_run = bool(st.session_state.get("active_request_id")) and total_w == 100
            if st.button(
                "Run Multi-Agent Analysis",
                type="primary",
                disabled=not can_run,
                use_container_width=True,
            ):
                try:
                    run_resp = client.start_analysis(
                        request_id=st.session_state["active_request_id"],
                        user_query=user_query,
                        weights={
                            "price": float(w_price),
                            "delivery": float(w_delivery),
                            "warranty": float(w_warranty),
                            "history": float(w_history),
                            "compliance": float(w_compliance),
                        },
                        force_extract=force_extract,
                    )
                    st.session_state["active_run_id"] = run_resp["id"]
                    st.rerun()
                except APIError as exc:
                    _handle_api_error(exc)

    # Active run polling & rendering
    active_run_id = st.session_state.get("active_run_id")
    if not active_run_id:
        st.info(
            "Load the **500-Laptop Sample Pack** (or upload your own PDF/XLSX/DOCX quotations) "
            "and click **Run Multi-Agent Analysis** to start the LangGraph workflow."
        )
        return

    status_placeholder = st.empty()
    try:
        status_resp = client.get_run_status(active_run_id)
    except APIError as exc:
        _handle_api_error(exc)
        return

    if status_resp["status"] in {"queued", "running"}:
        for _ in range(MAX_POLL_ITERATIONS):
            with status_placeholder.container():
                st.info(
                    f"Executing multi-agent workflow (`{active_run_id[:8]}…`) — "
                    f"current node: `{status_resp.get('current_node') or 'initializing'}`"
                )
                render_agent_stepper(
                    status=str(status_resp["status"]),
                    current_node=status_resp.get("current_node"),
                    negotiation_requested=bool(status_resp.get("negotiation_requested")),
                )
            time.sleep(POLL_INTERVAL_SECONDS)
            try:
                status_resp = client.get_run_status(active_run_id)
            except APIError as exc:
                _handle_api_error(exc)
                return
            if status_resp["status"] not in {"queued", "running"}:
                break
        status_placeholder.empty()

    try:
        result = client.get_run_result(active_run_id)
    except APIError as exc:
        _handle_api_error(exc)
        return

    _render_result_view(result, user_role=user_role, client=client)


# ── Runs & History tab ───────────────────────────────────────────────────────


def _render_runs_history(client: ProcureAIAPIClient) -> None:
    st.markdown("### RFQs & Analysis Run History")
    try:
        rfqs_resp = client.list_procurement_requests(limit=50)
    except APIError as exc:
        _handle_api_error(exc)
        return

    rfqs = rfqs_resp.get("items") or []
    if not rfqs:
        st.info("No procurement requests found yet. Upload quotations in Analysis Studio.")
        return

    options = {
        f"{r['title'][:45]} — {r['quotation_count']} quotes ({str(r['id'])[:8]}…)": r["id"]
        for r in rfqs
    }
    selected_label = st.selectbox("Select RFQ", list(options.keys()))
    selected_req_id = options[selected_label]

    try:
        runs = client.list_rfq_runs(selected_req_id)
    except APIError as exc:
        _handle_api_error(exc)
        return

    if not runs:
        st.info("No analysis runs executed yet for this RFQ.")
        if st.button("Load RFQ into Analysis Studio"):
            st.session_state["active_request_id"] = selected_req_id
            st.session_state["active_run_id"] = None
            st.rerun()
        return

    runs_df = pd.DataFrame(
        [
            {
                "Run ID": str(r["id"])[:8] + "…",
                "Status": r.get("status"),
                "Approval": r.get("approval_status"),
                "Intent": r.get("intent"),
                "Recommended": r.get("recommended_vendor_code") or "-",
                "Score": r.get("weighted_score"),
                "Revisions": r.get("revision_count", 0),
                "Retries": r.get("retry_count", 0),
                "Degraded": "Yes" if r.get("degraded") else "No",
                "Created": r.get("created_at"),
            }
            for r in runs
        ]
    )
    st.dataframe(runs_df, use_container_width=True, hide_index=True)

    run_options = {
        (
            f"{str(r['id'])[:8]}… — {r['status']} "
            f"({r.get('recommended_vendor_code') or 'N/A'})"
        ): r["id"]
        for r in runs
    }
    chosen_run_label = st.selectbox("Inspect Run", list(run_options.keys()))
    chosen_run_id = run_options[chosen_run_label]
    if st.button("Open Selected Run in Analysis Studio", type="primary"):
        st.session_state["active_request_id"] = selected_req_id
        st.session_state["active_run_id"] = chosen_run_id
        st.info("Run loaded! Switch to the **Analysis Studio** tab to view details.")

    if len(runs) >= 2:
        st.markdown("#### Re-Weighted Run Comparison")
        if st.button("Load Cross-Run Score Comparison Chart"):
            detailed: list[dict[str, Any]] = []
            for r in runs[:5]:
                try:
                    detailed.append(client.get_run_result(r["id"]))
                except APIError:
                    continue
            fig_cmp = build_run_comparison_chart(detailed)
            if fig_cmp:
                st.plotly_chart(fig_cmp, use_container_width=True)
            else:
                st.info("Not enough scored runs to compare yet.")


# ── Vendor & Policy Explorer tab ─────────────────────────────────────────────


def _render_vendor_policy_explorer(client: ProcureAIAPIClient) -> None:
    v_tab, rag_tab = st.tabs(["Vendor Directory & PO History", "RAG Policy & History Search"])

    with v_tab:
        fc1, fc2 = st.columns([2, 1])
        with fc1:
            cat_filter = st.text_input("Category filter (optional)", placeholder="e.g. IT Hardware")
        with fc2:
            active_opt = st.selectbox("Active Status", ["All", "Active only", "Inactive only"])
        is_active = (
            True
            if active_opt == "Active only"
            else False
            if active_opt == "Inactive only"
            else None
        )
        try:
            vendors_resp = client.list_vendors(category=cat_filter or None, is_active=is_active)
        except APIError as exc:
            _handle_api_error(exc)
            vendors_resp = {"items": []}

        vendors = vendors_resp.get("items") or []
        if not vendors:
            st.info("No vendors matched the selected filters.")
        else:
            v_df = pd.DataFrame(
                [
                    {
                        "Code": v.get("code"),
                        "Name": v.get("name"),
                        "Category": v.get("category"),
                        "Location": v.get("location") or "-",
                        "Payment Terms": v.get("payment_terms") or "-",
                        "Reliability": v.get("reliability_score"),
                        "Active": "Yes" if v.get("is_active") else "No",
                        "Contact": v.get("contact_email"),
                    }
                    for v in vendors
                ]
            )
            st.dataframe(v_df, use_container_width=True, hide_index=True)

            v_map = {f"{v['code']} — {v['name']}": v["id"] for v in vendors}
            sel_vendor = st.selectbox("Inspect Purchase History", list(v_map.keys()))
            try:
                po_resp = client.get_vendor_purchase_history(v_map[sel_vendor])
                pos = po_resp.get("items") or []
                if pos:
                    po_df = pd.DataFrame(
                        [
                            {
                                "PO Number": p.get("po_number"),
                                "Item": p.get("item_name"),
                                "Qty": p.get("quantity"),
                                "Total Price": format_indian_money(
                                    p.get("total_price"), p.get("currency")
                                ),
                                "Expected (d)": p.get("expected_delivery_days"),
                                "Actual (d)": p.get("actual_delivery_days"),
                                "On Time": "Yes" if p.get("delivered_on_time") else "No",
                                "Quality": p.get("quality_rating"),
                                "PO Date": p.get("purchase_date"),
                            }
                            for p in pos
                        ]
                    )
                    st.dataframe(po_df, use_container_width=True, hide_index=True)
                else:
                    st.info("No historical purchase orders recorded for this vendor.")
            except APIError as exc:
                _handle_api_error(exc)

    with rag_tab:
        st.markdown("#### Semantic Search (ChromaDB + Sentence Transformers)")
        with st.form("rag_search_form"):
            q = st.text_input(
                "Query",
                value=(
                    "What approval authority is required for IT hardware "
                    "purchases above 25 lakh INR?"
                ),
            )
            sc1, sc2, sc3 = st.columns(3)
            with sc1:
                scope = st.selectbox("Scope", ["both", "policies", "vendor_history"])
            with sc2:
                top_k = st.slider("Top K", 1, 10, 4)
            with sc3:
                only_active = st.checkbox("Active vendors only", value=False)
            submitted = st.form_submit_button("Search Knowledge Base", type="primary")
            if submitted and q.strip():
                try:
                    res = client.search_rag(
                        query=q,
                        scope=scope,  # type: ignore[arg-type]
                        top_k=top_k,
                        only_active=only_active,
                    )
                    results = res.get("results") or []
                    if not results:
                        st.info("No matching chunks found. Try re-indexing in the Admin Panel.")
                    for idx, hit in enumerate(results, 1):
                        score = hit.get("similarity_score")
                        src = hit.get("source") or hit.get("metadata", {}).get("source", "unknown")
                        with st.expander(
                            f"#{idx} [{hit.get('collection')}] {src} "
                            f"(score: {score:.3f})" if isinstance(score, int | float)
                            else f"#{idx} [{hit.get('collection')}] {src}",
                            expanded=(idx <= 2),
                        ):
                            st.write(hit.get("content") or hit.get("text") or "")
                            st.caption(f"Metadata: `{hit.get('metadata')}`")
                except APIError as exc:
                    _handle_api_error(exc)


# ── Admin Panel tab ──────────────────────────────────────────────────────────


def _render_admin_panel(client: ProcureAIAPIClient, user: dict[str, Any]) -> None:
    if user.get("role") != "admin":
        st.warning(
            "Admin access required. Use **Quick Role Switch → Admin** in the sidebar to "
            "reindex ChromaDB, retry failed runs, or manage users."
        )
        return

    st.markdown("### Admin Operations")
    op1, op2 = st.columns(2)

    with op1:
        st.markdown("##### ChromaDB Knowledge Base Reindex")
        st.caption("Idempotently re-indexes `.md` policies and live SQL vendors/POs.")
        if st.button("Reindex Knowledge Base", type="primary", use_container_width=True):
            with st.spinner("Embedding and updating ChromaDB collections..."):
                try:
                    resp = client.reindex_rag()
                    st.success("Reindex complete!")
                    st.json(resp)
                except APIError as exc:
                    _handle_api_error(exc)

    with op2:
        st.markdown("##### Resume Failed Run from Checkpoint")
        retry_id = st.text_input("Failed Analysis Run UUID", placeholder="xxxxxxxx-xxxx-...")
        if st.button("Trigger /retry", disabled=not retry_id.strip(), use_container_width=True):
            try:
                resp = client.retry_run(retry_id.strip())
                st.success(f"Retry scheduled for `{resp['id']}` (status: `{resp['status']}`).")
                st.session_state["active_run_id"] = resp["id"]
            except APIError as exc:
                _handle_api_error(exc)

    st.divider()
    st.markdown("##### User Management")
    try:
        users_resp = client.list_users(limit=100)
        users = users_resp.get("items") or []
    except APIError as exc:
        _handle_api_error(exc)
        users = []

    if users:
        u_df = pd.DataFrame(
            [
                {
                    "ID": str(u["id"])[:8] + "…",
                    "Name": u.get("full_name"),
                    "Email": u.get("email"),
                    "Role": u.get("role"),
                    "Active": "Yes" if u.get("is_active") else "No",
                }
                for u in users
            ]
        )
        st.dataframe(u_df, use_container_width=True, hide_index=True)

    with st.expander("Create New User"), st.form("create_user_form"):
        nu_name = st.text_input("Full Name")
        nu_email = st.text_input("Email")
        nu_pwd = st.text_input("Password (min 8 chars)", type="password")
        nu_role = st.selectbox("Role", ["analyst", "procurement_manager", "admin"])
        if st.form_submit_button("Create User", type="primary"):
            try:
                created = client.create_user(
                    email=nu_email,
                    full_name=nu_name,
                    password=nu_pwd,
                    role=nu_role,
                )
                st.success(f"Created user `{created['email']}` ({created['role']}).")
                st.rerun()
            except APIError as exc:
                _handle_api_error(exc)


# ── Main entrypoint ──────────────────────────────────────────────────────────


def main() -> None:
    st.set_page_config(
        page_title="ProcureAI — Autonomous Procurement Intelligence",
        page_icon="📊",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    inject_custom_css()
    _init_session_state()

    user = _render_sidebar()
    render_hero(
        "ProcureAI — Autonomous Procurement Intelligence",
        "Stateful LangGraph multi-agent analysis · Deterministic weighted scoring · "
        "SQL + ChromaDB RAG · Human-in-the-loop approval · Executive PDF reports",
    )

    if not user:
        st.info(
            "Sign in from the sidebar (or use one of the demo role buttons) to upload "
            "vendor quotations, run multi-agent comparisons, and review approvals."
        )
        return

    client = _get_client()
    tab_studio, tab_history, tab_explore, tab_admin = st.tabs(
        [
            "Analysis Studio",
            "Runs & History",
            "Vendor & Policy Explorer",
            "Admin Panel",
        ]
    )
    with tab_studio:
        _render_analysis_studio(client, user)
    with tab_history:
        _render_runs_history(client)
    with tab_explore:
        _render_vendor_policy_explorer(client)
    with tab_admin:
        _render_admin_panel(client, user)


if __name__ == "__main__":
    main()
