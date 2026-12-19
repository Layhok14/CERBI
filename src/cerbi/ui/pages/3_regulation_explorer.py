"""Regulation Explorer: search and inspect curated Cambodian business regulations.

Reads `analytics.dim_regulation` only through `cerbi.db.queries` (docs/rules.md §1).
Regulatory milestones are shown as historical context, never as causal evidence
(docs/pipeline.md §5, docs/rules.md §6).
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

TABLE_NAME = "analytics.dim_regulation"
SOURCE_LABEL = "Open Development Cambodia (ODC), curated"
CACHE_TTL_SECONDS = 300
CONTEXT_NOTE = (
    "Regulatory milestones are shown for historical context only. Their timing does not "
    "show that a regulation caused any change in business activity."
)
TYPE_HELP = (
    "Law: adopted by the National Assembly and promulgated by Royal Kram. "
    "Sub-Decree: issued by the Royal Government. Prakas: ministerial regulation."
)

KEY_KEYWORD = "reg_keyword"
KEY_TYPES = "reg_types"
KEY_BODIES = "reg_bodies"
KEY_YEARS = "reg_years"


# ---------------------------------------------------------------------------
# Data access (cached wrappers around the query layer)
# ---------------------------------------------------------------------------


@st.cache_data(ttl=CACHE_TTL_SECONDS, show_spinner=False)
def load_filter_options() -> dict[str, Any]:
    return queries.get_regulation_filter_options()


@st.cache_data(ttl=CACHE_TTL_SECONDS, show_spinner=False)
def load_regulations(
    start_year: int,
    end_year: int,
    keyword: str,
    regulation_types: tuple[str, ...],
    issuing_bodies: tuple[str, ...],
) -> pd.DataFrame:
    return queries.get_regulations(
        start_year=start_year,
        end_year=end_year,
        keyword=keyword,
        regulation_types=regulation_types,
        issuing_bodies=issuing_bodies,
    )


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


# ---------------------------------------------------------------------------
# Filter state
# ---------------------------------------------------------------------------


def default_year_range(options: dict[str, Any]) -> tuple[int, int] | None:
    low, high = options.get("min_year"), options.get("max_year")
    if low is None or high is None:
        return None
    return int(low), int(high)


def reset_filters(options: dict[str, Any]) -> None:
    st.session_state[KEY_KEYWORD] = ""
    st.session_state[KEY_TYPES] = []
    st.session_state[KEY_BODIES] = []
    years = default_year_range(options)
    if years is not None and years[0] < years[1]:
        st.session_state[KEY_YEARS] = years


def active_filter_summary(
    keyword: str,
    types: list[str],
    bodies: list[str],
    years: tuple[int, int] | None,
    full_years: tuple[int, int] | None,
) -> list[str]:
    chips: list[str] = []
    if keyword:
        chips.append(f'Keyword: "{keyword}"')
    if types:
        chips.append("Type: " + ", ".join(types))
    if bodies:
        chips.append("Issued by: " + ", ".join(bodies))
    if years is not None and full_years is not None and years != full_years:
        chips.append(f"Effective {years[0]}–{years[1]}")
    return chips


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


def build_timeline_figure(df: pd.DataFrame, updated_at: str) -> tuple[go.Figure, int]:
    """Return a promulgation → effective dumbbell timeline and the count of undated rows."""
    fig = go.Figure()
    undated = 0
    labels: list[str] = []
    all_dates: list[pd.Timestamp] = []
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
        for value, name, marker in (
            (
                promulgated,
                "Promulgated",
                {"symbol": "circle-open", "size": 18, "line": {"width": 2.5}},
            ),
            (effective, "Effective", {"symbol": "diamond", "size": 11}),
        ):
            if pd.isna(value):
                continue
            color = ui.COLORS["primary"] if name == "Promulgated" else ui.COLORS["secondary"]
            fig.add_trace(
                go.Scatter(
                    x=[value],
                    y=[label],
                    mode="markers",
                    name=name,
                    legendgroup=name,
                    showlegend=name not in {t.name for t in fig.data if t.showlegend},
                    marker={"color": color, **marker},
                    hovertemplate=hover,
                )
            )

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
        subtitle="Promulgation and effective dates of matching regulations (reference timeline)",
        x_title="Date",
        height=max(320, 70 * max(len(labels), 1) + 160),
        provenance=ui.provenance_text(SOURCE_LABEL, TABLE_NAME, "promulgation dates", updated_at),
    )
    return fig, undated


# ---------------------------------------------------------------------------
# Detail cards & table
# ---------------------------------------------------------------------------


def render_detail_card(row: pd.Series) -> None:
    with st.container(border=True):
        badges = [ui.status_badge_html(format_text(row.get("regulation_type")), "info")]
        if format_text(row.get("category")) != "—":
            badges.append(
                ui.status_badge_html(format_text(row.get("category")), "neutral", show_icon=False)
            )
        flag = format_text(row.get("status_flag")).upper()
        if flag != "—":
            badges.append(ui.status_badge_html(flag, ui.STATUS_FLAG_TONES.get(flag, "neutral")))
        st.markdown(f"#### {ui.escape_markdown(format_text(row.get('title')))}")
        st.markdown(" ".join(badges), unsafe_allow_html=True)

        facts = (
            ("Promulgated", format_date(row.get("promulgated_date"))),
            ("Effective", format_date(row.get("effective_date"))),
            ("Document ref.", format_text(row.get("document_ref"))),
            ("Issued by", format_text(row.get("issuing_body"))),
            ("Implementing body", format_text(row.get("implementing_body"))),
        )
        for column, (label, value) in zip(st.columns(len(facts)), facts, strict=True):
            with column:
                st.caption(label)
                st.markdown(f"**{ui.escape_markdown(value)}**")

        summary = format_text(row.get("summary"))
        if summary != "—":
            st.markdown(ui.escape_markdown(summary))

        items = highlight_items(row.get("compliance_highlights"))
        if items:
            st.markdown(
                "**Key compliance highlights**\n\n"
                + "\n".join(f"- {ui.escape_markdown(item)}" for item in items)
            )
        else:
            st.caption("No compliance highlights recorded.")

        url = row.get("source_url")
        if is_web_url(url):
            st.link_button(
                "View source on Open Development Cambodia ↗",
                str(url).strip(),
                help="Opens the ODC Laws Record entry in a new tab.",
            )
        else:
            ui.render_status_badge("Source link unavailable", "warning")


def build_table(df: pd.DataFrame) -> pd.DataFrame:
    table = pd.DataFrame(
        {
            "Short name": df["short_name"].map(format_text),
            "Title": df["title"].map(format_text),
            "Type": df["regulation_type"].map(format_text),
            "Issued by": df["issuing_body"].map(format_text),
            "Promulgated": df["promulgated_date"].map(format_date),
            "Effective": df["effective_date"].map(format_date),
            "Document ref.": df["document_ref"].map(format_text),
            "Status": df["status_flag"].map(format_text),
            "Source": df["source_url"].where(df["source_url"].map(is_web_url), None),
        }
    )
    return table


# ---------------------------------------------------------------------------
# Page
# ---------------------------------------------------------------------------


def main() -> None:
    st.set_page_config(page_title="Regulation Explorer · CERBI", layout="wide")
    ui.render_page_header(
        "Regulation Explorer",
        "Search key Cambodian commercial and investment laws and regulations.",
        source_badge="odc",
    )

    try:
        options = load_filter_options()
    except Exception:
        st.error(
            "Regulation data is unavailable right now. Check that ClickHouse is running "
            "and `dim_regulation` has been seeded, then reload the page."
        )
        return

    full_years = default_year_range(options)
    st.session_state.setdefault(KEY_KEYWORD, "")
    # Drop stale selections that are no longer valid options (e.g. after a data reload).
    st.session_state[KEY_TYPES] = [
        t for t in st.session_state.get(KEY_TYPES, []) if t in options["regulation_types"]
    ]
    st.session_state[KEY_BODIES] = [
        b for b in st.session_state.get(KEY_BODIES, []) if b in options["issuing_bodies"]
    ]
    if full_years is not None and full_years[0] < full_years[1]:
        low, high = st.session_state.get(KEY_YEARS, full_years)
        low = min(max(int(low), full_years[0]), full_years[1])
        high = min(max(int(high), full_years[0]), full_years[1])
        st.session_state[KEY_YEARS] = (min(low, high), max(low, high))

    # Filter bar -------------------------------------------------------------
    with st.container(border=True):
        col_kw, col_type, col_body, col_year = st.columns([3, 2, 3, 3])
        with col_kw:
            keyword = st.text_input(
                "Keyword",
                key=KEY_KEYWORD,
                placeholder="Search titles and summaries…",
                help="Case-insensitive match on title, short name, and summary.",
            ).strip()
        with col_type:
            types = st.multiselect(
                "Regulation type",
                options=options["regulation_types"],
                key=KEY_TYPES,
                placeholder="All types",
                help=TYPE_HELP,
            )
        with col_body:
            bodies_available = options["issuing_bodies"]
            bodies = st.multiselect(
                "Issuing body",
                options=bodies_available,
                key=KEY_BODIES,
                placeholder="All issuing bodies",
                disabled=not bodies_available,
                help=(
                    "Institution that issued the instrument, as recorded by ODC."
                    if bodies_available
                    else "No issuing bodies recorded in the curated data yet."
                ),
            )
        with col_year:
            if full_years is not None and full_years[0] < full_years[1]:
                years: tuple[int, int] | None = st.slider(
                    "Effective year",
                    min_value=full_years[0],
                    max_value=full_years[1],
                    key=KEY_YEARS,
                    help="Regulations without an effective date are always shown.",
                )
            else:
                years = full_years
                st.caption("Effective year")
                st.caption(
                    f"Only {full_years[0]} available" if full_years else "No effective years"
                )

        chips = active_filter_summary(keyword, types, bodies, years, full_years)
        caption_col, reset_col = st.columns([5, 1])
        with caption_col:
            st.caption("Active filters: " + " · ".join(chips) if chips else "Showing all records")
        with reset_col:
            st.button(
                "Reset Filters",
                on_click=reset_filters,
                args=(options,),
                width="stretch",
            )

    start_year, end_year = years if years is not None else (0, 65535)
    try:
        with st.spinner("Loading regulations from ClickHouse…"):
            df = load_regulations(
                int(start_year), int(end_year), keyword, tuple(types), tuple(bodies)
            )
    except Exception:
        st.error("Could not load regulations. Please try again in a moment.")
        return

    updated_at = latest_update(df)

    # KPI strip --------------------------------------------------------------
    years_in_view = pd.to_numeric(df.get("effective_year"), errors="coerce").dropna()
    type_counts = df["regulation_type"].map(format_text).value_counts() if not df.empty else None
    latest_row = None
    if not df.empty:
        dated = df.assign(_eff=pd.to_datetime(df["effective_date"], errors="coerce"))
        dated = dated.dropna(subset=["_eff"])
        if not dated.empty:
            latest_row = dated.sort_values("_eff").iloc[-1]

    kpi_cols = st.columns(4)
    with kpi_cols[0]:
        ui.render_kpi_card(
            "Matching regulations",
            len(df),
            unit=f"of {options.get('total', len(df))}",
            period="Curated ODC set",
            source_type="odc",
        )
    with kpi_cols[1]:
        ui.render_kpi_card(
            "Instrument types",
            0 if type_counts is None else len(type_counts),
            period=(
                "—"
                if type_counts is None
                else ", ".join(f"{name}: {count}" for name, count in type_counts.items())
            ),
            source_type="odc",
        )
    with kpi_cols[2]:
        span = None
        if not years_in_view.empty:
            first, last = int(years_in_view.min()), int(years_in_view.max())
            span = str(first) if first == last else f"{first}–{last}"
        ui.render_kpi_card(
            "Effective years",
            span,
            period="Earliest to latest in view",
            source_type="odc",
            status_flag="FINAL" if span else "MISSING",
        )
    with kpi_cols[3]:
        ui.render_kpi_card(
            "Most recent in effect",
            None if latest_row is None else display_name(latest_row),
            period=("—" if latest_row is None else f"Effective {format_date(latest_row['_eff'])}"),
            source_type="odc",
            status_flag="FINAL" if latest_row is not None else "MISSING",
        )

    st.write("")

    if df.empty:
        ui.render_empty_state(
            "No regulations match the selected keyword, type, issuing body, and year range.",
            on_reset=lambda: reset_filters(options),
        )
        st.caption(CONTEXT_NOTE)
        return

    # Timeline ---------------------------------------------------------------
    fig, undated = build_timeline_figure(df, updated_at)
    with st.container(border=True):
        st.plotly_chart(fig, width="stretch", config=ui.PLOTLY_CONFIG)
        if undated:
            st.caption(f"{undated} matching regulation(s) have no recorded dates.")
        st.caption(CONTEXT_NOTE)

    # Detail cards -----------------------------------------------------------
    st.subheader("Regulation details")
    for _, row in df.iterrows():
        render_detail_card(row)

    # Table & provenance -----------------------------------------------------
    st.subheader("All matching records")
    st.dataframe(
        build_table(df),
        width="stretch",
        hide_index=True,
        column_config={
            "Source": st.column_config.LinkColumn(
                "Source", display_text="Open ODC record", help="Open Development Cambodia record"
            ),
            "Status": st.column_config.TextColumn("Status", help="SDMX status flag"),
        },
    )
    ui.render_provenance_footer(
        SOURCE_LABEL,
        TABLE_NAME,
        (
            f"{int(years_in_view.min())}–{int(years_in_view.max())}"
            if not years_in_view.empty
            else "—"
        ),
        updated_at,
    )


main()
