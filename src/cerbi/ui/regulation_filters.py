"""Faceted filtering for the Regulation Explorer that never leads to an empty result.

Filters work on the regulations already returned by `cerbi.db.queries.get_regulations()`
(no SQL here). Within one facet, selected values are OR-ed; across facets they are AND-ed.
Every option offered for a facet is computed *given the other active filters*, so choosing
any offered option keeps at least one matching regulation (see `normalize_filters`).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace

import pandas as pd

# Facet column -> label shown in the UI (document tags already stored on each regulation).
FACETS: dict[str, str] = {
    "category": "Category",
    "effective_period": "Effective period",
    "regulation_type": "Type",
    "issuing_body": "Issued by",
}
PERIOD_YEARS = 5
UNDATED = "Undated"


def period_label(year: object) -> str:
    """5-year bucket for an effective year, e.g. 2021 -> "2020–2024"; missing -> "Undated"."""
    value = pd.to_numeric(pd.Series([year]), errors="coerce").iloc[0]
    if pd.isna(value):
        return UNDATED
    start = int(value) // PERIOD_YEARS * PERIOD_YEARS
    return f"{start}–{start + PERIOD_YEARS - 1}"


def with_period(df: pd.DataFrame) -> pd.DataFrame:
    """Return a copy of `df` with the derived `effective_period` facet column."""
    out = df.copy()
    years = out["effective_year"] if "effective_year" in out.columns else pd.Series(index=out.index)
    out["effective_period"] = [period_label(y) for y in years]
    return out


@dataclass(frozen=True)
class RegulationFilters:
    """The explorer's current selection. Empty values mean "no filter"."""

    facets: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    regulation_id: str | None = None

    def selected(self, facet: str) -> tuple[str, ...]:
        return tuple(self.facets.get(facet, ()))

    @property
    def is_active(self) -> bool:
        return bool(any(self.facets.values()) or self.regulation_id)


def _text(series: pd.Series) -> pd.Series:
    return series.fillna("").astype(str).str.strip()


def _mask(
    df: pd.DataFrame,
    filters: RegulationFilters,
    *,
    skip_facet: str | None = None,
    skip_regulation: bool = False,
) -> pd.Series:
    mask = pd.Series(True, index=df.index)
    for facet in FACETS:
        values = filters.selected(facet)
        if facet != skip_facet and values and facet in df.columns:
            mask &= _text(df[facet]).isin(values)
    if not skip_regulation and filters.regulation_id and "regulation_id" in df.columns:
        mask &= _text(df["regulation_id"]) == filters.regulation_id
    return mask


def apply_filters(df: pd.DataFrame, filters: RegulationFilters) -> pd.DataFrame:
    """Return the regulations matching every active filter."""
    if df.empty:
        return df
    return df.loc[_mask(df, filters)]


def facet_options(
    df: pd.DataFrame, filters: RegulationFilters, facet: str
) -> list[tuple[str, int]]:
    """Values of `facet` that still match the *other* filters, with their counts.

    Sorted by count (descending), then name. Blank values are not offered.
    """
    if df.empty or facet not in df.columns:
        return []
    values = _text(df.loc[_mask(df, filters, skip_facet=facet), facet])
    counts = values[values != ""].value_counts()
    return sorted(((str(k), int(v)) for k, v in counts.items()), key=lambda kv: (-kv[1], kv[0]))


def regulation_options(df: pd.DataFrame, filters: RegulationFilters) -> list[tuple[str, str]]:
    """(regulation_id, label) pairs matching the other filters, for the "Find" picker."""
    if df.empty:
        return []
    rows = df.loc[_mask(df, filters, skip_regulation=True)]
    options: list[tuple[str, str]] = []
    for _, row in rows.iterrows():
        short = str(row.get("short_name") or "").strip()
        title = str(row.get("title") or "").strip()
        label = f"{short} — {title}" if short and short != title else title or short
        options.append((str(row["regulation_id"]), label))
    return sorted(options, key=lambda item: item[1].lower())


def normalize_filters(df: pd.DataFrame, filters: RegulationFilters) -> RegulationFilters:
    """Drop selections that would leave no results, until the selection is stable.

    Removing a selection only widens the result, so this always converges. Afterwards every
    selected value matches at least one regulation together with all other filters.
    """
    current = filters
    for _ in range(len(FACETS) + 3):
        facets = {
            facet: tuple(
                v
                for v in current.selected(facet)
                if v in {opt for opt, _ in facet_options(df, current, facet)}
            )
            for facet in FACETS
        }
        updated = replace(current, facets={k: v for k, v in facets.items() if v})
        if updated.regulation_id and updated.regulation_id not in {
            rid for rid, _ in regulation_options(df, updated)
        }:
            updated = replace(updated, regulation_id=None)
        if updated == current:
            return current
        current = updated
    return current
