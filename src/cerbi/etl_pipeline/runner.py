"""Batch ETL orchestrator with PostgreSQL `application.pipeline_run` audit logging.

Callable from both the Admin Data Management UI and the CLI:

    uv run --offline python -m cerbi.etl_pipeline.runner --snapshot
    uv run --offline python -m cerbi.etl_pipeline.runner enterprise_stock --file upload.csv
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from clickhouse_connect.driver.client import Client
from pydantic import BaseModel

from cerbi.config import DATASET_REGISTRY, DatasetConfig, SourceType, settings
from cerbi.db import queries
from cerbi.db.clickhouse import get_clickhouse_client
from cerbi.etl_pipeline.errors import EtlError, ExtractionError
from cerbi.etl_pipeline.extractors import CSVLoader, DataEFExtractor, ExtractResult
from cerbi.etl_pipeline.load_snapshots import snapshot_path
from cerbi.etl_pipeline.loaders import load as load_to_clickhouse
from cerbi.etl_pipeline.transformers import TRANSFORMERS, DimensionLookups
from cerbi.etl_pipeline.validators import (
    DataValidationError,
    build_output_schema,
    validate_output,
    validate_source,
)

logger = logging.getLogger(__name__)


class RunStatus(StrEnum):
    """Lifecycle states stored in PostgreSQL `application.pipeline_run.status`."""

    RUNNING = "RUNNING"
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"


class PipelineRunResult(BaseModel):
    """Structured execution summary returned to the Admin UI and CLI."""

    run_id: str | None = None
    dataset_key: str
    target_table: str
    status: RunStatus
    rows_extracted: int = 0
    rows_validated: int = 0
    rows_rejected: int = 0
    rows_loaded: int = 0
    raw_path: str | None = None
    started_at: datetime
    finished_at: datetime
    duration_seconds: float
    error_message: str | None = None

    @property
    def succeeded(self) -> bool:
        """Return True when the pipeline run completed with `SUCCESS`."""
        return self.status == RunStatus.SUCCESS


def _default_extract(
    dataset: DatasetConfig,
    source_path: Path | None,
    *,
    raw_dir: Path | None = None,
) -> ExtractResult:
    """Select CSVLoader or DataEFExtractor and archive raw content into `raw_dir`."""
    if source_path is None:
        is_csv = dataset.source_type == SourceType.CSV
    else:
        suffix = source_path.suffix.lower()
        if suffix not in {".csv", ".json"}:
            raise ExtractionError(f"Unsupported file type: {source_path.name}")
        is_csv = suffix == ".csv"

    extractor = CSVLoader(raw_dir=raw_dir) if is_csv else DataEFExtractor(raw_dir=raw_dir)
    return extractor.extract(dataset, source_path)


def _format_error(exc: Exception) -> str:
    """Produce a concise, human-readable error message for `pipeline_run.error_message`."""
    if isinstance(exc, EtlError):
        return str(exc)
    return f"{type(exc).__name__}: {exc}"


def run_pipeline(
    dataset_key: str,
    *,
    source_path: Path | str | None = None,
    use_snapshot: bool = False,
    raw_dir: Path | None = None,
    seed_dir: Path | None = None,
    clickhouse_client: Client | None = None,
    lookups: DimensionLookups | None = None,
    extract_fn: Callable[[DatasetConfig, Path | None], ExtractResult] | None = None,
    load_fn: Callable[[DatasetConfig, Any, Client | None], int] | None = None,
    insert_run_fn: Callable[..., dict[str, Any]] | None = None,
    update_run_fn: Callable[..., dict[str, Any]] | None = None,
) -> PipelineRunResult:
    """Execute Extract -> Validate -> Transform -> Load for one dataset with audit logging.

    Inserts a `RUNNING` row in PostgreSQL `application.pipeline_run`, updates row counts
    as stages complete, and closes the row as `SUCCESS` or `FAILED`. Any failure leaves
    existing ClickHouse data untouched and returns a `FAILED` `PipelineRunResult`.
    """
    if dataset_key not in DATASET_REGISTRY:
        valid_keys = ", ".join(sorted(DATASET_REGISTRY))
        raise ValueError(f"Unknown dataset_key {dataset_key!r}; expected one of: {valid_keys}")

    dataset = DATASET_REGISTRY[dataset_key]
    effective_path: Path | None
    if source_path is not None:
        effective_path = Path(source_path)
    elif use_snapshot:
        effective_path = snapshot_path(dataset_key, seed_dir=seed_dir)
    else:
        effective_path = None

    insert_run = insert_run_fn if insert_run_fn is not None else queries.insert_pipeline_run
    update_run = update_run_fn if update_run_fn is not None else queries.update_pipeline_run
    loader = load_fn if load_fn is not None else load_to_clickhouse

    started_at = datetime.now(UTC)
    started_mono = time.monotonic()

    created_row = insert_run(dataset_name=dataset_key, status=RunStatus.RUNNING)
    run_id = str(created_row["run_id"]) if created_row and created_row.get("run_id") else None

    rows_extracted = 0
    rows_validated = 0
    rows_rejected = 0
    rows_loaded = 0
    raw_path_str: str | None = None

    own_ch_client = False
    active_ch_client = clickhouse_client

    def _persist(
        status: RunStatus,
        *,
        finished: bool = False,
        error_message: str | None = None,
    ) -> None:
        if run_id is None:
            return
        update_run(
            run_id=run_id,
            status=status,
            rows_extracted=rows_extracted,
            rows_validated=rows_validated,
            rows_rejected=rows_rejected,
            rows_loaded=rows_loaded,
            finished=finished,
            error_message=error_message,
        )

    try:
        # 1. Extract & archive untouched raw payload
        if extract_fn is not None:
            extracted = extract_fn(dataset, effective_path)
        else:
            extracted = _default_extract(dataset, effective_path, raw_dir=raw_dir)
        rows_extracted = extracted.rows_extracted
        raw_path_str = str(extracted.raw_path)
        _persist(RunStatus.RUNNING)

        # 2. Validate extracted source payload before touching ClickHouse
        source_result = validate_source(dataset_key, extracted.data)
        rows_validated = source_result.rows_validated
        rows_rejected = source_result.rows_rejected
        _persist(RunStatus.RUNNING)

        # 3. Load conformed dimension lookups and transform to ClickHouse schema
        if active_ch_client is None:
            active_ch_client = get_clickhouse_client()
            own_ch_client = True
        active_lookups = (
            lookups if lookups is not None else DimensionLookups.from_clickhouse(active_ch_client)
        )
        transformed = TRANSFORMERS[dataset_key](
            source_result.data,
            active_lookups,
            datetime.now(UTC),
        )

        # 4. Validate transformed output contract & dimension keys before loading
        output_schema = build_output_schema(
            dataset_key,
            period_keys=active_lookups.period_keys,
            dimension_keys=active_lookups.dimension_keys(dataset_key),
        )
        validate_output(dataset_key, output_schema, transformed)

        # 5. Idempotent ClickHouse load
        rows_loaded = int(loader(dataset, transformed, active_ch_client))
        _persist(RunStatus.SUCCESS, finished=True)

        finished_at = datetime.now(UTC)
        duration = round(time.monotonic() - started_mono, 4)
        logger.info(
            "Pipeline %s succeeded (run_id=%s, extracted=%d, validated=%d, loaded=%d, %.2fs)",
            dataset_key,
            run_id,
            rows_extracted,
            rows_validated,
            rows_loaded,
            duration,
        )
        return PipelineRunResult(
            run_id=run_id,
            dataset_key=dataset_key,
            target_table=dataset.target_table,
            status=RunStatus.SUCCESS,
            rows_extracted=rows_extracted,
            rows_validated=rows_validated,
            rows_rejected=rows_rejected,
            rows_loaded=rows_loaded,
            raw_path=raw_path_str,
            started_at=started_at,
            finished_at=finished_at,
            duration_seconds=duration,
        )
    except DataValidationError as exc:
        if rows_extracted == 0:
            rows_extracted = exc.result.rows_extracted
        rows_validated = exc.result.rows_validated
        rows_rejected = exc.result.rows_rejected
        error_msg = _format_error(exc)
        logger.warning("Pipeline %s failed validation (run_id=%s): %s", dataset_key, run_id, exc)
        _persist(RunStatus.FAILED, finished=True, error_message=error_msg)
    except EtlError as exc:
        error_msg = _format_error(exc)
        logger.error("Pipeline %s failed (run_id=%s): %s", dataset_key, run_id, error_msg)
        _persist(RunStatus.FAILED, finished=True, error_message=error_msg)
    except Exception as exc:
        error_msg = _format_error(exc)
        logger.exception("Pipeline %s hit unexpected error (run_id=%s)", dataset_key, run_id)
        _persist(RunStatus.FAILED, finished=True, error_message=error_msg)
    finally:
        if own_ch_client and active_ch_client is not None:
            active_ch_client.close()

    finished_at = datetime.now(UTC)
    duration = round(time.monotonic() - started_mono, 4)
    return PipelineRunResult(
        run_id=run_id,
        dataset_key=dataset_key,
        target_table=dataset.target_table,
        status=RunStatus.FAILED,
        rows_extracted=rows_extracted,
        rows_validated=rows_validated,
        rows_rejected=rows_rejected,
        rows_loaded=rows_loaded,
        raw_path=raw_path_str,
        started_at=started_at,
        finished_at=finished_at,
        duration_seconds=duration,
        error_message=error_msg,
    )


def run_all_pipelines(
    dataset_keys: Sequence[str] | None = None,
    *,
    use_snapshot: bool = False,
    raw_dir: Path | None = None,
    seed_dir: Path | None = None,
    clickhouse_client: Client | None = None,
    lookups: DimensionLookups | None = None,
    insert_run_fn: Callable[..., dict[str, Any]] | None = None,
    update_run_fn: Callable[..., dict[str, Any]] | None = None,
) -> list[PipelineRunResult]:
    """Run all configured official datasets (or a chosen subset) sequentially."""
    keys = list(dataset_keys) if dataset_keys is not None else list(DATASET_REGISTRY)
    for key in keys:
        if key not in DATASET_REGISTRY:
            valid_keys = ", ".join(sorted(DATASET_REGISTRY))
            raise ValueError(f"Unknown dataset_key {key!r}; expected one of: {valid_keys}")

    own_ch_client = clickhouse_client is None
    active_ch_client = clickhouse_client
    active_lookups = lookups
    results: list[PipelineRunResult] = []

    try:
        if active_ch_client is None:
            try:
                active_ch_client = get_clickhouse_client()
            except Exception:
                # Defer ClickHouse errors into each run_pipeline call so audit rows are recorded.
                own_ch_client = False
                active_ch_client = None

        if active_lookups is None and active_ch_client is not None:
            try:
                active_lookups = DimensionLookups.from_clickhouse(active_ch_client)
            except Exception:
                active_lookups = None

        for key in keys:
            results.append(
                run_pipeline(
                    key,
                    use_snapshot=use_snapshot,
                    raw_dir=raw_dir,
                    seed_dir=seed_dir,
                    clickhouse_client=active_ch_client,
                    lookups=active_lookups,
                    insert_run_fn=insert_run_fn,
                    update_run_fn=update_run_fn,
                )
            )
    finally:
        if own_ch_client and active_ch_client is not None:
            active_ch_client.close()

    return results


def build_parser() -> argparse.ArgumentParser:
    """Build CLI argument parser for `python -m cerbi.etl_pipeline.runner`."""
    parser = argparse.ArgumentParser(
        prog="cerbi.etl_pipeline.runner",
        description="Run CERBI batch ETL pipelines with PostgreSQL pipeline_run audit logging.",
    )
    parser.add_argument(
        "datasets",
        nargs="*",
        choices=list(DATASET_REGISTRY),
        help="Dataset keys to run (default: all 5 configured datasets).",
    )
    parser.add_argument(
        "--file",
        type=Path,
        default=None,
        help="Local CSV or JSON file path (requires specifying exactly one dataset key).",
    )
    parser.add_argument(
        "--snapshot",
        action="store_true",
        help="Load saved official snapshots from data/seed/ instead of calling DataEF HTTP APIs.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Print structured JSON run results to stdout.",
    )
    parser.add_argument(
        "--log-level",
        type=str,
        default=settings.log_level,
        help="Logging level (default: LOG_LEVEL from .env).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint returning 0 if all runs succeed and 1 if any run fails."""
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.file is not None and len(args.datasets) != 1:
        parser.error("--file requires specifying exactly one dataset key.")

    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )

    if args.file is not None:
        results = [
            run_pipeline(
                args.datasets[0],
                source_path=args.file,
            )
        ]
    else:
        results = run_all_pipelines(
            args.datasets or None,
            use_snapshot=args.snapshot,
        )

    if args.as_json:
        print(json.dumps([r.model_dump(mode="json") for r in results], indent=2))
    else:
        for res in results:
            if res.succeeded:
                print(
                    f"SUCCESS {res.dataset_key} (run_id={res.run_id}): "
                    f"extracted={res.rows_extracted} validated={res.rows_validated} "
                    f"rejected={res.rows_rejected} loaded={res.rows_loaded} "
                    f"({res.duration_seconds:.2f}s)"
                )
            else:
                print(
                    f"FAILED  {res.dataset_key} (run_id={res.run_id}): {res.error_message}",
                    file=sys.stderr,
                )

    return 0 if all(r.succeeded for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
