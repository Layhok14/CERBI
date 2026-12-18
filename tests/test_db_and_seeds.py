"""Unit tests for DB client helpers, seed CSV integrity, and ClickHouse seed loader."""

from __future__ import annotations

import importlib
import sys
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from test_config import REQUIRED_ENV_VARS

SEED_DIR = Path(__file__).resolve().parent.parent / "data" / "seed"


def _load_module(name: str, monkeypatch: pytest.MonkeyPatch):
    for key, value in REQUIRED_ENV_VARS.items():
        monkeypatch.setenv(key, value)
    if "cerbi.config" in sys.modules:
        importlib.reload(sys.modules["cerbi.config"])
    else:
        importlib.import_module("cerbi.config")
    if name in sys.modules:
        return importlib.reload(sys.modules[name])
    return importlib.import_module(name)


def test_postgres_kwargs_come_from_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    pg = _load_module("cerbi.db.postgres", monkeypatch)
    kwargs = pg.get_connection_kwargs()

    assert kwargs["host"] == REQUIRED_ENV_VARS["POSTGRES_HOST"]
    assert kwargs["port"] == int(REQUIRED_ENV_VARS["POSTGRES_PORT"])
    assert kwargs["dbname"] == REQUIRED_ENV_VARS["POSTGRES_DB"]
    assert kwargs["user"] == REQUIRED_ENV_VARS["POSTGRES_USER"]
    assert kwargs["password"] == REQUIRED_ENV_VARS["POSTGRES_PASSWORD"]


def test_postgres_health_check_handles_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    pg = _load_module("cerbi.db.postgres", monkeypatch)
    monkeypatch.setattr(pg.psycopg, "connect", MagicMock(side_effect=RuntimeError("down")))
    assert pg.check_postgres_health() is False


def test_clickhouse_client_uses_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    ch = _load_module("cerbi.db.clickhouse", monkeypatch)
    fake_client = MagicMock()
    fake_client.ping.return_value = True
    mock_get_client = MagicMock(return_value=fake_client)
    monkeypatch.setattr(ch.clickhouse_connect, "get_client", mock_get_client)

    client = ch.get_clickhouse_client()
    assert client is fake_client
    mock_get_client.assert_called_once_with(
        host=REQUIRED_ENV_VARS["CLICKHOUSE_HOST"],
        port=int(REQUIRED_ENV_VARS["CLICKHOUSE_HTTP_PORT"]),
        username=REQUIRED_ENV_VARS["CLICKHOUSE_USER"],
        password=REQUIRED_ENV_VARS["CLICKHOUSE_PASSWORD"],
        database=REQUIRED_ENV_VARS["CLICKHOUSE_DB"],
    )
    assert ch.check_clickhouse_health() is True
    fake_client.close.assert_called_once()


def test_seed_csv_dim_geography_integrity(monkeypatch: pytest.MonkeyPatch) -> None:
    seed = _load_module("cerbi.db.seed", monkeypatch)
    rows = seed.read_seed_csv("dim_geography.csv", seed_dir=SEED_DIR)

    assert len(rows) == 25
    codes = [r["province_code"] for r in rows]
    assert len(set(codes)) == 25
    assert all(code.startswith("KH-") for code in codes)
    assert "KH-12" in codes
    assert all(r["province_name_en"].strip() for r in rows)
    assert all(r["province_name_kh"].strip() for r in rows)


def test_seed_csv_dim_sector_integrity(monkeypatch: pytest.MonkeyPatch) -> None:
    seed = _load_module("cerbi.db.seed", monkeypatch)
    rows = seed.read_seed_csv("dim_sector.csv", seed_dir=SEED_DIR)

    assert len(rows) >= 20
    keys = [(r["source_taxonomy"], r["sector_code"]) for r in rows]
    assert len(set(keys)) == len(rows)
    assert {"ISIC", "NSSF"}.issubset({r["source_taxonomy"] for r in rows})


def test_seed_csv_regulations_integrity(monkeypatch: pytest.MonkeyPatch) -> None:
    seed = _load_module("cerbi.db.seed", monkeypatch)
    rows = seed.read_seed_csv("regulations.csv", seed_dir=SEED_DIR)

    assert len(rows) == 4
    ids = [r["regulation_id"] for r in rows]
    assert len(set(ids)) == 4
    assert all(r["source_url"].startswith("https://") for r in rows)


def test_build_dim_period_rows_and_load_dimensions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seed = _load_module("cerbi.db.seed", monkeypatch)
    period_rows = seed.build_dim_period_rows(updated_at=datetime.now(UTC))
    assert len(period_rows) == 25  # 2005..2025 (21) + 2024-Q1..Q4 (4)

    fake_client = MagicMock()
    counts = seed.load_dimensions(client=fake_client, seed_dir=SEED_DIR)
    assert counts == {
        "dim_geography": 25,
        "dim_sector": 29,
        "dim_regulation": 4,
        "dim_period": 25,
    }
    assert fake_client.insert.call_count == 4
    fake_client.close.assert_not_called()
