"""End-to-end integration tests for CERBI admin workflows and access separation.

Covers:
1. Navigation and access separation between public client pages and auth-gated admin pages.
2. Full admin lifecycle: trigger batch ETL -> inspect `pipeline_run` history -> upload valid
   and invalid CSVs -> confirm ClickHouse updates, idempotency, and failure isolation.
3. Live CDC health metrics on Admin Health & CDC after `scripts/simulate_clients.py` writes.
4. Layer boundary and security checks across all public and admin UI modules.
"""

from __future__ import annotations

import ast
import importlib
import importlib.util
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pandas as pd
import pytest
from clickhouse_connect.driver.exceptions import DatabaseError
from streamlit.testing.v1 import AppTest
from test_config import REQUIRED_ENV_VARS

from cerbi.cdc import monitor
from cerbi.config import DATASET_REGISTRY
from cerbi.db.seed import build_dim_period_rows, read_seed_csv
from cerbi.etl_pipeline import runner
from cerbi.etl_pipeline.transformers import DimensionLookups
from cerbi.ui import admin_data as admin
from cerbi.ui import auth
from cerbi.ui import components as ui

ROOT = Path(__file__).resolve().parent.parent
MAIN_FILE = ROOT / "main.py"
PAGES_DIR = ROOT / "src" / "cerbi" / "ui" / "pages"
SEED_DIR = ROOT / "data" / "seed"
SIMULATOR_PATH = ROOT / "scripts" / "simulate_clients.py"

PUBLIC_PAGES = (
    "1_overview.py",
    "2_business_explorer.py",
    "3_regulation_explorer.py",
    "4_submit_activity.py",
)
ADMIN_PAGES = (
    "5_data_management.py",
    "6_admin_datasets.py",
    "7_admin_history.py",
)

NOW = datetime(2026, 12, 23, 4, 0, tzinfo=UTC)

# ClickHouse ReplacingMergeTree business keys matching `sql/clickhouse/*.sql`.
TABLE_KEYS: dict[str, tuple[str, ...]] = {
    "analytics.fact_business_registrations": ("period_key",),
    "analytics.fact_enterprise_stock": ("period_key", "province_code"),
    "analytics.fact_sector_enterprises": ("period_key", "sector_code"),
    "analytics.fact_fdi_projects": ("period_key", "sector_code"),
    "analytics.dim_regulation": ("regulation_id",),
}


def _load_module(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class StatefulClickHouse:
    """In-memory ClickHouse stand-in with `ReplacingMergeTree` deduplication semantics."""

    def __init__(self) -> None:
        self.tables: dict[str, dict[tuple[Any, ...], dict[str, Any]]] = {
            table: {} for table in TABLE_KEYS
        }
        self.fail_tables: set[str] = set()
        self.insert_calls: int = 0

    def insert(self, table: str, data: list[list[Any]], column_names: list[str]) -> None:
        self.insert_calls += 1
        if table in self.fail_tables:
            raise DatabaseError(f"Simulated ClickHouse write failure on {table}")
        key_cols = TABLE_KEYS[table]
        store = self.tables.setdefault(table, {})
        for values in data:
            record = dict(zip(column_names, values, strict=True))
            key = tuple(record[col] for col in key_cols)
            store[key] = record

    def frame(self, table: str) -> pd.DataFrame:
        rows = list(self.tables.get(table, {}).values())
        return pd.DataFrame(rows)

    def freshness(self, table: str) -> dict[str, Any]:
        rows = list(self.tables.get(table, {}).values())
        if not rows:
            return {"row_count": 0, "last_updated": None}
        stamps = [row.get("updated_at") for row in rows if row.get("updated_at") is not None]
        return {"row_count": len(rows), "last_updated": max(stamps) if stamps else NOW}

    def close(self) -> None:
        return None


class StatefulPipelineLog:
    """In-memory PostgreSQL `application.pipeline_run` store."""

    def __init__(self) -> None:
        self._seq = 0
        self.rows: dict[str, dict[str, Any]] = {}

    def insert_run(self, *, dataset_name: str, status: str = "RUNNING") -> dict[str, Any]:
        self._seq += 1
        run_id = f"11111111-1111-1111-1111-{self._seq:012d}"
        now = datetime.now(UTC)
        row = {
            "run_id": run_id,
            "dataset_name": dataset_name,
            "status": str(status),
            "rows_extracted": 0,
            "rows_validated": 0,
            "rows_rejected": 0,
            "rows_loaded": 0,
            "started_at": now,
            "finished_at": None,
            "error_message": None,
        }
        self.rows[run_id] = row
        return dict(row)

    def update_run(
        self,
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
        row = self.rows[run_id]
        row.update(
            {
                "status": str(status),
                "rows_extracted": rows_extracted,
                "rows_validated": rows_validated,
                "rows_rejected": rows_rejected,
                "rows_loaded": rows_loaded,
                "finished_at": datetime.now(UTC) if finished else row["finished_at"],
                "error_message": error_message,
            }
        )
        return dict(row)

    def history(self, dataset_name: str | None = None, limit: int = 50) -> pd.DataFrame:
        items = list(self.rows.values())
        if dataset_name:
            items = [item for item in items if item["dataset_name"] == dataset_name]
        items.sort(key=lambda item: item["started_at"], reverse=True)
        return pd.DataFrame(items[:limit])


@pytest.fixture(scope="module")
def seed_lookups() -> DimensionLookups:
    periods = [row[0] for row in build_dim_period_rows(updated_at=NOW)]
    return DimensionLookups.from_frames(
        pd.DataFrame(read_seed_csv("dim_geography.csv", SEED_DIR)),
        pd.DataFrame(read_seed_csv("dim_sector.csv", SEED_DIR)),
        pd.DataFrame({"period_key": periods}),
    )


@pytest.fixture()
def isolated_env(monkeypatch: pytest.MonkeyPatch):
    for key, value in REQUIRED_ENV_VARS.items():
        monkeypatch.setenv(key, value)
    pw_hash = auth.hash_password("AdminPass#2026")
    monkeypatch.setenv("ADMIN_USERNAME", "admin")
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", pw_hash)
    monkeypatch.setenv("ADMIN_PASSWORD", "")
    for name in ("cerbi.config", "cerbi.db.queries"):
        if name in sys.modules:
            importlib.reload(sys.modules[name])
        else:
            importlib.import_module(name)
    import streamlit as st

    st.cache_data.clear()
    yield
    st.cache_data.clear()


# ---------------------------------------------------------------------------
# 1. Navigation & Access Separation
# ---------------------------------------------------------------------------


def test_main_navigation_separates_public_and_admin_groups() -> None:
    app_main = _load_module("cerbi_main_int", MAIN_FILE)
    grouped = app_main.build_navigation_pages(page_factory=lambda path, **kw: {"path": path, **kw})

    assert list(grouped) == ["Explorer", "Operations"]
    assert [p["title"] for p in grouped["Explorer"]] == [
        "Overview",
        "Business Explorer",
        "Regulation Explorer",
        "Submit Activity",
    ]
    assert [p["title"] for p in grouped["Operations"]] == [
        "Admin Portal",
        "Datasets & Uploads",
        "Run History",
    ]
    # Public sidebar exposes Explorer pages plus the gated Admin Portal entry only.
    public_urls = {url for _, items in ui.PUBLIC_NAV_GROUPS for _, _, url in items}
    assert "/admin" in public_urls
    assert "/admin-datasets" not in public_urls
    assert "/admin-history" not in public_urls

    admin_urls = {url for _, items in ui.ADMIN_NAV_GROUPS for _, _, url in items}
    assert {"/admin", "/admin-datasets", "/admin-history", "/"} == admin_urls


@pytest.mark.parametrize("filename", ADMIN_PAGES)
def test_all_admin_pages_enforce_login_gate_and_sign_out(
    isolated_env: None,
    monkeypatch: pytest.MonkeyPatch,
    filename: str,
) -> None:
    from cerbi.db import queries

    monkeypatch.setattr(monitor, "get_cdc_health_snapshot", lambda **kwargs: None)
    monkeypatch.setattr(queries, "get_pipeline_run_history", lambda **kwargs: pd.DataFrame())
    monkeypatch.setattr(queries, "get_table_freshness", lambda *args, **kwargs: None)
    monkeypatch.setattr(queries, "get_cdc_throughput", lambda **kwargs: pd.DataFrame())

    page_path = PAGES_DIR / filename

    # Signed-out visit must stop at the Admin Sign In gate with no admin controls exposed.
    at = AppTest.from_file(str(page_path), default_timeout=30).run()
    assert not at.exception
    markdown = "\n".join(m.value for m in at.markdown)
    button_labels = {b.label for b in at.button}
    assert "Admin Sign In" in markdown
    assert not (button_labels & {"Run all pipelines", "Run ETL", "Load validated rows"})
    assert len(at.get("file_uploader")) == 0

    # Valid credentials unlock the admin page and show Sign out in the sidebar.
    at.text_input(key="admin_login_username").set_value("admin")
    at.text_input(key="admin_login_password").set_value("AdminPass#2026")
    at.button[0].click().run()
    assert not at.exception
    assert at.session_state[auth.ADMIN_SESSION_KEY] == "admin"
    assert any(b.label == "Sign out" for b in at.sidebar.button)
    assert "Admin Sign In" not in "\n".join(m.value for m in at.markdown)

    # Signing out revokes access immediately.
    next(b for b in at.sidebar.button if b.label == "Sign out").click().run()
    assert not at.exception
    assert not at.session_state.get(auth.ADMIN_SESSION_KEY)
    assert "Admin Sign In" in "\n".join(m.value for m in at.markdown)


@pytest.mark.parametrize("filename", PUBLIC_PAGES)
def test_public_client_pages_expose_no_admin_triggers_or_csv_uploads(
    isolated_env: None,
    monkeypatch: pytest.MonkeyPatch,
    filename: str,
) -> None:
    from cerbi.db import queries

    geo = pd.DataFrame(read_seed_csv("dim_geography.csv", SEED_DIR))
    sec = pd.DataFrame(read_seed_csv("dim_sector.csv", SEED_DIR))
    per = pd.DataFrame([{"period_key": "2024", "period_type": "YEAR"}])
    regs = pd.DataFrame(columns=list(queries.REGULATION_COLUMNS))

    monkeypatch.setattr(queries, "get_overview_kpis", lambda **kwargs: {})
    monkeypatch.setattr(queries, "get_business_registrations", lambda **kwargs: pd.DataFrame())
    monkeypatch.setattr(
        queries, "get_enterprise_stock_by_province", lambda **kwargs: pd.DataFrame()
    )
    monkeypatch.setattr(queries, "get_sector_enterprises", lambda **kwargs: pd.DataFrame())
    monkeypatch.setattr(queries, "get_fdi_projects", lambda **kwargs: pd.DataFrame())
    monkeypatch.setattr(queries, "get_regulations", lambda **kwargs: regs)
    monkeypatch.setattr(queries, "get_dim_geography", lambda **kwargs: geo)
    monkeypatch.setattr(queries, "get_dim_sector", lambda **kwargs: sec)
    monkeypatch.setattr(queries, "get_dim_period", lambda **kwargs: per)
    monkeypatch.setattr(queries, "get_cdc_event_summary", lambda **kwargs: pd.DataFrame())
    monkeypatch.setattr(queries, "get_cdc_events_feed", lambda **kwargs: pd.DataFrame())

    page_path = PAGES_DIR / filename
    source = page_path.read_text(encoding="utf-8")

    # Static separation: public pages must not import admin/ETL/monitor modules or upload widgets.
    forbidden_modules = {
        "cerbi.etl_pipeline",
        "cerbi.etl_pipeline.runner",
        "cerbi.ui.admin_data",
        "cerbi.ui.auth",
        "cerbi.cdc.monitor",
    }
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            names = {node.module, *(f"{node.module}.{alias.name}" for alias in node.names)}
            assert not (names & forbidden_modules), f"{filename} imports admin module {names}"
        elif isinstance(node, ast.Import):
            names = {alias.name for alias in node.names}
            assert not (names & forbidden_modules), f"{filename} imports admin module {names}"
    assert "file_uploader" not in source

    # Runtime separation: rendered public page has zero admin buttons or uploaders.
    at = AppTest.from_file(str(page_path), default_timeout=30).run()
    assert not at.exception
    button_labels = {b.label for b in at.button} | {b.label for b in at.sidebar.button}
    assert not (
        button_labels
        & {"Run all pipelines", "Run ETL", "Load validated rows", "Sign out", "Admin Sign In"}
    )
    assert len(at.get("file_uploader")) == 0
    sidebar_md = "\n".join(m.value for m in at.sidebar.markdown)
    assert "Admin Operations" not in sidebar_md
    assert "/admin-datasets" not in sidebar_md
    assert "/admin-history" not in sidebar_md


def test_all_admin_ui_modules_obey_layer_boundaries_and_security_rules() -> None:
    """Admin UI must not contain raw SQL, direct DB/Kafka/HTTP drivers, or shell commands."""
    sql_pattern = re.compile(
        r"\b(SELECT\s+.+\s+FROM|INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM)\b",
        re.IGNORECASE | re.DOTALL,
    )
    forbidden_imports = {
        "requests",
        "confluent_kafka",
        "clickhouse_connect",
        "psycopg",
        "subprocess",
    }
    admin_files = [
        *(PAGES_DIR / name for name in ADMIN_PAGES),
        ROOT / "src" / "cerbi" / "ui" / "admin_data.py",
        ROOT / "src" / "cerbi" / "ui" / "auth.py",
    ]
    for path in admin_files:
        source = path.read_text(encoding="utf-8")
        assert "os.system" not in source, f"shell call in {path.name}"
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                roots = {alias.name.split(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                roots = {node.module.split(".")[0]}
            else:
                roots = set()
            bad = roots & forbidden_imports
            assert not bad, f"{path.name} imports {bad}"
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                assert not sql_pattern.search(node.value), f"raw SQL string in {path.name}"


# ---------------------------------------------------------------------------
# 2. Full Admin Lifecycle: Batch ETL -> History -> Valid/Invalid CSV -> Failure Isolation
# ---------------------------------------------------------------------------


def test_end_to_end_admin_lifecycle_preserves_integrity_across_success_and_failure(
    isolated_env: None,
    tmp_path: Path,
    seed_lookups: DimensionLookups,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from cerbi.db import queries

    warehouse = StatefulClickHouse()
    audit_log = StatefulPipelineLog()
    raw_dir = tmp_path / "raw"

    real_run_pipeline = runner.run_pipeline

    def wired_run_pipeline(
        dataset_key: str,
        *,
        source_path: Path | str | None = None,
        use_snapshot: bool = False,
        **kwargs: Any,
    ) -> runner.PipelineRunResult:
        return real_run_pipeline(
            dataset_key,
            source_path=source_path,
            use_snapshot=use_snapshot,
            raw_dir=raw_dir,
            seed_dir=SEED_DIR,
            clickhouse_client=warehouse,
            lookups=seed_lookups,
            insert_run_fn=audit_log.insert_run,
            update_run_fn=audit_log.update_run,
        )

    monkeypatch.setattr(runner, "run_pipeline", wired_run_pipeline)
    monkeypatch.setattr(queries, "get_table_freshness", warehouse.freshness)
    monkeypatch.setattr(queries, "get_pipeline_run_history", audit_log.history)
    monkeypatch.setattr(
        queries,
        "get_business_registrations",
        lambda **kwargs: warehouse.frame("analytics.fact_business_registrations"),
    )
    monkeypatch.setattr(
        queries,
        "get_regulations",
        lambda **kwargs: warehouse.frame("analytics.dim_regulation"),
    )
    monkeypatch.setattr(
        queries,
        "get_cdc_throughput",
        lambda hours=24: pd.DataFrame(columns=["bucket", "events"]),
    )
    monkeypatch.setattr(monitor, "get_cdc_health_snapshot", lambda: None)

    # Step A: Trigger batch ETL for all 5 official sources from Health & CDC page.
    health_at = AppTest.from_file(str(PAGES_DIR / "5_data_management.py"), default_timeout=30)
    health_at.session_state[auth.ADMIN_SESSION_KEY] = "admin"
    health_at = health_at.run()
    assert not health_at.exception

    health_at.button(key="dm_run_all").click().run()
    assert not health_at.exception

    expected_counts = {
        "analytics.fact_business_registrations": 3,
        "analytics.fact_enterprise_stock": 25,
        "analytics.fact_sector_enterprises": 7,
        "analytics.fact_fdi_projects": 3,
        "analytics.dim_regulation": 4,
    }
    for table, expected in expected_counts.items():
        assert warehouse.freshness(table)["row_count"] == expected
    assert "5 / 5" in "\n".join(m.value for m in health_at.markdown)

    # Re-running a dataset from Datasets & Uploads must be idempotent (counts unchanged).
    datasets_at = AppTest.from_file(str(PAGES_DIR / "6_admin_datasets.py"), default_timeout=30)
    datasets_at.session_state[auth.ADMIN_SESSION_KEY] = "admin"
    datasets_at = datasets_at.run()
    assert not datasets_at.exception
    datasets_at.button(key="adm_ds_run_regulations").click().run()
    assert not datasets_at.exception
    assert warehouse.freshness("analytics.dim_regulation")["row_count"] == 4

    # Step B: Inspect pipeline_run history on Run History page (6 SUCCESS runs, green badges).
    history_at = AppTest.from_file(str(PAGES_DIR / "7_admin_history.py"), default_timeout=30)
    history_at.session_state[auth.ADMIN_SESSION_KEY] = "admin"
    history_at = history_at.run()
    assert not history_at.exception
    hist_md = "\n".join(m.value for m in history_at.markdown)
    assert "#15803D" in hist_md  # Success badge rendered with green semantic tone
    assert "New Business Registration" in hist_md
    assert "Cambodian Business Laws" in hist_md

    # Step C: Invalid CSV upload preview blocks before any archive, audit row, or ClickHouse write.
    runs_before_preview = len(audit_log.rows)
    invalid_csv = (
        b"business_type,period,new_registrations,status_flag\n"
        b"Sole Proprietorship,2025,-42,FINAL\n"
        b"Company,2025,not_a_number,INVALID\n"
    )
    bad_preview = admin.preview_upload(
        "business_registrations",
        invalid_csv,
        "bad_registrations.csv",
        lookups_fn=lambda: seed_lookups,
    )
    assert not bad_preview.ok
    assert bad_preview.stage == "source"
    assert bad_preview.rows_extracted == 2
    assert bad_preview.rows_rejected == 2
    assert len(audit_log.rows) == runs_before_preview
    assert warehouse.freshness("analytics.fact_business_registrations")["row_count"] == 3

    # Unknown dimension key also fails in preview without touching ClickHouse.
    bad_dim_preview = admin.preview_upload(
        "enterprise_stock",
        b"province,period,total_enterprises\nAtlantis,2024,10\n",
        "bad_province.csv",
        lookups_fn=lambda: seed_lookups,
    )
    assert not bad_dim_preview.ok
    assert bad_dim_preview.stage == "warehouse"
    assert warehouse.freshness("analytics.fact_enterprise_stock")["row_count"] == 25

    # Step D: Direct FAILED ETL runs (bad CSV + ClickHouse LoadError) preserve existing rows.
    bad_file = tmp_path / "bad_upload.csv"
    bad_file.write_bytes(invalid_csv)
    failed_val = wired_run_pipeline("business_registrations", source_path=bad_file)
    assert not failed_val.succeeded
    assert failed_val.status == runner.RunStatus.FAILED
    assert failed_val.rows_loaded == 0
    assert failed_val.rows_rejected == 2
    assert warehouse.freshness("analytics.fact_business_registrations")["row_count"] == 3

    warehouse.fail_tables.add("analytics.fact_fdi_projects")
    failed_load = wired_run_pipeline("fdi_projects", use_snapshot=True)
    warehouse.fail_tables.remove("analytics.fact_fdi_projects")
    assert not failed_load.succeeded
    assert failed_load.rows_loaded == 0
    assert "Simulated ClickHouse write failure" in (failed_load.error_message or "")
    assert warehouse.freshness("analytics.fact_fdi_projects")["row_count"] == 3

    # Verify Run History refreshes and highlights FAILED rows in red with error details.
    history_failed_at = AppTest.from_file(str(PAGES_DIR / "7_admin_history.py"), default_timeout=30)
    history_failed_at.session_state[auth.ADMIN_SESSION_KEY] = "admin"
    history_failed_at = history_failed_at.run()
    history_failed_at.button(key="adm_hist_refresh").click().run()
    assert not history_failed_at.exception
    failed_md = "\n".join(m.value for m in history_failed_at.markdown)
    assert 'class="failed"' in failed_md
    assert "#B91C1C" in failed_md  # Danger badge tone on Failed runs
    assert "Simulated ClickHouse write failure" in failed_md

    # Step E: Valid CSV upload passes preview, archives raw CSV, updates ClickHouse, logs SUCCESS.
    valid_csv = (
        b"business_type,period,new_registrations,status_flag\n"
        b"Sole Proprietorship,2025,15200,PROVISIONAL\n"
    )
    good_preview = admin.preview_upload(
        "business_registrations",
        valid_csv,
        "registrations_2025.csv",
        lookups_fn=lambda: seed_lookups,
    )
    assert good_preview.ok
    assert good_preview.rows_extracted == 1
    assert good_preview.rows_validated == 1
    assert good_preview.rows_rejected == 0

    good_file = tmp_path / "registrations_2025.csv"
    good_file.write_bytes(valid_csv)
    loaded = wired_run_pipeline("business_registrations", source_path=good_file)
    assert loaded.succeeded
    assert loaded.rows_loaded == 1
    assert loaded.raw_path is not None and Path(loaded.raw_path).is_file()
    assert warehouse.freshness("analytics.fact_business_registrations")["row_count"] == 4

    # Datasets & Uploads row viewer shows all 4 years including the newly uploaded 2025 row.
    viewer_at = AppTest.from_file(str(PAGES_DIR / "6_admin_datasets.py"), default_timeout=30)
    viewer_at.session_state[auth.ADMIN_SESSION_KEY] = "admin"
    viewer_at = viewer_at.run()
    viewer_at.button(key="adm_ds_view_business_registrations").click().run()
    assert not viewer_at.exception
    assert len(viewer_at.dataframe) == 1
    shown_df = viewer_at.dataframe[0].value
    assert len(shown_df) == 4
    assert 2025 in set(shown_df["year"].tolist())


# ---------------------------------------------------------------------------
# 3. Live CDC Metrics After `scripts/simulate_clients.py`
# ---------------------------------------------------------------------------


def test_admin_cdc_metrics_reflect_simulate_clients_traffic(
    isolated_env: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from cerbi.db import queries

    sim = _load_module("cerbi_simulate_clients_int", SIMULATOR_PATH)
    cdc_events: list[dict[str, Any]] = []
    seq = 0

    def fake_insert(record: Any) -> dict[str, Any]:
        nonlocal seq
        seq += 1
        row_id = f"22222222-2222-2222-2222-{seq:012d}"
        ts = datetime.now(UTC)
        cdc_events.append(
            {
                "event_id": row_id,
                "table_name": record.kind,
                "op": "c",
                "event_ts": ts,
                "ingested_at": ts,
            }
        )
        if record.kind == "client_submission":
            return {"submission_id": row_id, "created_at": ts}
        return {"event_id": row_id, "event_ts": ts}

    def fake_arrivals(ids: Any, since: datetime) -> dict[str, datetime | None]:
        wanted = set(ids)
        return {
            ev["event_id"]: ev["ingested_at"] for ev in cdc_events if ev["event_id"] in wanted
        }

    lines: list[str] = []
    exit_code = sim.main(
        ["--count", "10", "--seed", "42", "--verify"],
        insert_fn=fake_insert,
        arrivals_fn=fake_arrivals,
        sleep=lambda _s: None,
        echo=lines.append,
    )
    assert exit_code == 0
    assert any("PASS: all 10 records reached analytics.cdc_events" in line for line in lines)
    assert len(cdc_events) == 10

    # Aggregate simulated CDC events the same way ClickHouse `ch_cdc_event_summary.sql` does.
    events_df = pd.DataFrame(cdc_events)
    summary_rows = []
    for (table_name, op), group in events_df.groupby(["table_name", "op"]):
        summary_rows.append(
            {
                "table_name": table_name,
                "op": op,
                "event_count": len(group),
                "first_event_ts": group["event_ts"].min(),
                "latest_event_ts": group["event_ts"].max(),
                "latest_ingested_at": group["ingested_at"].max(),
            }
        )
    summary_df = pd.DataFrame(summary_rows)
    hour_bucket = pd.Timestamp.now(tz="UTC").floor("h")
    throughput_df = pd.DataFrame({"bucket": [hour_bucket], "events": [len(cdc_events)]})

    # Build a real CDCHealthSnapshot using monitor.get_cdc_health_snapshot with healthy mocks.
    class FakeResponse:
        status_code = 200

        def json(self) -> dict[str, Any]:
            return {
                "connector": {"state": "RUNNING"},
                "tasks": [{"id": 0, "state": "RUNNING", "worker_id": "connect:8083"}],
            }

    class FakeTP:
        def __init__(self, topic: str, partition: int, offset: int = 0) -> None:
            self.topic = topic
            self.partition = partition
            self.offset = offset

    class FakeKafkaConsumer:
        def list_topics(self, timeout: float = 3.0) -> Any:
            return SimpleNamespace(
                topics={
                    "cerbi.application.client_submission": SimpleNamespace(
                        error=None, partitions={0: object()}
                    ),
                    "cerbi.application.explorer_event": SimpleNamespace(
                        error=None, partitions={0: object()}
                    ),
                }
            )

        def committed(self, tps: list[FakeTP], timeout: float = 3.0) -> list[FakeTP]:
            return [FakeTP(tp.topic, tp.partition, offset=5) for tp in tps]

        def get_watermark_offsets(
            self, tp: FakeTP, timeout: float = 3.0, cached: bool = False
        ) -> tuple[int, int]:
            return (0, 5)

    class FakeKafkaAdmin:
        def describe_consumer_groups(self, groups: list[str], request_timeout: float = 3.0) -> Any:
            desc = SimpleNamespace(state="STABLE", members=[object()])
            fut = SimpleNamespace(result=lambda timeout=3.0: desc)
            return {groups[0]: fut}

    snapshot = monitor.get_cdc_health_snapshot(
        postgres_health_fn=lambda: True,
        http_get=lambda url, timeout=3.0: FakeResponse(),
        kafka_consumer=FakeKafkaConsumer(),
        kafka_admin_client=FakeKafkaAdmin(),
        topic_partition_cls=FakeTP,
        warehouse_summary_fn=lambda: summary_df,
    )
    assert snapshot.overall_status == monitor.StageStatus.HEALTHY
    assert snapshot.kafka.total_lag == 0
    assert snapshot.warehouse.total_events == 10
    assert {t.table_name for t in snapshot.warehouse.tables} == {
        "client_submission",
        "explorer_event",
    }

    # Verify Admin Health & CDC page renders the live metrics, chart, and per-table breakdown.
    monkeypatch.setattr(monitor, "get_cdc_health_snapshot", lambda: snapshot)
    monkeypatch.setattr(queries, "get_cdc_throughput", lambda hours=24: throughput_df)
    monkeypatch.setattr(
        queries,
        "get_table_freshness",
        lambda table: {"row_count": 5, "last_updated": NOW},
    )
    monkeypatch.setattr(queries, "get_pipeline_run_history", lambda limit=50: pd.DataFrame())

    at = AppTest.from_file(str(PAGES_DIR / "5_data_management.py"), default_timeout=30)
    at.session_state[auth.ADMIN_SESSION_KEY] = "admin"
    at = at.run()
    assert not at.exception
    rendered = "\n".join(m.value for m in at.markdown) + "\n".join(c.value for c in at.caption)
    assert "0 msgs" in rendered
    assert "Running" in rendered
    assert "Total: 10 events" in rendered
    assert len(at.get("plotly_chart")) == 1
    assert len(at.dataframe) == 1
    cdc_table = at.dataframe[0].value
    assert set(cdc_table["Table"]) == {"client_submission", "explorer_event"}
    assert int(cdc_table["Events"].sum()) == 10


def test_datasets_page_csv_upload_widget_valid_and_invalid_end_to_end(
    isolated_env: None,
    tmp_path: Path,
    seed_lookups: DimensionLookups,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exercise `6_admin_datasets.py` upload preview, rejection, confirm checkbox, and load."""
    import streamlit as st

    from cerbi.db import queries

    warehouse = StatefulClickHouse()
    audit_log = StatefulPipelineLog()
    raw_dir = tmp_path / "raw"
    real_run_pipeline = runner.run_pipeline
    real_preview_upload = admin.preview_upload

    def wired_run_pipeline(
        dataset_key: str,
        *,
        source_path: Path | str | None = None,
        use_snapshot: bool = False,
        **kwargs: Any,
    ) -> runner.PipelineRunResult:
        return real_run_pipeline(
            dataset_key,
            source_path=source_path,
            use_snapshot=use_snapshot,
            raw_dir=raw_dir,
            seed_dir=SEED_DIR,
            clickhouse_client=warehouse,
            lookups=seed_lookups,
            insert_run_fn=audit_log.insert_run,
            update_run_fn=audit_log.update_run,
        )

    def wired_preview_upload(dataset_key: str, content: bytes, file_name: str) -> Any:
        return real_preview_upload(
            dataset_key,
            content,
            file_name,
            lookups_fn=lambda: seed_lookups,
        )

    monkeypatch.setattr(runner, "run_pipeline", wired_run_pipeline)
    monkeypatch.setattr(admin, "preview_upload", wired_preview_upload)
    monkeypatch.setattr(queries, "get_table_freshness", warehouse.freshness)
    monkeypatch.setattr(queries, "get_pipeline_run_history", audit_log.history)

    # Seed initial snapshot rows so we can confirm invalid upload preserves them.
    assert wired_run_pipeline("business_registrations", use_snapshot=True).succeeded
    assert warehouse.freshness("analytics.fact_business_registrations")["row_count"] == 3

    invalid_csv = (
        b"business_type,period,new_registrations,status_flag\n"
        b"Sole Proprietorship,2025,-99,FINAL\n"
    )
    fake_upload: dict[str, Any] = {
        "file": SimpleNamespace(name="bad.csv", getvalue=lambda: invalid_csv)
    }
    monkeypatch.setattr(st, "file_uploader", lambda *a, **kw: fake_upload["file"])

    # Invalid CSV: shows red validation summary + failures table and hides Load button.
    at_bad = AppTest.from_file(str(PAGES_DIR / "6_admin_datasets.py"), default_timeout=30)
    at_bad.session_state[auth.ADMIN_SESSION_KEY] = "admin"
    at_bad = at_bad.run()
    assert not at_bad.exception
    assert any("break the source contract" in e.value for e in at_bad.error)
    assert not any(b.label == "Load validated rows" for b in at_bad.button)
    assert warehouse.freshness("analytics.fact_business_registrations")["row_count"] == 3

    # Valid CSV: preview succeeds, checkbox enables Load validated rows, click loads ClickHouse.
    valid_csv = (
        b"business_type,period,new_registrations,status_flag\n"
        b"Sole Proprietorship,2025,16400,PROVISIONAL\n"
    )
    fake_upload["file"] = SimpleNamespace(name="valid_2025.csv", getvalue=lambda: valid_csv)

    at_good = AppTest.from_file(str(PAGES_DIR / "6_admin_datasets.py"), default_timeout=30)
    at_good.session_state[auth.ADMIN_SESSION_KEY] = "admin"
    at_good = at_good.run()
    assert not at_good.exception
    assert not at_good.error
    assert at_good.button(key="adm_ds_load").disabled is True

    at_good.checkbox(key="adm_ds_confirm").check().run()
    assert not at_good.exception
    assert at_good.button(key="adm_ds_load").disabled is False

    at_good.button(key="adm_ds_load").click().run()
    assert not at_good.exception
    assert warehouse.freshness("analytics.fact_business_registrations")["row_count"] == 4
    latest_run = audit_log.history(dataset_name="business_registrations", limit=1).iloc[0]
    assert latest_run["status"] == "SUCCESS"
    assert int(latest_run["rows_loaded"]) == 1


def test_admin_execute_handles_postgres_outage_without_traceback(
    isolated_env: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Clicking Run all pipelines while PostgreSQL is unreachable must not crash the UI."""
    from cerbi.db import queries

    def pg_down(*args: Any, **kwargs: Any) -> Any:
        raise ConnectionError("PostgreSQL connection refused")

    monkeypatch.setattr(runner, "run_pipeline", pg_down)
    monkeypatch.setattr(
        queries,
        "get_table_freshness",
        lambda table: {"row_count": 3, "last_updated": NOW},
    )
    monkeypatch.setattr(queries, "get_pipeline_run_history", lambda limit=50: pd.DataFrame())
    monkeypatch.setattr(monitor, "get_cdc_health_snapshot", lambda: None)
    monkeypatch.setattr(
        queries, "get_cdc_throughput", lambda hours=24: pd.DataFrame(columns=["bucket", "events"])
    )

    at = AppTest.from_file(str(PAGES_DIR / "5_data_management.py"), default_timeout=30)
    at.session_state[auth.ADMIN_SESSION_KEY] = "admin"
    at = at.run()
    assert not at.exception

    at.button(key="dm_run_all").click().run()
    assert not at.exception
    assert len(at.dataframe) == 1
    summary = at.dataframe[0].value
    assert len(summary) == len(DATASET_REGISTRY)
    assert set(summary["Status"]) == {"Failed"}
    assert any("existing warehouse rows were kept" in s.value for s in at.success)

