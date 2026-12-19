"""Offline tests for Pandera contracts and validation metrics."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from cerbi.db.seed import read_seed_csv
from cerbi.etl_pipeline.validators import DataValidationError, validate_source

ROOT = Path(__file__).resolve().parents[1]


def load_records(key: str) -> pd.DataFrame:
    """Return the saved source records: real DataEF responses and the regulations CSV."""
    if key == "regulations":
        return pd.DataFrame(read_seed_csv("regulations.csv", ROOT / "data" / "seed"), dtype=object)
    path = ROOT / "data" / "seed" / "dataef" / f"{key}.json"
    return pd.DataFrame(json.loads(path.read_text(encoding="utf-8"))["items"], dtype=object)


@pytest.mark.parametrize(
    ("key", "extracted", "validated"),
    [
        ("business_registrations", 12, 12),
        ("enterprise_stock", 27, 25),  # 2 empty padding rows are skipped
        ("sector_enterprises", 8, 8),
        ("fdi_projects", 3, 3),
        ("regulations", 4, 4),
    ],
)
def test_saved_sources_have_no_rejected_rows(key: str, extracted: int, validated: int) -> None:
    result = validate_source(key, load_records(key))
    assert (result.rows_extracted, result.rows_validated, result.rows_rejected) == (
        extracted,
        validated,
        0,
    )


def test_numbers_are_parsed_and_missing_stays_null() -> None:
    data = validate_source("business_registrations", load_records("business_registrations")).data
    assert data["new_registrations"].dtype == "Int64"
    assert data["new_registrations"].iloc[1] == 5910  # published as the string "5910"
    assert data["new_registrations"].isna().sum() == 2
    assert set(data["period"]) == {"2022", "2023", "2024"}  # published as 2022.0


def test_thousands_separators_are_parsed() -> None:
    df = pd.DataFrame(
        {"business_type": ["A"], "period": ["2024"], "new_registrations": ["1,200"]}, dtype=object
    )
    assert validate_source("business_registrations", df).data["new_registrations"].tolist() == [
        1200
    ]


def test_missing_period_uses_dataset_coverage() -> None:
    data = validate_source("enterprise_stock", load_records("enterprise_stock")).data
    assert set(data["period"]) == {"2024"}
    assert data.index.max() == 24  # source row numbers are kept for error messages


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
    df = pd.DataFrame(
        {"business_type": "A", "period": ["2024", 2024], "new_registrations": [1, 2]}, dtype=object
    )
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
    df = pd.DataFrame(
        {" Business Type ": ["A"], "Period": ["2024"], "New Registrations": ["5"]}, dtype=object
    )
    assert validate_source("business_registrations", df).data["new_registrations"].tolist() == [5]
    df["year"] = "2023"  # DataEF alias that also maps to `period`
    with pytest.raises(DataValidationError, match="several source columns"):
        validate_source("business_registrations", df)


def test_only_empty_rows_is_rejected() -> None:
    df = pd.DataFrame({"capital_province_en": [None], "number_of_enterprises": [None]})
    with pytest.raises(DataValidationError, match="no rows") as caught:
        validate_source("enterprise_stock", df)
    assert caught.value.result.rows_extracted == 1
