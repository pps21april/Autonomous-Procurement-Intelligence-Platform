"""Design tokens, Manrope font loader, corporate UI helpers, and agent pipeline stepper."""

from __future__ import annotations

import base64
from decimal import Decimal, InvalidOperation
from html import escape
from pathlib import Path
from typing import Any

import streamlit as st

# ── Design Tokens (matching Main.dc.html) ─────────────────────────────────────

COLORS: dict[str, str] = {
    "bg_canvas": "#F4F6FA",
    "surface": "#FFFFFF",
    "border": "#E1E6F0",
    "input_bg": "#FAFBFD",
    "input_border": "#CBD3E3",
    "dropzone_bg": "#F6F8FF",
    "dropzone_border": "#A9B6D8",
    "primary": "#2443C7",
    "primary_hover": "#132A8A",
    "text_primary": "#111A33",
    "text_secondary": "#4D5873",
    "success": "#0B7A4B",
    "success_bg": "#ECFDF5",
    "warning": "#C2710C",
    "warning_text": "#9A5506",
    "warning_bg": "#FDF4E7",
    "danger": "#B42318",
    "danger_bg": "#FEF2F2",
    "info": "#2443C7",
    "info_bg": "#EFF3FF",
    "teal_text": "#0B6B6D",
    "placeholder": "#5A6582",
    "sidebar_bg": "#31447D",
    "sidebar_nav_active": "#4A66D8",
    "sidebar_nav_active_hover": "#3D57C8",
    "sidebar_subtitle": "#D3DAF2",
    "sidebar_muted": "#B7C2E5",
    "sidebar_divider": "#5A6CA6",
    "sidebar_border": "#8697CC",
    "sidebar_status_ok": "#8FE3BC",
    "sidebar_status_err": "#FCA5A5",
    "sidebar_role_active_bg": "#FFFFFF",
    "sidebar_role_active_fg": "#101B3D",
}

SPACING: dict[str, str] = {
    "sidebar_width": "264px",
    "sidebar_padding": "28px 20px",
    "main_padding": "32px 40px",
    "card_radius": "16px",
    "card_padding": "24px",
    "dropzone_radius": "14px",
    "control_radius": "10px",
    "bar_radius": "7px",
    "btn_min_height": "44px",
    "btn_lg_min_height": "52px",
}

WEIGHT_COLORS: dict[str, str] = {
    "price": "#17287A",
    "delivery": "#3157E0",
    "warranty": "#0F8B8D",
    "history": "#C2710C",
    "compliance": "#8A4FBF",
}

WEIGHT_LABELS: dict[str, str] = {
    "price": "Price",
    "delivery": "Delivery",
    "warranty": "Warranty",
    "history": "Historical performance",
    "compliance": "Compliance",
}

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
    "queued": ("#4D5873", "#F4F6FA"),
    "running": ("#2443C7", "#EFF3FF"),
    "awaiting_approval": ("#9A5506", "#FDF4E7"),
    "pending_approval": ("#9A5506", "#FDF4E7"),
    "revision_requested": ("#8A4FBF", "#F5F0FA"),
    "completed": ("#0B7A4B", "#ECFDF5"),
    "approved": ("#0B7A4B", "#ECFDF5"),
    "rejected": ("#B42318", "#FEF2F2"),
    "failed": ("#B42318", "#FEF2F2"),
    "not_required": ("#0B6B6D", "#EDF8F8"),
}

_FONTS_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"
_MANROPE_UNICODE_RANGES: list[tuple[str, str]] = [
    (
        "1.woff2",
        "U+0460-052F, U+1C80-1C8A, U+20B4, U+2DE0-2DFF, U+A640-A69F, U+FE2E-FE2F",
    ),
    (
        "2.woff2",
        "U+0301, U+0400-045F, U+0490-0491, U+04B0-04B1, U+2116",
    ),
    (
        "3.woff2",
        "U+0370-0377, U+037A-037F, U+0384-038A, U+038C, U+038E-03A1, U+03A3-03FF",
    ),
    (
        "4.woff2",
        "U+0102-0103, U+0110-0111, U+0128-0129, U+0168-0169, U+01A0-01A1, "
        "U+01AF-01B0, U+0300-0301, U+0303-0304, U+0308-0309, U+0323, U+0329, "
        "U+1EA0-1EF9, U+20AB",
    ),
    (
        "5.woff2",
        "U+0100-02BA, U+02BD-02C5, U+02C7-02CC, U+02CE-02D7, U+02DD-02FF, "
        "U+0304, U+0308, U+0329, U+1D00-1DBF, U+1E00-1E9F, U+1EF2-1EFF, "
        "U+2020, U+20A0-20AB, U+20AD-20C4, U+2113, U+2C60-2C7F, U+A720-A7FF",
    ),
    (
        "6.woff2",
        "U+0000-00FF, U+0131, U+0152-0153, U+02BB-02BC, U+02C6, U+02DA, U+02DC, "
        "U+0304, U+0308, U+0329, U+2000-206F, U+20AC, U+2122, U+2191, U+2193, "
        "U+2212, U+2215, U+FEFF, U+FFFD",
    ),
]


@st.cache_data(show_spinner=False)
def _build_manrope_font_css() -> tuple[str, bool]:
    """Return @font-face declarations using local base64 woff2 data URIs.

    Returns a tuple of (css_rules, used_local_files).
    """
    rules: list[str] = []
    for filename, unicode_range in _MANROPE_UNICODE_RANGES:
        font_path = _FONTS_DIR / filename
        if not font_path.is_file():
            return "", False
        encoded = base64.b64encode(font_path.read_bytes()).decode("ascii")
        rules.append(
            "@font-face {"
            "font-family: 'Manrope';"
            "font-style: normal;"
            "font-weight: 400 800;"
            "font-display: swap;"
            f"src: url('data:font/woff2;base64,{encoded}') format('woff2');"
            f"unicode-range: {unicode_range};"
            "}"
        )
    return "\n".join(rules), True


def inject_custom_css(*, max_upload_size_mb: int = 10) -> None:
    """Inject ProcureAI design-system CSS matching Main.dc.html."""
    font_face_css, used_local = _build_manrope_font_css()
    google_fallback = (
        ""
        if used_local
        else (
            '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?'
            'family=Manrope:wght@400;500;600;700;800&display=swap">'
        )
    )
    c = COLORS
    s = SPACING
    upload_limit_mb = max(1, int(max_upload_size_mb))

    css = f"""
    {google_fallback}
    <style>
    {font_face_css}

    :root {{
        --pai-bg: {c["bg_canvas"]};
        --pai-surface: {c["surface"]};
        --pai-border: {c["border"]};
        --pai-input-bg: {c["input_bg"]};
        --pai-input-border: {c["input_border"]};
        --pai-primary: {c["primary"]};
        --pai-primary-hover: {c["primary_hover"]};
        --pai-text: {c["text_primary"]};
        --pai-text-muted: {c["text_secondary"]};
        --pai-success: {c["success"]};
        --pai-danger: {c["danger"]};
        --pai-sb-bg: {c["sidebar_bg"]};
        --pai-sb-active: {c["sidebar_nav_active"]};
        --pai-sb-divider: {c["sidebar_divider"]};
        --pai-sb-border: {c["sidebar_border"]};
        --pai-sb-muted: {c["sidebar_muted"]};
        --pai-sb-sub: {c["sidebar_subtitle"]};
        --pai-sb-ok: {c["sidebar_status_ok"]};
        --pai-radius-card: {s["card_radius"]};
        --pai-radius-ctl: {s["control_radius"]};
    }}

    /* ── Global Typography & Canvas ──────────────────────────────────────── */
    html, body, [class*="css"], .stApp {{
        font-family: 'Manrope', -apple-system, BlinkMacSystemFont,
            'Segoe UI', sans-serif !important;
        color: {c["text_primary"]};
        font-size: 14px;
        line-height: 1.5;
    }}
    .stApp {{
        background-color: {c["bg_canvas"]} !important;
    }}
    .stApp a {{
        color: {c["primary"]};
    }}
    .stApp a:hover {{
        color: {c["primary_hover"]};
    }}
    .stApp a:focus-visible {{
        outline: 2px solid {c["primary"]} !important;
        outline-offset: 2px !important;
        border-radius: 4px !important;
    }}
    /* Keep Streamlit top chrome clean & blended into canvas */
    header[data-testid="stHeader"] {{
        background-color: transparent !important;
    }}
    /* Sidebar re-open button in top header when collapsed */
    [data-testid="stExpandSidebarButton"] button,
    [data-testid="collapsedControl"] button {{
        min-width: 44px !important;
        min-height: 44px !important;
        border-radius: {s["control_radius"]} !important;
        color: {c["text_primary"]} !important;
        border: 1px solid {c["border"]} !important;
        background: {c["surface"]} !important;
    }}
    [data-testid="stExpandSidebarButton"] button:hover,
    [data-testid="collapsedControl"] button:hover {{
        background: {c["info_bg"]} !important;
        border-color: {c["primary"]} !important;
        color: {c["primary"]} !important;
    }}
    [data-testid="stExpandSidebarButton"] button:focus-visible,
    [data-testid="collapsedControl"] button:focus-visible {{
        outline: 2px solid {c["primary"]} !important;
        outline-offset: 2px !important;
    }}
    .block-container {{
        padding: {s["main_padding"]} !important;
        max-width: 1240px !important;
        min-width: 0 !important;
    }}

    /* Preserve Material icon glyphs inside Streamlit icons */
    [data-testid="stIconMaterial"],
    .material-symbols-rounded,
    .material-symbols-outlined {{
        font-family: 'Material Symbols Rounded' !important;
    }}

    /* ── Page Header (replaces legacy dark hero banner) ──────────────────── */
    .pai-page-header {{
        margin: 0 0 24px 0;
    }}
    .pai-page-header h1 {{
        font-family: 'Manrope', sans-serif !important;
        font-size: 30px !important;
        font-weight: 800 !important;
        line-height: 1.2 !important;
        letter-spacing: -0.02em;
        color: {c["text_primary"]} !important;
        margin: 0 !important;
        padding: 0 !important;
    }}
    .pai-page-header p {{
        font-size: 14px;
        font-weight: 400;
        color: {c["text_secondary"]};
        margin: 4px 0 0 0;
        line-height: 1.5;
    }}

    /* ── Bordered Cards (HTML helpers + real st.container(border=True)) ──── */
    .pai-card {{
        background: {c["surface"]};
        border: 1px solid {c["border"]};
        border-radius: {s["card_radius"]};
        padding: 18px 20px;
        height: 100%;
    }}
    .pai-section-card {{
        background: {c["surface"]};
        border: 1px solid {c["border"]};
        border-radius: {s["card_radius"]};
        padding: {s["card_padding"]};
        display: flex;
        flex-direction: column;
        gap: 16px;
    }}
    .pai-section-title,
    .pai-card-title {{
        margin: 0 !important;
        padding: 0 !important;
        font-family: 'Manrope', sans-serif !important;
        font-size: 18px !important;
        font-weight: 700 !important;
        color: {c["text_primary"]} !important;
        line-height: 1.35 !important;
    }}
    div[data-testid="stVerticalBlockBorderWrapper"] {{
        background: {c["surface"]} !important;
        border: 1px solid {c["border"]} !important;
        border-radius: {s["card_radius"]} !important;
        padding: {s["card_padding"]} !important;
        box-shadow: none !important;
    }}
    /* Ensure inner Streamlit border wrapper doesn't double-border */
    div[data-testid="stVerticalBlockBorderWrapper"] > div {{
        border: none !important;
    }}
    /* Streamlit 1.69 st.container(border=True, key="pai_as_card_*" / "pai_card_*") styling */
    div[data-testid="stVerticalBlock"][class*="st-key-pai_as_card_"],
    div[data-testid="stVerticalBlock"][class*="st-key-pai_card_"] {{
        background: {c["surface"]} !important;
        border: 1px solid {c["border"]} !important;
        border-radius: {s["card_radius"]} !important;
        padding: {s["card_padding"]} !important;
        box-shadow: none !important;
        gap: 16px !important;
    }}
    div[data-testid="stVerticalBlock"][class*="st-key-pai_as_card_"]
        [data-testid="stVerticalBlockBorderWrapper"],
    div[data-testid="stVerticalBlock"][class*="st-key-pai_card_"]
        [data-testid="stVerticalBlockBorderWrapper"] {{
        background: transparent !important;
        border: none !important;
        padding: 0 !important;
    }}
    /* Subtle nested action cards (e.g. HITL 3-column actions inside card layouts) */
    div[data-testid="stVerticalBlock"][class*="st-key-pai_subcard_"] {{
        background: {c["surface"]} !important;
        border: 1px solid {c["border"]} !important;
        border-radius: {s["card_radius"]} !important;
        padding: 20px !important;
        box-shadow: none !important;
        gap: 12px !important;
        height: 100% !important;
    }}
    div[data-testid="stVerticalBlock"][class*="st-key-pai_subcard_approve"] {{
        border-top: 3px solid {c["success"]} !important;
    }}
    div[data-testid="stVerticalBlock"][class*="st-key-pai_subcard_reject"] {{
        border-top: 3px solid {c["danger"]} !important;
    }}
    div[data-testid="stVerticalBlock"][class*="st-key-pai_subcard_changes"] {{
        border-top: 3px solid {c["warning"]} !important;
    }}
    div[data-testid="stVerticalBlock"][class*="st-key-pai_subcard_"]
        [data-testid="stVerticalBlockBorderWrapper"] {{
        background: transparent !important;
        border: none !important;
        padding: 0 !important;
    }}
    .pai-card-subtitle {{
        font-size: 13.5px;
        font-weight: 400;
        color: {c["text_secondary"]};
        margin: -8px 0 0 0;
        line-height: 1.5;
    }}
    /* Cohesive spacing for secondary-page card stacks */
    .pai-section-gap {{
        height: 12px;
    }}
    /* Danger-tinted outline button for Reject / destructive actions */
    [class*="st-key-pai_btn_danger"] .stButton > button,
    [class*="st-key-pai_btn_danger"] .stFormSubmitButton > button {{
        background-color: {c["surface"]} !important;
        border: 1px solid #F2B8B5 !important;
        color: {c["danger"]} !important;
    }}
    [class*="st-key-pai_btn_danger"] .stButton > button p,
    [class*="st-key-pai_btn_danger"] .stFormSubmitButton > button p {{
        color: {c["danger"]} !important;
    }}
    [class*="st-key-pai_btn_danger"] .stButton > button:hover,
    [class*="st-key-pai_btn_danger"] .stFormSubmitButton > button:hover {{
        background-color: {c["danger_bg"]} !important;
        border-color: {c["danger"]} !important;
        color: {c["danger"]} !important;
    }}
    /* Analysis Studio 3:2 two-column layout spacing */
    [class*="st-key-pai_as_grid"] > [data-testid="stHorizontalBlock"] {{
        gap: 24px !important;
        align-items: flex-start !important;
    }}
    div[data-testid="stVerticalBlock"][class*="st-key-pai_as_left_col"] {{
        gap: 24px !important;
    }}

    /* ── KPI Cards & Status Badges ───────────────────────────────────────── */
    .pai-kpi-label {{
        font-size: 12px;
        font-weight: 700;
        color: {c["text_secondary"]};
        text-transform: uppercase;
        letter-spacing: 0.04em;
    }}
    .pai-kpi-value {{
        font-size: 20px;
        font-weight: 800;
        color: {c["text_primary"]};
        margin-top: 6px;
        line-height: 1.25;
    }}
    .pai-kpi-sub {{
        font-size: 13px;
        font-weight: 500;
        color: {c["text_secondary"]};
        margin-top: 4px;
    }}
    .pai-badge {{
        display: inline-flex;
        align-items: center;
        padding: 3px 10px;
        border-radius: 999px;
        font-size: 11px;
        font-weight: 700;
        letter-spacing: 0.03em;
        text-transform: uppercase;
        line-height: 1.4;
        white-space: nowrap;
    }}

    /* ── Reusable Buttons (Main.dc.html .btn / primary / secondary) ──────── */
    .pai-btn {{
        display: inline-flex;
        align-items: center;
        justify-content: center;
        min-height: {s["btn_min_height"]};
        border: 1px solid {c["input_border"]};
        background: {c["surface"]};
        color: {c["text_primary"]};
        border-radius: {s["control_radius"]};
        padding: 0 16px;
        font-weight: 600;
        font-size: 14px;
        cursor: pointer;
    }}
    .stButton > button,
    .stDownloadButton > button,
    .stFormSubmitButton > button {{
        font-family: 'Manrope', sans-serif !important;
        min-height: {s["btn_min_height"]} !important;
        border-radius: {s["control_radius"]} !important;
        font-weight: 600 !important;
        font-size: 14px !important;
        padding: 0 16px !important;
        transition: background-color 0.15s ease, border-color 0.15s ease,
            color 0.15s ease !important;
    }}
    /* Primary button */
    .stButton > button[kind="primary"],
    .stDownloadButton > button[kind="primary"],
    .stFormSubmitButton > button[kind="primary"],
    .stButton > button[data-testid="stBaseButton-primary"],
    .stDownloadButton > button[data-testid="stBaseButton-primary"],
    .stFormSubmitButton > button[data-testid="stBaseButton-primaryFormSubmit"] {{
        background-color: {c["primary"]} !important;
        border: 1px solid {c["primary"]} !important;
        color: #FFFFFF !important;
    }}
    .stButton > button[kind="primary"]:hover,
    .stDownloadButton > button[kind="primary"]:hover,
    .stFormSubmitButton > button[kind="primary"]:hover,
    .stButton > button[data-testid="stBaseButton-primary"]:hover,
    .stDownloadButton > button[data-testid="stBaseButton-primary"]:hover,
    .stFormSubmitButton > button[data-testid="stBaseButton-primaryFormSubmit"]:hover {{
        background-color: {c["primary_hover"]} !important;
        border-color: {c["primary_hover"]} !important;
        color: #FFFFFF !important;
    }}
    /* Secondary button */
    .stButton > button[kind="secondary"],
    .stDownloadButton > button[kind="secondary"],
    .stFormSubmitButton > button[kind="secondary"],
    .stButton > button[data-testid="stBaseButton-secondary"],
    .stDownloadButton > button[data-testid="stBaseButton-secondary"],
    .stFormSubmitButton > button[data-testid="stBaseButton-secondaryFormSubmit"] {{
        background-color: {c["surface"]} !important;
        border: 1px solid {c["input_border"]} !important;
        color: {c["text_primary"]} !important;
    }}
    .stButton > button[kind="secondary"]:hover,
    .stDownloadButton > button[kind="secondary"]:hover,
    .stFormSubmitButton > button[kind="secondary"]:hover,
    .stButton > button[data-testid="stBaseButton-secondary"]:hover,
    .stDownloadButton > button[data-testid="stBaseButton-secondary"]:hover,
    .stFormSubmitButton > button[data-testid="stBaseButton-secondaryFormSubmit"]:hover {{
        background-color: #F4F6FA !important;
        border-color: {c["dropzone_border"]} !important;
        color: {c["text_primary"]} !important;
    }}
    .stButton > button:disabled,
    .stFormSubmitButton > button:disabled {{
        opacity: 0.52 !important;
    }}
    /* Visible keyboard focus rings on all main-canvas buttons */
    .stButton > button:focus-visible,
    .stDownloadButton > button:focus-visible,
    .stFormSubmitButton > button:focus-visible {{
        outline: 2px solid {c["primary"]} !important;
        outline-offset: 2px !important;
        box-shadow: 0 0 0 4px rgba(36, 67, 199, 0.22) !important;
    }}
    [class*="st-key-pai_btn_danger"] .stButton > button:focus-visible,
    [class*="st-key-pai_btn_danger"] .stFormSubmitButton > button:focus-visible {{
        outline: 2px solid {c["danger"]} !important;
        outline-offset: 2px !important;
        box-shadow: 0 0 0 4px rgba(180, 35, 24, 0.20) !important;
    }}

    /* ── Inputs, Textareas & Selectboxes (#FAFBFD / #CBD3E3 / 10px) ──────── */
    div[data-testid="stTextInputRootElement"],
    div[data-testid="stTextAreaRootElement"],
    div[data-testid="stTextInput"] [data-baseweb="input"],
    div[data-testid="stTextArea"] [data-baseweb="textarea"] {{
        background-color: {c["input_bg"]} !important;
        border: 1px solid {c["input_border"]} !important;
        border-radius: {s["control_radius"]} !important;
        box-shadow: none !important;
        transition: border-color 0.15s ease, box-shadow 0.15s ease !important;
    }}
    div[data-testid="stTextInputRootElement"] {{
        min-height: {s["btn_min_height"]} !important;
    }}
    div[data-testid="stTextInputRootElement"]:focus-within,
    div[data-testid="stTextAreaRootElement"]:focus-within,
    div[data-testid="stTextInput"] [data-baseweb="input"]:focus-within,
    div[data-testid="stTextArea"] [data-baseweb="textarea"]:focus-within {{
        border-color: {c["primary"]} !important;
        box-shadow: 0 0 0 3px rgba(36, 67, 199, 0.12) !important;
    }}
    div[data-testid="stTextInputRootElement"] input,
    div[data-testid="stTextAreaRootElement"] textarea,
    div[data-testid="stTextInput"] [data-baseweb="input"] input,
    div[data-testid="stTextArea"] [data-baseweb="textarea"] textarea {{
        font-family: 'Manrope', sans-serif !important;
        border: none !important;
        background: transparent !important;
        box-shadow: none !important;
        color: {c["text_primary"]} !important;
        font-size: 14px !important;
        font-weight: 400 !important;
        line-height: 1.5 !important;
        padding: 11px 14px !important;
    }}
    div[data-testid="stNumberInput"] input {{
        font-family: 'Manrope', sans-serif !important;
        background-color: {c["input_bg"]} !important;
        border: 1px solid {c["input_border"]} !important;
        border-radius: {s["control_radius"]} !important;
        min-height: {s["btn_min_height"]} !important;
        color: {c["text_primary"]} !important;
        font-size: 14px !important;
        font-weight: 400 !important;
        line-height: 1.5 !important;
        padding: 11px 14px !important;
    }}
    div[data-testid="stTextInput"] input::placeholder,
    div[data-testid="stTextArea"] textarea::placeholder {{
        color: {c["placeholder"]} !important;
    }}
    div[data-testid="stNumberInput"] input:focus {{
        border-color: {c["primary"]} !important;
        box-shadow: 0 0 0 3px rgba(36, 67, 199, 0.12) !important;
        outline: none !important;
    }}
    div[data-testid="stTextInput"] label,
    div[data-testid="stTextArea"] label,
    div[data-testid="stSelectbox"] label {{
        margin-bottom: 6px !important;
    }}
    div[data-testid="stSelectbox"] [data-baseweb="select"] > div {{
        background-color: {c["input_bg"]} !important;
        border: 1px solid {c["input_border"]} !important;
        border-radius: {s["control_radius"]} !important;
        min-height: {s["btn_min_height"]} !important;
        transition: border-color 0.15s ease, box-shadow 0.15s ease !important;
    }}
    div[data-testid="stSelectbox"] [data-baseweb="select"] > div:focus-within {{
        border-color: {c["primary"]} !important;
        box-shadow: 0 0 0 3px rgba(36, 67, 199, 0.18) !important;
        outline: 2px solid {c["primary"]} !important;
        outline-offset: 1px !important;
    }}
    div[data-testid="stCheckbox"] label:has(input:focus-visible) {{
        outline: 2px solid {c["primary"]} !important;
        outline-offset: 3px !important;
        border-radius: 6px !important;
    }}
    div[data-testid="stTextInput"] label p,
    div[data-testid="stTextArea"] label p,
    div[data-testid="stSelectbox"] label p,
    div[data-testid="stFileUploader"] label p {{
        font-weight: 600 !important;
        font-size: 14px !important;
        color: {c["text_primary"]} !important;
    }}
    div[data-testid="stForm"] {{
        border: none !important;
        padding: 0 !important;
        background: transparent !important;
    }}

    /* ── Analysis Studio: File Uploader Dropzone (Main.dc.html) ──────────── */
    div[data-testid="stFileUploaderDropzone"] {{
        background-color: {c["dropzone_bg"]} !important;
        border: 2px dashed {c["dropzone_border"]} !important;
        border-radius: {s["dropzone_radius"]} !important;
        padding: 32px !important;
        display: flex !important;
        flex-direction: column !important;
        align-items: center !important;
        justify-content: center !important;
        text-align: center !important;
        gap: 10px !important;
        transition: border-color 0.15s ease, background-color 0.15s ease !important;
    }}
    div[data-testid="stFileUploaderDropzone"]:hover {{
        border-color: {c["primary"]} !important;
        background-color: #EFF3FF !important;
    }}
    div[data-testid="stFileUploaderDropzone"]:focus-within {{
        border-color: {c["primary"]} !important;
        box-shadow: 0 0 0 3px rgba(36, 67, 199, 0.18) !important;
    }}
    /* Empty dropzone heading + subtitle + #2443C7 Browse files CTA */
    div[data-testid="stFileUploaderDropzone"]:has(
        [data-testid="stFileUploaderDropzoneInstructions"]
    )::before {{
        content: "Drop quotation files here";
        display: block;
        order: 1;
        font-family: 'Manrope', sans-serif;
        font-size: 16px;
        font-weight: 700;
        color: {c["text_primary"]};
        line-height: 1.4;
        margin: 0;
    }}
    div[data-testid="stFileUploaderDropzone"]
        [data-testid="stFileUploaderDropzoneInstructions"] {{
        order: 2 !important;
        margin: 0 !important;
        padding: 0 !important;
        text-align: center !important;
        justify-content: center !important;
    }}
    div[data-testid="stFileUploaderDropzone"]
        [data-testid="stFileUploaderDropzoneInstructions"] > div {{
        font-size: 0 !important;
        color: transparent !important;
        line-height: 0 !important;
    }}
    div[data-testid="stFileUploaderDropzone"]
        [data-testid="stFileUploaderDropzoneInstructions"] > div::before {{
        content: "PDF, XLSX or DOCX, up to {upload_limit_mb} MB each";
        display: inline-block;
        font-family: 'Manrope', sans-serif !important;
        font-size: 14px !important;
        font-weight: 400 !important;
        color: {c["text_secondary"]} !important;
        line-height: 1.5 !important;
    }}
    div[data-testid="stFileUploaderDropzone"]:has(
        [data-testid="stFileUploaderDropzoneInstructions"]
    ) > :has(button) {{
        order: 3 !important;
        margin: 0 !important;
    }}
    div[data-testid="stFileUploaderDropzone"]:has(
        [data-testid="stFileUploaderDropzoneInstructions"]
    ) button {{
        background-color: {c["primary"]} !important;
        border: 1px solid {c["primary"]} !important;
        color: #FFFFFF !important;
        border-radius: {s["control_radius"]} !important;
        min-height: {s["btn_min_height"]} !important;
        padding: 0 18px !important;
        font-family: 'Manrope', sans-serif !important;
        font-weight: 600 !important;
        font-size: 14px !important;
        box-shadow: none !important;
        transition: background-color 0.15s ease, border-color 0.15s ease !important;
    }}
    div[data-testid="stFileUploaderDropzone"]:has(
        [data-testid="stFileUploaderDropzoneInstructions"]
    ) button:hover {{
        background-color: {c["primary_hover"]} !important;
        border-color: {c["primary_hover"]} !important;
        color: #FFFFFF !important;
    }}
    div[data-testid="stFileUploaderDropzone"]:has(
        [data-testid="stFileUploaderDropzoneInstructions"]
    ) button:focus-visible {{
        outline: 2px solid {c["primary"]} !important;
        outline-offset: 2px !important;
        box-shadow: 0 0 0 4px rgba(36, 67, 199, 0.22) !important;
    }}
    div[data-testid="stFileUploaderDropzone"]:has(
        [data-testid="stFileUploaderDropzoneInstructions"]
    ) button > * {{
        font-size: 0 !important;
        gap: 0 !important;
    }}
    div[data-testid="stFileUploaderDropzone"]:has(
        [data-testid="stFileUploaderDropzoneInstructions"]
    ) button [data-testid="stIconMaterial"],
    div[data-testid="stFileUploaderDropzone"]:has(
        [data-testid="stFileUploaderDropzoneInstructions"]
    ) button svg {{
        display: none !important;
    }}
    div[data-testid="stFileUploaderDropzone"]:has(
        [data-testid="stFileUploaderDropzoneInstructions"]
    ) button::after {{
        content: "Browse files";
        font-family: 'Manrope', sans-serif;
        font-size: 14px;
        font-weight: 600;
        color: #FFFFFF;
        line-height: 1;
    }}
    /* When files are queued inside the uploader dropzone */
    div[data-testid="stFileUploaderDropzone"]:not(
        :has([data-testid="stFileUploaderDropzoneInstructions"])
    ) {{
        padding: 18px 20px !important;
        align-items: stretch !important;
        text-align: left !important;
    }}
    div[data-testid="stFileUploaderFile"] {{
        background: {c["surface"]} !important;
        border: 1px solid {c["border"]} !important;
        border-radius: 10px !important;
        padding: 8px 12px !important;
    }}
    [class*="st-key-pai_as_card_quotes"] [class*="st-key-pai_sample_btn"] .stButton > button {{
        background-color: {c["surface"]} !important;
        border: 1px solid {c["input_border"]} !important;
        color: {c["text_primary"]} !important;
        min-height: {s["btn_min_height"]} !important;
        border-radius: {s["control_radius"]} !important;
        font-weight: 600 !important;
    }}
    [class*="st-key-pai_as_card_quotes"]
        [class*="st-key-pai_sample_btn"] .stButton > button:hover {{
        background-color: {c["bg_canvas"]} !important;
        border-color: {c["dropzone_border"]} !important;
    }}

    /* Upload feedback chips (RFQ / new / deduped) */
    .pai-upload-chips {{
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        gap: 8px;
        margin-top: 2px;
    }}
    .pai-chip {{
        display: inline-flex;
        align-items: center;
        gap: 6px;
        padding: 4px 10px;
        border-radius: 999px;
        font-size: 12px;
        font-weight: 600;
        line-height: 1.4;
        border: 1px solid {c["border"]};
        background: {c["bg_canvas"]};
        color: {c["text_primary"]};
        white-space: nowrap;
    }}
    .pai-chip.info {{
        background: {c["info_bg"]};
        border-color: #CBD7FA;
        color: {c["primary"]};
    }}
    .pai-chip.success {{
        background: {c["success_bg"]};
        border-color: #B4E6CE;
        color: {c["success"]};
    }}
    .pai-chip.muted {{
        background: {c["bg_canvas"]};
        border-color: {c["border"]};
        color: {c["text_secondary"]};
    }}

    /* ── Analysis Studio: Scoring Weights Card (Main.dc.html) ────────────── */
    .pai-weights-header {{
        display: flex;
        justify-content: space-between;
        align-items: center;
        gap: 12px;
        margin: 0;
    }}
    .pai-weights-total {{
        font-size: 14px;
        font-weight: 700;
        white-space: nowrap;
    }}
    .pai-weights-total.valid {{
        color: {c["success"]};
    }}
    .pai-weights-total.invalid {{
        color: {c["danger"]};
    }}
    .pai-weights-bar {{
        display: flex;
        gap: 2px;
        height: 14px;
        border-radius: {s["bar_radius"]};
        overflow: hidden;
        background: {c["border"]};
        width: 100%;
    }}
    .pai-weights-seg {{
        height: 100%;
        min-width: 0;
        transition: width 0.18s ease;
    }}
    .pai-weight-row-label {{
        display: flex;
        align-items: center;
        gap: 8px;
        font-size: 14px;
        font-weight: 600;
        color: {c["text_primary"]};
        line-height: 1.4;
        margin: 0;
    }}
    .pai-weight-swatch {{
        width: 10px;
        height: 10px;
        border-radius: 3px;
        flex-shrink: 0;
        display: inline-block;
    }}
    .pai-weight-name {{
        flex: 1;
        min-width: 0;
    }}
    .pai-weight-pct {{
        font-weight: 800;
        font-variant-numeric: tabular-nums;
        color: {c["text_primary"]};
    }}

    /* Per-slider tight grouping & React-Aria / native range accent colors */
    div[data-testid="stVerticalBlock"][class*="st-key-pai_w_"] {{
        gap: 2px !important;
    }}
    [class*="st-key-pai_w_"] [data-testid="stSlider"] {{
        padding-top: 0 !important;
        padding-bottom: 0 !important;
    }}
    [class*="st-key-pai_w_"] [data-testid="stSliderThumbValue"],
    [class*="st-key-pai_w_"] [data-testid="stSliderTickBar"] {{
        display: none !important;
    }}
    [class*="st-key-pai_w_"] .react-aria-Slider {{
        overflow-x: clip !important;
        overflow-y: visible !important;
        padding-left: 8px !important;
        padding-right: 8px !important;
    }}
    [class*="st-key-pai_w_"] .react-aria-SliderTrack {{
        padding-top: 14px !important;
        padding-bottom: 14px !important;
        height: 28px !important;
        box-sizing: border-box !important;
    }}
    [class*="st-key-pai_w_"] .react-aria-SliderTrack > div:first-child {{
        background: {c["border"]} !important;
        height: 6px !important;
        left: -8px !important;
        right: -8px !important;
        border-radius: 999px !important;
    }}
    [class*="st-key-pai_w_"] .react-aria-SliderThumb,
    [class*="st-key-pai_w_"] [role="slider"] {{
        width: 16px !important;
        height: 16px !important;
        border-radius: 50% !important;
        border: 2px solid #FFFFFF !important;
        box-shadow: 0 1px 3px rgba(17, 26, 51, 0.22) !important;
        z-index: 2 !important;
        cursor: grab !important;
    }}
    [class*="st-key-pai_w_"] .react-aria-SliderThumb:active,
    [class*="st-key-pai_w_"] [role="slider"]:active {{
        cursor: grabbing !important;
    }}
    [class*="st-key-pai_w_"] .react-aria-SliderThumb::before,
    [class*="st-key-pai_w_"] [role="slider"]::before {{
        content: "";
        position: absolute;
        right: 50%;
        top: 50%;
        transform: translateY(-50%);
        width: 960px;
        height: 6px;
        border-radius: 999px 0 0 999px;
        pointer-events: none;
        z-index: -1;
    }}
    /* Native range input fallback */
    [class*="st-key-pai_w_"] input[type="range"] {{
        width: 100% !important;
        height: 28px !important;
    }}
    /* Individual accent colors matching Main.dc.html */
    [class*="st-key-pai_w_price"] {{
        --pai-w-accent: {WEIGHT_COLORS["price"]};
    }}
    [class*="st-key-pai_w_delivery"] {{
        --pai-w-accent: {WEIGHT_COLORS["delivery"]};
    }}
    [class*="st-key-pai_w_warranty"] {{
        --pai-w-accent: {WEIGHT_COLORS["warranty"]};
    }}
    [class*="st-key-pai_w_history"] {{
        --pai-w-accent: {WEIGHT_COLORS["history"]};
    }}
    [class*="st-key-pai_w_compliance"] {{
        --pai-w-accent: {WEIGHT_COLORS["compliance"]};
    }}
    [class*="st-key-pai_w_"] .react-aria-SliderThumb,
    [class*="st-key-pai_w_"] [role="slider"] {{
        background-color: var(--pai-w-accent, {c["primary"]}) !important;
    }}
    [class*="st-key-pai_w_"] .react-aria-SliderThumb::before,
    [class*="st-key-pai_w_"] [role="slider"]::before {{
        background-color: var(--pai-w-accent, {c["primary"]}) !important;
    }}
    [class*="st-key-pai_w_"] .react-aria-SliderThumb[data-focus-visible],
    [class*="st-key-pai_w_"] .react-aria-SliderThumb[data-dragging],
    [class*="st-key-pai_w_"] [role="slider"]:focus-visible {{
        outline: 2px solid var(--pai-w-accent, {c["primary"]}) !important;
        outline-offset: 2px !important;
        box-shadow: 0 0 0 5px color-mix(
            in srgb, var(--pai-w-accent, {c["primary"]}) 26%, transparent
        ) !important;
    }}
    [class*="st-key-pai_w_"] input[type="range"] {{
        accent-color: var(--pai-w-accent, {c["primary"]}) !important;
    }}
    [data-testid="stSlider"] input[type="range"]:focus-visible,
    [data-testid="stSlider"] [role="slider"]:focus-visible {{
        outline: 2px solid {c["primary"]} !important;
        outline-offset: 2px !important;
        box-shadow: 0 0 0 4px rgba(36, 67, 199, 0.24) !important;
    }}

    /* Force re-extract checkbox row (44px min-height) */
    [class*="st-key-pai_force_extract"] [data-testid="stCheckbox"] {{
        min-height: 44px !important;
        display: flex !important;
        align-items: center !important;
    }}
    [class*="st-key-pai_force_extract"] [data-testid="stCheckbox"] label {{
        min-height: 44px !important;
        display: flex !important;
        align-items: center !important;
        gap: 10px !important;
        font-size: 14px !important;
        font-weight: 400 !important;
        color: {c["text_primary"]} !important;
        cursor: pointer !important;
    }}
    [class*="st-key-pai_force_extract"] [data-testid="stCheckbox"] label p {{
        font-size: 14px !important;
        font-weight: 400 !important;
        color: {c["text_primary"]} !important;
    }}

    /* Run analysis primary CTA (52px min-height, 16px font, #2443C7) */
    [class*="st-key-pai_run_btn"] .stButton > button {{
        min-height: {s["btn_lg_min_height"]} !important;
        font-size: 16px !important;
        font-weight: 600 !important;
        background-color: {c["primary"]} !important;
        border: 1px solid {c["primary"]} !important;
        color: #FFFFFF !important;
        border-radius: {s["control_radius"]} !important;
    }}
    [class*="st-key-pai_run_btn"] .stButton > button p {{
        font-size: 16px !important;
        font-weight: 600 !important;
        color: #FFFFFF !important;
    }}
    [class*="st-key-pai_run_btn"] .stButton > button:hover:not(:disabled) {{
        background-color: {c["primary_hover"]} !important;
        border-color: {c["primary_hover"]} !important;
    }}
    [class*="st-key-pai_run_btn"] .stButton > button:disabled {{
        background-color: {c["primary"]} !important;
        border-color: {c["primary"]} !important;
        opacity: 0.5 !important;
    }}
    .pai-weights-hint {{
        font-size: 12.5px;
        font-weight: 500;
        color: {c["danger"]};
        margin-top: -8px;
    }}

    /* Collapsed setup summary expander when a run is active */
    [class*="st-key-pai_as_setup_expander"] div[data-testid="stExpander"] {{
        background: {c["surface"]} !important;
        border: 1px solid {c["border"]} !important;
        border-radius: {s["card_radius"]} !important;
        margin-bottom: 12px !important;
    }}
    [class*="st-key-pai_as_setup_expander"] div[data-testid="stExpander"] summary {{
        min-height: 52px !important;
        padding: 0 20px !important;
        display: flex !important;
        align-items: center !important;
    }}
    [class*="st-key-pai_as_setup_expander"]
        div[data-testid="stExpanderDetails"] {{
        background: {c["bg_canvas"]} !important;
        border-top: 1px solid {c["border"]} !important;
        padding: 20px !important;
    }}

    /* ── Navy Sidebar Shell (#31447D, 264px) ─────────────────────────────── */
    section[data-testid="stSidebar"] {{
        background-color: {c["sidebar_bg"]} !important;
        border-right: none !important;
    }}
    section[data-testid="stSidebar"][aria-expanded="true"] {{
        min-width: {s["sidebar_width"]} !important;
        max-width: {s["sidebar_width"]} !important;
        width: {s["sidebar_width"]} !important;
    }}
    section[data-testid="stSidebar"] > div:first-child {{
        background-color: {c["sidebar_bg"]} !important;
        padding: 0 !important;
    }}
    section[data-testid="stSidebar"] [data-testid="stSidebarHeader"] {{
        padding: 10px 14px 0 14px !important;
        min-height: 28px !important;
        height: auto !important;
    }}
    section[data-testid="stSidebar"] [data-testid="stSidebarCollapseButton"] button {{
        color: {c["sidebar_subtitle"]} !important;
        min-height: 40px !important;
        height: 40px !important;
        width: 40px !important;
        padding: 0 !important;
        background: transparent !important;
        border: none !important;
        border-radius: {s["control_radius"]} !important;
    }}
    section[data-testid="stSidebar"] [data-testid="stSidebarCollapseButton"] button:hover {{
        background: rgba(255, 255, 255, 0.12) !important;
        color: #FFFFFF !important;
    }}
    section[data-testid="stSidebar"] [data-testid="stSidebarCollapseButton"] button:focus-visible {{
        outline: 2px solid #FFFFFF !important;
        outline-offset: 2px !important;
    }}
    section[data-testid="stSidebar"] [data-testid="stSidebarUserContent"] {{
        padding: 6px 20px 24px 20px !important;
        display: flex !important;
        flex-direction: column !important;
        flex: 1 1 auto !important;
        min-height: calc(100vh - 44px) !important;
    }}
    section[data-testid="stSidebar"] [data-testid="stSidebarUserContent"] > div {{
        display: flex !important;
        flex-direction: column !important;
        flex: 1 1 auto !important;
    }}
    section[data-testid="stSidebar"]
        [data-testid="stSidebarUserContent"]
        > div
        > [data-testid="stVerticalBlock"] {{
        display: flex !important;
        flex-direction: column !important;
        flex: 1 1 auto !important;
        gap: 16px !important;
    }}
    section[data-testid="stSidebar"] * {{
        color: #FFFFFF;
    }}

    /* Bottom-pinned sidebar footer container */
    section[data-testid="stSidebar"] [data-testid="stLayoutWrapper"]:has(
        > [class*="st-key-pai_sb_footer"]
    ) {{
        margin-top: auto !important;
    }}
    section[data-testid="stSidebar"] [class*="st-key-pai_sb_footer"] {{
        margin-top: auto !important;
        padding-top: 20px !important;
        display: flex !important;
        flex-direction: column !important;
        gap: 10px !important;
    }}
    /* Prevent Streamlit 1.69's negative margin-bottom (-14px) on markdown
       containers from collapsing sidebar labels/dividers into buttons below */
    section[data-testid="stSidebar"] [data-testid="stMarkdownContainer"] {{
        margin-bottom: 0 !important;
    }}
    section[data-testid="stSidebar"] [data-testid="stMarkdownContainer"] > p:last-child {{
        margin-bottom: 0 !important;
    }}

    /* Brand block */
    .pai-sb-brand {{
        padding: 0 2px 8px 2px;
    }}
    .pai-sb-brand-name {{
        font-size: 22px;
        font-weight: 800;
        color: #FFFFFF !important;
        line-height: 1.2;
        letter-spacing: -0.02em;
    }}
    .pai-sb-brand-sub {{
        font-size: 14px;
        font-weight: 400;
        color: {c["sidebar_subtitle"]} !important;
        margin-top: 2px;
    }}

    /* Live status dot */
    .pai-sb-status {{
        display: flex;
        align-items: center;
        gap: 8px;
        font-size: 13px;
        font-weight: 600;
        line-height: 1.35;
    }}
    .pai-sb-status.ok {{
        color: {c["sidebar_status_ok"]} !important;
    }}
    .pai-sb-status.err {{
        color: {c["sidebar_status_err"]} !important;
    }}
    .pai-sb-dot {{
        width: 8px;
        height: 8px;
        border-radius: 50%;
        flex-shrink: 0;
        display: inline-block;
    }}
    .pai-sb-dot.ok {{
        background-color: {c["sidebar_status_ok"]};
        box-shadow: 0 0 0 3px rgba(143, 227, 188, 0.22);
    }}
    .pai-sb-dot.err {{
        background-color: {c["sidebar_status_err"]};
        box-shadow: 0 0 0 3px rgba(252, 165, 165, 0.22);
    }}

    /* User profile block & divider */
    .pai-sb-user {{
        border-top: 1px solid {c["sidebar_divider"]};
        padding-top: 16px;
        margin-top: 2px;
    }}
    .pai-sb-user-name {{
        font-size: 14px;
        font-weight: 700;
        color: #FFFFFF !important;
        line-height: 1.35;
    }}
    .pai-sb-user-email {{
        font-size: 13px;
        font-weight: 400;
        color: {c["sidebar_muted"]} !important;
        word-break: break-word;
    }}
    .pai-sb-role-label {{
        font-size: 13px;
        font-weight: 500;
        color: {c["sidebar_muted"]} !important;
        line-height: 1.4;
        margin: 4px 0 0 0;
        padding: 0;
    }}
    .pai-sb-divider {{
        border-top: 1px solid {c["sidebar_divider"]};
        margin: 4px 0;
    }}

    /* Sidebar Navigation Pills */
    section[data-testid="stSidebar"] [class*="st-key-pai_sb_nav"] [data-testid="stVerticalBlock"] {{
        gap: 4px !important;
    }}
    section[data-testid="stSidebar"] [class*="st-key-pai_sb_nav"] .stButton > button {{
        justify-content: flex-start !important;
        text-align: left !important;
        border: 0 !important;
        border-radius: {s["control_radius"]} !important;
        padding: 0 14px !important;
        min-height: {s["btn_min_height"]} !important;
        font-weight: 600 !important;
        font-size: 14px !important;
        color: #FFFFFF !important;
        background: transparent !important;
        box-shadow: none !important;
    }}
    section[data-testid="stSidebar"] [class*="st-key-pai_sb_nav"] .stButton > button:hover {{
        background: rgba(255, 255, 255, 0.11) !important;
        color: #FFFFFF !important;
        border: 0 !important;
    }}
    section[data-testid="stSidebar"] [class*="st-key-pai_sb_nav"]
        .stButton > button[kind="primary"],
    section[data-testid="stSidebar"] [class*="st-key-pai_sb_nav"]
        .stButton > button[data-testid="stBaseButton-primary"] {{
        background: {c["sidebar_nav_active"]} !important;
        color: #FFFFFF !important;
        border: 0 !important;
    }}
    section[data-testid="stSidebar"] [class*="st-key-pai_sb_nav"]
        .stButton > button[kind="primary"]:hover,
    section[data-testid="stSidebar"] [class*="st-key-pai_sb_nav"]
        .stButton > button[data-testid="stBaseButton-primary"]:hover {{
        background: {c["sidebar_nav_active_hover"]} !important;
        color: #FFFFFF !important;
    }}
    section[data-testid="stSidebar"]
        [class*="st-key-pai_sb_nav"] .stButton > button:focus-visible,
    section[data-testid="stSidebar"]
        [class*="st-key-pai_sb_roles"] .stButton > button:focus-visible,
    section[data-testid="stSidebar"]
        [class*="st-key-pai_sb_signout"] .stButton > button:focus-visible,
    section[data-testid="stSidebar"]
        [class*="st-key-pai_sb_guest_roles"] .stButton > button:focus-visible {{
        outline: 2px solid #FFFFFF !important;
        outline-offset: 2px !important;
        box-shadow: 0 0 0 4px rgba(255, 255, 255, 0.25) !important;
    }}
    section[data-testid="stSidebar"] [class*="st-key-pai_sb_nav"] .stButton > button p {{
        color: #FFFFFF !important;
        font-weight: 600 !important;
        text-align: left !important;
    }}

    /* Sidebar 3-Pill Demo Role Switcher */
    section[data-testid="stSidebar"] [class*="st-key-pai_sb_roles"]
        [data-testid="stHorizontalBlock"] {{
        gap: 6px !important;
    }}
    section[data-testid="stSidebar"] [class*="st-key-pai_sb_roles"] [data-testid="column"],
    section[data-testid="stSidebar"] [class*="st-key-pai_sb_roles"] [data-testid="stColumn"] {{
        min-width: 0 !important;
        padding: 0 !important;
    }}
    section[data-testid="stSidebar"] [class*="st-key-pai_sb_roles"] .stButton > button {{
        padding: 0 4px !important;
        min-height: 44px !important;
        border-radius: {s["control_radius"]} !important;
        border: 1px solid {c["sidebar_border"]} !important;
        font-size: 13px !important;
        font-weight: 600 !important;
        white-space: nowrap !important;
        background: transparent !important;
        color: #FFFFFF !important;
    }}
    section[data-testid="stSidebar"] [class*="st-key-pai_sb_roles"] .stButton > button p {{
        font-size: 12.5px !important;
        font-weight: 600 !important;
        color: #FFFFFF !important;
        white-space: nowrap !important;
    }}
    section[data-testid="stSidebar"] [class*="st-key-pai_sb_roles"] .stButton > button:hover {{
        background: rgba(255, 255, 255, 0.12) !important;
        border-color: #A5B4E2 !important;
    }}
    section[data-testid="stSidebar"] [class*="st-key-pai_sb_roles"]
        .stButton > button[kind="primary"],
    section[data-testid="stSidebar"] [class*="st-key-pai_sb_roles"]
        .stButton > button[data-testid="stBaseButton-primary"],
    section[data-testid="stSidebar"] [class*="st-key-pai_sb_roles"]
        .stButton > button:disabled {{
        background: {c["sidebar_role_active_bg"]} !important;
        border-color: {c["sidebar_role_active_bg"]} !important;
        color: {c["sidebar_role_active_fg"]} !important;
        opacity: 1 !important;
    }}
    section[data-testid="stSidebar"] [class*="st-key-pai_sb_roles"]
        .stButton > button[kind="primary"] p,
    section[data-testid="stSidebar"] [class*="st-key-pai_sb_roles"]
        .stButton > button[data-testid="stBaseButton-primary"] p,
    section[data-testid="stSidebar"] [class*="st-key-pai_sb_roles"]
        .stButton > button:disabled p {{
        color: {c["sidebar_role_active_fg"]} !important;
    }}

    /* Sidebar Outlined Sign Out Button */
    section[data-testid="stSidebar"] [class*="st-key-pai_sb_signout"] .stButton > button {{
        background: transparent !important;
        border: 1px solid {c["sidebar_border"]} !important;
        color: #FFFFFF !important;
        border-radius: {s["control_radius"]} !important;
        min-height: {s["btn_min_height"]} !important;
        font-weight: 600 !important;
    }}
    section[data-testid="stSidebar"] [class*="st-key-pai_sb_signout"] .stButton > button p {{
        color: #FFFFFF !important;
    }}
    section[data-testid="stSidebar"] [class*="st-key-pai_sb_signout"] .stButton > button:hover {{
        background: rgba(255, 255, 255, 0.12) !important;
        border-color: #FFFFFF !important;
    }}

    /* Sidebar stacked demo role buttons (unauthenticated state) */
    section[data-testid="stSidebar"] [class*="st-key-pai_sb_guest_roles"],
    section[data-testid="stSidebar"] [class*="st-key-pai_sb_guest_roles"]
        [data-testid="stVerticalBlock"] {{
        gap: 8px !important;
    }}
    section[data-testid="stSidebar"] [class*="st-key-pai_sb_guest_roles"] .stButton > button {{
        background: transparent !important;
        border: 1px solid {c["sidebar_border"]} !important;
        color: #FFFFFF !important;
        border-radius: {s["control_radius"]} !important;
        min-height: {s["btn_min_height"]} !important;
        font-weight: 600 !important;
        justify-content: flex-start !important;
        padding: 0 14px !important;
    }}
    section[data-testid="stSidebar"] [class*="st-key-pai_sb_guest_roles"] .stButton > button p {{
        color: #FFFFFF !important;
    }}
    section[data-testid="stSidebar"] [class*="st-key-pai_sb_guest_roles"]
        .stButton > button:hover {{
        background: rgba(255, 255, 255, 0.12) !important;
        border-color: #FFFFFF !important;
    }}

    /* ── Centered Sign-In Card ───────────────────────────────────────────── */
    .pai-signin-head {{
        text-align: center;
        margin-bottom: 6px;
    }}
    .pai-signin-eyebrow {{
        display: inline-block;
        padding: 4px 12px;
        border-radius: 999px;
        background: {c["info_bg"]};
        color: {c["primary"]};
        font-size: 12px;
        font-weight: 700;
        letter-spacing: 0.03em;
        text-transform: uppercase;
        margin-bottom: 12px;
    }}
    .pai-signin-title {{
        font-size: 26px;
        font-weight: 800;
        color: {c["text_primary"]};
        margin: 0;
        line-height: 1.25;
        letter-spacing: -0.02em;
    }}
    .pai-signin-sub {{
        font-size: 14px;
        color: {c["text_secondary"]};
        margin: 6px 0 0 0;
        line-height: 1.5;
    }}
    .pai-signin-divider {{
        display: flex;
        align-items: center;
        gap: 12px;
        color: {c["text_secondary"]};
        font-size: 12px;
        font-weight: 600;
        margin: 12px 0 8px 0;
    }}
    .pai-signin-divider::before,
    .pai-signin-divider::after {{
        content: "";
        flex: 1;
        height: 1px;
        background: {c["border"]};
    }}

    /* ── Pipeline Stepper ────────────────────────────────────────────────── */
    .pai-stepper {{
        display: grid;
        grid-template-columns: repeat(7, minmax(0, 1fr));
        gap: 8px;
        margin: 4px 0 0 0;
    }}
    .pai-step {{
        border-radius: 12px;
        padding: 12px 8px;
        text-align: center;
        border: 1px solid {c["border"]};
        background: {c["surface"]};
        transition: border-color 0.15s ease, background-color 0.15s ease;
    }}
    .pai-step.done {{
        background: {c["success_bg"]};
        border-color: {c["success"]};
    }}
    .pai-step.done .pai-step-icon {{ color: {c["success"]}; }}
    .pai-step.active {{
        background: {c["info_bg"]};
        border-color: {c["primary"]};
        border-width: 2px;
    }}
    .pai-step.active .pai-step-icon {{ color: {c["primary"]}; }}
    .pai-step.paused {{
        background: {c["warning_bg"]};
        border-color: {c["warning"]};
        border-width: 2px;
    }}
    .pai-step.paused .pai-step-icon {{ color: {c["warning_text"]}; }}
    .pai-step.failed {{
        background: {c["danger_bg"]};
        border-color: {c["danger"]};
        border-width: 2px;
    }}
    .pai-step.failed .pai-step-icon {{ color: {c["danger"]}; }}
    .pai-step.skipped {{
        background: {c["bg_canvas"]};
        border-color: {c["border"]};
        opacity: 0.72;
    }}
    .pai-step.skipped .pai-step-icon,
    .pai-step.pending .pai-step-icon {{ color: {c["text_secondary"]}; }}
    .pai-step-title {{ font-size: 12px; font-weight: 700; color: {c["text_primary"]}; }}
    .pai-step-sub {{ font-size: 11px; color: {c["text_secondary"]}; margin-top: 2px; }}
    .pai-step-icon {{ font-size: 14px; font-weight: 800; margin-bottom: 3px; line-height: 1.2; }}

    /* ── Run Overview Row, Banners, Notices & Email Draft Box ────────────── */
    .pai-run-meta {{
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        gap: 10px 14px;
    }}
    .pai-run-id-pill {{
        display: inline-flex;
        align-items: center;
        gap: 6px;
        padding: 4px 10px;
        border-radius: 8px;
        background: {c["bg_canvas"]};
        border: 1px solid {c["border"]};
        color: {c["text_primary"]};
        font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
        font-size: 12.5px;
        font-weight: 600;
    }}
    .pai-meta-label {{
        font-size: 12px;
        font-weight: 600;
        color: {c["text_secondary"]};
        text-transform: uppercase;
        letter-spacing: 0.04em;
    }}
    .pai-rec-banner {{
        background: {c["surface"]};
        border: 1px solid {c["border"]};
        border-left: 4px solid {c["success"]};
        border-radius: 14px;
        padding: 18px 20px;
        margin: 14px 0 6px 0;
        color: {c["text_primary"]};
        font-size: 14px;
        line-height: 1.55;
    }}
    .pai-rec-banner-title {{
        font-size: 12px;
        font-weight: 700;
        color: {c["success"]};
        text-transform: uppercase;
        letter-spacing: 0.04em;
        margin-bottom: 6px;
    }}
    .pai-rec-banner-meta {{
        margin-top: 10px;
        padding-top: 10px;
        border-top: 1px solid {c["border"]};
        font-size: 13px;
        color: {c["text_secondary"]};
    }}
    .pai-email-meta {{
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
        gap: 10px 18px;
        background: {c["bg_canvas"]};
        border: 1px solid {c["border"]};
        border-radius: 12px;
        padding: 12px 16px;
    }}
    .pai-email-meta-item {{
        display: flex;
        flex-direction: column;
        gap: 2px;
        min-width: 0;
    }}
    .pai-email-meta-label {{
        font-size: 11px;
        font-weight: 700;
        color: {c["text_secondary"]};
        text-transform: uppercase;
        letter-spacing: 0.04em;
    }}
    .pai-email-meta-val {{
        font-size: 13.5px;
        font-weight: 600;
        color: {c["text_primary"]};
        overflow-wrap: anywhere;
    }}
    .pai-email-box {{
        background: {c["input_bg"]};
        border: 1px solid {c["border"]};
        border-left: 4px solid {c["warning"]};
        border-radius: 12px;
        padding: 18px 20px;
        font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
        font-size: 13px;
        line-height: 1.65;
        white-space: pre-wrap;
        color: {c["text_primary"]};
        overflow-wrap: anywhere;
    }}
    .pai-notice-card {{
        background: {c["surface"]};
        border: 1px solid {c["border"]};
        border-left: 4px solid {c["info"]};
        border-radius: 14px;
        padding: 14px 18px;
        color: {c["text_primary"]};
        font-size: 13.5px;
        line-height: 1.5;
    }}
    .pai-notice-card.warning {{
        border-left-color: {c["warning"]};
        background: {c["warning_bg"]};
        border-color: #F4D8B1;
    }}
    .pai-notice-card.danger {{
        border-left-color: {c["danger"]};
        background: {c["danger_bg"]};
        border-color: #F5C2BE;
    }}
    .pai-notice-card.success {{
        border-left-color: {c["success"]};
        background: {c["success_bg"]};
        border-color: #B4E6CE;
    }}
    .pai-notice-card.info {{
        border-left-color: {c["primary"]};
        background: {c["info_bg"]};
        border-color: #CBD7FA;
    }}
    .pai-notice-card.neutral {{
        border-left-color: {c["text_secondary"]};
        background: {c["bg_canvas"]};
        border-color: {c["border"]};
    }}
    .pai-notice-title {{
        font-size: 14px;
        font-weight: 700;
        color: {c["text_primary"]};
        margin-bottom: 2px;
    }}
    .pai-notice-body {{
        font-size: 13.5px;
        color: {c["text_secondary"]};
    }}
    .pai-concessions-list {{
        margin: 4px 0 0 0;
        padding-left: 18px;
        color: {c["text_primary"]};
        font-size: 13.5px;
        line-height: 1.65;
    }}
    .pai-concessions-list li {{
        margin-bottom: 4px;
    }}
    .pai-weights-chips {{
        display: flex;
        flex-wrap: wrap;
        gap: 8px;
        margin-top: 4px;
    }}
    .pai-hit-card {{
        background: {c["surface"]};
        border: 1px solid {c["border"]};
        border-radius: {s["card_radius"]};
        padding: 18px 20px;
        margin-bottom: 12px;
        display: flex;
        flex-direction: column;
        gap: 10px;
    }}
    .pai-hit-header {{
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        justify-content: space-between;
        gap: 8px;
    }}
    .pai-hit-title-group {{
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        gap: 8px;
        min-width: 0;
    }}
    .pai-hit-rank {{
        font-size: 12px;
        font-weight: 800;
        color: {c["text_secondary"]};
    }}
    .pai-hit-source {{
        font-size: 14px;
        font-weight: 700;
        color: {c["text_primary"]};
        overflow-wrap: anywhere;
    }}
    .pai-hit-content {{
        font-size: 13.5px;
        line-height: 1.6;
        color: {c["text_primary"]};
        white-space: pre-wrap;
        background: {c["input_bg"]};
        border: 1px solid {c["border"]};
        border-radius: 10px;
        padding: 12px 14px;
    }}
    .pai-hit-meta {{
        display: flex;
        flex-wrap: wrap;
        gap: 6px;
        align-items: center;
    }}
    .pai-hit-meta-chip {{
        display: inline-flex;
        align-items: center;
        padding: 2px 9px;
        border-radius: 999px;
        font-size: 11.5px;
        font-weight: 600;
        background: {c["bg_canvas"]};
        border: 1px solid {c["border"]};
        color: {c["text_secondary"]};
    }}
    .pai-card-header-row {{
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        justify-content: space-between;
        gap: 10px;
    }}
    .pai-kpi-card-accent {{
        border-top: 3px solid var(--pai-kpi-accent, {c["primary"]});
    }}

    /* ── Pill Sub-Tabs (Analysis Results + Vendor & Policy Explorer) ─────── */
    div[data-testid="stTabs"] {{
        gap: 16px !important;
    }}
    div[data-testid="stTabs"] div[role="tablist"],
    div[data-baseweb="tab-list"] {{
        display: flex !important;
        flex-wrap: wrap !important;
        gap: 6px !important;
        background: {c["surface"]} !important;
        border: 1px solid {c["border"]} !important;
        border-radius: 12px !important;
        padding: 5px !important;
        width: fit-content !important;
        max-width: 100% !important;
    }}
    div[data-testid="stTabs"] button[role="tab"],
    button[data-baseweb="tab"] {{
        border: none !important;
        border-radius: 9px !important;
        padding: 8px 16px !important;
        min-height: {s["btn_min_height"]} !important;
        background: transparent !important;
        color: {c["text_secondary"]} !important;
        font-family: 'Manrope', sans-serif !important;
        font-size: 13.5px !important;
        font-weight: 600 !important;
        margin: 0 !important;
        transition: background-color 0.15s ease, color 0.15s ease !important;
    }}
    div[data-testid="stTabs"] button[role="tab"]:focus-visible,
    button[data-baseweb="tab"]:focus-visible {{
        outline: 2px solid {c["primary"]} !important;
        outline-offset: 2px !important;
        box-shadow: 0 0 0 3px rgba(36, 67, 199, 0.20) !important;
    }}
    div[data-testid="stTabs"] button[role="tab"] p,
    button[data-baseweb="tab"] p {{
        font-family: 'Manrope', sans-serif !important;
        font-size: 13.5px !important;
        font-weight: 600 !important;
        color: inherit !important;
        margin: 0 !important;
    }}
    div[data-testid="stTabs"] button[role="tab"]:hover,
    button[data-baseweb="tab"]:hover {{
        background: {c["bg_canvas"]} !important;
        color: {c["text_primary"]} !important;
    }}
    div[data-testid="stTabs"] button[role="tab"][aria-selected="true"],
    button[data-baseweb="tab"][aria-selected="true"] {{
        background: {c["primary"]} !important;
        color: #FFFFFF !important;
    }}
    div[data-testid="stTabs"] button[role="tab"][aria-selected="true"] p,
    button[data-baseweb="tab"][aria-selected="true"] p {{
        color: #FFFFFF !important;
        font-weight: 700 !important;
    }}
    /* Hide BaseWeb's default bottom highlight bar and divider border */
    div[data-baseweb="tab-highlight"],
    div[data-baseweb="tab-border"] {{
        display: none !important;
    }}
    div[data-testid="stTabs"] div[role="tabpanel"] {{
        padding-top: 8px !important;
    }}

    /* ── Polling Spinner & Inline Error / Offline Details ────────────────── */
    @keyframes pai-spin {{
        to {{ transform: rotate(360deg); }}
    }}
    .pai-polling-row {{
        display: flex;
        align-items: center;
        gap: 10px;
        font-size: 13.5px;
        font-weight: 500;
        color: {c["text_secondary"]};
        margin-top: -4px;
    }}
    .pai-spinner {{
        width: 16px;
        height: 16px;
        border: 2.5px solid {c["border"]};
        border-top-color: {c["primary"]};
        border-radius: 50%;
        flex-shrink: 0;
        animation: pai-spin 0.8s linear infinite;
    }}
    .pai-req-id {{
        display: inline-block;
        margin-top: 6px;
        padding: 2px 8px;
        border-radius: 6px;
        background: {c["surface"]};
        border: 1px solid {c["border"]};
        color: {c["text_secondary"]};
        font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
        font-size: 12px;
    }}
    .pai-offline-code {{
        display: block;
        margin-top: 8px;
        padding: 10px 12px;
        border-radius: 10px;
        background: {c["input_bg"]};
        border: 1px solid {c["border"]};
        font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
        font-size: 12.5px;
        color: {c["text_primary"]};
        overflow-x: auto;
        white-space: nowrap;
    }}

    /* ── Dataframes, Alerts, Checkboxes & Expanders refinement ───────────── */
    div[data-testid="stDataFrame"] {{
        border: 1px solid {c["border"]} !important;
        border-radius: 12px !important;
        overflow-x: auto !important;
        overflow-y: hidden !important;
        max-width: 100% !important;
        -webkit-overflow-scrolling: touch;
    }}
    div[data-testid="stAlert"] {{
        border-radius: 12px !important;
        border: 1px solid {c["border"]} !important;
        font-family: 'Manrope', sans-serif !important;
    }}
    div[data-testid="stPlotlyChart"] {{
        border-radius: 12px !important;
        overflow: hidden !important;
        max-width: 100% !important;
    }}
    div[data-testid="stExpander"] {{
        background: {c["surface"]} !important;
        border: 1px solid {c["border"]} !important;
        border-radius: {s["card_radius"]} !important;
        overflow: hidden;
    }}
    div[data-testid="stExpander"] summary {{
        font-weight: 700 !important;
        min-height: 44px !important;
        color: {c["text_primary"]} !important;
        padding: 12px 18px !important;
    }}
    div[data-testid="stExpander"] summary:focus-visible {{
        outline: 2px solid {c["primary"]} !important;
        outline-offset: -2px !important;
        border-radius: {s["card_radius"]} !important;
    }}
    div[data-testid="stExpander"] div[data-testid="stExpanderDetails"] {{
        padding: 4px 18px 18px 18px !important;
    }}
    div[data-testid="stCheckbox"] label p {{
        font-family: 'Manrope', sans-serif !important;
        font-size: 13.5px !important;
        color: {c["text_primary"]} !important;
    }}
    hr {{
        border-color: {c["border"]} !important;
        margin: 18px 0 !important;
    }}

    @media (max-width: 1024px) {{
        [class*="st-key-pai_as_grid"] > [data-testid="stHorizontalBlock"] {{
            flex-wrap: wrap !important;
        }}
        [class*="st-key-pai_as_grid"]
            > [data-testid="stHorizontalBlock"]
            > [data-testid="stColumn"] {{
            flex: 1 1 360px !important;
            min-width: 0 !important;
            width: auto !important;
        }}
    }}
    @media (max-width: 900px) {{
        .pai-stepper {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
        .block-container {{ padding: 20px 16px !important; }}
        .pai-page-header h1 {{ font-size: 26px !important; }}
        [class*="st-key-pai_as_grid"]
            > [data-testid="stHorizontalBlock"]
            > [data-testid="stColumn"] {{
            flex: 1 1 100% !important;
            min-width: 100% !important;
        }}
        div[data-testid="stHorizontalBlock"] {{
            flex-wrap: wrap !important;
        }}
        section[data-testid="stMain"] div[data-testid="stHorizontalBlock"]
            > [data-testid="stColumn"] {{
            flex: 1 1 240px !important;
            min-width: 0 !important;
        }}
        div[data-testid="stTabs"] div[role="tablist"],
        div[data-baseweb="tab-list"] {{
            width: 100% !important;
        }}
    }}
    @media (max-width: 640px) {{
        .block-container {{ padding: 16px 12px !important; }}
        .pai-page-header h1 {{ font-size: 24px !important; }}
        .pai-section-card,
        div[data-testid="stVerticalBlockBorderWrapper"],
        div[data-testid="stVerticalBlock"][class*="st-key-pai_as_card_"],
        div[data-testid="stVerticalBlock"][class*="st-key-pai_card_"] {{
            padding: 16px !important;
        }}
        section[data-testid="stMain"] div[data-testid="stHorizontalBlock"]
            > [data-testid="stColumn"] {{
            flex: 1 1 100% !important;
            min-width: 100% !important;
        }}
    }}
    @media (prefers-reduced-motion: reduce) {{
        .pai-spinner {{ animation: none !important; }}
        *, *::before, *::after {{ transition-duration: 0.01ms !important; }}
    }}
    </style>
    """
    st.markdown(css, unsafe_allow_html=True)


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
    """Render a pill status badge styled for white cards with #E1E6F0 borders."""
    label = (status or "unknown").replace("_", " ")
    fg, bg = _STATUS_BADGE_MAP.get((status or "").lower(), ("#4D5873", "#F4F6FA"))
    return (
        f'<span class="pai-badge" style="color:{fg};background:{bg};'
        f'border:1px solid {COLORS["border"]};">{escape(label)}</span>'
    )


def render_card_heading(title: str, badge_html: str = "") -> None:
    """Render a section card heading (18px / 700 #111A33) with optional right badge."""
    if badge_html:
        st.markdown(
            '<div class="pai-card-header-row">'
            f'<h2 class="pai-card-title">{escape(title)}</h2>'
            f"{badge_html}</div>",
            unsafe_allow_html=True,
        )
        return
    st.markdown(f'<h2 class="pai-card-title">{escape(title)}</h2>', unsafe_allow_html=True)


def render_card_subtitle(text: str) -> None:
    """Render muted secondary description text beneath a card heading."""
    st.markdown(f'<p class="pai-card-subtitle">{escape(text)}</p>', unsafe_allow_html=True)


def render_run_status_row(
    run_id: str,
    status: str,
    approval_status: str,
    *,
    degraded: bool = False,
) -> None:
    """Render the run identifier pill, status badge, and approval badge row."""
    degraded_chip = (
        f'<span class="pai-badge" style="color:{COLORS["warning_text"]};'
        f'background:{COLORS["warning_bg"]};border:1px solid #F4D8B1;">'
        "Degraded mode</span>"
        if degraded
        else ""
    )
    st.markdown(
        '<div class="pai-run-meta">'
        f'<span class="pai-run-id-pill">Run {escape(run_id[:8])}…</span>'
        f"{status_badge_html(status)}"
        '<span class="pai-meta-label">Approval</span>'
        f"{status_badge_html(approval_status)}"
        f"{degraded_chip}"
        "</div>",
        unsafe_allow_html=True,
    )


def render_executive_summary_banner(
    summary: str,
    approval_requirement: dict[str, Any] | None = None,
) -> None:
    """Render the executive summary card banner with optional policy approval meta."""
    meta_html = ""
    if approval_requirement and approval_requirement.get("required_approver"):
        approver = escape(str(approval_requirement["required_approver"]))
        evaluated = escape(str(approval_requirement.get("quotations_evaluated", "-")))
        min_req = escape(str(approval_requirement.get("min_quotations_required", "-")))
        meta_html = (
            '<div class="pai-rec-banner-meta">'
            f"Policy Approval Requirement: <strong>{approver}</strong> · "
            f"Quotes evaluated: {evaluated} / min required: {min_req}"
            "</div>"
        )
    st.markdown(
        '<div class="pai-rec-banner">'
        '<div class="pai-rec-banner-title">Executive Summary</div>'
        f"<div>{escape(summary)}</div>"
        f"{meta_html}"
        "</div>",
        unsafe_allow_html=True,
    )


def render_weights_chips(weights: dict[str, Any]) -> None:
    """Render color-swatched weight chips for the scoring formula strip."""
    chips: list[str] = []
    for key, color in WEIGHT_COLORS.items():
        raw = weights.get(key)
        default_val = {"price": 40, "delivery": 20, "warranty": 15, "history": 15, "compliance": 10}
        val = float(raw) if raw is not None else float(default_val[key])
        label = escape(WEIGHT_LABELS[key])
        chips.append(
            '<span class="pai-chip">'
            f'<span class="pai-weight-swatch" style="background:{color};"></span>'
            f"{label}: <strong>{val:.0f}%</strong>"
            "</span>"
        )
    st.markdown(f'<div class="pai-weights-chips">{"".join(chips)}</div>', unsafe_allow_html=True)


def render_email_meta_strip(
    *,
    to_vendor: str,
    to_email: str,
    tone: str,
    subject: str,
) -> None:
    """Render structured To / Tone / Subject metadata above the draft email box."""
    st.markdown(
        '<div class="pai-email-meta">'
        '<div class="pai-email-meta-item">'
        '<span class="pai-email-meta-label">To</span>'
        f'<span class="pai-email-meta-val">{escape(to_vendor)} '
        f"({escape(to_email or 'email pending')})</span>"
        "</div>"
        '<div class="pai-email-meta-item">'
        '<span class="pai-email-meta-label">Tone</span>'
        f'<span class="pai-email-meta-val">{escape(tone or "professional")}</span>'
        "</div>"
        '<div class="pai-email-meta-item">'
        '<span class="pai-email-meta-label">Subject</span>'
        f'<span class="pai-email-meta-val">{escape(subject or "-")}</span>'
        "</div>"
        "</div>",
        unsafe_allow_html=True,
    )


def render_email_draft_box(body: str) -> None:
    """Render the monospace draft email box with #C2710C left accent."""
    st.markdown(
        f'<div class="pai-email-box">{escape(body or "")}</div>',
        unsafe_allow_html=True,
    )


def render_notice_card(
    title: str,
    body: str,
    *,
    variant: str = "info",
    request_id: str | None = None,
) -> None:
    """Render a cohesive bordered notice card with left accent bar."""
    allowed_variants = {"info", "warning", "danger", "success", "neutral"}
    safe_variant = variant if variant in allowed_variants else "info"
    title_html = f'<div class="pai-notice-title">{escape(title)}</div>' if title else ""
    req_html = (
        f'<span class="pai-req-id">Request ID: {escape(request_id)}</span>'
        if request_id
        else ""
    )
    st.markdown(
        f'<div class="pai-notice-card {safe_variant}" role="status">'
        f"{title_html}"
        f'<div class="pai-notice-body">{escape(body)}</div>'
        f"{req_html}"
        "</div>",
        unsafe_allow_html=True,
    )


def render_polling_status(message: str) -> None:
    """Render an accessible inline spinner row during active multi-agent execution."""
    st.markdown(
        '<div class="pai-polling-row" role="status" aria-live="polite">'
        '<span class="pai-spinner" aria-hidden="true"></span>'
        f"<span>{escape(message)}</span>"
        "</div>",
        unsafe_allow_html=True,
    )


def render_rag_hit_card(rank: int, hit: dict[str, Any]) -> None:
    """Render a styled RAG search hit card with similarity badge and metadata chips."""
    score = hit.get("similarity_score")
    metadata = hit.get("metadata") if isinstance(hit.get("metadata"), dict) else {}
    collection = str(hit.get("collection") or "knowledge_base")
    source = str(hit.get("source") or metadata.get("source") or "unknown")
    content = str(hit.get("content") or hit.get("text") or "").strip()

    sim_badge = ""
    if isinstance(score, int | float):
        if score >= 0.75:
            fg, bg = COLORS["success"], COLORS["success_bg"]
        elif score >= 0.5:
            fg, bg = COLORS["primary"], COLORS["info_bg"]
        else:
            fg, bg = COLORS["warning_text"], COLORS["warning_bg"]
        sim_badge = (
            f'<span class="pai-badge" style="color:{fg};background:{bg};'
            f'border:1px solid {COLORS["border"]};">Similarity {score:.3f}</span>'
        )

    col_badge = (
        f'<span class="pai-chip info">{escape(collection.replace("_", " "))}</span>'
    )

    meta_chips: list[str] = []
    for k, v in metadata.items():
        if v is None or v == "" or k == "source":
            continue
        meta_chips.append(
            f'<span class="pai-hit-meta-chip">{escape(str(k))}: {escape(str(v))}</span>'
        )
    meta_html = (
        f'<div class="pai-hit-meta">{"".join(meta_chips)}</div>'
        if meta_chips
        else ""
    )

    st.markdown(
        '<div class="pai-hit-card">'
        '<div class="pai-hit-header">'
        '<div class="pai-hit-title-group">'
        f'<span class="pai-hit-rank">#{int(rank)}</span>'
        f"{col_badge}"
        f'<span class="pai-hit-source">{escape(source)}</span>'
        "</div>"
        f"{sim_badge}"
        "</div>"
        f'<div class="pai-hit-content">{escape(content)}</div>'
        f"{meta_html}"
        "</div>",
        unsafe_allow_html=True,
    )


def render_upload_summary_chips(summary: dict[str, Any]) -> None:
    """Render compact count chips summarizing the most recent quotation upload."""
    req_id = str(summary.get("request_id") or "")
    uploaded = int(summary.get("uploaded_count") or 0)
    deduped = int(summary.get("deduplicated_count") or 0)
    total = uploaded + deduped
    rfq_chip = (
        f'<span class="pai-chip info">RFQ {escape(req_id[:8])}…</span>' if req_id else ""
    )
    st.markdown(
        '<div class="pai-upload-chips">'
        f"{rfq_chip}"
        f'<span class="pai-chip success">{uploaded} new</span>'
        f'<span class="pai-chip muted">{deduped} deduped</span>'
        f'<span class="pai-chip">{total} total</span>'
        "</div>",
        unsafe_allow_html=True,
    )


def render_weights_header(total: int) -> None:
    """Render the Scoring weights card header with live Total X% indicator."""
    status_cls = "valid" if total == 100 else "invalid"
    st.markdown(
        '<div class="pai-weights-header">'
        '<h2 class="pai-card-title">Scoring weights</h2>'
        f'<span role="status" class="pai-weights-total {status_cls}">'
        f"Total {total}%"
        "</span>"
        "</div>",
        unsafe_allow_html=True,
    )


def render_weights_stacked_bar(weights: dict[str, int]) -> None:
    """Render the live 14px segmented bar reflecting current scoring weights."""
    total = sum(max(0, int(v)) for v in weights.values())
    scale = (100.0 / total) if total > 100 else 1.0
    segments: list[str] = []
    for key in WEIGHT_COLORS:
        val = max(0, int(weights.get(key, 0)))
        if val <= 0:
            continue
        width_pct = val * scale
        color = WEIGHT_COLORS[key]
        segments.append(
            f'<div class="pai-weights-seg" '
            f'style="width:{width_pct:.2f}%;background:{color};" '
            f'title="{escape(WEIGHT_LABELS[key])}: {val}%"></div>'
        )
    st.markdown(
        f'<div class="pai-weights-bar" aria-hidden="true">{"".join(segments)}</div>',
        unsafe_allow_html=True,
    )


def render_weight_slider_label(weight_key: str, value: int) -> None:
    """Render swatch dot + label + bold right-aligned percentage for a weight slider."""
    color = WEIGHT_COLORS[weight_key]
    label = WEIGHT_LABELS[weight_key]
    st.markdown(
        '<div class="pai-weight-row-label">'
        f'<span class="pai-weight-swatch" style="background:{color};"></span>'
        f'<span class="pai-weight-name">{escape(label)}</span>'
        f'<span class="pai-weight-pct">{int(value)}%</span>'
        "</div>",
        unsafe_allow_html=True,
    )


def render_page_header(title: str, subtitle: str = "") -> None:
    """Render the clean page header (30px / 800 #111A33 + 14px #4D5873)."""
    sub_html = f"<p>{escape(subtitle)}</p>" if subtitle else ""
    st.markdown(
        f'<header class="pai-page-header"><h1>{escape(title)}</h1>{sub_html}</header>',
        unsafe_allow_html=True,
    )


def render_kpi_card(
    label: str,
    value: str,
    sub: str = "",
    *,
    accent: str | None = None,
) -> None:
    """Render a white KPI card with #E1E6F0 border and Manrope typography."""
    sub_html = f'<div class="pai-kpi-sub">{escape(sub)}</div>' if sub else ""
    cls = "pai-card pai-kpi-card-accent" if accent else "pai-card"
    style = f' style="--pai-kpi-accent:{escape(accent)};"' if accent else ""
    st.markdown(
        f'<div class="{cls}"{style}>'
        f'<div class="pai-kpi-label">{escape(label)}</div>'
        f'<div class="pai-kpi-value">{escape(value)}</div>'
        f"{sub_html}</div>",
        unsafe_allow_html=True,
    )


def render_sidebar_brand() -> None:
    """Render ProcureAI brand header inside the navy sidebar."""
    st.markdown(
        '<div class="pai-sb-brand">'
        '<div class="pai-sb-brand-name">ProcureAI</div>'
        '<div class="pai-sb-brand-sub">Procurement intelligence</div>'
        "</div>",
        unsafe_allow_html=True,
    )


def render_sidebar_status(*, online: bool, db_ok: bool) -> None:
    """Render the live health status dot row inside the sidebar footer."""
    if online and db_ok:
        state_cls, text = "ok", "Backend online · Database OK"
    elif online:
        state_cls, text = "err", "Backend online · Database degraded"
    else:
        state_cls, text = "err", "Backend offline"
    st.markdown(
        f'<div class="pai-sb-status {state_cls}">'
        f'<span class="pai-sb-dot {state_cls}"></span>'
        f"<span>{escape(text)}</span>"
        f"</div>",
        unsafe_allow_html=True,
    )


def render_sidebar_user_block(full_name: str, email: str) -> None:
    """Render the signed-in user block with #5A6CA6 top divider."""
    st.markdown(
        '<div class="pai-sb-user">'
        f'<div class="pai-sb-user-name">{escape(full_name)}</div>'
        f'<div class="pai-sb-user-email">{escape(email)}</div>'
        "</div>",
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
