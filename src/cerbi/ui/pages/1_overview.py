"""Main landing dashboard: national registrations, enterprises, and foreign direct investment."""

from __future__ import annotations

from typing import Any

import pandas as pd
import plotly.express as px
import streamlit as st

from cerbi.db import queries
from cerbi.ui import components as ui

PAGE_TITLE = "CERBI Overview"


def _latest_year(df: pd.DataFrame | None) -> int | None:
    if not isinstance(df, pd.DataFrame) or df.empty or "year" not in df.columns:
        return None
    years = pd.to_numeric(df["year"], errors="coerce").dropna()
    if years.empty:
        return None
    return int(years.max())


def _fdi_period_label(df: pd.DataFrame | None) -> str | None:
    if not isinstance(df, pd.DataFrame) or df.empty or "period_key" not in df.columns:
        return None
    keys = sorted({str(v).strip() for v in df["period_key"].dropna() if str(v).strip()})
    if not keys:
        return None
    key = keys[-1]
    if "-Q" in key:
        year, quarter = key.split("-Q", 1)
        return f"Q{quarter} {year}"
    return key


def _render_kpis(
    kpis: dict[str, Any] | None,
    kpis_error: str | None,
    *,
    stock_year: int | None,
    registration_year: int | None,
    fdi_year: int | None,
    fdi_period: str | None,
    last_updated: str | None,
) -> None:
    st.subheader("National snapshot")
    if kpis_error:
        st.info(kpis_error)
        return
    if ui.is_empty(kpis):
        st.info("Official figures will appear here once loaded.")
        return

    assert isinstance(kpis, dict)
    registration_caption = str(kpis.get("latest_registration_year") or registration_year or "")
    fdi_caption = fdi_period or (str(fdi_year) if fdi_year else "")
    if fdi_caption:
        fdi_caption += ", US$ millions"

    ui.render_kpi_strip(
        [
            (
                "Total registered enterprises",
                ui.fmt_int(kpis.get("latest_total_enterprises")),
                f"{stock_year} snapshot" if stock_year else "",
            ),
            (
                "New business registrations",
                ui.fmt_int(kpis.get("latest_new_registrations")),
                registration_caption,
            ),
            (
                "Approved foreign direct investment (FDI)",
                ui.fmt_usd_millions(kpis.get("total_fdi_usd_millions")),
                fdi_caption,
            ),
        ]
    )


def _render_registration_trend(df: pd.DataFrame | None, err: str | None) -> None:
    st.subheader("Registration trend")
    if err:
        st.info(err)
        return
    if ui.is_empty(df):
        st.info(
            "No business registration records found. Official data will appear here once loaded."
        )
        return

    assert isinstance(df, pd.DataFrame)
    plot_df = df.copy()
    plot_df["year"] = pd.to_numeric(plot_df["year"], errors="coerce")
    plot_df["new_registrations"] = pd.to_numeric(plot_df["new_registrations"], errors="coerce")
    plot_df = plot_df.dropna(subset=["year", "new_registrations"]).sort_values("year")
    if plot_df.empty:
        st.info("Registration figures are temporarily unavailable.")
        return

    years = sorted(plot_df["year"].dropna().astype(int).unique().tolist())
    period_label = f"{years[0]}-{years[-1]}" if len(years) > 1 else str(years[0])
    fig = px.line(
        plot_df,
        x="year",
        y="new_registrations",
        markers=True,
        color_discrete_sequence=[ui.CHART_PALETTE[0]],
        labels={"year": "Reporting year", "new_registrations": "New registrations (count)"},
    )
    fig.update_traces(
        line_width=2.5,
        marker_size=7,
        hovertemplate="Year %{x}: %{y:,.0f} registrations<extra></extra>",
    )
    fig.update_xaxes(dtick=1)
    fig.update_yaxes(rangemode="tozero")
    ui.apply_cerbi_chart_theme(
        fig,
        title=f"New business registrations by year ({period_label})",
        subtitle="Shows newly registered businesses each year; higher points mean more entries.",
        x_title="Reporting year",
        y_title="New registrations (count)",
        height=420,
    )
    ui.render_plotly_chart(fig, key="overview_registrations_line")


def _render_province_comparison(df: pd.DataFrame | None, err: str | None) -> None:
    st.subheader("Top provinces by enterprise stock")
    if err:
        st.info(err)
        return
    if ui.is_empty(df):
        st.info("No enterprise stock records found. Official data will appear here once loaded.")
        return

    assert isinstance(df, pd.DataFrame)
    plot_df = df.copy()
    plot_df["total_enterprises"] = pd.to_numeric(plot_df["total_enterprises"], errors="coerce")
    plot_df = plot_df.dropna(subset=["total_enterprises"])
    if plot_df.empty:
        st.info("Enterprise stock figures are temporarily unavailable.")
        return

    name_col = "province_name_en" if "province_name_en" in plot_df.columns else "province_code"
    plot_df[name_col] = plot_df[name_col].fillna(plot_df.get("province_code", "Unknown"))
    year_label: int | str = "latest"
    if "year" in plot_df.columns:
        latest_year = pd.to_numeric(plot_df["year"], errors="coerce").max()
        if pd.notna(latest_year):
            plot_df = plot_df[pd.to_numeric(plot_df["year"], errors="coerce") == latest_year]
            year_label = int(latest_year)

    plot_df = plot_df.sort_values("total_enterprises", ascending=False).head(10)
    plot_df = plot_df.sort_values("total_enterprises", ascending=True)

    max_val = float(plot_df["total_enterprises"].max()) if not plot_df.empty else 0.0
    fig = px.bar(
        plot_df,
        x="total_enterprises",
        y=name_col,
        orientation="h",
        color_discrete_sequence=[ui.CHART_PALETTE[0]],
        labels={name_col: "Province", "total_enterprises": "Total enterprises (count)"},
    )
    fig.update_traces(
        texttemplate="%{x:,.0f}",
        textposition="outside",
        cliponaxis=False,
        hovertemplate="%{y}: %{x:,.0f} enterprises<extra></extra>",
    )
    fig.update_xaxes(
        rangemode="tozero",
        range=[0, max_val * 1.18] if max_val > 0 else None,
    )
    ui.apply_cerbi_chart_theme(
        fig,
        title=f"Top 10 provinces by registered enterprises ({year_label})",
        subtitle="Ranks provinces by total registered enterprises in the latest available year.",
        x_title="Total enterprises (count)",
        y_title="Province",
        height=420,
    )
    ui.render_plotly_chart(fig, key="overview_province_bar")


def main() -> None:
    """Render the main landing overview dashboard."""
    ui.configure_page(PAGE_TITLE, page_icon=":bar_chart:", layout="wide")
    ui.inject_bento_styles()
    ui.render_sidebar_shell(active="Overview")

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
        "Foreign direct investment data is unavailable right now",
        queries.get_fdi_projects,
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

    ui.render_topbar_title(
        "Cambodia Business & Regulation Overview",
        subtitle=f"Official data, updated {last_updated} UTC" if last_updated else "",
    )

    _render_kpis(
        kpis if isinstance(kpis, dict) else None,
        kpis_error,
        stock_year=stock_year,
        registration_year=registration_year,
        fdi_year=fdi_year,
        fdi_period=_fdi_period_label(fdi_df if isinstance(fdi_df, pd.DataFrame) else None),
        last_updated=last_updated,
    )

    _render_registration_trend(
        registrations_df if isinstance(registrations_df, pd.DataFrame) else None,
        reg_error,
    )
    _render_province_comparison(
        stock_df if isinstance(stock_df, pd.DataFrame) else None,
        stock_error,
    )

    if fdi_error and ui.is_empty(kpis):
        # Surface silently used FDI load issue only when it matters; avoid clutter.
        st.caption("Some foreign direct investment context could not be loaded.")


if __name__ == "__main__":
    main()
