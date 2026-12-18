"""Map source names to the keys stored in the `dim_*` tables."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Final

import pandas as pd
from clickhouse_connect.driver.client import Client

from cerbi.db import queries
from cerbi.etl_pipeline.errors import UnknownDimensionError

# Spelling variants that differ from the names in `dim_geography`.
PROVINCE_ALIASES: Final[dict[str, str]] = {
    "Banteay Mean Chey": "KH-1",
    "Kampong Chnang": "KH-4",
    "Kampong Spueu": "KH-5",
    "Kaoh Kong": "KH-9",
    "Kracheh": "KH-10",
    "Mondul Kiri": "KH-11",
    "Mondolkiri": "KH-11",
    "Ratanak Kiri": "KH-16",
    "Ratanakkiri": "KH-16",
    "Rattanakiri": "KH-16",
    "Siemreap": "KH-17",
    "Sihanoukville": "KH-18",
    "Steung Treng": "KH-19",
    "Stueng Treng": "KH-19",
    "Otdar Meanchey": "KH-22",
    "Oddar Mean Chey": "KH-22",
    "Oddor Meanchey": "KH-22",
    "Tbong Khmum": "KH-25",
    "Tboung Khmom": "KH-25",
}

# Source sector label -> `sector_code`, per taxonomy. Add labels only after the team agrees
# on the mapping; an unknown label stops the run.
SECTOR_ALIASES: Final[dict[str, dict[str, str]]] = {"NSSF": {}, "ISIC": {}, "FDI": {}}

TOTAL_LABELS: Final = frozenset({"total", "grand total", "national total", "សរុប", "សរុបរួម"})

_PERIOD = re.compile(r"(?P<y1>\d{4})(?:[- ]?Q(?P<q1>[1-4]))?|Q(?P<q2>[1-4])[- ]?(?P<y2>\d{4})")


def normalize_name(value: str) -> str:
    """Fold case, spacing, hyphens, accents, and Khmer spelling variants."""
    text = unicodedata.normalize("NFKC", value).replace("\u200b", "")
    # Subscript DA and TA look identical and are used interchangeably in Khmer names.
    text = text.replace("\u17d2\u178a", "\u17d2\u178f")
    decomposed = unicodedata.normalize("NFD", text)
    text = "".join(ch for ch in decomposed if not "\u0300" <= ch <= "\u036f")
    return " ".join(re.sub(r"[-_]", " ", text).casefold().split())


def normalize_province(value: str) -> str:
    """Normalize a province name and remove its administrative title."""
    text = normalize_name(value)
    for prefix in ("ខេត្ត", "រាជធានី"):
        text = text.removeprefix(prefix).strip()
    return re.sub(r" (province|municipality|capital)$", "", text)


def is_total_label(value: str) -> bool:
    """Return True for aggregate rows, which would double every sum if loaded."""
    return normalize_name(value) in TOTAL_LABELS


def parse_period(value: str) -> tuple[str, int] | None:
    """Return (`period_key`, year) for `2024`, `2024-Q1`, or `Q1 2024`; None if unreadable."""
    match = _PERIOD.fullmatch(value.strip().upper())
    if match is None:
        return None
    year = match["y1"] or match["y2"]
    quarter = match["q1"] or match["q2"]
    return (f"{year}-Q{quarter}" if quarter else year), int(year)


@dataclass(frozen=True)
class DimensionLookups:
    """In-memory copy of the dimension keys needed by one run."""

    provinces: dict[str, str]
    sectors: dict[str, dict[str, str]]
    period_keys: frozenset[str]

    @classmethod
    def from_frames(
        cls, geography: pd.DataFrame, sector: pd.DataFrame, period: pd.DataFrame
    ) -> DimensionLookups:
        """Build lookups from rows shaped like `dim_geography`, `dim_sector`, `dim_period`."""
        codes = set(geography["province_code"])
        provinces = {
            normalize_province(alias): code
            for alias, code in PROVINCE_ALIASES.items()
            if code in codes
        }
        for row in geography.to_dict("records"):
            for name in ("province_code", "province_name_en", "province_name_kh"):
                if row[name]:
                    provinces[normalize_province(row[name])] = row["province_code"]

        sectors: dict[str, dict[str, str]] = {}
        for taxonomy, rows in sector.groupby("source_taxonomy"):
            known = set(rows["sector_code"])
            names = {
                normalize_name(alias): code
                for alias, code in SECTOR_ALIASES.get(str(taxonomy), {}).items()
                if code in known
            }
            for row in rows.to_dict("records"):
                names[normalize_name(row["sector_name_en"])] = row["sector_code"]
                names[normalize_name(row["sector_code"])] = row["sector_code"]
            sectors[str(taxonomy)] = names
        return cls(provinces, sectors, frozenset(period["period_key"]))

    def dimension_keys(self, dataset_key: str) -> frozenset[str]:
        """Return the province or sector codes a dataset may reference."""
        mappings = {
            "enterprise_stock": self.provinces,
            "sector_enterprises": self.sectors.get("NSSF", {}),
            "fdi_projects": self.sectors.get("FDI", {}),
        }
        return frozenset(mappings.get(dataset_key, {}).values())

    @classmethod
    def from_clickhouse(cls, client: Client | None = None) -> DimensionLookups:
        """Read the current dimension keys from ClickHouse."""
        lookups = cls.from_frames(
            queries.get_dim_geography(client=client),
            queries.get_dim_sector(client=client),
            queries.get_dim_period(client=client),
        )
        if not (lookups.provinces and lookups.sectors and lookups.period_keys):
            raise UnknownDimensionError(
                "Dimension tables are empty; run `python -m cerbi.db.seed` first"
            )
        return lookups
