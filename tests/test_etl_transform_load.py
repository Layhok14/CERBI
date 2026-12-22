"""Offline tests for key mapping, warehouse contracts, and the ClickHouse loader."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from pathlib import Path
from unittest.mock import MagicMock

import pandas as pd
import pytest
from clickhouse_connect.driver.exceptions import DatabaseError
from test_etl_validators import ROOT, load_records

from cerbi.config import DATASET_REGISTRY
from cerbi.db.seed import build_dim_period_rows, read_seed_csv
from cerbi.etl_pipeline import transformers, validators
from cerbi.etl_pipeline.errors import LoadError, UnknownDimensionError
from cerbi.etl_pipeline.loaders import load
from cerbi.etl_pipeline.transformers import TRANSFORMERS, DimensionLookups
from cerbi.etl_pipeline.transformers.lookups import PROVINCE_ALIASES, parse_period
from cerbi.etl_pipeline.validators import (
    DataValidationError,
    build_output_schema,
    validate_output,
    validate_source,
)

SEED_DIR: Path = ROOT / "data" / "seed"
NOW = datetime(2026, 12, 19, tzinfo=UTC)


@pytest.fixture(scope="module")
def lookups() -> DimensionLookups:
    periods = [row[0] for row in build_dim_period_rows(updated_at=NOW)]
    return DimensionLookups.from_frames(
        pd.DataFrame(read_seed_csv("dim_geography.csv", SEED_DIR)),
        pd.DataFrame(read_seed_csv("dim_sector.csv", SEED_DIR)),
        pd.DataFrame({"period_key": periods}),
    )


def _transform(key: str, lookups: DimensionLookups) -> pd.DataFrame:
    valid = validate_source(key, load_records(key)).data
    return TRANSFORMERS[key](valid, lookups, NOW)


def _output_schema(key: str, lookups: DimensionLookups):
    return build_output_schema(
        key, period_keys=lookups.period_keys, dimension_keys=lookups.dimension_keys(key)
    )


def test_registry_names_resolve() -> None:
    for dataset in DATASET_REGISTRY.values():
        schema_name = dataset.pandera_contract.rpartition(".")[2]
        assert getattr(validators, schema_name) is validators.SOURCE_SCHEMAS[dataset.key]
        transformer_name = dataset.transformer.rpartition(".")[2]
        assert getattr(transformers, transformer_name) is transformers.TRANSFORMERS[dataset.key]


@pytest.mark.parametrize("key", list(DATASET_REGISTRY))
def test_output_passes_contract_and_matches_ddl(key: str, lookups: DimensionLookups) -> None:
    out = _transform(key, lookups)
    validate_output(key, _output_schema(key, lookups), out)

    ddl = "".join(p.read_text() for p in sorted((ROOT / "sql" / "clickhouse").glob("*.sql")))
    table = re.escape(DATASET_REGISTRY[key].target_table)
    body = re.search(rf"CREATE TABLE IF NOT EXISTS {table} \((.*?)\n\)", ddl, re.S)
    assert body is not None
    columns = re.findall(r"^\s+(\w+)", body[1], re.M)
    # Later migrations add columns with `ADD COLUMN IF NOT EXISTS <name> ... AFTER <column>`.
    for alter in re.findall(rf"ALTER TABLE {table}\s+(.*?);", ddl, re.S):
        for name, after in re.findall(r"ADD COLUMN IF NOT EXISTS (\w+)[^,;]*?AFTER (\w+)", alter):
            columns.insert(columns.index(after) + 1, name)
    assert list(out.columns) == columns


def test_all_provinces_in_saved_data_map_to_unique_codes(lookups: DimensionLookups) -> None:
    out = _transform("enterprise_stock", lookups)
    assert len(out) == 25
    assert set(out["province_code"]) == set(lookups.provinces.values())
    assert out.loc[out["province_code"] == "KH-17", "total_enterprises"].item() == 10357
    assert out.loc[out["province_code"] == "KH-22", "total_enterprises"].item() == 484


def test_total_row_is_excluded(lookups: DimensionLookups) -> None:
    out = _transform("sector_enterprises", lookups)
    assert len(out) == 7
    assert out["registered_enterprises"].sum() == 3105  # equals the dropped "Total" row


def test_aliases_do_not_contradict_dim_geography(lookups: DimensionLookups) -> None:
    names = pd.DataFrame(
        {"province": list(PROVINCE_ALIASES), "period": "2024", "total_enterprises": 1}
    )
    out = TRANSFORMERS["enterprise_stock"](names, lookups, NOW)
    assert out["province_code"].tolist() == list(PROVINCE_ALIASES.values())


def test_sector_taxonomies_are_separate(lookups: DimensionLookups) -> None:
    nssf = _transform("sector_enterprises", lookups)
    assert set(nssf["sector_code"]) <= lookups.dimension_keys("sector_enterprises")
    assert nssf["period_key"].unique().tolist() == ["2022"]

    fdi = _transform("fdi_projects", lookups)
    assert fdi["sector_code"].tolist() == ["FDI-AGR", "FDI-IND", "FDI-GAR"]
    assert fdi["period_key"].unique().tolist() == ["2024-Q1"]
    assert fdi["investment_usd_millions"].tolist() == [61.4, 231.2, 162.5]
    assert fdi["approved_projects"].isna().all()
    assert fdi["unit"].unique().tolist() == ["USD millions"]
    assert fdi["status_flag"].unique().tolist() == ["FINAL"]


def test_unknown_names_are_all_reported(lookups: DimensionLookups) -> None:
    df = pd.DataFrame(
        {"province": ["Atlantis", "Kep", "Narnia"], "period": "2024", "total_enterprises": 1}
    )
    with pytest.raises(UnknownDimensionError, match="Atlantis.*Narnia"):
        TRANSFORMERS["enterprise_stock"](df, lookups, NOW)
    df = pd.DataFrame(
        {"business_type": "A", "period": ["2024", "2031", "soon"], "new_registrations": 1}
    )
    with pytest.raises(UnknownDimensionError, match="2031.*soon"):
        TRANSFORMERS["business_registrations"](df, lookups, NOW)


def test_registrations_are_summed_by_year(lookups: DimensionLookups) -> None:
    out = _transform("business_registrations", lookups)
    assert out["period_key"].tolist() == ["2022", "2023", "2024"]
    assert out["new_registrations"].tolist() == [10701, 11506, 9530]
    # Partnership Company is blank in 2022 and 2023, so those totals are incomplete.
    assert out["status_flag"].tolist() == ["PROVISIONAL", "PROVISIONAL", "FINAL"]


def test_year_without_values_is_missing(lookups: DimensionLookups) -> None:
    df = pd.DataFrame({"business_type": ["A", "B"], "period": "2024"}, dtype=object)
    df["new_registrations"] = pd.array([None, None], dtype="Int64")
    out = TRANSFORMERS["business_registrations"](df, lookups, NOW)
    assert out["new_registrations"].isna().all()
    assert out["status_flag"].tolist() == ["MISSING"]


def test_variants_of_one_province_fail_output_validation(lookups: DimensionLookups) -> None:
    df = pd.DataFrame({"province": ["Siem Reap", "Siemreap"], "period": "2024"}, dtype=object)
    df["total_enterprises"] = pd.array([1, 2], dtype="Int64")
    out = TRANSFORMERS["enterprise_stock"](df, lookups, NOW)
    with pytest.raises(DataValidationError, match="duplicate key"):
        validate_output("enterprise_stock", _output_schema("enterprise_stock", lookups), out)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2024", ("2024", 2024)),
        ("2024-Q1", ("2024-Q1", 2024)),
        ("q1 2024", ("2024-Q1", 2024)),
        ("2024-Q5", None),
        ("24", None),
    ],
)
def test_parse_period(text: str, expected: tuple[str, int] | None) -> None:
    assert parse_period(text) == expected


def test_loader_sends_one_batch_of_plain_python_values(lookups: DimensionLookups) -> None:
    client = MagicMock()
    out = _transform("business_registrations", lookups)
    assert load(DATASET_REGISTRY["business_registrations"], out, client) == 3

    client.insert.assert_called_once()
    table, rows = client.insert.call_args.args
    assert table == "analytics.fact_business_registrations"
    assert client.insert.call_args.kwargs["column_names"] == list(out.columns)
    assert rows[2][:3] == ["2024", 2024, 9530]
    assert rows[0][4] == "PROVISIONAL"
    assert rows[0][-1] == NOW
    client.close.assert_not_called()


def test_loader_keeps_regulation_dates(lookups: DimensionLookups) -> None:
    client = MagicMock()
    load(DATASET_REGISTRY["regulations"], _transform("regulations", lookups), client)
    names = client.insert.call_args.kwargs["column_names"]
    row = dict(zip(names, client.insert.call_args.args[1][0], strict=True))
    assert row["promulgated_date"] == date(2005, 6, 19)
    assert row["regulation_type"] == "Law"
    highlights = row["compliance_highlights"]
    assert highlights and all(isinstance(item, str) for item in highlights)


def test_loader_wraps_errors_and_refuses_empty_batch() -> None:
    dataset = DATASET_REGISTRY["business_registrations"]
    client = MagicMock()
    with pytest.raises(LoadError, match="empty batch"):
        load(dataset, pd.DataFrame(), client)
    client.insert.assert_not_called()
    client.insert.side_effect = DatabaseError("down")
    with pytest.raises(LoadError, match="down"):
        load(dataset, pd.DataFrame({"period_key": ["2024"]}), client)
