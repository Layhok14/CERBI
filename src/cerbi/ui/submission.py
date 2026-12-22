"""Pydantic validation and CDC feed formatting for Client Activity Submissions.

Mirrors PostgreSQL `application.client_submission` constraints (`sql/postgres/001_init_oltp.sql`)
and keeps business-rule validation pure and unit-testable outside Streamlit.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from typing import Any, Final, Literal

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field, ValidationError, ValidationInfo, field_validator

from cerbi.ui import components as ui

SUBMISSION_TYPES: Final[dict[str, str]] = {
    "activity_report": "Business Activity Report",
    "registration_update": "Registration Update",
    "regulatory_feedback": "Regulatory Feedback",
}

OP_LABELS: Final[dict[str, str]] = {
    "c": "Create",
    "u": "Update",
    "d": "Delete",
    "r": "Snapshot",
}

SOURCE_CHANNEL_WEB_UI: Final[str] = "web_ui"
PROVINCE_CODE_RE: Final[re.Pattern[str]] = re.compile(r"^KH-\d{1,2}$")
PERIOD_KEY_RE: Final[re.Pattern[str]] = re.compile(r"^\d{4}(-Q[1-4])?$")
MAX_BUSINESS_COUNT: Final[int] = 100_000
MAX_NOTES_LENGTH: Final[int] = 500

_FIELD_LABELS: Final[dict[str, str]] = {
    "province_code": "Province",
    "isic_section": "Sector (ISIC)",
    "reporting_period": "Reporting period",
    "submission_type": "Activity type",
    "business_count": "Business count",
    "notes": "Notes",
    "source_channel": "Source channel",
}


def _check_known_value(
    value: str | None,
    info: ValidationInfo,
    context_key: str,
    label: str,
) -> str | None:
    allowed = (info.context or {}).get(context_key)
    if value is not None and allowed and value not in allowed:
        raise ValueError(f"Unknown {label}: {value}")
    return value


class ClientSubmissionForm(BaseModel):
    """Validated payload for `application.client_submission` (business attributes only, no PII)."""

    model_config = ConfigDict(extra="forbid")

    province_code: str = Field(min_length=1, max_length=16, pattern=PROVINCE_CODE_RE.pattern)
    isic_section: str | None = Field(default=None, max_length=16)
    reporting_period: str = Field(min_length=1, max_length=16, pattern=PERIOD_KEY_RE.pattern)
    submission_type: Literal["activity_report", "registration_update", "regulatory_feedback"]
    business_count: int | None = Field(default=None, ge=0, le=MAX_BUSINESS_COUNT)
    notes: str | None = Field(default=None, max_length=MAX_NOTES_LENGTH)
    source_channel: Literal["web_ui"] = SOURCE_CHANNEL_WEB_UI

    @field_validator("province_code", "reporting_period", mode="before")
    @classmethod
    def _strip_required(cls, value: Any) -> Any:
        if value is None:
            return ""
        return str(value).strip()

    @field_validator("isic_section", "notes", mode="before")
    @classmethod
    def _blank_to_none(cls, value: Any) -> Any:
        if value is None:
            return None
        cleaned = str(value).strip()
        return cleaned or None

    @field_validator("province_code")
    @classmethod
    def _known_province(cls, value: str, info: ValidationInfo) -> str:
        return _check_known_value(value, info, "provinces", "province code") or value

    @field_validator("isic_section")
    @classmethod
    def _known_sector(cls, value: str | None, info: ValidationInfo) -> str | None:
        return _check_known_value(value, info, "isic_sections", "ISIC sector")

    @field_validator("reporting_period")
    @classmethod
    def _known_period(cls, value: str, info: ValidationInfo) -> str:
        return _check_known_value(value, info, "periods", "reporting period") or value


def format_validation_errors(exc: ValidationError) -> list[str]:
    """Turn a Pydantic `ValidationError` into concise, user-facing field messages."""
    messages: list[str] = []
    for err in exc.errors():
        loc = err.get("loc", ())
        field = str(loc[0]) if loc else ""
        label = _FIELD_LABELS.get(field, field or "Submission")
        err_type = err.get("type", "")
        if field == "province_code" and err_type in {"string_too_short", "string_pattern_mismatch"}:
            messages.append(f"{label}: select a valid Cambodian province.")
        elif field == "reporting_period" and err_type in {
            "string_too_short",
            "string_pattern_mismatch",
        }:
            messages.append(f"{label}: select a valid reporting period (YYYY or YYYY-Q1..Q4).")
        elif field == "submission_type":
            messages.append(f"{label}: select a valid report type.")
        elif field == "business_count":
            messages.append(
                f"{label}: enter a whole number between 0 and {MAX_BUSINESS_COUNT:,}, "
                "or leave blank."
            )
        elif field == "notes" and err_type == "string_too_long":
            messages.append(f"{label}: keep notes under {MAX_NOTES_LENGTH} characters.")
        else:
            raw_msg = str(err.get("msg", "Invalid value.")).removeprefix("Value error, ")
            messages.append(f"{label}: {raw_msg}")
    return messages


def validate_submission(
    data: Mapping[str, Any],
    *,
    provinces: Iterable[str] | None = None,
    isic_sections: Iterable[str] | None = None,
    periods: Iterable[str] | None = None,
) -> tuple[ClientSubmissionForm | None, list[str]]:
    """Validate raw form input and return `(model, [])` or `(None, error_messages)`."""
    context: dict[str, set[str]] = {}
    if provinces is not None:
        context["provinces"] = {str(p).strip() for p in provinces if str(p).strip()}
    if isic_sections is not None:
        context["isic_sections"] = {str(s).strip() for s in isic_sections if str(s).strip()}
    if periods is not None:
        context["periods"] = {str(p).strip() for p in periods if str(p).strip()}
    try:
        model = ClientSubmissionForm.model_validate(dict(data), context=context)
        return model, []
    except ValidationError as exc:
        return None, format_validation_errors(exc)


def parse_cdc_submission_payload(payload_text: Any) -> dict[str, Any]:
    """Extract row fields from a raw Debezium JSON payload without failing on schema changes."""
    if not payload_text:
        return {}
    if isinstance(payload_text, Mapping):
        parsed: Any = dict(payload_text)
    else:
        try:
            parsed = json.loads(str(payload_text))
        except (TypeError, ValueError, json.JSONDecodeError):
            return {}
    if not isinstance(parsed, Mapping):
        return {}
    # Debezium envelopes may wrap fields under payload.after or top-level after/before.
    envelope = parsed.get("payload") if isinstance(parsed.get("payload"), Mapping) else parsed
    for branch in ("after", "before"):
        candidate = envelope.get(branch)
        if isinstance(candidate, Mapping):
            return dict(candidate)
    return dict(envelope)


def format_utc_timestamp(value: Any) -> str:
    """Format a timestamp as `YYYY-MM-DD HH:MM:SS UTC`; missing values become `Not recorded`."""
    if value is None:
        return ui.MISSING_TEXT
    try:
        if pd.isna(value):
            return ui.MISSING_TEXT
    except (TypeError, ValueError):
        pass
    parsed = pd.to_datetime(value, errors="coerce", utc=True)
    if pd.isna(parsed):
        return ui.MISSING_TEXT
    return parsed.strftime("%Y-%m-%d %H:%M:%S UTC")


def compute_cdc_latency_seconds(created_at: Any, ingested_at: Any) -> float | None:
    """Return non-negative seconds from PostgreSQL commit to ClickHouse ingest, or None."""
    if created_at is None or ingested_at is None:
        return None
    start = pd.to_datetime(created_at, errors="coerce", utc=True)
    end = pd.to_datetime(ingested_at, errors="coerce", utc=True)
    if pd.isna(start) or pd.isna(end):
        return None
    start_dt: datetime = start.to_pydatetime().astimezone(UTC)
    end_dt: datetime = end.to_pydatetime().astimezone(UTC)
    return max(0.0, (end_dt - start_dt).total_seconds())


def build_cdc_feed_table(
    feed_df: pd.DataFrame,
    *,
    province_labels: Mapping[str, str] | None = None,
) -> pd.DataFrame:
    """Format ClickHouse `analytics.cdc_events` rows into a readable UI table."""
    columns = [
        "Event Time (UTC)",
        "Op",
        "Province",
        "Period",
        "Activity Type",
        "Sector",
        "Businesses",
        "Channel",
        "Ingested (UTC)",
        "Event ID",
    ]
    if feed_df.empty:
        return pd.DataFrame(columns=columns)

    labels = province_labels or {}
    rows: list[dict[str, Any]] = []
    for _, row in feed_df.iterrows():
        record = parse_cdc_submission_payload(row.get("payload"))
        province_code = str(row.get("province_code") or record.get("province_code") or "").strip()
        province_display = (
            labels.get(province_code, province_code) if province_code else (ui.MISSING_TEXT)
        )
        raw_type = str(record.get("submission_type") or "").strip()
        type_display = SUBMISSION_TYPES.get(raw_type, raw_type or ui.MISSING_TEXT)
        period_display = str(record.get("reporting_period") or "").strip() or ui.MISSING_TEXT
        sector_display = str(record.get("isic_section") or "").strip() or ui.MISSING_TEXT
        channel_display = str(record.get("source_channel") or "").strip() or ui.MISSING_TEXT
        raw_count = record.get("business_count")
        count_display = ui.format_number(raw_count) if raw_count is not None else ui.MISSING_VALUE
        op_code = str(row.get("op") or "").strip().lower()
        op_display = OP_LABELS.get(op_code, op_code.upper() or ui.MISSING_TEXT)

        rows.append(
            {
                "Event Time (UTC)": format_utc_timestamp(row.get("event_ts")),
                "Op": op_display,
                "Province": province_display,
                "Period": period_display,
                "Activity Type": type_display,
                "Sector": sector_display,
                "Businesses": count_display,
                "Channel": channel_display,
                "Ingested (UTC)": format_utc_timestamp(row.get("ingested_at")),
                "Event ID": str(row.get("event_id") or ui.MISSING_TEXT),
            }
        )
    return pd.DataFrame(rows, columns=columns)
