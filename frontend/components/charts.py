"""Interactive Plotly charts for vendor scoring, comparisons, and agent telemetry."""

from __future__ import annotations

from typing import Any

import plotly.graph_objects as go

_PALETTE = ["#2563EB", "#059669", "#7C3AED", "#D97706", "#0891B2", "#DC2626"]


def _vendor_label(score_row: dict[str, Any]) -> str:
    name = score_row.get("vendor_name") or score_row.get("original_filename") or "Vendor"
    code = score_row.get("vendor_code")
    return f"{name[:20]} ({code})" if code else name[:24]


def build_component_score_chart(scores: list[dict[str, Any]]) -> go.Figure | None:
    """Grouped bar chart of weighted and component scores (0-100)."""
    plottable = [s for s in scores if s.get("weighted_score") is not None]
    if not plottable:
        return None

    labels = [_vendor_label(s) for s in plottable]
    series = [
        ("Weighted", "weighted_score", "#0F172A"),
        ("Price", "price_score", "#059669"),
        ("Delivery", "delivery_score", "#2563EB"),
        ("Warranty", "warranty_score", "#7C3AED"),
        ("History", "history_score", "#D97706"),
        ("Compliance", "compliance_score", "#0891B2"),
    ]
    fig = go.Figure()
    for name, key, color in series:
        vals = [float(s.get(key)) if s.get(key) is not None else 0.0 for s in plottable]
        fig.add_trace(
            go.Bar(
                name=name,
                x=labels,
                y=vals,
                marker_color=color,
                text=[f"{v:.1f}" for v in vals],
                textposition="outside",
                textfont={"size": 10},
            )
        )
    fig.update_layout(
        title="Weighted & Component Scores (0–100)",
        barmode="group",
        yaxis={"range": [0, 115], "title": "Score"},
        xaxis={"title": ""},
        legend={"orientation": "h", "yanchor": "bottom", "y": 1.02, "xanchor": "right", "x": 1},
        margin={"l": 40, "r": 20, "t": 70, "b": 40},
        height=390,
        template="plotly_white",
    )
    return fig


def build_vendor_radar_chart(scores: list[dict[str, Any]]) -> go.Figure | None:
    """Polar radar comparison of eligible vendors across scoring dimensions."""
    plottable = [s for s in scores if s.get("weighted_score") is not None][:5]
    if not plottable:
        return None

    categories = ["Price", "Delivery", "Warranty", "History", "Compliance"]
    keys = ["price_score", "delivery_score", "warranty_score", "history_score", "compliance_score"]

    fig = go.Figure()
    for idx, s in enumerate(plottable):
        vals = [float(s.get(k)) if s.get(k) is not None else 0.0 for k in keys]
        vals.append(vals[0])
        fig.add_trace(
            go.Scatterpolar(
                r=vals,
                theta=categories + [categories[0]],
                fill="toself",
                name=_vendor_label(s),
                line={"color": _PALETTE[idx % len(_PALETTE)], "width": 2},
                opacity=0.65,
            )
        )
    fig.update_layout(
        title="Multi-Criteria Vendor Profile",
        polar={"radialaxis": {"visible": True, "range": [0, 100]}},
        legend={"orientation": "h", "yanchor": "bottom", "y": -0.22, "xanchor": "center", "x": 0.5},
        margin={"l": 40, "r": 40, "t": 55, "b": 70},
        height=400,
        template="plotly_white",
    )
    return fig


def build_price_vs_score_scatter(scores: list[dict[str, Any]]) -> go.Figure | None:
    """Price vs Weighted Score scatter plot highlighting optimal value vendors."""
    plottable = [
        s
        for s in scores
        if s.get("total_price") is not None and s.get("weighted_score") is not None
    ]
    if not plottable:
        return None

    fig = go.Figure()
    for idx, s in enumerate(plottable):
        eligible = bool(s.get("eligible_for_award", True))
        price = float(s["total_price"])
        wscore = float(s["weighted_score"])
        warranty = int(s.get("warranty_months") or 12)
        delivery = s.get("delivery_days")
        cur = s.get("currency") or "INR"
        fig.add_trace(
            go.Scatter(
                x=[price],
                y=[wscore],
                mode="markers+text",
                name=_vendor_label(s),
                text=[s.get("vendor_code") or _vendor_label(s)],
                textposition="top center",
                marker={
                    "size": max(16, min(38, warranty * 0.9)),
                    "color": _PALETTE[idx % len(_PALETTE)] if eligible else "#94A3B8",
                    "symbol": "circle" if eligible else "x",
                    "line": {"width": 1.5, "color": "#FFFFFF"},
                },
                hovertemplate=(
                    f"<b>{_vendor_label(s)}</b><br>"
                    f"Price: {cur} {price:,.0f}<br>"
                    f"Score: {wscore:.1f}/100<br>"
                    f"Delivery: {delivery} days<br>"
                    f"Warranty: {warranty} mo<br>"
                    f"Eligible: {'Yes' if eligible else 'No'}<extra></extra>"
                ),
            )
        )
    cur_label = plottable[0].get("currency") or "INR"
    fig.update_layout(
        title="Total Price vs. Weighted Score (bubble size = warranty)",
        xaxis={"title": f"Total Price ({cur_label})"},
        yaxis={"title": "Weighted Score (0–100)", "range": [0, 108]},
        showlegend=False,
        margin={"l": 50, "r": 25, "t": 55, "b": 45},
        height=390,
        template="plotly_white",
    )
    return fig


def build_node_latency_chart(node_executions: list[dict[str, Any]]) -> go.Figure | None:
    """Horizontal bar chart showing per-node execution duration and status."""
    rows = [ne for ne in node_executions if ne.get("duration_ms") is not None]
    if not rows:
        return None

    status_colors = {
        "completed": "#059669",
        "interrupted": "#D97706",
        "failed": "#DC2626",
        "running": "#2563EB",
    }
    labels = [f"{ne['node_name']} (#{ne.get('attempt', 1)})" for ne in rows]
    durations = [float(ne["duration_ms"]) for ne in rows]
    colors = [status_colors.get(str(ne.get("status", "")).lower(), "#64748B") for ne in rows]

    fig = go.Figure(
        go.Bar(
            x=durations,
            y=labels,
            orientation="h",
            marker_color=colors,
            text=[f"{d:.0f} ms" for d in durations],
            textposition="outside",
        )
    )
    fig.update_layout(
        title="Agent Node Execution Latency (ms)",
        xaxis={"title": "Duration (ms)"},
        yaxis={"autorange": "reversed"},
        margin={"l": 135, "r": 45, "t": 50, "b": 40},
        height=max(260, 42 * len(rows) + 90),
        template="plotly_white",
    )
    return fig


def build_run_comparison_chart(run_results: list[dict[str, Any]]) -> go.Figure | None:
    """Compare vendor weighted scores across multiple re-weighted runs for an RFQ."""
    if not run_results:
        return None

    vendor_codes: list[str] = []
    for run in run_results:
        for s in run.get("scores") or []:
            code = s.get("vendor_code") or s.get("original_filename") or "N/A"
            if code not in vendor_codes and s.get("weighted_score") is not None:
                vendor_codes.append(code)
    if not vendor_codes:
        return None

    fig = go.Figure()
    for idx, run in enumerate(run_results):
        w = run.get("weights") or {}
        run_label = (
            f"Run {str(run['id'])[:6]} "
            f"(P{int(w.get('price', 40))}/D{int(w.get('delivery', 20))}/"
            f"W{int(w.get('warranty', 15))})"
        )
        score_map = {
            (s.get("vendor_code") or s.get("original_filename") or "N/A"): float(
                s["weighted_score"]
            )
            for s in (run.get("scores") or [])
            if s.get("weighted_score") is not None
        }
        fig.add_trace(
            go.Bar(
                name=run_label,
                x=vendor_codes,
                y=[score_map.get(c, 0.0) for c in vendor_codes],
                marker_color=_PALETTE[idx % len(_PALETTE)],
            )
        )
    fig.update_layout(
        title="Cross-Run Score Comparison (Sensitivity to Weight Changes)",
        barmode="group",
        yaxis={"range": [0, 105], "title": "Weighted Score"},
        margin={"l": 45, "r": 25, "t": 60, "b": 45},
        height=360,
        template="plotly_white",
    )
    return fig
