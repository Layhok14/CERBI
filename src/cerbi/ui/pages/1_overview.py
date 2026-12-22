"""Main landing dashboard: national registration activity, enterprise distribution, and FDI."""

from __future__ import annotations

from typing import Any

import pandas as pd
import plotly.express as px
import streamlit as st

from cerbi.db import queries
from cerbi.ui import components as ui

PAGE_TITLE = "CERBI Overview"
SOURCE_BATCH = "Source: DataEF official batch loads (ClickHouse analytics)."
SOURCE_CDC = "Source: Live client CDC events (PostgreSQL WAL -> Debezium -> Kafka -> ClickHouse)."


def _latest_year(df: pd.DataFrame | None) -> int | None:
    if not isinstance(df, pd.DataFrame) or df.empty or "year" not in df.columns:
        return None
    years = pd.to_numeric(df["year"], errors="coerce").dropna()
    if years.empty:
        return None
    return int(years.max())


def _render_kpis(
    kpis: dict[str, Any] | None,
    kpis_error: str | None,
    *,
    stock_year: int | None,
    registration_year: int | None,
    fdi_year: int | None,
    last_updated: str | None,
) -> None:
    st.subheader("National snapshot")
    if kpis_error:
        st.info(kpis_error)
        return
    if ui.is_empty(kpis):
        st.info("No KPI data available yet. Load official datasets to populate this overview.")
        return

    assert isinstance(kpis, dict)
    reg_year = registration_year or kpis.get("latest_registration_year")
    reg_period = f"Period: {reg_year}" if reg_year else "Period: latest available year"
    stock_period = f"Period: {stock_year}" if stock_year else "Period: latest available year"
    fdi_period = f"Period: {fdi_year}" if fdi_year else "Period: latest available period"

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Total registered enterprises", ui.fmt_int(kpis.get("latest_total_enterprises")))
    c1.caption(f"Unit: enterprises (stock). {stock_period}.")
    c1.caption(f"Provinces covered: {ui.fmt_int(kpis.get('covered_provinces'))}")

    c2.metric("New business registrations", ui.fmt_int(kpis.get("latest_new_registrations")))
    c2.caption(f"Unit: registrations (flow). {reg_period}.")

    c3.metric("Approved FDI projects", ui.fmt_int(kpis.get("approved_fdi_projects")))
    c3.caption(f"Unit: projects. {fdi_period}.")

    c4.metric("Total approved FDI value", ui.fmt_usd_millions(kpis.get("total_fdi_usd_millions")))
    c4.caption(f"Unit: USD millions. {fdi_period}.")

    ui.provenance_caption(
        SOURCE_BATCH,
        f"Last updated: {last_updated}." if last_updated else None,
    )


def _render_registration_trend(df: pd.DataFrame | None, err: str | None) -> None:
    st.subheader("Registration trend")
    if err:
        st.info(err)
        return
    if ui.is_empty(df):
        st.info(
            "No business registration records found. "
            "Run the batch ETL to load DataEF registration data."
        )
        return

    assert isinstance(df, pd.DataFrame)
    plot_df = df.copy()
    plot_df["year"] = pd.to_numeric(plot_df["year"], errors="coerce")
    plot_df["new_registrations"] = pd.to_numeric(plot_df["new_registrations"], errors="coerce")
    plot_df = plot_df.dropna(subset=["year", "new_registrations"]).sort_values("year")
    if plot_df.empty:
        st.info("Registration records are present but missing plottable year/value fields.")
        return

    updated = ui.last_updated_text(plot_df)
    fig = px.line(
        plot_df,
        x="year",
        y="new_registrations",
        markers=True,
        labels={"year": "Reporting year", "new_registrations": "New registrations (count)"},
        title="New business registrations by year",
    )
    fig.update_layout(margin=dict(l=10, r=10, t=50, b=10), height=360)
    fig.update_xaxes(dtick=1)
    st.plotly_chart(fig, use_container_width=True, config=ui.PLOTLY_CONFIG)
    ui.provenance_caption(
        "Flow metric (new registrations). Unit: registrations. Period: annual.",
        SOURCE_BATCH,
        f"Last updated: {updated}." if updated else None,
    )


def _render_province_comparison(df: pd.DataFrame | None, err: str | None) -> None:
    st.subheader("Top provinces by enterprise stock")
    if err:
        st.info(err)
        return
    if ui.is_empty(df):
        st.info(
            "No enterprise stock records found. "
            "Run the batch ETL to load province-level enterprise data."
        )
        return

    assert isinstance(df, pd.DataFrame)
    plot_df = df.copy()
    plot_df["total_enterprises"] = pd.to_numeric(plot_df["total_enterprises"], errors="coerce")
    plot_df = plot_df.dropna(subset=["total_enterprises"])
    if plot_df.empty:
        st.info("Enterprise stock records are present but missing plottable values.")
        return

    name_col = "province_name_en" if "province_name_en" in plot_df.columns else "province_code"
    plot_df[name_col] = plot_df[name_col].fillna(plot_df.get("province_code", "Unknown"))
    year_label: int | str = "latest"
    if "year" in plot_df.columns:
        latest_year = pd.to_numeric(plot_df["year"], errors="coerce").max()
        if pd.notna(latest_year):
            plot_df = plot_df[pd.to_numeric(plot_df["year"], errors="coerce") == latest_year]
            year_label = int(latest_year)

    updated = ui.last_updated_text(plot_df)
    plot_df = plot_df.sort_values("total_enterprises", ascending=False).head(10)
    plot_df = plot_df.sort_values("total_enterprises", ascending=True)

    fig = px.bar(
        plot_df,
        x="total_enterprises",
        y=name_col,
        orientation="h",
        labels={name_col: "Province", "total_enterprises": "Total enterprises (count)"},
        title=f"Top 10 provinces by registered enterprises ({year_label})",
    )
    fig.update_layout(margin=dict(l=10, r=10, t=50, b=10), height=420)
    st.plotly_chart(fig, use_container_width=True, config=ui.PLOTLY_CONFIG)
    ui.provenance_caption(
        f"Stock metric (registered enterprises). Unit: enterprises. Period: {year_label}.",
        "Not comparable to registration flow on the same axis.",
        SOURCE_BATCH,
        f"Last updated: {updated}." if updated else None,
    )


def _render_cdc_ticker(df: pd.DataFrame | None, err: str | None) -> None:
    st.subheader("Recent activity (live CDC feed)")
    if err:
        st.info(err)
        return
    if ui.is_empty(df):
        st.info(
            "No CDC events recorded yet. "
            "Client submissions and explorer events will appear here once streamed."
        )
        return

    assert isinstance(df, pd.DataFrame)
    display_cols = [
        c
        for c in ["event_ts", "table_name", "op", "province_code", "event_id"]
        if c in df.columns
    ]
    ticker_df = df.loc[:, display_cols].copy() if display_cols else df.copy()
    if "event_ts" in ticker_df.columns:
        ticker_df["event_ts"] = pd.to_datetime(ticker_df["event_ts"], errors="coerce")
    st.dataframe(ticker_df, use_container_width=True, hide_index=True, height=260)
    latest_event = None
    if "event_ts" in ticker_df.columns:
        ts = pd.to_datetime(ticker_df["event_ts"], errors="coerce", utc=True).dropna()
        if not ts.empty:
            latest_event = ts.max().strftime("%Y-%m-%d %H:%M:%S UTC")
    ui.provenance_caption(
        "Deduplicated latest records from `analytics.cdc_events`.",
        SOURCE_CDC,
        f"Latest event: {latest_event}." if latest_event else None,
    )


def main() -> None:
    """Render the main landing overview dashboard."""
    st.set_page_config(page_title=PAGE_TITLE, page_icon=":bar_chart:", layout="wide")
    ui.inject_bento_styles()
    ui.render_sidebar_shell(active="Overview")
    ui.render_topbar_title(
        "Cambodia Business & Regulation Overview",
        "National registration activity, enterprise distribution, and approved FDI context. "
        "Regulatory milestones provide historical context only (no causal claims).",
        badge="Official (DataEF)",
    )

    kpis, kpis_error = ui.safe_call(
        "Overview KPIs are unavailable right now",
        queries.get_overview_kpis,
    )
    registrations_df, reg_error = ui.safe_call(
        "Registration trend data is unavailable right now",
        queries.get_business_registrations,
    )
    stock_df, stock_error = ui.safe_call(
        "Province comparison data is unavailable right now",
        queries.get_enterprise_stock_by_province,
    )
    fdi_df, fdi_error = ui.safe_call(
        "FDI data is unavailable right now",
        queries.get_fdi_projects,
    )
    cdc_df, cdc_error = ui.safe_call(
        "Recent CDC activity is unavailable right now",
        queries.get_cdc_events_feed,
        limit=15,
    )

    stock_year = _latest_year(stock_df if isinstance(stock_df, pd.DataFrame) else None)
    registration_year = _latest_year(
        registrations_df if isinstance(registrations_df, pd.DataFrame) else None
    )
    fdi_year = _latest_year(fdi_df if isinstance(fdi_df, pd.DataFrame) else None)

    last_updated_candidates = [
        ui.last_updated_text(
            registrations_df if isinstance(registrations_df, pd.DataFrame) else None
        ),
        ui.last_updated_text(stock_df if isinstance(stock_df, pd.DataFrame) else None),
        ui.last_updated_text(fdi_df if isinstance(fdi_df, pd.DataFrame) else None),
    ]
    last_updated_candidates = [ts for ts in last_updated_candidates if ts]
    last_updated = max(last_updated_candidates) if last_updated_candidates else None

    _render_kpis(
        kpis if isinstance(kpis, dict) else None,
        kpis_error,
        stock_year=stock_year,
        registration_year=registration_year,
        fdi_year=fdi_year,
        last_updated=last_updated,
    )

    trend_col, geo_col = st.columns((1, 1))
    with trend_col:
        _render_registration_trend(
            registrations_df if isinstance(registrations_df, pd.DataFrame) else None,
            reg_error,
        )
    with geo_col:
        _render_province_comparison(
            stock_df if isinstance(stock_df, pd.DataFrame) else None,
            stock_error,
        )

    _render_cdc_ticker(cdc_df if isinstance(cdc_df, pd.DataFrame) else None, cdc_error)

    if fdi_error and ui.is_empty(kpis):
        # Surface silently used FDI load issue only when it matters; avoid clutter.
        st.caption("Some FDI context could not be loaded.")


if __name__ == "__main__":
    main()
