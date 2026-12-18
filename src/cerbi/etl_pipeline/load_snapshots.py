"""Load saved official dataset snapshots into ClickHouse without calling the DataEF API.

DataEF blocks scripted requests, so responses saved from a browser live in
`data/seed/dataef/<dataset>.json` and the regulations CSV in `data/seed/`.

    uv run --offline python -m cerbi.etl_pipeline.load_snapshots [dataset_key ...]

It ends by printing the deduplicated row count of every warehouse table, so teammates can
compare their database with each other. It does not write `application.pipeline_run`; audit
logging belongs to `runner.py` (#45).
"""

from __future__ import annotations

import argparse
import logging
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from clickhouse_connect.driver.client import Client

from cerbi.config import DATASET_REGISTRY, SourceType, settings
from cerbi.db.clickhouse import get_clickhouse_client
from cerbi.db.queries import get_table_row_count
from cerbi.etl_pipeline.errors import EtlError
from cerbi.etl_pipeline.extractors import extract
from cerbi.etl_pipeline.loaders import load
from cerbi.etl_pipeline.transformers import TRANSFORMERS, DimensionLookups
from cerbi.etl_pipeline.validators import build_output_schema, validate_output, validate_source

COUNTED_TABLES = (
    "analytics.dim_geography",
    "analytics.dim_sector",
    "analytics.dim_period",
    "analytics.dim_regulation",
    *(
        d.target_table
        for d in DATASET_REGISTRY.values()
        if d.target_table.startswith("analytics.fact_")
    ),
)


@dataclass(frozen=True)
class SnapshotLoad:
    """Row counts of one loaded snapshot."""

    dataset_key: str
    rows_extracted: int
    rows_validated: int
    rows_rejected: int
    rows_loaded: int
    raw_path: Path


def snapshot_path(dataset_key: str, seed_dir: Path | None = None) -> Path:
    """Return the saved source file of a dataset."""
    base = seed_dir if seed_dir is not None else settings.seed_data_dir
    dataset = DATASET_REGISTRY[dataset_key]
    if dataset.source_type == SourceType.CSV:
        return base / dataset.source_id
    return base / "dataef" / f"{dataset_key}.json"


def load_snapshot(
    dataset_key: str,
    lookups: DimensionLookups,
    *,
    client: Client | None = None,
    seed_dir: Path | None = None,
) -> SnapshotLoad:
    """Extract, validate, transform, validate again, and load one dataset snapshot."""
    dataset = DATASET_REGISTRY[dataset_key]
    extracted = extract(dataset, snapshot_path(dataset_key, seed_dir))
    valid = validate_source(dataset_key, extracted.data)
    rows = TRANSFORMERS[dataset_key](valid.data, lookups, datetime.now(UTC))
    schema = build_output_schema(
        dataset_key,
        period_keys=lookups.period_keys,
        dimension_keys=lookups.dimension_keys(dataset_key),
    )
    validate_output(dataset_key, schema, rows)
    loaded = load(dataset, rows, client)
    return SnapshotLoad(
        dataset_key,
        extracted.rows_extracted,
        valid.rows_validated,
        valid.rows_rejected,
        loaded,
        extracted.raw_path,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "datasets",
        nargs="*",
        choices=list(DATASET_REGISTRY),
        help="dataset keys to load (default: all)",
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=settings.log_level, format="%(levelname)s %(name)s: %(message)s")

    failed = False
    client = get_clickhouse_client()
    try:
        lookups = DimensionLookups.from_clickhouse(client)
        for key in args.datasets or list(DATASET_REGISTRY):
            try:
                result = load_snapshot(key, lookups, client=client)
            except EtlError as exc:
                failed = True
                print(f"FAILED {key}: {exc}", file=sys.stderr)
                continue
            print(
                f"OK {key}: extracted={result.rows_extracted} "
                f"validated={result.rows_validated} rejected={result.rows_rejected} "
                f"loaded={result.rows_loaded}"
            )
        print("\nWarehouse row counts (FINAL):")
        for table in COUNTED_TABLES:
            print(f"  {table:<42} {get_table_row_count(table, client=client)}")
    finally:
        client.close()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
