"""Tests for `cerbi.ui.regulation_filters`: faceted filtering that never returns nothing."""

from __future__ import annotations

import csv
import itertools
import random
from dataclasses import replace
from pathlib import Path

import pandas as pd
import pytest

from cerbi.ui.regulation_filters import (
    FACETS,
    UNDATED,
    RegulationFilters,
    apply_filters,
    facet_options,
    normalize_filters,
    period_label,
    regulation_options,
    with_period,
)

SEED = Path(__file__).resolve().parent.parent / "data" / "seed" / "regulations.csv"


def _seed_df() -> pd.DataFrame:
    with SEED.open(encoding="utf-8-sig", newline="") as handle:
        return with_period(pd.DataFrame(list(csv.DictReader(handle))))


def _synthetic_df(n: int = 40, seed: int = 0) -> pd.DataFrame:
    rng = random.Random(seed)
    rows = [
        {
            "regulation_id": f"R{i}",
            "title": f"Regulation {i}",
            "short_name": f"R{i}",
            "category": rng.choice(["Taxation", "Investment", "Corporate Law", "Digital", ""]),
            "regulation_type": rng.choice(["Law", "Sub-Decree", "Prakas"]),
            "issuing_body": rng.choice(["King", "Royal Government", "MoC", "MEF"]),
            "effective_year": rng.choice([None, 2005, 2012, 2016, 2019, 2021, 2023]),
        }
        for i in range(n)
    ]
    return with_period(pd.DataFrame(rows))


def _with(filters: RegulationFilters, facet: str, values: tuple[str, ...]) -> RegulationFilters:
    facets = dict(filters.facets)
    facets[facet] = values
    return replace(filters, facets={k: v for k, v in facets.items() if v})


@pytest.mark.parametrize(
    ("year", "label"),
    [
        (2005, "2005–2009"),
        (2009, "2005–2009"),
        (2021, "2020–2024"),
        ("2023", "2020–2024"),
        (None, UNDATED),
        ("", UNDATED),
    ],
)
def test_period_label(year: object, label: str) -> None:
    assert period_label(year) == label


def test_facet_options_have_counts_and_skip_blanks() -> None:
    df = _seed_df()
    assert facet_options(df, RegulationFilters(), "effective_period") == [
        ("2020–2024", 3),
        ("2005–2009", 1),
    ]
    synthetic = _synthetic_df()
    assert all(value for value, _ in facet_options(synthetic, RegulationFilters(), "category"))


def test_options_cascade_from_other_filters() -> None:
    df = _seed_df()
    investment = _with(RegulationFilters(), "category", ("Investment",))
    assert facet_options(df, investment, "effective_period") == [("2020–2024", 1)]
    # The facet's own selection does not hide its other options (OR within a facet).
    assert len(facet_options(df, investment, "category")) == 4
    assert [rid for rid, _ in regulation_options(df, investment)] == ["LAW-2021-INV"]


def test_apply_filters_or_within_and_across_facets() -> None:
    df = _seed_df()
    two = _with(RegulationFilters(), "category", ("Investment", "Taxation"))
    assert sorted(apply_filters(df, two)["regulation_id"]) == ["LAW-2021-INV", "LAW-2023-TAX"]
    narrowed = _with(two, "effective_period", ("2020–2024",))
    assert len(apply_filters(df, narrowed)) == 2
    picked = replace(narrowed, regulation_id="LAW-2023-TAX")
    assert list(apply_filters(df, picked)["regulation_id"]) == ["LAW-2023-TAX"]


def test_normalize_drops_selections_that_would_empty_the_result() -> None:
    df = _seed_df()
    stale = RegulationFilters(
        facets={"category": ("Investment",), "effective_period": ("2005–2009",)},
        regulation_id="LAW-2019-ECOM",
    )
    assert apply_filters(df, stale).empty
    fixed = normalize_filters(df, stale)
    assert not apply_filters(df, fixed).empty
    # The explicit pick is the most specific choice; the conflicting tags are dropped.
    assert fixed == RegulationFilters(regulation_id="LAW-2019-ECOM")
    unknown = RegulationFilters(facets={"regulation_type": ("Prakas",)})
    assert normalize_filters(df, unknown) == RegulationFilters()


@pytest.mark.parametrize("df_factory", [_seed_df, _synthetic_df])
def test_every_offered_option_keeps_results(df_factory) -> None:
    """Exhaustive over the seed data and sampled over messy data: no click can empty the page."""
    df = df_factory()
    rng = random.Random(1)
    for _ in range(300):
        filters = RegulationFilters()
        for _step in range(5):
            facet = rng.choice(list(FACETS))
            options = facet_options(df, filters, facet)
            if not options:  # every remaining regulation has this tag blank
                continue
            value = rng.choice(options)[0]
            current = set(filters.selected(facet)) ^ {value}  # toggle like a pill
            filters = normalize_filters(df, _with(filters, facet, tuple(sorted(current))))
            assert not apply_filters(df, filters).empty
            for rid, _ in regulation_options(df, filters):
                assert not apply_filters(df, replace(filters, regulation_id=rid)).empty


def test_all_single_choices_on_seed_data_return_results() -> None:
    df = _seed_df()
    for facets in itertools.product(
        *[[None, *[v for v, _ in facet_options(df, RegulationFilters(), f)]] for f in FACETS]
    ):
        filters = normalize_filters(
            df,
            RegulationFilters(
                facets={f: (v,) for f, v in zip(FACETS, facets, strict=True) if v is not None}
            ),
        )
        assert not apply_filters(df, filters).empty


def test_empty_dataframe_is_safe() -> None:
    empty = with_period(pd.DataFrame(columns=["regulation_id", "category", "effective_year"]))
    assert facet_options(empty, RegulationFilters(), "category") == []
    assert regulation_options(empty, RegulationFilters()) == []
    assert apply_filters(empty, RegulationFilters()).empty
