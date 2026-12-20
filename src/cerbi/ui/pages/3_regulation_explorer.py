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
    """Format a date-like value as `YYYY-MM-DD`; missing values become `—`."""
    if _is_missing(value):
        return "—"
    if isinstance(value, dt.datetime):
        return value.date().isoformat()
    if isinstance(value, dt.date):
        return value.isoformat()
    parsed = pd.to_datetime(value, errors="coerce")
    return "—" if pd.isna(parsed) else parsed.date().isoformat()


def format_text(value: Any) -> str:
    return "—" if _is_missing(value) or not str(value).strip() else str(value).strip()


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
    return short if short != "—" else format_text(row.get("title"))


def latest_update(df: pd.DataFrame) -> str:
    if df.empty or "updated_at" not in df.columns:
        return "—"
    stamps = pd.to_datetime(df["updated_at"], errors="coerce", utc=True).dropna()
    return "—" if stamps.empty else stamps.max().strftime("%Y-%m-%d %H:%M UTC")


def year_span(df: pd.DataFrame) -> str | None:
    years = pd.to_numeric(df.get("effective_year"), errors="coerce").dropna()
    if years.empty:
        return None
    first, last = int(years.min()), int(years.max())
    return str(first) if first == last else f"{first}–{last}"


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
    """Fixed height for small result sets so filtering never makes the card jump."""
    return TIMELINE_BASE_HEIGHT if rows <= 6 else 48 * rows + 72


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
            f"{format_text(row.get('regulation_type'))} · {format_text(row.get('document_ref'))}"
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
        provenance=ui.provenance_text(SOURCE_LABEL, TABLE_NAME, "promulgation dates", updated_at),
    )
    return fig, undated


def build_topic_figure(df: pd.DataFrame) -> go.Figure:
    """Small horizontal bar chart: matching regulations per category tag."""
    topics = df["category"].map(format_text)
    counts = topics[topics != "—"].value_counts().sort_values()
    fig = go.Figure(
        go.Bar(
            x=counts.values,
            y=counts.index,
            orientation="h",
            marker_color=ui.COLORS["primary"],
            text=counts.values,
            textposition="outside",
            hovertemplate="%{y}: %{x} regulation(s)<extra></extra>",
            # Same bar thickness whether 1 or 4+ topics are shown.
            width=0.5 * min(max(len(counts), 1), 4) / 4,
        )
    )
    ui.apply_cerbi_chart_theme(
        fig,
        title="Regulations by topic",
        subtitle="Category tags in the current selection",
        height=210,
    )
    fig.update_layout(margin={"l": 8, "r": 24, "t": 64, "b": 8}, showlegend=False)
    fig.update_xaxes(
        visible=False, range=[0, max(int(counts.max()) if len(counts) else 1, 1) * 1.25]
    )
    fig.update_yaxes(showgrid=False)
    return fig


# ---------------------------------------------------------------------------
# Bento sections
# ---------------------------------------------------------------------------


def render_facet(df: pd.DataFrame, filters: RegulationFilters, facet: str) -> None:
    options = facet_options(df, filters, facet)
    if not options:
        st.caption(FACETS[facet])
        st.caption("No tags recorded for the current selection.")
        return
    counts = dict(options)
    st.pills(
        FACETS[facet],
        options=[value for value, _ in options],
        format_func=lambda value: f"{value} · {counts.get(value, 0)}",
        selection_mode="multi",
        key=facet_key(facet),
        help=FACET_HELP[facet],
    )


def render_topbar(df: pd.DataFrame | None) -> None:
    """Stitch-style top bar: page title, regulation search, and portal badges."""
    with st.container(key="topbar"):
        title_col, search_col, badge_col = st.columns([4, 6, 3], vertical_alignment="center")
        with title_col:
            ui.render_topbar_title(
                "Regulation Explorer", "Key Cambodian commercial and investment laws"
            )
        with search_col:
            if df is not None and not df.empty:
                # Always searches every regulation; picking one clears tags that conflict.
                choices = dict(regulation_options(df, RegulationFilters()))
                st.selectbox(
                    "Find a regulation",
                    options=list(choices),
                    format_func=lambda rid: choices.get(rid, rid),
                    index=None,
                    key=KEY_PICK,
                    placeholder="Search regulations, e.g. commerce, tax…",
                    label_visibility="collapsed",
                )
        with badge_col:
            st.markdown(
                ui.status_badge_html("Official · ODC", "info", show_icon=False)
                + " "
                + ui.status_badge_html("Public Portal", "live", show_icon=False),
                unsafe_allow_html=True,
            )


def render_filter_card(df: pd.DataFrame, filters: RegulationFilters) -> None:
    with ui.bento_card("filters"):
        head_col, reset_col = st.columns([10, 2], vertical_alignment="center")
        with head_col:
            ui.render_card_header(
                "Explore regulations",
                "Pick tags to narrow the list. Only options that still have matching "
                "regulations are shown, with their counts.",
            )
        with reset_col:
            st.button(
                "Reset",
                on_click=reset_filters,
                disabled=not filters.is_active,
                width="stretch",
                help="Clear the search and all tags",
            )
        facets = list(FACETS)
        for row in (facets[:2], facets[2:]):
            for column, facet in zip(st.columns([3, 2]), row, strict=True):
                with column:
                    render_facet(df, filters, facet)


def render_summary_row(result: pd.DataFrame, total: int) -> None:
    summary_col, spotlight_col = st.columns([7, 5])
    latest = latest_in_effect(result)
    with summary_col, ui.bento_card("summary", height="stretch"):
        ui.render_card_header(
            "Regulation summary",
            "Curated commercial and investment laws from ODC",
            tag="Official · ODC",
        )
        tiles = st.columns(4)
        types = result["regulation_type"].map(format_text)
        topics = result["category"].map(format_text)
        with tiles[0]:
            ui.render_kpi_tile(
                "Matching", f"{len(result)} of {total}", "regulations", "info", "gavel"
            )
        with tiles[1]:
            ui.render_kpi_tile(
                "Topics", topics[topics != "—"].nunique(), "category tags", "success", "sell"
            )
        with tiles[2]:
            ui.render_kpi_tile(
                "Effective years",
                year_span(result),
                f"{types[types != '—'].nunique()} type(s)",
                "teal",
                "calendar_month",
            )
        with tiles[3]:
            points = sum(len(highlight_items(v)) for v in result["compliance_highlights"])
            ui.render_kpi_tile(
                "Compliance points", points, "key obligations", "warning", "checklist"
            )
        st.plotly_chart(
            build_topic_figure(result),
            width="stretch",
            config={**ui.PLOTLY_CONFIG, "displayModeBar": False},
            key="reg_topics",
        )

    with spotlight_col, ui.bento_card("spotlight", height="stretch"):
        if latest is None:
            ui.render_card_header("Latest regulation in effect")
            st.caption("No effective dates recorded for the current selection.")
            return
        ui.render_card_header(
            "Latest regulation in effect",
            f"{format_text(latest.get('regulation_type'))} · "
            f"{format_text(latest.get('document_ref'))}",
            tag=format_text(latest.get("category")),
            tone="neutral",
        )
        st.markdown(f"**{ui.escape_markdown(format_text(latest.get('title')))}**")
        st.caption(
            f"Promulgated {format_date(latest.get('promulgated_date'))} · "
            f"Effective {format_date(latest.get('effective_date'))}"
        )
        items = highlight_items(latest.get("compliance_highlights"))[:2]
        if items:
            st.markdown("\n".join(f"- {ui.escape_markdown(item)}" for item in items))
        url = latest.get("source_url")
        if is_web_url(url):
            st.link_button("View on ODC ↗", str(url).strip(), type="secondary")


def render_detail_card(row: pd.Series) -> None:
    with ui.bento_card(f"reg-{format_text(row.get('regulation_id'))}", height="stretch"):
        badges = [ui.status_badge_html(format_text(row.get("regulation_type")), "info")]
        if format_text(row.get("category")) != "—":
            badges.append(
                ui.status_badge_html(format_text(row.get("category")), "neutral", show_icon=False)
            )
        flag = format_text(row.get("status_flag")).upper()
        if flag not in {"—", "FINAL"}:
            badges.append(ui.status_badge_html(flag, ui.STATUS_FLAG_TONES.get(flag, "neutral")))
        st.markdown(" ".join(badges), unsafe_allow_html=True)
        st.markdown(f"**{ui.escape_markdown(format_text(row.get('title')))}**")

        left, right = st.columns(2)
        with left:
            st.caption(f"Promulgated · **{format_date(row.get('promulgated_date'))}**")
            st.caption(f"Document ref. · **{format_text(row.get('document_ref'))}**")
        with right:
            st.caption(f"Effective · **{format_date(row.get('effective_date'))}**")
            st.caption(f"Implemented by · **{format_text(row.get('implementing_body'))}**")

        summary = format_text(row.get("summary"))
        if summary != "—":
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
                "View source on ODC ↗",
                str(url).strip(),
                help="Opens the Open Development Cambodia record in a new tab.",
            )
        else:
            ui.render_status_badge("Source link unavailable", "warning")


def build_table(df: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "Short name": df["short_name"].map(format_text),
            "Title": df["title"].map(format_text),
            "Type": df["regulation_type"].map(format_text),
            "Category": df["category"].map(format_text),
            "Promulgated": df["promulgated_date"].map(format_date),
            "Effective": df["effective_date"].map(format_date),
            "Document ref.": df["document_ref"].map(format_text),
            "Source": df["source_url"].where(df["source_url"].map(is_web_url), None),
        }
    )


# ---------------------------------------------------------------------------
# Page
# ---------------------------------------------------------------------------


def main() -> None:
    st.set_page_config(page_title="Regulation Explorer · CERBI", layout="wide")
    ui.inject_bento_styles()
    ui.render_sidebar_shell(active="Regulation Explorer")

    try:
        df = load_regulations()
    except Exception:
        render_topbar(None)
        st.error(
            "Regulation data is unavailable right now. Check that ClickHouse is running "
            "and `dim_regulation` has been seeded, then reload the page."
        )
        return
    if df.empty:
        render_topbar(None)
        ui.render_empty_state(
            "No regulations have been loaded yet. Run `python -m cerbi.db.seed` and reload."
        )
        return

    df = with_period(df)
    filters = normalize_filters(df, filters_from_state())
    write_state(filters)
    result = apply_filters(df, filters)

    render_topbar(df)
    render_filter_card(df, filters)
    render_summary_row(result, len(df))

    updated_at = latest_update(df)
    with ui.bento_card("timeline"):
        fig, undated = build_timeline_figure(result, updated_at)
        st.plotly_chart(fig, width="stretch", config=ui.PLOTLY_CONFIG, key="reg_timeline")
        if undated:
            st.caption(f"{undated} matching regulation(s) have no recorded dates.")
        st.caption(CONTEXT_NOTE)

    st.markdown(f"#### Regulations ({len(result)})")
    rows = [row for _, row in result.iterrows()]
    for start in range(0, len(rows), 2):
        for column, row in zip(st.columns(2), rows[start : start + 2], strict=False):
            with column:
                render_detail_card(row)

    with st.expander("All matching records (table)"):
        st.dataframe(
            build_table(result),
            width="stretch",
            hide_index=True,
            column_config={
                "Source": st.column_config.LinkColumn(
                    "Source", display_text="Open ODC record", help="Open Development Cambodia"
                ),
            },
        )
    ui.render_provenance_footer(SOURCE_LABEL, TABLE_NAME, year_span(result) or "—", updated_at)


main()
