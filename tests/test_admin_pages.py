"""Tests for the split Admin pages: Datasets & Uploads and Run History."""

from __future__ import annotations

import importlib
import sys
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest
from test_config import REQUIRED_ENV_VARS

from cerbi.config import DATASET_REGISTRY
from cerbi.ui import auth

PAGES_DIR = Path(__file__).resolve().parent.parent / "src" / "cerbi" / "ui" / "pages"
DATASETS_PAGE = PAGES_DIR / "6_admin_datasets.py"
HISTORY_PAGE = PAGES_DIR / "7_admin_history.py"
NOW = datetime(2026, 12, 22, 4, 0, tzinfo=UTC)


def _history_df() -> pd.DataFrame:
    rows = [
        ("r2", "fdi_projects", "FAILED", 3, 3, 0, 0, NOW, NOW, "LoadError: boom"),
        ("r1", "regulations", "SUCCESS", 4, 4, 0, 4, NOW, NOW, None),
    ]
    columns = [
        "run_id",
        "dataset_name",
        "status",
        "rows_extracted",
        "rows_validated",
        "rows_rejected",
        "rows_loaded",
        "started_at",
        "finished_at",
        "error_message",
    ]
    return pd.DataFrame(rows, columns=columns)


@pytest.fixture()
def admin_env(monkeypatch: pytest.MonkeyPatch):
    for key, value in REQUIRED_ENV_VARS.items():
        monkeypatch.setenv(key, value)
    for name in ("cerbi.config", "cerbi.db.queries"):
        if name in sys.modules:
            importlib.reload(sys.modules[name])
        else:
            importlib.import_module(name)
    import streamlit as st

    st.cache_data.clear()
    yield
    st.cache_data.clear()


def test_datasets_page_lists_sources_and_opens_row_viewer(
    admin_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cerbi.db import queries

    monkeypatch.setattr(
        queries,
        "get_table_freshness",
        lambda table: {"row_count": 3, "last_updated": NOW},
    )
    monkeypatch.setattr(queries, "get_pipeline_run_history", lambda **kwargs: _history_df())
    monkeypatch.setattr(
        queries,
        "get_fdi_projects",
        lambda **kwargs: pd.DataFrame(
            [{"sector_name_en": "Garment", "investment_usd_millions": 162.5}]
        ),
    )

    at = AppTest.from_file(str(DATASETS_PAGE), default_timeout=30)
    at.session_state[auth.ADMIN_SESSION_KEY] = "admin"
    at = at.run()
    assert not at.exception
    for key in DATASET_REGISTRY:
        assert at.button(key=f"adm_ds_run_{key}").label == "Run ETL"
        assert at.button(key=f"adm_ds_view_{key}").label == "View rows"

    at.button(key="adm_ds_view_fdi_projects").click().run()
    assert not at.exception
    assert len(at.dataframe) == 1
    assert at.button(key="adm_ds_back").label == "Back to datasets"


def test_history_page_shows_kpis_errors_and_search(
    admin_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cerbi.db import queries

    monkeypatch.setattr(queries, "get_pipeline_run_history", lambda **kwargs: _history_df())

    at = AppTest.from_file(str(HISTORY_PAGE), default_timeout=30)
    at.session_state[auth.ADMIN_SESSION_KEY] = "admin"
    at = at.run()
    assert not at.exception
    text = "\n".join(m.value for m in at.markdown)
    assert "Run History" in text
    assert "LoadError: boom" in text
    assert "Cambodian Business Laws" in text

    at.text_input(key="adm_hist_search").set_value("fdi").run()
    assert not at.exception
    filtered = "\n".join(m.value for m in at.markdown)
    assert "Approved FDI Projects by Sector" in filtered
    assert "Cambodian Business Laws" not in filtered


def test_admin_pages_only_call_helpers_that_exist() -> None:
    """Every `admin.<name>` used by an admin page must exist in `cerbi.ui.admin_data`."""
    import ast

    from cerbi.ui import admin_data

    for page in ("5_data_management.py", "6_admin_datasets.py", "7_admin_history.py"):
        tree = ast.parse((PAGES_DIR / page).read_text(encoding="utf-8"))
        used = {
            node.attr
            for node in ast.walk(tree)
            if isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "admin"
        }
        missing = sorted(name for name in used if not hasattr(admin_data, name))
        assert not missing, f"{page} calls missing admin_data helpers: {missing}"


def test_datasets_page_upload_preview_rejects_bad_csv(admin_env: None) -> None:
    """The upload card's call (key, content, file name) flags bad rows and loads nothing."""
    from cerbi.ui import admin_data as admin

    bad = (
        b"business_type,period,new_registrations,status_flag\n"
        b"Sole Proprietorship,2023,120,FINAL\n"
        b"Partnership,2023,-5,FINAL\n"
        b"Company,2023,abc,BOGUS\n"
    )
    preview = admin.preview_upload("business_registrations", bad, "bad.csv")
    assert not preview.ok and preview.stage == "source"
    assert (preview.rows_extracted, preview.rows_validated, preview.rows_rejected) == (3, 1, 2)
    assert len(preview.failures) == 3
