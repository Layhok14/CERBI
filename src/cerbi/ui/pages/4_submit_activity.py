"""Client Activity Submission page: validated OLTP writes with live CDC verification.

Validates user input with Pydantic (`cerbi.ui.submission`), writes through `cerbi.db.queries`
into PostgreSQL `application.client_submission`, and tracks live CDC delivery into ClickHouse
`analytics.cdc_events` (docs/pipeline.md, docs/rules.md, docs/design.md).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pandas as pd
import streamlit as st

from cerbi.db import queries
from cerbi.ui import components as ui
from cerbi.ui.submission import (
    MAX_BUSINESS_COUNT,
    MAX_NOTES_LENGTH,
    SOURCE_CHANNEL_WEB_UI,
    SUBMISSION_TYPES,
    build_cdc_feed_table,
    compute_cdc_latency_seconds,
    format_utc_timestamp,
    validate_submission,
)

CACHE_TTL_SECONDS = 300
CDC_FEED_LIMIT = 15
PROVENANCE_SOURCE = "Live Client Submissions (PostgreSQL -> Debezium -> Kafka -> ClickHouse)"
PROVENANCE_TABLE = "application.client_submission -> analytics.cdc_events"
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


def load_cdc_snapshot(limit: int = CDC_FEED_LIMIT) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Read live CDC summary counts and recent `client_submission` events from ClickHouse."""
    summary_df = queries.get_cdc_event_summary()
    feed_df = queries.get_cdc_events_feed(limit=limit, table_name="client_submission")
    return summary_df, feed_df


def check_cdc_arrival(submission_id: str, created_at: Any) -> dict[str, Any] | None:
    """Return the ClickHouse CDC arrival row for `submission_id`, or None if still in flight."""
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
    """Compute `(submission_events, total_events, latest_ingest_str)` from CDC summary rows."""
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


# ---------------------------------------------------------------------------
# UI sections
# ---------------------------------------------------------------------------


def render_header() -> None:
    ui.render_topbar_title(
        "Submit Business Activity",
        "Report provincial business activity, registration updates, or regulatory feedback",
        badge="Live (CDC)",
        tone="live",
    )


def render_kpi_overview(summary_df: pd.DataFrame | None) -> str:
    if summary_df is None:
        ui.render_kpi_strip(
            [
                ("Client submissions (CDC)", ui.MISSING_VALUE, "ClickHouse unavailable"),
                ("Total CDC events", ui.MISSING_VALUE, "all published tables"),
                ("Latest CDC ingest", ui.MISSING_TEXT, "analytics.cdc_events"),
                ("Write target", "PostgreSQL", "application.client_submission"),
            ]
        )
        return ui.MISSING_TEXT

    sub_events, total_events, latest_ingest = extract_cdc_kpis(summary_df)
    ui.render_kpi_strip(
        [
            ("Client submissions (CDC)", sub_events, "client_submission stream"),
            ("Total CDC events", total_events, "analytics.cdc_events"),
            ("Latest CDC ingest", latest_ingest, "UTC warehouse timestamp"),
            ("Write target", "PostgreSQL", "application.client_submission"),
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

    sector_options = ui.build_sector_options(sector_df, taxonomy="ISIC")
    sector_labels = dict(sector_options)
    sector_codes = [code for code, _ in sector_options]

    period_options = ui.build_period_options(period_df)

    with ui.bento_card("submit-form"):
        ui.render_card_header(
            "Activity Report Form",
            "Validated with Pydantic and written to PostgreSQL OLTP",
            tag="Live (CDC)",
            tone="live",
        )
        st.info(DATA_MINIMIZATION_NOTICE)

        with st.form("client_submission_form", clear_on_submit=False):
            province_code = st.selectbox(
                "Province *",
                options=province_codes,
                format_func=lambda code: province_labels.get(code, code),
                index=None,
                placeholder="Select a Cambodian province...",
                key="sub_province",
                help="Required. Conformed ISO 3166-2:KH province code from dim_geography.",
            )
            type_col, period_col = st.columns(2)
            with type_col:
                submission_type = st.selectbox(
                    "Activity type *",
                    options=list(SUBMISSION_TYPES),
                    format_func=lambda key: SUBMISSION_TYPES.get(key, key),
                    index=0,
                    key="sub_type",
                    help="Required. Category of business update or regulatory feedback.",
                )
            with period_col:
                reporting_period = st.selectbox(
                    "Reporting period *",
                    options=period_options,
                    index=0 if period_options else None,
                    placeholder="Select a reporting period...",
                    key="sub_period",
                    help="Required. Annual (YYYY) or quarterly (YYYY-Q1..Q4) period.",
                )

            sector_col, count_col = st.columns(2)
            with sector_col:
                isic_section = st.selectbox(
                    "Sector (ISIC, optional)",
                    options=[None, *sector_codes],
                    format_func=lambda code: (
                        "Not specified" if code is None else sector_labels.get(code, str(code))
                    ),
                    index=0,
                    key="sub_sector",
                    help="Optional ISIC Rev. 4 section classifying the main economic activity.",
                )
            with count_col:
                business_count = st.number_input(
                    "Business count (optional)",
                    min_value=0,
                    max_value=MAX_BUSINESS_COUNT,
                    value=None,
                    step=1,
                    placeholder="Leave blank if not applicable",
                    key="sub_count",
                    help=(
                        "Optional non-negative count of businesses covered by this report. "
                        "Leave blank rather than entering 0 when unknown."
                    ),
                )

            notes = st.text_area(
                "Notes (optional)",
                max_chars=MAX_NOTES_LENGTH,
                placeholder=(
                    "Summary of business activity, expansion, or regulatory feedback "
                    "(business attributes only, no personal data)."
                ),
                key="sub_notes",
            )

            submitted = st.form_submit_button(
                "Submit Report",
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
            "business_count": None if business_count is None else int(business_count),
            "notes": notes,
            "source_channel": SOURCE_CHANNEL_WEB_UI,
        }
        model, errors = validate_submission(
            payload,
            provinces=province_codes,
            isic_sections=sector_codes,
            periods=period_options,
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
        st.session_state["last_submission"] = {
            "submission_id": submission_id,
            "province_code": created.get("province_code", model.province_code),
            "province_label": province_labels.get(model.province_code, model.province_code),
            "reporting_period": created.get("reporting_period", model.reporting_period),
            "submission_type": created.get("submission_type", model.submission_type),
            "isic_section": created.get("isic_section", model.isic_section),
            "business_count": created.get("business_count", model.business_count),
            "created_at": created.get("created_at") or datetime.now(UTC),
        }
        st.success(
            f"Report saved to PostgreSQL (submission ID: `{submission_id or ui.MISSING_TEXT}`). "
            "Debezium streams committed rows to Kafka and ClickHouse."
        )


def render_cdc_tracker() -> None:
    last: dict[str, Any] | None = st.session_state.get("last_submission")
    with ui.bento_card("cdc-tracker"):
        ui.render_card_header(
            "Live CDC Propagation",
            "PostgreSQL WAL -> Debezium -> Kafka -> ClickHouse",
            tag="Live (CDC)",
            tone="live",
        )
        if not last or not last.get("submission_id"):
            st.caption(
                "Submit an activity report on the left to verify end-to-end delivery from "
                "`application.client_submission` into `analytics.cdc_events`."
            )
            return

        submission_id = str(last["submission_id"])
        type_label = SUBMISSION_TYPES.get(
            str(last.get("submission_type") or ""),
            str(last.get("submission_type") or ui.MISSING_TEXT),
        )
        province_display = last.get("province_label") or last.get("province_code")
        st.markdown(
            f"**Submission ID:** `{ui.escape_markdown(submission_id)}`  \n"
            f"**Province:** {ui.escape_markdown(province_display)} | "
            f"**Period:** {ui.escape_markdown(last.get('reporting_period'))}  \n"
            f"**Type:** {ui.escape_markdown(type_label)} | "
            f"**Committed:** {format_utc_timestamp(last.get('created_at'))}"
        )

        try:
            arrival = check_cdc_arrival(submission_id, last.get("created_at"))
        except Exception:
            ui.render_db_error_banner(
                "ClickHouse",
                context="Saved to PostgreSQL, but ClickHouse CDC verification is unavailable.",
                action="Check ClickHouse and click Refresh CDC status.",
            )
            arrival = None
        else:
            if arrival is not None:
                latency = compute_cdc_latency_seconds(
                    last.get("created_at"), arrival.get("first_ingested_at")
                )
                ui.render_status_badge("Delivered to ClickHouse", "success")
                latency_text = f" ({latency:.2f}s end-to-end)" if latency is not None else ""
                st.caption(
                    f"Ingested in analytics.cdc_events at "
                    f"{format_utc_timestamp(arrival.get('first_ingested_at'))}{latency_text}."
                )
            else:
                ui.render_status_badge("Pending CDC delivery", "warning")
                st.caption(
                    "Waiting for Debezium, Kafka, and `cerbi.cdc.consume` to flush this event "
                    "into ClickHouse. Click Refresh CDC status in a moment."
                )

        st.button(
            "Refresh CDC status",
            key="sub_refresh_cdc",
            type="secondary",
            help="Re-query ClickHouse analytics.cdc_events for this submission ID.",
        )


def render_recent_cdc_feed(
    feed_df: pd.DataFrame | None,
    province_labels: dict[str, str],
) -> None:
    with ui.bento_card("cdc-feed"):
        ui.render_card_header(
            "Recent Live Client Submissions",
            f"Latest {CDC_FEED_LIMIT} client_submission events in ClickHouse",
            tag="Live (CDC)",
            tone="live",
        )
        if feed_df is None:
            ui.render_db_error_banner(
                "ClickHouse",
                context="Live CDC event feed is unavailable right now.",
                action="Check that ClickHouse is running, then click Refresh feed.",
            )
        elif feed_df.empty:
            ui.render_empty_state(
                "No live client submissions have arrived in ClickHouse yet. "
                "Submit a report to test the CDC pipeline."
            )
        else:
            table_df = build_cdc_feed_table(feed_df, province_labels=province_labels)
            st.dataframe(
                table_df,
                width="stretch",
                hide_index=True,
                column_config={
                    "Event Time (UTC)": st.column_config.TextColumn(width="medium"),
                    "Op": st.column_config.TextColumn(width="small"),
                    "Province": st.column_config.TextColumn(width="medium"),
                    "Period": st.column_config.TextColumn(width="small"),
                    "Activity Type": st.column_config.TextColumn(width="medium"),
                    "Sector": st.column_config.TextColumn(width="small"),
                    "Businesses": st.column_config.TextColumn(width="small"),
                    "Channel": st.column_config.TextColumn(width="small"),
                    "Ingested (UTC)": st.column_config.TextColumn(width="medium"),
                    "Event ID": st.column_config.TextColumn(width="medium"),
                },
            )
        st.button(
            "Refresh feed",
            key="sub_refresh_feed",
            type="secondary",
            help="Reload recent client_submission CDC events from ClickHouse.",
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
    cdc_feed: pd.DataFrame | None
    try:
        cdc_summary, cdc_feed = load_cdc_snapshot()
    except Exception:
        cdc_summary, cdc_feed = None, None

    latest_ingest = render_kpi_overview(cdc_summary)
    province_labels = dict(ui.build_province_options(geo_df))

    form_col, status_col = st.columns([7, 5])
    with form_col:
        render_submission_form(geo_df, sector_df, period_df)
    with status_col:
        render_cdc_tracker()

    render_recent_cdc_feed(cdc_feed, province_labels)

    ui.render_provenance_footer(
        PROVENANCE_SOURCE,
        PROVENANCE_TABLE,
        "Real-time stream",
        latest_ingest,
    )


main()
