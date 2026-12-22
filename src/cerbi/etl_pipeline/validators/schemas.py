"""Pandera contracts for source records and for transformed warehouse rows."""

from __future__ import annotations

import math
from collections.abc import Collection
from datetime import date
from typing import Any, Final

import pandera.pandas as pa

STATUS_FLAGS: Final = ("FINAL", "PROVISIONAL", "SUPPRESSED", "MISSING")

# Source field name -> template column, per dataset. Names are compared after trimming,
# lowercasing, and replacing spaces with underscores. DataEF names come from the
# responses saved in `data/seed/dataef/` on 2026-12-18.
COLUMN_ALIASES: Final[dict[str, dict[str, str]]] = {
    "business_registrations": {
        "new_business_registration": "business_type",
        "number_of_registration": "new_registrations",
        "year": "period",
    },
    "enterprise_stock": {
        "capital_province_en": "province",
        "number_of_enterprises": "total_enterprises",
    },
    "sector_enterprises": {"sectors": "sector", "enterprises": "registered_enterprises"},
    "fdi_projects": {"value": "investment_usd_millions"},
    "regulations": {},
}

# Period used when a source has no period column: the single period in the dataset's
# `coverage` in `DATASET_REGISTRY`.
COLUMN_DEFAULTS: Final[dict[str, dict[str, str]]] = {
    "enterprise_stock": {"period": "2024"},
    "sector_enterprises": {"period": "2022"},
}


def _is_date(value: Any) -> bool:
    try:
        # ClickHouse `Date` starts in 1970.
        return date.fromisoformat(value).year >= 1970
    except (TypeError, ValueError):
        return False


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _text(*, nullable: bool = False, required: bool = True, checks: Any = None) -> pa.Column:
    return pa.Column(object, checks, nullable=nullable, required=required)


def _measure(*, whole: bool = True, required: bool = True) -> pa.Column:
    kind = int if whole else (int, float)
    return pa.Column(
        object,
        [
            pa.Check(
                lambda v: _is_number(v) and isinstance(v, kind),
                element_wise=True,
                error="must be a whole number" if whole else "must be a number",
            ),
            pa.Check(
                lambda v: not _is_number(v) or v >= 0,
                element_wise=True,
                error="must not be negative",
            ),
        ],
        nullable=True,
        required=required,
        metadata={"number": "int" if whole else "float"},
    )


def _status() -> pa.Column:
    return _text(nullable=True, required=False, checks=pa.Check.isin(STATUS_FLAGS))


def _iso_date() -> pa.Column:
    return _text(
        nullable=True,
        checks=pa.Check(_is_date, element_wise=True, error="must be a YYYY-MM-DD date"),
    )


business_registrations_schema = pa.DataFrameSchema(
    {
        "business_type": _text(),
        "period": _text(),
        "new_registrations": _measure(),
        "status_flag": _status(),
    },
    unique=["business_type", "period"],
)

enterprise_stock_schema = pa.DataFrameSchema(
    {
        "province": _text(),
        "period": _text(),
        "total_enterprises": _measure(),
        "status_flag": _status(),
    },
    unique=["province", "period"],
)

sector_enterprises_schema = pa.DataFrameSchema(
    {
        "sector": _text(),
        "period": _text(),
        "registered_enterprises": _measure(),
        "status_flag": _status(),
    },
    unique=["sector", "period"],
)

fdi_projects_schema = pa.DataFrameSchema(
    {
        "sector": _text(),
        "period": _text(),
        # The DataEF FDI dataset reports investment value only, not a project count.
        "approved_projects": _measure(required=False),
        "investment_usd_millions": _measure(whole=False),
        "status_flag": _status(),
    },
    unique=["sector", "period"],
)

regulations_schema = pa.DataFrameSchema(
    {
        "regulation_id": _text(),
        "title": _text(),
        "short_name": _text(nullable=True),
        "category": _text(),
        # Regulation Explorer metadata (sql/clickhouse/003). Optional so older CSVs still load.
        "regulation_type": _text(nullable=True, required=False),
        "document_ref": _text(nullable=True, required=False),
        "issuing_body": _text(nullable=True, required=False),
        "implementing_body": _text(nullable=True, required=False),
        "promulgated_date": _iso_date(),
        "effective_date": _iso_date(),
        "effective_year": _measure(),
        "summary": _text(nullable=True),
        # Pipe-separated list, e.g. "Register first|Renew yearly" (same as `cerbi.db.seed`).
        "compliance_highlights": _text(nullable=True, required=False),
        "source_url": _text(nullable=True),
        "status_flag": _status(),
    },
    unique=["regulation_id"],
)

SOURCE_SCHEMAS: Final[dict[str, pa.DataFrameSchema]] = {
    "business_registrations": business_registrations_schema,
    "enterprise_stock": enterprise_stock_schema,
    "sector_enterprises": sector_enterprises_schema,
    "fdi_projects": fdi_projects_schema,
    "regulations": regulations_schema,
}


# dataset -> (dimension key column or None, measure columns with dtypes)
FACT_LAYOUT: Final[dict[str, tuple[str | None, dict[str, str]]]] = {
    "business_registrations": (None, {"new_registrations": "Int64"}),
    "enterprise_stock": ("province_code", {"total_enterprises": "Int64"}),
    "sector_enterprises": ("sector_code", {"registered_enterprises": "Int64"}),
    "fdi_projects": (
        "sector_code",
        {"approved_projects": "Int64", "investment_usd_millions": "Float64"},
    ),
}


def build_output_schema(
    dataset_key: str,
    *,
    period_keys: Collection[str],
    dimension_keys: Collection[str],
) -> pa.DataFrameSchema:
    """Return the warehouse contract of a dataset, with keys limited to known `dim_*` rows."""
    tail = {
        "status_flag": pa.Column(object, pa.Check.isin(STATUS_FLAGS)),
        "updated_at": pa.Column(),
    }
    if dataset_key == "regulations":
        text = {
            name: pa.Column(object)
            for name in (
                "title",
                "short_name",
                "category",
                "regulation_type",
                "document_ref",
                "issuing_body",
                "implementing_body",
            )
        }
        return pa.DataFrameSchema(
            {
                "regulation_id": pa.Column(object),
                **text,
                "promulgated_date": pa.Column(object, nullable=True),
                "effective_date": pa.Column(object, nullable=True),
                "effective_year": pa.Column("Int64", pa.Check.in_range(1970, 2149), nullable=True),
                "summary": pa.Column(object),
                "compliance_highlights": pa.Column(object),
                "source_url": pa.Column(object),
                **tail,
            },
            unique=["regulation_id"],
            strict=True,
            ordered=True,
        )

    dimension, measures = FACT_LAYOUT[dataset_key]
    columns: dict[str, pa.Column] = {
        "period_key": pa.Column(object, pa.Check.isin(list(period_keys))),
        "year": pa.Column("int64"),
    }
    if dimension is not None:
        columns[dimension] = pa.Column(object, pa.Check.isin(list(dimension_keys)))
    for name, dtype in measures.items():
        columns[name] = pa.Column(dtype, pa.Check.ge(0), nullable=True)
    columns["unit"] = pa.Column(object)
    columns["status_flag"] = tail["status_flag"]
    columns["source_dataset"] = pa.Column(object)
    columns["updated_at"] = tail["updated_at"]
    return pa.DataFrameSchema(
        columns,
        unique=["period_key"] if dimension is None else [dimension, "period_key"],
        strict=True,
        ordered=True,
    )
