"""Unit tests for SQL query files and the typed query layer in cerbi.db.queries."""

from __future__ import annotations

import importlib
import sys
from contextlib import contextmanager
from datetime import UTC, datetime
from unittest.mock import MagicMock

import pandas as pd
import pytest
from test_config import REQUIRED_ENV_VARS


def _load_queries(monkeypatch: pytest.MonkeyPatch):
    for key, value in REQUIRED_ENV_VARS.items():
        monkeypatch.setenv(key, value)
    if "cerbi.config" in sys.modules:
        importlib.reload(sys.modules["cerbi.config"])
    else:
        importlib.import_module("cerbi.config")
    if "cerbi.db.queries" in sys.modules:
        return importlib.reload(sys.modules["cerbi.db.queries"])
    return importlib.import_module("cerbi.db.queries")


def test_all_clickhouse_queries_use_final_deduplication(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queries = _load_queries(monkeypatch)
    ch_files = sorted(queries.QUERIES_DIR.glob("ch_*.sql"))
    assert len(ch_files) == 15

    for sql_file in ch_files:
        content = sql_file.read_text(encoding="utf-8")
        assert "FINAL" in content, f"{sql_file.name} is missing FINAL deduplication"


def test_all_postgres_queries_use_bound_parameters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queries = _load_queries(monkeypatch)
    pg_files = sorted(queries.QUERIES_DIR.glob("pg_*.sql"))
    assert len(pg_files) == 5

    for sql_file in pg_files:
        content = sql_file.read_text(encoding="utf-8")
        assert "%(" in content, f"{sql_file.name} should use %(param)s placeholders"


def test_clickhouse_query_helpers_bind_parameters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queries = _load_queries(monkeypatch)
    fake_result = MagicMock()
    fake_result.result_rows = [(4,)]
    fake_result.column_names = ["regulation_count"]

    fake_client = MagicMock()
    fake_client.query.return_value = fake_result

    kpis = queries.get_overview_kpis(client=fake_client)
    assert kpis == {"regulation_count": 4}
    fake_client.close.assert_not_called()

    queries.get_enterprise_stock_by_province(year=2024, province_code="KH-12", client=fake_client)
    _, kwargs = fake_client.query.call_args
    assert kwargs["parameters"] == {"year": 2024, "province_code": "KH-12"}

    queries.get_cdc_events_feed(limit=0, table_name="client_submission", client=fake_client)
    _, kwargs = fake_client.query.call_args
    assert kwargs["parameters"]["limit"] == 1
    assert kwargs["parameters"]["table_name"] == "client_submission"


def test_postgres_query_helpers_bind_parameters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queries = _load_queries(monkeypatch)
    fake_cursor = MagicMock()
    fake_cursor.fetchone.return_value = {"submission_id": "abc", "province_code": "KH-12"}
    fake_cursor.fetchall.return_value = [
        {"run_id": "r1", "dataset_name": "regulations", "status": "SUCCESS"}
    ]
    fake_cursor.description = None

    @contextmanager
    def fake_get_cursor(*, commit: bool = False):
        yield fake_cursor

    monkeypatch.setattr(queries, "get_postgres_cursor", fake_get_cursor)

    created = queries.insert_client_submission(
        province_code="KH-12",
        reporting_period="2024",
        submission_type="activity_report",
        business_count=5,
    )
    assert created["province_code"] == "KH-12"

    event = queries.insert_explorer_event(
        event_type="filter_query",
        dataset_key="enterprise_stock",
        filters={"year": 2024},
    )
    assert event["province_code"] == "KH-12"

    history_df = queries.get_pipeline_run_history(dataset_name="regulations", limit=10)
    assert len(history_df) == 1
    assert history_df.iloc[0]["status"] == "SUCCESS"

    empty_desc_col = MagicMock()
    empty_desc_col.name = "run_id"
    empty_status_col = MagicMock()
    empty_status_col.name = "status"
    fake_cursor.fetchall.return_value = []
    fake_cursor.description = [empty_desc_col, empty_status_col]

    empty_df = queries.get_pipeline_run_history(limit=10)
    assert empty_df.empty
    assert list(empty_df.columns) == ["run_id", "status"]

    fake_cursor.fetchone.return_value = {
        "run_id": "11111111-1111-1111-1111-111111111111",
        "dataset_name": "enterprise_stock",
        "status": "RUNNING",
    }
    started = queries.insert_pipeline_run(dataset_name="enterprise_stock")
    assert started["status"] == "RUNNING"

    fake_cursor.fetchone.return_value = {
        "run_id": "11111111-1111-1111-1111-111111111111",
        "dataset_name": "enterprise_stock",
        "status": "SUCCESS",
        "rows_loaded": 25,
    }
    updated = queries.update_pipeline_run(
        run_id="11111111-1111-1111-1111-111111111111",
        status="SUCCESS",
        rows_extracted=25,
        rows_validated=25,
        rows_rejected=0,
        rows_loaded=25,
        finished=True,
    )
    assert updated["status"] == "SUCCESS"
    assert updated["rows_loaded"] == 25


def test_get_cdc_arrivals_for_ids_binds_parameters(monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import UTC, datetime, timedelta, timezone

    queries = _load_queries(monkeypatch)
    fake_result = MagicMock()
    fake_result.result_rows = [("abc", datetime(2026, 12, 18, tzinfo=UTC), 1)]
    fake_result.column_names = ["matched_id", "first_ingested_at", "event_rows"]
    fake_client = MagicMock()
    fake_client.query.return_value = fake_result

    since = datetime(2026, 12, 18, 17, 0, tzinfo=timezone(timedelta(hours=7)))
    df = queries.get_cdc_arrivals_for_ids([" ABC ", "abc", "", "def"], since, client=fake_client)

    sql, kwargs = fake_client.query.call_args.args[0], fake_client.query.call_args.kwargs
    assert "{ids:Array(String)}" in sql and "FROM analytics.cdc_events FINAL" in sql
    assert kwargs["parameters"]["ids"] == ["abc", "def"]
    assert kwargs["parameters"]["since"] == datetime(2026, 12, 18, 10, 0, tzinfo=UTC)
    assert list(df["matched_id"]) == ["abc"]


def test_get_cdc_arrivals_for_ids_handles_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import UTC, datetime

    queries = _load_queries(monkeypatch)
    fake_result = MagicMock()
    fake_result.result_rows = []
    fake_result.column_names = []  # clickhouse-connect returns no names when nothing matches
    fake_client = MagicMock()
    fake_client.query.return_value = fake_result

    df = queries.get_cdc_arrivals_for_ids(["abc"], datetime.now(UTC), client=fake_client)
    assert df.empty and list(df.columns) == list(queries.CDC_ARRIVAL_COLUMNS)

    no_ids = queries.get_cdc_arrivals_for_ids([], datetime.now(UTC), client=fake_client)
    assert no_ids.empty and fake_client.query.call_count == 1


def test_table_row_count_binds_database_and_table(monkeypatch: pytest.MonkeyPatch) -> None:
    queries = _load_queries(monkeypatch)
    fake_result = MagicMock(result_rows=[(29,)], column_names=["row_count"])
    fake_client = MagicMock()
    fake_client.query.return_value = fake_result

    assert queries.get_table_row_count("analytics.dim_sector", client=fake_client) == 29
    _, kwargs = fake_client.query.call_args
    assert kwargs["parameters"] == {"database": "analytics", "table": "dim_sector"}


def test_table_freshness_binds_identifiers_and_handles_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queries = _load_queries(monkeypatch)
    stamp = datetime(2026, 12, 22, 4, 0, tzinfo=UTC)
    fake_client = MagicMock()
    fake_client.query.return_value = MagicMock(
        result_rows=[(25, stamp)], column_names=["row_count", "last_updated"]
    )

    fresh = queries.get_table_freshness("analytics.fact_enterprise_stock", client=fake_client)
    assert fresh["row_count"] == 25
    assert pd.Timestamp(fresh["last_updated"]) == pd.Timestamp(stamp)
    _, kwargs = fake_client.query.call_args
    assert kwargs["parameters"] == {"database": "analytics", "table": "fact_enterprise_stock"}

    fake_client.query.return_value = MagicMock(
        result_rows=[(0, datetime(1970, 1, 1, tzinfo=UTC))],
        column_names=["row_count", "last_updated"],
    )
    empty = queries.get_table_freshness("analytics.fact_fdi_projects", client=fake_client)
    assert empty == {"row_count": 0, "last_updated": None}


def test_cdc_throughput_binds_hours_and_keeps_columns_when_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queries = _load_queries(monkeypatch)
    fake_client = MagicMock()
    fake_client.query.return_value = MagicMock(result_rows=[], column_names=[])

    df = queries.get_cdc_throughput(hours=0, client=fake_client)
    assert list(df.columns) == ["bucket", "events"] and df.empty
    _, kwargs = fake_client.query.call_args
    assert kwargs["parameters"] == {"hours": 1}
