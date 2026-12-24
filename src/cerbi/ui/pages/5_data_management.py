"""Admin Health & CDC: infrastructure health strip, Run all pipelines, and CDC throughput.

Datasets, CSV uploads, and table previews live on `6_admin_datasets.py`.
Batch run history and error logs live on `7_admin_history.py`.
"""

from __future__ import annotations

import html
from datetime import UTC, datetime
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

PAGE_TITLE = "Health & CDC"
NAV_ACTIVE = "Health & CDC"
CACHE_TTL_SECONDS = 15
CDC_CACHE_TTL_SECONDS = 30
HISTORY_LIMIT = 50
THROUGHPUT_HOURS = 24
KEY_RESULTS = "dm_last_results"

PAGE_CSS = f"""
<style>
.cerbi-health {{ display:grid; grid-template-columns:repeat(4, minmax(0, 1fr));
  gap:12px; margin-top:8px; }}
.cerbi-health-cell {{ background:{ui.COLORS["bg_surface"]};
  border:1px solid {ui.COLORS["border"]}; border-radius:0;
  padding:16px 14px; display:flex; flex-direction:column;
  align-items:center; text-align:center; }}
.cerbi-health-label {{ font-size:12px; color:{ui.COLORS["text_muted"]}; margin:8px 0 2px; }}
.cerbi-health-value {{ font-size:clamp(18px, 1.4vw, 22px); font-weight:700;
  color:{ui.COLORS["text_primary"]}; overflow-wrap:anywhere; }}
.cerbi-health-caption {{ font-size:12px; color:{ui.COLORS["text_secondary"]}; margin-top:2px;
  overflow-wrap:anywhere; }}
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


@st.cache_data(ttl=CACHE_TTL_SECONDS, show_spinner=False)
def load_freshness() -> dict[str, dict[str, Any] | None]:
    result: dict[str, dict[str, Any] | None] = {}
    for key, cfg in DATASET_REGISTRY.items():
        try:
            result[key] = queries.get_table_freshness(cfg.target_table)
        except Exception:
            result[key] = None
    return result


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
    st.cache_data.clear()


def _read_row_count(table: str) -> int | None:
    try:
        info = queries.get_table_freshness(table)
        return None if info is None else int(info.get("row_count", 0))
    except Exception:
        return None


def execute(keys: list[str], *, use_snapshot: bool = True) -> None:
    outcomes: list[tuple[dict[str, Any], bool | None]] = []
    label = f"Running {dataset_label(keys[0])}" if len(keys) == 1 else "Running all pipelines"
    with st.status(label, expanded=True) as status:
        for key in keys:
            table = DATASET_REGISTRY[key].target_table
            before = _read_row_count(table)
            try:
                result = runner.run_pipeline(key, source_path=None, use_snapshot=use_snapshot)
            except Exception as exc:
                now = datetime.now(UTC)
                result = runner.PipelineRunResult(
                    run_id=None,
                    dataset_key=key,
                    target_table=table,
                    status=runner.RunStatus.FAILED,
                    started_at=now,
                    finished_at=now,
                    duration_seconds=0.0,
                    error_message=admin.short_error(exc) or "Pipeline execution failed.",
                )
            after = _read_row_count(table)
            row = admin.run_result_row(result, before, after)
            preserved = admin.data_preserved(result, before, after)
            outcomes.append((row, preserved))
            st.write(f"{row['Dataset']}: {row['Status']}")
        failed = sum(1 for row, _ in outcomes if row["Status"] != "Success")
        if failed:
            status.update(
                label=f"{label}: {failed} of {len(outcomes)} failed", state="error", expanded=False
            )
        else:
            status.update(label=f"{label}: completed", state="complete", expanded=False)
    st.session_state[KEY_RESULTS] = outcomes
    ts = datetime.now(UTC).strftime("%H:%M:%S UTC")
    if len(keys) == 1:
        name = dataset_label(keys[0])
        msg = (
            f"{name} failed at {ts}."
            if failed
            else f"{name} completed at {ts}."
        )
    else:
        msg = (
            f"{failed} of {len(outcomes)} pipelines failed at {ts}."
            if failed
            else f"All {len(outcomes)} pipelines completed at {ts}."
        )
    ui.notify_action(msg, key="dm_health_notice")
    clear_caches()


def render_last_results() -> None:
    outcomes: list[tuple[dict[str, Any], bool | None]] | None = st.session_state.get(KEY_RESULTS)
    if not outcomes:
        return
    with ui.bento_card("last-run"):
        ui.render_card_header("Last run summary")
        rows = [row for row, _ in outcomes]
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
        if any(preserved for _, preserved in outcomes):
            st.success("A failed run stopped before loading; existing warehouse rows were kept.")


def render_health_card(
    freshness: dict[str, dict[str, Any] | None],
    history: pd.DataFrame,
    snapshot: Any,
    cdc_error: str | None,
) -> None:
    issues: list[dict[str, str]] = []
    with ui.bento_card("health"):
        head, refresh_col, action_col = st.columns([5, 2, 2], vertical_alignment="center")
        with head:
            ui.render_card_header("Pipeline and infrastructure health")
        with refresh_col:
            if st.button("Refresh health", key="dm_cdc_refresh", width="stretch"):
                load_cdc_snapshot.clear()
                load_throughput.clear()
                clear_caches()
                ui.notify_action(
                    f"Health status refreshed at {datetime.now(UTC).strftime('%H:%M:%S UTC')}.",
                    key="dm_health_notice",
                )
                st.rerun()
        with action_col:
            run_all = st.button(
                "Run all pipelines",
                type="primary",
                icon=":material/play_arrow:",
                width="stretch",
                key="dm_run_all",
            )
        ui.flush_notification("dm_health_notice")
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
            covered = {"Debezium connector", "Kafka topics"}
            issues = [
                {"Stage": str(s["stage"]), "Status": str(s["status"]), "Detail": str(s["detail"])}
                for s in stages
                if s["status"] != "HEALTHY" and s["stage"] not in covered
            ]
    if issues:
        with ui.bento_card("issues"):
            ui.render_card_header("Needs attention")
            rows_html = "".join(
                f"<tr><td>{html.escape(r['Stage'])}</td>"
                f"<td>{html.escape(r['Status'])}</td>"
                f"<td>{html.escape(r['Detail'])}</td></tr>"
                for r in issues
            )
            st.markdown(
                '<div class="cerbi-table-scroll"><table class="cerbi-plain-table">'
                "<thead><tr><th>Stage</th><th>Status</th><th>Detail</th></tr></thead>"
                f"<tbody>{rows_html}</tbody></table></div>",
                unsafe_allow_html=True,
            )
    if run_all:
        execute(list(DATASET_REGISTRY), use_snapshot=True)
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
    ui.apply_cerbi_chart_theme(fig, "", "", height=240)
    fig.update_layout(title=None, margin={"l": 8, "r": 8, "t": 12, "b": 28}, showlegend=False)
    fig.update_xaxes(tickformat="%H:%M", nticks=6)
    fig.update_yaxes(rangemode="tozero", nticks=4)
    return fig


def render_throughput_card(snapshot: Any) -> None:
    with ui.bento_card("throughput"):
        ui.render_card_header("CDC stream throughput")
        try:
            raw = load_throughput()
        except Exception as exc:
            st.error(f"Throughput is unavailable: {admin.short_error(exc)}")
            return
        series = admin.throughput_series(raw, datetime.now(UTC), THROUGHPUT_HOURS)
        total = int(series["events"].sum())
        if total == 0:
            st.markdown(f"No CDC events in the last {THROUGHPUT_HOURS} hours.")
        else:
            st.plotly_chart(
                build_throughput_figure(series),
                width="stretch",
                config=ui.PLOTLY_CONFIG,
                key="dm_throughput",
            )
            topics = admin.cdc_topics(snapshot)
            parts = [f"Topic: {', '.join(topics)}"] if topics else []
            parts += [
                f"Total: {total:,} events",
                f"Average: {total / THROUGHPUT_HOURS:,.1f} per hour",
            ]
            st.caption(" | ".join(parts))
        if snapshot is not None:
            tables = admin.cdc_table_frame(snapshot)
            if not tables.empty:
                st.markdown("**All-time events by source table**")
                st.dataframe(tables, hide_index=True, width="stretch")


def main() -> None:
    ui.configure_page(f"{PAGE_TITLE} | CERBI", layout="wide")
    ui.inject_bento_styles()
    st.markdown(PAGE_CSS, unsafe_allow_html=True)

    if not auth.render_admin_login_gate(active=NAV_ACTIVE):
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
        footer="",
        brand_sub="Admin Operations",
    )
    auth.render_admin_signout_button()
    ui.render_topbar_title(PAGE_TITLE)

    freshness = load_freshness()
    try:
        history = load_history()
    except Exception:
        history = pd.DataFrame()

    render_health_card(freshness, history, snapshot, cdc_error)
    render_last_results()
    render_throughput_card(snapshot)


main()
