"""Tests for multipage navigation and entry point integration in `main.py`."""

from __future__ import annotations

import ast
import importlib
import importlib.util
import re
import sys
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest
from test_config import REQUIRED_ENV_VARS

from cerbi.ui import components as ui

ROOT = Path(__file__).resolve().parent.parent
MAIN_FILE = ROOT / "main.py"


def _load_main_module() -> Any:
    spec = importlib.util.spec_from_file_location("cerbi_main_entry", MAIN_FILE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


app_main = _load_main_module()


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


def _fake_page(path: str, **kwargs: Any) -> dict[str, Any]:
    return {"path": path, **kwargs}


def test_build_navigation_pages_discovers_implemented_pages() -> None:
    grouped = app_main.build_navigation_pages(page_factory=_fake_page)
    assert "Explorer" in grouped
    titles = [page["title"] for page in grouped["Explorer"]]
    assert "Regulation Explorer" in titles
    assert "Submit Activity" in titles
    defaults = [page for pages in grouped.values() for page in pages if page["default"]]
    assert len(defaults) == 1


def test_build_navigation_pages_promotes_overview_when_present(tmp_path: Path) -> None:
    for spec in ui.PAGE_SPECS:
        (tmp_path / spec.filename).write_text("import streamlit as st\n", encoding="utf-8")

    grouped = app_main.build_navigation_pages(tmp_path, page_factory=_fake_page)
    assert list(grouped.keys()) == ["Explorer", "Operations"]
    assert [p["title"] for p in grouped["Explorer"]] == [
        "Overview",
        "Business Explorer",
        "Regulation Explorer",
        "Submit Activity",
    ]
    assert [p["title"] for p in grouped["Operations"]] == [
        "Admin Portal",
        "Datasets & Uploads",
        "Run History",
    ]
    assert grouped["Explorer"][0]["default"] is True
    assert all(not p["default"] for p in grouped["Explorer"][1:])


def test_main_entrypoint_renders_default_page_without_errors(
    monkeypatch: pytest.MonkeyPatch, queries_module: Any
) -> None:
    monkeypatch.setattr(
        queries_module,
        "get_regulations",
        lambda **kwargs: pd.DataFrame(columns=list(queries_module.REGULATION_COLUMNS)),
    )

    # Keep this test offline: every other Overview query fails instantly instead of
    # trying the test-only ClickHouse address. On Windows each refused connection is
    # retried and takes about 2 seconds, which pushed this run past the 30s limit.
    def _no_clickhouse() -> Any:
        raise ConnectionError("ClickHouse is not available in tests")

    monkeypatch.setattr(queries_module, "get_clickhouse_client", _no_clickhouse)
    at = AppTest.from_file(str(MAIN_FILE), default_timeout=30).run()

    assert not at.exception
    sidebar = "\n".join(m.value for m in at.sidebar.markdown)
    assert "CERBI" in sidebar
    page_links = at.sidebar.get("page_link")
    assert any(link.label == "Submit Activity" for link in page_links) or (
        'href="/submit-activity"' in sidebar
    )


def test_main_has_no_raw_sql_forbidden_imports_or_em_dashes() -> None:
    source = MAIN_FILE.read_text(encoding="utf-8")
    assert "—" not in source
    forbidden = {"requests", "confluent_kafka", "clickhouse_connect", "psycopg"}
    sql_pattern = re.compile(
        r"\b(SELECT\s+.+\s+FROM|INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM)\b",
        re.IGNORECASE | re.DOTALL,
    )
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            names = {node.module.split(".")[0]}
        else:
            names = set()
        assert not names & forbidden
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            assert not sql_pattern.search(node.value)
