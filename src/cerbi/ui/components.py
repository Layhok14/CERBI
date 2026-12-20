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


# ---------------------------------------------------------------------------
# Bento layout (Stitch "Overview Dashboard (Bento Style)" reference, design.md tokens)
# ---------------------------------------------------------------------------

TileTone = Literal["info", "success", "teal", "warning"]

# (tile background, icon circle background) per tone — the Stitch pastel KPI sub-cards.
TILE_TONES: Final[dict[str, tuple[str, str]]] = {
    "info": ("#EFF6FF", "#1D4ED8"),
    "success": ("#F0FDF4", "#15803D"),
    "teal": ("#ECFEFF", "#0E7490"),
    "warning": ("#FFFBEB", "#B45309"),
}

_BENTO_CSS = f"""
<style>
[class*="st-key-bento-"] {{
  background: {COLORS["bg_surface"]};
  border: 1px solid {COLORS["border"]};
  border-radius: 8px;
  padding: 20px;
}}
[class*="st-key-tile-"] {{
  border-radius: 8px;
  padding: 14px;
  gap: 6px;
}}
[class*="st-key-tile-"] [data-testid="stMarkdownContainer"] span[role="img"] {{
  color: #FFFFFF;
  border-radius: 9999px;
  padding: 6px;
  font-size: 20px;
  line-height: 1;
}}
{
    "".join(
        f'[class*="st-key-tile-{tone}-"] {{ background: {bg}; }}'
        f'[class*="st-key-tile-{tone}-"] span[role="img"] {{ background: {icon}; }}'
        for tone, (bg, icon) in TILE_TONES.items()
    )
}
.cerbi-tile-value {{
  font-size: 20px; line-height: 1.25; font-weight: 600; letter-spacing: -0.01em;
  color: {COLORS["text_primary"]}; font-variant-numeric: tabular-nums;
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden;
  min-height: 2.5em;
}}
.cerbi-tile-label {{ font-size: 12px; line-height: 1.4; color: {COLORS["text_secondary"]}; }}
.cerbi-card-title {{ font-size: 16px; line-height: 1.35; font-weight: 600; color: {
    COLORS["text_primary"]
}; }}
.cerbi-card-subtitle {{ font-size: 12px; line-height: 1.4; color: {COLORS["text_secondary"]}; }}
</style>
"""


def inject_bento_styles() -> None:
    """Add the bento card and tile styles once per page run (no visible output)."""
    st.markdown(_BENTO_CSS, unsafe_allow_html=True)


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "x"


def bento_card(key: str, **kwargs: Any) -> Any:
    """Return a white rounded bento card container (use as a `with` block)."""
    return st.container(key=f"bento-{_slug(key)}", **kwargs)


def render_card_header(
    title: str, subtitle: str = "", tag: str | None = None, tone: Tone = "info"
) -> None:
    """Render a bento card title, optional one-line subtitle, and an optional source tag."""
    tag_html = status_badge_html(tag, tone, show_icon=False) if tag else ""
    subtitle_html = (
        f'<div class="cerbi-card-subtitle">{html.escape(subtitle)}</div>' if subtitle else ""
    )
    st.markdown(
        f'<div style="display:flex;justify-content:space-between;align-items:flex-start;gap:8px;">'
        f'<div><div class="cerbi-card-title">{html.escape(title)}</div>{subtitle_html}</div>'
        f"{tag_html}</div>",
        unsafe_allow_html=True,
    )


def render_kpi_tile(label: str, value: Any, caption: str, tone: TileTone, icon: str) -> None:
    """Render a pastel KPI tile with a Material icon circle, value, label, and caption.

    `icon` is a Material Symbols name (e.g. "gavel"). `None` values display as "—".
    """
    shown = "—" if value is None or (isinstance(value, float) and value != value) else value
    if isinstance(shown, int | float) and not isinstance(shown, bool):
        shown = f"{shown:,}"
    with st.container(key=f"tile-{tone}-{_slug(label)}"):
        st.markdown(f":material/{icon}:")
        st.markdown(
            f'<div class="cerbi-tile-value" title="{html.escape(str(shown))}">'
            f"{html.escape(str(shown))}</div>"
            f'<div class="cerbi-tile-label">{html.escape(label)}</div>'
            f'<div class="cerbi-tile-label" style="color:{TILE_TONES[tone][1]};">'
            f"{html.escape(caption)}</div>",
            unsafe_allow_html=True,
        )


# ---------------------------------------------------------------------------
# App shell: white sidebar + top bar (Stitch "Bento Shell")
# ---------------------------------------------------------------------------

# (label, Material Symbols icon, URL path or None while the page does not exist yet).
NavItem = tuple[str, str, str | None]

PUBLIC_NAV: Final[tuple[NavItem, ...]] = (
    ("Overview", "pie_chart", None),
    ("Business Explorer", "leaderboard", None),
    ("Regulation Explorer", "gavel", None),
    ("Submit Activity", "post_add", None),
    ("Admin Portal", "admin_panel_settings", None),
)

_SHELL_CSS = f"""
<style>
[data-testid="stSidebar"] {{
  background: {COLORS["bg_surface"]};
  border-right: 1px solid {COLORS["border"]};
  min-width: 240px; max-width: 240px;
}}
.cerbi-icon {{
  font-family: "Material Symbols Rounded"; font-weight: 400; font-style: normal;
  font-size: 20px; line-height: 1; display: inline-block; user-select: none;
}}
.cerbi-brand {{ display: flex; align-items: center; gap: 12px; padding: 4px 8px 20px; }}
.cerbi-brand-mark {{
  width: 36px; height: 36px; border-radius: 8px; background: {COLORS["primary"]};
  color: #FFFFFF; display: flex; align-items: center; justify-content: center;
}}
.cerbi-brand-name {{
  font-size: 16px; font-weight: 600; color: {COLORS["text_primary"]}; line-height: 1.2;
}}
.cerbi-brand-sub {{ font-size: 12px; color: {COLORS["text_secondary"]}; }}
.cerbi-nav {{ display: flex; flex-direction: column; gap: 8px; }}
.cerbi-nav-item {{
  display: flex; align-items: center; gap: 12px; padding: 10px 12px; border-radius: 8px;
  font-size: 13px; font-weight: 500; color: {COLORS["text_secondary"]}; text-decoration: none;
  white-space: nowrap;
}}
a.cerbi-nav-item:hover {{ background: {COLORS["bg_subtle"]}; color: {COLORS["text_primary"]}; }}
.cerbi-nav-item.active {{ background: {COLORS["primary"]}; color: #FFFFFF; }}
.cerbi-nav-item.soon {{ color: #94A3B8; cursor: not-allowed; }}
.cerbi-cta {{
  margin-top: 32px; background: {COLORS["primary"]}; color: #FFFFFF; border-radius: 8px;
  padding: 16px; display: flex; flex-direction: column; align-items: center;
  text-align: center; gap: 8px;
}}
.cerbi-cta-mark {{
  width: 36px; height: 36px; border-radius: 8px; background: #FFFFFF; color: {COLORS["primary"]};
  display: flex; align-items: center; justify-content: center;
}}
.cerbi-cta-title {{ font-size: 16px; font-weight: 600; }}
.cerbi-cta-text {{ font-size: 12px; line-height: 1.4; }}
.cerbi-cta-button {{
  width: 100%; height: 36px; border-radius: 6px; background: #FFFFFF; color: {COLORS["primary"]};
  font-size: 13px; font-weight: 500; display: flex; align-items: center; justify-content: center;
  text-decoration: none;
}}
.cerbi-cta-button.soon {{ opacity: 0.6; cursor: not-allowed; }}
[class*="st-key-topbar"] {{
  background: {COLORS["bg_surface"]};
  border: 1px solid {COLORS["border"]};
  border-radius: 8px;
  padding: 10px 20px;
}}
.cerbi-topbar-title {{
  font-size: 20px; line-height: 1.3; font-weight: 600; letter-spacing: -0.01em;
  color: {COLORS["text_primary"]};
}}
.cerbi-topbar-sub {{ font-size: 12px; color: {COLORS["text_secondary"]}; }}
.block-container {{ padding-top: 2rem; }}
</style>
"""


def _nav_item_html(label: str, icon: str, url: str | None, active: bool) -> str:
    icon_html = f'<span class="cerbi-icon" aria-hidden="true">{html.escape(icon)}</span>'
    inner = f"{icon_html}{html.escape(label)}"
    if active:
        return f'<span class="cerbi-nav-item active" aria-current="page">{inner}</span>'
    if url:
        href = html.escape(url, quote=True)
        return f'<a class="cerbi-nav-item" href="{href}" target="_self">{inner}</a>'
    return (
        f'<span class="cerbi-nav-item soon" title="Coming soon" aria-disabled="true">{inner}</span>'
    )


def render_sidebar_shell(active: str, nav: tuple[NavItem, ...] = PUBLIC_NAV) -> None:
    """Render the CERBI white sidebar: brand, pill navigation, and the Submit Activity card.

    Pages without a URL yet are shown greyed out as "Coming soon" instead of dead links.
    """
    items = "".join(_nav_item_html(label, icon, url, label == active) for label, icon, url in nav)
    submit_url = next((url for label, _, url in nav if label == "Submit Activity"), None)
    button = (
        f'<a class="cerbi-cta-button" href="{html.escape(submit_url, quote=True)}" '
        'target="_self">Submit Report</a>'
        if submit_url
        else '<span class="cerbi-cta-button soon" title="Coming soon">Coming soon</span>'
    )
    st.sidebar.markdown(
        _SHELL_CSS + '<div class="cerbi-brand"><div class="cerbi-brand-mark">'
        '<span class="cerbi-icon" aria-hidden="true">bar_chart</span></div>'
        '<div><div class="cerbi-brand-name">CERBI</div>'
        '<div class="cerbi-brand-sub">Cambodia Explorer</div></div></div>'
        f'<nav class="cerbi-nav" aria-label="Primary navigation">{items}</nav>'
        '<div class="cerbi-cta"><div class="cerbi-cta-mark">'
        '<span class="cerbi-icon" aria-hidden="true">add_business</span></div>'
        '<div class="cerbi-cta-title">Submit Activity</div>'
        '<div class="cerbi-cta-text">Report new filings to the live CDC stream</div>'
        f"{button}</div>",
        unsafe_allow_html=True,
    )


def render_topbar_title(title: str, subtitle: str = "") -> None:
    """Title block for the top bar (place inside a `st.container(key="topbar…")`)."""
    sub = f'<div class="cerbi-topbar-sub">{html.escape(subtitle)}</div>' if subtitle else ""
    st.markdown(
        f'<div class="cerbi-topbar-title">{html.escape(title)}</div>{sub}',
        unsafe_allow_html=True,
    )
