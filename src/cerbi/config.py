"""Centralized application settings and official dataset registry."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class SourceType(StrEnum):
    """Supported ingestion source types for official batch datasets."""

    DATAEF_API = "dataef_api"
    CSV = "csv"


class MeasureType(StrEnum):
    """Analytical grain classification for official datasets."""

    FLOW = "flow"
    STOCK = "stock"
    REFERENCE = "reference"


@dataclass(frozen=True)
class DatasetConfig:
    """Metadata describing an official batch dataset in the ETL pipeline."""

    key: str
    name: str
    source_type: SourceType
    source_id: str
    target_table: str
    pandera_contract: str
    transformer: str
    measure_type: MeasureType
    coverage: str
    supported_filters: tuple[str, ...]
    description: str = ""


class Settings(BaseSettings):
    """Validated runtime configuration loaded from environment variables / `.env`."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # PostgreSQL 17 (OLTP & Debezium source)
    postgres_host: str = Field(..., min_length=1)
    postgres_port: int = Field(..., ge=1, le=65535)
    postgres_db: str = Field(..., min_length=1)
    postgres_user: str = Field(..., min_length=1)
    postgres_password: str = Field(..., min_length=1)

    # ClickHouse (Analytical warehouse)
    clickhouse_host: str = Field(..., min_length=1)
    clickhouse_http_port: int = Field(..., ge=1, le=65535)
    clickhouse_native_port: int = Field(..., ge=1, le=65535)
    clickhouse_db: str = Field(..., min_length=1)
    clickhouse_user: str = Field(..., min_length=1)
    clickhouse_password: str = Field(..., min_length=1)

    # Kafka (KRaft) & Debezium Connect
    kafka_bootstrap_servers: str = Field(..., min_length=1)
    debezium_connect_url: str = Field(..., min_length=1)
    cdc_topic_prefix: str = Field(..., min_length=1)
    cdc_consumer_group_id: str = Field(default="cerbi-cdc-consumer", min_length=1)
    debezium_connector_name: str = Field(default="cerbi-postgres-connector", min_length=1)

    # Batch ETL & External APIs
    dataef_base_url: str = Field(..., min_length=1)
    odc_regulations_url: str = Field(
        default="https://data.opendevelopmentcambodia.net/en/laws_record/",
        min_length=1,
    )
    log_level: str = Field(default="INFO", min_length=1)

    # Local filesystem paths
    raw_data_dir: Path = Path("data/raw")
    seed_data_dir: Path = Path("data/seed")

    # Admin portal sign-in (optional; set ADMIN_PASSWORD_HASH in `.env` to enable login)
    admin_username: str = Field(default="admin", min_length=1)
    admin_password_hash: str = Field(default="")
    admin_password: str = Field(default="")

    @property
    def postgres_dsn(self) -> str:
        """Return a psycopg-compatible PostgreSQL connection URI."""
        return (
            f"postgresql+psycopg://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )


# Regulation instrument types offered by the Regulation Explorer filter (`dim_regulation`).
REGULATION_TYPES: Final[tuple[str, ...]] = ("Law", "Sub-Decree", "Prakas")

DATASET_REGISTRY: Final[dict[str, DatasetConfig]] = {
    "business_registrations": DatasetConfig(
        key="business_registrations",
        name="New Business Registration",
        source_type=SourceType.DATAEF_API,
        source_id="pd_688aee7f79fe4d000707d9b0",
        target_table="analytics.fact_business_registrations",
        pandera_contract="cerbi.etl_pipeline.validators.business_registrations_schema",
        transformer="cerbi.etl_pipeline.transformers.transform_business_registrations",
        measure_type=MeasureType.FLOW,
        coverage="2022–2024",
        supported_filters=("year",),
        description="Annual new business registrations flow time series from DataEF.",
    ),
    "enterprise_stock": DatasetConfig(
        key="enterprise_stock",
        name="Total Enterprises by Province",
        source_type=SourceType.DATAEF_API,
        source_id="pd_67e4cddddbc953000126f566",
        target_table="analytics.fact_enterprise_stock",
        pandera_contract="cerbi.etl_pipeline.validators.enterprise_stock_schema",
        transformer="cerbi.etl_pipeline.transformers.transform_enterprise_stock",
        measure_type=MeasureType.STOCK,
        coverage="2024",
        supported_filters=("province", "year"),
        description="Spatial enterprise stock counts broken down by province from DataEF.",
    ),
    "sector_enterprises": DatasetConfig(
        key="sector_enterprises",
        name="Registered Enterprises by NSSF Sector",
        source_type=SourceType.DATAEF_API,
        source_id="pd_67a5872666a35300013bf9c0",
        target_table="analytics.fact_sector_enterprises",
        pandera_contract="cerbi.etl_pipeline.validators.sector_enterprises_schema",
        transformer="cerbi.etl_pipeline.transformers.transform_sector_enterprises",
        measure_type=MeasureType.STOCK,
        coverage="2022",
        supported_filters=("sector", "year"),
        description="Sectoral enterprise stock counts classified by NSSF sector from DataEF.",
    ),
    "fdi_projects": DatasetConfig(
        key="fdi_projects",
        name="Approved FDI Projects by Sector",
        source_type=SourceType.DATAEF_API,
        source_id="pd_67726a4693d4f00001fc5770",
        target_table="analytics.fact_fdi_projects",
        pandera_contract="cerbi.etl_pipeline.validators.fdi_projects_schema",
        transformer="cerbi.etl_pipeline.transformers.transform_fdi_projects",
        measure_type=MeasureType.FLOW,
        coverage="Q1 2024",
        supported_filters=("sector", "year"),
        description="Approved foreign direct investment project flows by sector from DataEF.",
    ),
    "regulations": DatasetConfig(
        key="regulations",
        name="Cambodian Business Laws (4 Acts)",
        source_type=SourceType.CSV,
        source_id="regulations.csv",
        target_table="analytics.dim_regulation",
        pandera_contract="cerbi.etl_pipeline.validators.regulations_schema",
        transformer="cerbi.etl_pipeline.transformers.transform_regulations",
        measure_type=MeasureType.REFERENCE,
        coverage="2005–2025",
        supported_filters=("year",),
        description="Curated ODC reference timeline of key Cambodian business laws.",
    ),
}

# Fail loud at import time when required environment variables are missing.
settings = Settings()
