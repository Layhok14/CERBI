"""Business & Sector Explorer: provincial enterprise counts, NSSF sectors, and FDI."""

from __future__ import annotations

from typing import Any

import pandas as pd
import plotly.express as px
import streamlit as st

from cerbi.db import queries
from cerbi.ui import components as ui

PAGE_TITLE = "CERBI Business Explorer"
SOURCE_BATCH = "Source: DataEF official batch loads (ClickHouse analytics)."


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


def _load_filter_bounds() -> dict[str, Any]:
    """Load filter options from conformed fact data (graceful on failure)."""
    province_df, _ = ui.safe_call(
        "Province filter options are unavailable right now",
        queries.get_enterprise_stock_by_province,
    )
    sector_df, _ = ui.safe_call(
        "Sector filter options are unavailable right now",
        queries.get_sector_enterprises,
    )
    fdi_df, _ = ui.safe_call(
        "FDI filter options are unavailable right now",
        queries.get_fdi_projects,
    )

    years: set[int] = set()
    provinces: dict[str, str] = {}
    sectors: dict[str, str] = {}

    if isinstance(province_df, pd.DataFrame) and not province_df.empty:
        if "year" in province_df.columns:
            for year in _as_int_series(province_df["year"]).dropna().astype(int).tolist():
                years.add(year)
        if "province_code" in province_df.columns:
            prov_cols = ["province_code", "province_name_en"]
            for _, row in province_df[prov_cols].drop_duplicates().iterrows():
                code = str(row.get("province_code") or "").strip()
                if code:
                    provinces[code] = _option_label(code, row.get("province_name_en"))

    for df in (sector_df, fdi_df):
        if not isinstance(df, pd.DataFrame) or df.empty:
            continue
        if "year" in df.columns:
            for year in _as_int_series(df["year"]).dropna().astype(int).tolist():
                years.add(year)
        if "sector_code" in df.columns:
            name_col = "sector_name_en" if "sector_name_en" in df.columns else "sector_code"
            for _, row in df[["sector_code", name_col]].drop_duplicates().iterrows():
                code = str(row.get("sector_code") or "").strip()
                if code:
                    sectors[code] = _option_label(code, row.get(name_col))

    return {
        "years": sorted(years, reverse=True),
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
    st.caption(
        "Options are derived from conformed fact data joined to dimensions "
        "(`dim_geography`, `dim_sector`, `dim_period`). "
        "Changing a filter updates charts and the detail table (best-effort telemetry logged)."
    )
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
        help="Applies to all views (dim_period year).",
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
            "Applies to provincial enterprise stock (dim_geography). "
            "Disabled when no province data is available."
        ),
    )

    sector_options = ["All sectors"] + list(sectors.keys())
    selected_sector = c3.selectbox(
        "Sector (ISIC / NSSF)",
        options=sector_options,
        index=0,
        format_func=lambda code: (
            "All sectors" if code == "All sectors" else sectors.get(code, code)
        ),
        disabled=not sectors,
        help=(
            "Applies to sector enterprise and FDI views (dim_sector). "
            "Disabled when no sector data is available."
        ),
    )

    year = None if selected_year == "All years" else int(selected_year)
    province_code = None if selected_province == "All provinces" else selected_province
    sector_code = None if selected_sector == "All sectors" else selected_sector

    _sync_filter_event(year, province_code, sector_code)
    warning = st.session_state.get("explorer_event_warning")
    if warning:
        st.caption("Note: filter interaction was not recorded. Data views are still available.")

    st.caption(
        f"Active filters: year={selected_year}; province={selected_province}; "
        f"sector={selected_sector}. All views/tables refresh together; "
        "each view uses the filter dimensions it supports."
    )

    return {"year": year, "province_code": province_code, "sector_code": sector_code}


def _paginate_df(df: pd.DataFrame, *, key: str) -> pd.DataFrame:
    total = len(df)
    c1, c2, c3 = st.columns((1, 1, 2))
    page_size = c1.selectbox(
        "Rows per page", options=[10, 25, 50, 100], index=0, key=f"{key}_size"
    )
    max_page = max(1, (total + int(page_size) - 1) // int(page_size))
    page = c2.number_input(
        "Page", min_value=1, max_value=max_page, value=1, step=1, key=f"{key}_page"
    )
    start = (int(page) - 1) * int(page_size)
    end = start + int(page_size)
    c3.caption(f"Showing {start + 1}-{min(end, total)} of {total} rows")
    return df.iloc[start:end].copy()


def _render_csv_download(df: pd.DataFrame, *, filename: str, label: str) -> None:
    st.download_button(
        label=label,
        data=df.to_csv(index=False).encode("utf-8"),
        file_name=filename,
        mime="text/csv",
        use_container_width=False,
    )


def _render_province_view(year: int | None, province_code: str | None) -> pd.DataFrame:
    st.subheader("Provincial enterprise distribution")
    st.caption(
        "Applies current year + province filters. "
        "Sector is not applicable to this provincial stock dataset (separate grain). "
        "Table rows below are filtered to the same selection."
    )
    df, err = ui.safe_call(
        "Enterprise stock unavailable",
        queries.get_enterprise_stock_by_province,
        year=year,
        province_code=province_code,
    )
    if err:
        st.info(err)
        return pd.DataFrame()
    if ui.is_empty(df):
        st.info("No enterprise stock records match the selected filters.")
        return pd.DataFrame()

    plot_df = df.copy()
    plot_df["total_enterprises"] = _as_int_series(plot_df["total_enterprises"])
    plot_df = plot_df.dropna(subset=["total_enterprises"])
    if plot_df.empty:
        st.info("Enterprise stock records are present but missing plottable values.")
        return df

    name_col = "province_name_en" if "province_name_en" in plot_df.columns else "province_code"
    plot_df[name_col] = plot_df[name_col].fillna(plot_df.get("province_code", "Unknown"))
    if "year" in plot_df.columns:
        plot_df["year"] = _as_int_series(plot_df["year"])
    plot_df = plot_df.sort_values(["year", "total_enterprises"], ascending=[False, False])

    chart_df = plot_df
    period_label = "selected period"
    if "year" in chart_df.columns and chart_df["year"].notna().any():
        latest_year = int(chart_df["year"].dropna().max())
        chart_df = chart_df[chart_df["year"] == latest_year]
        period_label = str(latest_year)
        title = f"Registered enterprises by province ({period_label})"
    else:
        title = "Registered enterprises by province"
    chart_df = chart_df.sort_values("total_enterprises", ascending=True).tail(15)

    fig = px.bar(
        chart_df,
        x="total_enterprises",
        y=name_col,
        orientation="h",
        labels={name_col: "Province", "total_enterprises": "Total enterprises (count)"},
        title=title,
    )
    fig.update_layout(margin=dict(l=10, r=10, t=50, b=10), height=420)
    st.plotly_chart(fig, use_container_width=True, config=ui.PLOTLY_CONFIG)
    updated = ui.last_updated_text(plot_df)
    ui.provenance_caption(
        "Stock metric (registered enterprises). Unit: enterprises.",
        f"Period: {period_label}.",
        SOURCE_BATCH,
        f"Last updated: {updated}." if updated else None,
    )
    return df


def _render_sector_view(year: int | None, sector_code: str | None) -> pd.DataFrame:
    st.subheader("NSSF sector breakdown")
    st.caption(
        "Applies current year + sector filters. "
        "Province is not applicable to this national sector dataset (separate grain). "
        "Table rows below are filtered to the same selection."
    )
    df, err = ui.safe_call(
        "Sector enterprises unavailable",
        queries.get_sector_enterprises,
        year=year,
        sector_code=sector_code,
    )
    if err:
        st.info(err)
        return pd.DataFrame()
    if ui.is_empty(df):
        st.info("No sector enterprise records match the selected filters.")
        return pd.DataFrame()

    plot_df = df.copy()
    plot_df["registered_enterprises"] = _as_int_series(plot_df["registered_enterprises"])
    plot_df = plot_df.dropna(subset=["registered_enterprises"])
    if plot_df.empty:
        st.info("Sector records are present but missing plottable values.")
        return df

    name_col = "sector_name_en" if "sector_name_en" in plot_df.columns else "sector_code"
    plot_df[name_col] = plot_df[name_col].fillna(plot_df.get("sector_code", "Unknown"))
    plot_df = plot_df.sort_values("registered_enterprises", ascending=False)

    fig = px.pie(
        plot_df,
        names=name_col,
        values="registered_enterprises",
        title="Registered enterprises by NSSF sector",
        hole=0.35,
    )
    fig.update_layout(margin=dict(l=10, r=10, t=50, b=10), height=420)
    st.plotly_chart(fig, use_container_width=True, config=ui.PLOTLY_CONFIG)
    updated = ui.last_updated_text(plot_df)
    ui.provenance_caption(
        "Sector stock metric (NSSF registered enterprises). Unit: enterprises.",
        SOURCE_BATCH,
        f"Last updated: {updated}." if updated else None,
    )
    return df


def _render_fdi_view(year: int | None, sector_code: str | None) -> pd.DataFrame:
    st.subheader("Approved FDI projects")
    st.caption(
        "Applies current year + sector filters. "
        "Province is not applicable to this national FDI dataset (separate grain). "
        "Table rows below are filtered to the same selection."
    )
    df, err = ui.safe_call(
        "FDI projects unavailable",
        queries.get_fdi_projects,
        year=year,
        sector_code=sector_code,
    )
    if err:
        st.info(err)
        return pd.DataFrame()
    if ui.is_empty(df):
        st.info("No FDI project records match the selected filters.")
        return pd.DataFrame()

    plot_df = df.copy()
    plot_df["approved_projects"] = _as_int_series(plot_df["approved_projects"])
    if "investment_usd_millions" in plot_df.columns:
        plot_df["investment_usd_millions"] = pd.to_numeric(
            plot_df["investment_usd_millions"], errors="coerce"
        )
    name_col = "sector_name_en" if "sector_name_en" in plot_df.columns else "sector_code"
    plot_df[name_col] = plot_df[name_col].fillna(plot_df.get("sector_code", "Unknown"))
    plot_df = plot_df.sort_values("approved_projects", ascending=False)

    fig = px.bar(
        plot_df,
        x=name_col,
        y="approved_projects",
        labels={name_col: "Sector", "approved_projects": "Approved projects"},
        title="Approved FDI projects by sector",
    )
    fig.update_layout(margin=dict(l=10, r=10, t=50, b=10), height=420)
    st.plotly_chart(fig, use_container_width=True, config=ui.PLOTLY_CONFIG)
    updated = ui.last_updated_text(plot_df)
    ui.provenance_caption(
        "FDI flow metric (approved projects). Unit: projects; investment in USD millions.",
        SOURCE_BATCH,
        f"Last updated: {updated}." if updated else None,
    )
    return df


def _render_detail_table(
    province_df: pd.DataFrame,
    sector_df: pd.DataFrame,
    fdi_df: pd.DataFrame,
) -> None:
    st.subheader("Detail table")
    frames: list[pd.DataFrame] = []
    if not ui.is_empty(province_df):
        p = province_df.copy()
        p.insert(0, "dataset", "enterprise_stock")
        frames.append(p)
    if not ui.is_empty(sector_df):
        s = sector_df.copy()
        s.insert(0, "dataset", "sector_enterprises")
        frames.append(s)
    if not ui.is_empty(fdi_df):
        f = fdi_df.copy()
        f.insert(0, "dataset", "fdi_projects")
        frames.append(f)

    if not frames:
        st.info("No records available for the selected filters.")
        return

    combined = pd.concat(frames, ignore_index=True, sort=False)
    preferred = [
        "dataset",
        "year",
        "period_key",
        "province_code",
        "province_name_en",
        "sector_code",
        "sector_name_en",
        "total_enterprises",
        "registered_enterprises",
        "approved_projects",
        "investment_usd_millions",
        "unit",
        "status_flag",
        "source_dataset",
    ]
    ordered = [c for c in preferred if c in combined.columns] + [
        c for c in combined.columns if c not in preferred
    ]
    combined = combined.loc[:, ordered]

    page_df = _paginate_df(combined, key="business_explorer_table")
    st.dataframe(page_df, use_container_width=True, hide_index=True)
    _render_csv_download(
        combined,
        filename="cerbi_business_explorer_filtered.csv",
        label="Download filtered results (CSV)",
    )
    ui.provenance_caption(
        "Export includes the filtered rows currently shown across the explorer views.",
        SOURCE_BATCH,
    )


def main() -> None:
    """Render the Business & Sector Explorer page."""
    st.set_page_config(page_title=PAGE_TITLE, page_icon=":bar_chart:", layout="wide")
    ui.inject_bento_styles()
    ui.render_sidebar_shell(active="Business Explorer")
    ui.render_topbar_title(
        "Business & Sector Explorer",
        "Explore provincial enterprise counts, NSSF sectoral breakdowns, and approved FDI "
        "projects. Use filters to drill down; results come from official DataEF batch loads.",
        badge="Official (DataEF)",
    )

    filters = _render_filters()
    year = filters["year"]
    province_code = filters["province_code"]
    sector_code = filters["sector_code"]

    left, right = st.columns((1, 1))
    with left:
        province_df = _render_province_view(year, province_code)
    with right:
        sector_df = _render_sector_view(year, sector_code)

    fdi_df = _render_fdi_view(year, sector_code)
    _render_detail_table(province_df, sector_df, fdi_df)


if __name__ == "__main__":
    main()
