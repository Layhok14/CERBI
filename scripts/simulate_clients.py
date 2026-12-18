"""Generate realistic CERBI client OLTP traffic for live demos and end-to-end CDC checks.

Inserts Pydantic-validated `application.client_submission` and `application.explorer_event`
rows into PostgreSQL through `cerbi.db.queries` (no raw SQL here). Provinces, ISIC sections,
periods, and regulation IDs come from `data/seed/`, so every record matches the ClickHouse
dimensions. With `--verify`, the script then waits until every inserted row has travelled
PostgreSQL WAL -> Debezium -> Kafka -> consumer -> ClickHouse `analytics.cdc_events`.

Examples:
    uv run python scripts/simulate_clients.py --count 20
    uv run python scripts/simulate_clients.py --count 50 --interval 0.2 --verify
    uv run python scripts/simulate_clients.py --count 5 --dry-run --seed 42
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import re
import sys
import time
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator

REPO_ROOT = Path(__file__).resolve().parents[1]
SEED_DIR = REPO_ROOT / "data" / "seed"

SOURCE_CHANNEL = "simulator"
NOTE_PREFIX = "[simulator]"
MAX_COUNT = 10_000

# Exit codes
EXIT_OK = 0
EXIT_INSERT_FAILED = 1
EXIT_CDC_INCOMPLETE = 2
EXIT_INTERRUPTED = 130

# Relative traffic weights: busier economic centres get more activity (default weight 1).
PROVINCE_WEIGHTS: dict[str, int] = {
    "KH-12": 10,  # Phnom Penh
    "KH-17": 4,  # Siem Reap
    "KH-18": 4,  # Preah Sihanouk
    "KH-2": 3,  # Battambang
    "KH-8": 3,  # Kandal
    "KH-3": 2,  # Kampong Cham
}
SECTOR_WEIGHTS: dict[str, int] = {"G": 6, "C": 5, "I": 4, "A": 4, "F": 3, "K": 2, "S": 2}
SUBMISSION_TYPE_WEIGHTS: dict[str, int] = {
    "activity_report": 6,
    "registration_update": 3,
    "regulatory_feedback": 1,
}
EVENT_TYPE_WEIGHTS: dict[str, int] = {
    "filter_query": 6,
    "indicator_view": 4,
    "regulation_bookmark": 1,
    "csv_export": 1,
}
DATASET_KEYS: tuple[str, ...] = (
    "business_registrations",
    "enterprise_stock",
    "sector_enterprises",
    "fdi_projects",
)
# Recent periods are more common, matching how clients use the dashboard.
PERIOD_WEIGHTS: dict[str, int] = {
    "2025": 6,
    "2024": 5,
    "2024-Q4": 4,
    "2024-Q3": 3,
    "2024-Q2": 2,
    "2024-Q1": 2,
    "2023": 3,
    "2022": 2,
    "2021": 1,
    "2020": 1,
}
NOTE_TEMPLATES: dict[str, tuple[str, ...]] = {
    "activity_report": (
        "Quarterly activity report ({sector}).",
        "New outlets opened this period ({sector}).",
        "Seasonal slowdown reported ({sector}).",
    ),
    "registration_update": (
        "Registration details updated after expansion ({sector}).",
        "Business relocated within the province ({sector}).",
    ),
    "regulatory_feedback": (
        "Feedback on licensing steps ({sector}).",
        "Request for clearer guidance on reporting deadlines ({sector}).",
    ),
}

PROVINCE_RE = re.compile(r"^KH-\d{1,2}$")
PERIOD_RE = re.compile(r"^\d{4}(-Q[1-4])?$")


# ---------------------------------------------------------------------------
# Reference data (from data/seed/, matching the ClickHouse dimensions)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ReferenceData:
    provinces: tuple[str, ...]
    isic_sections: tuple[str, ...]
    sector_names: dict[str, str]
    periods: tuple[str, ...]
    regulation_ids: tuple[str, ...]


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return [{k: (v or "").strip() for k, v in row.items()} for row in csv.DictReader(handle)]


def load_reference_data(seed_dir: Path = SEED_DIR) -> ReferenceData:
    """Load provinces, ISIC sections, and regulation IDs from the seed CSVs."""
    provinces = tuple(
        row["province_code"]
        for row in _read_csv(seed_dir / "dim_geography.csv")
        if row.get("is_national", "0") != "1" and row["province_code"]
    )
    sector_names: dict[str, str] = {}
    for row in _read_csv(seed_dir / "dim_sector.csv"):
        if row.get("source_taxonomy", "ISIC") == "ISIC" and row["isic_section"]:
            sector_names[row["isic_section"]] = row["sector_name_en"]
    regulation_ids = tuple(
        row["regulation_id"]
        for row in _read_csv(seed_dir / "regulations.csv")
        if row["regulation_id"]
    )
    if not provinces or not sector_names:
        raise RuntimeError(f"Seed data missing provinces or sectors in {seed_dir}")
    return ReferenceData(
        provinces=provinces,
        isic_sections=tuple(sorted(sector_names)),
        sector_names=sector_names,
        periods=tuple(PERIOD_WEIGHTS),
        regulation_ids=regulation_ids,
    )


# ---------------------------------------------------------------------------
# Pydantic contracts (mirror the PostgreSQL CHECK constraints)
# ---------------------------------------------------------------------------


def _check_known(value: str | None, info: ValidationInfo, key: str) -> str | None:
    known = (info.context or {}).get(key)
    if value is not None and known is not None and value not in known:
        raise ValueError(f"unknown {key[:-1]} {value!r}")
    return value


class ClientSubmissionIn(BaseModel):
    """A client business activity / compliance report (no personal data)."""

    model_config = ConfigDict(extra="forbid")

    province_code: str = Field(min_length=1, max_length=16, pattern=PROVINCE_RE.pattern)
    isic_section: str | None = Field(default=None, max_length=16)
    reporting_period: str = Field(min_length=1, max_length=16, pattern=PERIOD_RE.pattern)
    submission_type: Literal["registration_update", "activity_report", "regulatory_feedback"]
    business_count: int | None = Field(default=None, ge=0, le=100_000)
    notes: str | None = Field(default=None, max_length=500)
    source_channel: Literal["web_ui", "api", "simulator"] = SOURCE_CHANNEL

    @field_validator("province_code")
    @classmethod
    def _known_province(cls, value: str, info: ValidationInfo) -> str:
        return _check_known(value, info, "provinces") or value

    @field_validator("isic_section")
    @classmethod
    def _known_sector(cls, value: str | None, info: ValidationInfo) -> str | None:
        return _check_known(value, info, "isic_sections")


class ExplorerEventIn(BaseModel):
    """A dashboard telemetry event: filter query, indicator view, bookmark, or export."""

    model_config = ConfigDict(extra="forbid")

    event_type: Literal["filter_query", "indicator_view", "regulation_bookmark", "csv_export"]
    dataset_key: str | None = Field(default=None, max_length=64)
    province_code: str | None = Field(default=None, max_length=16, pattern=PROVINCE_RE.pattern)
    isic_section: str | None = Field(default=None, max_length=16)
    reporting_period: str | None = Field(default=None, max_length=16, pattern=PERIOD_RE.pattern)
    filters: dict[str, Any] = Field(default_factory=dict)

    @field_validator("province_code")
    @classmethod
    def _known_province(cls, value: str | None, info: ValidationInfo) -> str | None:
        return _check_known(value, info, "provinces")

    @field_validator("isic_section")
    @classmethod
    def _known_sector(cls, value: str | None, info: ValidationInfo) -> str | None:
        return _check_known(value, info, "isic_sections")


# ---------------------------------------------------------------------------
# Record generation (pure; deterministic with a seeded RNG)
# ---------------------------------------------------------------------------

RecordKind = Literal["client_submission", "explorer_event"]


@dataclass(frozen=True)
class SimulatedRecord:
    kind: RecordKind
    payload: ClientSubmissionIn | ExplorerEventIn

    @property
    def province_code(self) -> str | None:
        return self.payload.province_code


def _weighted(rng: random.Random, options: Sequence[str], weights: dict[str, int]) -> str:
    return rng.choices(list(options), weights=[weights.get(o, 1) for o in options], k=1)[0]


def _validation_context(ref: ReferenceData) -> dict[str, set[str]]:
    return {"provinces": set(ref.provinces), "isic_sections": set(ref.isic_sections)}


def make_submission(rng: random.Random, ref: ReferenceData) -> ClientSubmissionIn:
    province = _weighted(rng, ref.provinces, PROVINCE_WEIGHTS)
    sector = _weighted(rng, ref.isic_sections, SECTOR_WEIGHTS)
    submission_type = _weighted(rng, tuple(SUBMISSION_TYPE_WEIGHTS), SUBMISSION_TYPE_WEIGHTS)
    scale = 40 if province == "KH-12" else 12
    business_count = (
        None
        if submission_type == "regulatory_feedback"
        else max(0, int(rng.expovariate(1 / scale)))
    )
    note = rng.choice(NOTE_TEMPLATES[submission_type]).format(
        sector=ref.sector_names.get(sector, sector).lower()
    )
    return ClientSubmissionIn.model_validate(
        {
            "province_code": province,
            "isic_section": sector,
            "reporting_period": _weighted(rng, ref.periods, PERIOD_WEIGHTS),
            "submission_type": submission_type,
            "business_count": business_count,
            "notes": f"{NOTE_PREFIX} {note}",
            "source_channel": SOURCE_CHANNEL,
        },
        context=_validation_context(ref),
    )


def make_explorer_event(rng: random.Random, ref: ReferenceData) -> ExplorerEventIn:
    event_type = _weighted(rng, tuple(EVENT_TYPE_WEIGHTS), EVENT_TYPE_WEIGHTS)
    province = _weighted(rng, ref.provinces, PROVINCE_WEIGHTS) if rng.random() < 0.8 else None
    sector = _weighted(rng, ref.isic_sections, SECTOR_WEIGHTS) if rng.random() < 0.6 else None
    period = _weighted(rng, ref.periods, PERIOD_WEIGHTS)
    dataset_key: str | None = rng.choice(DATASET_KEYS)

    filters: dict[str, Any] = {"source": SOURCE_CHANNEL}
    if event_type == "filter_query":
        filters |= {"province": province, "sector": sector, "period": period}
    elif event_type == "indicator_view":
        filters |= {"indicator": dataset_key, "chart": rng.choice(["line", "bar", "map"])}
    elif event_type == "csv_export":
        filters |= {"format": "csv", "rows": rng.randint(10, 500)}
    elif event_type == "regulation_bookmark":
        dataset_key = "regulations"
        if ref.regulation_ids:
            filters |= {"regulation_id": rng.choice(ref.regulation_ids)}

    return ExplorerEventIn.model_validate(
        {
            "event_type": event_type,
            "dataset_key": dataset_key,
            "province_code": province,
            "isic_section": sector,
            "reporting_period": period,
            "filters": {k: v for k, v in filters.items() if v is not None},
        },
        context=_validation_context(ref),
    )


def build_plan(
    count: int,
    rng: random.Random,
    ref: ReferenceData,
    submission_share: float = 0.4,
) -> list[SimulatedRecord]:
    """Return exactly `count` validated records, about `submission_share` of them submissions."""
    submissions = round(count * submission_share)
    kinds: list[RecordKind] = ["client_submission"] * submissions + ["explorer_event"] * (
        count - submissions
    )
    rng.shuffle(kinds)
    return [
        SimulatedRecord(kind, make_submission(rng, ref))
        if kind == "client_submission"
        else SimulatedRecord(kind, make_explorer_event(rng, ref))
        for kind in kinds
    ]


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------


@dataclass
class InsertResult:
    record: SimulatedRecord
    row_id: str | None = None
    created_at: datetime | None = None
    error: str | None = None


@dataclass
class RunSummary:
    results: list[InsertResult] = field(default_factory=list)
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    finished_at: datetime | None = None
    interrupted: bool = False

    @property
    def inserted(self) -> list[InsertResult]:
        return [r for r in self.results if r.row_id]

    @property
    def failed(self) -> list[InsertResult]:
        return [r for r in self.results if r.error]


InsertFn = Callable[[SimulatedRecord], dict[str, Any]]


def insert_record(record: SimulatedRecord) -> dict[str, Any]:
    """Write one record through the query layer and return the created row."""
    from cerbi.db import queries

    data = record.payload.model_dump()
    if record.kind == "client_submission":
        return queries.insert_client_submission(**data)
    return queries.insert_explorer_event(**data)


def _row_identity(
    record: SimulatedRecord, row: dict[str, Any]
) -> tuple[str | None, datetime | None]:
    if record.kind == "client_submission":
        row_id, created = row.get("submission_id"), row.get("created_at")
    else:
        row_id, created = row.get("event_id"), row.get("event_ts")
    return (str(row_id).lower() if row_id else None), created


def _describe(record: SimulatedRecord) -> str:
    p = record.payload
    if isinstance(p, ClientSubmissionIn):
        count = "—" if p.business_count is None else p.business_count
        detail = f"{p.submission_type:<19} count={count}"
    else:
        detail = f"{p.event_type:<19} dataset={p.dataset_key or '—'}"
    where = f"{p.province_code or '—':<6} {p.isic_section or '—':<2} {p.reporting_period or '—':<7}"
    return f"{record.kind:<17} {where} {detail}"


def run_inserts(
    plan: Sequence[SimulatedRecord],
    *,
    interval: float,
    insert_fn: InsertFn = insert_record,
    sleep: Callable[[float], None] = time.sleep,
    echo: Callable[[str], None] = print,
) -> RunSummary:
    """Insert records one by one, pausing `interval` seconds between them."""
    summary = RunSummary()
    total = len(plan)
    width = len(str(total))
    try:
        for index, record in enumerate(plan, start=1):
            result = InsertResult(record)
            try:
                result.row_id, result.created_at = _row_identity(record, insert_fn(record))
                if not result.row_id:
                    result.error = "insert returned no row"
            except Exception as exc:  # report and continue: one bad write must not hide the rest
                result.error = f"{type(exc).__name__}: {exc}"
            summary.results.append(result)
            status = f"id={result.row_id}" if result.row_id else f"FAILED ({result.error})"
            echo(f"[{index:>{width}}/{total}] {_describe(record)}  {status}")
            if interval > 0 and index < total:
                sleep(interval)
    except KeyboardInterrupt:
        summary.interrupted = True
        echo("Interrupted — stopping after the records inserted so far.")
    summary.finished_at = datetime.now(UTC)
    return summary


@dataclass
class VerifyResult:
    expected: set[str]
    found: dict[str, datetime | None]
    elapsed_seconds: float
    timed_out: bool

    @property
    def missing(self) -> set[str]:
        return self.expected - set(self.found)


ArrivalFn = Callable[[Sequence[str], datetime], dict[str, datetime | None]]


def fetch_arrivals(ids: Sequence[str], since: datetime) -> dict[str, datetime | None]:
    """Return {row_id: first_ingested_at} for IDs already in ClickHouse `cdc_events`."""
    from cerbi.db import queries

    df = queries.get_cdc_arrivals_for_ids(ids, since)
    return {str(row["matched_id"]).lower(): row["first_ingested_at"] for _, row in df.iterrows()}


def verify_cdc(
    ids: Sequence[str],
    *,
    since: datetime,
    timeout: float,
    poll_interval: float = 1.0,
    arrivals_fn: ArrivalFn = fetch_arrivals,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    echo: Callable[[str], None] = print,
) -> VerifyResult:
    """Poll ClickHouse until every ID appears in `cdc_events` or `timeout` seconds pass."""
    expected = {i.lower() for i in ids}
    start = clock()
    found: dict[str, datetime | None] = {}
    last_reported = -1
    while True:
        try:
            found = {k: v for k, v in arrivals_fn(sorted(expected), since).items() if k in expected}
        except Exception as exc:  # ClickHouse briefly unavailable: keep waiting until timeout
            echo(f"  ClickHouse check failed ({type(exc).__name__}: {exc}); retrying…")
        elapsed = clock() - start
        if len(found) != last_reported:
            echo(f"  {len(found)}/{len(expected)} events in cdc_events after {elapsed:.1f}s")
            last_reported = len(found)
        if len(found) >= len(expected):
            return VerifyResult(expected, found, elapsed, timed_out=False)
        if elapsed >= timeout:
            return VerifyResult(expected, found, elapsed, timed_out=True)
        sleep(poll_interval)


def latency_seconds(summary: RunSummary, verify: VerifyResult) -> list[float]:
    """Seconds from PostgreSQL commit (`created_at`/`event_ts`) to ClickHouse `ingested_at`."""
    created = {r.row_id: r.created_at for r in summary.inserted}
    values: list[float] = []
    for row_id, ingested in verify.found.items():
        start = created.get(row_id)
        if start is None or ingested is None:
            continue
        start_utc = start.astimezone(UTC) if start.tzinfo else start.replace(tzinfo=UTC)
        end_utc = ingested.astimezone(UTC) if ingested.tzinfo else ingested.replace(tzinfo=UTC)
        values.append(max(0.0, (end_utc - start_utc).total_seconds()))
    return sorted(values)


def _percentile(values: Sequence[float], pct: float) -> float:
    index = min(len(values) - 1, max(0, round(pct / 100 * (len(values) - 1))))
    return values[index]


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _positive_int(text: str) -> int:
    value = int(text)
    if not 1 <= value <= MAX_COUNT:
        raise argparse.ArgumentTypeError(f"must be between 1 and {MAX_COUNT}")
    return value


def _non_negative_float(text: str) -> float:
    value = float(text)
    if value < 0:
        raise argparse.ArgumentTypeError("must be 0 or greater")
    return value


def _positive_float(text: str) -> float:
    value = float(text)
    if value <= 0:
        raise argparse.ArgumentTypeError("must be greater than 0")
    return value


def _share(text: str) -> float:
    value = float(text)
    if not 0 <= value <= 1:
        raise argparse.ArgumentTypeError("must be between 0 and 1")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="simulate_clients.py",
        description=(
            "Insert realistic client submissions and explorer events into PostgreSQL "
            "to drive the CERBI CDC pipeline."
        ),
    )
    parser.add_argument(
        "--count", type=_positive_int, default=20, help="records to insert (default 20)"
    )
    parser.add_argument(
        "--interval",
        type=_non_negative_float,
        default=0.0,
        help="seconds between inserts (default 0)",
    )
    parser.add_argument(
        "--submission-share",
        type=_share,
        default=0.4,
        help="share of records that are client submissions; the rest are explorer events (0.4)",
    )
    parser.add_argument("--seed", type=int, default=None, help="random seed for repeatable traffic")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="generate and validate records, print them, write nothing",
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="after inserting, wait until every record appears in ClickHouse analytics.cdc_events",
    )
    parser.add_argument(
        "--timeout", type=_positive_float, default=60.0, help="seconds --verify waits (default 60)"
    )
    parser.add_argument(
        "--poll-interval",
        type=_positive_float,
        default=1.0,
        help="seconds between --verify checks (default 1)",
    )
    return parser


def _print_counts(label: str, plan: Sequence[SimulatedRecord], echo: Callable[[str], None]) -> None:
    kinds = Counter(r.kind for r in plan)
    echo(
        f"{label}: {len(plan)} records "
        f"({kinds['client_submission']} client_submission, "
        f"{kinds['explorer_event']} explorer_event)"
    )


def main(
    argv: Sequence[str] | None = None,
    *,
    insert_fn: InsertFn = insert_record,
    arrivals_fn: ArrivalFn = fetch_arrivals,
    sleep: Callable[[float], None] = time.sleep,
    echo: Callable[[str], None] = print,
) -> int:
    args = build_parser().parse_args(argv)
    rng = random.Random(args.seed)
    ref = load_reference_data()
    plan = build_plan(args.count, rng, ref, args.submission_share)

    if args.dry_run:
        _print_counts("Dry run (nothing written)", plan, echo)
        for record in plan:
            echo(
                json.dumps(
                    {"table": record.kind, **record.payload.model_dump()}, ensure_ascii=False
                )
            )
        return EXIT_OK

    _print_counts("Inserting into PostgreSQL", plan, echo)
    summary = run_inserts(plan, interval=args.interval, insert_fn=insert_fn, sleep=sleep, echo=echo)
    inserted, failed = summary.inserted, summary.failed
    echo(f"\nInserted {len(inserted)}/{len(plan)} records; {len(failed)} failed.")
    if summary.interrupted:
        return EXIT_INTERRUPTED
    if failed:
        return EXIT_INSERT_FAILED
    if not args.verify:
        return EXIT_OK

    echo(f"\nVerifying CDC delivery to analytics.cdc_events (timeout {args.timeout:.0f}s)…")
    since = summary.started_at - timedelta(minutes=5)  # margin for host/container clock skew
    result = verify_cdc(
        [r.row_id for r in inserted if r.row_id],
        since=since,
        timeout=args.timeout,
        poll_interval=args.poll_interval,
        arrivals_fn=arrivals_fn,
        sleep=sleep,
        echo=echo,
    )
    latencies = latency_seconds(summary, result)
    if latencies:
        echo(
            f"End-to-end latency (PostgreSQL commit → ClickHouse ingest): "
            f"p50 {_percentile(latencies, 50):.2f}s, p95 {_percentile(latencies, 95):.2f}s, "
            f"max {latencies[-1]:.2f}s"
        )
    if not result.missing:
        echo(f"PASS: all {len(result.expected)} records reached analytics.cdc_events (0 dropped).")
        return EXIT_OK

    missing = sorted(result.missing)
    echo(
        f"FAIL: {len(missing)} of {len(result.expected)} records not in analytics.cdc_events "
        f"after {result.elapsed_seconds:.0f}s."
    )
    for row_id in missing[:10]:
        echo(f"  missing {row_id}")
    if len(missing) > 10:
        echo(f"  … and {len(missing) - 10} more")
    echo("Check that Debezium is RUNNING and the CDC consumer (cerbi.cdc.consume) is running.")
    return EXIT_CDC_INCOMPLETE


if __name__ == "__main__":
    sys.exit(main())
