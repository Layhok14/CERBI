"""Admin Data Management: infrastructure health, batch ETL triggers, CSV uploads, run history.

Layout follows the admin Stitch export (bento grid), adapted to docs/design.md §10: one flat
health strip instead of pastel icon tiles, sentence-case status badges, and no decorative
promo boxes. This is the only page that can change warehouse data, and it does so only
through the batch runner (`cerbi.etl_pipeline.runner`), which validates every batch with
Pandera before loading and leaves ClickHouse untouched when a run fails (docs/pipeline.md §2,
docs/rules.md §2). Public Explorer pages never import this page or the runner
(docs/rules.md §4). No raw SQL or shell commands are exposed here.
"""

from __future__ import annotations

import html
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from cerbi.cdc import monitor
from cerbi.config import DATASET_REGISTRY
from cerbi.db import queries
from cerbi.etl_pipeline import runner
from cerbi.ui import admin_data as admin
from cerbi.ui import auth
from cerbi.ui import components as ui

PAGE_TITLE = "Admin Data Management"
NAV_ACTIVE = "Data Management"
CACHE_TTL_SECONDS = 15
CDC_CACHE_TTL_SECONDS = 30
HISTORY_LIMIT = 50
THROUGHPUT_HOURS = 24
MODE_SNAPSHOT = "Saved snapshot"
MODE_LIVE = "Live DataEF API"
MODE_HELP = (
    "Saved snapshot: replay the DataEF responses saved in data/seed (works offline). "
    "Live DataEF API: download fresh data from data.mef.gov.kh. The regulations CSV is "
    "always read from data/seed/regulations.csv."
)
UPLOAD_LIMIT_MB = admin.MAX_UPLOAD_BYTES // (1024 * 1024)
KEY_RESULTS = "dm_last_results"
KEY_PREVIEW = "dm_upload_preview"
KEY_UPLOAD = "dm_upload_bytes"
KEY_SEARCH = "dm_search"
STEPS = ("Extract and archive raw file", "Validate with Pandera", "Transform", "Load to ClickHouse")

PAGE_CSS = f"""
<style>
.cerbi-health {{ display:grid; grid-template-columns:repeat(4, minmax(0, 1fr));
  border-top:1px solid {ui.COLORS["border"]}; margin-top:4px; }}
.cerbi-health-cell {{ padding:14px 14px 4px 0; }}
.cerbi-health-cell + .cerbi-health-cell {{ padding-left:14px;
  border-left:1px solid {ui.COLORS["border"]}; }}
.cerbi-health-label {{ font-size:12px; color:{ui.COLORS["text_muted"]}; margin:8px 0 2px; }}
.cerbi-health-value {{ font-size:20px; font-weight:700; color:{ui.COLORS["text_primary"]};
  white-space:nowrap; }}
.cerbi-health-caption {{ font-size:12px; color:{ui.COLORS["text_secondary"]}; margin-top:2px;
  overflow-wrap:anywhere; }}
.cerbi-src-head, .cerbi-src-row {{ font-size:13px; }}
.cerbi-src-head {{ color:{ui.COLORS["text_muted"]}; font-weight:500; padding:6px 0;
  border-bottom:1px solid {ui.COLORS["border"]}; }}
.cerbi-src-name {{ font-weight:600; color:{ui.COLORS["text_primary"]}; font-size:14px; }}
.cerbi-src-detail {{ color:{ui.COLORS["text_muted"]}; font-size:12px; overflow-wrap:anywhere; }}
.cerbi-src-rows {{ font-family:{ui.MONO_STACK}; font-size:13px; text-align:right;
  padding-top:2px; }}
.cerbi-mono {{ font-family:{ui.MONO_STACK}; font-size:12px; }}
.cerbi-upload-counts {{ font-family:{ui.MONO_STACK}; font-size:13px; padding:10px 12px;
  border-radius:6px; margin:4px 0 8px; }}
.cerbi-runs {{ width:100%; border-collapse:collapse; font-size:13px; }}
.cerbi-runs-wrap {{ overflow-x:auto; border:1px solid {ui.COLORS["border"]}; border-radius:8px; }}
.cerbi-runs th {{ text-align:left; font-weight:500; color:{ui.COLORS["text_secondary"]};
  background:{ui.COLORS["bg_subtle"]}; padding:10px 12px; white-space:nowrap; }}
.cerbi-runs td {{ padding:10px 12px; border-top:1px solid {ui.COLORS["border"]};
  color:{ui.COLORS["text_primary"]}; white-space:nowrap; }}
.cerbi-runs td.num, .cerbi-runs th.num {{ text-align:right; font-family:{ui.MONO_STACK}; }}
.cerbi-runs tr.failed td {{ background:#FEF2F2; }}
.cerbi-runs tr.error-line td {{ border-top:none; white-space:normal; padding-top:0; }}
.cerbi-runs .error-text {{ font-family:{ui.MONO_STACK}; font-size:12px; color:#B91C1C;
  background:{ui.COLORS["bg_surface"]}; border:1px solid {ui.COLORS["border"]};
  border-radius:6px; padding:8px 10px; overflow-wrap:anywhere; }}
.cerbi-admin-title {{ font-size:24px; line-height:1.25; font-weight:700; margin:0;
  padding:0; color:{ui.COLORS["text_primary"]}; letter-spacing:-0.01em; }}
.cerbi-src-sep {{ border-top:1px solid {ui.COLORS["border"]}; margin:2px 0; }}
.cerbi-topbar-meta {{ display:flex; gap:10px; justify-content:flex-end; align-items:center;
  font-family:{ui.MONO_STACK}; font-size:12px; color:{ui.COLORS["text_muted"]};
  padding-top:14px; }}
@media (max-width: 900px) {{
  .cerbi-health {{ grid-template-columns:repeat(2, minmax(0, 1fr)); }}
  .cerbi-health-cell:nth-child(3) {{ padding-left:0; border-left:none; }}
}}
</style>
"""


def dataset_label(key: str) -> str:
    return DATASET_REGISTRY[key].name


def badge(label: str, tone: str) -> str:
    return ui.status_badge_html(label, tone)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Data access (short caches; cleared after every run so counts are current)
# ---------------------------------------------------------------------------


def read_freshness(table: str) -> dict[str, Any] | None:
    try:
        return queries.get_table_freshness(table)
    except Exception:
        return None


@st.cache_data(ttl=CACHE_TTL_SECONDS, show_spinner=False)
def load_freshness() -> dict[str, dict[str, Any] | None]:
    return {key: read_freshness(cfg.target_table) for key, cfg in DATASET_REGISTRY.items()}


@st.cache_data(ttl=CACHE_TTL_SECONDS, show_spinner=False)
def load_history(limit: int = HISTORY_LIMIT) -> pd.DataFrame:
    return queries.get_pipeline_run_history(limit=limit)


@st.cache_data(ttl=CDC_CACHE_TTL_SECONDS, show_spinner="Checking CDC services...")
def load_cdc_snapshot() -> Any:
    return monitor.get_cdc_health_snapshot()


@st.cache_data(ttl=CDC_CACHE_TTL_SECONDS, show_spinner=False)
def load_throughput(hours: int = THROUGHPUT_HOURS) -> pd.DataFrame:
    return queries.get_cdc_throughput(hours=hours)


def clear_caches() -> None:
    load_freshness.clear()
    load_history.clear()


# ---------------------------------------------------------------------------
# Pipeline execution
# ---------------------------------------------------------------------------


def _start_failure_row(key: str, before: dict[str, Any] | None, exc: Exception) -> dict[str, Any]:
    return {
        "Dataset": dataset_label(key),
        "Status": "Failed",
        "Extracted": 0,
        "Validated": 0,
        "Rejected": 0,
        "Loaded": 0,
        "Warehouse rows before": None if before is None else before["row_count"],
        "Warehouse rows after": None,
        "Duration": ui.MISSING_VALUE,
        "Error": f"Run could not start: {admin.short_error(exc)}",
    }


def execute(keys: list[str], *, use_snapshot: bool, source_path: Path | None = None) -> None:
    """Run pipelines one after another with step progress, then store results for display."""
    outcomes: list[dict[str, Any]] = []
    label = dataset_label(keys[0]) if len(keys) == 1 else f"{len(keys)} pipelines"
    with st.status(f"Running {label}...", expanded=True) as status:
        for key in keys:
            table = DATASET_REGISTRY[key].target_table
            before = read_freshness(table)
            st.write(f"**{dataset_label(key)}**: {', '.join(STEPS)}")
            try:
                result = runner.run_pipeline(
                    key, source_path=source_path, use_snapshot=use_snapshot
                )
            except Exception as exc:  # e.g. PostgreSQL unreachable for the audit row
                outcomes.append(
                    {"key": key, "row": _start_failure_row(key, before, exc), "preserved": None}
                )
                st.write(f"Could not start: {admin.short_error(exc)}")
                continue
            after = read_freshness(table)
            rows_before = None if before is None else before["row_count"]
            rows_after = None if after is None else after["row_count"]
            outcomes.append(
                {
                    "key": key,
                    "row": admin.run_result_row(result, rows_before, rows_after),
                    "preserved": admin.data_preserved(result, rows_before, rows_after),
                }
            )
            if result.succeeded:
                st.write(f"Loaded {result.rows_loaded:,} rows into `{table}`.")
            else:
                st.write(f"Failed: {admin.short_error(result.error_message)}")
        failed = sum(1 for o in outcomes if o["row"]["Status"] != "Success")
        if failed:
            status.update(
                label=f"{label}: {failed} of {len(outcomes)} failed", state="error", expanded=False
            )
        else:
            status.update(label=f"{label}: completed", state="complete", expanded=False)
    st.session_state[KEY_RESULTS] = outcomes
    clear_caches()


# ---------------------------------------------------------------------------
# Top bar and sidebar
# ---------------------------------------------------------------------------


def sidebar_footer(snapshot: Any) -> str:
    if snapshot is None:
        return "CDC stream: Unknown<br>Health check failed"
    status = admin.STAGE_STATUS_LABELS.get(
        str(snapshot.overall_status), str(snapshot.overall_status).title()
    )
    lag = admin.kafka_lag(snapshot)
    lag_text = ui.MISSING_VALUE if lag is None else f"{lag:,} msgs"
    return f"CDC stream: {html.escape(status)}<br>Kafka lag: {html.escape(lag_text)}"


def render_topbar(snapshot: Any) -> str:
    """Title, search box, and last-check time. Returns the search text."""
    left, middle, right = st.columns([5, 4, 3], vertical_alignment="center")
    with left:
        st.markdown(
            f'<div class="cerbi-admin-title" role="heading" aria-level="1">'
            f"{html.escape(PAGE_TITLE)}</div>"
            '<div class="cerbi-page-sub">Batch ETL, CSV uploads, and CDC health</div>',
            unsafe_allow_html=True,
        )
    with middle:
        search = st.text_input(
            "Search",
            key=KEY_SEARCH,
            placeholder="Search run ID, dataset, or API",
            label_visibility="collapsed",
        )
    with right:
        checked = admin.format_timestamp(
            None if snapshot is None else snapshot.checked_at, ui.MISSING_TEXT
        )
        st.markdown(
            f'<div class="cerbi-topbar-meta"><span>{html.escape(checked)}</span>'
            f"{ui.status_badge_html('Admin', 'info', show_icon=False)}</div>",
            unsafe_allow_html=True,
        )
    return search or ""


# ---------------------------------------------------------------------------
# Row 1: infrastructure health + CDC throughput
# ---------------------------------------------------------------------------


def render_health_card(
    freshness: dict[str, dict[str, Any] | None],
    history: pd.DataFrame,
    snapshot: Any,
    cdc_error: str | None,
    use_snapshot: bool,
) -> None:
    with ui.bento_card("health"):
        head, action = st.columns([3, 2], vertical_alignment="top")
        with head:
            ui.render_card_header(
                "Pipeline and infrastructure health",
                "ClickHouse warehouse, Debezium CDC, Kafka, and batch ETL status",
            )
        with action:
            run_all = st.button(
                "Run all pipelines",
                type="primary",
                icon=":material/play_arrow:",
                width="stretch",
                key="dm_run_all",
            )
        cells = admin.health_cells(freshness, history, snapshot)
        st.markdown(
            '<div class="cerbi-health">'
            + "".join(
                f'<div class="cerbi-health-cell">{badge(c.status, c.tone)}'
                f'<div class="cerbi-health-label">{html.escape(c.label)}</div>'
                f'<div class="cerbi-health-value">{html.escape(c.value)}</div>'
                f'<div class="cerbi-health-caption">{html.escape(c.caption)}</div></div>'
                for c in cells
            )
            + "</div>",
            unsafe_allow_html=True,
        )
        if snapshot is None:
            st.error(f"CDC health could not be checked: {cdc_error or 'unknown error'}")
        else:
            stages = admin.cdc_stage_rows(snapshot)
            # Debezium and Kafka already have cells above; list the other stages' problems.
            covered = {"Debezium connector", "Kafka topics"}
            lines = [
                f"{s['stage']}: {s['detail']}"
                for s in stages
                if s["status"] != "HEALTHY" and s["stage"] not in covered
            ]
            if lines:
                st.caption("Needs attention: " + " | ".join(lines))
        if st.button("Refresh health", key="dm_cdc_refresh"):
            load_cdc_snapshot.clear()
            load_throughput.clear()
            st.rerun()
    if run_all:
        execute(list(DATASET_REGISTRY), use_snapshot=use_snapshot)
        st.rerun()


def build_throughput_figure(series: pd.DataFrame) -> go.Figure:
    fig = go.Figure(
        go.Scatter(
            x=series["bucket"],
            y=series["events"],
            mode="lines",
            line={"color": ui.COLORS["secondary"], "width": 2},
            fill="tozeroy",
            fillcolor="rgba(14, 116, 144, 0.08)",
            hovertemplate="%{x|%Y-%m-%d %H:00} UTC<br>%{y:,} events<extra></extra>",
        )
    )
    ui.apply_cerbi_chart_theme(fig, "", "", height=210)
    fig.update_layout(title=None, margin={"l": 8, "r": 8, "t": 8, "b": 24}, showlegend=False)
    fig.update_xaxes(tickformat="%H:%M", nticks=5)
    fig.update_yaxes(rangemode="tozero", nticks=4)
    return fig


def render_throughput_card(snapshot: Any) -> None:
    with ui.bento_card("throughput"):
        overall = None if snapshot is None else str(snapshot.overall_status)
        ui.render_card_header(
            "CDC stream throughput",
            f"Events ingested into cdc_events per hour, last {THROUGHPUT_HOURS} hours (UTC)",
            tag=admin.STAGE_STATUS_LABELS.get(overall, "Unknown") if overall else "Unknown",
            tone=admin.STAGE_STATUS_TONES.get(overall or "", "neutral"),  # type: ignore[arg-type]
        )
        try:
            raw = load_throughput()
        except Exception as exc:
            st.error(f"Throughput is unavailable: {admin.short_error(exc)}")
            return
        series = admin.throughput_series(raw, datetime.now(UTC), THROUGHPUT_HOURS)
        total = int(series["events"].sum())
        if total == 0:
            st.markdown(
                f"No CDC events in the last {THROUGHPUT_HOURS} hours. Submit activity or run "
                "`scripts/simulate_clients.py` to generate traffic."
            )
        else:
            st.plotly_chart(
                build_throughput_figure(series),
                width="stretch",
                config=ui.PLOTLY_CONFIG,
                key="dm_throughput",
            )
        topics = admin.cdc_topics(snapshot)
        parts = [f"Topic: {', '.join(topics)}"] if topics else []
        parts += [f"Total: {total:,} events", f"Average: {total / THROUGHPUT_HOURS:,.1f} per hour"]
        if total:
            st.caption(" | ".join(parts))
        if snapshot is not None:
            tables = admin.cdc_table_frame(snapshot)
            if not tables.empty:
                st.markdown("**All-time events by source table**")
                st.dataframe(tables, hide_index=True, width="stretch")


# ---------------------------------------------------------------------------
# Row 2: configured sources + CSV upload
# ---------------------------------------------------------------------------


def render_sources_card(
    freshness: dict[str, dict[str, Any] | None], history: pd.DataFrame, search: str
) -> bool:
    """Per-source rows with a Run ETL button each. Returns whether snapshot mode is chosen."""
    with ui.bento_card("sources"):
        ui.render_card_header(
            "Configured data sources", f"{len(DATASET_REGISTRY)} registered connectors"
        )
        mode = st.segmented_control(
            "Extract from",
            [MODE_SNAPSHOT, MODE_LIVE],
            default=MODE_SNAPSHOT,
            key="dm_run_mode",
            help=MODE_HELP,
        )
        use_snapshot = (mode or MODE_SNAPSHOT) == MODE_SNAPSHOT
        if any(v is None for v in freshness.values()):
            st.warning(
                "Some warehouse tables could not be read. Check that ClickHouse is running; "
                "their row counts show as N/A."
            )
        keys = admin.search_sources(search)
        rows = [r for r in admin.source_rows(freshness, history) if r.key in keys]
        widths = [6, 2, 2, 2]
        header = st.columns(widths)
        for col, (text, align) in zip(
            header,
            [("Source", "left"), ("Rows", "right"), ("Last run", "left"), ("Action", "left")],
            strict=True,
        ):
            col.markdown(
                f'<div class="cerbi-src-head" style="text-align:{align}">{text}</div>',
                unsafe_allow_html=True,
            )
        if not rows:
            st.caption("No sources match the search. Clear the search box to see all sources.")
        clicked: str | None = None
        for index, row in enumerate(rows):
            if index:
                st.markdown('<div class="cerbi-src-sep"></div>', unsafe_allow_html=True)
            name_col, rows_col, status_col, action_col = st.columns(
                widths, vertical_alignment="center"
            )
            name_col.markdown(
                f'<div class="cerbi-src-name">{html.escape(row.name)}</div>'
                f'<div class="cerbi-src-detail">{html.escape(row.detail)}</div>',
                unsafe_allow_html=True,
            )
            rows_col.markdown(
                f'<div class="cerbi-src-rows">{html.escape(row.rows)}</div>',
                unsafe_allow_html=True,
            )
            status_col.markdown(badge(row.status, row.tone), unsafe_allow_html=True)
            if action_col.button("Run ETL", key=f"dm_run_{row.key}", width="stretch"):
                clicked = row.key
        st.caption(
            "Rows are counted with FINAL in the analytics database. Last sync is the newest "
            "successful batch run in application.pipeline_run (UTC)."
        )
    if clicked:
        execute([clicked], use_snapshot=use_snapshot)
        st.rerun()  # redraw health, sources, and history with the new counts
    return use_snapshot


def render_preview(preview: admin.UploadPreview) -> None:
    tone_bg, tone_fg = ("#F0FDF4", "#15803D") if preview.ok else ("#FEF2F2", "#B91C1C")
    st.markdown(
        f'<div class="cerbi-upload-counts" style="background:{tone_bg};color:{tone_fg};">'
        f"Extracted: {preview.rows_extracted:,} | Validated: {preview.rows_validated:,} | "
        f"Rejected: {preview.rows_rejected:,}</div>",
        unsafe_allow_html=True,
    )
    if preview.ok:
        st.caption(
            f"{preview.file_name} passes the source and warehouse contracts. "
            "Review the rows, then load."
        )
        st.dataframe(preview.sample, hide_index=True, width="stretch", height=180)
        if preview.rows_validated > len(preview.sample):
            st.caption(f"Showing the first {len(preview.sample)} of {preview.rows_validated} rows.")
        return
    st.error(preview.error or "The file could not be validated. Nothing was loaded.")
    if preview.failures:
        frame = admin.failures_frame(preview.failures)
        st.markdown(f"**Validation errors ({len(preview.failures)})**")
        st.dataframe(
            frame,
            hide_index=True,
            width="stretch",
            column_config={
                "Row": st.column_config.TextColumn("Row", width="small"),
                "Rule": st.column_config.TextColumn("Rule", width="medium"),
            },
        )
        if len(preview.failures) > len(frame):
            st.caption(f"Showing the first {len(frame)} errors.")


def render_upload_card() -> None:
    with ui.bento_card("upload"):
        ui.render_card_header(
            "CSV upload and validation",
            "Checked against the Pandera contracts; nothing loads until it passes",
            tag="Pandera",
            tone="info",
        )
        key = st.selectbox(
            "Curated dataset",
            list(DATASET_REGISTRY),
            format_func=dataset_label,
            key="dm_upload_key",
        )
        st.caption(
            f"Loads into `{DATASET_REGISTRY[key].target_table}`. Columns: "
            + ", ".join(f"`{c}`" for c in admin.template_columns(key))
        )
        st.download_button(
            "Download CSV template",
            admin.template_csv(key),
            file_name=f"{key}_template.csv",
            mime="text/csv",
            key="dm_template",
        )
        upload = st.file_uploader(
            "Drop a .csv file or browse",
            type=["csv"],
            key="dm_upload_file",
            help=f"UTF-8 CSV with a header row, up to {UPLOAD_LIMIT_MB} MB.",
        )
        if upload is None:
            st.session_state.pop(KEY_PREVIEW, None)
            st.session_state.pop(KEY_UPLOAD, None)
            return

        content = upload.getvalue()
        cached = st.session_state.get(KEY_PREVIEW)
        if (
            cached is None
            or cached.dataset_key != key
            or cached.file_name != Path(upload.name).name
            or st.session_state.get(KEY_UPLOAD) != content
        ):
            with st.spinner("Validating..."):
                cached = admin.preview_upload(key, content, upload.name)
            st.session_state[KEY_PREVIEW] = cached
            st.session_state[KEY_UPLOAD] = content
        render_preview(cached)

        if not cached.ok:
            return
        table = DATASET_REGISTRY[key].target_table
        confirmed = st.checkbox(
            f"Load {cached.rows_validated:,} rows into {table}. Matching keys are replaced "
            "with these values; other rows stay as they are.",
            key="dm_upload_confirm",
        )
        if st.button(
            "Load validated rows",
            type="primary",
            disabled=not confirmed,
            width="stretch",
            key="dm_upload_load",
        ):
            with tempfile.TemporaryDirectory(prefix="cerbi-upload-") as tmp:
                staged = Path(tmp) / cached.file_name
                staged.write_bytes(content)
                execute([key], use_snapshot=False, source_path=staged)
            st.session_state.pop(KEY_PREVIEW, None)
            st.rerun()


# ---------------------------------------------------------------------------
# Latest run outcome + run history
# ---------------------------------------------------------------------------


def render_last_results() -> None:
    outcomes = st.session_state.get(KEY_RESULTS)
    if not outcomes:
        return
    with ui.bento_card("outcome"):
        ui.render_card_header("Latest run outcome", "Row counts before and after each run")
        frame = pd.DataFrame([o["row"] for o in outcomes])
        st.dataframe(
            frame,
            hide_index=True,
            width="stretch",
            column_config={"Error": st.column_config.TextColumn("Error", width="large")},
        )
        for outcome in outcomes:
            name = dataset_label(outcome["key"])
            if outcome["preserved"] is True:
                st.success(
                    f"{name}: the run failed before loading, so existing warehouse rows were kept "
                    f"({admin.format_count(outcome['row']['Warehouse rows after'])} rows, "
                    "unchanged)."
                )
            elif outcome["preserved"] is False:
                st.error(
                    f"{name}: warehouse row count changed during a failed run. Check the table."
                )


def history_table_html(history: pd.DataFrame) -> str:
    head = (
        "<tr><th>Run ID</th><th>Dataset</th><th>Started (UTC)</th><th>Status</th>"
        '<th class="num">Extracted</th><th class="num">Validated</th>'
        '<th class="num">Rejected</th><th class="num">Loaded</th><th class="num">Duration</th></tr>'
    )
    body: list[str] = []
    for record in history.to_dict("records"):
        status = str(record.get("status") or "")
        label = admin.RUN_STATUS_LABELS.get(status, status.title() or ui.MISSING_VALUE)
        key = str(record.get("dataset_name") or "")
        table = (
            DATASET_REGISTRY[key].target_table.removeprefix("analytics.")
            if key in (DATASET_REGISTRY)
            else key
        )
        run_id = str(record.get("run_id") or "")
        started = admin.format_timestamp(record.get("started_at"), fmt="%Y-%m-%d %H:%M")
        duration = admin.format_duration(
            admin.duration_seconds(record.get("started_at"), record.get("finished_at"))
        )
        cls = ' class="failed"' if status == "FAILED" else ""
        body.append(
            f"<tr{cls}>"
            f'<td class="cerbi-mono" title="{html.escape(run_id, quote=True)}">'
            f"{html.escape(run_id[:8] or ui.MISSING_VALUE)}</td>"
            f"<td>{html.escape(table)}</td>"
            f'<td class="cerbi-mono">{html.escape(started)}</td>'
            f"<td>{badge(label, admin.RUN_STATUS_TONES.get(status, 'neutral'))}</td>"
            + "".join(
                f'<td class="num">{html.escape(admin.format_count(record.get(col)))}</td>'
                for col in ("rows_extracted", "rows_validated", "rows_rejected", "rows_loaded")
            )
            + f'<td class="num">{html.escape(duration)}</td></tr>'
        )
        error = admin.clean_text(record.get("error_message"))
        if error and not error.startswith(f"{key}:"):
            error = f"{key}: {error}"
        if error:
            body.append(
                f'<tr class="error-line{" failed" if status == "FAILED" else ""}">'
                f'<td colspan="9"><div class="error-text">ERROR {html.escape(error)}</div>'
                "</td></tr>"
            )
    return (
        f'<div class="cerbi-runs-wrap"><table class="cerbi-runs"><thead>{head}</thead>'
        f"<tbody>{''.join(body)}</tbody></table></div>"
    )


def render_history_card(history: pd.DataFrame, error: str | None, search: str) -> None:
    with ui.bento_card("history"):
        head, meta = st.columns([3, 2], vertical_alignment="top")
        with head:
            ui.render_card_header(
                "Pipeline run history and error log",
                "Every batch run with its row counts; failed runs show the full error",
            )
        with meta:
            st.markdown(
                f'<div class="cerbi-topbar-meta" style="padding-top:2px">'
                f"application.pipeline_run | Last {HISTORY_LIMIT} runs</div>",
                unsafe_allow_html=True,
            )
        if error:
            st.error(f"Run history is unavailable: {error}")
            return
        counts = admin.history_counts(history)
        if counts["total"] == 0:
            ui.render_empty_state("No batch runs logged yet. Click Run ETL on a source above.")
            return
        shown = admin.search_history(history, search)
        summary = (
            f"Success: {counts['SUCCESS']} | Failed: {counts['FAILED']} | "
            f"Running: {counts['RUNNING']}"
        )
        if search.strip():
            summary += f" | Showing {len(shown)} of {counts['total']} runs matching the search"
        st.caption(summary)
        if shown.empty:
            st.caption("No runs match the search. Clear the search box to see every run.")
            return
        st.markdown(history_table_html(shown), unsafe_allow_html=True)
        st.download_button(
            "Download run history (CSV)",
            data=shown.to_csv(index=False).encode("utf-8"),
            file_name="cerbi_pipeline_run_history.csv",
            mime="text/csv",
            key="dm_download_history",
        )


# ---------------------------------------------------------------------------
# Page
# ---------------------------------------------------------------------------


def main() -> None:
    ui.configure_page("Data Management | CERBI", layout="wide")
    ui.inject_bento_styles()
    st.markdown(PAGE_CSS, unsafe_allow_html=True)

    if not auth.render_admin_login_gate():
        return

    cdc_error: str | None = None
    try:
        snapshot = load_cdc_snapshot()
    except Exception as exc:
        snapshot = None
        cdc_error = admin.short_error(exc)

    ui.render_sidebar_shell(
        active=NAV_ACTIVE,
        groups=ui.ADMIN_NAV_GROUPS,
        footer=sidebar_footer(snapshot),
        brand_sub="Admin Operations",
    )
    auth.render_admin_signout_button()
    search = render_topbar(snapshot)

    freshness = load_freshness()
    history_error: str | None = None
    try:
        history = load_history()
    except Exception as exc:
        history = pd.DataFrame()
        history_error = f"{admin.short_error(exc)}. Check that PostgreSQL is running."

    use_snapshot = (st.session_state.get("dm_run_mode") or MODE_SNAPSHOT) == MODE_SNAPSHOT
    top_left, top_right = st.columns([7, 5])
    with top_left:
        render_health_card(freshness, history, snapshot, cdc_error, use_snapshot)
    with top_right:
        render_throughput_card(snapshot)

    mid_left, mid_right = st.columns([7, 5])
    with mid_left:
        render_sources_card(freshness, history, search)
    with mid_right:
        render_upload_card()

    render_last_results()
    render_history_card(history, history_error, search)


main()
