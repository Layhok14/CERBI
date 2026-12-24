"""Business & Sector Explorer: provincial counts, NSSF sectors, and foreign investment."""

from __future__ import annotations

from typing import Any

import pandas as pd
import plotly.express as px
import streamlit as st

from cerbi.db import queries
from cerbi.ui import components as ui

PAGE_TITLE = "CERBI Business Explorer"


_safe_call = ui.safe_call
_is_empty = ui.is_empty


def _as_int_series(series: pd.Series) -> pd.Series:
    return pd.to_numeric(series, errors="coerce")


def _option_label(code: str, name: Any) -> str:
    name_text = "" if name is None or (isinstance(name, float) and pd.isna(name)) else str(name)
    name_text = name_text.strip()
    if name_text and name_text.lower() != "nan" and name_text != code:
        return f"{code} - {name_text}"
    return code


def _coverage_label(years: set[int], period_keys: set[str] | None = None) -> str:
    """Format the reporting periods covered by one official dataset."""
    if period_keys:
        labels: list[str] = []
        for key in sorted(period_keys):
            if "-Q" in key:
                year, quarter = key.split("-Q", 1)
                labels.append(f"Q{quarter} {year}")
            else:
                labels.append(key)
        return ", ".join(labels)
    if len(years) == 1:
        return str(next(iter(years)))
    if years:
        return f"{min(years)}-{max(years)}"
    return ""


def _sector_option_label(code: str, name: Any, taxonomy: str, coverage: str) -> str:
    name_text = "" if name is None or (isinstance(name, float) and pd.isna(name)) else str(name)
    name_text = name_text.strip()
    if not name_text or name_text.lower() == "nan" or name_text == code:
        name_text = code
    source = (
        "National Social Security Fund"
        if taxonomy.upper() == "NSSF"
        else "Foreign Direct Investment"
    )
    return f"{name_text} - {source} ({coverage})" if coverage else f"{name_text} - {source}"


def _no_match_message(label: str, years: set[int], year: int | None) -> str:
    if year is not None and years and year not in years:
        return (
            f"No {label} figures for {year}. "
            f"Official data is published for {_coverage_label(years)} only. "
            "Choose All years to see this chart."
        )
    return f"No {label} records match the selected filters."


def _load_filter_bounds() -> dict[str, Any]:
    """Load filter options and per-dataset coverage from conformed fact data."""
    province_df, _ = ui.safe_call(
        "Province filter options are unavailable right now",
        queries.get_enterprise_stock_by_province,
    )
    sector_df, _ = ui.safe_call(
        "Sector filter options are unavailable right now",
        queries.get_sector_enterprises,
    )
    fdi_df, _ = ui.safe_call(
        "Foreign direct investment filter options are unavailable right now",
        queries.get_fdi_projects,
    )

    years: set[int] = set()
    province_years: set[int] = set()
    sector_years: set[int] = set()
    fdi_years: set[int] = set()
    fdi_period_keys: set[str] = set()
    provinces: dict[str, str] = {}
    sector_names: dict[str, tuple[str, str]] = {}

    if isinstance(province_df, pd.DataFrame) and not province_df.empty:
        if "year" in province_df.columns:
            for year in _as_int_series(province_df["year"]).dropna().astype(int).tolist():
                years.add(year)
                province_years.add(year)
        if "province_code" in province_df.columns:
            prov_cols = ["province_code", "province_name_en"]
            for _, row in province_df[prov_cols].drop_duplicates().iterrows():
                code = str(row.get("province_code") or "").strip()
                if code:
                    provinces[code] = _option_label(code, row.get("province_name_en"))

    for df, taxonomy in ((sector_df, "NSSF"), (fdi_df, "FDI")):
        if not isinstance(df, pd.DataFrame) or df.empty:
            continue
        dataset_years = sector_years if taxonomy == "NSSF" else fdi_years
        if "year" in df.columns:
            for year in _as_int_series(df["year"]).dropna().astype(int).tolist():
                years.add(year)
                dataset_years.add(year)
        if taxonomy == "FDI" and "period_key" in df.columns:
            fdi_period_keys.update(
                str(v).strip() for v in df["period_key"].dropna() if str(v).strip()
            )
        if "sector_code" in df.columns:
            name_col = "sector_name_en" if "sector_name_en" in df.columns else "sector_code"
            for _, row in df[["sector_code", name_col]].drop_duplicates().iterrows():
                code = str(row.get("sector_code") or "").strip()
                if code:
                    sector_names[code] = (str(row.get(name_col) or ""), taxonomy)

    sector_coverage = {
        "NSSF": _coverage_label(sector_years),
        "FDI": _coverage_label(fdi_years, fdi_period_keys),
    }
    sectors = {
        code: _sector_option_label(code, name, taxonomy, sector_coverage.get(taxonomy, ""))
        for code, (name, taxonomy) in sector_names.items()
    }

    return {
        "years": sorted(years, reverse=True),
        "province_years": sorted(province_years),
        "sector_years": sorted(sector_years),
        "fdi_years": sorted(fdi_years),
        "fdi_period_keys": sorted(fdi_period_keys),
        "provinces": dict(sorted(provinces.items(), key=lambda item: item[1])),
        "sectors": dict(sorted(sectors.items(), key=lambda item: item[1])),
    }


def _record_filter_event(
    *,
    year: int | None,
    province_code: str | None,
    sector_code: str | None,
) -> None:
    """Record an anonymized filter interaction (best-effort, no UI crash)."""
    payload = {
        "year": year,
        "province_code": province_code or "",
        "sector_code": sector_code or "",
    }
    _, err = ui.safe_call(
        "Filter interaction could not be recorded",
        queries.insert_explorer_event,
        event_type="filter_query",
        dataset_key="business_explorer",
        province_code=province_code,
        isic_section=sector_code,
        reporting_period=str(year) if year is not None else None,
        filters=payload,
    )
    if err:
        st.session_state["explorer_event_warning"] = err
    else:
        st.session_state.pop("explorer_event_warning", None)


def _sync_filter_event(
    year: int | None,
    province_code: str | None,
    sector_code: str | None,
) -> None:
    current = {
        "year": year,
        "province_code": province_code or "",
        "sector_code": sector_code or "",
    }
    previous = st.session_state.get("last_explorer_filters")
    if previous == current:
        return
    st.session_state["last_explorer_filters"] = current
    # Record only user-driven filter changes (skip initial default state).
    if previous is None:
        return
    _record_filter_event(year=year, province_code=province_code, sector_code=sector_code)


def _render_filters() -> dict[str, Any]:
    st.subheader("Filters")
    bounds = _load_filter_bounds()
    years = bounds["years"]
    provinces = bounds["provinces"]
    sectors = bounds["sectors"]

    c1, c2, c3 = st.columns(3)
    year_options = ["All years"] + [str(y) for y in years]
    selected_year = c1.selectbox(
        "Year / period",
        options=year_options,
        index=0,
        help="Filter by reporting year.",
    )

    province_options = ["All provinces"] + list(provinces.keys())
    selected_province = c2.selectbox(
        "Province",
        options=province_options,
        index=0,
        format_func=lambda code: (
            "All provinces" if code == "All provinces" else provinces.get(code, code)
        ),
        disabled=not provinces,
        help=(
            "Applies to provincial enterprise stock. Disabled when no province data is available."
        ),
    )

    sector_options = ["All sectors"] + list(sectors.keys())
    selected_sector = c3.selectbox(
        "Sector",
        options=sector_options,
        index=0,
        format_func=lambda code: (
            "All sectors" if code == "All sectors" else sectors.get(code, code)
        ),
        disabled=not sectors,
        help=(
            "Sector groups come from the International Standard Industrial Classification (ISIC) "
            "and the National Social Security Fund (NSSF). "
            "Foreign Direct Investment (FDI) uses its own sector list. "
            "Each group applies only to its matching chart."
        ),
    )

    st.caption(
        "Each official dataset has its own reporting period, "
        "so selecting a year may leave some charts empty."
    )

    year = None if selected_year == "All years" else int(selected_year)
    province_code = None if selected_province == "All provinces" else selected_province
    sector_code = None if selected_sector == "All sectors" else selected_sector

    _sync_filter_event(year, province_code, sector_code)

    return {
        "year": year,
        "province_code": province_code,
        "sector_code": sector_code,
        "bounds": bounds,
    }


def _render_province_view(
    year: int | None,
    province_code: str | None,
    years: list[int] | None = None,
) -> None:
    coverage = _coverage_label(set(years or []))
    st.subheader(
        f"Enterprise stock by province ({coverage})" if coverage else "Enterprise stock by province"
    )
    df, err = ui.safe_call(
        "Enterprise stock unavailable",
        queries.get_enterprise_stock_by_province,
        year=year,
        province_code=province_code,
    )
    if err:
        st.info(err)
        return
    if ui.is_empty(df):
        st.info(_no_match_message("enterprise stock", set(years or []), year))
        return

    plot_df = df.copy()
    plot_df["total_enterprises"] = _as_int_series(plot_df["total_enterprises"])
    plot_df = plot_df.dropna(subset=["total_enterprises"])
    if plot_df.empty:
        st.info("Enterprise stock figures are temporarily unavailable.")
        return

    name_col = "province_name_en" if "province_name_en" in plot_df.columns else "province_code"
    plot_df[name_col] = plot_df[name_col].fillna(plot_df.get("province_code", "Unknown"))
    if "year" in plot_df.columns:
        plot_df["year"] = _as_int_series(plot_df["year"])
    plot_df = plot_df.sort_values(["year", "total_enterprises"], ascending=[False, False])

    chart_df = plot_df
    if "year" in chart_df.columns and chart_df["year"].notna().any():
        latest_year = int(chart_df["year"].dropna().max())
        chart_df = chart_df[chart_df["year"] == latest_year]
    chart_df = chart_df.sort_values("total_enterprises", ascending=True).tail(15)

    max_val = float(chart_df["total_enterprises"].max()) if not chart_df.empty else 0.0
    fig = px.bar(
        chart_df,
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
    fig.update_xaxes(rangemode="tozero", range=[0, max_val * 1.18] if max_val > 0 else None)
    ui.apply_cerbi_chart_theme(
        fig,
        title="Registered enterprises by province",
        subtitle="Compares the top 15 provinces by total registered enterprises.",
        x_title="Total enterprises (count)",
        y_title="Province",
        height=440,
    )
    ui.render_plotly_chart(fig, key="explorer_province_bar")


def _render_sector_view(
    year: int | None,
    sector_code: str | None,
    years: list[int] | None = None,
) -> None:
    coverage = _coverage_label(set(years or []))
    header = "National Social Security Fund (NSSF) sector breakdown"
    st.subheader(f"{header} ({coverage})" if coverage else header)
    df, err = ui.safe_call(
        "Sector enterprises unavailable",
        queries.get_sector_enterprises,
        year=year,
        sector_code=sector_code,
    )
    if err:
        st.info(err)
        return
    if ui.is_empty(df):
        st.info(_no_match_message("sector enterprise", set(years or []), year))
        return

    plot_df = df.copy()
    plot_df["registered_enterprises"] = _as_int_series(plot_df["registered_enterprises"])
    plot_df = plot_df.dropna(subset=["registered_enterprises"])
    if plot_df.empty:
        st.info("Sector figures are temporarily unavailable.")
        return

    name_col = "sector_name_en" if "sector_name_en" in plot_df.columns else "sector_code"
    plot_df[name_col] = plot_df[name_col].fillna(plot_df.get("sector_code", "Unknown"))
    plot_df = plot_df.sort_values("registered_enterprises", ascending=False)

    fig = px.pie(
        plot_df,
        names=name_col,
        values="registered_enterprises",
        color_discrete_sequence=list(ui.CHART_PALETTE),
        hole=0.35,
    )
    fig.update_traces(
        textposition="inside",
        textinfo="percent+label",
        hovertemplate="%{label}: %{value:,.0f} enterprises (%{percent})<extra></extra>",
    )
    ui.apply_cerbi_chart_theme(
        fig,
        title="Registered enterprises by National Social Security Fund (NSSF) sector",
        subtitle="Share of registered enterprises in each NSSF sector group.",
        height=440,
    )
    fig.update_layout(
        margin={"l": 16, "r": 180, "t": 116, "b": 48},
        legend={"orientation": "v", "x": 1.02, "y": 0.5, "xanchor": "left", "yanchor": "middle"},
    )
    ui.render_plotly_chart(fig, key="explorer_sector_pie")


def _render_fdi_view(
    year: int | None,
    sector_code: str | None,
    years: list[int] | None = None,
    period_keys: list[str] | None = None,
) -> None:
    coverage = _coverage_label(set(years or []), set(period_keys or []))
    header = "Approved Foreign Direct Investment (FDI)"
    st.subheader(f"{header} ({coverage})" if coverage else header)
    df, err = ui.safe_call(
        "Foreign direct investment projects unavailable",
        queries.get_fdi_projects,
        year=year,
        sector_code=sector_code,
    )
    if err:
        st.info(err)
        return
    if ui.is_empty(df):
        st.info(_no_match_message("Foreign Direct Investment (FDI)", set(years or []), year))
        return

    plot_df = df.copy()
    plot_df["approved_projects"] = _as_int_series(plot_df["approved_projects"])
    if "investment_usd_millions" in plot_df.columns:
        plot_df["investment_usd_millions"] = pd.to_numeric(
            plot_df["investment_usd_millions"], errors="coerce"
        )
    else:
        plot_df["investment_usd_millions"] = pd.Series(dtype="float64")
    name_col = "sector_name_en" if "sector_name_en" in plot_df.columns else "sector_code"
    plot_df[name_col] = plot_df[name_col].fillna(plot_df.get("sector_code", "Unknown"))

    if plot_df["approved_projects"].notna().any():
        y_col = "approved_projects"
        y_label = "Approved projects (count)"
        title = "Approved Foreign Direct Investment (FDI) projects by sector"
        subtitle = "Shows how many foreign investment projects were approved in each sector."
        text_template = "%{y:,.0f}"
        hover_template = "%{x}: %{y:,.0f} projects<extra></extra>"
    elif plot_df["investment_usd_millions"].notna().any():
        y_col = "investment_usd_millions"
        y_label = "Investment (USD millions)"
        title = "Approved Foreign Direct Investment (FDI) value by sector"
        subtitle = "Shows the approved foreign investment value in USD millions for each sector."
        text_template = "$%{y:,.1f}M"
        hover_template = "%{x}: $%{y:,.1f}M<extra></extra>"
    else:
        st.info("Foreign Direct Investment figures are temporarily unavailable.")
        return

    plot_df = plot_df.dropna(subset=[y_col]).sort_values(y_col, ascending=False)
    max_val = float(plot_df[y_col].max()) if not plot_df.empty else 0.0
    fig = px.bar(
        plot_df,
        x=name_col,
        y=y_col,
        color_discrete_sequence=[ui.CHART_PALETTE[0]],
        labels={name_col: "Sector", y_col: y_label},
    )
    fig.update_traces(
        texttemplate=text_template,
        textposition="outside",
        cliponaxis=False,
        hovertemplate=hover_template,
    )
    fig.update_yaxes(rangemode="tozero", range=[0, max_val * 1.18] if max_val > 0 else None)
    ui.apply_cerbi_chart_theme(
        fig,
        title=title,
        subtitle=subtitle,
        x_title="Sector",
        y_title=y_label,
        height=440,
    )
    ui.render_plotly_chart(fig, key="explorer_fdi_bar")


def main() -> None:
    """Render the Business & Sector Explorer page."""
    ui.configure_page(PAGE_TITLE, page_icon=":bar_chart:", layout="wide")
    ui.inject_bento_styles()
    ui.render_sidebar_shell(active="Business Explorer")
    ui.render_topbar_title("Business & Sector Explorer")

    filters = _render_filters()
    year = filters["year"]
    province_code = filters["province_code"]
    sector_code = filters["sector_code"]
    bounds = filters["bounds"]

    _render_province_view(year, province_code, bounds["province_years"])
    _render_sector_view(year, sector_code, bounds["sector_years"])
    _render_fdi_view(year, sector_code, bounds["fdi_years"], bounds["fdi_period_keys"])


if __name__ == "__main__":
    main()
