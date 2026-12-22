"""Typed query interface loading parameterized SQL files from `sql/queries/`."""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

import pandas as pd
from clickhouse_connect.driver.client import Client

from cerbi.config import REGULATION_TYPES
from cerbi.db.clickhouse import get_clickhouse_client
from cerbi.db.postgres import get_postgres_cursor

QUERIES_DIR: Path = Path(__file__).resolve().parents[3] / "sql" / "queries"


@lru_cache(maxsize=32)
def load_sql(filename: str) -> str:
    """Read and cache a parameterized SQL file from `sql/queries/`."""
    path = QUERIES_DIR / filename
    return path.read_text(encoding="utf-8")


def _query_clickhouse_df(
    filename: str,
    parameters: dict[str, Any] | None = None,
    *,
    client: Client | None = None,
    columns_if_empty: Sequence[str] | None = None,
) -> pd.DataFrame:
    own_client = client is None
    active_client = client if client is not None else get_clickhouse_client()
    try:
        sql = load_sql(filename)
        result = active_client.query(sql, parameters=parameters or {})
        columns = list(result.column_names)
        # clickhouse-connect returns no column names for an empty result set.
        if not columns and not result.result_rows and columns_if_empty:
            columns = list(columns_if_empty)
        return pd.DataFrame(result.result_rows, columns=columns)
    finally:
        if own_client:
            active_client.close()


# ---------------------------------------------------------------------------
# ClickHouse analytical queries (deduplicated via FINAL)
# ---------------------------------------------------------------------------


def get_overview_kpis(*, client: Client | None = None) -> dict[str, Any]:
    """Return deduplicated overview KPIs across official facts, laws, and CDC events."""
    df = _query_clickhouse_df("ch_overview_kpis.sql", client=client)
    if df.empty:
        return {}
    return dict(df.iloc[0].to_dict())


def get_business_registrations(
    start_year: int = 2022,
    end_year: int = 2024,
    *,
    client: Client | None = None,
) -> pd.DataFrame:
    """Return annual new business registration flow records for the given year range."""
    return _query_clickhouse_df(
        "ch_business_registrations.sql",
        parameters={"start_year": int(start_year), "end_year": int(end_year)},
        client=client,
    )


def get_enterprise_stock_by_province(
    year: int | None = None,
    province_code: str | None = None,
    *,
    client: Client | None = None,
) -> pd.DataFrame:
    """Return enterprise stock counts by province joined with `dim_geography`."""
    return _query_clickhouse_df(
        "ch_enterprise_stock_by_province.sql",
        parameters={
            "year": int(year) if year is not None else 0,
            "province_code": (province_code or "").strip(),
        },
        client=client,
    )


def get_sector_enterprises(
    year: int | None = None,
    sector_code: str | None = None,
    *,
    client: Client | None = None,
) -> pd.DataFrame:
    """Return registered enterprises by NSSF sector joined with `dim_sector`."""
    return _query_clickhouse_df(
        "ch_sector_enterprises.sql",
        parameters={
            "year": int(year) if year is not None else 0,
            "sector_code": (sector_code or "").strip(),
        },
        client=client,
    )


def get_fdi_projects(
    year: int | None = None,
    sector_code: str | None = None,
    *,
    client: Client | None = None,
) -> pd.DataFrame:
    """Return approved FDI projects and investment volumes by sector."""
    return _query_clickhouse_df(
        "ch_fdi_projects.sql",
        parameters={
            "year": int(year) if year is not None else 0,
            "sector_code": (sector_code or "").strip(),
        },
        client=client,
    )


REGULATION_COLUMNS: tuple[str, ...] = (
    "regulation_id",
    "title",
    "short_name",
    "category",
    "regulation_type",
    "document_ref",
    "issuing_body",
    "implementing_body",
    "promulgated_date",
    "effective_date",
    "effective_year",
    "summary",
    "compliance_highlights",
    "source_url",
    "status_flag",
    "updated_at",
)


def _normalize_filter_values(values: Iterable[str] | None) -> list[str]:
    """Trim, lower-case, and de-duplicate filter values; drop blanks (order preserved)."""
    normalized: list[str] = []
    for value in values or ():
        cleaned = str(value).strip().lower()
        if cleaned and cleaned not in normalized:
            normalized.append(cleaned)
    return normalized


def get_regulations(
    start_year: int = 2005,
    end_year: int = 2025,
    *,
    keyword: str | None = None,
    regulation_types: Iterable[str] | None = None,
    issuing_bodies: Iterable[str] | None = None,
    client: Client | None = None,
) -> pd.DataFrame:
    """Return curated Cambodian regulations matching the given filters.

    Rows with no effective year are always kept. `regulation_types` and `issuing_bodies`
    match case-insensitively; empty means no filter. `keyword` is a case-insensitive
    substring search across title, short name, and summary.
    """
    low, high = sorted((int(start_year), int(end_year)))
    return _query_clickhouse_df(
        "ch_regulations.sql",
        parameters={
            "start_year": low,
            "end_year": high,
            "keyword": (keyword or "").strip(),
            "regulation_types": _normalize_filter_values(regulation_types),
            "issuing_bodies": _normalize_filter_values(issuing_bodies),
        },
        client=client,
        columns_if_empty=REGULATION_COLUMNS,
    )


def get_regulation_filter_options(*, client: Client | None = None) -> dict[str, Any]:
    """Return Regulation Explorer filter options derived from `dim_regulation`.

    Keys: `regulation_types` (configured types first, then any extra types in the data),
    `issuing_bodies` (sorted), `min_year` / `max_year` (effective-year bounds or `None`),
    and `total` (row count across the full curated range).
    """
    df = get_regulations(start_year=0, end_year=65535, client=client)

    def _distinct(column: str) -> list[str]:
        if df.empty or column not in df.columns:
            return []
        return sorted({str(v).strip() for v in df[column].dropna() if str(v).strip()})

    data_types = _distinct("regulation_type")
    known_lower = {t.lower() for t in REGULATION_TYPES}
    extra_types = [t for t in data_types if t.lower() not in known_lower]

    years = (
        pd.to_numeric(df["effective_year"], errors="coerce").dropna()
        if not df.empty and "effective_year" in df.columns
        else pd.Series(dtype="float64")
    )
    return {
        "regulation_types": [*REGULATION_TYPES, *extra_types],
        "issuing_bodies": _distinct("issuing_body"),
        "min_year": int(years.min()) if not years.empty else None,
        "max_year": int(years.max()) if not years.empty else None,
        "total": len(df),
    }


def get_dim_geography(*, client: Client | None = None) -> pd.DataFrame:
    """Return province codes and names from `dim_geography`."""
    return _query_clickhouse_df("ch_dim_geography.sql", client=client)


def get_dim_sector(*, client: Client | None = None) -> pd.DataFrame:
    """Return sector codes and names per taxonomy from `dim_sector`."""
    return _query_clickhouse_df("ch_dim_sector.sql", client=client)


def get_dim_period(*, client: Client | None = None) -> pd.DataFrame:
    """Return the reporting periods available in `dim_period`."""
    return _query_clickhouse_df("ch_dim_period.sql", client=client)


def get_table_row_count(table: str, *, client: Client | None = None) -> int:
    """Return the `FINAL` row count of a warehouse table, e.g. `analytics.dim_sector`."""
    database, _, name = table.rpartition(".")
    df = _query_clickhouse_df(
        "ch_table_row_count.sql",
        parameters={"database": database or "analytics", "table": name},
        client=client,
    )
    return int(df["row_count"].iloc[0])


def get_table_freshness(table: str, *, client: Client | None = None) -> dict[str, Any]:
    """Return `{"row_count", "last_updated"}` for a warehouse table read with `FINAL`.

    `last_updated` is the newest `updated_at`, or `None` when the table is empty.
    """
    database, _, name = table.rpartition(".")
    df = _query_clickhouse_df(
        "ch_table_freshness.sql",
        parameters={"database": database or "analytics", "table": name},
        client=client,
    )
    row_count = int(df["row_count"].iloc[0]) if not df.empty else 0
    last_updated = df["last_updated"].iloc[0] if not df.empty and row_count else None
    if last_updated is not None and pd.isna(last_updated):
        last_updated = None
    return {"row_count": row_count, "last_updated": last_updated}


def get_cdc_throughput(hours: int = 24, *, client: Client | None = None) -> pd.DataFrame:
    """Return `bucket` (hour start, UTC) and `events` ingested into `cdc_events` per hour."""
    return _query_clickhouse_df(
        "ch_cdc_throughput.sql",
        parameters={"hours": max(1, int(hours))},
        client=client,
        columns_if_empty=("bucket", "events"),
    )


def get_cdc_events_feed(
    limit: int = 100,
    table_name: str | None = None,
    province_code: str | None = None,
    *,
    client: Client | None = None,
) -> pd.DataFrame:
    """Return the most recent deduplicated Debezium CDC events."""
    return _query_clickhouse_df(
        "ch_cdc_events_feed.sql",
        parameters={
            "table_name": (table_name or "").strip(),
            "province_code": (province_code or "").strip(),
            "limit": max(1, int(limit)),
        },
        client=client,
    )


def get_cdc_event_summary(*, client: Client | None = None) -> pd.DataFrame:
    """Return deduplicated CDC event counts grouped by source table and operation."""
    return _query_clickhouse_df("ch_cdc_event_summary.sql", client=client)


CDC_ARRIVAL_COLUMNS: tuple[str, ...] = ("matched_id", "first_ingested_at", "event_rows")


def get_cdc_arrivals_for_ids(
    ids: Iterable[str],
    since: datetime,
    *,
    client: Client | None = None,
) -> pd.DataFrame:
    """Return which PostgreSQL row IDs have reached `analytics.cdc_events`.

    One row per matched ID with its first `ingested_at` and number of CDC rows. An ID
    matches on `event_id` or inside the raw Debezium payload. Unmatched IDs are absent.
    """
    id_list = sorted({str(value).strip().lower() for value in ids if str(value).strip()})
    if not id_list:
        return pd.DataFrame(columns=list(CDC_ARRIVAL_COLUMNS))
    since_utc = since.astimezone(UTC) if since.tzinfo else since.replace(tzinfo=UTC)
    df = _query_clickhouse_df(
        "ch_cdc_simulation_verify.sql",
        parameters={"ids": id_list, "since": since_utc},
        client=client,
    )
    # clickhouse-connect returns no column names when nothing matches.
    return df if not df.empty else pd.DataFrame(columns=list(CDC_ARRIVAL_COLUMNS))


# ---------------------------------------------------------------------------
# PostgreSQL OLTP & operational metadata queries
# ---------------------------------------------------------------------------


def insert_client_submission(
    *,
    province_code: str,
    reporting_period: str,
    submission_type: str,
    isic_section: str | None = None,
    business_count: int | None = None,
    notes: str | None = None,
    source_channel: str = "web_ui",
) -> dict[str, Any]:
    """Insert a validated client submission into PostgreSQL and return the created row."""
    sql = load_sql("pg_insert_client_submission.sql")
    params = {
        "province_code": province_code,
        "isic_section": isic_section,
        "reporting_period": reporting_period,
        "submission_type": submission_type,
        "business_count": business_count,
        "notes": notes,
        "source_channel": source_channel,
    }
    with get_postgres_cursor(commit=True) as cur:
        cur.execute(sql, params)
        row = cur.fetchone()
    return dict(row) if row is not None else {}


def insert_explorer_event(
    *,
    event_type: str,
    dataset_key: str | None = None,
    province_code: str | None = None,
    isic_section: str | None = None,
    reporting_period: str | None = None,
    filters: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Insert an explorer telemetry event into PostgreSQL and return the created row."""
    sql = load_sql("pg_insert_explorer_event.sql")
    params = {
        "event_type": event_type,
        "dataset_key": dataset_key,
        "province_code": province_code,
        "isic_section": isic_section,
        "reporting_period": reporting_period,
        "filters": json.dumps(filters or {}),
    }
    with get_postgres_cursor(commit=True) as cur:
        cur.execute(sql, params)
        row = cur.fetchone()
    return dict(row) if row is not None else {}


def get_pipeline_run_history(
    dataset_name: str | None = None,
    limit: int = 50,
) -> pd.DataFrame:
    """Return recent batch ETL run logs from `application.pipeline_run`."""
    sql = load_sql("pg_pipeline_run_history.sql")
    params = {
        "dataset_name": dataset_name,
        "limit": max(1, int(limit)),
    }
    with get_postgres_cursor() as cur:
        cur.execute(sql, params)
        rows = cur.fetchall()
        columns = [desc.name for desc in cur.description] if cur.description else None
    return pd.DataFrame(rows, columns=columns)


def insert_pipeline_run(
    *,
    dataset_name: str,
    status: str = "RUNNING",
) -> dict[str, Any]:
    """Insert a new `application.pipeline_run` audit row and return the created record."""
    sql = load_sql("pg_insert_pipeline_run.sql")
    params = {
        "dataset_name": dataset_name,
        "status": status,
    }
    with get_postgres_cursor(commit=True) as cur:
        cur.execute(sql, params)
        row = cur.fetchone()
    return dict(row) if row is not None else {}


def update_pipeline_run(
    *,
    run_id: str,
    status: str,
    rows_extracted: int = 0,
    rows_validated: int = 0,
    rows_rejected: int = 0,
    rows_loaded: int = 0,
    finished: bool = False,
    error_message: str | None = None,
) -> dict[str, Any]:
    """Update metrics and status for an existing `application.pipeline_run` row."""
    sql = load_sql("pg_update_pipeline_run.sql")
    params = {
        "run_id": str(run_id),
        "status": status,
        "rows_extracted": max(0, int(rows_extracted)),
        "rows_validated": max(0, int(rows_validated)),
        "rows_rejected": max(0, int(rows_rejected)),
        "rows_loaded": max(0, int(rows_loaded)),
        "finished": bool(finished),
        "error_message": error_message,
    }
    with get_postgres_cursor(commit=True) as cur:
        cur.execute(sql, params)
        row = cur.fetchone()
    return dict(row) if row is not None else {}
