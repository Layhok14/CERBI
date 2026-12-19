"""Unit tests for `scripts/simulate_clients.py` (no database needed: inserts and ClickHouse
checks are replaced with fakes)."""

from __future__ import annotations

import ast
import importlib.util
import json
import random
import re
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "simulate_clients.py"


def _load_script():
    spec = importlib.util.spec_from_file_location("simulate_clients", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["simulate_clients"] = module
    spec.loader.exec_module(module)
    return module


sim = _load_script()
REF = sim.load_reference_data()
CONTEXT = {"provinces": set(REF.provinces), "isic_sections": set(REF.isic_sections)}

# Mirrors the CHECK constraints in sql/postgres/001_init_oltp.sql.
SUBMISSION_TYPES = {"registration_update", "activity_report", "regulatory_feedback"}
EVENT_TYPES = {"filter_query", "indicator_view", "regulation_bookmark", "csv_export"}


class FakeDb:
    """Stands in for the query layer; optionally fails on chosen record numbers."""

    def __init__(self, fail_on: set[int] | None = None) -> None:
        self.calls: list[Any] = []
        self.fail_on = fail_on or set()

    def __call__(self, record: Any) -> dict[str, Any]:
        self.calls.append(record)
        if len(self.calls) in self.fail_on:
            raise ConnectionError("postgres down")
        row_id = uuid.uuid4()
        now = datetime.now(UTC)
        if record.kind == "client_submission":
            return {"submission_id": row_id, "created_at": now}
        return {"event_id": row_id, "event_ts": now}


class Output:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def __call__(self, text: str) -> None:
        self.lines.append(text)

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


def _no_sleep(_: float) -> None:
    return None


# ---------------------------------------------------------------------------
# Reference data & generation
# ---------------------------------------------------------------------------


def test_reference_data_matches_seed_dimensions() -> None:
    assert len(REF.provinces) == 25
    assert all(re.fullmatch(r"KH-\d{1,2}", code) for code in REF.provinces)
    assert "KH-12" in REF.provinces  # Phnom Penh
    assert REF.isic_sections == tuple("ABCDEFGHIJKLMNOPQRS")
    assert set(REF.periods) <= {str(y) for y in range(2005, 2026)} | {
        f"2024-Q{q}" for q in range(1, 5)
    }
    assert REF.regulation_ids


@pytest.mark.parametrize(("count", "share"), [(20, 0.4), (1, 0.4), (7, 0.0), (9, 1.0), (50, 0.5)])
def test_build_plan_returns_exact_count_and_share(count: int, share: float) -> None:
    plan = sim.build_plan(count, random.Random(3), REF, share)
    assert len(plan) == count
    submissions = sum(r.kind == "client_submission" for r in plan)
    assert submissions == round(count * share)


def test_generated_records_satisfy_database_constraints() -> None:
    plan = sim.build_plan(500, random.Random(1), REF)
    for record in plan:
        p = record.payload
        if record.kind == "client_submission":
            assert p.province_code in REF.provinces
            assert p.isic_section in REF.isic_sections
            assert p.submission_type in SUBMISSION_TYPES
            assert p.business_count is None or p.business_count >= 0
            assert p.source_channel == "simulator"
            assert p.notes.startswith("[simulator] ")
            assert sim.PERIOD_RE.fullmatch(p.reporting_period)
        else:
            assert p.event_type in EVENT_TYPES
            assert p.province_code is None or p.province_code in REF.provinces
            assert p.isic_section is None or p.isic_section in REF.isic_sections
            assert p.filters["source"] == "simulator"
            json.dumps(p.filters)  # must serialize to JSONB
            if p.event_type == "regulation_bookmark":
                assert p.dataset_key == "regulations"
                assert p.filters["regulation_id"] in REF.regulation_ids


def test_traffic_is_realistic_phnom_penh_busiest() -> None:
    plan = sim.build_plan(2000, random.Random(5), REF)
    provinces = [r.province_code for r in plan if r.province_code]
    top = max(set(provinces), key=provinces.count)
    assert top == "KH-12"
    assert len(set(provinces)) >= 20  # spread across most provinces


def test_same_seed_gives_same_traffic() -> None:
    first = [r.payload.model_dump() for r in sim.build_plan(30, random.Random(42), REF)]
    second = [r.payload.model_dump() for r in sim.build_plan(30, random.Random(42), REF)]
    assert first == second


@pytest.mark.parametrize(
    "override",
    [
        {"province_code": "KH-99"},
        {"province_code": "Phnom Penh"},
        {"reporting_period": "24"},
        {"submission_type": "complaint"},
        {"business_count": -1},
        {"isic_section": "Z"},
        {"source_channel": "email"},
        {"owner_phone": "012345678"},  # extra fields (possible PII) are rejected
    ],
)
def test_submission_contract_rejects_invalid_values(override: dict[str, Any]) -> None:
    base = {
        "province_code": "KH-12",
        "isic_section": "C",
        "reporting_period": "2024",
        "submission_type": "activity_report",
        "business_count": 3,
    }
    with pytest.raises(ValidationError):
        sim.ClientSubmissionIn.model_validate(base | override, context=CONTEXT)


def test_explorer_event_contract_rejects_unknown_type() -> None:
    with pytest.raises(ValidationError):
        sim.ExplorerEventIn.model_validate({"event_type": "page_click"}, context=CONTEXT)


# ---------------------------------------------------------------------------
# Inserting
# ---------------------------------------------------------------------------


def test_run_inserts_records_ids_and_sleeps_between() -> None:
    plan = sim.build_plan(5, random.Random(2), REF)
    db, out, sleeps = FakeDb(), Output(), []
    summary = sim.run_inserts(plan, interval=0.2, insert_fn=db, sleep=sleeps.append, echo=out)

    assert len(db.calls) == 5 and len(summary.inserted) == 5 and not summary.failed
    assert sleeps == [0.2] * 4  # no pause after the last record
    assert all(r.row_id == r.row_id.lower() for r in summary.inserted)
    assert out.lines[0].startswith("[1/5]")


def test_run_inserts_continues_after_a_failure() -> None:
    plan = sim.build_plan(4, random.Random(2), REF)
    out = Output()
    summary = sim.run_inserts(plan, interval=0, insert_fn=FakeDb(fail_on={2}), echo=out)
    assert len(summary.inserted) == 3 and len(summary.failed) == 1
    assert "FAILED (ConnectionError: postgres down)" in out.text


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def test_cli_inserts_requested_count() -> None:
    db, out = FakeDb(), Output()
    code = sim.main(["--count", "20", "--seed", "1"], insert_fn=db, sleep=_no_sleep, echo=out)
    assert code == sim.EXIT_OK
    assert len(db.calls) == 20
    assert "Inserted 20/20 records; 0 failed." in out.text


def test_cli_dry_run_writes_nothing() -> None:
    db, out = FakeDb(), Output()
    code = sim.main(["--count", "3", "--dry-run"], insert_fn=db, echo=out)
    assert code == sim.EXIT_OK and db.calls == []
    records = [json.loads(line) for line in out.lines[1:]]
    assert len(records) == 3
    assert {r["table"] for r in records} <= {"client_submission", "explorer_event"}


def test_cli_returns_error_code_when_inserts_fail() -> None:
    code = sim.main(["--count", "3"], insert_fn=FakeDb(fail_on={1}), sleep=_no_sleep, echo=Output())
    assert code == sim.EXIT_INSERT_FAILED


@pytest.mark.parametrize(
    "argv",
    [
        ["--count", "0"],
        ["--count", "abc"],
        ["--interval", "-1"],
        ["--submission-share", "1.5"],
        ["--timeout", "0"],
    ],
)
def test_cli_rejects_bad_arguments(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        sim.build_parser().parse_args(argv)
    assert exc.value.code == 2


# ---------------------------------------------------------------------------
# CDC verification
# ---------------------------------------------------------------------------


class FakeClickHouse:
    """Reveals inserted IDs gradually, like a consumer catching up; can drop some IDs."""

    def __init__(self, db: FakeDb, per_poll: int, drop: int = 0, fail_first: bool = False):
        self.db, self.per_poll, self.drop, self.fail_first = db, per_poll, drop, fail_first
        self.polls = 0

    def __call__(self, ids: list[str], since: datetime) -> dict[str, datetime | None]:
        self.polls += 1
        if self.fail_first and self.polls == 1:
            raise ConnectionError("clickhouse restarting")
        available = sorted(ids)[self.drop :]
        visible = available[: self.per_poll * self.polls]
        return {row_id: datetime.now(UTC) for row_id in visible}


def test_verify_passes_when_every_record_arrives() -> None:
    db, out = FakeDb(), Output()
    ch = FakeClickHouse(db, per_poll=7)
    code = sim.main(
        ["--count", "20", "--verify", "--timeout", "30"],
        insert_fn=db,
        arrivals_fn=ch,
        sleep=_no_sleep,
        echo=out,
    )
    assert code == sim.EXIT_OK
    assert "PASS: all 20 records reached analytics.cdc_events (0 dropped)." in out.text
    assert "20/20 events in cdc_events" in out.text


def test_verify_fails_and_lists_dropped_records() -> None:
    db, out = FakeDb(), Output()
    clock = iter(range(0, 1000))
    result = sim.verify_cdc(
        ["a", "b", "c", "d"],
        since=datetime.now(UTC),
        timeout=5,
        arrivals_fn=lambda ids, since: {"a": None, "b": None},
        sleep=_no_sleep,
        clock=lambda: float(next(clock)),
        echo=out,
    )
    assert result.timed_out and result.missing == {"c", "d"}

    code = sim.main(
        ["--count", "10", "--verify", "--timeout", "1", "--poll-interval", "0.01"],
        insert_fn=db,
        arrivals_fn=FakeClickHouse(db, per_poll=100, drop=2),
        sleep=_no_sleep,
        echo=out,
    )
    assert code == sim.EXIT_CDC_INCOMPLETE
    assert "FAIL: 2 of 10 records not in analytics.cdc_events" in out.text
    assert out.text.count("  missing ") == 2


def test_verify_keeps_waiting_through_a_clickhouse_error() -> None:
    db, out = FakeDb(), Output()
    code = sim.main(
        ["--count", "5", "--verify"],
        insert_fn=db,
        arrivals_fn=FakeClickHouse(db, per_poll=5, fail_first=True),
        sleep=_no_sleep,
        echo=out,
    )
    assert code == sim.EXIT_OK
    assert "ClickHouse check failed (ConnectionError" in out.text


def test_latency_uses_postgres_commit_and_clickhouse_ingest_times() -> None:
    plan = sim.build_plan(2, random.Random(1), REF)
    t0 = datetime(2026, 12, 18, 10, 0, tzinfo=UTC)
    summary = sim.RunSummary(
        results=[
            sim.InsertResult(plan[0], row_id="a", created_at=t0),
            sim.InsertResult(plan[1], row_id="b", created_at=t0),
        ]
    )
    verify = sim.VerifyResult(
        expected={"a", "b"},
        found={"a": t0 + timedelta(seconds=0.5), "b": t0 + timedelta(seconds=2)},
        elapsed_seconds=2,
        timed_out=False,
    )
    assert sim.latency_seconds(summary, verify) == [0.5, 2.0]


# ---------------------------------------------------------------------------
# Architecture rules
# ---------------------------------------------------------------------------


def test_script_has_no_raw_sql_and_writes_through_query_layer() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    sql = re.compile(
        r"\b(INSERT\s+INTO|SELECT\s+.+\s+FROM|UPDATE\s+\w+\s+SET|DELETE\s+FROM)\b", re.I
    )
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            assert not sql.search(node.value), "raw SQL string in simulate_clients.py"
    assert "queries.insert_client_submission" in source
    assert "queries.insert_explorer_event" in source
    assert "queries.get_cdc_arrivals_for_ids" in source
    assert "psycopg" not in source and "clickhouse_connect" not in source
