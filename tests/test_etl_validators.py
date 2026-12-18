"""Offline tests for Pandera contracts and validation metrics."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from cerbi.config import DATASET_REGISTRY
from cerbi.db.seed import read_seed_csv
from cerbi.etl_pipeline.validators import DataValidationError, validate_source

ROOT = Path(__file__).resolve().parents[1]


def load_records(key: str) -> pd.DataFrame:
    if key == "regulations":
        return pd.DataFrame(read_seed_csv("regulations.csv", ROOT / "data" / "seed"), dtype=object)
    body = json.loads((ROOT / "tests" / "fixtures" / f"{key}.json").read_text(encoding="utf-8"))
    return pd.DataFrame(body["items"], dtype=object)


@pytest.mark.parametrize("key", list(DATASET_REGISTRY))
def test_valid_samples_have_no_rejected_rows(key: str) -> None:
    records = load_records(key)
    result = validate_source(key, records)
    assert (result.rows_extracted, result.rows_validated, result.rows_rejected) == (
        len(records),
        len(records),
        0,
    )


def test_numbers_are_parsed_and_missing_stays_null() -> None:
    data = validate_source("business_registrations", load_records("business_registrations")).data
    assert data["new_registrations"].dtype == "Int64"
    assert data["new_registrations"].iloc[1] == 1200
    assert data["new_registrations"].isna().tolist() == [False, False, True]
    assert data["period"].tolist() == ["2022", "2023", "2024"]


def test_all_failures_are_reported_and_rows_counted_once() -> None:
    df = pd.DataFrame(
        {
            "province": ["Kep", None, "Kampot", "Takeo"],
            "period": ["2024", None, "2024", "2024"],
            "total_enterprises": [1, "n/a", -5, 2.5],
        },
        dtype=object,
    )
    with pytest.raises(DataValidationError) as caught:
        validate_source("enterprise_stock", df)
    result = caught.value.result
    assert (result.rows_extracted, result.rows_validated, result.rows_rejected) == (4, 1, 3)
    message = str(caught.value)
    assert "row 2, column 'province': must not be empty" in message
    assert "row 2, column 'total_enterprises': must be a whole number (got 'n/a')" in message
    assert "row 3, column 'total_enterprises': must not be negative (got '-5')" in message
    assert "row 4, column 'total_enterprises': must be a whole number (got '2.5')" in message


def test_missing_column_rejects_every_row_and_lists_received_columns() -> None:
    df = pd.DataFrame({"province": ["Kep"], "period": ["2024"], "count": [1]}, dtype=object)
    with pytest.raises(DataValidationError, match="total_enterprises.*missing.*'count'") as caught:
        validate_source("enterprise_stock", df)
    assert caught.value.result.rows_rejected == 1


def test_duplicate_keys_are_rejected() -> None:
    df = pd.DataFrame({"period": ["2024", 2024], "new_registrations": [1, 2]}, dtype=object)
    with pytest.raises(DataValidationError, match="duplicate key") as caught:
        validate_source("business_registrations", df)
    assert caught.value.result.rows_rejected == 2


@pytest.mark.parametrize("columns", [["period", "new_registrations"], []])
def test_empty_dataset_is_rejected(columns: list[str]) -> None:
    with pytest.raises(DataValidationError, match="no rows"):
        validate_source("business_registrations", pd.DataFrame(columns=columns))


def test_bad_date_and_status_are_rejected() -> None:
    df = load_records("regulations")
    df.loc[0, "effective_date"] = "19/06/2005"
    df.loc[1, "status_flag"] = "DONE"
    with pytest.raises(DataValidationError) as caught:
        validate_source("regulations", df)
    assert caught.value.result.rows_rejected == 2
    assert "must be a YYYY-MM-DD date" in str(caught.value)


def test_header_spelling_is_normalized_and_clashes_rejected() -> None:
    df = pd.DataFrame({" Period ": ["2024"], "New Registrations": ["5"]}, dtype=object)
    assert validate_source("business_registrations", df).data["new_registrations"].tolist() == [5]
    df["period"] = "2023"
    with pytest.raises(DataValidationError, match="several source columns"):
        validate_source("business_registrations", df)
