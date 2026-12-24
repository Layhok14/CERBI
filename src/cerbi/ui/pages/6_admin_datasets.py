"""Admin Datasets & Uploads: browse sources, inspect table rows, run ETL, and upload CSVs."""

from __future__ import annotations

import html
import io
import tempfile
import zipfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

from cerbi.config import DATASET_REGISTRY
from cerbi.db import queries
from cerbi.etl_pipeline import runner
from cerbi.ui import admin_data as admin
from cerbi.ui import auth
from cerbi.ui import components as ui

PAGE_TITLE = "Datasets & Uploads"
NAV_ACTIVE = "Datasets & Uploads"
CACHE_TTL_SECONDS = 15
HISTORY_LIMIT = 50
MODE_SNAPSHOT = "Saved snapshot"
MODE_LIVE = "Live DataEF API"
MODE_HELP = (
    "Saved snapshot: replay the DataEF responses saved in data/seed (works offline). "
    "Live DataEF API: download fresh data from data.mef.gov.kh. The regulations CSV is "
    "always read from data/seed/regulations.csv."
)
UPLOAD_LIMIT_MB = admin.MAX_UPLOAD_BYTES // (1024 * 1024)
KEY_PREVIEW = "adm_ds_upload_preview"
KEY_UPLOAD = "adm_ds_upload_bytes"
KEY_SELECTED = "adm_ds_selected"
KEY_RESULTS = "adm_ds_last_results"

DATASET_LOADERS: dict[str, Callable[[], pd.DataFrame]] = {
    "business_registrations": lambda: queries.get_business_registrations(
        start_year=0, end_year=65535
    ),
    "enterprise_stock": lambda: queries.get_enterprise_stock_by_province(),
    "sector_enterprises": lambda: queries.get_sector_enterprises(),
    "fdi_projects": lambda: queries.get_fdi_projects(),
    "regulations": lambda: queries.get_regulations(start_year=0, end_year=65535),
}


def dataset_label(key: str) -> str:
    return DATASET_REGISTRY[key].name


def badge(label: str, tone: str) -> str:
    return ui.status_badge_html(label, tone)  # type: ignore[arg-type]


def _detail_tags_html(detail: str) -> str:
    tags: list[str] = []
    for part in detail.split(" | "):
        if ":" in part:
            k, v = part.split(":", 1)
            tags.append(
                f'<span class="cerbi-meta-tag">'
                f'<span class="cerbi-meta-key">{html.escape(k.strip())}:</span> '
                f"{html.escape(v.strip())}</span>"
            )
        elif part.strip():
            tags.append(f'<span class="cerbi-meta-tag">{html.escape(part.strip())}</span>')
    return f'<div class="cerbi-meta-row">{"".join(tags)}</div>'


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


def clear_caches() -> None:
    st.cache_data.clear()


def _read_row_count(table: str) -> int | None:
    try:
        info = queries.get_table_freshness(table)
        return None if info is None else int(info.get("row_count", 0))
    except Exception:
        return None


def execute(keys: list[str], *, use_snapshot: bool, file_path: Path | None = None) -> None:
    outcomes: list[tuple[dict[str, Any], bool | None]] = []
    label = f"Running {dataset_label(keys[0])}" if len(keys) == 1 else "Running batch ETL"
    with st.status(label, expanded=True) as status:
        for key in keys:
            table = DATASET_REGISTRY[key].target_table
            before = _read_row_count(table)
            try:
                result = runner.run_pipeline(key, source_path=file_path, use_snapshot=use_snapshot)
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
    if file_path is not None and len(outcomes) == 1:
        row, _ = outcomes[0]
        msg = (
            f"CSV upload to {row['Dataset']} failed at {ts}."
            if failed
            else f"Loaded {row['Loaded']} validated rows into {row['Dataset']} at {ts}."
        )
    elif len(keys) == 1:
        name = dataset_label(keys[0])
        msg = f"{name} ETL failed at {ts}." if failed else f"{name} ETL completed at {ts}."
    else:
        msg = (
            f"{failed} of {len(outcomes)} dataset runs failed at {ts}."
            if failed
            else f"All {len(outcomes)} dataset runs completed at {ts}."
        )
    ui.notify_action(msg, key="adm_ds_notice")
    clear_caches()


def render_last_results() -> None:
    outcomes: list[tuple[dict[str, Any], bool | None]] | None = st.session_state.get(KEY_RESULTS)
    if not outcomes:
        return
    with ui.bento_card("last-run"):
        ui.render_card_header("Last run summary")
        st.dataframe(pd.DataFrame([row for row, _ in outcomes]), hide_index=True, width="stretch")
        if any(preserved for _, preserved in outcomes):
            st.success("A failed run stopped before loading; existing warehouse rows were kept.")


def render_dataset_detail(key: str) -> None:
    cfg = DATASET_REGISTRY[key]
    if st.button("Back to datasets", key="adm_ds_back"):
        st.session_state.pop(KEY_SELECTED, None)
        st.rerun()

    with ui.bento_card(f"detail-{key}"):
        ui.render_card_header(cfg.name, cfg.target_table)
        loader = DATASET_LOADERS.get(key)
        if loader is None:
            st.info("No table viewer is configured for this dataset.")
            return
        try:
            df = loader()
        except Exception as exc:
            st.error(f"Could not load rows: {admin.short_error(exc)}")
            return
        if df.empty:
            ui.render_empty_state("No rows found for this dataset.")
            return
        st.caption(f"{len(df):,} rows")
        st.dataframe(df, hide_index=True, width="stretch")
        st.download_button(
            "Download CSV",
            data=df.to_csv(index=False).encode("utf-8"),
            file_name=f"{key}.csv",
            mime="text/csv",
            key=f"adm_ds_dl_{key}",
        )


def _all_templates_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for key in DATASET_REGISTRY:
            zf.writestr(f"{key}_template.csv", admin.template_csv(key))
    return buf.getvalue()


def render_sources_card(freshness: dict[str, dict[str, Any] | None], history: pd.DataFrame) -> None:
    with ui.bento_card("sources"):
        head, refresh_col = st.columns([9, 3], vertical_alignment="center")
        with head:
            ui.render_card_header(
                "Configured datasets", f"{len(DATASET_REGISTRY)} registered sources"
            )
        with refresh_col:
            if st.button("Refresh datasets", key="adm_ds_refresh", width="stretch"):
                clear_caches()
                ui.notify_action(
                    f"Dataset counts refreshed at {datetime.now(UTC).strftime('%H:%M:%S UTC')}.",
                    key="adm_ds_notice",
                )
                st.rerun()
        ui.flush_notification("adm_ds_notice")

        mode = st.segmented_control(
            "ETL run source",
            [MODE_SNAPSHOT, MODE_LIVE],
            default=MODE_SNAPSHOT,
            selection_mode="single",
            required=True,
            key="adm_ds_run_mode",
            help=MODE_HELP,
        )
        use_snapshot = (mode or MODE_SNAPSHOT) == MODE_SNAPSHOT

        rows = admin.source_rows(freshness, history)
        widths = [5.5, 1.2, 1.7, 1.8, 1.8]
        header = st.columns(widths)
        for col, text in zip(header, ["Source", "Rows", "Last run", "View", "Action"], strict=True):
            col.markdown(
                f'<div style="font-size:12px;color:{ui.COLORS["text_muted"]};'
                f'font-weight:500;padding:4px 0;">{html.escape(text)}</div>',
                unsafe_allow_html=True,
            )

        clicked_run: str | None = None
        clicked_view: str | None = None
        for index, row in enumerate(rows):
            if index:
                st.markdown(
                    f'<div style="border-top:1px solid {ui.COLORS["border"]};margin:2px 0;"></div>',
                    unsafe_allow_html=True,
                )
            name_col, rows_col, status_col, view_col, action_col = st.columns(
                widths, vertical_alignment="center"
            )
            name_col.markdown(
                f'<div style="font-weight:600;color:{ui.COLORS["text_primary"]};'
                f'font-size:14px;">{html.escape(row.name)}</div>'
                f"{_detail_tags_html(row.detail)}",
                unsafe_allow_html=True,
            )
            rows_col.markdown(
                f'<div style="font-family:{ui.MONO_STACK};font-size:13px;">'
                f"{html.escape(row.rows)}</div>",
                unsafe_allow_html=True,
            )
            status_col.markdown(badge(row.status, row.tone), unsafe_allow_html=True)
            if view_col.button("View rows", key=f"adm_ds_view_{row.key}", width="stretch"):
                clicked_view = row.key
            if action_col.button("Run ETL", key=f"adm_ds_run_{row.key}", width="stretch"):
                clicked_run = row.key

    if clicked_view:
        st.session_state[KEY_SELECTED] = clicked_view
        st.rerun()
    if clicked_run:
        execute([clicked_run], use_snapshot=use_snapshot)
        st.rerun()


def render_preview(preview: admin.UploadPreview) -> None:
    tone_bg, tone_fg = ("#F0FDF4", "#15803D") if preview.ok else ("#FEF2F2", "#B91C1C")
    st.markdown(
        f'<div style="font-family:{ui.MONO_STACK};font-size:13px;padding:10px 12px;'
        f'border-radius:6px;margin:4px 0 8px;background:{tone_bg};color:{tone_fg};">'
        f"Extracted: {preview.rows_extracted:,} | Validated: {preview.rows_validated:,} | "
        f"Rejected: {preview.rows_rejected:,}</div>",
        unsafe_allow_html=True,
    )
    if preview.ok:
        st.dataframe(preview.sample, hide_index=True, width="stretch", height=180)
        return
    st.error(preview.error or "The file could not be validated. Nothing was loaded.")
    if preview.failures:
        st.dataframe(admin.failures_frame(preview.failures), hide_index=True, width="stretch")


def render_upload_card() -> None:
    with ui.bento_card("upload"):
        ui.render_card_header("CSV upload and validation")
        ds_col, tpl_col, zip_col = st.columns([6, 3, 3], vertical_alignment="bottom")
        with ds_col:
            key = st.selectbox(
                "Curated dataset",
                list(DATASET_REGISTRY),
                format_func=dataset_label,
                key="adm_ds_upload_key",
            )
        with tpl_col:
            st.download_button(
                "Download template",
                admin.template_csv(key),
                file_name=f"{key}_template.csv",
                mime="text/csv",
                width="stretch",
                key="adm_ds_template",
            )
        with zip_col:
            st.download_button(
                "Download all (ZIP)",
                _all_templates_zip(),
                file_name="cerbi_templates.zip",
                mime="application/zip",
                width="stretch",
                key="adm_ds_template_all",
            )
        upload = st.file_uploader(
            "Upload CSV",
            type=["csv"],
            key="adm_ds_upload_file",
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
            try:
                # preview_upload reads the dimension lookups from ClickHouse itself and
                # never writes anything (no raw archive, no pipeline_run row, no load).
                preview = admin.preview_upload(key, content, upload.name)
            except Exception as exc:
                preview = admin.UploadPreview(
                    dataset_key=key,
                    file_name=Path(upload.name).name,
                    stage="read",
                    error=f"Could not validate file: {admin.short_error(exc)}",
                )
            st.session_state[KEY_PREVIEW] = preview
            st.session_state[KEY_UPLOAD] = content
        else:
            preview = cached

        render_preview(preview)
        if not preview.ok:
            return
        confirmed = st.checkbox(
            f"Confirm loading {preview.rows_validated:,} validated rows into {dataset_label(key)}",
            key="adm_ds_confirm",
        )
        if st.button(
            "Load validated rows",
            type="primary",
            disabled=not confirmed,
            key="adm_ds_load",
        ):
            suffix = Path(preview.file_name).suffix or ".csv"
            with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
                tmp.write(content)
                tmp_path = Path(tmp.name)
            try:
                execute([key], use_snapshot=False, file_path=tmp_path)
            finally:
                tmp_path.unlink(missing_ok=True)
            st.session_state.pop(KEY_PREVIEW, None)
            st.session_state.pop(KEY_UPLOAD, None)
            st.rerun()


def main() -> None:
    ui.configure_page(f"{PAGE_TITLE} | CERBI", layout="wide")
    ui.inject_bento_styles()

    if not auth.render_admin_login_gate(active=NAV_ACTIVE):
        return

    ui.render_sidebar_shell(
        active=NAV_ACTIVE,
        groups=ui.ADMIN_NAV_GROUPS,
        footer="",
        brand_sub="Admin Operations",
    )
    auth.render_admin_signout_button()
    ui.render_topbar_title(PAGE_TITLE)

    selected = st.session_state.get(KEY_SELECTED)
    if selected and selected in DATASET_REGISTRY:
        render_dataset_detail(selected)
        return

    freshness = load_freshness()
    try:
        history = load_history()
    except Exception:
        history = pd.DataFrame()

    render_last_results()
    render_sources_card(freshness, history)
    render_upload_card()


main()
