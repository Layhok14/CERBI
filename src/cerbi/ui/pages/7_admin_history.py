"""Admin Run History: search, inspect errors, and export `application.pipeline_run` logs."""

from __future__ import annotations

import html
from datetime import UTC, datetime

import pandas as pd
import streamlit as st

from cerbi.db import queries
from cerbi.ui import admin_data as admin
from cerbi.ui import auth
from cerbi.ui import components as ui

PAGE_TITLE = "Run History"
NAV_ACTIVE = "Run History"
CACHE_TTL_SECONDS = 15
HISTORY_LIMIT = 100
KEY_SEARCH = "adm_hist_search"

TABLE_CSS = f"""
<style>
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
</style>
"""


def _history_table_html(history: pd.DataFrame) -> str:
    frame = admin.history_frame(history)
    headers = [
        "Started",
        "Dataset",
        "Status",
        "Extracted",
        "Validated",
        "Rejected",
        "Loaded",
        "Duration",
        "Run ID",
    ]
    numeric_cols = {3, 4, 5, 6, 7}
    head = "".join(
        f'<th class="{"num" if i in numeric_cols else ""}">{html.escape(name)}</th>'
        for i, name in enumerate(headers)
    )
    rows_html: list[str] = []
    for _, row in frame.iterrows():
        status_raw = str(row["Status"]).strip()
        status_key = status_raw.upper()
        tone = admin.RUN_STATUS_TONES.get(status_key, "neutral")
        label = admin.RUN_STATUS_LABELS.get(status_key, status_raw or admin.MISSING_VALUE)
        row_class = "failed" if status_key == "FAILED" else ""
        cells = [
            f"<td>{html.escape(str(row['Started']))}</td>",
            f"<td>{html.escape(str(row['Dataset']))}</td>",
            f"<td>{ui.status_badge_html(label, tone)}</td>",  # type: ignore[arg-type]
            f'<td class="num">{html.escape(str(row["Extracted"]))}</td>',
            f'<td class="num">{html.escape(str(row["Validated"]))}</td>',
            f'<td class="num">{html.escape(str(row["Rejected"]))}</td>',
            f'<td class="num">{html.escape(str(row["Loaded"]))}</td>',
            f'<td class="num">{html.escape(str(row["Duration"]))}</td>',
            f"<td>{html.escape(str(row['Run ID']))}</td>",
        ]
        rows_html.append(f'<tr class="{row_class}">{"".join(cells)}</tr>')
        error = row["Error"]
        if error:
            rows_html.append(
                f'<tr class="failed error-line"><td colspan="{len(headers)}">'
                f'<div class="error-text">{html.escape(str(error))}</div></td></tr>'
            )
    return (
        f'<div class="cerbi-runs-wrap"><table class="cerbi-runs">'
        f"<thead><tr>{head}</tr></thead><tbody>{''.join(rows_html)}</tbody></table></div>"
    )


@st.cache_data(ttl=CACHE_TTL_SECONDS, show_spinner=False)
def load_history(limit: int = HISTORY_LIMIT) -> pd.DataFrame:
    return queries.get_pipeline_run_history(limit=limit)


def main() -> None:
    ui.configure_page(f"{PAGE_TITLE} | CERBI", layout="wide")
    ui.inject_bento_styles()
    st.markdown(TABLE_CSS, unsafe_allow_html=True)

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

    try:
        history = load_history()
        error = None
    except Exception as exc:
        history = pd.DataFrame()
        error = f"{admin.short_error(exc)}. Check that PostgreSQL is running."

    if error:
        st.error(f"Run history is unavailable: {error}")
        return

    counts = admin.history_counts(history)
    ui.render_kpi_strip(
        [
            ("Total runs", counts["total"], ""),
            ("Succeeded", counts["SUCCESS"], ""),
            ("Failed", counts["FAILED"], ""),
            ("Running", counts["RUNNING"], ""),
        ]
    )

    with ui.bento_card("history"):
        search_col, refresh_col, dl_col = st.columns([7, 2.5, 2.5], vertical_alignment="center")
        with search_col:
            search = st.text_input(
                "Search runs",
                key=KEY_SEARCH,
                placeholder="Search run ID, dataset, or error",
                label_visibility="collapsed",
            )
        with refresh_col:
            if st.button("Refresh", key="adm_hist_refresh", width="stretch"):
                load_history.clear()
                ui.notify_action(
                    f"Run history refreshed at {datetime.now(UTC).strftime('%H:%M:%S UTC')}.",
                    key="adm_hist_notice",
                )
                st.rerun()
        shown = admin.search_history(history, search or "") if counts["total"] else history
        with dl_col:
            st.download_button(
                "Download CSV",
                data=shown.to_csv(index=False).encode("utf-8"),
                file_name="cerbi_pipeline_run_history.csv",
                mime="text/csv",
                width="stretch",
                disabled=shown.empty,
                key="adm_hist_download",
            )
        ui.flush_notification("adm_hist_notice")

        if counts["total"] == 0:
            ui.render_empty_state("No batch runs logged yet.")
            return

        if shown.empty:
            st.caption("No runs match the search.")
            return
        st.markdown(_history_table_html(shown), unsafe_allow_html=True)


main()
