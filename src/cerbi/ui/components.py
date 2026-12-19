"""Shared design tokens and read-only presentation helpers for CERBI Streamlit pages.

Follows `docs/design.md` §9.2: native Streamlit widgets for interactive controls, and
controlled HTML (with every dynamic value escaped) only for compact read-only chrome.
This module never queries storage; pages pass in data returned by `cerbi.db.queries`.
"""

from __future__ import annotations

import html
import re
from collections.abc import Callable
from typing import Any, Final, Literal

import plotly.graph_objects as go
import streamlit as st

# ---------------------------------------------------------------------------
# Design tokens (docs/design.md §2–§3, §6)
# ---------------------------------------------------------------------------

COLORS: Final[dict[str, str]] = {
    "primary": "#1B365D",
    "primary_hover": "#122643",
    "secondary": "#0E7490",
    "secondary_soft": "#ECFEFF",
    "bg_page": "#F8FAFC",
    "bg_surface": "#FFFFFF",
    "bg_subtle": "#F1F5F9",
    "border": "#E2E8F0",
    "border_strong": "#CBD5E1",
    "text_primary": "#0F172A",
    "text_secondary": "#475569",
    "text_muted": "#64748B",
    "text_inverse": "#FFFFFF",
    "milestone": "#64748B",
}

CHART_PALETTE: Final[tuple[str, ...]] = (
    "#1B365D",
    "#0E7490",
    "#D97706",
    "#7C3AED",
    "#059669",
    "#DC2626",
)
CHART_OTHER: Final[str] = "#94A3B8"
SEQUENTIAL_SCALE: Final[tuple[str, ...]] = ("#E0F2FE", "#7DD3FC", "#0284C7", "#0369A1", "#1B365D")

FONT_STACK: Final[str] = (
    '"Inter", "Noto Sans Khmer", -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif'
)
MONO_STACK: Final[str] = '"JetBrains Mono", "Fira Code", ui-monospace, SFMono-Regular, monospace'

PLOTLY_CONFIG: Final[dict[str, Any]] = {
    "displaylogo": False,
    "modeBarButtonsToRemove": ["lasso2d", "select2d"],
    "toImageButtonOptions": {"format": "png", "scale": 2},
}

Tone = Literal["success", "warning", "danger", "info", "neutral", "live"]

# (foreground, background, icon) per semantic tone (docs/design.md §3.3, §8).
_TONES: Final[dict[str, tuple[str, str, str]]] = {
    "success": ("#15803D", "#F0FDF4", "✓"),
    "warning": ("#B45309", "#FFFBEB", "⚠"),
    "danger": ("#B91C1C", "#FEF2F2", "✕"),
    "info": ("#1D4ED8", "#EFF6FF", ""),
    "neutral": ("#475569", "#F1F5F9", "—"),
    "live": ("#0E7490", "#ECFEFF", ""),
}

# SDMX status flag → badge tone.
STATUS_FLAG_TONES: Final[dict[str, Tone]] = {
    "FINAL": "success",
    "PROVISIONAL": "warning",
    "SUPPRESSED": "neutral",
    "MISSING": "neutral",
}

SOURCE_BADGES: Final[dict[str, tuple[str, Tone]]] = {
    "official": ("Official · DataEF", "info"),
    "odc": ("Official · ODC", "info"),
    "live": ("Live · CDC", "live"),
}

_MD_SPECIAL = re.compile(r"([\\`*_{}\[\]()#+\-.!|>~<$])")


def escape_markdown(text: Any) -> str:
    """Escape Markdown control characters so stored text renders literally."""
    return _MD_SPECIAL.sub(r"\\\1", "" if text is None else str(text))


# ---------------------------------------------------------------------------
# Controlled HTML chrome (all dynamic values escaped)
# ---------------------------------------------------------------------------


def status_badge_html(label: str, tone: Tone = "neutral", *, show_icon: bool = True) -> str:
    """Return escaped HTML for a compact status/source badge.

    Set `show_icon=False` for descriptive tags (e.g. a category) that are not a status.
    """
    fg, bg, icon = _TONES.get(tone, _TONES["neutral"])
    text = f"{icon} {label}".strip() if icon and show_icon else label
    return (
        f'<span style="display:inline-block;padding:2px 8px;border-radius:6px;'
        f"background:{bg};color:{fg};font-size:11px;font-weight:600;letter-spacing:0.05em;"
        f'text-transform:uppercase;line-height:1.6;white-space:nowrap;">'
        f"{html.escape(text)}</span>"
    )


def render_status_badge(label: str, tone: Tone = "neutral") -> None:
    """Render a single status/source badge."""
    st.markdown(status_badge_html(label, tone), unsafe_allow_html=True)


def render_page_header(title: str, subtitle: str, source_badge: str | None = None) -> None:
    """Render the page H1, one-line description, and optional source badge."""
    badge = ""
    if source_badge in SOURCE_BADGES:
        label, tone = SOURCE_BADGES[source_badge]
        badge = status_badge_html(label, tone)
    elif source_badge:
        badge = status_badge_html(source_badge, "info")
    st.markdown(
        f'<div style="margin-bottom:8px;">'
        f'<h1 style="font-size:28px;line-height:1.25;font-weight:700;letter-spacing:-0.02em;'
        f'color:{COLORS["text_primary"]};margin:0 0 4px 0;padding:0;">{html.escape(title)}</h1>'
        f'<div style="font-size:14px;color:{COLORS["text_secondary"]};line-height:1.5;">'
        f"{html.escape(subtitle)} {badge}</div></div>",
        unsafe_allow_html=True,
    )


def render_kpi_card(
    label: str,
    value: Any,
    unit: str = "",
    period: str = "",
    source_type: str = "official",
    delta: str | None = None,
    status_flag: str = "FINAL",
) -> None:
    """Render a KPI metric card; `None` values display as `—` with their status flag."""
    source_label, source_tone = SOURCE_BADGES.get(source_type, SOURCE_BADGES["official"])
    if value is None or (isinstance(value, float) and value != value):
        shown = "—"
    elif isinstance(value, int | float):
        shown = f"{value:,}"
    else:
        shown = str(value)
    flag = (status_flag or "FINAL").upper()
    flag_badge = (
        "" if flag == "FINAL" else status_badge_html(flag, STATUS_FLAG_TONES.get(flag, "neutral"))
    )
    context = " · ".join(part for part in (period, delta or "") if part)
    unit_html = (
        f'<span style="font-size:14px;font-weight:500;color:{COLORS["text_secondary"]};'
        f'margin-left:4px;">{html.escape(unit)}</span>'
        if unit
        else ""
    )
    st.markdown(
        f'<div style="background:{COLORS["bg_surface"]};border:1px solid {COLORS["border"]};'
        f'border-radius:8px;padding:16px;height:100%;">'
        f'<div style="display:flex;justify-content:space-between;gap:8px;align-items:center;'
        f'flex-wrap:wrap;">'
        f'<span style="font-size:11px;font-weight:600;letter-spacing:0.05em;'
        f'text-transform:uppercase;color:{COLORS["text_secondary"]};">{html.escape(label)}</span>'
        f"{status_badge_html(source_label, source_tone)}</div>"
        f'<div style="font-size:32px;line-height:1.1;font-weight:700;letter-spacing:-0.02em;'
        f'color:{COLORS["text_primary"]};font-variant-numeric:tabular-nums;margin-top:8px;">'
        f"{html.escape(shown)}{unit_html}</div>"
        f'<div style="font-size:12px;color:{COLORS["text_muted"]};margin-top:6px;">'
        f"{html.escape(context)} {flag_badge}</div></div>",
        unsafe_allow_html=True,
    )


def provenance_text(source: str, table: str, period: str, updated_at: str) -> str:
    """Return the standard one-line provenance string (docs/design.md §6.3)."""
    return f"Source: {source} · Table: {table} · Period: {period} · Updated: {updated_at}"


def render_provenance_footer(source: str, table: str, period: str, updated_at: str) -> None:
    """Render the provenance footnote beneath a table or KPI group."""
    st.markdown(
        f'<div style="font-size:12px;color:{COLORS["text_muted"]};margin-top:4px;">'
        f"{html.escape(provenance_text(source, table, period, updated_at))}</div>",
        unsafe_allow_html=True,
    )


def render_empty_state(
    message: str,
    on_reset: Callable[[], None] | None = None,
    *,
    key: str = "empty_state_reset",
) -> None:
    """Render a neutral empty-state card with an optional Reset Filters button."""
    st.markdown(
        f'<div style="background:{COLORS["bg_page"]};border:1px dashed {COLORS["border_strong"]};'
        f"border-radius:8px;padding:32px 16px;text-align:center;font-size:14px;"
        f'color:{COLORS["text_secondary"]};">{html.escape(message)}</div>',
        unsafe_allow_html=True,
    )
    if on_reset is not None:
        st.button("Reset Filters", key=key, on_click=on_reset)


# ---------------------------------------------------------------------------
# Plotly theme (docs/design.md §6)
# ---------------------------------------------------------------------------


def apply_cerbi_chart_theme(
    fig: go.Figure,
    title: str,
    subtitle: str,
    x_title: str | None = None,
    y_title: str | None = None,
    height: int = 380,
    provenance: str | None = None,
) -> go.Figure:
    """Apply CERBI typography, colors, gridlines, legend, and provenance footer to `fig`."""
    fig.update_layout(
        height=height,
        title={
            "text": (
                f"{html.escape(title)}<br><span style='font-size:12px;"
                f"color:{COLORS['text_secondary']};font-weight:400;'>"
                f"{html.escape(subtitle)}</span>"
            ),
            "x": 0,
            "xanchor": "left",
            "y": 1,
            "yref": "container",
            "yanchor": "top",
            "pad": {"t": 12},
            "font": {"size": 16, "color": COLORS["text_primary"], "family": FONT_STACK},
        },
        font={"family": FONT_STACK, "size": 12, "color": COLORS["text_primary"]},
        paper_bgcolor=COLORS["bg_surface"],
        plot_bgcolor=COLORS["bg_surface"],
        colorway=list(CHART_PALETTE),
        # Top margin leaves room for the 2-line title above the horizontal legend.
        margin={"l": 16, "r": 16, "t": 110, "b": 96 if provenance else 40},
        legend={"orientation": "h", "x": 0, "y": 1.08, "xanchor": "left", "yanchor": "bottom"},
        hoverlabel={
            "bgcolor": COLORS["bg_surface"],
            "bordercolor": COLORS["border_strong"],
            "font": {"color": COLORS["text_primary"], "family": FONT_STACK},
        },
    )
    fig.update_xaxes(
        title_text=x_title,
        showgrid=False,
        linecolor=COLORS["border_strong"],
        tickfont={"color": COLORS["text_muted"], "size": 11},
    )
    fig.update_yaxes(
        title_text=y_title,
        gridcolor=COLORS["border"],
        linecolor=COLORS["border_strong"],
        tickfont={"color": COLORS["text_muted"], "size": 11},
    )
    if provenance:
        # Pixel offset below the plot keeps the footer clear of ticks at any chart height.
        fig.add_annotation(
            text=html.escape(provenance),
            xref="paper",
            yref="paper",
            x=0,
            y=0,
            yshift=-66,
            xanchor="left",
            yanchor="top",
            showarrow=False,
            font={"size": 11, "color": COLORS["text_muted"]},
        )
    return fig
