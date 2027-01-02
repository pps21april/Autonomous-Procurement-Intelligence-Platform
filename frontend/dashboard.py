"""ProcureAI — Streamlit Executive Dashboard (Day 6).

Run locally:
    uv run streamlit run frontend/dashboard.py
"""

from __future__ import annotations

import mimetypes
import os
import sys
import time
from html import escape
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
    COLORS,
    WEIGHT_COLORS,
    WEIGHT_LABELS,
    format_indian_money,
    inject_custom_css,
    render_agent_stepper,
    render_card_heading,
    render_card_subtitle,
    render_email_draft_box,
    render_email_meta_strip,
    render_executive_summary_banner,
    render_kpi_card,
    render_notice_card,
    render_page_header,
    render_polling_status,
    render_rag_hit_card,
    render_run_status_row,
    render_sidebar_brand,
    render_sidebar_status,
    render_sidebar_user_block,
    render_upload_summary_chips,
    render_weight_slider_label,
    render_weights_chips,
    render_weights_header,
    render_weights_stacked_bar,
)

# ── Runtime configuration ────────────────────────────────────────────────────

API_BASE_URL = os.getenv("API_BASE_URL", "http://localhost:8000").rstrip("/")
SHOW_DEMO_LOGIN = os.getenv("SHOW_DEMO_LOGIN", "true").strip().lower() in {"1", "true", "yes"}
try:
    MAX_UPLOAD_SIZE_MB = max(1, min(100, int(os.getenv("MAX_UPLOAD_SIZE_MB", "10"))))
except ValueError:
    MAX_UPLOAD_SIZE_MB = 10
SAMPLE_DIR = Path(os.getenv("SAMPLE_QUOTATIONS_DIR", str(_ROOT / "data" / "sample_quotations")))
POLL_INTERVAL_SECONDS = 1.5
MAX_POLL_ITERATIONS = 160  # ~4 minutes safety cap

DEMO_ACCOUNTS: list[tuple[str, str, str]] = [
    ("Analyst", "analyst@procureai.demo", os.getenv("DEMO_ANALYST_PASSWORD", "AnalystDemo123!")),
    ("Manager", "manager@procureai.demo", os.getenv("DEMO_MANAGER_PASSWORD", "ManagerDemo123!")),
    ("Admin", "admin@procureai.demo", os.getenv("DEMO_ADMIN_PASSWORD", "AdminDemo123!")),
]

NAV_PAGES: list[str] = [
    "Analysis Studio",
    "Runs & History",
    "Vendor & Policy Explorer",
    "Admin Panel",
]

PAGE_HEADERS: dict[str, tuple[str, str]] = {
    "Analysis Studio": (
        "Analysis Studio",
        "Compare vendor quotations, score them and get a recommendation for approval.",
    ),
    "Runs & History": (
        "Runs & History",
        "Inspect past RFQs, review analysis runs and compare score sensitivity.",
    ),
    "Vendor & Policy Explorer": (
        "Vendor & Policy Explorer",
        "Browse vendor profiles, purchase order history and policy knowledge search.",
    ),
    "Admin Panel": (
        "Admin Panel",
        "Manage knowledge base indexing, failed run recovery and user accounts.",
    ),
}

DEFAULT_SAMPLE_QUERY = (
    "Compare these vendor quotations for 500 laptops. Consider price, delivery timeline, "
    "warranty, vendor reliability, and our historical purchasing data. Recommend the best "
    "vendor and prepare a negotiation email."
)


DEFAULT_WEIGHTS: dict[str, int] = {
    "price": 40,
    "delivery": 20,
    "warranty": 15,
    "history": 15,
    "compliance": 10,
}


# ── Session helpers ──────────────────────────────────────────────────────────


def _init_session_state() -> None:
    defaults: dict[str, Any] = {
        "auth_token": None,
        "auth_user": None,
        "active_page": "Analysis Studio",
        "active_request_id": None,
        "active_run_id": None,
        "active_query": DEFAULT_SAMPLE_QUERY,
        "last_upload_summary": None,
        "force_extract": False,
        **{f"weight_{k}": v for k, v in DEFAULT_WEIGHTS.items()},
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value


def _get_client(*, require_token: bool = True) -> ProcureAIAPIClient:
    token = st.session_state.get("auth_token") if require_token else None
    return ProcureAIAPIClient(API_BASE_URL, token=token)


def _handle_api_error(exc: APIError) -> None:
    if exc.status_code == 0 or exc.code == "NETWORK_ERROR":
        render_notice_card(
            "Backend unreachable",
            f"Could not connect to the ProcureAI API at {API_BASE_URL}. "
            "Confirm the backend service is running and try again.",
            variant="danger",
            request_id=exc.request_id,
        )
    elif exc.status_code == 401:
        st.session_state["auth_token"] = None
        st.session_state["auth_user"] = None
        render_notice_card(
            "Session expired or unauthorized",
            f"{exc.message}. Please sign in again.",
            variant="danger",
            request_id=exc.request_id,
        )
    elif exc.status_code == 403:
        render_notice_card(
            "Permission denied (RBAC)",
            exc.message,
            variant="warning",
            request_id=exc.request_id,
        )
    elif exc.status_code == 409:
        render_notice_card(
            "Conflict",
            exc.message,
            variant="warning",
            request_id=exc.request_id,
        )
    else:
        render_notice_card(
            f"API error ({exc.status_code})" if exc.status_code else "API error",
            exc.message,
            variant="danger",
            request_id=exc.request_id,
        )


def _do_login(email: str, password: str) -> None:
    client = _get_client(require_token=False)
    with st.spinner("Signing in..."):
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


# ── Sidebar (Brand + Navigation + Health + Auth / RBAC switcher) ─────────────


def _check_backend_health() -> tuple[bool, bool]:
    try:
        health = _get_client(require_token=False).health()
        return True, health.get("database") == "healthy"
    except APIError:
        return False, False


def _render_sidebar() -> tuple[dict[str, Any] | None, bool, bool]:
    user: dict[str, Any] | None = st.session_state.get("auth_user")
    active_page = st.session_state.get("active_page", "Analysis Studio")
    if active_page not in NAV_PAGES:
        active_page = "Analysis Studio"
        st.session_state["active_page"] = active_page

    online, db_ok = _check_backend_health()

    with st.sidebar:
        render_sidebar_brand()

        if user:
            with st.container(key="pai_sb_nav"):
                for page in NAV_PAGES:
                    is_active = page == active_page
                    if (
                        st.button(
                            page,
                            key=f"nav_{page}",
                            type="primary" if is_active else "secondary",
                            use_container_width=True,
                        )
                        and not is_active
                    ):
                        st.session_state["active_page"] = page
                        st.rerun()

        with st.container(key="pai_sb_footer"):
            render_sidebar_status(online=online, db_ok=db_ok)

            if user:
                render_sidebar_user_block(
                    str(user.get("full_name") or "User"),
                    str(user.get("email") or ""),
                )

                if SHOW_DEMO_LOGIN:
                    st.markdown(
                        '<div class="pai-sb-role-label">Switch role (demo)</div>',
                        unsafe_allow_html=True,
                    )
                    with st.container(key="pai_sb_roles"):
                        cols = st.columns(3, gap="small")
                        for col, (label, email, pwd) in zip(cols, DEMO_ACCOUNTS, strict=True):
                            is_current = user.get("email") == email
                            with col:
                                if st.button(
                                    label,
                                    key=f"switch_{label}",
                                    type="primary" if is_current else "secondary",
                                    disabled=is_current,
                                    use_container_width=True,
                                ):
                                    _do_login(email, pwd)

                with st.container(key="pai_sb_signout"):
                    if st.button("Sign out", key="sb_signout_btn", use_container_width=True):
                        st.session_state["auth_token"] = None
                        st.session_state["auth_user"] = None
                        st.session_state["active_page"] = "Analysis Studio"
                        st.rerun()
            else:
                st.markdown('<div class="pai-sb-divider"></div>', unsafe_allow_html=True)
                if SHOW_DEMO_LOGIN:
                    st.markdown(
                        '<div class="pai-sb-role-label">Quick demo access</div>',
                        unsafe_allow_html=True,
                    )
                    with st.container(key="pai_sb_guest_roles"):
                        for label, demo_email, demo_pwd in DEMO_ACCOUNTS:
                            if st.button(
                                f"Continue as {label}",
                                key=f"demo_login_{label}",
                                use_container_width=True,
                            ):
                                _do_login(demo_email, demo_pwd)
                else:
                    st.markdown(
                        '<div class="pai-sb-user-email">'
                        "Sign in to access Procurement Studio."
                        "</div>",
                        unsafe_allow_html=True,
                    )

        return user, online, db_ok


def _render_backend_offline_view(*, key_prefix: str = "guest") -> None:
    """Render a polished fallback card when the FastAPI backend is unreachable."""
    with st.container(border=True, key=f"pai_card_offline_{key_prefix}"):
        offline_badge = (
            f'<span class="pai-badge" style="color:{COLORS["danger"]};'
            f'background:{COLORS["danger_bg"]};border:1px solid #F5C2BE;">'
            "Backend offline</span>"
        )
        render_card_heading("Cannot reach ProcureAI API", badge_html=offline_badge)
        render_card_subtitle(
            f"No response from {API_BASE_URL}/api/v1/health. "
            "Start the backend service and retry the connection."
        )
        st.markdown(
            '<code class="pai-offline-code">docker compose up --build</code>'
            '<code class="pai-offline-code">'
            "uv run uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload"
            "</code>",
            unsafe_allow_html=True,
        )
        if st.button(
            "Retry connection",
            key=f"pai_retry_conn_{key_prefix}",
            type="primary",
            use_container_width=True,
        ):
            st.rerun()


# ── Sign-In View (centered white card on #F4F6FA canvas) ─────────────────────


def _render_sign_in(*, compact: bool = False) -> None:
    if compact:
        _render_sign_in_card()
        return
    st.markdown("<div style='height: 6vh;'></div>", unsafe_allow_html=True)
    _, center, _ = st.columns([1, 1.35, 1])
    with center:
        _render_sign_in_card()


def _render_sign_in_card() -> None:
    with st.container(border=True, key="pai_signin_card"):
        st.markdown(
            '<div class="pai-signin-head">'
            '<span class="pai-signin-eyebrow">Enterprise Workspace</span>'
            '<h1 class="pai-signin-title">Sign in to ProcureAI</h1>'
            '<p class="pai-signin-sub">'
            "Upload vendor quotations, run multi-agent comparisons and review approvals."
            "</p></div>",
            unsafe_allow_html=True,
        )

        with st.form("login_form"):
            email = st.text_input("Email", value="analyst@procureai.demo")
            password = st.text_input("Password", type="password", placeholder="Enter your password")
            submitted = st.form_submit_button(
                "Sign in", type="primary", use_container_width=True
            )
            if submitted:
                _do_login(email, password)

        if SHOW_DEMO_LOGIN:
            st.markdown(
                '<div class="pai-signin-divider">OR CONTINUE WITH A DEMO ROLE</div>',
                unsafe_allow_html=True,
            )
            cols = st.columns(3, gap="small")
            for col, (label, demo_email, demo_pwd) in zip(cols, DEMO_ACCOUNTS, strict=True):
                with col:
                    if st.button(
                        label,
                        key=f"card_demo_{label}",
                        type="secondary",
                        use_container_width=True,
                    ):
                        _do_login(demo_email, demo_pwd)
            st.caption(
                "Demo buttons authenticate against `POST /api/v1/auth/login` "
                "to demonstrate RBAC separation of duties."
            )


# ── Analysis Studio helpers ──────────────────────────────────────────────────


def _render_result_view(
    result: dict[str, Any],
    *,
    user_role: str,
    client: ProcureAIAPIClient,
) -> None:
    run_id = str(result["id"])
    short_id = run_id[:8]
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

    # ── Run Overview Card: status row + downloads + 7-stage stepper ──────────
    with st.container(border=True, key=f"pai_card_run_overview_{short_id}"):
        h_left, h_right = st.columns([3, 2], vertical_alignment="center")
        with h_left:
            render_run_status_row(
                run_id,
                status,
                approval_status,
                degraded=bool(result.get("degraded")),
            )
            if result.get("degraded"):
                render_card_subtitle(
                    "Executed in degraded fallback mode (deterministic rules used)."
                )
        with h_right:
            if status in {"completed", "awaiting_approval"}:
                d1, d2 = st.columns(2, gap="small")
                with d1:
                    if st.button(
                        "Prepare PDF Report",
                        key=f"prep_pdf_{run_id}",
                        use_container_width=True,
                    ):
                        with st.spinner("Generating PDF report..."):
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
                    if st.button(
                        "Prepare Markdown",
                        key=f"prep_md_{run_id}",
                        use_container_width=True,
                    ):
                        with st.spinner("Generating Markdown report..."):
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

        render_agent_stepper(
            status=status,
            current_node=result.get("current_node"),
            negotiation_requested=bool(result.get("negotiation_requested")),
            completed_nodes=completed_nodes,
            failed_nodes=failed_nodes,
        )

    # ── Failed Run Recovery Card ─────────────────────────────────────────────
    if status == "failed":
        st.markdown('<div class="pai-section-gap"></div>', unsafe_allow_html=True)
        with st.container(border=True, key=f"pai_card_run_failed_{short_id}"):
            render_notice_card(
                f"Run failed at {result.get('current_node') or 'unknown node'}",
                f"Error class: {result.get('last_error_class') or 'unknown'} · "
                f"Retries: {result.get('retry_count', 0)}",
                variant="danger",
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
                render_notice_card(
                    "Admin role required",
                    "Switch to Admin role in the sidebar to resume this run from its saved "
                    "checkpoint.",
                    variant="info",
                )

    # ── Recommendation KPI Strip & Executive Summary Banner ──────────────────
    if recommendation and recommendation.get("recommended_vendor_code"):
        st.markdown('<div class="pai-section-gap"></div>', unsafe_allow_html=True)
        rec_cur = recommendation.get("currency") or "INR"
        c1, c2, c3, c4, c5 = st.columns(5, gap="small")
        with c1:
            render_kpi_card(
                "Recommended Vendor",
                str(recommendation.get("recommended_vendor_code")),
                str(recommendation.get("recommended_vendor_name") or ""),
                accent=COLORS["primary"],
            )
        with c2:
            ws = recommendation.get("weighted_score")
            render_kpi_card(
                "Weighted Score",
                f"{ws:.1f}/100" if ws is not None else "N/A",
                accent=COLORS["success"],
            )
        with c3:
            render_kpi_card(
                "Quoted Total",
                format_indian_money(recommendation.get("total_price"), rec_cur),
                accent="#17287A",
            )
        with c4:
            render_kpi_card(
                "Delivery / Warranty",
                f"{recommendation.get('delivery_days')}d / "
                f"{recommendation.get('warranty_months')}mo",
                accent="#0F8B8D",
            )
        with c5:
            render_kpi_card(
                "Confidence",
                str(recommendation.get("confidence") or "N/A").upper(),
                f"Revisions: {result.get('revision_count', 0)}",
                accent="#8A4FBF",
            )

        narr = recommendation.get("narrative") or {}
        appr_req = recommendation.get("approval_requirement") or {}
        if narr.get("executive_summary"):
            render_executive_summary_banner(
                str(narr["executive_summary"]),
                approval_requirement=appr_req,
            )
        elif appr_req.get("required_approver"):
            render_notice_card(
                "Policy Approval Requirement",
                f"{appr_req['required_approver']} · "
                f"Quotes evaluated: {appr_req.get('quotations_evaluated')} / "
                f"min required: {appr_req.get('min_quotations_required')}",
                variant="info",
            )

    st.markdown('<div class="pai-section-gap"></div>', unsafe_allow_html=True)

    # ── Detailed Inspection Pill Sub-Tabs ────────────────────────────────────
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
            with st.container(border=True, key=f"pai_card_vendor_table_{short_id}"):
                count_chip = f'<span class="pai-chip info">{len(scores)} vendors</span>'
                render_card_heading("Vendor Comparison", badge_html=count_chip)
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
                render_weights_chips(result.get("weights") or {})

            st.markdown('<div class="pai-section-gap"></div>', unsafe_allow_html=True)

            with st.container(border=True, key=f"pai_card_vendor_charts_{short_id}"):
                render_card_heading("Scoring & Value Analytics")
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
            with st.container(border=True, key=f"pai_card_vendor_empty_{short_id}"):
                render_notice_card(
                    "No scores yet",
                    "No vendor scores are available yet for this analysis run.",
                    variant="info",
                )

    with sub_neg:
        if not neg_strategy and not neg_email:
            with st.container(border=True, key=f"pai_card_neg_empty_{short_id}"):
                render_notice_card(
                    "Negotiation skipped",
                    "Supervisor routed this run to compare_only. Include a negotiation request "
                    "in your query to generate strategy and draft vendor emails.",
                    variant="neutral",
                )
        else:
            if neg_strategy:
                with st.container(border=True, key=f"pai_card_neg_strategy_{short_id}"):
                    render_card_heading("Negotiation Strategy")
                    objective = neg_strategy.get("objective") or ""
                    if objective:
                        st.write(objective)
                    targets = neg_strategy.get("targets") or {}
                    if targets:
                        cur = targets.get("currency") or "INR"
                        tc1, tc2, tc3, tc4 = st.columns(4, gap="small")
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
                                accent=COLORS["primary"],
                            )
                        with tc3:
                            render_kpi_card(
                                "Est. Savings",
                                format_indian_money(targets.get("recommended_savings"), cur),
                                accent=COLORS["success"],
                            )
                        with tc4:
                            render_kpi_card(
                                "Target Terms",
                                str(targets.get("target_payment_terms") or "N/A"),
                                f"Warranty: {targets.get('target_warranty_months')} mo",
                                accent=COLORS["warning"],
                            )
                    concessions = neg_strategy.get("target_concessions") or []
                    if concessions:
                        items_html = "".join(
                            f"<li>{escape(str(item))}</li>" for item in concessions
                        )
                        st.markdown(
                            '<div class="pai-kpi-label">Target Concessions</div>'
                            f'<ul class="pai-concessions-list">{items_html}</ul>',
                            unsafe_allow_html=True,
                        )

            if neg_email:
                if neg_strategy:
                    st.markdown('<div class="pai-section-gap"></div>', unsafe_allow_html=True)
                with st.container(border=True, key=f"pai_card_neg_email_{short_id}"):
                    human_chip = (
                        f'<span class="pai-badge" style="color:{COLORS["warning_text"]};'
                        f'background:{COLORS["warning_bg"]};border:1px solid #F4D8B1;">'
                        "Human send required</span>"
                    )
                    render_card_heading("Draft Vendor Email", badge_html=human_chip)
                    render_card_subtitle(
                        "ProcureAI never dispatches emails autonomously. Review and send manually."
                    )
                    render_email_meta_strip(
                        to_vendor=str(neg_email.get("to_vendor_name") or "Vendor"),
                        to_email=str(neg_email.get("to_email") or ""),
                        tone=str(neg_email.get("tone") or "professional"),
                        subject=str(neg_email.get("subject") or ""),
                    )
                    render_email_draft_box(str(neg_email.get("body") or ""))

            if revisions:
                st.markdown('<div class="pai-section-gap"></div>', unsafe_allow_html=True)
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
            with st.container(border=True, key=f"pai_card_rev_empty_{short_id}"):
                render_notice_card(
                    "No quality review",
                    "No quality review data was recorded for this run.",
                    variant="info",
                )
        else:
            passed = bool(review.get("passed"))
            blocking = bool(review.get("has_blocking_warnings"))
            leak = bool(review.get("competitor_leak_detected"))
            with st.container(border=True, key=f"pai_card_rev_summary_{short_id}"):
                gate_badge = (
                    f'<span class="pai-badge" style="color:{COLORS["success"]};'
                    f'background:{COLORS["success_bg"]};border:1px solid #B4E6CE;">Passed</span>'
                    if passed
                    else f'<span class="pai-badge" style="color:{COLORS["danger"]};'
                    f'background:{COLORS["danger_bg"]};border:1px solid #F5C2BE;">'
                    "Needs attention</span>"
                )
                render_card_heading("Quality Review Gate", badge_html=gate_badge)
                rc1, rc2, rc3 = st.columns(3, gap="small")
                with rc1:
                    render_kpi_card(
                        "Review Passed",
                        "YES" if passed else "NO",
                        accent=COLORS["success"] if passed else COLORS["danger"],
                    )
                with rc2:
                    render_kpi_card(
                        "Blocking Warnings",
                        "YES" if blocking else "NO",
                        accent=COLORS["warning"] if blocking else COLORS["success"],
                    )
                with rc3:
                    render_kpi_card(
                        "Competitor Leak",
                        "DETECTED" if leak else "CLEAN",
                        accent=COLORS["danger"] if leak else COLORS["success"],
                    )
                if review.get("summary"):
                    st.write(review.get("summary"))

            findings = review.get("findings") or []
            if findings:
                st.markdown('<div class="pai-section-gap"></div>', unsafe_allow_html=True)
                with st.container(border=True, key=f"pai_card_rev_findings_{short_id}"):
                    f_chip = f'<span class="pai-chip">{len(findings)} findings</span>'
                    render_card_heading("Quality Findings", badge_html=f_chip)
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
                with st.container(border=True, key=f"pai_card_hitl_rbac_{short_id}"):
                    render_notice_card(
                        "Separation of Duties (RBAC)",
                        "Only a Procurement Manager can approve, reject, or request changes on "
                        "a paused run. Use the role switcher in the sidebar to sign in as Manager.",
                        variant="warning",
                    )
            else:
                render_notice_card(
                    "Authorized as Procurement Manager",
                    "Review the recommendation, scoring, and draft email before submitting "
                    "your decision.",
                    variant="success",
                )
                st.markdown('<div class="pai-section-gap"></div>', unsafe_allow_html=True)
                has_blocking = bool(review and review.get("has_blocking_warnings"))

                a_col, r_col, c_col = st.columns(3, gap="medium")
                with (
                    a_col,
                    st.container(border=True, key=f"pai_subcard_approve_{short_id}"),
                    st.form(f"approve_form_{run_id}"),
                ):
                    render_card_heading("Approve")
                    render_card_subtitle("Finalize this run and generate the approved report.")
                    comment = st.text_area("Approval comment (optional)", height=96)
                    override = False
                    if has_blocking:
                        override = st.checkbox(
                            "Override blocking reviewer warnings",
                            value=False,
                        )
                    if st.form_submit_button(
                        "Approve Recommendation", type="primary", use_container_width=True
                    ):
                        with st.spinner("Recording approval and finalizing report..."):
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

                with (
                    r_col,
                    st.container(border=True, key=f"pai_subcard_reject_{short_id}"),
                    st.form(f"reject_form_{run_id}"),
                ):
                    render_card_heading("Reject")
                    render_card_subtitle("Reject the recommendation and record an audit note.")
                    rej_comment = st.text_area("Rejection reason (required)", height=96)
                    with st.container(key=f"pai_btn_danger_reject_{short_id}"):
                        rej_submit = st.form_submit_button(
                            "Reject Recommendation", use_container_width=True
                        )
                    if rej_submit:
                        if len(rej_comment.strip()) < 3:
                            st.error("Please enter at least 3 characters for rejection reason.")
                        else:
                            with st.spinner("Recording rejection..."):
                                try:
                                    client.reject_run(run_id, comment=rej_comment)
                                    st.warning("Run rejected and audit record saved.")
                                    st.rerun()
                                except APIError as exc:
                                    _handle_api_error(exc)

                with (
                    c_col,
                    st.container(border=True, key=f"pai_subcard_changes_{short_id}"),
                    st.form(f"changes_form_{run_id}"),
                ):
                    render_card_heading("Request Changes")
                    render_card_subtitle("Send feedback to revise the negotiation email draft.")
                    fb = st.text_area(
                        "Feedback for Negotiation Agent (min 5 chars)",
                        height=96,
                    )
                    if st.form_submit_button("Request Changes", use_container_width=True):
                        if len(fb.strip()) < 5:
                            st.error("Please provide at least 5 characters of feedback.")
                        else:
                            with st.spinner("Queueing revision..."):
                                try:
                                    client.request_changes(run_id, feedback=fb)
                                    st.info("Revision queued asynchronously. Polling...")
                                    st.rerun()
                                except APIError as exc:
                                    _handle_api_error(exc)
        else:
            with st.container(border=True, key=f"pai_card_hitl_status_{short_id}"):
                render_notice_card(
                    "Approval status",
                    f"Run is currently '{status.replace('_', ' ')}' "
                    f"(approval status: '{approval_status.replace('_', ' ')}').",
                    variant="neutral",
                )

        if decisions:
            st.markdown('<div class="pai-section-gap"></div>', unsafe_allow_html=True)
            with st.container(border=True, key=f"pai_card_hitl_audit_{short_id}"):
                d_chip = f'<span class="pai-chip">{len(decisions)} records</span>'
                render_card_heading("Approval Audit Trail", badge_html=d_chip)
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
                with st.container(border=True, key=f"pai_card_tel_chart_{short_id}"):
                    render_card_heading("Pipeline Execution Latency")
                    st.plotly_chart(fig_lat, use_container_width=True)
                st.markdown('<div class="pai-section-gap"></div>', unsafe_allow_html=True)

            with st.container(border=True, key=f"pai_card_tel_nodes_{short_id}"):
                ne_chip = f'<span class="pai-chip">{len(node_execs)} steps</span>'
                render_card_heading("Node Executions", badge_html=ne_chip)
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
            with st.container(border=True, key=f"pai_card_tel_empty_{short_id}"):
                render_notice_card(
                    "No telemetry recorded",
                    "No node execution telemetry has been recorded for this run yet.",
                    variant="info",
                )

        if tool_calls:
            st.markdown('<div class="pai-section-gap"></div>', unsafe_allow_html=True)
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
            st.markdown('<div class="pai-section-gap"></div>', unsafe_allow_html=True)
            with st.expander(f"Recorded Agent Errors ({len(errors)})", expanded=True):
                st.json(errors)


def _set_active_request_id(request_id: str | None) -> None:
    """Keep active_request_id and its text_input widget key in sync."""
    clean = (request_id or "").strip() or None
    st.session_state["active_request_id"] = clean
    st.session_state["pai_rfq_id_input"] = clean or ""


def _on_rfq_input_change() -> None:
    raw = str(st.session_state.get("pai_rfq_id_input") or "").strip()
    st.session_state["active_request_id"] = raw or None


def _on_query_input_change() -> None:
    st.session_state["active_query"] = str(
        st.session_state.get("pai_business_question_input") or ""
    )


def _render_analysis_setup(client: ProcureAIAPIClient) -> None:
    """Render the 3:2 two-column Analysis Studio setup workspace matching Main.dc.html."""
    with st.container(key="pai_as_grid"):
        c_left, c_right = st.columns([3, 2], gap="large")

        with c_left, st.container(key="pai_as_left_col"):
            # ── Card 1: Vendor quotations ────────────────────────────────────
            with st.container(border=True, key="pai_as_card_quotes"):
                render_card_heading("Vendor quotations")
                uploaded_files = st.file_uploader(
                    "Vendor quotations",
                    type=["pdf", "xlsx", "docx"],
                    accept_multiple_files=True,
                    label_visibility="collapsed",
                    key="pai_quotation_uploader",
                    help=(
                        f"Max {MAX_UPLOAD_SIZE_MB} MB per file. "
                        "SHA-256 deduplication prevents duplicate inserts."
                    ),
                )

                if uploaded_files:
                    st.markdown(
                        '<div class="pai-upload-chips">'
                        f'<span class="pai-chip info">{len(uploaded_files)} file'
                        f'{"s" if len(uploaded_files) != 1 else ""} queued</span>'
                        "</div>",
                        unsafe_allow_html=True,
                    )
                    if st.button(
                        "Upload selected files",
                        key="pai_upload_selected_btn",
                        type="primary",
                        use_container_width=True,
                    ):
                        payload_files = [
                            (f.name, f.getvalue(), f.type or "application/octet-stream")
                            for f in uploaded_files
                        ]
                        with st.spinner("Uploading and hashing quotations..."):
                            try:
                                resp = client.upload_quotations(
                                    files=payload_files,
                                    request_id=None,
                                    user_query=st.session_state["active_query"],
                                )
                                _set_active_request_id(resp["request_id"])
                                st.session_state["active_run_id"] = None
                                st.session_state["last_upload_summary"] = resp
                                st.rerun()
                            except APIError as exc:
                                _handle_api_error(exc)

                with st.container(key="pai_sample_btn"):
                    if st.button(
                        "Load 500-laptop sample pack",
                        key="pai_load_sample_pack",
                        type="secondary",
                        use_container_width=True,
                    ):
                        sample_files = _load_sample_files()
                        if not sample_files:
                            st.error(f"No sample quotations found in `{SAMPLE_DIR}`.")
                        else:
                            with st.spinner("Loading 500-laptop sample pack..."):
                                try:
                                    resp = client.upload_quotations(
                                        files=sample_files,
                                        user_query=st.session_state["active_query"],
                                    )
                                    _set_active_request_id(resp["request_id"])
                                    st.session_state["active_run_id"] = None
                                    st.session_state["last_upload_summary"] = resp
                                    st.rerun()
                                except APIError as exc:
                                    _handle_api_error(exc)

                last_summary = st.session_state.get("last_upload_summary")
                if isinstance(last_summary, dict) and last_summary.get("request_id") == (
                    st.session_state.get("active_request_id")
                ):
                    render_upload_summary_chips(last_summary)

            # ── Card 2: Request details ──────────────────────────────────────
            with st.container(border=True, key="pai_as_card_request"):
                render_card_heading("Request details")
                active_req = st.session_state.get("active_request_id") or ""
                if "pai_rfq_id_input" not in st.session_state:
                    st.session_state["pai_rfq_id_input"] = active_req
                st.text_input(
                    "Active RFQ request ID",
                    placeholder="Upload quotations or select an RFQ in Runs & History",
                    key="pai_rfq_id_input",
                    on_change=_on_rfq_input_change,
                )

                if "pai_business_question_input" not in st.session_state:
                    st.session_state["pai_business_question_input"] = st.session_state[
                        "active_query"
                    ]
                st.text_area(
                    "Business question",
                    height=116,
                    key="pai_business_question_input",
                    on_change=_on_query_input_change,
                )

        # ── Right Column — Card 3: Scoring weights ───────────────────────────
        with c_right, st.container(border=True, key="pai_as_card_weights"):
            current_weights: dict[str, int] = {
                key: int(st.session_state.get(f"weight_{key}", DEFAULT_WEIGHTS[key]))
                for key in WEIGHT_COLORS
            }
            total_w = sum(current_weights.values())

            render_weights_header(total_w)
            render_weights_stacked_bar(current_weights)

            slider_values: dict[str, int] = {}
            for key in WEIGHT_COLORS:
                with st.container(key=f"pai_w_{key}"):
                    render_weight_slider_label(key, current_weights[key])
                    slider_values[key] = int(
                        st.slider(
                            label=WEIGHT_LABELS[key],
                            min_value=0,
                            max_value=100,
                            step=5,
                            key=f"weight_{key}",
                            label_visibility="collapsed",
                        )
                    )

            with st.container(key="pai_force_extract"):
                force_extract = st.checkbox(
                    "Force re-extract documents",
                    key="force_extract",
                )

            live_total = sum(slider_values.values())
            can_run = bool(st.session_state.get("active_request_id")) and live_total == 100
            with st.container(key="pai_run_btn"):
                if st.button(
                    "Run analysis",
                    key="pai_run_analysis_btn",
                    type="primary",
                    disabled=not can_run,
                    use_container_width=True,
                ):
                    with st.spinner("Starting multi-agent analysis..."):
                        try:
                            run_resp = client.start_analysis(
                                request_id=st.session_state["active_request_id"],
                                user_query=st.session_state["active_query"],
                                weights={k: float(v) for k, v in slider_values.items()},
                                force_extract=force_extract,
                            )
                            st.session_state["active_run_id"] = run_resp["id"]
                            st.rerun()
                        except APIError as exc:
                            _handle_api_error(exc)

            if live_total != 100:
                st.markdown(
                    f'<div class="pai-weights-hint">'
                    f"Weights must sum to 100% (currently {live_total}%)."
                    f"</div>",
                    unsafe_allow_html=True,
                )


def _render_analysis_studio(client: ProcureAIAPIClient, user: dict[str, Any]) -> None:
    user_role = str(user.get("role", "analyst"))
    active_run_id = st.session_state.get("active_run_id")

    if not active_run_id:
        _render_analysis_setup(client)
        return

    req_id = st.session_state.get("active_request_id") or ""
    w_summary = "/".join(
        str(int(st.session_state.get(f"weight_{k}", DEFAULT_WEIGHTS[k])))
        for k in WEIGHT_COLORS
    )
    rfq_label = f"RFQ {req_id[:8]}… · " if req_id else ""
    expander_label = f"Edit inputs / start new run — {rfq_label}Weights {w_summary}"
    with (
        st.container(key="pai_as_setup_expander"),
        st.expander(expander_label, expanded=False),
    ):
        _render_analysis_setup(client)

    status_placeholder = st.empty()
    try:
        status_resp = client.get_run_status(active_run_id)
    except APIError as exc:
        _handle_api_error(exc)
        return

    if status_resp["status"] in {"queued", "running"}:
        for _ in range(MAX_POLL_ITERATIONS):
            with (
                status_placeholder.container(),
                st.container(border=True, key=f"pai_card_polling_{active_run_id[:8]}"),
            ):
                render_run_status_row(
                    active_run_id,
                    str(status_resp["status"]),
                    str(status_resp.get("approval_status") or status_resp["status"]),
                )
                render_polling_status(
                    "Executing multi-agent workflow — current node: "
                    f"{status_resp.get('current_node') or 'initializing'}"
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
    try:
        rfqs_resp = client.list_procurement_requests(limit=50)
    except APIError as exc:
        _handle_api_error(exc)
        return

    rfqs = rfqs_resp.get("items") or []
    if not rfqs:
        with st.container(border=True, key="pai_card_rfq_empty"):
            render_notice_card(
                "No procurement requests yet",
                "Upload quotations in Analysis Studio to create your first RFQ and analysis run.",
                variant="info",
            )
            if st.button("Go to Analysis Studio", type="primary", key="pai_empty_go_studio"):
                st.session_state["active_page"] = "Analysis Studio"
                st.rerun()
        return

    options = {
        f"{r['title'][:45]} — {r['quotation_count']} quotes ({str(r['id'])[:8]}…)": r["id"]
        for r in rfqs
    }
    with st.container(border=True, key="pai_card_rfq_selector"):
        rfq_chip = f'<span class="pai-chip info">{len(rfqs)} RFQs</span>'
        render_card_heading("Select RFQ", badge_html=rfq_chip)
        render_card_subtitle("Choose a procurement request to inspect its execution history.")
        selected_label = st.selectbox(
            "Select RFQ",
            list(options.keys()),
            label_visibility="collapsed",
        )
        selected_req_id = options[selected_label]

    try:
        runs = client.list_rfq_runs(selected_req_id)
    except APIError as exc:
        _handle_api_error(exc)
        return

    st.markdown('<div class="pai-section-gap"></div>', unsafe_allow_html=True)

    if not runs:
        with st.container(border=True, key="pai_card_runs_empty"):
            render_card_heading("Analysis Runs")
            render_notice_card(
                "No analysis runs yet",
                "This RFQ has quotations ready but no executed analysis runs.",
                variant="neutral",
            )
            if st.button("Load RFQ into Analysis Studio", type="primary"):
                _set_active_request_id(selected_req_id)
                st.session_state["active_run_id"] = None
                st.session_state["active_page"] = "Analysis Studio"
                st.rerun()
        return

    with st.container(border=True, key="pai_card_runs_table"):
        runs_chip = f'<span class="pai-chip info">{len(runs)} runs</span>'
        render_card_heading("Analysis Runs", badge_html=runs_chip)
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
        act_left, act_right = st.columns([3, 2], vertical_alignment="bottom")
        with act_left:
            chosen_run_label = st.selectbox("Inspect Run", list(run_options.keys()))
            chosen_run_id = run_options[chosen_run_label]
        with act_right:
            if st.button(
                "Open in Analysis Studio",
                type="primary",
                key="pai_open_selected_run",
                use_container_width=True,
            ):
                _set_active_request_id(selected_req_id)
                st.session_state["active_run_id"] = chosen_run_id
                st.session_state["active_page"] = "Analysis Studio"
                st.rerun()

    if len(runs) >= 2:
        st.markdown('<div class="pai-section-gap"></div>', unsafe_allow_html=True)
        with st.container(border=True, key="pai_card_run_comparison"):
            render_card_heading("Cross-Run Score Comparison")
            render_card_subtitle(
                "Compare vendor weighted scores across up to 5 recent runs to evaluate "
                "sensitivity to weight changes."
            )
            if st.button(
                "Load Cross-Run Score Comparison Chart",
                key=f"pai_load_cmp_{str(selected_req_id)[:8]}",
            ):
                detailed: list[dict[str, Any]] = []
                with st.spinner("Loading run results for comparison..."):
                    for r in runs[:5]:
                        try:
                            detailed.append(client.get_run_result(r["id"]))
                        except APIError:
                            continue
                fig_cmp = build_run_comparison_chart(detailed)
                if fig_cmp:
                    st.plotly_chart(fig_cmp, use_container_width=True)
                else:
                    render_notice_card(
                        "Not enough scored runs",
                        "Execute at least two scored runs to compare vendor sensitivity.",
                        variant="info",
                    )


# ── Vendor & Policy Explorer tab ─────────────────────────────────────────────


def _render_vendor_policy_explorer(client: ProcureAIAPIClient) -> None:
    v_tab, rag_tab = st.tabs(["Vendor Directory & PO History", "RAG Policy & History Search"])

    with v_tab:
        with st.container(border=True, key="pai_card_vendor_filters"):
            render_card_heading("Filter Vendors")
            fc1, fc2 = st.columns([2, 1])
            with fc1:
                cat_filter = st.text_input(
                    "Category filter (optional)",
                    placeholder="e.g. IT Hardware",
                )
            with fc2:
                active_opt = st.selectbox(
                    "Active Status",
                    ["All", "Active only", "Inactive only"],
                )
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

        st.markdown('<div class="pai-section-gap"></div>', unsafe_allow_html=True)

        vendors = vendors_resp.get("items") or []
        if not vendors:
            with st.container(border=True, key="pai_card_vendors_empty"):
                render_notice_card(
                    "No matching vendors",
                    "No vendors matched the selected category or status filters.",
                    variant="info",
                )
        else:
            with st.container(border=True, key="pai_card_vendors_table"):
                v_chip = f'<span class="pai-chip info">{len(vendors)} vendors</span>'
                render_card_heading("Vendor Directory", badge_html=v_chip)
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

            st.markdown('<div class="pai-section-gap"></div>', unsafe_allow_html=True)

            with st.container(border=True, key="pai_card_po_history"):
                render_card_heading("Purchase Order History")
                v_map = {f"{v['code']} — {v['name']}": v["id"] for v in vendors}
                sel_vendor = st.selectbox("Select vendor", list(v_map.keys()))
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
                        render_notice_card(
                            "No purchase orders",
                            "No historical purchase orders are recorded for this vendor.",
                            variant="neutral",
                        )
                except APIError as exc:
                    _handle_api_error(exc)

    with rag_tab:
        submitted = False
        q = ""
        scope = "both"
        top_k = 4
        only_active = False

        with st.container(border=True, key="pai_card_rag_search"):
            render_card_heading("Semantic Search")
            render_card_subtitle(
                "Query procurement policies and historical vendor performance using ChromaDB "
                "and Sentence Transformers."
            )
            with st.form("rag_search_form"):
                q = st.text_input(
                    "Query",
                    value=(
                        "What approval authority is required for IT hardware "
                        "purchases above 25 lakh INR?"
                    ),
                )
                sc1, sc2, sc3 = st.columns([2, 2, 1.5], vertical_alignment="bottom")
                with sc1:
                    scope = st.selectbox("Scope", ["both", "policies", "vendor_history"])
                with sc2:
                    top_k = st.slider("Top K", 1, 10, 4)
                with sc3:
                    only_active = st.checkbox("Active vendors only", value=False)
                submitted = st.form_submit_button("Search Knowledge Base", type="primary")

        if submitted and q.strip():
            st.markdown('<div class="pai-section-gap"></div>', unsafe_allow_html=True)
            with st.spinner("Searching knowledge base..."):
                try:
                    res = client.search_rag(
                        query=q,
                        scope=scope,  # type: ignore[arg-type]
                        top_k=top_k,
                        only_active=only_active,
                    )
                    results = res.get("results") or []
                    if not results:
                        with st.container(border=True, key="pai_card_rag_empty"):
                            render_notice_card(
                                "No matching chunks found",
                                "Try broadening your query or re-indexing the knowledge base in "
                                "the Admin Panel.",
                                variant="info",
                            )
                    else:
                        render_card_heading(
                            "Search Results",
                            badge_html=(
                                f'<span class="pai-chip info">{len(results)} matches</span>'
                            ),
                        )
                        for idx, hit in enumerate(results, 1):
                            render_rag_hit_card(idx, hit)
                except APIError as exc:
                    _handle_api_error(exc)
        else:
            st.markdown('<div class="pai-section-gap"></div>', unsafe_allow_html=True)
            with st.container(border=True, key="pai_card_rag_idle"):
                render_notice_card(
                    "Ready to search",
                    "Enter a policy or vendor history question above and select "
                    "Search Knowledge Base to inspect ranked source chunks.",
                    variant="neutral",
                )


# ── Admin Panel tab ──────────────────────────────────────────────────────────


def _render_admin_panel(client: ProcureAIAPIClient, user: dict[str, Any]) -> None:
    if user.get("role") != "admin":
        with st.container(border=True, key="pai_card_admin_rbac"):
            role_chip = (
                f'<span class="pai-badge" style="color:{COLORS["warning_text"]};'
                f'background:{COLORS["warning_bg"]};border:1px solid #F4D8B1;">'
                "Restricted</span>"
            )
            render_card_heading("Admin access required", badge_html=role_chip)
            render_notice_card(
                "Role-based access control (RBAC)",
                "Only Admin users can reindex ChromaDB, resume failed runs from checkpoints, "
                "or manage user accounts. Use the role switcher in the sidebar to switch to Admin.",
                variant="warning",
            )
        return

    op1, op2 = st.columns(2, gap="medium")

    with op1, st.container(border=True, key="pai_card_admin_reindex"):
        render_card_heading("ChromaDB Knowledge Base Reindex")
        render_card_subtitle("Idempotently re-indexes .md policies and live SQL vendors/POs.")
        if st.button("Reindex Knowledge Base", type="primary", use_container_width=True):
            with st.spinner("Embedding and updating ChromaDB collections..."):
                try:
                    resp = client.reindex_rag()
                    st.success("Reindex complete!")
                    st.json(resp)
                except APIError as exc:
                    _handle_api_error(exc)

    with op2, st.container(border=True, key="pai_card_admin_retry"):
        render_card_heading("Resume Failed Run")
        render_card_subtitle("Trigger /retry to resume a failed run from its last checkpoint.")
        retry_id = st.text_input(
            "Failed Analysis Run UUID",
            placeholder="xxxxxxxx-xxxx-...",
            help="Copy a failed run UUID from Runs & History.",
        )
        if st.button("Trigger /retry", disabled=not retry_id.strip(), use_container_width=True):
            with st.spinner("Scheduling checkpoint retry..."):
                try:
                    resp = client.retry_run(retry_id.strip())
                    st.success(f"Retry scheduled for `{resp['id']}` (status: `{resp['status']}`).")
                    st.session_state["active_run_id"] = resp["id"]
                except APIError as exc:
                    _handle_api_error(exc)

    st.markdown('<div class="pai-section-gap"></div>', unsafe_allow_html=True)

    try:
        users_resp = client.list_users(limit=100)
        users = users_resp.get("items") or []
    except APIError as exc:
        _handle_api_error(exc)
        users = []

    with st.container(border=True, key="pai_card_admin_users"):
        u_chip = f'<span class="pai-chip info">{len(users)} users</span>'
        render_card_heading("User Management", badge_html=u_chip)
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
        else:
            render_notice_card(
                "No users returned",
                "No user accounts were loaded from the backend API.",
                variant="neutral",
            )

    st.markdown('<div class="pai-section-gap"></div>', unsafe_allow_html=True)

    with (
        st.container(border=True, key="pai_card_admin_create_user"),
        st.form("create_user_form"),
    ):
        render_card_heading("Create New User")
        render_card_subtitle("Provision an analyst, procurement manager, or administrator.")
        uf1, uf2 = st.columns(2)
        with uf1:
            nu_name = st.text_input("Full Name", placeholder="Jane Doe")
            nu_email = st.text_input("Email", placeholder="jane@company.com")
        with uf2:
            nu_pwd = st.text_input(
                "Password (min 8 chars)",
                type="password",
                placeholder="Enter a strong password",
            )
            nu_role = st.selectbox("Role", ["analyst", "procurement_manager", "admin"])
        if st.form_submit_button("Create User", type="primary"):
            with st.spinner("Creating user account..."):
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
        page_title="ProcureAI — Procurement Intelligence",
        page_icon="📊",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    inject_custom_css(max_upload_size_mb=MAX_UPLOAD_SIZE_MB)
    _init_session_state()

    user, online, db_ok = _render_sidebar()

    if not user:
        if not online:
            st.markdown("<div style='height: 4vh;'></div>", unsafe_allow_html=True)
            _, off_center, _ = st.columns([1, 1.35, 1])
            with off_center:
                _render_backend_offline_view(key_prefix="guest")
                st.markdown('<div class="pai-section-gap"></div>', unsafe_allow_html=True)
                with st.expander("Show sign-in form anyway", expanded=False):
                    _render_sign_in(compact=True)
            return
        _render_sign_in()
        return

    active_page = st.session_state.get("active_page", "Analysis Studio")
    if active_page not in NAV_PAGES:
        active_page = "Analysis Studio"
        st.session_state["active_page"] = active_page

    page_title, page_subtitle = PAGE_HEADERS[active_page]
    render_page_header(page_title, page_subtitle)

    if not online:
        _render_backend_offline_view(key_prefix="auth")
        st.markdown('<div class="pai-section-gap"></div>', unsafe_allow_html=True)
    elif not db_ok:
        render_notice_card(
            "Database health degraded",
            "The backend API is online, but the database health check failed. "
            "Some queries or actions may be unavailable.",
            variant="warning",
        )
        st.markdown('<div class="pai-section-gap"></div>', unsafe_allow_html=True)

    client = _get_client()
    if active_page == "Analysis Studio":
        _render_analysis_studio(client, user)
    elif active_page == "Runs & History":
        _render_runs_history(client)
    elif active_page == "Vendor & Policy Explorer":
        _render_vendor_policy_explorer(client)
    elif active_page == "Admin Panel":
        _render_admin_panel(client, user)


if __name__ == "__main__":
    main()
