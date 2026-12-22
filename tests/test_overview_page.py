"""Smoke tests for the overview Streamlit page module."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType


def _stub_module(name: str) -> ModuleType:
    mod = ModuleType(name)
    sys.modules[name] = mod
    return mod


def _load_overview():
    # Stub UI deps only when not installed; pandas is a real project dependency.
    try:
        import streamlit  # noqa: F401
    except ModuleNotFoundError:
        st = _stub_module("streamlit")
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
        ]:
            setattr(st, attr, lambda *a, **k: None)

    try:
        import plotly.express  # noqa: F401
    except ModuleNotFoundError:
        plotly = _stub_module("plotly")
        px = _stub_module("plotly.express")
        px.line = lambda *a, **k: None
        px.bar = lambda *a, **k: None
        plotly.express = px

    path = Path("src/cerbi/ui/pages/1_overview.py")
    spec = importlib.util.spec_from_file_location("cerbi_ui_overview_page", path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_overview_page_import_safe_and_helpers():
    module = _load_overview()

    assert module.PAGE_TITLE == "CERBI Overview"
    # Helpers live in cerbi.ui.components; page uses them.
    from cerbi.ui.components import fmt_int, fmt_usd_millions, is_empty

    assert is_empty(None) is True
    assert is_empty({}) is True
    assert is_empty({"a": 1}) is False
    assert fmt_int(1234.4) == "1,234"
    assert fmt_int(None) == "N/A"
    assert fmt_usd_millions(12.34) == "US$ 12.3M"


def test_safe_call_returns_generic_error_message_on_exception():
    _load_overview()
    from cerbi.ui.components import safe_call

    def boom():
        raise RuntimeError("db down")

    value, err = safe_call("KPIs", boom)
    assert value is None
    assert err == "KPIs. Please try again or check service status."
    assert "db down" not in err
