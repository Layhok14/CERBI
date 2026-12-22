"""Offline integration and unit tests for the batch ETL orchestrator (cerbi.etl_pipeline.runner)."""

from __future__ import annotations

import ast
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pandas as pd
import pytest
from clickhouse_connect.driver.exceptions import DatabaseError

from cerbi.db.seed import build_dim_period_rows, read_seed_csv
from cerbi.etl_pipeline import runner
from cerbi.etl_pipeline.transformers import DimensionLookups

ROOT = Path(__file__).resolve().parent.parent
SEED_DIR = ROOT / "data" / "seed"
RUNNER_PATH = ROOT / "src" / "cerbi" / "etl_pipeline" / "runner.py"
NOW = datetime(2026, 12, 21, tzinfo=UTC)


@pytest.fixture(scope="module")
def seed_lookups() -> DimensionLookups:
    periods = [row[0] for row in build_dim_period_rows(updated_at=NOW)]
    return DimensionLookups.from_frames(
        pd.DataFrame(read_seed_csv("dim_geography.csv", SEED_DIR)),
        pd.DataFrame(read_seed_csv("dim_sector.csv", SEED_DIR)),
        pd.DataFrame({"period_key": periods}),
    )


class FakeAuditLog:
    """In-memory stand-in for PostgreSQL `application.pipeline_run` insert/update calls."""

    def __init__(self) -> None:
        self.runs: dict[str, dict[str, Any]] = {}
        self.history: list[dict[str, Any]] = []
        self._seq = 0

    def insert_run(self, *, dataset_name: str, status: str = "RUNNING") -> dict[str, Any]:
        self._seq += 1
        run_id = f"00000000-0000-0000-0000-{self._seq:012d}"
        row = {
            "run_id": run_id,
            "dataset_name": dataset_name,
            "status": str(status),
            "rows_extracted": 0,
            "rows_validated": 0,
            "rows_rejected": 0,
            "rows_loaded": 0,
            "finished": False,
            "error_message": None,
        }
        self.runs[run_id] = dict(row)
        self.history.append({"op": "insert", **row})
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
        row = self.runs[run_id]
        row.update(
            {
                "status": str(status),
                "rows_extracted": rows_extracted,
                "rows_validated": rows_validated,
                "rows_rejected": rows_rejected,
                "rows_loaded": rows_loaded,
                "finished": finished,
                "error_message": error_message,
            }
        )
        self.history.append({"op": "update", **row})
        return dict(row)


# ---------------------------------------------------------------------------
# End-to-end execution across all 5 official datasets
# ---------------------------------------------------------------------------


def test_run_all_pipelines_executes_all_five_official_sources(
    tmp_path: Path,
    seed_lookups: DimensionLookups,
) -> None:
    audit = FakeAuditLog()
    fake_ch = MagicMock()

    results = runner.run_all_pipelines(
        use_snapshot=True,
        raw_dir=tmp_path / "raw",
        seed_dir=SEED_DIR,
        clickhouse_client=fake_ch,
        lookups=seed_lookups,
        insert_run_fn=audit.insert_run,
        update_run_fn=audit.update_run,
    )

    assert len(results) == 5
    by_key = {res.dataset_key: res for res in results}
    assert all(res.succeeded for res in results)
    assert by_key["business_registrations"].rows_loaded == 3
    assert by_key["enterprise_stock"].rows_loaded == 25
    assert by_key["sector_enterprises"].rows_loaded == 7
    assert by_key["fdi_projects"].rows_loaded == 3
    assert by_key["regulations"].rows_loaded == 4

    # Every dataset wrote an immutable raw archive and an idempotent ClickHouse insert.
    assert fake_ch.insert.call_count == 5
    for res in results:
        assert res.run_id is not None
        assert res.raw_path is not None and Path(res.raw_path).is_file()
        persisted = audit.runs[res.run_id]
        assert persisted["status"] == "SUCCESS"
        assert persisted["finished"] is True
        assert persisted["rows_loaded"] == res.rows_loaded
        assert persisted["error_message"] is None

    # Re-running produces identical loaded counts (idempotent orchestrator).
    rerun = runner.run_pipeline(
        "regulations",
        use_snapshot=True,
        raw_dir=tmp_path / "raw",
        seed_dir=SEED_DIR,
        clickhouse_client=fake_ch,
        lookups=seed_lookups,
        insert_run_fn=audit.insert_run,
        update_run_fn=audit.update_run,
    )
    assert rerun.succeeded and rerun.rows_loaded == 4


def test_run_pipeline_with_admin_uploaded_csv(
    tmp_path: Path,
    seed_lookups: DimensionLookups,
) -> None:
    upload_csv = tmp_path / "registrations_upload.csv"
    upload_csv.write_text(
        "year,business_type,new_registrations\n"
        "2022,Sole Proprietorship,12000\n"
        "2023,Sole Proprietorship,14500\n",
        encoding="utf-8",
    )
    audit = FakeAuditLog()
    fake_ch = MagicMock()

    result = runner.run_pipeline(
        "business_registrations",
        source_path=upload_csv,
        raw_dir=tmp_path / "raw",
        clickhouse_client=fake_ch,
        lookups=seed_lookups,
        insert_run_fn=audit.insert_run,
        update_run_fn=audit.update_run,
    )

    assert result.succeeded
    assert result.rows_extracted == 2
    assert result.rows_validated == 2
    assert result.rows_rejected == 0
    assert result.rows_loaded == 2
    assert result.target_table == "analytics.fact_business_registrations"
    assert fake_ch.insert.call_count == 1

    # Audit log recorded RUNNING -> extract -> validate -> SUCCESS transitions.
    statuses = [entry["status"] for entry in audit.history]
    assert statuses[0] == "RUNNING"
    assert statuses[-1] == "SUCCESS"


# ---------------------------------------------------------------------------
# Failure isolation & audit logging
# ---------------------------------------------------------------------------


def test_validation_failure_leaves_clickhouse_untouched_and_logs_rejected_rows(
    tmp_path: Path,
    seed_lookups: DimensionLookups,
) -> None:
    bad_csv = tmp_path / "bad_registrations.csv"
    bad_csv.write_text(
        "year,business_type,new_registrations\n"
        "2022,Sole Proprietorship,1000\n"
        "2023,Sole Proprietorship,-50\n",
        encoding="utf-8",
    )
    audit = FakeAuditLog()
    fake_ch = MagicMock()

    result = runner.run_pipeline(
        "business_registrations",
        source_path=bad_csv,
        raw_dir=tmp_path / "raw",
        clickhouse_client=fake_ch,
        lookups=seed_lookups,
        insert_run_fn=audit.insert_run,
        update_run_fn=audit.update_run,
    )

    assert not result.succeeded
    assert result.status == runner.RunStatus.FAILED
    assert result.rows_extracted == 2
    assert result.rows_validated == 1
    assert result.rows_rejected == 1
    assert result.rows_loaded == 0
    assert result.error_message is not None and "rejected" in result.error_message
    fake_ch.insert.assert_not_called()

    persisted = audit.runs[result.run_id]
    assert persisted["status"] == "FAILED"
    assert persisted["finished"] is True
    assert persisted["rows_rejected"] == 1
    assert persisted["rows_loaded"] == 0
    assert persisted["error_message"] == result.error_message


def test_extraction_failure_records_failed_run_with_zero_counts(
    tmp_path: Path,
    seed_lookups: DimensionLookups,
) -> None:
    audit = FakeAuditLog()
    fake_ch = MagicMock()

    result = runner.run_pipeline(
        "enterprise_stock",
        source_path=tmp_path / "missing.xlsx",
        raw_dir=tmp_path / "raw",
        clickhouse_client=fake_ch,
        lookups=seed_lookups,
        insert_run_fn=audit.insert_run,
        update_run_fn=audit.update_run,
    )

    assert result.status == runner.RunStatus.FAILED
    assert result.rows_extracted == 0
    assert result.rows_validated == 0
    assert result.rows_rejected == 0
    assert result.rows_loaded == 0
    assert "Unsupported file type" in (result.error_message or "")
    fake_ch.insert.assert_not_called()
    assert audit.runs[result.run_id]["status"] == "FAILED"


def test_transform_unknown_dimension_failure_preserves_clickhouse(
    tmp_path: Path,
    seed_lookups: DimensionLookups,
) -> None:
    bad_province_csv = tmp_path / "unknown_province.csv"
    bad_province_csv.write_text(
        "year,province,total_enterprises\n2024,Atlantis,500\n",
        encoding="utf-8",
    )
    audit = FakeAuditLog()
    fake_ch = MagicMock()

    result = runner.run_pipeline(
        "enterprise_stock",
        source_path=bad_province_csv,
        raw_dir=tmp_path / "raw",
        clickhouse_client=fake_ch,
        lookups=seed_lookups,
        insert_run_fn=audit.insert_run,
        update_run_fn=audit.update_run,
    )

    assert result.status == runner.RunStatus.FAILED
    assert result.rows_extracted == 1
    assert result.rows_validated == 1
    assert result.rows_loaded == 0
    assert "Atlantis" in (result.error_message or "")
    fake_ch.insert.assert_not_called()


def test_load_failure_records_failed_status_and_error_message(
    tmp_path: Path,
    seed_lookups: DimensionLookups,
) -> None:
    audit = FakeAuditLog()
    fake_ch = MagicMock()
    fake_ch.insert.side_effect = DatabaseError("ClickHouse disk full")

    result = runner.run_pipeline(
        "business_registrations",
        use_snapshot=True,
        raw_dir=tmp_path / "raw",
        seed_dir=SEED_DIR,
        clickhouse_client=fake_ch,
        lookups=seed_lookups,
        insert_run_fn=audit.insert_run,
        update_run_fn=audit.update_run,
    )

    assert result.status == runner.RunStatus.FAILED
    assert result.rows_extracted == 12
    assert result.rows_validated == 12
    assert result.rows_loaded == 0
    assert "ClickHouse disk full" in (result.error_message or "")
    assert audit.runs[result.run_id]["status"] == "FAILED"


def test_unknown_dataset_key_raises_value_error() -> None:
    with pytest.raises(ValueError, match="Unknown dataset_key"):
        runner.run_pipeline("nonexistent_dataset")


# ---------------------------------------------------------------------------
# CLI & architecture boundary checks
# ---------------------------------------------------------------------------


def test_cli_json_output_and_file_validation(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake_result = runner.PipelineRunResult(
        run_id="r-1",
        dataset_key="regulations",
        target_table="analytics.dim_regulation",
        status=runner.RunStatus.SUCCESS,
        rows_extracted=4,
        rows_validated=4,
        rows_rejected=0,
        rows_loaded=4,
        started_at=NOW,
        finished_at=NOW,
        duration_seconds=0.12,
    )
    monkeypatch.setattr(runner, "run_all_pipelines", lambda *a, **kw: [fake_result])

    exit_code = runner.main(["regulations", "--snapshot", "--json"])
    assert exit_code == 0
    parsed = json.loads(capsys.readouterr().out)
    assert len(parsed) == 1
    assert parsed[0]["dataset_key"] == "regulations"
    assert parsed[0]["status"] == "SUCCESS"

    # --file without exactly one dataset key exits with argparse error code 2.
    with pytest.raises(SystemExit) as exc:
        runner.main(["--file", "upload.csv"])
    assert exc.value.code == 2


def test_runner_has_no_raw_sql_and_uses_query_layer() -> None:
    source = RUNNER_PATH.read_text(encoding="utf-8")
    sql_pattern = re.compile(
        r"\b(SELECT\s+.+\s+FROM|INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM)\b",
        re.IGNORECASE,
    )
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            assert not sql_pattern.search(node.value), "raw SQL string found in runner.py"
    assert "queries.insert_pipeline_run" in source
    assert "queries.update_pipeline_run" in source
