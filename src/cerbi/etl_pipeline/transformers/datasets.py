"""Pure transformations from validated source records to warehouse rows."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import date, datetime

import pandas as pd

from cerbi.config import DATASET_REGISTRY
from cerbi.etl_pipeline.errors import UnknownDimensionError
from cerbi.etl_pipeline.transformers.lookups import (
    DimensionLookups,
    is_total_label,
    normalize_name,
    normalize_province,
    parse_period,
)

logger = logging.getLogger(__name__)


def transform_business_registrations(
    df: pd.DataFrame, lookups: DimensionLookups, updated_at: datetime
) -> pd.DataFrame:
    """Sum registrations by company type into one annual row of `fact_business_registrations`.

    A year where some company types are blank keeps the sum of the published types and is
    flagged PROVISIONAL, because its total is incomplete. A year with no values is MISSING.
    """
    df = _drop_totals("business_registrations", df, "business_type")
    by_year = df.groupby("period", sort=True)["new_registrations"]
    totals = by_year.sum(min_count=1)
    partial = by_year.apply(lambda values: bool(values.isna().any() and values.notna().any()))
    annual = pd.DataFrame(
        {
            "period": pd.Series(list(totals.index), dtype=object),
            "new_registrations": pd.array(list(totals), dtype="Int64"),
            "status_flag": pd.Series(
                ["PROVISIONAL" if partial[p] else None for p in totals.index], dtype=object
            ),
        }
    )
    return _build_fact(
        "business_registrations",
        annual,
        lookups,
        updated_at,
        measures=["new_registrations"],
        unit="businesses",
    )


def transform_enterprise_stock(
    df: pd.DataFrame, lookups: DimensionLookups, updated_at: datetime
) -> pd.DataFrame:
    """Map enterprise counts by province to `fact_enterprise_stock`."""
    df = _drop_totals("enterprise_stock", df, "province")
    return _build_fact(
        "enterprise_stock",
        df,
        lookups,
        updated_at,
        measures=["total_enterprises"],
        unit="enterprises",
        dimension=("province_code", _map_names(df["province"], lookups.provinces, "province")),
    )


def transform_sector_enterprises(
    df: pd.DataFrame, lookups: DimensionLookups, updated_at: datetime
) -> pd.DataFrame:
    """Map enterprise counts by NSSF sector to `fact_sector_enterprises`."""
    df = _drop_totals("sector_enterprises", df, "sector")
    return _build_fact(
        "sector_enterprises",
        df,
        lookups,
        updated_at,
        measures=["registered_enterprises"],
        unit="enterprises",
        dimension=("sector_code", _map_names(df["sector"], lookups.sectors["NSSF"], "sector")),
    )


def transform_fdi_projects(
    df: pd.DataFrame, lookups: DimensionLookups, updated_at: datetime
) -> pd.DataFrame:
    """Map approved FDI investment by DataEF FDI sector to `fact_fdi_projects`."""
    df = _drop_totals("fdi_projects", df, "sector")
    return _build_fact(
        "fdi_projects",
        df,
        lookups,
        updated_at,
        measures=["approved_projects", "investment_usd_millions"],
        primary="investment_usd_millions",
        unit="USD millions",
        dimension=("sector_code", _map_names(df["sector"], lookups.sectors["FDI"], "sector")),
    )


def transform_regulations(
    df: pd.DataFrame, lookups: DimensionLookups, updated_at: datetime
) -> pd.DataFrame:
    """Map curated laws to `dim_regulation`, using the same columns as `cerbi.db.seed`."""
    out = pd.DataFrame(index=df.index)
    for name in ("regulation_id", "title", "short_name", "category"):
        out[name] = _text(df[name])
    # Optional Regulation Explorer metadata; a missing column loads as "" like the seed.
    for name in ("regulation_type", "document_ref", "issuing_body", "implementing_body"):
        out[name] = _text(_optional(df, name))
    for name in ("promulgated_date", "effective_date"):
        dates = [None if pd.isna(v) else date.fromisoformat(v) for v in df[name]]
        out[name] = pd.Series(dates, index=df.index, dtype=object)
    out["effective_year"] = df["effective_year"]
    out["summary"] = _text(df["summary"])
    out["compliance_highlights"] = pd.Series(
        [_pipe_list(v) for v in _optional(df, "compliance_highlights")],
        index=df.index,
        dtype=object,
    )
    out["source_url"] = _text(df["source_url"])
    out["status_flag"] = _status(df)
    out["updated_at"] = updated_at
    return out.reset_index(drop=True)


Transformer = Callable[[pd.DataFrame, DimensionLookups, datetime], pd.DataFrame]

TRANSFORMERS: dict[str, Transformer] = {
    "business_registrations": transform_business_registrations,
    "enterprise_stock": transform_enterprise_stock,
    "sector_enterprises": transform_sector_enterprises,
    "fdi_projects": transform_fdi_projects,
    "regulations": transform_regulations,
}


def _build_fact(
    dataset_key: str,
    df: pd.DataFrame,
    lookups: DimensionLookups,
    updated_at: datetime,
    *,
    measures: list[str],
    unit: str,
    primary: str | None = None,
    dimension: tuple[str, list[str]] | None = None,
) -> pd.DataFrame:
    periods = _map_periods(df["period"], lookups)
    out = pd.DataFrame(index=df.index)
    out["period_key"] = pd.Series([key for key, _ in periods], index=df.index, dtype=object)
    out["year"] = pd.Series([year for _, year in periods], index=df.index, dtype="int64")
    if dimension is not None:
        name, codes = dimension
        out[name] = pd.Series(codes, index=df.index, dtype=object)
    for name in measures:
        out[name] = df[name]
    out["unit"] = pd.Series(unit, index=df.index, dtype=object)
    status = _status(df)
    # A published number may be provisional, but a blank one is never FINAL.
    blank = df[primary or measures[0]].isna() & (status != "SUPPRESSED")
    out["status_flag"] = status.mask(blank, "MISSING")
    source_id = DATASET_REGISTRY[dataset_key].source_id
    out["source_dataset"] = pd.Series(source_id, index=df.index, dtype=object)
    out["updated_at"] = updated_at
    return out.reset_index(drop=True)


def _drop_totals(dataset_key: str, df: pd.DataFrame, column: str) -> pd.DataFrame:
    totals = df[column].map(is_total_label).astype(bool)
    if totals.any():
        logger.warning("%s: excluded %d aggregate row(s)", dataset_key, int(totals.sum()))
    return df[~totals]


def _map_names(values: pd.Series, mapping: dict[str, str], label: str) -> list[str]:
    normalize = normalize_province if label == "province" else normalize_name
    codes = [mapping.get(normalize(value)) for value in values]
    unknown = sorted({v for v, code in zip(values, codes, strict=True) if code is None})
    if unknown:
        raise UnknownDimensionError(f"Unknown {label} names: {unknown}")
    return [code for code in codes if code is not None]


def _map_periods(values: pd.Series, lookups: DimensionLookups) -> list[tuple[str, int]]:
    periods = [parse_period(value) for value in values]
    unknown = sorted(
        {
            value
            for value, period in zip(values, periods, strict=True)
            if period is None or period[0] not in lookups.period_keys
        }
    )
    if unknown:
        raise UnknownDimensionError(f"Periods not in dim_period: {unknown}")
    return [period for period in periods if period is not None]


def _text(values: pd.Series) -> pd.Series:
    return pd.Series(["" if pd.isna(v) else v for v in values], index=values.index, dtype=object)


def _optional(df: pd.DataFrame, name: str) -> pd.Series:
    if name in df.columns:
        return df[name]
    return pd.Series([None] * len(df), index=df.index, dtype=object)


def _pipe_list(value: object) -> list[str]:
    """Split a pipe-separated cell into trimmed items, as `cerbi.db.seed` does."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return []
    return [item.strip() for item in str(value).split("|") if item.strip()]


def _status(df: pd.DataFrame) -> pd.Series:
    if "status_flag" not in df:
        return pd.Series("FINAL", index=df.index, dtype=object)
    flags = ["FINAL" if pd.isna(v) else v for v in df["status_flag"]]
    return pd.Series(flags, index=df.index, dtype=object)
