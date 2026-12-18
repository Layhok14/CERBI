"""Idempotent loader for static reference seed CSVs into ClickHouse dimensions."""

from __future__ import annotations

import csv
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from clickhouse_connect.driver.client import Client

from cerbi.config import settings
from cerbi.db.clickhouse import get_clickhouse_client


def read_seed_csv(filename: str, seed_dir: Path | None = None) -> list[dict[str, str]]:
    """Read a UTF-8 seed CSV file from `data/seed/` into a list of row dicts."""
    base_dir = seed_dir if seed_dir is not None else settings.seed_data_dir
    path = base_dir / filename
    with path.open("r", encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def _parse_iso_date(value: str) -> date | None:
    stripped = value.strip()
    return date.fromisoformat(stripped) if stripped else None


def _parse_optional_int(value: str) -> int | None:
    stripped = value.strip()
    return int(stripped) if stripped else None


def _parse_pipe_list(value: str) -> list[str]:
    """Split a `|`-separated seed cell into trimmed, non-empty items."""
    return [item.strip() for item in value.split("|") if item.strip()]


def build_dim_period_rows(
    start_year: int = 2005,
    end_year: int = 2025,
    *,
    updated_at: datetime,
) -> list[list[Any]]:
    """Generate annual period rows (`start_year`..`end_year`) and 2024 quarterly rows."""
    rows: list[list[Any]] = []
    for year in range(start_year, end_year + 1):
        rows.append(
            [
                str(year),
                year,
                None,
                "YEAR",
                date(year, 1, 1),
                date(year, 12, 31),
                updated_at,
            ]
        )

    quarter_bounds = [
        (1, (1, 1), (3, 31)),
        (2, (4, 1), (6, 30)),
        (3, (7, 1), (9, 30)),
        (4, (10, 1), (12, 31)),
    ]
    for quarter, (sm, sd), (em, ed) in quarter_bounds:
        rows.append(
            [
                f"2024-Q{quarter}",
                2024,
                quarter,
                "QUARTER",
                date(2024, sm, sd),
                date(2024, em, ed),
                updated_at,
            ]
        )
    return rows


def load_dimensions(
    client: Client | None = None,
    seed_dir: Path | None = None,
) -> dict[str, int]:
    """Idempotently load `dim_geography`, `dim_sector`, `dim_regulation`, and `dim_period`."""
    own_client = client is None
    active_client = client if client is not None else get_clickhouse_client()
    now_utc = datetime.now(UTC)

    try:
        geo_records = read_seed_csv("dim_geography.csv", seed_dir)
        geo_rows = [
            [
                row["province_code"].strip(),
                row["province_name_en"].strip(),
                row["province_name_kh"].strip(),
                row["region"].strip(),
                int(row["is_national"]),
                now_utc,
            ]
            for row in geo_records
        ]
        active_client.insert(
            "analytics.dim_geography",
            geo_rows,
            column_names=[
                "province_code",
                "province_name_en",
                "province_name_kh",
                "region",
                "is_national",
                "updated_at",
            ],
        )

        sector_records = read_seed_csv("dim_sector.csv", seed_dir)
        sector_rows = [
            [
                row["sector_code"].strip(),
                row["isic_section"].strip(),
                row["sector_name_en"].strip(),
                row["source_taxonomy"].strip(),
                now_utc,
            ]
            for row in sector_records
        ]
        active_client.insert(
            "analytics.dim_sector",
            sector_rows,
            column_names=[
                "sector_code",
                "isic_section",
                "sector_name_en",
                "source_taxonomy",
                "updated_at",
            ],
        )

        reg_records = read_seed_csv("regulations.csv", seed_dir)
        reg_rows = [
            [
                row["regulation_id"].strip(),
                row["title"].strip(),
                row["short_name"].strip(),
                row["category"].strip(),
                row["regulation_type"].strip(),
                row["document_ref"].strip(),
                row["issuing_body"].strip(),
                row["implementing_body"].strip(),
                _parse_iso_date(row["promulgated_date"]),
                _parse_iso_date(row["effective_date"]),
                _parse_optional_int(row["effective_year"]),
                row["summary"].strip(),
                _parse_pipe_list(row["compliance_highlights"]),
                row["source_url"].strip(),
                row["status_flag"].strip(),
                now_utc,
            ]
            for row in reg_records
        ]
        active_client.insert(
            "analytics.dim_regulation",
            reg_rows,
            column_names=[
                "regulation_id",
                "title",
                "short_name",
                "category",
                "regulation_type",
                "document_ref",
                "issuing_body",
                "implementing_body",
                "promulgated_date",
                "effective_date",
                "effective_year",
                "summary",
                "compliance_highlights",
                "source_url",
                "status_flag",
                "updated_at",
            ],
        )

        period_rows = build_dim_period_rows(updated_at=now_utc)
        active_client.insert(
            "analytics.dim_period",
            period_rows,
            column_names=[
                "period_key",
                "year",
                "quarter",
                "period_type",
                "start_date",
                "end_date",
                "updated_at",
            ],
        )

        return {
            "dim_geography": len(geo_rows),
            "dim_sector": len(sector_rows),
            "dim_regulation": len(reg_rows),
            "dim_period": len(period_rows),
        }
    finally:
        if own_client:
            active_client.close()


if __name__ == "__main__":
    counts = load_dimensions()
    print(f"Loaded ClickHouse dimensions: {counts}")
