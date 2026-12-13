"""Unit tests for cerbi.config settings validation and dataset registry."""

from __future__ import annotations

import importlib
import os
import subprocess
import sys

import pytest
from pydantic import ValidationError

REQUIRED_ENV_VARS: dict[str, str] = {
    "POSTGRES_HOST": "localhost",
    "POSTGRES_PORT": "5432",
    "POSTGRES_DB": "cerbi_oltp",
    "POSTGRES_USER": "cerbi_user",
    "POSTGRES_PASSWORD": "test_pg_password",
    "CLICKHOUSE_HOST": "localhost",
    "CLICKHOUSE_HTTP_PORT": "8123",
    "CLICKHOUSE_NATIVE_PORT": "9000",
    "CLICKHOUSE_DB": "analytics",
    "CLICKHOUSE_USER": "cerbi_analytics",
    "CLICKHOUSE_PASSWORD": "test_ch_password",
    "KAFKA_BOOTSTRAP_SERVERS": "localhost:9092",
    "DEBEZIUM_CONNECT_URL": "http://localhost:8083",
    "CDC_TOPIC_PREFIX": "cerbi",
    "DATAEF_BASE_URL": "https://data.mef.gov.kh/api/v1/public-datasets",
}


def _load_config(monkeypatch: pytest.MonkeyPatch):
    """Import or reload cerbi.config with all required env vars populated."""
    for key, value in REQUIRED_ENV_VARS.items():
        monkeypatch.setenv(key, value)
    if "cerbi.config" in sys.modules:
        return importlib.reload(sys.modules["cerbi.config"])
    return importlib.import_module("cerbi.config")


def test_import_settings_raises_validation_error_when_env_missing(tmp_path) -> None:
    """Importing settings from cerbi.config must fail loud without required env vars."""
    clean_env = {
        key: value
        for key, value in os.environ.items()
        if key not in REQUIRED_ENV_VARS
        and key not in {"ODC_REGULATIONS_URL", "LOG_LEVEL"}
    }
    result = subprocess.run(
        [sys.executable, "-c", "from cerbi.config import settings"],
        cwd=tmp_path,
        env=clean_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert "ValidationError" in result.stderr


def test_settings_loads_valid_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Settings validates and exposes typed fields and derived DSN."""
    config = _load_config(monkeypatch)
    s = config.Settings(_env_file=None)

    assert s.postgres_host == "localhost"
    assert s.postgres_port == 5432
    assert s.clickhouse_http_port == 8123
    assert s.clickhouse_native_port == 9000
    assert s.dataef_base_url == "https://data.mef.gov.kh/api/v1/public-datasets"
    assert s.log_level == "INFO"
    assert s.postgres_dsn == (
        "postgresql+psycopg://cerbi_user:test_pg_password@localhost:5432/cerbi_oltp"
    )


def test_settings_rejects_missing_password(monkeypatch: pytest.MonkeyPatch) -> None:
    """Missing a single required credential raises ValidationError."""
    config = _load_config(monkeypatch)
    monkeypatch.delenv("POSTGRES_PASSWORD", raising=False)

    with pytest.raises(ValidationError):
        config.Settings(_env_file=None)


def test_dataset_registry_contains_five_official_sources(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """DATASET_REGISTRY defines all 4 DataEF API sources and 1 ODC CSV source."""
    config = _load_config(monkeypatch)
    registry = config.DATASET_REGISTRY

    assert len(registry) == 5

    dataef_sources = [
        ds for ds in registry.values() if ds.source_type == config.SourceType.DATAEF_API
    ]
    csv_sources = [
        ds for ds in registry.values() if ds.source_type == config.SourceType.CSV
    ]
    assert len(dataef_sources) == 4
    assert len(csv_sources) == 1

    expected = {
        "business_registrations": (
            "pd_688aee7f79fe4d000707d9b0",
            "analytics.fact_business_registrations",
        ),
        "enterprise_stock": (
            "pd_67e4cddddbc953000126f566",
            "analytics.fact_enterprise_stock",
        ),
        "sector_enterprises": (
            "pd_67a5872666a35300013bf9c0",
            "analytics.fact_sector_enterprises",
        ),
        "fdi_projects": (
            "pd_67726a4693d4f00001fc5770",
            "analytics.fact_fdi_projects",
        ),
        "regulations": (
            "odc_regulations.csv",
            "analytics.dim_regulation",
        ),
    }

    for key, (source_id, target_table) in expected.items():
        entry = registry[key]
        assert entry.key == key
        assert entry.source_id == source_id
        assert entry.target_table == target_table
        assert entry.pandera_contract.startswith("cerbi.etl_pipeline.validators.")
        assert entry.transformer.startswith("cerbi.etl_pipeline.transformers.")
        assert len(entry.supported_filters) >= 1
