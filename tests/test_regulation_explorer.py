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

ROWS: list[dict[str, Any]] = [
    {
        "regulation_id": "LAW-2005-COM",
        "title": "Law on Commercial Enterprises",
        "short_name": "LCE 2005",
        "category": "Corporate Law",
        "regulation_type": "Law",
        "document_ref": "NS/RKM/0605/019",
        "issuing_body": "King of the Kingdom of Cambodia",
        "implementing_body": "Ministry of Commerce",
        "promulgated_date": date(2005, 6, 19),
        "effective_date": date(2005, 6, 19),
        "effective_year": 2005,
        "summary": "Legal forms for partnerships and companies.",
        "compliance_highlights": ["Register with the Ministry of Commerce Registrar"],
        "source_url": "https://data.opendevelopmentcambodia.net/laws_record/law-on-commercial-enterprises",
        "status_flag": "FINAL",
        "updated_at": datetime(2026, 12, 14, 5, 0, tzinfo=UTC),
    },
    {
        "regulation_id": "PK-2024-X",
        "title": "Prakas on Example Procedures",
        "short_name": "",
        "category": "Taxation",
        "regulation_type": "Prakas",
        "document_ref": "",
        "issuing_body": "Ministry of Economy and Finance",
        "implementing_body": "",
        "promulgated_date": None,
        "effective_date": None,
        "effective_year": None,
        "summary": "",
        "compliance_highlights": [],
        "source_url": "",
        "status_flag": "PROVISIONAL",
        "updated_at": datetime(2026, 12, 14, 5, 0, tzinfo=UTC),
    },
]
OPTIONS: dict[str, Any] = {
    "regulation_types": ["Law", "Sub-Decree", "Prakas"],
    "issuing_bodies": ["King of the Kingdom of Cambodia", "Ministry of Economy and Finance"],
    "min_year": 2005,
    "max_year": 2023,
    "total": 2,
}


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


def _install_fakes(
    monkeypatch: pytest.MonkeyPatch,
    queries: Any,
    rows: list[dict[str, Any]] | None = None,
    *,
    fail: bool = False,
) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []
    data = ROWS if rows is None else rows

    def fake_options(**_: Any) -> dict[str, Any]:
        if fail:
            raise ConnectionError("clickhouse down")
        return OPTIONS

    def fake_regulations(**kwargs: Any) -> pd.DataFrame:
        calls.append(kwargs)
        return pd.DataFrame(data, columns=list(queries.REGULATION_COLUMNS))

    monkeypatch.setattr(queries, "get_regulation_filter_options", fake_options)
    monkeypatch.setattr(queries, "get_regulations", fake_regulations)
    return calls


def _run(at: AppTest | None = None) -> AppTest:
    app = at or AppTest.from_file(str(PAGE), default_timeout=30)
    return app.run()


def _markdown_text(at: AppTest) -> str:
    return "\n".join(m.value for m in at.markdown)


def test_page_renders_cards_links_and_provenance(
    monkeypatch: pytest.MonkeyPatch, queries_module: Any
) -> None:
    calls = _install_fakes(monkeypatch, queries_module)
    at = _run()

    assert not at.exception
    text = _markdown_text(at)
    assert "Law on Commercial Enterprises" in text
    assert "Prakas on Example Procedures" in text
    assert "2005-06-19" in text
    assert "NS/RKM/0605/019" in text
    assert "Register with the Ministry of Commerce Registrar" in text
    assert "Source link unavailable" in text  # second row has no URL
    assert "Source: Open Development Cambodia" in text
    assert any("historical context only" in c.value for c in at.caption)

    table = at.dataframe[0].value
    assert list(table["Promulgated"]) == ["2005-06-19", "—"]
    assert calls[-1]["keyword"] == ""
    assert calls[-1]["regulation_types"] == ()


def test_filters_are_passed_to_query_layer(
    monkeypatch: pytest.MonkeyPatch, queries_module: Any
) -> None:
    calls = _install_fakes(monkeypatch, queries_module)
    at = _run()

    at.text_input(key="reg_keyword").input("  invest ")
    at.multiselect(key="reg_types").select("Prakas")
    at.multiselect(key="reg_bodies").select("Ministry of Economy and Finance")
    at.slider(key="reg_years").set_value((2010, 2020))
    at = _run(at)

    assert not at.exception
    assert calls[-1] == {
        "start_year": 2010,
        "end_year": 2020,
        "keyword": "invest",
        "regulation_types": ("Prakas",),
        "issuing_bodies": ("Ministry of Economy and Finance",),
    }
    assert any("Active filters" in c.value for c in at.caption)


def test_reset_filters_restores_defaults(
    monkeypatch: pytest.MonkeyPatch, queries_module: Any
) -> None:
    calls = _install_fakes(monkeypatch, queries_module)
    at = _run()
    at.text_input(key="reg_keyword").input("tax")
    at = _run(at)
    assert calls[-1]["keyword"] == "tax"

    next(b for b in at.button if b.label == "Reset Filters").click()
    at = _run(at)
    # Default filters hit the page cache, so check widget state rather than new calls.
    assert at.text_input(key="reg_keyword").value == ""
    assert at.multiselect(key="reg_types").value == []
    assert at.slider(key="reg_years").value == (2005, 2023)
    assert "Law on Commercial Enterprises" in _markdown_text(at)


def test_empty_result_shows_empty_state(
    monkeypatch: pytest.MonkeyPatch, queries_module: Any
) -> None:
    _install_fakes(monkeypatch, queries_module, rows=[])
    at = _run()

    assert not at.exception
    assert "No regulations match" in _markdown_text(at)
    assert len(at.dataframe) == 0


def test_backend_failure_shows_friendly_error(
    monkeypatch: pytest.MonkeyPatch, queries_module: Any
) -> None:
    _install_fakes(monkeypatch, queries_module, fail=True)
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
