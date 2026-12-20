"""Regulation Explorer: browse curated Cambodian business regulations in a bento layout.

Regulations are read once through `cerbi.db.queries` (docs/rules.md §1) and filtered in
memory with `cerbi.ui.regulation_filters`, so filter clicks are instant and every offered
option keeps at least one matching regulation. Regulatory milestones are historical context,
never causal evidence (docs/pipeline.md §5, docs/rules.md §6).
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable
from typing import Any

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from cerbi.db import queries
from cerbi.ui import components as ui
from cerbi.ui.regulation_filters import (
    FACETS,
    RegulationFilters,
    apply_filters,
    facet_options,
    normalize_filters,
    regulation_options,
    with_period,
)

TABLE_NAME = "analytics.dim_regulation"
SOURCE_LABEL = "Open Development Cambodia (ODC), curated"
CACHE_TTL_SECONDS = 300
CONTEXT_NOTE = (
    "Regulatory milestones are shown for historical context only. Their timing does not "
    "show that a regulation caused any change in business activity."
)
FACET_HELP = {
    "category": "Topic tag of the regulation.",
    "effective_period": "Five-year period in which the regulation took effect.",
    "regulation_type": (
        "Law: adopted by the National Assembly and promulgated by Royal Kram. "
        "Sub-Decree: issued by the Royal Government. Prakas: ministerial regulation."
    ),
    "issuing_body": "Institution that issued the instrument, as recorded by ODC.",
}
KEY_PICK = "reg_pick"
TIMELINE_BASE_HEIGHT = 360


def facet_key(facet: str) -> str:
    return f"reg_facet_{facet}"


# ---------------------------------------------------------------------------
# Data access (one cached read through the query layer)
# ---------------------------------------------------------------------------


@st.cache_data(ttl=CACHE_TTL_SECONDS, show_spinner=False)
def load_regulations() -> pd.DataFrame:
    return queries.get_regulations(start_year=0, end_year=65535)


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------


def _is_missing(value: Any) -> bool:
    if value is None:
        return True
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False


def format_date(value: Any) -> str:
    """Format a date-like value as `YYYY-MM-DD`; missing values become `Not recorded`."""
    if _is_missing(value):
        return ui.MISSING_TEXT
    if isinstance(value, dt.datetime):
        return value.date().isoformat()
    if isinstance(value, dt.date):
        return value.isoformat()
    parsed = pd.to_datetime(value, errors="coerce")
    return ui.MISSING_TEXT if pd.isna(parsed) else parsed.date().isoformat()


def format_text(value: Any) -> str:
    return (
        ui.MISSING_TEXT
        if _is_missing(value) or not str(value).strip()
        else str(value).strip()
    )


def highlight_items(value: Any) -> list[str]:
    """Normalize `compliance_highlights` (array, list, or `|`-separated text) to a list."""
    if value is None:
        return []
    if isinstance(value, str):
        items: Iterable[Any] = value.split("|")
    elif isinstance(value, Iterable):
        items = value
    else:
        return []
    return [str(item).strip() for item in items if item is not None and str(item).strip()]


def is_web_url(value: Any) -> bool:
    text = "" if _is_missing(value) else str(value).strip()
    return text.startswith(("https://", "http://")) and " " not in text


def display_name(row: pd.Series) -> str:
    short = format_text(row.get("short_name"))
    return short if short != ui.MISSING_TEXT else format_text(row.get("title"))


def latest_update(df: pd.DataFrame) -> str:
    if df.empty or "updated_at" not in df.columns:
        return ui.MISSING_TEXT
    stamps = pd.to_datetime(df["updated_at"], errors="coerce", utc=True).dropna()
    return ui.MISSING_TEXT if stamps.empty else stamps.max().strftime("%Y-%m-%d %H:%M UTC")


def year_span(df: pd.DataFrame) -> str | None:
    years = pd.to_numeric(df.get("effective_year"), errors="coerce").dropna()
    if years.empty:
        return None
    first, last = int(years.min()), int(years.max())
    return str(first) if first == last else f"{first}-{last}"


def latest_in_effect(df: pd.DataFrame) -> pd.Series | None:
    if df.empty:
        return None
    dated = df.assign(_eff=pd.to_datetime(df["effective_date"], errors="coerce"))
    dated = dated.dropna(subset=["_eff"])
    return None if dated.empty else dated.sort_values("_eff").iloc[-1]


# ---------------------------------------------------------------------------
# Filter state (session_state <-> RegulationFilters)
# ---------------------------------------------------------------------------


def filters_from_state() -> RegulationFilters:
    facets = {facet: tuple(st.session_state.get(facet_key(facet)) or ()) for facet in FACETS}
    return RegulationFilters(
        facets={k: v for k, v in facets.items() if v},
        regulation_id=st.session_state.get(KEY_PICK) or None,
    )


def write_state(filters: RegulationFilters) -> None:
    """Store the normalized selection before the widgets render."""
    for facet in FACETS:
        st.session_state[facet_key(facet)] = list(filters.selected(facet))
    st.session_state[KEY_PICK] = filters.regulation_id


def reset_filters() -> None:
    for key in [facet_key(f) for f in FACETS] + [KEY_PICK]:
        st.session_state.pop(key, None)


# ---------------------------------------------------------------------------
# Timeline chart
# ---------------------------------------------------------------------------


def padded_date_range(dates: list[pd.Timestamp]) -> list[pd.Timestamp] | None:
    """Pad the x-range so a single date (or a narrow span) still shows a readable axis."""
    if not dates:
        return None
    low, high = min(dates), max(dates)
    pad = max((high - low) * 0.05, pd.Timedelta(days=365))
    return [low - pad, high + pad]


def timeline_height(rows: int) -> int:
    """Compact height for 1 row, fixed base height for 2-6 rows, scaled beyond 6."""
    if rows <= 1:
        return 260
    return TIMELINE_BASE_HEIGHT if rows <= 6 else 48 * rows + 72


def timeline_provenance(updated_at: str) -> str:
    """Two-line provenance string so Plotly never clips it horizontally."""
    return (
        f"Source: ODC (curated) | Table: {TABLE_NAME}\n"
        f"Period: promulgation dates | Updated: {updated_at}"
    )


def build_timeline_figure(df: pd.DataFrame, updated_at: str) -> tuple[go.Figure, int]:
    """Return a promulgation → effective dumbbell timeline and the count of undated rows."""
    fig = go.Figure()
    undated = 0
    labels: list[str] = []
    all_dates: list[pd.Timestamp] = []
    shown_legend: set[str] = set()
    for _, row in df.iterrows():
        promulgated = pd.to_datetime(row.get("promulgated_date"), errors="coerce")
        effective = pd.to_datetime(row.get("effective_date"), errors="coerce")
        if pd.isna(promulgated) and pd.isna(effective):
            undated += 1
            continue
        label = display_name(row)
        labels.append(label)
        all_dates.extend(d for d in (promulgated, effective) if not pd.isna(d))
        hover = (
            f"<b>{format_text(row.get('title'))}</b><br>"
            f"{format_text(row.get('regulation_type'))} | {format_text(row.get('document_ref'))}"
            f"<br>Promulgated: {format_date(promulgated)}"
            f"<br>Effective: {format_date(effective)}<extra></extra>"
        )
        if not pd.isna(promulgated) and not pd.isna(effective):
            fig.add_trace(
                go.Scatter(
                    x=[promulgated, effective],
                    y=[label, label],
                    mode="lines",
                    line={"color": ui.COLORS["border_strong"], "width": 3},
                    hoverinfo="skip",
                    showlegend=False,
                )
            )
        # Promulgation is a hollow ring so a same-day effective marker stays visible inside it.
        for value, name, marker, color in (
            (
                promulgated,
                "Promulgated",
                {"symbol": "circle-open", "size": 18, "line": {"width": 2.5}},
                ui.COLORS["primary"],
            ),
            (effective, "Effective", {"symbol": "diamond", "size": 11}, ui.COLORS["secondary"]),
        ):
            if pd.isna(value):
                continue
            fig.add_trace(
                go.Scatter(
                    x=[value],
                    y=[label],
                    mode="markers",
                    name=name,
                    legendgroup=name,
                    showlegend=name not in shown_legend,
                    marker={"color": color, **marker},
                    hovertemplate=hover,
                )
            )
            shown_legend.add(name)

    fig.update_yaxes(
        type="category",
        categoryorder="array",
        categoryarray=list(reversed(labels)),
        showgrid=True,
    )
    fig.update_xaxes(type="date", range=padded_date_range(all_dates))
    ui.apply_cerbi_chart_theme(
        fig,
        title="Regulatory Timeline",
        subtitle="Promulgation and effective dates (reference timeline)",
        x_title="Date",
        height=timeline_height(len(labels)),
        provenance=timeline_provenance(updated_at),
    )
    return fig, undated


def topic_counts(df: pd.DataFrame) -> pd.Series:
    """Return matching regulation counts per recorded category tag, sorted ascending."""
    topics = df["category"].map(format_text)
    return topics[topics != ui.MISSING_TEXT].value_counts().sort_values()


def build_topic_figure(df: pd.DataFrame) -> go.Figure:
    """Horizontal bar chart: matching regulations per category tag."""
    counts = topic_counts(df)
    fig = go.Figure(
        go.Bar(
            x=counts.values,
            y=counts.index,
            orientation="h",
            marker_color=ui.COLORS["primary"],
            text=counts.values,
            textposition="outside",
            hovertemplate="%{y}: %{x} regulation(s)<extra></extra>",
            width=0.55,
        )
    )
    ui.apply_cerbi_chart_theme(
        fig,
        title="Regulations by topic",
        subtitle="Category tags in the current selection",
        height=max(200, 44 * len(counts) + 96),
    )
    fig.update_layout(margin={"l": 8, "r": 28, "t": 68, "b": 8}, showlegend=False)
    fig.update_xaxes(
        visible=False, range=[0, max(int(counts.max()) if len(counts) else 1, 1) * 1.25]
    )
    fig.update_yaxes(showgrid=False)
    return fig


# ---------------------------------------------------------------------------
# Bento sections
# ---------------------------------------------------------------------------


def render_facet(df: pd.DataFrame, filters: RegulationFilters, facet: str) -> bool:
    """Render full-width wrapping pill filters for `facet`. Returns False when empty."""
    options = facet_options(df, filters, facet)
    if not options:
        return False
    counts = dict(options)
    st.pills(
        FACETS[facet],
        options=[value for value, _ in options],
        format_func=lambda value: f"{value} ({counts.get(value, 0)})",
        selection_mode="multi",
        key=facet_key(facet),
        help=FACET_HELP[facet],
        wrap=True,
    )
    return True


def render_header() -> None:
    """Clean page title rendered directly on the canvas with zero border clipping."""
    ui.render_topbar_title(
        "Regulation Explorer",
        "Key Cambodian commercial and investment laws",
        badge="Official (ODC)",
    )


def render_kpi_overview(result: pd.DataFrame, total: int) -> None:
    """Full-width segmented KPI strip (Path dashboard reference, no mid-year wrapping)."""
    types = result["regulation_type"].map(format_text)
    type_count = int(types[types != ui.MISSING_TEXT].nunique())
    topics = result["category"].map(format_text)
    points = sum(len(highlight_items(v)) for v in result["compliance_highlights"])
    span_caption = f"{type_count} type(s)" if type_count else "effective span"
    ui.render_kpi_strip(
        [
            ("Matching regulations", f"{len(result)} of {total}", "in current selection"),
            ("Topics covered", int(topics[topics != ui.MISSING_TEXT].nunique()), "category tags"),
            ("Effective years", year_span(result), span_caption),
            ("Compliance points", points, "key obligations"),
        ]
    )


def render_filter_card(df: pd.DataFrame, filters: RegulationFilters) -> None:
    with ui.bento_card("filters"):
        search_col, reset_col = st.columns([10, 2], vertical_alignment="bottom")
        with search_col:
            # Always searches every regulation; picking one clears tags that conflict.
            choices = dict(regulation_options(df, RegulationFilters()))
            st.selectbox(
                "Find a regulation",
                options=list(choices),
                format_func=lambda rid: choices.get(rid, rid),
                index=None,
                key=KEY_PICK,
                placeholder="Search by name, e.g. commerce, tax, investment...",
            )
        with reset_col:
            st.button(
                "Reset",
                on_click=reset_filters,
                disabled=not filters.is_active,
                width="stretch",
                help="Clear the search and all tags",
            )
        available = [facet for facet in FACETS if facet_options(df, filters, facet)]
        missing = [FACETS[facet] for facet in FACETS if facet not in available]
        # Give each facet its own full-width row so pills wrap cleanly and never clip.
        for facet in available:
            render_facet(df, filters, facet)
        if missing:
            st.caption(f"No tags recorded for: {', '.join(missing)}.")


def render_overview_row(result: pd.DataFrame) -> None:
    topic_col, spotlight_col = st.columns([5, 7])
    latest = latest_in_effect(result)
    counts = topic_counts(result)
    with topic_col, ui.bento_card("topics", height="stretch"):
        if len(counts) >= 2:
            st.plotly_chart(
                build_topic_figure(result),
                width="stretch",
                config={**ui.PLOTLY_CONFIG, "displayModeBar": False},
                key="reg_topics",
            )
        else:
            ui.render_card_header("Regulations by topic", "Category tags in the current selection")
            if len(counts) == 1:
                st.markdown(f"**{counts.index[0]}** ({int(counts.iloc[0])} regulation(s))")
            else:
                st.caption("No category tags recorded for the current selection.")

    with spotlight_col, ui.bento_card("spotlight", height="stretch"):
        if latest is None:
            ui.render_card_header("Latest regulation in effect")
            st.caption("No effective dates recorded for the current selection.")
            return
        meta_parts = [
            part
            for part in (
                format_text(latest.get("regulation_type")),
                format_text(latest.get("document_ref")),
            )
            if part != ui.MISSING_TEXT
        ]
        category = format_text(latest.get("category"))
        ui.render_card_header(
            "Latest regulation in effect",
            " | ".join(meta_parts),
            tag=category if category != ui.MISSING_TEXT else None,
            tone="neutral",
        )
        st.markdown(f"### {ui.escape_markdown(format_text(latest.get('title')))}")
        st.caption(
            f"Promulgated: {format_date(latest.get('promulgated_date'))} | "
            f"Effective: {format_date(latest.get('effective_date'))}"
        )
        summary = format_text(latest.get("summary"))
        if summary != ui.MISSING_TEXT:
            st.markdown(ui.escape_markdown(summary))
        items = highlight_items(latest.get("compliance_highlights"))[:2]
        if items:
            st.markdown("\n".join(f"- {ui.escape_markdown(item)}" for item in items))
        url = latest.get("source_url")
        if is_web_url(url):
            st.link_button("View on ODC", str(url).strip(), type="secondary")


def render_detail_card(row: pd.Series) -> None:
    with ui.bento_card(f"reg-{format_text(row.get('regulation_id'))}", height="stretch"):
        badges: list[str] = []
        reg_type = format_text(row.get("regulation_type"))
        if reg_type != ui.MISSING_TEXT:
            badges.append(ui.status_badge_html(reg_type, "info", show_icon=False))
        category = format_text(row.get("category"))
        if category != ui.MISSING_TEXT:
            badges.append(ui.status_badge_html(category, "neutral", show_icon=False))
        flag = format_text(row.get("status_flag")).upper()
        if flag not in {ui.MISSING_TEXT.upper(), "FINAL"}:
            badges.append(ui.status_badge_html(flag, ui.STATUS_FLAG_TONES.get(flag, "neutral")))
        if badges:
            st.markdown(" ".join(badges), unsafe_allow_html=True)
        st.markdown(f"### {ui.escape_markdown(format_text(row.get('title')))}")

        fields = [
            ("Promulgated", format_date(row.get("promulgated_date"))),
            ("Effective", format_date(row.get("effective_date"))),
            ("Document ref.", format_text(row.get("document_ref"))),
            ("Implemented by", format_text(row.get("implementing_body"))),
        ]
        present = [(label, value) for label, value in fields if value != ui.MISSING_TEXT]
        if present:
            meta_cols = st.columns(min(len(present), 2))
            for idx, (label, value) in enumerate(present):
                with meta_cols[idx % len(meta_cols)]:
                    st.caption(f"{label}: **{value}**")

        summary = format_text(row.get("summary"))
        if summary != ui.MISSING_TEXT:
            st.markdown(ui.escape_markdown(summary))

        items = highlight_items(row.get("compliance_highlights"))
        if items:
            st.markdown(
                "**Key compliance highlights**\n"
                + "\n".join(f"- {ui.escape_markdown(item)}" for item in items)
            )

        url = row.get("source_url")
        if is_web_url(url):
            st.link_button(
                "View source on ODC",
                str(url).strip(),
                help="Opens the Open Development Cambodia record in a new tab.",
            )
        else:
            ui.render_status_badge("Source link unavailable", "warning")


# ---------------------------------------------------------------------------
# Page
# ---------------------------------------------------------------------------


def main() -> None:
    st.set_page_config(page_title="Regulation Explorer | CERBI", layout="wide")
    ui.inject_bento_styles()
    ui.render_sidebar_shell(active="Regulation Explorer")

    try:
        df = load_regulations()
    except Exception:
        render_header()
        st.error(
            "Regulation data is unavailable right now. Check that ClickHouse is running "
            "and `dim_regulation` has been seeded, then reload the page."
        )
        return
    if df.empty:
        render_header()
        ui.render_empty_state(
            "No regulations have been loaded yet. Run `python -m cerbi.db.seed` and reload."
        )
        return

    df = with_period(df)
    filters = normalize_filters(df, filters_from_state())
    write_state(filters)
    result = apply_filters(df, filters)

    render_header()
    render_kpi_overview(result, len(df))
    render_filter_card(df, filters)

    updated_at = latest_update(df)
    rows = [row for _, row in result.iterrows()]

    if len(rows) == 1:
        st.caption(f"Showing 1 of {len(df)} regulations. Clear search or tags above to view all.")
        render_detail_card(rows[0])
        with ui.bento_card("timeline"):
            fig, undated = build_timeline_figure(result, updated_at)
            st.plotly_chart(fig, width="stretch", config=ui.PLOTLY_CONFIG, key="reg_timeline")
            if undated:
                st.caption(f"{undated} matching regulation(s) have no recorded dates.")
            st.caption(CONTEXT_NOTE)
    else:
        render_overview_row(result)
        with ui.bento_card("timeline"):
            fig, undated = build_timeline_figure(result, updated_at)
            st.plotly_chart(fig, width="stretch", config=ui.PLOTLY_CONFIG, key="reg_timeline")
            if undated:
                st.caption(f"{undated} matching regulation(s) have no recorded dates.")
            st.caption(CONTEXT_NOTE)
        st.markdown(f"#### Regulations ({len(result)})")
        for start in range(0, len(rows), 2):
            pair = rows[start : start + 2]
            cols = st.columns(2) if len(pair) == 2 else st.columns(1)
            for column, row in zip(cols, pair, strict=False):
                with column:
                    render_detail_card(row)

    ui.render_provenance_footer(
        SOURCE_LABEL, TABLE_NAME, year_span(result) or ui.MISSING_VALUE, updated_at
    )


main()
