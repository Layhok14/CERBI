"""Idempotent batch loader for ClickHouse `ReplacingMergeTree` tables."""

from __future__ import annotations

from typing import Any

import pandas as pd
from clickhouse_connect.driver.client import Client
from clickhouse_connect.driver.exceptions import ClickHouseError

from cerbi.config import DatasetConfig
from cerbi.db.clickhouse import get_clickhouse_client
from cerbi.etl_pipeline.errors import LoadError


def load(dataset: DatasetConfig, df: pd.DataFrame, client: Client | None = None) -> int:
    """Insert validated rows in one batch and return the number of rows sent.

    Re-running a batch writes the same sort keys with a newer `updated_at`, so reads with
    `FINAL` keep one row per key. ClickHouse inserts are atomic per partition: if a
    multi-year batch fails midway, run it again. Rows removed at the source are not deleted.
    """
    if df.empty:
        raise LoadError(f"{dataset.key}: refusing to load an empty batch")
    rows = [[_to_python(value) for value in row] for row in df.itertuples(index=False, name=None)]
    own_client = client is None
    active_client: Client | None = client
    try:
        if active_client is None:
            active_client = get_clickhouse_client()
        active_client.insert(dataset.target_table, rows, column_names=list(df.columns))
    except ClickHouseError as exc:
        raise LoadError(f"{dataset.key}: insert into {dataset.target_table} failed: {exc}") from exc
    finally:
        if own_client and active_client is not None:
            active_client.close()
    return len(rows)


def _to_python(value: Any) -> Any:
    if isinstance(value, list | tuple):  # ClickHouse Array columns
        return list(value)
    if pd.isna(value):
        return None
    return value.to_pydatetime() if isinstance(value, pd.Timestamp) else value
