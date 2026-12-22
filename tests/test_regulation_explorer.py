"""Tests for the Regulation Explorer page (`src/cerbi/ui/pages/3_regulation_explorer.py`).

The page is rendered headlessly with Streamlit's AppTest against a mocked query layer,
so no ClickHouse instance is needed.
"""

from __future__ import annotations

import ast
import importlib
import re
import sys
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest
from test_config import REQUIRED_ENV_VARS

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "src" / "cerbi" / "ui" / "pages" / "3_regulation_explorer.py"
UI_DIR = ROOT / "src" / "cerbi" / "ui"
NOW = datetime(2026, 12, 20, 5, 0, tzinfo=UTC)


def _row(rid: str, title: str, short: str, category: str, year: int | None, **extra: Any) -> dict:
    eff = date(year, 6, 1) if year else None
    return {
        "regulation_id": rid,
        "title": title,
        "short_name": short,
        "category": category,
        "regulation_type": extra.get("regulation_type", "Law"),
        "document_ref": extra.get("document_ref", f"NS/RKM/{rid}"),
        "issuing_body": "King of the Kingdom of Cambodia",
        "implementing_body": extra.get("implementing_body", "Ministry of Commerce"),
        "promulgated_date": eff,
        "effective_date": eff,
        "effective_year": year,
        "summary": extra.get("summary", f"Summary of {title}."),
        "compliance_highlights": extra.get("compliance_highlights", [f"Comply with {short}"]),
        "source_url": extra.get(
            "source_url", f"https://data.opendevelopmentcambodia.net/laws_record/{rid.lower()}"
        ),
        "status_flag": "FINAL",
        "updated_at": NOW,
    }


ROWS = [
    _row("LAW-2005-COM", "Law on Commercial Enterprises", "LCE 2005", "Corporate Law", 2005),
    _row("LAW-2019-ECOM", "Law on E-Commerce", "E-Commerce Law 2019", "Digital Economy", 2020),
    _row("LAW-2021-INV", "Law on Investment", "LoI 2021", "Investment", 2021),
    _row("LAW-2023-TAX", "Law on Taxation", "LoT 2023", "Taxation", 2023),
    _row(
        "PK-X",
        "Prakas without dates",
        "",
        "Taxation",
        None,
        regulation_type="Prakas",
        source_url="",
        compliance_highlights=[],
        summary="",
    ),
]


@pytest.fixture()
def queries_module(monkeypatch: pytest.MonkeyPatch):
    for key, value in REQUIRED_ENV_VARS.items():
        monkeypatch.setenv(key, value)
    for name in ("cerbi.config", "cerbi.db.queries"):
        if name in sys.modules:
            importlib.reload(sys.modules[name])
        else:
            importlib.import_module(name)
    import streamlit as st

    st.cache_data.clear()
    yield sys.modules["cerbi.db.queries"]
    st.cache_data.clear()


def _install(monkeypatch: pytest.MonkeyPatch, queries: Any, rows=None, *, fail=False) -> list:
    calls: list[dict[str, Any]] = []

    def fake_get_regulations(**kwargs: Any) -> pd.DataFrame:
        calls.append(kwargs)
        if fail:
            raise ConnectionError("clickhouse down")
        return pd.DataFrame(
            ROWS if rows is None else rows, columns=list(queries.REGULATION_COLUMNS)
        )

    monkeypatch.setattr(queries, "get_regulations", fake_get_regulations)
    return calls


def _run(at: AppTest | None = None) -> AppTest:
    return (at or AppTest.from_file(str(PAGE), default_timeout=30)).run()


def _text(at: AppTest) -> str:
    return "\n".join(m.value for m in at.markdown) + "\n".join(c.value for c in at.caption)


def _count(at: AppTest) -> str:
    return next(m.value for m in at.markdown if m.value.startswith("#### Regulations"))


def test_page_renders_bento_sections_links_and_provenance(
    monkeypatch: pytest.MonkeyPatch, queries_module: Any
) -> None:
    calls = _install(monkeypatch, queries_module)
    at = _run()

    assert not at.exception
    assert calls == [{"start_year": 0, "end_year": 65535}]  # one read, full range
    assert len(at.expander) == 0  # nothing hidden behind an expander
    assert len(at.dataframe) == 0  # duplicate records table removed
    text = _text(at)
    for expected in (
        "Regulation Explorer",
        "Matching regulations",
        "Latest regulation in effect",
        "Law on Commercial Enterprises",
        "Comply with LCE 2005",
        "Source link unavailable",  # the Prakas row has no URL
        "Source: Open Development Cambodia",
        "historical context only",
    ):
        assert expected in text, expected
    assert _count(at) == "#### Regulations (5)"


def test_filters_show_only_options_with_counts(
    monkeypatch: pytest.MonkeyPatch, queries_module: Any
) -> None:
    _install(monkeypatch, queries_module)
    at = _run()

    assert at.pills(key="reg_facet_regulation_type").options == ["Law (4)", "Prakas (1)"]
    assert at.pills(key="reg_facet_effective_period").options == [
        "2020–2024 (3)",
        "2005–2009 (1)",
        "Undated (1)",
    ]
    assert at.button[0].label == "Reset" and at.button[0].disabled


def test_selecting_a_tag_narrows_results_and_cascades(
    monkeypatch: pytest.MonkeyPatch, queries_module: Any
) -> None:
    _install(monkeypatch, queries_module)
    at = _run()

    at.pills(key="reg_facet_category").set_value(["Taxation"])
    at = _run(at)
    assert not at.exception
    assert _count(at) == "#### Regulations (2)"
    # Other facets now only offer values that still match Taxation.
    assert at.pills(key="reg_facet_effective_period").options == ["2020–2024 (1)", "Undated (1)"]
    assert at.pills(key="reg_facet_regulation_type").options == ["Law (1)", "Prakas (1)"]
    assert not at.button[0].disabled

    at.pills(key="reg_facet_regulation_type").set_value(["Prakas"])
    at = _run(at)
    text = _text(at)
    assert "Showing 1 of 5 regulations." in text
    assert "Latest regulation in effect" not in text  # no duplicate spotlight card
    assert "Prakas without dates" in text


def test_search_always_covers_every_regulation(
    monkeypatch: pytest.MonkeyPatch, queries_module: Any
) -> None:
    """Regression: searching must not say "No results" just because tags are selected."""
    _install(monkeypatch, queries_module)
    at = _run()
    at.pills(key="reg_facet_category").set_value(["Taxation"])
    at = _run(at)
    assert _count(at) == "#### Regulations (2)"

    picker = at.selectbox(key="reg_pick")
    assert len(picker.options) == 5  # every regulation, not just Taxation ones
    picker.set_value("LAW-2019-ECOM")  # a Digital Economy law
    at = _run(at)
    assert not at.exception
    assert "Showing 1 of 5 regulations." in _text(at)
    assert "NS/RKM/LAW-2019-ECOM" in _text(at)
    # The conflicting Taxation tag was cleared instead of producing an empty page.
    assert at.pills(key="reg_facet_category").value == []
    assert at.pills(key="reg_facet_category").options == ["Digital Economy (1)"]


def test_shell_sidebar_and_top_bar(monkeypatch: pytest.MonkeyPatch, queries_module: Any) -> None:
    _install(monkeypatch, queries_module)
    at = _run()
    sidebar = "\n".join(m.value for m in at.sidebar.markdown)
    assert 'aria-current="page"' in sidebar and "Regulation Explorer" in sidebar
    assert "Explorer" in sidebar and "Operations" in sidebar
    assert "stSidebarCollapseButton" in sidebar and "collapsedControl" in sidebar
    assert 'href="/overview"' in sidebar
    assert 'href="/business-explorer"' in sidebar
    assert 'href="/submit-activity"' in sidebar
    assert 'href="/admin"' in sidebar
    assert sidebar.count('title="Coming soon"') == 0  # all 5 pages are implemented
    assert "cerbi-cta" not in sidebar  # no dark promo CTA for unbuilt features
    text = _text(at)
    assert "Official (ODC)" in text and "Compliance points" in text
    assert "—" not in text


def test_reset_restores_everything(monkeypatch: pytest.MonkeyPatch, queries_module: Any) -> None:
    _install(monkeypatch, queries_module)
    at = _run()
    at.pills(key="reg_facet_category").set_value(["Investment"])
    at = _run(at)
    assert "Showing 1 of 5 regulations." in _text(at)

    at.button[0].click()
    at = _run(at)
    assert _count(at) == "#### Regulations (5)"
    assert at.pills(key="reg_facet_category").value == []


def test_no_seeded_data_shows_empty_state(
    monkeypatch: pytest.MonkeyPatch, queries_module: Any
) -> None:
    _install(monkeypatch, queries_module, rows=[])
    at = _run()
    assert not at.exception
    assert "No regulations have been loaded yet" in _text(at)


def test_backend_failure_shows_friendly_error(
    monkeypatch: pytest.MonkeyPatch, queries_module: Any
) -> None:
    _install(monkeypatch, queries_module, fail=True)
    at = _run()
    assert not at.exception
    assert len(at.error) == 1
    assert "clickhouse down" not in at.error[0].value


def test_ui_has_no_raw_sql_or_forbidden_imports() -> None:
    forbidden_modules = {"requests", "confluent_kafka", "clickhouse_connect", "psycopg"}
    sql_pattern = re.compile(
        r"\b(SELECT\s+.+\s+FROM|INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM)\b",
        re.IGNORECASE | re.DOTALL,
    )
    for path in sorted(UI_DIR.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = {alias.name.split(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = {node.module.split(".")[0]}
            else:
                names = set()
            assert not names & forbidden_modules, f"{path.name} imports {names}"
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                assert not sql_pattern.search(node.value), f"raw SQL string in {path.name}"


def test_page_reads_only_through_query_layer() -> None:
    source = PAGE.read_text(encoding="utf-8")
    assert "from cerbi.db import queries" in source
    assert "load_sql" not in source and ".query(" not in source
    assert "st.spinner" not in source  # no loading flash on filter clicks


def test_ui_has_no_em_dashes() -> None:
    for path in sorted(UI_DIR.rglob("*.py")):
        content = path.read_text(encoding="utf-8")
        assert "—" not in content, f"em-dash found in {path.relative_to(ROOT)}"


def test_sparse_metadata_omits_empty_separators(
    monkeypatch: pytest.MonkeyPatch, queries_module: Any
) -> None:
    sparse = [
        {
            **_row(
                "LAW-2005-COM",
                "Law on Commercial Enterprises",
                "LCE 2005",
                "Corporate Law",
                2005,
            ),
            "regulation_type": None,
            "document_ref": None,
            "issuing_body": None,
            "implementing_body": None,
        }
    ]
    _install(monkeypatch, queries_module, rows=sparse)
    at = _run()
    assert not at.exception
    text = _text(at)
    assert "—" not in text
    assert "Not recorded" not in text  # optional missing metadata rows omitted cleanly
    assert "No tags recorded for: Type, Issued by." in text
    assert "Latest regulation in effect" not in text
    assert "Showing 1 of 1 regulations." in text
