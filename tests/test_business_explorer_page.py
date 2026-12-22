"""Smoke tests for the business explorer Streamlit page module."""

from __future__ import annotations

import importlib
import importlib.util
import sys
from pathlib import Path
from types import ModuleType

from test_config import REQUIRED_ENV_VARS


def _stub_module(name: str) -> ModuleType:
    mod = ModuleType(name)
    sys.modules[name] = mod
    return mod


def _load_page(monkeypatch):
    for key, value in REQUIRED_ENV_VARS.items():
        monkeypatch.setenv(key, value)

    try:
        import streamlit  # noqa: F401
    except ModuleNotFoundError:
        st = _stub_module("streamlit")
        st.session_state = {}
        for attr in [
            "set_page_config",
            "title",
            "caption",
            "subheader",
            "info",
            "columns",
            "metric",
            "plotly_chart",
            "dataframe",
            "selectbox",
            "number_input",
            "download_button",
        ]:
            setattr(st, attr, lambda *a, **k: None)

    try:
        import plotly.express  # noqa: F401
    except ModuleNotFoundError:
        plotly = _stub_module("plotly")
        px = _stub_module("plotly.express")
        px.bar = lambda *a, **k: None
        px.pie = lambda *a, **k: None
        plotly.express = px

    if "cerbi.config" in sys.modules:
        importlib.reload(sys.modules["cerbi.config"])

    path = Path("src/cerbi/ui/pages/2_business_explorer.py")
    spec = importlib.util.spec_from_file_location("cerbi_ui_business_explorer_page", path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_business_explorer_import_safe_and_helpers(monkeypatch):
    module = _load_page(monkeypatch)

    assert module.PAGE_TITLE == "CERBI Business Explorer"
    from cerbi.ui.components import is_empty

    assert is_empty(None) is True
    assert is_empty({}) is True
    assert is_empty({"x": 1}) is False
    assert module._option_label("KH-12", "Phnom Penh") == "KH-12 - Phnom Penh"
    assert module._option_label("KH-12", "KH-12") == "KH-12"


def test_safe_call_returns_generic_error_message_on_exception(monkeypatch):
    _load_page(monkeypatch)
    from cerbi.ui.components import safe_call

    def boom():
        raise RuntimeError("db down")

    value, err = safe_call("FDI", boom)
    assert value is None
    assert err == "FDI. Please try again or check service status."
    assert "db down" not in err


def test_filter_change_records_explorer_event_payload(monkeypatch):
    module = _load_page(monkeypatch)

    calls = []

    def fake_insert_explorer_event(**kwargs):
        calls.append(kwargs)
        return {"event_id": "evt-1"}

    monkeypatch.setattr(module.queries, "insert_explorer_event", fake_insert_explorer_event)

    module._sync_filter_event(2024, "KH-12", "A")  # initial state (no write)
    assert calls == []

    module._sync_filter_event(2024, "KH-12", "B")  # user-driven change
    assert len(calls) == 1
    assert calls[0] == {
        "event_type": "filter_query",
        "dataset_key": "business_explorer",
        "province_code": "KH-12",
        "isic_section": "B",
        "reporting_period": "2024",
        "filters": {"year": 2024, "province_code": "KH-12", "sector_code": "B"},
    }
