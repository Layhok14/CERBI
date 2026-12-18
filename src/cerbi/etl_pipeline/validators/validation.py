"""Run Pandera contracts and report row-level metrics.

One invalid row rejects the whole batch, so a failed run never changes the warehouse.
"""

from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass
from typing import Any

import pandas as pd
import pandera.pandas as pa

from cerbi.etl_pipeline.errors import EtlError
from cerbi.etl_pipeline.validators.schemas import (
    COLUMN_ALIASES,
    COLUMN_DEFAULTS,
    SOURCE_SCHEMAS,
)

logger = logging.getLogger(__name__)

MAX_REPORTED_FAILURES = 20
_NUMBER = re.compile(r"-?(\d{1,3}(,\d{3})+|\d+)(\.\d+)?")


@dataclass(frozen=True)
class ValidationFailure:
    """One broken rule. `row` is the 1-based data row, or None for the whole dataset."""

    column: str
    rule: str
    row: int | None = None
    value: str | None = None

    def __str__(self) -> str:
        where = f"row {self.row}, " if self.row is not None else ""
        got = f" (got {self.value!r})" if self.row is not None else ""
        return f"{where}column '{self.column}': {self.rule}{got}"


@dataclass(frozen=True)
class ValidationResult:
    """Validated data and the counts stored in `application.pipeline_run`."""

    data: pd.DataFrame
    rows_extracted: int
    rows_validated: int
    rows_rejected: int
    failures: tuple[ValidationFailure, ...] = ()


class DataValidationError(EtlError):
    """A batch broke its contract. `result` holds the metrics and every failure."""

    def __init__(self, dataset_key: str, result: ValidationResult) -> None:
        self.dataset_key = dataset_key
        self.result = result
        shown = [str(failure) for failure in result.failures[:MAX_REPORTED_FAILURES]]
        hidden = len(result.failures) - len(shown)
        if hidden:
            shown.append(f"... and {hidden} more")
        super().__init__(
            f"{dataset_key}: {result.rows_rejected} of {result.rows_extracted} rows rejected\n"
            + "\n".join(shown)
        )


def validate_source(dataset_key: str, df: pd.DataFrame) -> ValidationResult:
    """Check extracted records and return them with template columns and parsed numbers."""
    schema = SOURCE_SCHEMAS[dataset_key]
    prepared = _prepare(dataset_key, df, schema)
    result = _run(dataset_key, schema, prepared, received=list(df.columns), extracted=len(df))
    typed = result.data.copy()
    for name, column in schema.columns.items():
        if (kind := _number_kind(column)) is not None:
            if name not in typed:  # optional measure the source does not publish
                typed[name] = None
            typed[name] = typed[name].astype("Int64" if kind == "int" else "Float64")
    return ValidationResult(typed, len(df), len(prepared), 0)


def validate_output(
    dataset_key: str, schema: pa.DataFrameSchema, df: pd.DataFrame
) -> ValidationResult:
    """Check transformed rows against the warehouse contract before loading."""
    df = df.reset_index(drop=True)
    return _run(dataset_key, schema, df, received=list(df.columns), extracted=len(df))


def _number_kind(column: pa.Column) -> str | None:
    return (column.metadata or {}).get("number")


def _reject_all(
    dataset_key: str, df: pd.DataFrame, failures: list[ValidationFailure]
) -> DataValidationError:
    result = ValidationResult(df, len(df), 0, len(df), tuple(failures))
    return DataValidationError(dataset_key, result)


def _prepare(dataset_key: str, df: pd.DataFrame, schema: pa.DataFrameSchema) -> pd.DataFrame:
    """Rename to template columns, drop unused ones, and normalize scalar values."""
    aliases = COLUMN_ALIASES[dataset_key]
    names = ["_".join(str(column).strip().lower().split()) for column in df.columns]
    names = [aliases.get(name, name) for name in names]

    clashes = sorted({name for name in names if name in schema.columns and names.count(name) > 1})
    if clashes:
        failures = [ValidationFailure(name, "maps to several source columns") for name in clashes]
        raise _reject_all(dataset_key, df, failures)

    ignored = [name for name in names if name not in schema.columns]
    if ignored:
        logger.warning("%s: ignoring unexpected columns %s", dataset_key, ignored)

    prepared = pd.DataFrame(index=range(len(df)))
    for position, name in enumerate(names):
        if name not in schema.columns:
            continue
        kind = _number_kind(schema.columns[name])
        values = [
            _clean_text(value) if kind is None else _parse_number(value, whole=kind == "int")
            for value in df.iloc[:, position].tolist()
        ]
        prepared[name] = pd.Series(values, index=prepared.index, dtype=object)

    # Rows with no value in any used column carry no data (DataEF pads some tables).
    if len(prepared.columns):
        blank = prepared.isna().all(axis=1)
        if blank.any():
            logger.warning("%s: skipped %d empty row(s)", dataset_key, int(blank.sum()))
            prepared = prepared[~blank]

    for name, value in COLUMN_DEFAULTS.get(dataset_key, {}).items():
        if name not in prepared:
            prepared[name] = pd.Series(value, index=prepared.index, dtype=object)
    return prepared


def _is_missing(value: Any) -> bool:
    return value is None or value is pd.NA or (isinstance(value, float) and math.isnan(value))


def _clean_text(value: Any) -> str | None:
    if _is_missing(value):
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip() or None


def _parse_number(value: Any, *, whole: bool) -> Any:
    """Parse numbers such as `1,234`; return anything else unchanged so the schema rejects it."""
    if _is_missing(value):
        return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if not _NUMBER.fullmatch(text):
            return text
        text = text.replace(",", "")
        value = float(text) if "." in text else int(text)
    if whole and isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, (int, float)):
        return value
    return str(value)


def _run(
    dataset_key: str,
    schema: pa.DataFrameSchema,
    df: pd.DataFrame,
    *,
    received: list[Any],
    extracted: int,
) -> ValidationResult:
    if not len(df):
        failure = ValidationFailure("*", "dataset has no rows")
        result = ValidationResult(df, extracted, 0, 0, (failure,))
        raise DataValidationError(dataset_key, result)
    try:
        validated = schema.validate(df, lazy=True)
    except pa.errors.SchemaErrors as exc:
        raise _to_error(dataset_key, df, exc.failure_cases, received, extracted) from exc
    return ValidationResult(validated, extracted, len(df), 0)


def _to_error(
    dataset_key: str,
    df: pd.DataFrame,
    cases: pd.DataFrame,
    received: list[Any],
    extracted: int,
) -> DataValidationError:
    failures: list[ValidationFailure] = []
    bad_rows: set[int] = set()
    whole_batch = False
    for case in cases.to_dict("records"):
        rule = str(case["check"])
        if _is_missing(case["index"]):
            whole_batch = True
            # For dataset-level rules Pandera reports the column name as the failure case.
            column = case["failure_case"] if rule.startswith("column_") else case["column"]
            if rule == "column_in_dataframe":
                rule = f"required column is missing; received {received}"
            failures.append(ValidationFailure(str(column), rule))
            continue
        row = int(case["index"])
        bad_rows.add(row)
        if rule == "not_nullable":
            rule = "must not be empty"
        elif rule.startswith("multiple_fields_uniqueness") or rule == "field_uniqueness":
            rule = "duplicate key"
        failures.append(
            ValidationFailure(str(case["column"]), rule, row + 1, str(case["failure_case"]))
        )
    rejected = len(df) if whole_batch else len(bad_rows)
    result = ValidationResult(df, extracted, len(df) - rejected, rejected, tuple(failures))
    return DataValidationError(dataset_key, result)
