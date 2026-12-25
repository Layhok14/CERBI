"""CERBI Streamlit multipage application entry point.

Run locally with:
    uv run streamlit run main.py
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import streamlit as st

from cerbi.ui import components as ui

APP_TITLE = "CERBI | Cambodia Business Activity Explorer"


def build_navigation_pages(
    pages_dir: Path = ui.PAGES_DIR,
    *,
    page_factory: Callable[..., Any] = st.Page,
) -> dict[str, list[Any]]:
    """Build grouped `st.Page` objects for all implemented pages under `pages_dir`."""
    discovered = ui.discover_pages(pages_dir)
    grouped: dict[str, list[Any]] = {}
    default_assigned = False
    for spec, path in discovered:
        page = page_factory(
            str(path),
            title=spec.label,
            url_path=spec.url_path,
            default=not default_assigned,
        )
        default_assigned = True
        grouped.setdefault(spec.group, []).append(page)
    return grouped


def main() -> None:
    st.set_page_config(page_title=APP_TITLE, page_icon=ui.get_page_icon(), layout="wide")
    st.session_state["_cerbi_multipage"] = True

    pages = build_navigation_pages()
    if not pages:
        ui.inject_bento_styles()
        ui.render_sidebar_shell(active="")
        ui.render_empty_state(
            "No UI pages were found under `src/cerbi/ui/pages/`. Add a page and reload."
        )
        return

    page_map: dict[str, Any] = {}
    for page_list in pages.values():
        for page in page_list:
            url = "/" if getattr(page, "default", False) else f"/{page.url_path}"
            page_map[url] = page
    st.session_state["_cerbi_pages"] = page_map

    current_page = st.navigation(pages, position="hidden")
    current_page.run()


if __name__ == "__main__":
    main()
