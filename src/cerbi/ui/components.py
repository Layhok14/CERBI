"""Shared design tokens and read-only presentation helpers for CERBI Streamlit pages.

Follows `docs/design.md` §9.2: native Streamlit widgets for interactive controls, and
controlled HTML (with every dynamic value escaped) only for compact read-only chrome.
This module never queries storage; pages pass in data returned by `cerbi.db.queries`.
"""

from __future__ import annotations

import base64
import html
import logging
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Final, Literal

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

logger = logging.getLogger(__name__)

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
DIVERGING_SCALE: Final[tuple[str, ...]] = ("#B91C1C", "#FCA5A5", "#F8FAFC", "#86EFAC", "#15803D")

CHART_HEIGHT_PRIMARY: Final[int] = 380
CHART_HEIGHT_SECONDARY: Final[int] = 320
CHART_HEIGHT_SPARKLINE: Final[int] = 120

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
    "neutral": ("#475569", "#F1F5F9", ""),
    "live": ("#0E7490", "#ECFEFF", ""),
}

MISSING_VALUE: Final[str] = "N/A"
MISSING_TEXT: Final[str] = "Not recorded"

# SDMX status flag -> badge tone.
STATUS_FLAG_TONES: Final[dict[str, Tone]] = {
    "FINAL": "success",
    "PROVISIONAL": "warning",
    "SUPPRESSED": "neutral",
    "MISSING": "neutral",
}

SOURCE_BADGES: Final[dict[str, tuple[str, Tone]]] = {
    "official": ("Official (DataEF)", "info"),
    "odc": ("Official (ODC)", "info"),
    "live": ("Live (CDC)", "live"),
}

_MD_SPECIAL = re.compile(r"([\\`*_{}\[\]()#+\-.!|>~<$])")


def escape_markdown(text: Any) -> str:
    """Escape Markdown control characters so stored text renders literally."""
    return _MD_SPECIAL.sub(r"\\\1", "" if text is None else str(text))


def _is_missing_value(value: Any) -> bool:
    if value is None:
        return True
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False


def format_number(
    value: Any,
    *,
    decimals: int = 0,
    prefix: str = "",
    suffix: str = "",
) -> str:
    """Format numeric KPI/table values with thousands separators; `None`/NaN become `N/A`."""
    if _is_missing_value(value):
        return MISSING_VALUE
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int | float):
        formatted = f"{value:,.{decimals}f}" if decimals > 0 else f"{int(round(value)):,}"
        return f"{prefix}{formatted}{suffix}"
    return f"{prefix}{value}{suffix}"


def configure_page(
    page_title: str,
    *,
    page_icon: str | None = None,
    layout: Literal["centered", "wide"] = "wide",
) -> None:
    """Configure page title and layout once per run (safe in standalone or `main.py` mode)."""
    if st.session_state.get("_cerbi_multipage"):
        return
    resolved_icon = get_page_icon() if page_icon is None else page_icon
    st.set_page_config(page_title=page_title, page_icon=resolved_icon, layout=layout)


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
        f'<span style="display:inline-block;padding:2px 8px;border-radius:4px;'
        f"background:{bg};color:{fg};font-size:12px;font-weight:500;"
        f'line-height:1.4;white-space:nowrap;flex-shrink:0;">'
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
    """Render a KPI metric card; `None` values display as `N/A` with their status flag."""
    source_label, source_tone = SOURCE_BADGES.get(source_type, SOURCE_BADGES["official"])
    if value is None or (isinstance(value, float) and value != value):
        shown = MISSING_VALUE
    elif isinstance(value, int | float):
        shown = f"{value:,}"
    else:
        shown = str(value)
    flag = (status_flag or "FINAL").upper()
    flag_badge = (
        "" if flag == "FINAL" else status_badge_html(flag, STATUS_FLAG_TONES.get(flag, "neutral"))
    )
    context = " | ".join(part for part in (period, delta or "") if part)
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
        f'<span style="font-size:13px;font-weight:500;'
        f'color:{COLORS["text_secondary"]};">{html.escape(label)}</span>'
        f"{status_badge_html(source_label, source_tone)}</div>"
        f'<div style="font-size:28px;line-height:1.15;font-weight:700;letter-spacing:-0.02em;'
        f'color:{COLORS["text_primary"]};font-variant-numeric:tabular-nums;margin-top:8px;">'
        f"{html.escape(shown)}{unit_html}</div>"
        f'<div style="font-size:12px;color:{COLORS["text_muted"]};margin-top:6px;">'
        f"{html.escape(context)} {flag_badge}</div></div>",
        unsafe_allow_html=True,
    )


def provenance_text(source: str, table: str, period: str, updated_at: str) -> str:
    """Return the standard one-line provenance string (docs/design.md §6.3)."""
    return f"Source: {source} | Table: {table} | Period: {period} | Updated: {updated_at}"


def format_provenance_multiline(source: str, table: str, period: str, updated_at: str) -> str:
    """Return a two-line provenance string so Plotly footers do not clip horizontally."""
    return f"Source: {source} | Table: {table}\nPeriod: {period} | Updated: {updated_at}"


def render_provenance_footer(source: str, table: str, period: str, updated_at: str) -> None:
    """Render the provenance footnote beneath a table or KPI group."""
    st.markdown(
        f'<div style="font-size:12px;color:{COLORS["text_muted"]};margin-top:4px;">'
        f"{html.escape(provenance_text(source, table, period, updated_at))}</div>",
        unsafe_allow_html=True,
    )


def render_db_error_banner(
    service: str = "database",
    *,
    context: str | None = None,
    action: str | None = None,
) -> None:
    """Render a concise, safe database connection error banner (no raw tracebacks or SQL)."""
    lead = context.strip() if context else f"Unable to connect to {service} right now."
    guidance = (
        action.strip()
        if action
        else f"Check that {service} is running and reachable, then reload the page."
    )
    st.error(f"{lead} {guidance}")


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
    subtitle: str = "",
    x_title: str | None = None,
    y_title: str | None = None,
    height: int = 380,
    provenance: str | None = None,
) -> go.Figure:
    """Apply CERBI typography, colors, gridlines, legend, and provenance footer to `fig`."""
    title_html = html.escape(title)
    if subtitle:
        title_html += (
            f"<br><span style='font-size:12px;color:{COLORS['text_secondary']};"
            f"font-weight:400;'>{html.escape(subtitle)}</span>"
        )
    fig.update_layout(
        height=height,
        title={
            "text": title_html,
            "x": 0.5,
            "xref": "container",
            "xanchor": "center",
            "y": 0.97,
            "yref": "container",
            "yanchor": "top",
            "pad": {"t": 12, "b": 8},
            "font": {"size": 15, "color": COLORS["text_primary"], "family": FONT_STACK},
        },
        font={"family": FONT_STACK, "size": 12, "color": COLORS["text_primary"]},
        paper_bgcolor=COLORS["bg_surface"],
        plot_bgcolor=COLORS["bg_surface"],
        colorway=list(CHART_PALETTE),
        # Leave clear vertical separation between title, optional subtitle, and legend.
        margin={"l": 16, "r": 16, "t": 116 if subtitle else 88, "b": 96 if provenance else 48},
        legend={
            "orientation": "h",
            "x": 0.5,
            "y": 1.02,
            "xanchor": "center",
            "yanchor": "bottom",
        },
        hoverlabel={
            "bgcolor": COLORS["bg_surface"],
            "bordercolor": COLORS["border_strong"],
            "font": {"color": COLORS["text_primary"], "family": FONT_STACK},
        },
    )
    fig.update_xaxes(
        title_text=x_title,
        title_font={"size": 13, "color": COLORS["text_secondary"], "family": FONT_STACK},
        title_standoff=8,
        automargin=True,
        showgrid=False,
        linecolor=COLORS["border_strong"],
        tickfont={"color": COLORS["text_secondary"], "size": 12},
    )
    fig.update_yaxes(
        title_text=y_title,
        title_font={"size": 13, "color": COLORS["text_secondary"], "family": FONT_STACK},
        title_standoff=10,
        automargin=True,
        gridcolor=COLORS["border"],
        linecolor=COLORS["border_strong"],
        tickfont={"color": COLORS["text_secondary"], "size": 12},
    )
    if provenance:
        # Pixel offset below the plot keeps the footer clear of ticks at any chart height.
        wrapped = "<br>".join(html.escape(part) for part in provenance.split("\n"))
        fig.add_annotation(
            text=wrapped,
            xref="paper",
            yref="paper",
            x=0,
            y=0,
            yshift=-56,
            xanchor="left",
            yanchor="top",
            align="left",
            showarrow=False,
            font={"size": 11, "color": COLORS["text_muted"]},
        )
    return fig


def add_regulatory_milestones(
    fig: go.Figure,
    regulations_df: pd.DataFrame,
    *,
    date_col: str = "effective_date",
    label_col: str = "short_name",
    year_axis: bool = False,
) -> go.Figure:
    """Overlay neutral vertical dotted lines for historical regulatory context (non-causal)."""
    if regulations_df.empty:
        return fig
    for _, row in regulations_df.iterrows():
        raw_x = row.get("effective_year" if year_axis else date_col)
        if _is_missing_value(raw_x):
            continue
        if year_axis:
            try:
                x_value: Any = int(raw_x)
            except (TypeError, ValueError):
                continue
        else:
            parsed = pd.to_datetime(raw_x, errors="coerce")
            if pd.isna(parsed):
                continue
            x_value = parsed.isoformat()

        raw_label = row.get(label_col) or row.get("title") or row.get("regulation_id") or ""
        label = str(raw_label).strip()
        fig.add_vline(
            x=x_value,
            line_width=1.5,
            line_dash="dot",
            line_color=COLORS["milestone"],
        )
        if label:
            fig.add_annotation(
                x=x_value,
                y=1,
                yref="paper",
                text=html.escape(label),
                showarrow=False,
                xanchor="left",
                yanchor="bottom",
                xshift=4,
                font={"size": 11, "color": COLORS["text_secondary"], "family": FONT_STACK},
            )
    return fig


def render_plotly_chart(
    fig: go.Figure,
    *,
    key: str | None = None,
    hide_modebar: bool = False,
) -> None:
    """Render a Plotly figure with CERBI export and modebar settings."""
    config = {**PLOTLY_CONFIG, "displayModeBar": False} if hide_modebar else PLOTLY_CONFIG
    st.plotly_chart(fig, width="stretch", config=config, key=key)


# ---------------------------------------------------------------------------
# Conformed dimension option builders & capability-driven filter widgets
# ---------------------------------------------------------------------------

_FILTER_DISABLED_REASONS: Final[dict[str, str]] = {
    "province": "Provincial breakdown is unavailable for this dataset.",
    "sector": "Sector breakdown is unavailable for this dataset.",
    "year": "Period filtering is unavailable for this dataset.",
}


def dataset_supports_filter(dataset_key: str | None, dimension: str) -> bool:
    """Return True if `dataset_key` supports `dimension` (`province`, `sector`, or `year`)."""
    if not dataset_key:
        return True
    from cerbi.config import DATASET_REGISTRY

    config = DATASET_REGISTRY.get(dataset_key)
    if config is None:
        return True
    return dimension in config.supported_filters


def build_province_options(
    geography_df: pd.DataFrame,
    *,
    include_national: bool = False,
) -> list[tuple[str, str]]:
    """Build sorted `(province_code, bilingual_label)` pairs from `dim_geography`."""
    if geography_df.empty or "province_code" not in geography_df.columns:
        return []
    seen: set[str] = set()
    options: list[tuple[str, str]] = []
    for _, row in geography_df.iterrows():
        if not include_national and "is_national" in geography_df.columns:
            raw_nat = row.get("is_national")
            if not _is_missing_value(raw_nat) and int(raw_nat) == 1:
                continue
        code = str(row.get("province_code") or "").strip()
        if not code or code in seen:
            continue
        seen.add(code)
        en = str(row.get("province_name_en") or "").strip() or code
        kh = str(row.get("province_name_kh") or "").strip()
        label = f"{en} ({kh})" if kh else en
        options.append((code, label))
    return sorted(options, key=lambda item: item[1].lower())


def build_sector_options(
    sector_df: pd.DataFrame,
    *,
    taxonomy: str | None = "ISIC",
) -> list[tuple[str, str]]:
    """Build sorted `(sector_code, label)` pairs from `dim_sector`."""
    if sector_df.empty or "sector_code" not in sector_df.columns:
        return []
    df = sector_df
    if taxonomy and "source_taxonomy" in df.columns:
        df = df[df["source_taxonomy"].fillna("").astype(str).str.upper() == taxonomy.upper()]
    seen: set[str] = set()
    options: list[tuple[str, str]] = []
    for _, row in df.iterrows():
        code = str(row.get("sector_code") or "").strip()
        if not code or code in seen:
            continue
        seen.add(code)
        name = str(row.get("sector_name_en") or "").strip()
        label = f"{code}: {name}" if name and name != code else code
        options.append((code, label))
    return sorted(options, key=lambda item: item[0])


def build_period_options(
    period_df: pd.DataFrame,
    *,
    period_types: Iterable[str] | None = None,
    descending: bool = True,
) -> list[str]:
    """Build sorted distinct `period_key` strings from `dim_period`."""
    if period_df.empty or "period_key" not in period_df.columns:
        return []
    df = period_df
    if period_types and "period_type" in df.columns:
        allowed = {t.strip().upper() for t in period_types if t.strip()}
        df = df[df["period_type"].fillna("").astype(str).str.upper().isin(allowed)]
    periods = sorted(
        {str(v).strip() for v in df["period_key"].dropna() if str(v).strip()},
        reverse=descending,
    )
    return periods


def render_province_filter(
    geography_df: pd.DataFrame,
    *,
    key: str = "filter_province",
    label: str = "Province",
    include_all: bool = True,
    all_label: str = "All provinces",
    include_national: bool = False,
    dataset_key: str | None = None,
    disabled: bool = False,
    disabled_reason: str | None = None,
    help_text: str | None = None,
) -> str | None:
    """Render a capability-aware province selector bound to `dim_geography`."""
    supported = dataset_supports_filter(dataset_key, "province")
    is_disabled = disabled or not supported
    options = build_province_options(geography_df, include_national=include_national)
    labels = dict(options)
    codes: list[str | None] = ([None] if include_all else []) + [code for code, _ in options]
    effective_help = (
        disabled_reason or _FILTER_DISABLED_REASONS["province"]
        if is_disabled
        else help_text or "Filter by Cambodian province or capital."
    )
    if not codes:
        st.selectbox(label, options=[], key=key, disabled=True, help=effective_help)
        return None
    selected = st.selectbox(
        label,
        options=codes,
        format_func=lambda code: all_label if code is None else labels.get(code, str(code)),
        index=0 if include_all else None,
        placeholder="Select a province...",
        key=key,
        disabled=is_disabled,
        help=effective_help,
    )
    return None if is_disabled else selected


def render_sector_filter(
    sector_df: pd.DataFrame,
    *,
    key: str = "filter_sector",
    label: str = "Sector",
    taxonomy: str | None = "ISIC",
    include_all: bool = True,
    all_label: str = "All sectors",
    dataset_key: str | None = None,
    disabled: bool = False,
    disabled_reason: str | None = None,
    help_text: str | None = None,
) -> str | None:
    """Render a capability-aware sector selector bound to `dim_sector`."""
    supported = dataset_supports_filter(dataset_key, "sector")
    is_disabled = disabled or not supported
    options = build_sector_options(sector_df, taxonomy=taxonomy)
    labels = dict(options)
    codes: list[str | None] = ([None] if include_all else []) + [code for code, _ in options]
    effective_help = (
        disabled_reason or _FILTER_DISABLED_REASONS["sector"]
        if is_disabled
        else help_text or "Filter by economic sector classification (ISIC, NSSF, or FDI)."
    )
    if not codes:
        st.selectbox(label, options=[], key=key, disabled=True, help=effective_help)
        return None
    selected = st.selectbox(
        label,
        options=codes,
        format_func=lambda code: all_label if code is None else labels.get(code, str(code)),
        index=0 if include_all else None,
        placeholder="Select a sector...",
        key=key,
        disabled=is_disabled,
        help=effective_help,
    )
    return None if is_disabled else selected


def render_period_filter(
    period_df: pd.DataFrame,
    *,
    key: str = "filter_period",
    label: str = "Reporting period",
    period_types: Iterable[str] | None = None,
    include_all: bool = True,
    all_label: str = "All periods",
    dataset_key: str | None = None,
    disabled: bool = False,
    disabled_reason: str | None = None,
    help_text: str | None = None,
) -> str | None:
    """Render a capability-aware reporting period selector bound to `dim_period`."""
    supported = dataset_supports_filter(dataset_key, "year")
    is_disabled = disabled or not supported
    periods = build_period_options(period_df, period_types=period_types)
    choices: list[str | None] = ([None] if include_all else []) + periods
    effective_help = (
        disabled_reason or _FILTER_DISABLED_REASONS["year"]
        if is_disabled
        else help_text or "Filter by annual or quarterly reporting period."
    )
    if not choices:
        st.selectbox(label, options=[], key=key, disabled=True, help=effective_help)
        return None
    selected = st.selectbox(
        label,
        options=choices,
        format_func=lambda period: all_label if period is None else str(period),
        index=0 if include_all else None,
        placeholder="Select a period...",
        key=key,
        disabled=is_disabled,
        help=effective_help,
    )
    return None if is_disabled else selected


def render_dimension_filter_bar(
    geography_df: pd.DataFrame,
    sector_df: pd.DataFrame,
    period_df: pd.DataFrame,
    *,
    dataset_key: str | None = None,
    key_prefix: str = "filter",
    taxonomy: str | None = "ISIC",
    include_all: bool = True,
    show_reset: bool = True,
) -> dict[str, str | None]:
    """Render standardized province, sector, and period filters in one horizontal bar."""
    prov_key = f"{key_prefix}_province"
    sec_key = f"{key_prefix}_sector"
    per_key = f"{key_prefix}_period"

    def _reset() -> None:
        for widget_key in (prov_key, sec_key, per_key):
            st.session_state.pop(widget_key, None)

    col_ratios = [4, 4, 3, 2] if show_reset else [4, 4, 3]
    cols = st.columns(col_ratios, vertical_alignment="bottom")
    with cols[0]:
        province_code = render_province_filter(
            geography_df,
            key=prov_key,
            include_all=include_all,
            dataset_key=dataset_key,
        )
    with cols[1]:
        sector_code = render_sector_filter(
            sector_df,
            key=sec_key,
            taxonomy=taxonomy,
            include_all=include_all,
            dataset_key=dataset_key,
        )
    with cols[2]:
        period_key = render_period_filter(
            period_df,
            key=per_key,
            include_all=include_all,
            dataset_key=dataset_key,
        )
    if show_reset:
        has_active = any(v is not None for v in (province_code, sector_code, period_key))
        with cols[3]:
            st.button(
                "Reset Filters",
                key=f"{key_prefix}_reset",
                on_click=_reset,
                disabled=not has_active,
                width="stretch",
            )
    return {
        "province_code": province_code,
        "sector_code": sector_code,
        "period_key": period_key,
    }


# ---------------------------------------------------------------------------
# Bento layout helpers (flat cards, no nested pastel icon tiles)
# ---------------------------------------------------------------------------

_BENTO_CSS = f"""
<style>
[class*="st-key-bento-"] {{
  background: {COLORS["bg_surface"]};
  border: 1px solid {COLORS["border"]};
  border-radius: 0;
  padding: 20px;
}}
.cerbi-metric {{
  padding: 8px 0;
  border-top: 1px solid {COLORS["border"]};
}}
.cerbi-metric-value {{
  font-size: 24px;
  line-height: 1.2;
  font-weight: 700;
  letter-spacing: -0.02em;
  color: {COLORS["text_primary"]};
  font-variant-numeric: tabular-nums;
  word-break: break-word;
}}
.cerbi-metric-label {{
  font-size: 13px;
  font-weight: 500;
  line-height: 1.35;
  color: {COLORS["text_secondary"]};
  margin-top: 2px;
}}
.cerbi-metric-caption {{
  font-size: 12px;
  line-height: 1.35;
  color: {COLORS["text_muted"]};
  margin-top: 2px;
}}
.cerbi-kpi-strip {{
  display: grid;
  grid-template-columns: repeat(var(--kpi-cols, 4), minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 16px;
}}
.cerbi-kpi-item {{
  background: {COLORS["bg_surface"]};
  border: 1px solid {COLORS["border"]};
  border-radius: 0;
  padding: 18px 16px;
  min-width: 0;
  display: flex;
  flex-direction: column;
  justify-content: center;
  align-items: center;
  text-align: center;
}}
.cerbi-kpi-label {{
  font-size: 13px;
  font-weight: 500;
  line-height: 1.35;
  color: {COLORS["text_secondary"]};
}}
.cerbi-kpi-value {{
  font-size: clamp(18px, 1.55vw, 24px);
  line-height: 1.25;
  font-weight: 700;
  letter-spacing: -0.02em;
  color: {COLORS["text_primary"]};
  font-variant-numeric: tabular-nums;
  overflow-wrap: anywhere;
  margin-top: 4px;
}}
/* Hide Streamlit's inline "Press Enter to submit form" hint so it never overlaps inputs. */
[data-testid="InputInstructions"] {{
  display: none;
}}
[class*="st-key-bento-reg-"] p,
[class*="st-key-bento-reg-"] li {{
  max-width: 72ch;
}}
/* Keep "View source on ODC" pinned to the bottom edge of equal-height regulation cards. */
[class*="st-key-bento-reg-"] [data-testid="stVerticalBlock"],
[class*="st-key-bento-spotlight"] [data-testid="stVerticalBlock"] {{
  display: flex;
  flex-direction: column;
  height: 100%;
}}
[class*="st-key-bento-reg-"] [data-testid="stElementContainer"]:has([data-testid="stLinkButton"]),
[class*="st-key-bento-spotlight"]
  [data-testid="stElementContainer"]:has([data-testid="stLinkButton"]) {{
  margin-top: auto;
  padding-top: 8px;
}}
/* Plain, neutral key-value metadata tags (no pastel fills). */
.cerbi-meta-row {{
  display: flex;
  flex-wrap: wrap;
  gap: 6px 8px;
  margin: 4px 0 12px;
}}
.cerbi-meta-tag {{
  display: inline-flex;
  align-items: baseline;
  gap: 5px;
  padding: 3px 8px;
  border-radius: 4px;
  background: {COLORS["bg_subtle"]};
  border: 1px solid {COLORS["border"]};
  font-size: 12px;
  line-height: 1.35;
  color: {COLORS["text_primary"]};
}}
.cerbi-meta-key {{
  color: {COLORS["text_muted"]};
  font-weight: 500;
}}
.cerbi-kpi-caption {{
  font-size: 12px;
  line-height: 1.35;
  color: {COLORS["text_muted"]};
  margin-top: 2px;
}}
@media (max-width: 960px) {{
  .cerbi-kpi-strip {{
    grid-template-columns: repeat(2, minmax(0, 1fr));
    row-gap: 16px;
  }}
  .cerbi-kpi-item:nth-child(2n) {{
    border-right: none;
  }}
}}
@media (max-width: 560px) {{
  .cerbi-kpi-strip {{
    grid-template-columns: 1fr;
  }}
  .cerbi-kpi-item {{
    border-right: none;
    border-bottom: 1px solid {COLORS["border"]};
    padding: 10px 16px;
  }}
  .cerbi-kpi-item:last-child {{
    border-bottom: none;
  }}
}}
.cerbi-card-header {{
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  margin-bottom: 12px;
}}
.cerbi-card-header-text {{
  min-width: 0;
  flex: 1;
}}
.cerbi-card-title {{
  font-size: 16px;
  line-height: 1.35;
  font-weight: 600;
  color: {COLORS["text_primary"]};
}}
.cerbi-card-subtitle {{
  font-size: 13px;
  line-height: 1.45;
  color: {COLORS["text_secondary"]};
  margin-top: 2px;
}}
</style>
"""


def inject_bento_styles() -> None:
    """Add the bento card and metric styles once per page run (no visible output)."""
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
        f'<div class="cerbi-card-header">'
        f'<div class="cerbi-card-header-text">'
        f'<div class="cerbi-card-title">{html.escape(title)}</div>{subtitle_html}</div>'
        f"{tag_html}</div>",
        unsafe_allow_html=True,
    )


def render_kpi_metric(label: str, value: Any, caption: str = "") -> None:
    """Render a flat, unboxed KPI metric (no pastel card, no decorative icon circle).

    `None` or NaN values display as `N/A`.
    """
    shown = (
        MISSING_VALUE
        if value is None or (isinstance(value, float) and value != value)
        else value
    )
    if isinstance(shown, int | float) and not isinstance(shown, bool):
        shown = f"{shown:,}"
    caption_html = (
        f'<div class="cerbi-metric-caption">{html.escape(caption)}</div>' if caption else ""
    )
    st.markdown(
        f'<div class="cerbi-metric">'
        f'<div class="cerbi-metric-value">{html.escape(str(shown))}</div>'
        f'<div class="cerbi-metric-label">{html.escape(label)}</div>'
        f"{caption_html}</div>",
        unsafe_allow_html=True,
    )


def render_kpi_strip(items: list[tuple[str, Any, str]]) -> None:
    """Render a full-width KPI bar with hairline vertical dividers (Path-style reference).

    Each item is `(label, value, caption)`. Values never break mid-range (`white-space: nowrap`).
    """
    if not items:
        return
    cols = max(1, len(items))
    cells: list[str] = []
    for label, value, caption in items:
        shown = (
            MISSING_VALUE
            if value is None or (isinstance(value, float) and value != value)
            else value
        )
        if isinstance(shown, int | float) and not isinstance(shown, bool):
            shown = f"{shown:,}"
        caption_html = (
            f'<div class="cerbi-kpi-caption">{html.escape(caption)}</div>' if caption else ""
        )
        cells.append(
            f'<div class="cerbi-kpi-item">'
            f'<div class="cerbi-kpi-label">{html.escape(label)}</div>'
            f'<div class="cerbi-kpi-value">{html.escape(str(shown))}</div>'
            f"{caption_html}</div>"
        )
    st.markdown(
        f'<div class="cerbi-kpi-strip" style="--kpi-cols:{cols};">{"".join(cells)}</div>',
        unsafe_allow_html=True,
    )


# ---------------------------------------------------------------------------
# App shell: clean white sidebar + accessible collapse/expand controls
# ---------------------------------------------------------------------------

# (label, Material Symbols icon, URL path or None while the page does not exist yet).
NavItem = tuple[str, str, str | None]
NavGroup = tuple[str, tuple[NavItem, ...]]

PAGES_DIR: Final[Path] = Path(__file__).resolve().parent / "pages"
ASSETS_DIR: Final[Path] = Path(__file__).resolve().parent / "assets"

LOGO_VARIANTS: Final[dict[str, Path]] = {
    "horizontal": ASSETS_DIR / "cerbi_logo_horizontal_transparent.png",
    "horizontal_svg": ASSETS_DIR / "cerbi_logo_horizontal_transparent.svg",
    "horizontal_white": ASSETS_DIR / "cerbi_logo_horizontal_white.png",
    "horizontal_dark": ASSETS_DIR / "cerbi_logo_horizontal_dark_transparent.png",
    "horizontal_dark_svg": ASSETS_DIR / "cerbi_logo_horizontal_dark_transparent.svg",
    "stacked": ASSETS_DIR / "cerbi_logo_stacked_transparent.png",
    "icon": ASSETS_DIR / "cerbi_icon_transparent.png",
    "icon_svg": ASSETS_DIR / "cerbi_icon_transparent.svg",
    "icon_white": ASSETS_DIR / "cerbi_icon_white.png",
    "icon_dark": ASSETS_DIR / "cerbi_icon_dark_transparent.png",
    "icon_dark_svg": ASSETS_DIR / "cerbi_icon_dark_transparent.svg",
    "mono_navy": ASSETS_DIR / "cerbi_logo_mono_navy_transparent.png",
    "mono_navy_svg": ASSETS_DIR / "cerbi_logo_mono_navy_transparent.svg",
    "mono_white": ASSETS_DIR / "cerbi_logo_mono_white_transparent.png",
    "mono_white_svg": ASSETS_DIR / "cerbi_logo_mono_white_transparent.svg",
    "favicon": ASSETS_DIR / "cerbi_favicon.png",
}


def get_logo_path(variant: str = "horizontal") -> Path:
    """Return the filesystem path for a named CERBI logo variant."""
    if variant not in LOGO_VARIANTS:
        valid = ", ".join(sorted(LOGO_VARIANTS))
        raise KeyError(f"Unknown CERBI logo variant {variant!r}; expected one of: {valid}")
    return LOGO_VARIANTS[variant]


def get_page_icon() -> str | None:
    """Return the CERBI favicon path for `st.set_page_config(page_icon=...)`."""
    path = LOGO_VARIANTS["favicon"]
    return str(path) if path.is_file() else None


@lru_cache(maxsize=24)
def load_logo_data_uri(variant: str = "icon") -> str | None:
    """Return a cached `data:image/...;base64,...` URI for inline HTML brand rendering."""
    path = get_logo_path(variant)
    if not path.is_file():
        return None
    mime = "image/svg+xml" if path.suffix.lower() == ".svg" else "image/png"
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{encoded}"


@dataclass(frozen=True)
class PageSpec:
    """Registry entry for a CERBI multipage screen."""

    group: str
    label: str
    icon: str
    filename: str
    url_path: str
    show_in_public_nav: bool = True


PAGE_SPECS: Final[tuple[PageSpec, ...]] = (
    PageSpec("Explorer", "Overview", "pie_chart", "1_overview.py", "overview"),
    PageSpec(
        "Explorer",
        "Business Explorer",
        "leaderboard",
        "2_business_explorer.py",
        "business-explorer",
    ),
    PageSpec(
        "Explorer",
        "Regulation Explorer",
        "gavel",
        "3_regulation_explorer.py",
        "regulation-explorer",
    ),
    PageSpec("Explorer", "Submit Activity", "post_add", "4_submit_activity.py", "submit-activity"),
    PageSpec(
        "Operations",
        "Admin Portal",
        "admin_panel_settings",
        "5_data_management.py",
        "admin",
    ),
    PageSpec(
        "Operations",
        "Datasets & Uploads",
        "database",
        "6_admin_datasets.py",
        "admin-datasets",
        show_in_public_nav=False,
    ),
    PageSpec(
        "Operations",
        "Run History",
        "history",
        "7_admin_history.py",
        "admin-history",
        show_in_public_nav=False,
    ),
)


def discover_pages(pages_dir: Path = PAGES_DIR) -> list[tuple[PageSpec, Path]]:
    """Return `(PageSpec, file_path)` pairs for every page implemented under `pages_dir`."""
    found: list[tuple[PageSpec, Path]] = []
    for spec in PAGE_SPECS:
        candidate = pages_dir / spec.filename
        if candidate.is_file():
            found.append((spec, candidate))
    return found


def build_nav_groups(pages_dir: Path = PAGES_DIR) -> tuple[NavGroup, ...]:
    """Build grouped sidebar navigation with live URLs for implemented pages and None otherwise.

    The first implemented page is Streamlit's default page, which is mounted at `/` rather than
    `/<url_path>`.
    """
    grouped: dict[str, list[NavItem]] = {}
    default_assigned = False
    for spec in PAGE_SPECS:
        exists = (pages_dir / spec.filename).is_file()
        if exists and not default_assigned:
            url: str | None = "/"
            default_assigned = True
        else:
            url = f"/{spec.url_path}" if exists else None
        if not spec.show_in_public_nav:
            continue
        grouped.setdefault(spec.group, []).append((spec.label, spec.icon, url))
    return tuple((heading, tuple(items)) for heading, items in grouped.items())


PUBLIC_NAV_GROUPS: Final[tuple[NavGroup, ...]] = build_nav_groups()
# Admin shell: focused operational pages plus a link back to the public portal.
ADMIN_NAV_GROUPS: Final[tuple[NavGroup, ...]] = (
    (
        "Operations",
        (
            ("Health & CDC", "monitoring", "/admin"),
            ("Datasets & Uploads", "database", "/admin-datasets"),
            ("Run History", "history", "/admin-history"),
        ),
    ),
    ("Public portal", (("Public Explorer", "arrow_back", "/"),)),
)

PUBLIC_FOOTER: Final[str] = ""
ADMIN_FOOTER: Final[str] = ""

PUBLIC_NAV: Final[tuple[NavItem, ...]] = tuple(
    item for _, items in PUBLIC_NAV_GROUPS for item in items
)

_SHELL_CSS = f"""
<style>
[data-testid="stHeader"] {{
  background: transparent;
}}
[data-testid="stSidebar"] {{
  background: {COLORS["bg_surface"]};
  border-right: 1px solid {COLORS["border"]};
}}
[data-testid="stSidebar"][aria-expanded="true"] {{
  min-width: 252px;
  max-width: 252px;
}}
[data-testid="stSidebar"][aria-expanded="false"] {{
  min-width: 0;
  max-width: 0;
  border-right: none;
}}
[data-testid="stSidebar"] > div:first-child {{
  display: flex;
  flex-direction: column;
  height: 100%;
}}
/* Make sidebar collapse and expand buttons clearly visible and accessible. */
[data-testid="stSidebarCollapseButton"] button,
[data-testid="stExpandSidebarButton"],
[data-testid="collapsedControl"] button {{
  background: {COLORS["bg_surface"]};
  border: 1px solid {COLORS["border_strong"]};
  border-radius: 6px;
  color: {COLORS["text_primary"]};
  width: 34px;
  height: 34px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.06);
  transition: background-color 150ms ease, border-color 150ms ease;
}}
[data-testid="stSidebarCollapseButton"] button:hover,
[data-testid="stExpandSidebarButton"]:hover,
[data-testid="collapsedControl"] button:hover {{
  background: {COLORS["bg_subtle"]};
  border-color: {COLORS["primary"]};
}}
[data-testid="stSidebarCollapseButton"] button:focus-visible,
[data-testid="stExpandSidebarButton"]:focus-visible,
[data-testid="collapsedControl"] button:focus-visible {{
  outline: 2px solid {COLORS["secondary"]};
  outline-offset: 2px;
}}
[data-testid="collapsedControl"] {{
  top: 0.75rem;
  left: 0.75rem;
  z-index: 100;
}}
.cerbi-icon {{
  font-family: "Material Symbols Rounded"; font-weight: 400; font-style: normal;
  font-size: 19px; line-height: 1; display: inline-block; user-select: none;
  flex-shrink: 0;
}}
.cerbi-brand {{
  display: flex; align-items: center; gap: 10px;
  padding: 0 6px 16px; margin-bottom: 12px;
  border-bottom: 1px solid {COLORS["border"]};
}}
.cerbi-brand-mark {{
  width: 40px; height: 40px;
  display: flex; align-items: center; justify-content: center;
  flex-shrink: 0;
}}
.cerbi-brand-mark img {{
  width: 100%; height: 100%; object-fit: contain; display: block;
}}
.cerbi-brand-mark-fallback {{
  width: 34px; height: 34px; border-radius: 6px; background: {COLORS["primary"]};
  color: #FFFFFF; display: flex; align-items: center; justify-content: center;
  flex-shrink: 0;
}}
.cerbi-brand-name {{
  font-size: 16px; font-weight: 600; color: {COLORS["text_primary"]}; line-height: 1.2;
}}
.cerbi-brand-sub {{ font-size: 12px; color: {COLORS["text_secondary"]}; }}
.cerbi-nav-group {{ margin-bottom: 16px; }}
.cerbi-nav-group-label {{
  font-size: 12px; font-weight: 500; color: {COLORS["text_muted"]};
  padding: 0 12px 6px;
}}
.cerbi-nav {{ display: flex; flex-direction: column; gap: 2px; }}
.cerbi-nav-item {{
  display: flex; align-items: center; gap: 10px; padding: 9px 12px; border-radius: 6px;
  font-size: 13px; font-weight: 500; color: {COLORS["text_secondary"]}; text-decoration: none;
  white-space: nowrap; border-left: 3px solid transparent;
  transition: background-color 150ms ease, color 150ms ease;
}}
a.cerbi-nav-item:hover {{ background: {COLORS["bg_subtle"]}; color: {COLORS["text_primary"]}; }}
.cerbi-nav-item.active {{
  background: #EFF6FF; color: {COLORS["primary"]}; font-weight: 600;
  border-left-color: {COLORS["primary"]}; border-radius: 0 6px 6px 0;
}}
.cerbi-nav-item.soon {{ color: {COLORS["text_muted"]}; opacity: 0.72; cursor: default; }}
.cerbi-nav-soon-tag {{
  margin-left: auto; font-size: 11px; font-weight: 400; color: {COLORS["text_muted"]};
}}
.cerbi-sidebar-footer {{
  margin-top: 24px; padding: 12px 12px 0;
  border-top: 1px solid {COLORS["border"]};
  font-size: 12px; line-height: 1.45; color: {COLORS["text_muted"]};
}}
.cerbi-page-header {{
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 16px;
  flex-wrap: wrap;
  margin-bottom: 16px;
}}
.cerbi-page-title {{
  font-size: 26px;
  line-height: 1.25;
  font-weight: 700;
  letter-spacing: -0.02em;
  color: {COLORS["text_primary"]};
  margin: 0;
}}
.cerbi-page-sub {{
  font-size: 14px;
  line-height: 1.45;
  color: {COLORS["text_secondary"]};
  margin-top: 4px;
}}
.block-container {{
  padding-top: 3.5rem;
  padding-bottom: 2.5rem;
  max-width: 100%;
}}
.cerbi-nav-item:focus-visible {{
  outline: 2px solid {COLORS["primary"]};
  outline-offset: 2px;
}}
[data-testid="stSidebar"] [data-testid="stPageLink-NavLink"] {{
  padding: 6px 12px;
  border-radius: 0;
  font-size: 14px;
  font-weight: 500;
  color: {COLORS["text_secondary"]};
  text-decoration: none;
}}
[data-testid="stSidebar"] [data-testid="stPageLink-NavLink"] span,
[data-testid="stSidebar"] [data-testid="stPageLink-NavLink"] p {{
  text-decoration: none;
}}
[data-testid="stDataFrame"],
.cerbi-table-scroll {{
  overflow-x: auto;
  max-width: 100%;
  width: 100%;
}}
.cerbi-plain-table {{
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}}
.cerbi-plain-table th {{
  text-align: left;
  font-weight: 500;
  color: {COLORS["text_secondary"]};
  background: {COLORS["bg_subtle"]};
  padding: 10px 12px;
  border-bottom: 1px solid {COLORS["border"]};
  white-space: nowrap;
}}
.cerbi-plain-table td {{
  padding: 10px 12px;
  border-bottom: 1px solid {COLORS["border"]};
  color: {COLORS["text_primary"]};
  vertical-align: top;
  overflow-wrap: anywhere;
}}
[data-testid="stSidebar"] [data-testid="stPageLink-NavLink"]:hover {{
  background: {COLORS["bg_subtle"]};
  color: {COLORS["text_primary"]};
}}
[data-testid="stSidebar"] [data-testid="stPageLink-NavLink"][aria-current="page"] {{
  background: {COLORS["bg_subtle"]};
  color: {COLORS["primary"]};
  font-weight: 600;
}}
[data-testid="stToast"] {{
  background: {COLORS["bg_surface"]};
  border: 1px solid {COLORS["border_strong"]};
  border-left: 4px solid {COLORS["primary"]};
  border-radius: 0;
  color: {COLORS["text_primary"]};
  box-shadow: 0 4px 14px rgba(15, 23, 42, 0.12);
  padding: 12px 16px;
  font-size: 13px;
  font-weight: 500;
}}
</style>
"""


def _nav_item_html(label: str, icon: str, url: str | None, active: bool) -> str:
    del icon
    inner = f"<span>{html.escape(label)}</span>"
    if active:
        return f'<span class="cerbi-nav-item active" aria-current="page">{inner}</span>'
    if url:
        href = html.escape(url, quote=True)
        return f'<a class="cerbi-nav-item" href="{href}" target="_self">{inner}</a>'
    return (
        f'<span class="cerbi-nav-item soon" title="Coming soon" aria-disabled="true">'
        f'{inner}<span class="cerbi-nav-soon-tag">Soon</span></span>'
    )


def render_sidebar_shell(
    active: str,
    nav: tuple[NavItem, ...] | None = None,
    *,
    groups: tuple[NavGroup, ...] | None = None,
    footer: str | None = None,
    footer_lines: tuple[str, ...] | None = None,
    brand_sub: str = "Cambodia Explorer",
) -> None:
    """Render the CERBI white sidebar with brand, grouped navigation, and footer.

    Pages without a file yet are shown muted with a quiet `Soon` label instead of dead links.
    `footer` is trusted, page-defined HTML (use `PUBLIC_FOOTER` or `ADMIN_FOOTER`);
    `footer_lines` is escaped and joined with `<br>`.
    """
    resolved_groups = build_nav_groups() if groups is None else groups
    sections = [("Navigation", nav)] if nav is not None else list(resolved_groups)
    page_map: dict[str, Any] = st.session_state.get("_cerbi_pages") or {}
    if footer is not None:
        footer_html = footer
    elif footer_lines is not None:
        footer_html = "<br>".join(html.escape(line) for line in footer_lines if line)
    else:
        footer_html = PUBLIC_FOOTER

    logo_uri = load_logo_data_uri("icon")
    if logo_uri:
        brand_mark_html = (
            '<div class="cerbi-brand-mark">'
            f'<img src="{logo_uri}" alt="CERBI logo" width="40" height="40" />'
            "</div>"
        )
    else:
        brand_mark_html = (
            '<div class="cerbi-brand-mark-fallback">'
            '<span class="cerbi-icon" aria-hidden="true">bar_chart</span></div>'
        )

    st.sidebar.markdown(
        _SHELL_CSS
        + f'<div class="cerbi-brand">{brand_mark_html}'
        '<div><div class="cerbi-brand-name">CERBI</div>'
        f'<div class="cerbi-brand-sub">{html.escape(brand_sub)}</div></div></div>',
        unsafe_allow_html=True,
    )

    if page_map:
        # Native st.page_link keeps the same WebSocket session so login state persists.
        for heading, items in sections:
            st.sidebar.markdown(
                f'<div class="cerbi-nav-group-label">{html.escape(heading)}</div>',
                unsafe_allow_html=True,
            )
            for label, icon, url in items:
                target = page_map.get(url) if url else None
                if target is not None:
                    st.sidebar.page_link(target, label=label, use_container_width=True)
                else:
                    st.sidebar.markdown(
                        _nav_item_html(label, icon, url, label == active),
                        unsafe_allow_html=True,
                    )
        if footer_html:
            st.sidebar.markdown(
                f'<div class="cerbi-sidebar-footer">{footer_html}</div>',
                unsafe_allow_html=True,
            )
        return

    groups_html = "".join(
        f'<div class="cerbi-nav-group">'
        f'<div class="cerbi-nav-group-label">{html.escape(heading)}</div>'
        f'<nav class="cerbi-nav" aria-label="{html.escape(heading)}">'
        + "".join(_nav_item_html(label, icon, url, label == active) for label, icon, url in items)
        + "</nav></div>"
        for heading, items in sections
    )
    footer_block = (
        f'<div class="cerbi-sidebar-footer">{footer_html}</div>' if footer_html else ""
    )
    st.sidebar.markdown(f"{groups_html}{footer_block}", unsafe_allow_html=True)


def render_topbar_title(
    title: str,
    subtitle: str = "",
    badge: str | None = None,
    *,
    tone: Tone = "info",
) -> None:
    """Clean page title block rendered directly on the canvas (no clipping border box)."""
    sub = f'<div class="cerbi-page-sub">{html.escape(subtitle)}</div>' if subtitle else ""
    badge_html = status_badge_html(badge, tone, show_icon=False) if badge else ""
    st.markdown(
        f'<div class="cerbi-page-header">'
        f'<div><h1 class="cerbi-page-title">{html.escape(title)}</h1>{sub}</div>'
        f"{badge_html}</div>",
        unsafe_allow_html=True,
    )


# ---------------------------------------------------------------------------
# Compatibility helpers used by data-explorer pages
# ---------------------------------------------------------------------------


def safe_call(
    label: str, fn: Callable[..., Any], *args: Any, **kwargs: Any
) -> tuple[Any, str | None]:
    """Run a query call and return (result, user_message).

    Logs exception details and returns a generic user-facing message on failure.
    """
    try:
        return fn(*args, **kwargs), None
    except Exception:  # noqa: BLE001 - UI should show a clear state, not internals
        logger.exception("UI data load failed: %s", label)
        return None, f"{label}. Please try again or check service status."


def is_empty(value: Any) -> bool:
    """Return True for None/empty DataFrame/empty mapping values."""
    if value is None:
        return True
    if isinstance(value, pd.DataFrame):
        return value.empty
    if isinstance(value, dict):
        return len(value) == 0
    return False


def fmt_int(value: Any) -> str:
    """Format a numeric value as an integer string."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return MISSING_VALUE
    try:
        return f"{int(round(float(value))):,}"
    except (TypeError, ValueError):
        return MISSING_VALUE


def fmt_usd_millions(value: Any) -> str:
    """Format a numeric value as USD millions."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return MISSING_VALUE
    try:
        return f"US$ {float(value):,.1f}M"
    except (TypeError, ValueError):
        return MISSING_VALUE


def last_updated_text(df: pd.DataFrame | None, column: str = "updated_at") -> str | None:
    """Return a formatted last-updated timestamp from a dataframe column."""
    if not isinstance(df, pd.DataFrame) or df.empty or column not in df.columns:
        return None
    ts = pd.to_datetime(df[column], errors="coerce", utc=True).dropna()
    if ts.empty:
        return None
    return ts.max().strftime("%Y-%m-%d %H:%M:%S UTC")


def provenance_caption(*parts: str | None) -> None:
    """Render a compact provenance caption from non-empty parts."""
    text = " ".join(part.strip() for part in parts if part and part.strip())
    if text:
        st.caption(text)


def build_options(
    df: pd.DataFrame | None, code_col: str, name_col: str | None = None
) -> dict[str, str]:
    """Build sorted option labels from a dataframe."""
    options: dict[str, str] = {}
    if not isinstance(df, pd.DataFrame) or df.empty or code_col not in df.columns:
        return options
    label_col = name_col if name_col and name_col in df.columns else code_col
    cols = [code_col] if label_col == code_col else [code_col, label_col]
    for _, row in df[cols].drop_duplicates().iterrows():
        code = str(row.get(code_col) or "").strip()
        if not code:
            continue
        name = row.get(label_col)
        name_text = "" if name is None or (isinstance(name, float) and pd.isna(name)) else str(name)
        name_text = name_text.strip()
        options[code] = f"{code} - {name_text}" if name_text and name_text != code else code
    return dict(sorted(options.items(), key=lambda item: item[1]))


def build_year_options(*dfs: pd.DataFrame | None) -> list[int]:
    """Collect sorted distinct years from one or more dataframes."""
    years: set[int] = set()
    for df in dfs:
        if not isinstance(df, pd.DataFrame) or df.empty or "year" not in df.columns:
            continue
        for value in pd.to_numeric(df["year"], errors="coerce").dropna().astype(int).tolist():
            years.add(value)
    return sorted(years, reverse=True)


def render_page_intro(title: str, description: str) -> None:
    """Render a simple page title/description (compat helper)."""
    render_topbar_title(title, description)


def notify_action(message: str, *, key: str | None = None) -> None:
    """Queue or display a high-contrast toast notification matching our sharp-box style."""
    if key:
        st.session_state[key] = message
    else:
        st.toast(message)


def flush_notification(key: str) -> None:
    """Show and clear a queued action notification after a rerun."""
    message = st.session_state.pop(key, None)
    if message:
        st.toast(str(message))


def render_error_banner(message: str) -> None:
    """Render a user-safe error/info banner (no raw exception details)."""
    st.info(message)
