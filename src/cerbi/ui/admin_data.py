"""Pure helpers behind the Admin Data Management page (`pages/5_data_management.py`).

Everything here is plain Python and pandas so it can be unit tested without Streamlit,
ClickHouse, or PostgreSQL. The page only calls these helpers, the query layer
(`cerbi.db.queries`), the batch runner (`cerbi.etl_pipeline.runner`), and the CDC monitor
(`cerbi.cdc.monitor`). No raw SQL or shell commands are exposed in the UI (docs/rules.md §4).
"""

from __future__ import annotations

import io
import re
import tempfile
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

import pandas as pd

from cerbi.config import DATASET_REGISTRY, DatasetConfig, SourceType
from cerbi.etl_pipeline.errors import EtlError
from cerbi.etl_pipeline.extractors.csv_loader import CSVLoader
from cerbi.etl_pipeline.transformers import TRANSFORMERS
from cerbi.etl_pipeline.transformers.lookups import DimensionLookups
from cerbi.etl_pipeline.validators import (
    SOURCE_SCHEMAS,
    DataValidationError,
    ValidationFailure,
    build_output_schema,
    validate_output,
    validate_source,
)

MISSING_VALUE: Final[str] = "N/A"
MISSING_TEXT: Final[str] = "Not recorded"
MAX_UPLOAD_BYTES: Final[int] = 5 * 1024 * 1024
MAX_FAILURES_SHOWN: Final[int] = 200
ERROR_PREVIEW_CHARS: Final[int] = 180
TABLE_TIME_FORMAT: Final[str] = "%Y-%m-%d %H:%M"
HEALTH_CAPTION_CHARS: Final[int] = 140

# pipeline_run.status / StageStatus -> badge tone used by `cerbi.ui.components`.
RUN_STATUS_TONES: Final[dict[str, str]] = {
    "SUCCESS": "success",
    "RUNNING": "info",
    "PARTIAL": "warning",
    "FAILED": "danger",
}
STAGE_STATUS_TONES: Final[dict[str, str]] = {
    "HEALTHY": "success",
    "DEGRADED": "warning",
    "OFFLINE": "danger",
}
STAGE_STATUS_LABELS: Final[dict[str, str]] = {
    "HEALTHY": "Healthy",
    "DEGRADED": "Degraded",
    "OFFLINE": "Offline",
}
RUN_STATUS_LABELS: Final[dict[str, str]] = {
    "SUCCESS": "Success",
    "RUNNING": "Running",
    "PARTIAL": "Partial",
    "FAILED": "Failed",
}


# ---------------------------------------------------------------------------
# Formatting
# ---------------------------------------------------------------------------


def is_missing(value: Any) -> bool:
    if value is None:
        return True
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False


def format_timestamp(
    value: Any, empty: str = MISSING_TEXT, *, fmt: str = "%Y-%m-%d %H:%M UTC"
) -> str:
    """Format a timestamp in UTC (default `YYYY-MM-DD HH:MM UTC`); missing becomes `empty`."""
    if is_missing(value):
        return empty
    try:
        stamp = pd.Timestamp(value)
    except (TypeError, ValueError):
        return empty
    if stamp.tzinfo is None:
        stamp = stamp.tz_localize(UTC)
    return stamp.tz_convert(UTC).strftime(fmt)


def format_count(value: Any) -> str:
    if is_missing(value):
        return MISSING_VALUE
    try:
        return f"{int(value):,}"
    except (TypeError, ValueError):
        return MISSING_VALUE


def format_duration(seconds: Any) -> str:
    if is_missing(seconds):
        return MISSING_VALUE
    value = float(seconds)
    if value < 60:
        return f"{value:.1f}s"
    minutes, rest = divmod(int(round(value)), 60)
    return f"{minutes}m {rest}s"


def short_error(message: Any, limit: int = ERROR_PREVIEW_CHARS) -> str:
    """Keep the readable head of a long driver error (drops `(Caused by ...)` noise)."""
    if is_missing(message) or not str(message).strip():
        return ""
    text = " ".join(str(message).split())
    for marker in (" (Caused by", " HTTPConnectionPool(", ": HTTPConnectionPool(", ": KafkaError{"):
        head, sep, _ = text.partition(marker)
        if sep:
            text = head.rstrip(" :")
    if len(text) > limit:
        text = text[: limit - 3].rstrip() + "..."
    return text


def pretty_state(value: Any) -> str:
    """`NOT_FOUND` -> `Not found`, `RUNNING` -> `Running`; empty -> N/A."""
    text = str(getattr(value, "value", value) or "").replace("_", " ").strip()
    return text.capitalize() if text else MISSING_VALUE


def source_origin(dataset: DatasetConfig) -> str:
    return "ODC curated CSV" if dataset.source_type == SourceType.CSV else "DataEF API"


def source_badge(dataset: DatasetConfig) -> str:
    return "Official (ODC)" if dataset.source_type == SourceType.CSV else "Official (DataEF)"


# ---------------------------------------------------------------------------
# Dataset & source management
# ---------------------------------------------------------------------------


def latest_runs(history: pd.DataFrame) -> dict[str, dict[str, Any]]:
    """Return the newest run and newest successful run per dataset from `pipeline_run`."""
    out: dict[str, dict[str, Any]] = {}
    if history is None or history.empty or "dataset_name" not in history.columns:
        return out
    ordered = history.sort_values("started_at", ascending=False, na_position="last")
    for key, group in ordered.groupby("dataset_name", sort=False):
        latest = group.iloc[0].to_dict()
        ok = group[group["status"] == "SUCCESS"]
        out[str(key)] = {
            "latest": latest,
            "last_success": ok.iloc[0].to_dict() if not ok.empty else None,
        }
    return out


def build_source_table(
    freshness: Mapping[str, Mapping[str, Any] | None],
    history: pd.DataFrame,
    registry: Mapping[str, DatasetConfig] = DATASET_REGISTRY,
) -> pd.DataFrame:
    """One row per registered source: origin, target, row count, last sync, last run.

    `freshness[key]` is `{"row_count", "last_updated"}` from the warehouse, or `None` when the
    table could not be read. "Last successful sync" comes from `pipeline_run` (batch runner);
    "Warehouse updated" is the newest `updated_at` in ClickHouse, which also covers seeds.
    """
    runs = latest_runs(history)
    rows: list[dict[str, Any]] = []
    for key, dataset in registry.items():
        fresh = freshness.get(key)
        run = runs.get(key, {})
        latest = run.get("latest")
        success = run.get("last_success")
        rows.append(
            {
                "Source": dataset.name,
                "Dataset key": key,
                "Origin": source_origin(dataset),
                "Source ID": dataset.source_id,
                "Target table": dataset.target_table.removeprefix("analytics."),
                "Coverage": dataset.coverage or MISSING_VALUE,
                "Warehouse rows": None if fresh is None else int(fresh.get("row_count") or 0),
                "Last run": (
                    RUN_STATUS_LABELS.get(str(latest.get("status")), str(latest.get("status")))
                    if latest
                    else "Never"
                ),
                "Warehouse updated": format_timestamp(
                    None if fresh is None else fresh.get("last_updated"),
                    MISSING_VALUE if fresh is None else MISSING_TEXT,
                    fmt=TABLE_TIME_FORMAT,
                ),
                "Last successful sync": format_timestamp(
                    None if success is None else success.get("finished_at"),
                    "Never",
                    fmt=TABLE_TIME_FORMAT,
                ),
            }
        )
    return pd.DataFrame(rows)


def warehouse_total(freshness: Mapping[str, Mapping[str, Any] | None]) -> int | None:
    counts = [int(v.get("row_count") or 0) for v in freshness.values() if v is not None]
    return sum(counts) if counts else None


def last_successful_sync(history: pd.DataFrame) -> Any:
    if history is None or history.empty:
        return None
    ok = history[history["status"] == "SUCCESS"]
    if ok.empty:
        return None
    return ok["finished_at"].max()


# ---------------------------------------------------------------------------
# Controlled CSV upload: dry-run validation before any warehouse write
# ---------------------------------------------------------------------------


def template_columns(dataset_key: str) -> list[str]:
    """Columns of the dataset's source contract, in contract order."""
    return list(SOURCE_SCHEMAS[dataset_key].columns)


def template_csv(dataset_key: str) -> bytes:
    """Header-only CSV an admin can fill in (UTF-8, Excel-friendly)."""
    buffer = io.StringIO()
    pd.DataFrame(columns=template_columns(dataset_key)).to_csv(buffer, index=False)
    return buffer.getvalue().encode("utf-8")


@dataclass(frozen=True)
class UploadPreview:
    """Outcome of validating an uploaded CSV without loading it.

    `stage` is where validation stopped: `read` (file could not be parsed), `source`
    (Pandera source contract), `warehouse` (transform + warehouse contract), or `ready`.
    """

    dataset_key: str
    file_name: str
    stage: str
    rows_extracted: int = 0
    rows_validated: int = 0
    rows_rejected: int = 0
    failures: tuple[ValidationFailure, ...] = ()
    error: str | None = None
    sample: pd.DataFrame = field(default_factory=pd.DataFrame)

    @property
    def ok(self) -> bool:
        return self.stage == "ready"


_ISIN = re.compile(r"^isin\(\((.*)\)\)$")


def readable_rule(rule: str) -> str:
    """Turn Pandera's `isin(('A', 'B'))` into `must be one of: A, B`."""
    match = _ISIN.match(rule.strip())
    if not match:
        return rule
    options = [part.strip().strip("'\"") for part in match.group(1).split(",") if part.strip()]
    return "must be one of: " + ", ".join(options)


def failures_frame(
    failures: Iterable[ValidationFailure], limit: int = MAX_FAILURES_SHOWN
) -> pd.DataFrame:
    rows = [
        {
            "Row": MISSING_VALUE if f.row is None else int(f.row),
            "Column": f.column,
            "Rule": readable_rule(f.rule),
            "Value": MISSING_VALUE if f.value is None else str(f.value),
        }
        for f in list(failures)[:limit]
    ]
    return pd.DataFrame(rows, columns=["Row", "Column", "Rule", "Value"])


def preview_upload(
    dataset_key: str,
    content: bytes,
    file_name: str,
    *,
    lookups_fn: Callable[[], DimensionLookups] | None = None,
    now_fn: Callable[[], datetime] | None = None,
) -> UploadPreview:
    """Run Extract -> Validate -> Transform -> Validate on an upload, but never Load.

    The file is parsed in a temporary folder that is deleted afterwards, so a preview never
    writes to `data/raw/`, `application.pipeline_run`, or ClickHouse. Loading goes through
    `cerbi.etl_pipeline.runner.run_pipeline`, which archives the raw file and logs the run.
    """
    if dataset_key not in DATASET_REGISTRY:
        raise ValueError(f"Unknown dataset_key {dataset_key!r}")
    dataset = DATASET_REGISTRY[dataset_key]
    name = Path(file_name).name or "upload.csv"
    if not name.lower().endswith(".csv"):
        return UploadPreview(dataset_key, name, "read", error="Only .csv files can be uploaded.")
    if len(content) > MAX_UPLOAD_BYTES:
        limit_mb = MAX_UPLOAD_BYTES // (1024 * 1024)
        return UploadPreview(
            dataset_key, name, "read", error=f"File is larger than the {limit_mb} MB limit."
        )

    with tempfile.TemporaryDirectory(prefix="cerbi-preview-") as tmp:
        staged = Path(tmp) / name
        staged.write_bytes(content)
        try:
            extracted = CSVLoader(raw_dir=Path(tmp) / "raw").extract(dataset, staged)
        except EtlError as exc:
            return UploadPreview(dataset_key, name, "read", error=str(exc))

    rows = extracted.rows_extracted
    try:
        source = validate_source(dataset_key, extracted.data)
    except DataValidationError as exc:
        result = exc.result
        return UploadPreview(
            dataset_key,
            name,
            "source",
            rows_extracted=result.rows_extracted,
            rows_validated=result.rows_validated,
            rows_rejected=result.rows_rejected,
            failures=tuple(result.failures),
            error=f"{result.rows_rejected} of {result.rows_extracted} rows break the "
            "source contract. Nothing was loaded.",
        )

    validated = dict(
        rows_extracted=source.rows_extracted,
        rows_validated=source.rows_validated,
        rows_rejected=source.rows_rejected,
    )
    try:
        lookups = (lookups_fn or DimensionLookups.from_clickhouse)()
        stamp = (now_fn or (lambda: datetime.now(UTC)))()
        transformed = TRANSFORMERS[dataset_key](source.data, lookups, stamp)
        schema = build_output_schema(
            dataset_key,
            period_keys=lookups.period_keys,
            dimension_keys=lookups.dimension_keys(dataset_key),
        )
        validate_output(dataset_key, schema, transformed)
    except DataValidationError as exc:
        return UploadPreview(
            dataset_key,
            name,
            "warehouse",
            **validated,
            failures=tuple(exc.result.failures),
            error="Rows pass the source contract but do not fit the warehouse contract "
            "(unknown dimension keys or periods). Nothing was loaded.",
        )
    except EtlError as exc:
        return UploadPreview(
            dataset_key, name, "warehouse", **validated, error=f"{exc} Nothing was loaded."
        )
    except Exception as exc:  # warehouse unreachable while reading dimension lookups
        return UploadPreview(
            dataset_key,
            name,
            "warehouse",
            **validated,
            error=f"Could not check dimension keys: {short_error(exc)}",
        )

    sample = source.data.head(10).copy() if rows else pd.DataFrame()
    return UploadPreview(dataset_key, name, "ready", **validated, sample=sample)


# ---------------------------------------------------------------------------
# Run history and run results
# ---------------------------------------------------------------------------

HISTORY_COLUMNS: Final[tuple[str, ...]] = (
    "Started",
    "Dataset",
    "Status",
    "Extracted",
    "Validated",
    "Rejected",
    "Loaded",
    "Duration",
    "Error",
    "Run ID",
)


def duration_seconds(started: Any, finished: Any) -> float | None:
    if is_missing(started) or is_missing(finished):
        return None
    return max(0.0, (pd.Timestamp(finished) - pd.Timestamp(started)).total_seconds())


def clean_text(value: Any) -> str:
    return "" if is_missing(value) else str(value).strip()


def history_frame(history: pd.DataFrame) -> pd.DataFrame:
    """Readable `pipeline_run` history; error text is shown in full, never hidden."""
    if history is None or history.empty:
        return pd.DataFrame(columns=list(HISTORY_COLUMNS))
    names = {key: cfg.name for key, cfg in DATASET_REGISTRY.items()}
    rows = []
    for record in history.to_dict("records"):
        status = str(record.get("status") or "")
        rows.append(
            {
                "Started": format_timestamp(record.get("started_at")),
                "Dataset": names.get(str(record.get("dataset_name")), record.get("dataset_name")),
                "Status": RUN_STATUS_LABELS.get(status, status.title() or MISSING_VALUE),
                "Extracted": record.get("rows_extracted"),
                "Validated": record.get("rows_validated"),
                "Rejected": record.get("rows_rejected"),
                "Loaded": record.get("rows_loaded"),
                "Duration": format_duration(
                    duration_seconds(record.get("started_at"), record.get("finished_at"))
                ),
                "Error": clean_text(record.get("error_message")),
                "Run ID": str(record.get("run_id") or ""),
            }
        )
    return pd.DataFrame(rows, columns=list(HISTORY_COLUMNS))


def history_counts(history: pd.DataFrame) -> dict[str, int]:
    if history is None or history.empty:
        return {"total": 0, "SUCCESS": 0, "FAILED": 0, "RUNNING": 0}
    counts = history["status"].value_counts().to_dict()
    return {
        "total": int(len(history)),
        "SUCCESS": int(counts.get("SUCCESS", 0)),
        "FAILED": int(counts.get("FAILED", 0)),
        "RUNNING": int(counts.get("RUNNING", 0)),
    }


def run_result_row(result: Any, rows_before: int | None, rows_after: int | None) -> dict[str, Any]:
    """Flatten a `PipelineRunResult` plus the warehouse row count before and after it."""
    status = str(getattr(result, "status", ""))
    return {
        "Dataset": DATASET_REGISTRY[result.dataset_key].name
        if result.dataset_key in DATASET_REGISTRY
        else result.dataset_key,
        "Status": RUN_STATUS_LABELS.get(status, status.title()),
        "Extracted": result.rows_extracted,
        "Validated": result.rows_validated,
        "Rejected": result.rows_rejected,
        "Loaded": result.rows_loaded,
        "Warehouse rows before": rows_before,
        "Warehouse rows after": rows_after,
        "Duration": format_duration(result.duration_seconds),
        "Error": clean_text(result.error_message),
    }


def data_preserved(result: Any, rows_before: int | None, rows_after: int | None) -> bool | None:
    """True when a failed run left the table's row count unchanged (None if unknown)."""
    if getattr(result, "succeeded", False) or rows_before is None or rows_after is None:
        return None
    return rows_before == rows_after


# ---------------------------------------------------------------------------
# CDC health
# ---------------------------------------------------------------------------


def _status_value(status: Any) -> str:
    return str(getattr(status, "value", status) or "")


def cdc_stage_rows(snapshot: Any) -> list[dict[str, str]]:
    """One row per CDC stage (Postgres, Debezium, Kafka, consumer, ClickHouse)."""
    debezium = snapshot.debezium
    kafka = snapshot.kafka
    consumer = snapshot.consumer
    warehouse = snapshot.warehouse
    running_tasks = sum(1 for task in debezium.tasks if str(task.state).upper() == "RUNNING")
    return [
        {
            "stage": "PostgreSQL source",
            "status": _status_value(snapshot.postgres.status),
            "detail": "Accepting connections"
            if snapshot.postgres.reachable
            else short_error(snapshot.postgres.error) or "Unreachable",
        },
        {
            "stage": "Debezium connector",
            "status": _status_value(debezium.status),
            "detail": short_error(debezium.error)
            or f"{debezium.connector_name}: {pretty_state(debezium.connector_state)}, "
            f"{running_tasks} of {len(debezium.tasks)} tasks running",
        },
        {
            "stage": "Kafka topics",
            "status": _status_value(kafka.status),
            "detail": short_error(kafka.error)
            or f"Group {kafka.consumer_group_id}: {pretty_state(kafka.group_state)}, "
            f"lag {kafka.total_lag:,}"
            + (
                f", missing topics: {', '.join(kafka.missing_topics)}"
                if kafka.missing_topics
                else ""
            ),
        },
        {
            "stage": "CDC consumer",
            "status": _status_value(consumer.status),
            "detail": short_error(consumer.message)
            or f"{pretty_state(consumer.state)}, {consumer.active_members} active",
        },
        {
            "stage": "ClickHouse cdc_events",
            "status": _status_value(warehouse.status),
            "detail": short_error(warehouse.error)
            or f"{warehouse.total_events:,} events, last ingested "
            f"{format_timestamp(warehouse.latest_ingested_at, 'never')}",
        },
    ]


def cdc_table_frame(snapshot: Any) -> pd.DataFrame:
    """Compact per-table `cdc_events` counts: events and the insert/update/delete split."""
    rows = [
        {
            "Table": table.table_name,
            "Events": table.event_count,
            "Insert / update / delete": " / ".join(
                f"{n:,}"
                for n in (
                    int(table.op_counts.get("c", 0)) + int(table.op_counts.get("r", 0)),
                    int(table.op_counts.get("u", 0)),
                    int(table.op_counts.get("d", 0)),
                )
            ),
        }
        for table in snapshot.warehouse.tables
    ]
    return pd.DataFrame(rows, columns=["Table", "Events", "Insert / update / delete"])


def kafka_lag(snapshot: Any) -> int | None:
    """Total consumer lag, or None when Kafka could not be inspected."""
    if _status_value(snapshot.kafka.status) == "OFFLINE":
        return None
    return int(snapshot.kafka.total_lag)


# ---------------------------------------------------------------------------
# Stitch admin layout helpers: health strip, per-source rows, search, throughput
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class HealthCell:
    """One cell of the flat infrastructure health strip (status badge + value + caption)."""

    label: str
    value: str
    caption: str
    status: str  # badge text, e.g. "Healthy"
    tone: str  # components.Tone


def _stage_badge(status: Any) -> tuple[str, str]:
    value = _status_value(status)
    return STAGE_STATUS_LABELS.get(value, value.title() or MISSING_VALUE), STAGE_STATUS_TONES.get(
        value, "neutral"
    )


def health_cells(
    freshness: Mapping[str, Mapping[str, Any] | None],
    history: pd.DataFrame,
    snapshot: Any,
    registry: Mapping[str, DatasetConfig] = DATASET_REGISTRY,
) -> list[HealthCell]:
    """ClickHouse, Debezium, Kafka, and batch-source status from real checks only."""
    total = warehouse_total(freshness)
    readable = sum(1 for v in freshness.values() if v is not None)
    if total is None:
        ch = HealthCell(
            "ClickHouse", "Unreachable", "Warehouse tables not readable", "Offline", "danger"
        )
    elif readable < len(freshness):
        ch = HealthCell(
            "ClickHouse",
            "Connected",
            f"{total:,} rows | {len(freshness) - readable} tables unreadable",
            "Degraded",
            "warning",
        )
    else:
        ch = HealthCell(
            "ClickHouse", "Connected", f"{total:,} rows in target tables", "Healthy", "success"
        )

    cells = [ch]
    if snapshot is None:
        cells.append(
            HealthCell("Debezium CDC", MISSING_VALUE, "Health check failed", "Unknown", "neutral")
        )
        cells.append(
            HealthCell("Kafka lag", MISSING_VALUE, "Health check failed", "Unknown", "neutral")
        )
    else:
        deb = snapshot.debezium
        label, tone = _stage_badge(deb.status)
        running = sum(1 for task in deb.tasks if str(task.state).upper() == "RUNNING")
        deb_caption = (
            short_error(deb.error, HEALTH_CAPTION_CHARS)
            if deb.error
            else f"{running} of {len(deb.tasks)} tasks running"
        )
        cells.append(
            HealthCell(
                "Debezium CDC",
                pretty_state(deb.connector_state),
                deb_caption,
                label,
                tone,
            )
        )
        kafka = snapshot.kafka
        label, tone = _stage_badge(kafka.status)
        lag = kafka_lag(snapshot)
        consumer = pretty_state(snapshot.consumer.state)
        cells.append(
            HealthCell(
                "Kafka lag",
                MISSING_VALUE if lag is None else f"{lag:,} msgs",
                short_error(kafka.error, HEALTH_CAPTION_CHARS)
                if kafka.error
                else f"Consumer: {consumer}",
                label,
                tone,
            )
        )

    runs = latest_runs(history)
    ok = sum(
        1 for key in registry if runs.get(key, {}).get("latest", {}).get("status") == "SUCCESS"
    )
    failed = [
        registry[key].name
        for key in registry
        if runs.get(key, {}).get("latest", {}).get("status") == "FAILED"
    ]
    never = sum(1 for key in registry if key not in runs)
    if failed:
        noun = "source" if len(failed) == 1 else "sources"
        caption, status, tone = f"{len(failed)} {noun} failed on the last run", "Failed", "danger"
    elif never:
        caption, status, tone = f"{never} never run through the batch runner", "Partial", "warning"
    else:
        caption, status, tone = "Latest run succeeded for every source", "Healthy", "success"
    cells.append(HealthCell("Batch sources", f"{ok} / {len(registry)}", caption, status, tone))
    return cells


@dataclass(frozen=True)
class SourceRow:
    key: str
    name: str
    detail: str
    rows: str
    status: str
    tone: str


def source_rows(
    freshness: Mapping[str, Mapping[str, Any] | None],
    history: pd.DataFrame,
    registry: Mapping[str, DatasetConfig] = DATASET_REGISTRY,
) -> list[SourceRow]:
    """Compact per-source rows: name, metadata line, row count, and last-run badge."""
    table = build_source_table(freshness, history, registry).set_index("Dataset key")
    out: list[SourceRow] = []
    for key, dataset in registry.items():
        row = table.loc[key]
        count = row["Warehouse rows"]
        status = str(row["Last run"])
        tone = {"Success": "success", "Failed": "danger", "Running": "info", "Partial": "warning"}
        detail = " | ".join(
            [
                f"{row['Origin']}: {dataset.source_id}",
                f"Table: {row['Target table']}",
                f"Coverage: {row['Coverage']}",
                f"Last sync: {row['Last successful sync']}",
            ]
        )
        out.append(
            SourceRow(
                key=key,
                name=dataset.name,
                detail=detail,
                rows=format_count(None if is_missing(count) else count),
                status=status,
                tone=tone.get(status, "neutral"),
            )
        )
    return out


def search_history(history: pd.DataFrame, text: str) -> pd.DataFrame:
    """Filter run history by run ID, dataset key or name, target table, or error text."""
    needle = " ".join((text or "").lower().split())
    if not needle or history is None or history.empty:
        return history
    names = {
        k: f"{k} {c.name} {c.target_table} {c.source_id}".lower()
        for k, c in DATASET_REGISTRY.items()
    }

    def hit(record: Mapping[str, Any]) -> bool:
        key = str(record.get("dataset_name") or "")
        haystack = " ".join(
            [
                str(record.get("run_id") or ""),
                key,
                names.get(key, ""),
                clean_text(record.get("error_message")),
            ]
        ).lower()
        return needle in haystack

    mask = [hit(r) for r in history.to_dict("records")]
    return history[mask]


def search_sources(
    text: str, registry: Mapping[str, DatasetConfig] = DATASET_REGISTRY
) -> list[str]:
    needle = " ".join((text or "").lower().split())
    if not needle:
        return list(registry)
    return [
        key
        for key, c in registry.items()
        if needle in f"{key} {c.name} {c.target_table} {c.source_id}".lower()
    ]


def throughput_series(df: pd.DataFrame, now: datetime, hours: int = 24) -> pd.DataFrame:
    """Hourly event counts for the last `hours` hours with empty hours filled as 0."""
    end = (
        pd.Timestamp(now).tz_convert(UTC).floor("h")
        if pd.Timestamp(now).tzinfo
        else (pd.Timestamp(now).tz_localize(UTC).floor("h"))
    )
    index = pd.date_range(end=end, periods=hours, freq="h", tz=UTC)
    counts = pd.Series(0, index=index, dtype="int64")
    if df is not None and not df.empty:
        stamps = pd.to_datetime(df["bucket"], utc=True).dt.floor("h")
        for stamp, events in zip(stamps, df["events"], strict=False):
            if stamp in counts.index:
                counts[stamp] += int(events)
    return pd.DataFrame({"bucket": counts.index, "events": counts.to_numpy()})


def cdc_topics(snapshot: Any) -> list[str]:
    if snapshot is None:
        return []
    return sorted(snapshot.kafka.lag_by_topic) or sorted(
        {p.topic for p in snapshot.kafka.partitions}
    )
