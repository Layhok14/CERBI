"""Unit tests for SQL query files and the typed query layer in cerbi.db.queries."""

from __future__ import annotations

import importlib
import sys
from contextlib import contextmanager
from unittest.mock import MagicMock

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
    assert len(ch_files) == 8

    for sql_file in ch_files:
        content = sql_file.read_text(encoding="utf-8")
        assert "FINAL" in content, f"{sql_file.name} is missing FINAL deduplication"


def test_all_postgres_queries_use_bound_parameters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queries = _load_queries(monkeypatch)
    pg_files = sorted(queries.QUERIES_DIR.glob("pg_*.sql"))
    assert len(pg_files) == 3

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


def _fake_ch_client(rows: list[tuple], columns: list[str]) -> MagicMock:
    fake_result = MagicMock()
    fake_result.result_rows = rows
    fake_result.column_names = columns
    fake_client = MagicMock()
    fake_client.query.return_value = fake_result
    return fake_client


def test_regulations_sql_filters_are_bound_and_case_insensitive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queries = _load_queries(monkeypatch)
    sql = queries.load_sql("ch_regulations.sql")

    for placeholder in (
        "{start_year:UInt16}",
        "{end_year:UInt16}",
        "{keyword:String}",
        "{regulation_types:Array(String)}",
        "{issuing_bodies:Array(String)}",
    ):
        assert placeholder in sql
    assert "positionCaseInsensitiveUTF8(title" in sql
    assert "positionCaseInsensitiveUTF8(summary" in sql
    assert "lowerUTF8(toString(regulation_type))" in sql
    assert "lowerUTF8(toString(issuing_body))" in sql
    assert "%(" not in sql and "{0}" not in sql


def test_get_regulations_normalizes_filter_parameters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queries = _load_queries(monkeypatch)
    fake_client = _fake_ch_client([], [])

    queries.get_regulations(
        start_year=2023,
        end_year=2019,
        keyword="  Investment ",
        regulation_types=[" LAW ", "Prakas", "law", ""],
        issuing_bodies=["Ministry of Commerce"],
        client=fake_client,
    )
    _, kwargs = fake_client.query.call_args
    assert kwargs["parameters"] == {
        "start_year": 2019,
        "end_year": 2023,
        "keyword": "Investment",
        "regulation_types": ["law", "prakas"],
        "issuing_bodies": ["ministry of commerce"],
    }

    queries.get_regulations(client=fake_client)
    _, kwargs = fake_client.query.call_args
    assert kwargs["parameters"]["keyword"] == ""
    assert kwargs["parameters"]["regulation_types"] == []
    assert kwargs["parameters"]["issuing_bodies"] == []


def test_get_regulations_keeps_columns_on_empty_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    queries = _load_queries(monkeypatch)
    # clickhouse-connect returns no column names when a query matches no rows.
    df = queries.get_regulations(keyword="zzz", client=_fake_ch_client([], []))
    assert df.empty
    assert list(df.columns) == list(queries.REGULATION_COLUMNS)


def test_get_regulation_filter_options(monkeypatch: pytest.MonkeyPatch) -> None:
    queries = _load_queries(monkeypatch)
    columns = ["regulation_id", "regulation_type", "issuing_body", "effective_year"]
    rows = [
        ("A", "Law", "King of the Kingdom of Cambodia", 2005),
        ("B", "Sub-Decree", "Royal Government of Cambodia", 2022),
        ("C", "Royal Decree", "King of the Kingdom of Cambodia", None),
    ]
    options = queries.get_regulation_filter_options(client=_fake_ch_client(rows, columns))

    assert options["regulation_types"] == ["Law", "Sub-Decree", "Prakas", "Royal Decree"]
    assert options["issuing_bodies"] == [
        "King of the Kingdom of Cambodia",
        "Royal Government of Cambodia",
    ]
    assert (options["min_year"], options["max_year"], options["total"]) == (2005, 2022, 3)

    empty = queries.get_regulation_filter_options(client=_fake_ch_client([], []))
    assert empty["regulation_types"] == ["Law", "Sub-Decree", "Prakas"]
    assert empty["issuing_bodies"] == []
    assert empty["min_year"] is None and empty["total"] == 0
