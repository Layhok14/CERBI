"""Pydantic validation and CDC feed formatting for Client Activity Submissions.

Mirrors PostgreSQL `application.client_submission` constraints (`sql/postgres/001_init_oltp.sql`)
and keeps business-rule validation pure and unit-testable outside Streamlit.
"""

from __future__ import annotations

import json
import re
import textwrap
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final, Literal

import pandas as pd
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic_core import InitErrorDetails, PydanticCustomError

from cerbi.ui import components as ui

MIN_FEEDBACK_NOTES_LENGTH: Final[int] = 15
SOURCE_CHANNEL_WEB_UI: Final[str] = "web_ui"
PROVINCE_CODE_RE: Final[re.Pattern[str]] = re.compile(r"^KH-\d{1,2}$")
PERIOD_KEY_RE: Final[re.Pattern[str]] = re.compile(r"^\d{4}(-Q[1-4])?$")
MAX_BUSINESS_COUNT: Final[int] = 100_000
MAX_NOTES_LENGTH: Final[int] = 500

_EMAIL_RE: Final[re.Pattern[str]] = re.compile(r"[^\s@]+@[^\s@]+")
_URL_RE: Final[re.Pattern[str]] = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_LONG_DIGITS_RE: Final[re.Pattern[str]] = re.compile(r"(?<!\d)\d{8,}(?!\d)")
_PHONE_GROUP_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<!\d)(?:\+\d{1,3}[\s.-]?)?(?:\(?\d{2,4}\)?[\s.-]){2,}\d{2,4}(?!\d)"
)
_WHOLE_INT_RE: Final[re.Pattern[str]] = re.compile(r"^\d+$")
_NEGATIVE_INT_RE: Final[re.Pattern[str]] = re.compile(r"^-\d+$")
_FLOAT_STR_RE: Final[re.Pattern[str]] = re.compile(
    r"^[+-]?(?:\d+\.\d*|\.\d+|\d+(?:\.\d+)?[eE][+-]?\d+)$"
)


@dataclass(frozen=True)
class SubmissionTypeSpec:
    """Validation rules and UI copy driven by `submission_type`."""

    label: str
    requires_sector: bool
    requires_count: bool
    show_count: bool
    min_count: int
    requires_notes: bool
    min_notes_length: int
    count_label: str
    count_placeholder: str
    count_help: str
    notes_label: str
    notes_placeholder: str
    notes_help: str


SUBMISSION_TYPE_SPECS: Final[dict[str, SubmissionTypeSpec]] = {
    "activity_report": SubmissionTypeSpec(
        label="Business Activity Report",
        requires_sector=True,
        requires_count=True,
        show_count=True,
        min_count=1,
        requires_notes=False,
        min_notes_length=0,
        count_label="Number of active businesses observed *",
        count_placeholder="Enter 1 or more",
        count_help="Required. Enter at least 1 active business observed in this period.",
        notes_label="Notes (optional)",
        notes_placeholder="Optional context on market activity or demand...",
        notes_help="Optional context on local business conditions (no personal data).",
    ),
    "registration_update": SubmissionTypeSpec(
        label="Registration Update",
        requires_sector=True,
        requires_count=True,
        show_count=True,
        min_count=0,
        requires_notes=False,
        min_notes_length=0,
        count_label="Updated count of registered/updated businesses *",
        count_placeholder="Enter 0 or more",
        count_help="Required. Enter 0 or more registered or updated businesses.",
        notes_label="Notes (optional)",
        notes_placeholder="e.g., new registrations, renewals, or closures...",
        notes_help="Optional details on registration changes (no personal data).",
    ),
    "regulatory_feedback": SubmissionTypeSpec(
        label="Regulatory Feedback",
        requires_sector=False,
        requires_count=False,
        show_count=False,
        min_count=0,
        requires_notes=True,
        min_notes_length=MIN_FEEDBACK_NOTES_LENGTH,
        count_label="Business count (optional)",
        count_placeholder="Optional",
        count_help="",
        notes_label="Feedback notes *",
        notes_placeholder="Describe the regulation, filing hurdle, or policy suggestion...",
        notes_help=(
            f"Required (at least {MIN_FEEDBACK_NOTES_LENGTH} characters). "
            "Do not include personal names, phone numbers, email addresses, or links."
        ),
    ),
}

SUBMISSION_TYPES: Final[dict[str, str]] = {
    key: spec.label for key, spec in SUBMISSION_TYPE_SPECS.items()
}

OP_LABELS: Final[dict[str, str]] = {
    "c": "Create",
    "u": "Update",
    "d": "Delete",
    "r": "Snapshot",
}

_FIELD_LABELS: Final[dict[str, str]] = {
    "province_code": "Province",
    "isic_section": "Sector (ISIC)",
    "reporting_period": "Reporting period",
    "submission_type": "Activity type",
    "business_count": "Business count",
    "notes": "Notes",
    "source_channel": "Source channel",
}


def detect_pii_in_notes(notes: str | None) -> list[str]:
    """Return human-readable categories of obvious PII or URLs found in `notes`."""
    if not notes:
        return []
    hits: list[str] = []
    if _EMAIL_RE.search(notes):
        hits.append("email address")
    has_long_digits = bool(_LONG_DIGITS_RE.search(notes))
    has_phone_seq = any(
        sum(ch.isdigit() for ch in match.group(0)) >= 8 for match in _PHONE_GROUP_RE.finditer(notes)
    )
    if has_long_digits or has_phone_seq:
        hits.append("phone or ID number")
    if _URL_RE.search(notes):
        hits.append("URL")
    return hits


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


def _collect_conditional_errors(
    *,
    submission_type: Any,
    isic_section: str | None,
    business_count: Any,
    notes: str | None,
) -> list[tuple[str, str]]:
    """Return `(field, message)` errors for type-specific rules, blank guard, and PII."""
    spec = SUBMISSION_TYPE_SPECS.get(str(submission_type or ""))
    if spec is None:
        return []

    issues: list[tuple[str, str]] = []
    if spec.requires_sector and isic_section is None:
        issues.append(("isic_section", f"select an ISIC sector for {spec.label}."))

    if spec.requires_count:
        valid_int = isinstance(business_count, int) and not isinstance(business_count, bool)
        if not valid_int or business_count < spec.min_count:
            if spec.min_count >= 1:
                msg = f"enter at least {spec.min_count} active business for {spec.label}."
            else:
                msg = f"enter a whole number of 0 or more for {spec.label}."
            issues.append(("business_count", msg))

    if spec.requires_notes:
        if notes is None or len(notes) < spec.min_notes_length:
            issues.append(
                (
                    "notes",
                    f"enter at least {spec.min_notes_length} characters for {spec.label}.",
                )
            )

    if business_count is None and notes is None and not issues:
        issues.append(("notes", "enter a business count or notes so the submission is not blank."))

    pii_hits = detect_pii_in_notes(notes)
    if pii_hits:
        issues.append(
            (
                "notes",
                f"remove personal or contact details ({', '.join(pii_hits)}) before submitting.",
            )
        )
    return issues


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

    @model_validator(mode="before")
    @classmethod
    def _default_national_province_for_feedback(cls, data: Any, info: ValidationInfo) -> Any:
        if not isinstance(data, Mapping):
            return data
        payload = dict(data)
        national_code = (info.context or {}).get("national_province_code")
        raw_province = payload.get("province_code")
        if (
            payload.get("submission_type") == "regulatory_feedback"
            and national_code
            and (raw_province is None or not str(raw_province).strip())
        ):
            payload["province_code"] = str(national_code).strip()
        return payload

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

    @field_validator("business_count", mode="before")
    @classmethod
    def _strict_non_negative_int(cls, value: Any) -> int | None:
        if value is None:
            return None
        if isinstance(value, bool):
            raise PydanticCustomError(
                "strict_int",
                "enter a whole number between 0 and {max_val:,} (no decimals or negatives).",
                {"max_val": MAX_BUSINESS_COUNT},
            )
        if isinstance(value, float):
            raise PydanticCustomError(
                "strict_int",
                "must be a whole number (decimal values are not allowed).",
            )
        if isinstance(value, int):
            if value < 0:
                raise PydanticCustomError(
                    "strict_int",
                    "must be a non-negative whole number (negative values are not allowed).",
                )
            return value
        if isinstance(value, str):
            cleaned = value.strip()
            if not cleaned:
                return None
            if _NEGATIVE_INT_RE.fullmatch(cleaned):
                raise PydanticCustomError(
                    "strict_int",
                    "must be a non-negative whole number (negative values are not allowed).",
                )
            if _FLOAT_STR_RE.fullmatch(cleaned):
                raise PydanticCustomError(
                    "strict_int",
                    "must be a whole number (decimal values are not allowed).",
                )
            if not _WHOLE_INT_RE.fullmatch(cleaned):
                raise PydanticCustomError(
                    "strict_int",
                    "enter a valid whole number between 0 and {max_val:,} (digits only).",
                    {"max_val": MAX_BUSINESS_COUNT},
                )
            return int(cleaned)
        raise PydanticCustomError(
            "strict_int",
            "enter a valid whole number between 0 and {max_val:,}.",
            {"max_val": MAX_BUSINESS_COUNT},
        )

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

    @model_validator(mode="after")
    def _enforce_type_rules_and_content(self) -> ClientSubmissionForm:
        issues = _collect_conditional_errors(
            submission_type=self.submission_type,
            isic_section=self.isic_section,
            business_count=self.business_count,
            notes=self.notes,
        )
        if issues:
            errors = [
                InitErrorDetails(
                    type=PydanticCustomError("conditional_rule", "{reason}", {"reason": msg}),
                    loc=(field,),
                    input=getattr(self, field, None),
                )
                for field, msg in issues
            ]
            raise ValidationError.from_exception_data(self.__class__.__name__, errors)
        return self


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
        elif field == "business_count" and err_type not in {"conditional_rule", "strict_int"}:
            messages.append(f"{label}: enter a whole number between 0 and {MAX_BUSINESS_COUNT:,}.")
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
    national_province_code: str | None = None,
) -> tuple[ClientSubmissionForm | None, list[str]]:
    """Validate raw form input and return `(model, [])` or `(None, error_messages)`."""
    context: dict[str, Any] = {}
    if provinces is not None:
        context["provinces"] = {str(p).strip() for p in provinces if str(p).strip()}
    if isic_sections is not None:
        context["isic_sections"] = {str(s).strip() for s in isic_sections if str(s).strip()}
    if periods is not None:
        context["periods"] = {str(p).strip() for p in periods if str(p).strip()}
    if national_province_code and str(national_province_code).strip():
        context["national_province_code"] = str(national_province_code).strip()
        if "provinces" in context:
            context["provinces"].add(context["national_province_code"])
    try:
        model = ClientSubmissionForm.model_validate(dict(data), context=context)
        return model, []
    except ValidationError as exc:
        messages = format_validation_errors(exc)
        reported_fields = {str(err["loc"][0]) for err in exc.errors() if err.get("loc")}
        raw_sector = data.get("isic_section")
        clean_sector = (str(raw_sector).strip() or None) if raw_sector is not None else None
        raw_notes = data.get("notes")
        clean_notes = (str(raw_notes).strip() or None) if raw_notes is not None else None
        raw_count = data.get("business_count")
        parsed_count: Any = raw_count
        if isinstance(raw_count, str):
            stripped_count = raw_count.strip()
            if not stripped_count:
                parsed_count = None
            elif _WHOLE_INT_RE.fullmatch(stripped_count):
                parsed_count = int(stripped_count)
        for field, msg in _collect_conditional_errors(
            submission_type=data.get("submission_type"),
            isic_section=clean_sector,
            business_count=parsed_count,
            notes=clean_notes,
        ):
            if field not in reported_fields:
                label = _FIELD_LABELS.get(field, field)
                messages.append(f"{label}: {msg}")
        return None, messages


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


def _pdf_safe_text(value: Any) -> str:
    """Convert text into clean WinAnsi-safe text for PDF Type1 Helvetica strings."""
    text = str(value if value is not None else "").replace("\r", " ").replace("\n", " ").strip()
    # Remove parenthesized non-Latin script (e.g., bilingual Khmer suffix) before Latin-1 encoding.
    text = re.sub(r"\s*\([^()]*[^\x00-\xff][^()]*\)", "", text).strip()
    return text.encode("cp1252", errors="replace").decode("cp1252")


def _pdf_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def build_submission_pdf(submission: Mapping[str, Any]) -> bytes:
    """Build a standalone PDF 1.4 receipt for a submitted client activity report."""
    submission_id = _pdf_safe_text(submission.get("submission_id") or ui.MISSING_TEXT)
    raw_type = str(submission.get("submission_type") or "").strip()
    type_label = _pdf_safe_text(SUBMISSION_TYPES.get(raw_type, raw_type or ui.MISSING_TEXT))

    province_code = _pdf_safe_text(submission.get("province_code") or "")
    province_name = _pdf_safe_text(
        submission.get("province_name_en") or submission.get("province_label") or ""
    )
    if province_name and province_code and province_code not in province_name:
        province_display = f"{province_name} ({province_code})"
    else:
        province_display = province_name or province_code or ui.MISSING_TEXT

    period_display = _pdf_safe_text(submission.get("reporting_period") or ui.MISSING_TEXT)
    sector_display = _pdf_safe_text(
        submission.get("sector_label") or submission.get("isic_section") or "Not specified"
    )
    submitted_display = _pdf_safe_text(format_utc_timestamp(submission.get("created_at")))
    notes_display = _pdf_safe_text(submission.get("notes") or "None")

    rows: list[tuple[str, str]] = [
        ("Submission ID", submission_id),
        ("Activity Type", type_label),
        ("Province", province_display),
        ("Reporting Period", period_display),
        ("Sector (ISIC)", sector_display),
    ]
    raw_count = submission.get("business_count")
    if raw_type != "regulatory_feedback" or raw_count is not None:
        count_text = (
            f"{int(raw_count):,}"
            if isinstance(raw_count, int) and not isinstance(raw_count, bool)
            else ui.MISSING_VALUE
        )
        rows.append(("Business Count", count_text))
    rows.append(("Submitted (UTC)", submitted_display))
    rows.append(("Notes", notes_display))

    commands: list[str] = [
        # Navy institutional header banner
        "0.106 0.212 0.365 rg",
        "0 752 595 90 re f",
        "BT /F2 20 Tf 1 1 1 rg 48 806 Td (CERBI) Tj ET",
        (
            "BT /F1 10 Tf 0.84 0.89 0.96 rg 48 786 Td "
            "(Cambodia Economic and Regulation Business Intelligence) Tj ET"
        ),
        "BT /F2 11 Tf 1 1 1 rg 48 766 Td (Client Activity Submission Receipt) Tj ET",
    ]

    y = 718
    for label, value in rows:
        wrapped = textwrap.wrap(value, width=56) or [ui.MISSING_TEXT]
        commands.append(f"BT /F2 10 Tf 0.278 0.333 0.412 rg 48 {y} Td ({_pdf_escape(label)}) Tj ET")
        line_y = y
        for line in wrapped:
            commands.append(
                f"BT /F1 11 Tf 0.059 0.090 0.165 rg 195 {line_y} Td ({_pdf_escape(line)}) Tj ET"
            )
            line_y -= 15
        divider_y = line_y + 4
        commands.append("0.886 0.910 0.941 RG 0.75 w")
        commands.append(f"48 {divider_y} m 547 {divider_y} l S")
        y = divider_y - 20
        if y < 95:
            break

    commands.extend(
        [
            "0.886 0.910 0.941 RG 0.75 w",
            "48 68 m 547 68 l S",
            (
                "BT /F1 9 Tf 0.392 0.455 0.545 rg 48 48 Td "
                "(Generated by CERBI | Business-level submission receipt, no personal data) Tj ET"
            ),
        ]
    )

    stream_bytes = ("\n".join(commands) + "\n").encode("cp1252")
    objects: list[bytes] = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            b"3 0 obj\n"
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            b"/Resources << /Font << /F1 4 0 R /F2 5 0 R >> >> /Contents 6 0 R >>\n"
            b"endobj\n"
        ),
        (
            b"4 0 obj\n"
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
            b"/Encoding /WinAnsiEncoding >>\nendobj\n"
        ),
        (
            b"5 0 obj\n"
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold "
            b"/Encoding /WinAnsiEncoding >>\nendobj\n"
        ),
        (
            f"6 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
            + stream_bytes
            + b"endstream\nendobj\n"
        ),
    ]

    buf = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: list[int] = [0]
    for obj in objects:
        offsets.append(len(buf))
        buf.extend(obj)

    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    buf.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        buf.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    buf.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n"
        ).encode("ascii")
    )
    return bytes(buf)
