"""Tests for the Admin Data Management page and its helpers.

`cerbi.ui.admin_data` is tested directly. The page (`pages/5_data_management.py`) is rendered
headlessly with Streamlit's AppTest against a mocked query layer, runner, and CDC monitor,
so no ClickHouse, PostgreSQL, or Kafka is needed.
"""

from __future__ import annotations

import ast
import importlib
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest
from test_config import REQUIRED_ENV_VARS

from cerbi.config import DATASET_REGISTRY
from cerbi.db.seed import build_dim_period_rows, read_seed_csv
from cerbi.etl_pipeline.transformers import DimensionLookups

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "src" / "cerbi" / "ui" / "pages" / "5_data_management.py"
PAGES_DIR = PAGE.parent
SEED_DIR = ROOT / "data" / "seed"
NOW = datetime(2026, 12, 22, 4, 0, tzinfo=UTC)

BAD_CSV = (
    b"business_type,period,new_registrations,status_flag\n"
    b"Sole Proprietorship,2023,120,FINAL\n"
    b"Partnership,2023,-5,FINAL\n"
    b"Company,2023,abc,BOGUS\n"
)


@pytest.fixture()
def env(monkeypatch: pytest.MonkeyPatch):
    for key, value in REQUIRED_ENV_VARS.items():
        monkeypatch.setenv(key, value)
    for name in ("cerbi.config", "cerbi.db.queries"):
        if name in sys.modules:
            importlib.reload(sys.modules[name])
        else:
            importlib.import_module(name)
    import streamlit as st

    st.cache_data.clear()
    yield
    st.cache_data.clear()


@pytest.fixture(scope="module")
def lookups() -> DimensionLookups:
    periods = [row[0] for row in build_dim_period_rows(updated_at=NOW)]
    return DimensionLookups.from_frames(
        pd.DataFrame(read_seed_csv("dim_geography.csv", SEED_DIR)),
        pd.DataFrame(read_seed_csv("dim_sector.csv", SEED_DIR)),
        pd.DataFrame({"period_key": periods}),
    )


def _history() -> pd.DataFrame:
    rows = [
        ("r3", "fdi_projects", "FAILED", 3, 3, 0, 0, NOW, NOW, "LoadError: insert failed"),
        ("r2", "fdi_projects", "SUCCESS", 3, 3, 0, 3, NOW.replace(hour=3), NOW.replace(hour=3)),
        ("r1", "regulations", "SUCCESS", 4, 4, 0, 4, NOW.replace(hour=2), NOW.replace(hour=2)),
    ]
    columns = [
        "run_id",
        "dataset_name",
        "status",
        "rows_extracted",
        "rows_validated",
        "rows_rejected",
        "rows_loaded",
        "started_at",
        "finished_at",
        "error_message",
    ]
    return pd.DataFrame([list(r) + [None] * (10 - len(r)) for r in rows], columns=columns)


# ---------------------------------------------------------------------------
# admin_data helpers
# ---------------------------------------------------------------------------


def test_source_table_lists_every_source_with_counts_and_last_sync(env: None) -> None:
    from cerbi.ui import admin_data as admin

    freshness = {key: {"row_count": 5, "last_updated": NOW} for key in DATASET_REGISTRY}
    freshness["enterprise_stock"] = None  # unreadable table
    table = admin.build_source_table(freshness, _history())

    assert list(table["Dataset key"]) == list(DATASET_REGISTRY)
    fdi = table.set_index("Dataset key").loc["fdi_projects"]
    assert fdi["Last run"] == "Failed"
    assert fdi["Last successful sync"] == "2026-12-22 03:00"
    assert fdi["Origin"] == "DataEF API"
    stock = table.set_index("Dataset key").loc["enterprise_stock"]
    assert pd.isna(stock["Warehouse rows"]) and stock["Warehouse updated"] == "N/A"
    assert table.set_index("Dataset key").loc["sector_enterprises", "Last run"] == "Never"
    assert admin.warehouse_total(freshness) == 20
    assert "—" not in table.to_string()


def test_preview_rejects_bad_rows_without_writing_anything(
    env: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cerbi.ui import admin_data as admin

    monkeypatch.chdir(tmp_path)
    preview = admin.preview_upload("business_registrations", BAD_CSV, "bad.csv")

    assert not preview.ok and preview.stage == "source"
    assert (preview.rows_extracted, preview.rows_validated, preview.rows_rejected) == (3, 1, 2)
    frame = admin.failures_frame(preview.failures)
    assert {"new_registrations", "status_flag"} <= set(frame["Column"])
    assert set(frame["Row"]) == {2, 3}
    assert not any(tmp_path.iterdir())  # no raw archive or staging files left behind


def test_preview_catches_unknown_dimension_keys(env: None, lookups: DimensionLookups) -> None:
    from cerbi.ui import admin_data as admin

    content = b"province,period,total_enterprises\nAtlantis,2024,10\n"
    preview = admin.preview_upload(
        "enterprise_stock", content, "stock.csv", lookups_fn=lambda: lookups
    )
    assert not preview.ok and preview.stage == "warehouse"
    assert preview.rows_validated == 1 and "Nothing was loaded" in (preview.error or "")


def test_preview_accepts_valid_regulations_csv(env: None, lookups: DimensionLookups) -> None:
    from cerbi.ui import admin_data as admin

    content = (SEED_DIR / "regulations.csv").read_bytes()
    preview = admin.preview_upload(
        "regulations", content, "regulations.csv", lookups_fn=lambda: lookups
    )
    assert preview.ok
    assert preview.rows_validated == 4 and not preview.sample.empty


def test_preview_refuses_non_csv_and_oversized_files(env: None) -> None:
    from cerbi.ui import admin_data as admin

    assert admin.preview_upload("regulations", b"{}", "data.json").stage == "read"
    big = b"a\n" * (admin.MAX_UPLOAD_BYTES // 2 + 1)
    assert "limit" in (admin.preview_upload("regulations", big, "big.csv").error or "")
    broken = admin.preview_upload("regulations", b"a,a\n1,2\n", "dup.csv")
    assert broken.stage == "read" and "header" in (broken.error or "")


def test_template_matches_source_contract(env: None) -> None:
    from cerbi.ui import admin_data as admin

    header = admin.template_csv("business_registrations").decode().strip()
    assert header == "business_type,period,new_registrations,status_flag"
    assert "compliance_highlights" in admin.template_columns("regulations")


def test_history_frame_shows_errors_and_handles_missing_values(env: None) -> None:
    from cerbi.ui import admin_data as admin

    frame = admin.history_frame(_history())
    assert list(frame["Status"]) == ["Failed", "Success", "Success"]
    assert frame.loc[0, "Error"] == "LoadError: insert failed"
    assert frame.loc[1, "Error"] == ""
    assert frame.loc[0, "Dataset"] == "Approved FDI Projects by Sector"
    assert admin.history_counts(_history()) == {
        "total": 3,
        "SUCCESS": 2,
        "FAILED": 1,
        "RUNNING": 0,
    }
    assert admin.history_frame(pd.DataFrame()).empty


def test_failed_run_is_reported_as_preserving_data(env: None) -> None:
    from cerbi.etl_pipeline.runner import PipelineRunResult, RunStatus
    from cerbi.ui import admin_data as admin

    failed = PipelineRunResult(
        run_id="x",
        dataset_key="fdi_projects",
        target_table="analytics.fact_fdi_projects",
        status=RunStatus.FAILED,
        rows_extracted=3,
        rows_validated=1,
        rows_rejected=2,
        rows_loaded=0,
        raw_path=None,
        started_at=NOW,
        finished_at=NOW,
        duration_seconds=0.2,
        error_message="fdi_projects: 2 of 3 rows rejected",
    )
    assert admin.data_preserved(failed, 3, 3) is True
    assert admin.data_preserved(failed, 3, 0) is False
    assert admin.data_preserved(failed, None, 3) is None
    row = admin.run_result_row(failed, 3, 3)
    assert row["Status"] == "Failed" and row["Loaded"] == 0


def test_short_error_drops_driver_noise() -> None:
    from cerbi.ui import admin_data as admin

    raw = (
        "Debezium Connect unreachable: HTTPConnectionPool(host='localhost', port=8083): "
        "Max retries exceeded (Caused by NewConnectionError(...))"
    )
    assert admin.short_error(raw) == "Debezium Connect unreachable"
    assert len(admin.short_error("x" * 500)) == admin.ERROR_PREVIEW_CHARS
    assert admin.short_error(None) == ""


# ---------------------------------------------------------------------------
# Page (AppTest)
# ---------------------------------------------------------------------------


def _snapshot(offline: bool = True) -> Any:
    from cerbi.cdc import monitor as m

    bad = m.StageStatus.OFFLINE if offline else m.StageStatus.HEALTHY
    return m.CDCHealthSnapshot(
        checked_at=NOW,
        overall_status=m.StageStatus.DEGRADED if offline else m.StageStatus.HEALTHY,
        postgres=m.PostgresStatus(status=m.StageStatus.HEALTHY, reachable=True),
        debezium=m.DebeziumStatus(
            status=bad,
            connector_name="cerbi-postgres-connector",
            connector_state="UNKNOWN" if offline else "RUNNING",
            error="Debezium Connect unreachable: HTTPConnectionPool(...)" if offline else None,
        ),
        kafka=m.KafkaStatus(
            status=bad,
            bootstrap_servers="localhost:9092",
            consumer_group_id="cerbi-cdc-consumer",
            group_state="UNKNOWN" if offline else "STABLE",
            total_lag=0 if offline else 4,
            error="Kafka broker unreachable" if offline else None,
        ),
        consumer=m.ConsumerStatus(
            status=bad,
            state=m.ConsumerState.OFFLINE if offline else m.ConsumerState.ACTIVE,
            consumer_group_id="cerbi-cdc-consumer",
            message="Cannot inspect CDC consumer while Kafka is offline." if offline else "",
        ),
        warehouse=m.WarehouseCDCMetrics(
            status=m.StageStatus.HEALTHY,
            total_events=0 if offline else 6,
            tables=[]
            if offline
            else [
                m.TableCDCMetrics(
                    table_name="client_submission", event_count=6, op_counts={"c": 5, "u": 1}
                )
            ],
        ),
    )


@pytest.fixture()
def page(env: None, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Patch the page's dependencies and record runner calls."""
    from cerbi.cdc import monitor
    from cerbi.db import queries
    from cerbi.etl_pipeline import runner

    state: dict[str, Any] = {"calls": [], "rows": dict.fromkeys(DATASET_REGISTRY, 3)}

    def freshness(table: str) -> dict[str, Any]:
        key = next(k for k, c in DATASET_REGISTRY.items() if c.target_table == table)
        return {"row_count": state["rows"][key], "last_updated": NOW}

    def fake_run(key: str, **kwargs: Any) -> Any:
        state["calls"].append((key, kwargs))
        return runner.PipelineRunResult(
            run_id="run-1",
            dataset_key=key,
            target_table=DATASET_REGISTRY[key].target_table,
            status=runner.RunStatus.FAILED,
            rows_extracted=3,
            rows_validated=1,
            rows_rejected=2,
            rows_loaded=0,
            raw_path=None,
            started_at=NOW,
            finished_at=NOW,
            duration_seconds=0.1,
            error_message=f"{key}: 2 of 3 rows rejected",
        )

    monkeypatch.setattr(queries, "get_table_freshness", freshness)
    monkeypatch.setattr(queries, "get_pipeline_run_history", lambda limit=50: _history())
    monkeypatch.setattr(monitor, "get_cdc_health_snapshot", lambda: _snapshot())
    monkeypatch.setattr(
        queries, "get_cdc_throughput", lambda hours=24: pd.DataFrame(columns=["bucket", "events"])
    )
    monkeypatch.setattr(runner, "run_pipeline", fake_run)
    return state


def _run(at: AppTest | None = None) -> AppTest:
    if at is None:
        from cerbi.ui import auth

        at = AppTest.from_file(str(PAGE), default_timeout=30)
        at.session_state[auth.ADMIN_SESSION_KEY] = "admin"
    return at.run()


def _text(at: AppTest) -> str:
    return "\n".join(m.value for m in at.markdown) + "\n".join(c.value for c in at.caption)


def test_page_shows_health_sources_upload_and_history(page: dict[str, Any]) -> None:
    at = _run()
    assert not at.exception
    text = _text(at)
    for expected in (
        "Admin Data Management",
        "Pipeline and infrastructure health",
        "CDC stream throughput",
        "Configured data sources",
        "CSV upload and validation",
        "Pipeline run history and error log",
        "Debezium Connect unreachable",
        "Degraded",
        "No CDC events in the last 24 hours",
        "Batch sources",
        "1 source failed on the last run",
        "ERROR fdi_projects: LoadError: insert failed",
    ):
        assert expected in text, expected
    for key in DATASET_REGISTRY:  # one Run ETL button per registered source
        assert at.button(key=f"dm_run_{key}").label == "Run ETL"
    assert "—" not in text and "·" not in text
    assert "SUCCESS" not in text.replace("application.pipeline_run", "")  # sentence-case badges
    sidebar = at.sidebar.markdown[0].value
    assert "Admin Operations" in sidebar and "CDC stream: Degraded" in sidebar


def test_run_etl_button_triggers_runner_and_reports_preserved_data(page: dict[str, Any]) -> None:
    at = _run()
    at.button(key="dm_run_fdi_projects").click()
    at = _run(at)
    assert not at.exception
    assert page["calls"] == [("fdi_projects", {"source_path": None, "use_snapshot": True})]
    assert "existing warehouse rows were kept" in "\n".join(s.value for s in at.success)
    outcome = at.dataframe[0].value
    assert outcome.loc[0, "Status"] == "Failed"
    assert outcome.loc[0, "Warehouse rows before"] == outcome.loc[0, "Warehouse rows after"] == 3


def test_run_all_uses_every_registered_pipeline(page: dict[str, Any]) -> None:
    at = _run()
    at.button(key="dm_run_all").click()
    _run(at)
    assert [key for key, _ in page["calls"]] == list(DATASET_REGISTRY)


def test_search_filters_sources_and_history(page: dict[str, Any]) -> None:
    at = _run()
    at.text_input(key="dm_search").set_value("regulation")
    at = _run(at)
    assert not at.exception
    run_buttons = [
        b.key for b in at.button if (b.key or "").startswith("dm_run_") and b.key != "dm_run_all"
    ]
    assert run_buttons == ["dm_run_regulations"]
    text = _text(at)
    assert "Showing 1 of 3 runs matching the search" in text


def test_throughput_chart_renders_when_events_exist(
    page: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    from cerbi.db import queries

    now = pd.Timestamp.now(tz="UTC").floor("h")
    rows = pd.DataFrame({"bucket": [now - pd.Timedelta(hours=2), now], "events": [4, 6]})
    monkeypatch.setattr(queries, "get_cdc_throughput", lambda hours=24: rows)
    at = _run()
    assert not at.exception
    assert len(at.get("plotly_chart")) == 1
    assert "Total: 10 events" in _text(at)


def test_page_survives_postgres_and_cdc_outages(env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    from cerbi.cdc import monitor
    from cerbi.db import queries

    def boom(*args: Any, **kwargs: Any) -> Any:
        raise ConnectionError("connection refused")

    monkeypatch.setattr(queries, "get_table_freshness", boom)
    monkeypatch.setattr(queries, "get_pipeline_run_history", boom)
    monkeypatch.setattr(monitor, "get_cdc_health_snapshot", boom)
    monkeypatch.setattr(queries, "get_cdc_throughput", boom)
    at = _run()
    assert not at.exception
    errors = "\n".join(e.value for e in at.error)
    assert "Run history is unavailable" in errors and "CDC health could not be checked" in errors
    assert "Throughput is unavailable" in errors
    assert "could not be read" in "\n".join(w.value for w in at.warning)


def test_public_pages_do_not_import_admin_or_runner() -> None:
    """Admin controls stay on the Data Management page (docs/rules.md §4)."""
    admin_modules = {"cerbi.etl_pipeline.runner", "cerbi.ui.admin_data", "cerbi.etl_pipeline"}
    for path in PAGES_DIR.glob("*.py"):
        if path == PAGE:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
                imported.update(f"{node.module}.{a.name}" for a in node.names)
            elif isinstance(node, ast.Import):
                imported.update(a.name for a in node.names)
        assert not (imported & admin_modules), f"{path.name} imports admin modules"


def test_admin_page_exposes_no_sql_or_shell() -> None:
    source = PAGE.read_text(encoding="utf-8") + (PAGE.parents[1] / "admin_data.py").read_text(
        encoding="utf-8"
    )
    for forbidden in ("subprocess", "os.system", "st.code(", ".query(", "execute(sql"):
        assert forbidden not in source


def test_health_cells_and_throughput_series(env: None) -> None:
    from cerbi.ui import admin_data as admin

    freshness = {key: {"row_count": 2, "last_updated": NOW} for key in DATASET_REGISTRY}
    cells = admin.health_cells(freshness, _history(), _snapshot())
    by_label = {c.label: c for c in cells}
    assert (
        by_label["ClickHouse"].status == "Healthy" and "10 rows" in by_label["ClickHouse"].caption
    )
    assert by_label["Debezium CDC"].status == "Offline"
    assert by_label["Kafka lag"].value == "N/A"
    assert by_label["Batch sources"].value == "1 / 5" and by_label["Batch sources"].tone == "danger"

    healthy = admin.health_cells(freshness, _history(), _snapshot(offline=False))
    assert {c.label: c.value for c in healthy}["Kafka lag"] == "4 msgs"

    raw = pd.DataFrame({"bucket": [NOW.replace(hour=1), NOW.replace(hour=3)], "events": [5, 7]})
    series = admin.throughput_series(raw, NOW, hours=6)
    assert len(series) == 6 and int(series["events"].sum()) == 12
    # 6 hours ending at 04:00 UTC: 23:00, 00:00, 01:00, 02:00, 03:00, 04:00
    assert list(series["events"]) == [0, 0, 5, 0, 7, 0]


def test_readable_rule_and_search(env: None) -> None:
    from cerbi.ui import admin_data as admin

    assert (
        admin.readable_rule("isin(('FINAL', 'PROVISIONAL'))")
        == "must be one of: FINAL, PROVISIONAL"
    )
    assert admin.readable_rule("must not be negative") == "must not be negative"
    assert admin.search_sources("fdi") == ["fdi_projects"]
    assert admin.search_sources("") == list(DATASET_REGISTRY)
    assert list(admin.search_history(_history(), "r1")["run_id"]) == ["r1"]
    assert list(admin.search_history(_history(), "insert failed")["run_id"]) == ["r3"]


def test_pretty_state_reads_naturally() -> None:
    from cerbi.ui import admin_data as admin

    assert admin.pretty_state("NOT_FOUND") == "Not found"
    assert admin.pretty_state("RUNNING") == "Running"
    assert admin.pretty_state("") == "N/A"
