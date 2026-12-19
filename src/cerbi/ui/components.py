"""Shared UI helpers for Streamlit pages."""

from __future__ import annotations

import logging
from typing import Any

import pandas as pd
import streamlit as st

logger = logging.getLogger(__name__)

PLOTLY_CONFIG: dict[str, Any] = {"displaylogo": False}


def safe_call(label: str, fn, *args, **kwargs):
    """Run a query call and return (result, user_message)."""
    try:
        return fn(*args, **kwargs), None
    except Exception:  # noqa: BLE001 - UI should show a clear state, not internals
        logger.exception("UI data load failed: %s", label)
        return None, f"{label}. Please try again or check service status."


def is_empty(value: Any) -> bool:
    """Return True for None/empty DataFrame/empty mapping values."""
    if value is None:
        return True
    if isinstance(value, pd.DataFrame):
        return value.empty
    if isinstance(value, dict):
        return len(value) == 0
    return False


def fmt_int(value: Any) -> str:
    """Format a numeric value as an integer string."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return "N/A"
    try:
        return f"{int(round(float(value))):,}"
    except (TypeError, ValueError):
        return "N/A"


def fmt_usd_millions(value: Any) -> str:
    """Format a numeric value as USD millions."""
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return "N/A"
    try:
        return f"US$ {float(value):,.1f}M"
    except (TypeError, ValueError):
        return "N/A"


def last_updated_text(df: pd.DataFrame | None, column: str = "updated_at") -> str | None:
    """Return a formatted last-updated timestamp from a dataframe column."""
    if not isinstance(df, pd.DataFrame) or df.empty or column not in df.columns:
        return None
    ts = pd.to_datetime(df[column], errors="coerce", utc=True).dropna()
    if ts.empty:
        return None
    latest = ts.max()
    return latest.strftime("%Y-%m-%d %H:%M:%S UTC")


def provenance_caption(*parts: str | None) -> None:
    """Render a compact provenance caption from non-empty parts."""
    text = " ".join(part.strip() for part in parts if part and part.strip())
    if text:
        st.caption(text)
