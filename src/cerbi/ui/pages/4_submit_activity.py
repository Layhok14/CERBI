"""Client Activity Submission page: validated OLTP writes with downloadable PDF receipt.

Validates user input with Pydantic (`cerbi.ui.submission`), writes through `cerbi.db.queries`
into PostgreSQL `application.client_submission`, and tracks delivery status with a
downloadable PDF receipt (docs/pipeline.md, docs/rules.md, docs/design.md).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pandas as pd
import streamlit as st

from cerbi.db import queries
from cerbi.ui import components as ui
from cerbi.ui.submission import (
    MAX_NOTES_LENGTH,
    SOURCE_CHANNEL_WEB_UI,
    SUBMISSION_TYPE_SPECS,
    SUBMISSION_TYPES,
    build_submission_pdf,
    format_utc_timestamp,
    validate_submission,
)

CACHE_TTL_SECONDS = 300
DATA_MINIMIZATION_NOTICE = (
    "Data minimization: submit business-level attributes only. Do not include personal names, "
    "phone numbers, email addresses, or national IDs."
)


# ---------------------------------------------------------------------------
# Data access (strictly through cerbi.db.queries)
# ---------------------------------------------------------------------------


@st.cache_data(ttl=CACHE_TTL_SECONDS, show_spinner=False)
def load_dimension_tables() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Load conformed province, sector, and period dimensions from ClickHouse."""
    return (
        queries.get_dim_geography(),
        queries.get_dim_sector(),
        queries.get_dim_period(),
    )


def load_cdc_summary() -> pd.DataFrame:
    """Read live summary counts from ClickHouse."""
    return queries.get_cdc_event_summary()


def check_cdc_arrival(submission_id: str, created_at: Any) -> dict[str, Any] | None:
    """Return the ClickHouse arrival row for `submission_id`, or None if still processing."""
    parsed = pd.to_datetime(created_at, errors="coerce", utc=True)
    anchor = parsed.to_pydatetime().astimezone(UTC) if not pd.isna(parsed) else datetime.now(UTC)
    since = anchor - timedelta(minutes=5)
    arrivals = queries.get_cdc_arrivals_for_ids([submission_id], since)
    if arrivals.empty:
        return None
    return dict(arrivals.iloc[0].to_dict())


# ---------------------------------------------------------------------------
# Summary metrics
# ---------------------------------------------------------------------------


def extract_cdc_kpis(summary_df: pd.DataFrame) -> tuple[int, int, str]:
    """Compute `(submission_events, total_events, latest_ingest_str)` from summary rows."""
    if summary_df.empty:
        return 0, 0, ui.MISSING_TEXT
    counts = pd.to_numeric(summary_df.get("event_count"), errors="coerce").fillna(0)
    total_events = int(counts.sum())
    if "table_name" in summary_df.columns:
        sub_mask = summary_df["table_name"].fillna("").astype(str) == "client_submission"
        sub_events = int(counts[sub_mask].sum())
        latest_source = summary_df.loc[sub_mask] if sub_mask.any() else summary_df
    else:
        sub_events = 0
        latest_source = summary_df
    latest_ts = (
        latest_source["latest_ingested_at"].dropna().max()
        if "latest_ingested_at" in latest_source.columns and not latest_source.empty
        else None
    )
    return sub_events, total_events, format_utc_timestamp(latest_ts)


def _find_national_province(geo_df: pd.DataFrame) -> tuple[str, str, str] | None:
    """Return `(province_code, bilingual_label, english_name)` if a national row exists."""
    if geo_df.empty or "is_national" not in geo_df.columns:
        return None
    national_rows = geo_df[pd.to_numeric(geo_df["is_national"], errors="coerce") == 1]
    if national_rows.empty:
        return None
    row = national_rows.iloc[0]
    code = str(row.get("province_code") or "").strip()
    if not code:
        return None
    en = str(row.get("province_name_en") or "").strip() or "National (All provinces)"
    kh = str(row.get("province_name_kh") or "").strip()
    label = f"{en} ({kh})" if kh else en
    return code, label, en


def _build_english_province_map(geo_df: pd.DataFrame) -> dict[str, str]:
    if geo_df.empty or "province_code" not in geo_df.columns:
        return {}
    mapping: dict[str, str] = {}
    for _, row in geo_df.iterrows():
        code = str(row.get("province_code") or "").strip()
        if not code:
            continue
        en = str(row.get("province_name_en") or "").strip() or code
        mapping[code] = en
    return mapping


# ---------------------------------------------------------------------------
# UI sections
# ---------------------------------------------------------------------------


def render_header() -> None:
    ui.render_topbar_title("Submit Business Activity")


def render_kpi_overview(summary_df: pd.DataFrame | None) -> str:
    if summary_df is None:
        ui.render_kpi_strip(
            [
                ("Submitted reports", ui.MISSING_VALUE, ""),
                ("Total activity updates", ui.MISSING_VALUE, ""),
                ("Latest update", ui.MISSING_TEXT, ""),
            ]
        )
        return ui.MISSING_TEXT

    sub_events, total_events, latest_ingest = extract_cdc_kpis(summary_df)
    compact_ingest = (
        latest_ingest.removesuffix(" UTC")[:16]
        if latest_ingest and latest_ingest != ui.MISSING_TEXT
        else ui.MISSING_TEXT
    )
    ui.render_kpi_strip(
        [
            ("Submitted reports", sub_events, ""),
            ("Total activity updates", total_events, ""),
            ("Latest update", compact_ingest, ""),
        ]
    )
    return latest_ingest


def render_submission_form(
    geo_df: pd.DataFrame,
    sector_df: pd.DataFrame,
    period_df: pd.DataFrame,
) -> None:
    province_options = ui.build_province_options(geo_df)
    province_labels = dict(province_options)
    province_codes = [code for code, _ in province_options]
    province_en_map = _build_english_province_map(geo_df)

    national_option = _find_national_province(geo_df)
    national_code: str | None = None
    if national_option is not None:
        national_code, national_label, national_en = national_option
        province_labels[national_code] = national_label
        province_en_map[national_code] = national_en

    sector_options = ui.build_sector_options(sector_df, taxonomy="ISIC")
    sector_labels = dict(sector_options)
    sector_codes = [code for code, _ in sector_options]

    period_options = ui.build_period_options(period_df, descending=True)

    with ui.bento_card("submit-form"):
        ui.render_card_header(
            "Activity Report Form",
            "Select an activity type first; required fields are marked with *",
        )

        # Keep Activity type outside st.form so changing it updates labels and visible fields live.
        submission_type = st.selectbox(
            "Activity type *",
            options=list(SUBMISSION_TYPES),
            format_func=lambda key: SUBMISSION_TYPES.get(key, key),
            index=0,
            key="sub_type",
            help="Required. Determines which fields are required for this report.",
        )
        spec = SUBMISSION_TYPE_SPECS[submission_type]

        with st.form("client_submission_form", clear_on_submit=False):
            province_col, period_col = st.columns(2)
            with province_col:
                if submission_type == "regulatory_feedback" and national_code is not None:
                    fb_provinces = [national_code, *province_codes]
                    province_code = st.selectbox(
                        "Province (optional)",
                        options=fb_provinces,
                        format_func=lambda code: province_labels.get(code, code),
                        index=0,
                        key="sub_province",
                        help="Optional for regulatory feedback. Defaults to national scope.",
                    )
                else:
                    if st.session_state.get("sub_province") not in province_codes:
                        st.session_state["sub_province"] = None
                    province_code = st.selectbox(
                        "Province *",
                        options=province_codes,
                        format_func=lambda code: province_labels.get(code, code),
                        index=None,
                        placeholder="Select a Cambodian province...",
                        key="sub_province",
                        help="Required. Select a Cambodian province or capital.",
                    )
            with period_col:
                reporting_period = st.selectbox(
                    "Reporting period *",
                    options=period_options,
                    index=0 if period_options else None,
                    placeholder="Select a reporting period...",
                    key="sub_period",
                    help="Required. Defaults to the latest available period (YYYY or YYYY-Q1..Q4).",
                )

            raw_count: str | None = None
            if spec.show_count:
                sector_col, count_col = st.columns(2)
                with sector_col:
                    if spec.requires_sector:
                        if st.session_state.get("sub_sector") not in sector_codes:
                            st.session_state["sub_sector"] = None
                        isic_section = st.selectbox(
                            "Sector (ISIC) *",
                            options=sector_codes,
                            format_func=lambda code: sector_labels.get(code, str(code)),
                            index=None,
                            placeholder="Select an ISIC sector...",
                            key="sub_sector",
                            help="Required ISIC Rev. 4 section classifying the economic activity.",
                        )
                    else:
                        isic_section = st.selectbox(
                            "Sector (ISIC, optional)",
                            options=[None, *sector_codes],
                            format_func=lambda code: (
                                "Not specified"
                                if code is None
                                else sector_labels.get(code, str(code))
                            ),
                            index=0,
                            key="sub_sector",
                            help="Optional ISIC Rev. 4 section.",
                        )
                with count_col:
                    raw_count = st.text_input(
                        spec.count_label,
                        value="",
                        placeholder=spec.count_placeholder,
                        key="sub_count",
                        help=spec.count_help,
                    )
            else:
                isic_section = st.selectbox(
                    "Sector (International Standard Industrial Classification, optional)",
                    options=[None, *sector_codes],
                    format_func=lambda code: (
                        "Not specified" if code is None else sector_labels.get(code, str(code))
                    ),
                    index=0,
                    key="sub_sector",
                    help=(
                        "Optional International Standard Industrial Classification (ISIC) "
                        "Rev. 4 section related to this regulatory feedback."
                    ),
                )

            notes = st.text_area(
                spec.notes_label,
                max_chars=MAX_NOTES_LENGTH,
                placeholder=spec.notes_placeholder,
                help=spec.notes_help,
                key="sub_notes",
            )

            st.caption(DATA_MINIMIZATION_NOTICE)

            submitted = st.form_submit_button(
                "Submit report",
                type="primary",
                width="stretch",
            )

        if not submitted:
            return

        payload = {
            "province_code": province_code,
            "isic_section": isic_section,
            "reporting_period": reporting_period,
            "submission_type": submission_type,
            "business_count": raw_count,
            "notes": notes,
            "source_channel": SOURCE_CHANNEL_WEB_UI,
        }
        model, errors = validate_submission(
            payload,
            provinces=province_codes,
            isic_sections=sector_codes,
            periods=period_options,
            national_province_code=national_code,
        )
        if errors or model is None:
            st.error(
                "Please fix the following before submitting:\n"
                + "\n".join(f"- {message}" for message in errors)
            )
            return

        try:
            created = queries.insert_client_submission(**model.model_dump())
        except Exception:
            ui.render_db_error_banner(
                "PostgreSQL",
                context="Your activity report could not be saved right now.",
                action="Check that PostgreSQL is running and try submitting again.",
            )
            return

        submission_id = str(created.get("submission_id") or "")
        saved_sector = created.get("isic_section", model.isic_section)
        st.session_state["last_submission"] = {
            "submission_id": submission_id,
            "province_code": created.get("province_code", model.province_code),
            "province_label": province_labels.get(model.province_code, model.province_code),
            "province_name_en": province_en_map.get(model.province_code, model.province_code),
            "reporting_period": created.get("reporting_period", model.reporting_period),
            "submission_type": created.get("submission_type", model.submission_type),
            "isic_section": saved_sector,
            "sector_label": (
                sector_labels.get(saved_sector, saved_sector) if saved_sector else None
            ),
            "business_count": created.get("business_count", model.business_count),
            "notes": created.get("notes", model.notes),
            "created_at": created.get("created_at") or datetime.now(UTC),
        }
        st.success(f"Report saved (ID: `{submission_id or ui.MISSING_TEXT}`).")


def render_submission_status() -> None:
    last: dict[str, Any] | None = st.session_state.get("last_submission")
    with ui.bento_card("cdc-tracker"):
        ui.render_card_header(
            "Submission Status",
            "Receipt and delivery status",
        )
        if not last or not last.get("submission_id"):
            st.caption("Submit a report to view your receipt and download a PDF copy.")
            return

        submission_id = str(last["submission_id"])
        type_label = SUBMISSION_TYPES.get(
            str(last.get("submission_type") or ""),
            str(last.get("submission_type") or ui.MISSING_TEXT),
        )
        province_display = last.get("province_label") or last.get("province_code")
        sector_display = last.get("sector_label") or last.get("isic_section") or "Not specified"
        summary_lines = [
            f"**Submission ID:** `{ui.escape_markdown(submission_id)}`",
            (
                f"**Province:** {ui.escape_markdown(province_display)} | "
                f"**Period:** {ui.escape_markdown(last.get('reporting_period'))}"
            ),
            (
                f"**Type:** {ui.escape_markdown(type_label)} | "
                f"**Sector:** {ui.escape_markdown(sector_display)}"
            ),
        ]
        if last.get("business_count") is not None:
            summary_lines.append(
                f"**Business count:** {ui.format_number(last.get('business_count'))} | "
                f"**Committed:** {format_utc_timestamp(last.get('created_at'))}"
            )
        else:
            summary_lines.append(f"**Committed:** {format_utc_timestamp(last.get('created_at'))}")
        st.markdown("  \n".join(summary_lines))

        try:
            arrival = check_cdc_arrival(submission_id, last.get("created_at"))
        except Exception:
            ui.render_db_error_banner(
                "status service",
                context="Your report was saved, but status verification is currently unavailable.",
                action="Click Refresh status in a moment.",
            )
        else:
            if arrival is None:
                ui.render_status_badge("Pending delivery", "warning")
                st.caption("Your report is being processed. Click Refresh status in a moment.")

        pdf_bytes = build_submission_pdf(last)
        pdf_filename = f"cerbi_submission_{submission_id[:8] or 'receipt'}.pdf"
        dl_col, refresh_col = st.columns([2.5, 2.5])
        with dl_col:
            st.download_button(
                "Download PDF receipt",
                data=pdf_bytes,
                file_name=pdf_filename,
                mime="application/pdf",
                type="primary",
                width="stretch",
                key="sub_download_pdf",
            )
        with refresh_col:
            st.button(
                "Refresh status",
                key="sub_refresh_cdc",
                type="secondary",
                width="stretch",
                help="Re-check the current status of this submission.",
            )


# ---------------------------------------------------------------------------
# Page entry point
# ---------------------------------------------------------------------------


def main() -> None:
    ui.configure_page("Submit Activity | CERBI", layout="wide")
    ui.inject_bento_styles()
    ui.render_sidebar_shell(active="Submit Activity")
    render_header()

    try:
        geo_df, sector_df, period_df = load_dimension_tables()
    except Exception:
        ui.render_db_error_banner(
            "ClickHouse",
            context="Dimension reference data (provinces, sectors, periods) is unavailable.",
            action=(
                "Check that ClickHouse is running and dimensions are seeded "
                "(`python -m cerbi.db.seed`), then reload the page."
            ),
        )
        return

    if geo_df.empty or period_df.empty:
        ui.render_empty_state(
            "Reference dimensions are not seeded yet. Run `python -m cerbi.db.seed` and reload."
        )
        return

    cdc_summary: pd.DataFrame | None
    try:
        cdc_summary = load_cdc_summary()
    except Exception:
        cdc_summary = None

    render_kpi_overview(cdc_summary)
    render_submission_form(geo_df, sector_df, period_df)
    if st.session_state.get("last_submission"):
        render_submission_status()


main()
