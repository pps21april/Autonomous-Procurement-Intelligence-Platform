"""Corporate UI styling, KPI cards, formatting helpers, and agent pipeline stepper."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from html import escape
from typing import Any

import streamlit as st

PIPELINE_STAGES: list[tuple[str, str, str]] = [
    ("supervisor", "Supervisor", "Intent Routing"),
    ("document_agent", "Document", "PDF/XLSX/DOCX"),
    ("research_agent", "Research", "SQL + RAG"),
    ("evaluation_agent", "Evaluation", "Weighted Scoring"),
    ("negotiation_agent", "Negotiation", "Strategy & Draft"),
    ("reviewer_agent", "Reviewer", "Quality Gate"),
    ("human_approval", "HITL Approval", "Manager Sign-Off"),
]

_STATUS_BADGE_MAP: dict[str, tuple[str, str]] = {
    "queued": ("#64748B", "#F1F5F9"),
    "running": ("#2563EB", "#EFF6FF"),
    "awaiting_approval": ("#B45309", "#FFFBEB"),
    "pending_approval": ("#B45309", "#FFFBEB"),
    "revision_requested": ("#7C3AED", "#F5F3FF"),
    "completed": ("#059669", "#ECFDF5"),
    "approved": ("#059669", "#ECFDF5"),
    "rejected": ("#B91C1C", "#FEF2F2"),
    "failed": ("#B91C1C", "#FEF2F2"),
    "not_required": ("#0F766E", "#F0FDFA"),
}


def inject_custom_css() -> None:
    """Inject clean corporate dashboard styling."""
    st.markdown(
        """
        <style>
        .block-container { padding-top: 1.4rem; padding-bottom: 2.5rem; max-width: 1320px; }
        .pai-hero {
            background: linear-gradient(125deg, #0F172A 0%, #1E293B 60%, #1D4ED8 100%);
            color: #FFFFFF;
            padding: 1.15rem 1.45rem;
            border-radius: 12px;
            margin-bottom: 1rem;
            box-shadow: 0 4px 14px rgba(15, 23, 42, 0.14);
        }
        .pai-hero h1 { color: #FFFFFF; margin: 0; font-size: 1.55rem; font-weight: 700; }
        .pai-hero p { color: #CBD5E1; margin: 0.25rem 0 0; font-size: 0.88rem; }
        .pai-card {
            background: #F8FAFC;
            border: 1px solid #E2E8F0;
            border-radius: 10px;
            padding: 0.85rem 1rem;
            height: 100%;
        }
        .pai-kpi-label {
            font-size: 0.72rem;
            font-weight: 700;
            color: #64748B;
            text-transform: uppercase;
            letter-spacing: 0.04em;
        }
        .pai-kpi-value {
            font-size: 1.25rem;
            font-weight: 700;
            color: #0F172A;
            margin-top: 0.2rem;
        }
        .pai-kpi-sub { font-size: 0.78rem; color: #475569; margin-top: 0.15rem; }
        .pai-badge {
            display: inline-block;
            padding: 0.2rem 0.62rem;
            border-radius: 999px;
            font-size: 0.73rem;
            font-weight: 700;
            letter-spacing: 0.03em;
            text-transform: uppercase;
        }
        .pai-stepper {
            display: grid;
            grid-template-columns: repeat(7, minmax(0, 1fr));
            gap: 0.45rem;
            margin: 0.75rem 0 1rem;
        }
        .pai-step {
            border-radius: 8px;
            padding: 0.52rem 0.45rem;
            text-align: center;
            border: 1px solid #E2E8F0;
            background: #F8FAFC;
        }
        .pai-step.done { background: #ECFDF5; border-color: #10B981; }
        .pai-step.active { background: #EFF6FF; border-color: #2563EB; border-width: 2px; }
        .pai-step.paused { background: #FFFBEB; border-color: #D97706; border-width: 2px; }
        .pai-step.failed { background: #FEF2F2; border-color: #DC2626; border-width: 2px; }
        .pai-step.skipped { background: #F1F5F9; border-color: #CBD5E1; opacity: 0.65; }
        .pai-step-title { font-size: 0.76rem; font-weight: 700; color: #0F172A; }
        .pai-step-sub { font-size: 0.66rem; color: #475569; margin-top: 0.1rem; }
        .pai-step-icon { font-size: 0.85rem; margin-bottom: 0.15rem; }
        .pai-rec-banner {
            background: #ECFDF5;
            border: 1px solid #10B981;
            border-left: 5px solid #059669;
            border-radius: 10px;
            padding: 0.9rem 1.1rem;
            margin-bottom: 0.85rem;
        }
        .pai-email-box {
            background: #FFFFFF;
            border: 1px solid #CBD5E1;
            border-left: 4px solid #D97706;
            border-radius: 8px;
            padding: 0.85rem 1rem;
            font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
            font-size: 0.82rem;
            white-space: pre-wrap;
            color: #0F172A;
        }
        @media (max-width: 900px) {
            .pai-stepper { grid-template-columns: repeat(2, minmax(0, 1fr)); }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def format_indian_money(amount: Any, currency: str | None = "INR") -> str:
    """Format currency amounts with Indian grouping for INR."""
    if amount is None or amount == "":
        return "N/A"
    cur = (currency or "INR").upper()
    try:
        dec = Decimal(str(amount))
    except (InvalidOperation, ValueError):
        return f"{cur} {amount}"
    whole = int(dec)
    frac = abs(dec - whole)
    frac_str = f"{frac:.2f}"[1:]
    if cur == "INR":
        s = str(abs(whole))
        if len(s) > 3:
            last3, rest = s[-3:], s[:-3]
            groups: list[str] = []
            while len(rest) > 2:
                groups.insert(0, rest[-2:])
                rest = rest[:-2]
            if rest:
                groups.insert(0, rest)
            s = ",".join(groups) + "," + last3
        sign = "-" if whole < 0 else ""
        return f"INR {sign}{s}{frac_str}"
    return f"{cur} {dec:,.2f}"


def status_badge_html(status: str | None) -> str:
    label = (status or "unknown").replace("_", " ")
    fg, bg = _STATUS_BADGE_MAP.get((status or "").lower(), ("#334155", "#E2E8F0"))
    return (
        f'<span class="pai-badge" style="color:{fg};background:{bg};'
        f'border:1px solid {fg}33;">{escape(label)}</span>'
    )


def render_hero(title: str, subtitle: str) -> None:
    st.markdown(
        f'<div class="pai-hero"><h1>{escape(title)}</h1><p>{escape(subtitle)}</p></div>',
        unsafe_allow_html=True,
    )


def render_kpi_card(label: str, value: str, sub: str = "") -> None:
    sub_html = f'<div class="pai-kpi-sub">{escape(sub)}</div>' if sub else ""
    st.markdown(
        f'<div class="pai-card">'
        f'<div class="pai-kpi-label">{escape(label)}</div>'
        f'<div class="pai-kpi-value">{escape(value)}</div>'
        f"{sub_html}</div>",
        unsafe_allow_html=True,
    )


def render_agent_stepper(
    *,
    status: str,
    current_node: str | None,
    negotiation_requested: bool,
    completed_nodes: set[str] | None = None,
    failed_nodes: set[str] | None = None,
) -> None:
    """Render a 7-stage visual progress bar for the LangGraph procurement workflow."""
    done_set = completed_nodes or set()
    fail_set = failed_nodes or set()
    stage_ids = [s[0] for s in PIPELINE_STAGES]

    current_idx = stage_ids.index(current_node) if current_node in stage_ids else -1

    cards_html: list[str] = []
    for idx, (node_id, title, subtitle) in enumerate(PIPELINE_STAGES):
        css = "pending"
        icon = "○"

        is_neg_stage = node_id in {"negotiation_agent", "reviewer_agent", "human_approval"}
        if (
            not negotiation_requested
            and is_neg_stage
            and status in {"completed", "awaiting_approval"}
        ):
            css = "skipped"
            icon = "—"
        elif node_id in fail_set or (status == "failed" and node_id == current_node):
            css = "failed"
            icon = "✕"
        elif status == "awaiting_approval" and node_id == "human_approval":
            css = "paused"
            icon = "⏸"
        elif (
            node_id in done_set
            or status == "completed"
            or (status == "awaiting_approval" and idx < stage_ids.index("human_approval"))
        ):
            css = "done"
            icon = "✓"
        elif status == "running" and node_id == current_node:
            css = "active"
            icon = "●"
        elif current_idx >= 0 and idx < current_idx:
            css = "done"
            icon = "✓"

        cards_html.append(
            f'<div class="pai-step {css}">'
            f'<div class="pai-step-icon">{icon}</div>'
            f'<div class="pai-step-title">{escape(title)}</div>'
            f'<div class="pai-step-sub">{escape(subtitle)}</div>'
            f"</div>"
        )

    st.markdown(f'<div class="pai-stepper">{"".join(cards_html)}</div>', unsafe_allow_html=True)
