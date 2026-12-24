"""Tests for `cerbi.ui.submission` and `src/cerbi/ui/pages/4_submit_activity.py`."""

from __future__ import annotations

import html
import importlib
import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest
from test_config import REQUIRED_ENV_VARS

from cerbi.ui.submission import (
    MAX_NOTES_LENGTH,
    build_cdc_feed_table,
    build_submission_pdf,
    compute_cdc_latency_seconds,
    detect_pii_in_notes,
    parse_cdc_submission_payload,
    validate_submission,
)

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "src" / "cerbi" / "ui" / "pages" / "4_submit_activity.py"
NOW = datetime(2026, 12, 22, 7, 30, 0, tzinfo=UTC)

GEO_ROWS = [
    {
        "province_code": "KH-12",
        "province_name_en": "Phnom Penh",
        "province_name_kh": "ភ្នំពេញ",
    },
    {
        "province_code": "KH-17",
        "province_name_en": "Siem Reap",
        "province_name_kh": "សៀមរាប",
    },
]

SECTOR_ROWS = [
    {"sector_code": "C", "sector_name_en": "Manufacturing", "source_taxonomy": "ISIC"},
    {
        "sector_code": "G",
        "sector_name_en": "Wholesale and retail trade",
        "source_taxonomy": "ISIC",
    },
    {"sector_code": "NSSF-GAR", "sector_name_en": "Garment Sector", "source_taxonomy": "NSSF"},
]

PERIOD_ROWS = [{"period_key": "2024"}, {"period_key": "2025"}, {"period_key": "2024-Q4"}]


# ---------------------------------------------------------------------------
# Pure conditional validation, strict int, PII, PDF & CDC formatting tests
# ---------------------------------------------------------------------------


def test_validate_submission_accepts_valid_payloads_per_type() -> None:
    # activity_report: requires sector + count >= 1, accepts clean integer strings
    activity, errors = validate_submission(
        {
            "province_code": " KH-12 ",
            "isic_section": " C ",
            "reporting_period": "2024-Q4",
            "submission_type": "activity_report",
            "business_count": " 3 ",
            "notes": "   ",
        },
        provinces={"KH-12", "KH-17"},
        isic_sections={"C", "G"},
        periods={"2024", "2024-Q4"},
    )
    assert errors == []
    assert activity is not None
    assert activity.province_code == "KH-12"
    assert activity.isic_section == "C"
    assert activity.business_count == 3
    assert activity.notes is None
    assert activity.source_channel == "web_ui"

    # registration_update: requires sector + count >= 0 (0 allowed)
    reg_update, reg_errors = validate_submission(
        {
            "province_code": "KH-17",
            "isic_section": "G",
            "reporting_period": "2024",
            "submission_type": "registration_update",
            "business_count": "0",
            "notes": "",
        },
        provinces={"KH-12", "KH-17"},
        isic_sections={"C", "G"},
        periods={"2024", "2024-Q4"},
    )
    assert reg_errors == []
    assert reg_update is not None
    assert reg_update.business_count == 0

    # regulatory_feedback: sector & count optional, notes >= 15 chars required
    feedback, fb_errors = validate_submission(
        {
            "province_code": "KH-12",
            "isic_section": "   ",
            "reporting_period": "2024",
            "submission_type": "regulatory_feedback",
            "business_count": None,
            "notes": "Online tax filing portal timed out during quarterly VAT renewal.",
        },
        provinces={"KH-12", "KH-17"},
        isic_sections={"C", "G"},
        periods={"2024", "2024-Q4"},
    )
    assert fb_errors == []
    assert feedback is not None
    assert feedback.isic_section is None
    assert feedback.business_count is None

    # regulatory_feedback defaults province to national_province_code when supported
    nat_feedback, nat_errors = validate_submission(
        {
            "province_code": "",
            "reporting_period": "2024",
            "submission_type": "regulatory_feedback",
            "notes": "National SME licensing portal needs clearer renewal deadlines.",
        },
        provinces={"KH-12"},
        periods={"2024"},
        national_province_code="KH-0",
    )
    assert nat_errors == []
    assert nat_feedback is not None
    assert nat_feedback.province_code == "KH-0"


@pytest.mark.parametrize(
    ("bad_count", "expected_fragment"),
    [
        (-5, "negative"),
        ("-5", "negative"),
        (3.5, "decimal"),
        (3.0, "decimal"),
        ("3.5", "decimal"),
        ("3.0", "decimal"),
        ("1e3", "decimal"),
        (True, "whole number"),
        ("abc", "digits only"),
        ("12,000", "digits only"),
    ],
)
def test_validate_submission_strictly_rejects_non_integer_and_negative_counts(
    bad_count: Any, expected_fragment: str
) -> None:
    model, errors = validate_submission(
        {
            "province_code": "KH-12",
            "isic_section": "C",
            "reporting_period": "2024",
            "submission_type": "registration_update",
            "business_count": bad_count,
        },
        provinces={"KH-12"},
        isic_sections={"C"},
        periods={"2024"},
    )
    assert model is None
    assert any("Business count" in err and expected_fragment in err.lower() for err in errors)


def test_validate_submission_enforces_conditional_rules_by_type() -> None:
    # activity_report rejects 0 count and missing sector
    model, errors = validate_submission(
        {
            "province_code": "KH-12",
            "isic_section": None,
            "reporting_period": "2024",
            "submission_type": "activity_report",
            "business_count": 0,
            "notes": None,
        },
        provinces={"KH-12"},
        isic_sections={"C"},
        periods={"2024"},
    )
    assert model is None
    joined = "\n".join(errors)
    assert "Sector (ISIC)" in joined
    assert "Business count" in joined
    assert "at least 1" in joined

    # registration_update rejects missing sector and missing count
    model_reg, errors_reg = validate_submission(
        {
            "province_code": "KH-12",
            "isic_section": None,
            "reporting_period": "2024",
            "submission_type": "registration_update",
            "business_count": None,
            "notes": None,
        },
        provinces={"KH-12"},
        isic_sections={"C"},
        periods={"2024"},
    )
    assert model_reg is None
    joined_reg = "\n".join(errors_reg)
    assert "Sector (ISIC)" in joined_reg
    assert "Business count" in joined_reg

    # regulatory_feedback rejects blank or short (< 15 char) notes
    model_fb, errors_fb = validate_submission(
        {
            "province_code": "KH-12",
            "isic_section": None,
            "reporting_period": "2024",
            "submission_type": "regulatory_feedback",
            "business_count": None,
            "notes": "Too short",
        },
        provinces={"KH-12"},
        periods={"2024"},
    )
    assert model_fb is None
    assert any("at least 15 characters" in err for err in errors_fb)


def test_validate_submission_rejects_pii_and_urls_in_notes() -> None:
    assert detect_pii_in_notes("From 2022 to 2024, 15,000 retail firms opened in Q4.") == []
    assert "email address" in detect_pii_in_notes("Reach us at info@business.kh for details.")
    assert "phone or ID number" in detect_pii_in_notes("Call 012345678 about licensing.")
    assert "phone or ID number" in detect_pii_in_notes("Phone: +855 12 345 678 for help.")
    assert "phone or ID number" in detect_pii_in_notes("Hotline 012-345-678 was busy.")
    assert "URL" in detect_pii_in_notes("See https://example.com/form for screenshots.")
    assert "URL" in detect_pii_in_notes("Check www.example.com for more context.")

    model, errors = validate_submission(
        {
            "province_code": "KH-12",
            "reporting_period": "2024",
            "submission_type": "regulatory_feedback",
            "notes": "Contact owner@shop.kh or 012-345-678 about the tax portal.",
        },
        provinces={"KH-12"},
        periods={"2024"},
    )
    assert model is None
    joined = "\n".join(errors)
    assert "email address" in joined
    assert "phone or ID number" in joined


def test_validate_submission_rejects_invalid_inputs() -> None:
    model, errors = validate_submission(
        {
            "province_code": "",
            "isic_section": "ZZ",
            "reporting_period": "bad-period",
            "submission_type": "invalid_type",
            "business_count": -5,
            "notes": "x" * (MAX_NOTES_LENGTH + 1),
        },
        provinces={"KH-12"},
        isic_sections={"C"},
        periods={"2024"},
    )
    assert model is None
    assert len(errors) >= 5
    joined = "\n".join(errors)
    assert "Province" in joined
    assert "Reporting period" in joined
    assert "Activity type" in joined
    assert "Business count" in joined
    assert "Notes" in joined


def test_build_submission_pdf_generates_valid_receipt_bytes() -> None:
    pdf = build_submission_pdf(
        {
            "submission_id": "11111111-2222-3333-4444-555555555555",
            "submission_type": "activity_report",
            "province_code": "KH-12",
            "province_label": "Phnom Penh (ភ្នំពេញ)",
            "reporting_period": "2025",
            "isic_section": "C",
            "sector_label": "C: Manufacturing",
            "business_count": 1250,
            "notes": "Observed steady growth in garment exports.",
            "created_at": NOW,
        }
    )
    assert pdf.startswith(b"%PDF-1.4\n")
    assert b"xref\n" in pdf
    assert pdf.endswith(b"%%EOF\n")
    assert b"11111111-2222-3333-4444-555555555555" in pdf
    assert b"Phnom Penh \\(KH-12\\)" in pdf
    assert b"1,250" in pdf
    assert b"Observed steady growth in garment exports." in pdf

    # Feedback PDF omits Business Count when not set
    fb_pdf = build_submission_pdf(
        {
            "submission_id": "22222222-3333-4444-5555-666666666666",
            "submission_type": "regulatory_feedback",
            "province_code": "KH-17",
            "province_name_en": "Siem Reap",
            "reporting_period": "2025",
            "business_count": None,
            "notes": "Quarterly SME tax filing needs simplified online guidance.",
            "created_at": NOW,
        }
    )
    assert fb_pdf.startswith(b"%PDF-1.4\n")
    assert b"Business Count" not in fb_pdf
    assert b"Siem Reap \\(KH-17\\)" in fb_pdf


def test_parse_cdc_payload_and_build_feed_table() -> None:
    debezium_payload = json.dumps(
        {
            "payload": {
                "after": {
                    "submission_id": "sub-1",
                    "province_code": "KH-12",
                    "reporting_period": "2025",
                    "submission_type": "registration_update",
                    "isic_section": "C",
                    "business_count": None,
                    "source_channel": "web_ui",
                }
            }
        }
    )
    parsed = parse_cdc_submission_payload(debezium_payload)
    assert parsed["submission_id"] == "sub-1"
    assert parse_cdc_submission_payload("not-json") == {}
    assert parse_cdc_submission_payload(None) == {}

    feed_df = pd.DataFrame(
        [
            {
                "event_id": "evt-1",
                "op": "c",
                "table_name": "client_submission",
                "province_code": "KH-12",
                "event_ts": NOW,
                "ingested_at": NOW + timedelta(seconds=2),
                "payload": debezium_payload,
            }
        ]
    )
    table = build_cdc_feed_table(feed_df, province_labels={"KH-12": "Phnom Penh (ភ្នំពេញ)"})
    assert len(table) == 1
    row = table.iloc[0]
    assert row["Op"] == "Create"
    assert row["Province"] == "Phnom Penh (ភ្នំពេញ)"
    assert row["Activity Type"] == "Registration Update"
    assert row["Businesses"] == "N/A"
    assert "—" not in table.to_string()


def test_compute_cdc_latency_seconds() -> None:
    assert compute_cdc_latency_seconds(NOW, NOW + timedelta(seconds=1.5)) == pytest.approx(1.5)
    assert compute_cdc_latency_seconds(NOW + timedelta(seconds=3), NOW) == 0.0
    assert compute_cdc_latency_seconds(None, NOW) is None


# ---------------------------------------------------------------------------
# Headless Streamlit AppTest for 4_submit_activity.py
# ---------------------------------------------------------------------------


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


def _install_mocks(
    monkeypatch: pytest.MonkeyPatch,
    queries: Any,
    *,
    geo_rows: list[dict[str, Any]] | None = None,
    period_rows: list[dict[str, Any]] | None = None,
    dim_fail: bool = False,
    insert_fail: bool = False,
    cdc_arrived: bool = True,
    cdc_fail: bool = False,
) -> dict[str, list[Any]]:
    recorded: dict[str, list[Any]] = {"inserts": [], "arrivals": []}

    def fake_geo() -> pd.DataFrame:
        if dim_fail:
            raise ConnectionError("ch geo down")
        return pd.DataFrame(GEO_ROWS if geo_rows is None else geo_rows)

    def fake_sector() -> pd.DataFrame:
        return pd.DataFrame(SECTOR_ROWS)

    def fake_period() -> pd.DataFrame:
        return pd.DataFrame(PERIOD_ROWS if period_rows is None else period_rows)

    def fake_summary() -> pd.DataFrame:
        if cdc_fail:
            raise ConnectionError("ch summary down")
        return pd.DataFrame(
            [
                {
                    "table_name": "client_submission",
                    "op": "c",
                    "event_count": 7,
                    "first_event_ts": NOW - timedelta(hours=2),
                    "latest_event_ts": NOW,
                    "latest_ingested_at": NOW + timedelta(seconds=1),
                }
            ]
        )

    def fake_insert(**kwargs: Any) -> dict[str, Any]:
        recorded["inserts"].append(kwargs)
        if insert_fail:
            raise RuntimeError("pg down")
        return {
            "submission_id": "11111111-2222-3333-4444-555555555555",
            **kwargs,
            "created_at": NOW,
            "updated_at": NOW,
        }

    def fake_arrivals(ids: list[str], since: datetime) -> pd.DataFrame:
        recorded["arrivals"].append((list(ids), since))
        if cdc_fail:
            raise ConnectionError("ch arrivals down")
        if not cdc_arrived:
            return pd.DataFrame(columns=list(queries.CDC_ARRIVAL_COLUMNS))
        return pd.DataFrame(
            [
                {
                    "matched_id": ids[0].lower(),
                    "first_ingested_at": NOW + timedelta(seconds=1.25),
                    "event_rows": 1,
                }
            ]
        )

    monkeypatch.setattr(queries, "get_dim_geography", fake_geo)
    monkeypatch.setattr(queries, "get_dim_sector", fake_sector)
    monkeypatch.setattr(queries, "get_dim_period", fake_period)
    monkeypatch.setattr(queries, "get_cdc_event_summary", fake_summary)
    monkeypatch.setattr(queries, "insert_client_submission", fake_insert)
    monkeypatch.setattr(queries, "get_cdc_arrivals_for_ids", fake_arrivals)
    return recorded


def _run(at: AppTest | None = None) -> AppTest:
    return (at or AppTest.from_file(str(PAGE), default_timeout=30)).run()


def _text(at: AppTest) -> str:
    raw = "\n".join(
        [m.value for m in at.markdown]
        + [c.value for c in at.caption]
        + [i.value for i in at.info]
        + [s.value for s in at.success]
    )
    return html.unescape(raw)


def test_submit_page_renders_shell_notice_form_without_recent_submissions(
    monkeypatch: pytest.MonkeyPatch, queries_module: Any
) -> None:
    _install_mocks(monkeypatch, queries_module)
    at = _run()

    assert not at.exception
    text = _text(at)
    assert "Submit Business Activity" in text
    assert "Recent Submissions" not in text
    assert "Data minimization" in text
    assert "—" not in text
    assert len(at.dataframe) == 0

    # Defaults to latest reporting period (2025)
    assert at.selectbox(key="sub_period").value == "2025"

    sidebar = "\n".join(m.value for m in at.sidebar.markdown)
    assert 'aria-current="page"' in sidebar and "Submit Activity" in sidebar
    assert 'href="/regulation-explorer"' in sidebar


def test_submit_form_validates_required_and_strict_int_fields(
    monkeypatch: pytest.MonkeyPatch, queries_module: Any
) -> None:
    recorded = _install_mocks(monkeypatch, queries_module)
    at = _run()

    assert at.button[0].label == "Submit report"
    at.button[0].click()
    at = _run(at)
    assert not at.exception
    assert recorded["inserts"] == []
    assert len(at.error) == 1
    assert "Province" in at.error[0].value
    assert "Sector (ISIC)" in at.error[0].value
    assert "Business count" in at.error[0].value

    # Reject float and negative counts via UI input
    at.selectbox(key="sub_province").set_value("KH-12")
    at.selectbox(key="sub_sector").set_value("C")
    at.text_input(key="sub_count").set_value("3.5")
    at.button[0].click()
    at = _run(at)
    assert recorded["inserts"] == []
    assert "decimal" in at.error[0].value.lower()

    at.text_input(key="sub_count").set_value("-4")
    at.button[0].click()
    at = _run(at)
    assert recorded["inserts"] == []
    assert "negative" in at.error[0].value.lower()


def test_submit_form_adapts_labels_and_hides_count_by_submission_type(
    monkeypatch: pytest.MonkeyPatch, queries_module: Any
) -> None:
    recorded = _install_mocks(monkeypatch, queries_module, cdc_arrived=True)
    at = _run()

    # Default: activity_report
    assert at.text_input(key="sub_count").label == "Number of active businesses observed *"
    assert (
        at.text_area(key="sub_notes").placeholder
        == "Optional context on market activity or demand..."
    )

    # Switch to registration_update
    at.selectbox(key="sub_type").set_value("registration_update")
    at = _run(at)
    assert not at.exception
    assert (
        at.text_input(key="sub_count").label == "Updated count of registered/updated businesses *"
    )
    assert (
        at.text_area(key="sub_notes").placeholder
        == "e.g., new registrations, renewals, or closures..."
    )

    # Switch to regulatory_feedback -> business_count hidden, notes required >= 15 chars
    at.selectbox(key="sub_type").set_value("regulatory_feedback")
    at = _run(at)
    assert not at.exception
    assert len(at.text_input) == 0
    assert (
        at.text_area(key="sub_notes").placeholder
        == "Describe the regulation, filing hurdle, or policy suggestion..."
    )

    # Reject PII inside feedback notes
    at.selectbox(key="sub_province").set_value("KH-12")
    at.text_area(key="sub_notes").set_value("Contact admin@firm.kh regarding filing portal delays.")
    at.button[0].click()
    at = _run(at)
    assert recorded["inserts"] == []
    assert len(at.error) == 1
    assert "email address" in at.error[0].value

    # Accept clean regulatory_feedback without sector or business_count
    at.text_area(key="sub_notes").set_value(
        "Quarterly tax renewal portal requires clearer SME filing instructions."
    )
    at.button[0].click()
    at = _run(at)
    assert not at.exception
    assert len(recorded["inserts"]) == 1
    assert recorded["inserts"][0] == {
        "province_code": "KH-12",
        "isic_section": None,
        "reporting_period": "2025",
        "submission_type": "regulatory_feedback",
        "business_count": None,
        "notes": "Quarterly tax renewal portal requires clearer SME filing instructions.",
        "source_channel": "web_ui",
    }


def test_submit_form_inserts_offers_pdf_download_and_hides_cdc_jargon(
    monkeypatch: pytest.MonkeyPatch, queries_module: Any
) -> None:
    recorded = _install_mocks(monkeypatch, queries_module, cdc_arrived=True)
    at = _run()

    at.selectbox(key="sub_province").set_value("KH-12")
    at.selectbox(key="sub_type").set_value("activity_report")
    at.selectbox(key="sub_period").set_value("2025")
    at.selectbox(key="sub_sector").set_value("C")
    at.text_input(key="sub_count").set_value("12")
    at.text_area(key="sub_notes").set_value("New garment workshop opened.")
    at.button[0].click()
    at = _run(at)

    assert not at.exception
    assert len(recorded["inserts"]) == 1
    assert recorded["inserts"][0] == {
        "province_code": "KH-12",
        "isic_section": "C",
        "reporting_period": "2025",
        "submission_type": "activity_report",
        "business_count": 12,
        "notes": "New garment workshop opened.",
        "source_channel": "web_ui",
    }
    assert len(recorded["arrivals"]) == 1
    assert recorded["arrivals"][0][0] == ["11111111-2222-3333-4444-555555555555"]

    text = _text(at)
    assert "11111111-2222-3333-4444-555555555555" in text
    assert "Delivered to ClickHouse" not in text
    assert "Ingested in analytics.cdc_events" not in text
    assert "end-to-end" not in text

    button_labels = [btn.label for btn in at.button]
    assert "Refresh status" in button_labels
    assert "Refresh CDC status" not in button_labels

    download_buttons = at.get("download_button")
    assert len(download_buttons) == 1
    assert download_buttons[0].label == "Download PDF receipt"


def test_submit_form_shows_pending_when_not_arrived_yet(
    monkeypatch: pytest.MonkeyPatch, queries_module: Any
) -> None:
    _install_mocks(monkeypatch, queries_module, cdc_arrived=False)
    at = _run()

    at.selectbox(key="sub_province").set_value("KH-17")
    at.selectbox(key="sub_sector").set_value("C")
    at.text_input(key="sub_count").set_value("5")
    at.button[0].click()
    at = _run(at)

    assert not at.exception
    assert "Pending delivery" in _text(at)
    assert "Refresh status" in [btn.label for btn in at.button]


def test_submit_form_handles_postgres_failure_safely(
    monkeypatch: pytest.MonkeyPatch, queries_module: Any
) -> None:
    _install_mocks(monkeypatch, queries_module, insert_fail=True)
    at = _run()

    at.selectbox(key="sub_province").set_value("KH-12")
    at.selectbox(key="sub_sector").set_value("C")
    at.text_input(key="sub_count").set_value("2")
    at.button[0].click()
    at = _run(at)

    assert not at.exception
    assert len(at.error) == 1
    assert "PostgreSQL" in at.error[0].value
    assert "pg down" not in at.error[0].value


def test_submit_page_handles_clickhouse_failure_and_empty_dimensions(
    monkeypatch: pytest.MonkeyPatch, queries_module: Any
) -> None:
    _install_mocks(monkeypatch, queries_module, dim_fail=True)
    at = _run()
    assert not at.exception
    assert len(at.error) == 1
    assert "ClickHouse" in at.error[0].value
    assert "ch geo down" not in at.error[0].value

    import streamlit as st

    st.cache_data.clear()
    _install_mocks(monkeypatch, queries_module, geo_rows=[], period_rows=[])
    at_empty = _run()
    assert not at_empty.exception
    assert "not seeded yet" in _text(at_empty)
