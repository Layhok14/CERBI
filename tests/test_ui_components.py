"""Unit and headless AppTest checks for shared helpers in `cerbi.ui.components`."""

from __future__ import annotations

import math
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import pytest
from streamlit.testing.v1 import AppTest

from cerbi.ui import components as ui


def _sample_geo_df() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "province_code": "KH-12",
                "province_name_en": "Phnom Penh",
                "province_name_kh": "ភ្នំពេញ",
                "is_national": 0,
            },
            {
                "province_code": "KH-17",
                "province_name_en": "Siem Reap",
                "province_name_kh": "សៀមរាប",
                "is_national": 0,
            },
            {
                "province_code": "KH-0",
                "province_name_en": "Cambodia",
                "province_name_kh": "កម្ពុជា",
                "is_national": 1,
            },
        ]
    )


def _sample_sector_df() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {"sector_code": "C", "sector_name_en": "Manufacturing", "source_taxonomy": "ISIC"},
            {
                "sector_code": "G",
                "sector_name_en": "Wholesale and retail trade",
                "source_taxonomy": "ISIC",
            },
            {
                "sector_code": "NSSF-GAR",
                "sector_name_en": "Garment Sector",
                "source_taxonomy": "NSSF",
            },
            {
                "sector_code": "FDI-GAR",
                "sector_name_en": "Garment",
                "source_taxonomy": "FDI",
            },
        ]
    )


def _sample_period_df() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {"period_key": "2023", "period_type": "YEAR"},
            {"period_key": "2024", "period_type": "YEAR"},
            {"period_key": "2024-Q1", "period_type": "QUARTER"},
            {"period_key": "2025", "period_type": "YEAR"},
        ]
    )


def test_format_number_handles_missing_and_formatting() -> None:
    assert ui.format_number(None) == "N/A"
    assert ui.format_number(float("nan")) == "N/A"
    assert ui.format_number(math.nan) == "N/A"
    assert ui.format_number(12450) == "12,450"
    assert ui.format_number(4920.5, decimals=2, prefix="USD ", suffix="M") == "USD 4,920.50M"


def test_provenance_helpers_have_no_em_dashes() -> None:
    single = ui.provenance_text("DataEF (MEF)", "fact_enterprise_stock", "2024", "2026-12-20 UTC")
    multi = ui.format_provenance_multiline(
        "DataEF (MEF)", "fact_enterprise_stock", "2024", "2026-12-20 UTC"
    )
    assert "—" not in single and "—" not in multi
    assert "\n" in multi
    assert "DataEF (MEF)" in multi and "fact_enterprise_stock" in multi


def test_build_dimension_options() -> None:
    geo_options = ui.build_province_options(_sample_geo_df())
    assert geo_options == [
        ("KH-12", "Phnom Penh (ភ្នំពេញ)"),
        ("KH-17", "Siem Reap (សៀមរាប)"),
    ]
    geo_with_nat = ui.build_province_options(_sample_geo_df(), include_national=True)
    assert len(geo_with_nat) == 3

    isic = ui.build_sector_options(_sample_sector_df(), taxonomy="ISIC")
    assert isic == [("C", "C: Manufacturing"), ("G", "G: Wholesale and retail trade")]
    nssf = ui.build_sector_options(_sample_sector_df(), taxonomy="NSSF")
    assert nssf == [("NSSF-GAR", "NSSF-GAR: Garment Sector")]
    all_sectors = ui.build_sector_options(_sample_sector_df(), taxonomy=None)
    assert len(all_sectors) == 4

    periods = ui.build_period_options(_sample_period_df())
    assert periods == ["2025", "2024-Q1", "2024", "2023"]
    annual_only = ui.build_period_options(_sample_period_df(), period_types=("YEAR",))
    assert annual_only == ["2025", "2024", "2023"]


def test_dataset_supports_filter_respects_registry() -> None:
    assert ui.dataset_supports_filter("business_registrations", "year") is True
    assert ui.dataset_supports_filter("business_registrations", "province") is False
    assert ui.dataset_supports_filter("business_registrations", "sector") is False

    assert ui.dataset_supports_filter("enterprise_stock", "province") is True
    assert ui.dataset_supports_filter("enterprise_stock", "year") is True
    assert ui.dataset_supports_filter("enterprise_stock", "sector") is False

    assert ui.dataset_supports_filter("fdi_projects", "sector") is True
    assert ui.dataset_supports_filter("fdi_projects", "province") is False
    assert ui.dataset_supports_filter(None, "province") is True


def test_chart_theme_and_regulatory_milestones() -> None:
    fig = go.Figure(go.Scatter(x=[2020, 2021, 2022, 2023], y=[10, 20, 30, 40]))
    regs = pd.DataFrame(
        [
            {"short_name": "LoI 2021", "effective_year": 2021, "effective_date": "2021-10-15"},
            {"short_name": "Undated", "effective_year": None, "effective_date": None},
        ]
    )
    ui.add_regulatory_milestones(fig, regs, year_axis=True)
    ui.apply_cerbi_chart_theme(
        fig,
        title="New Registrations",
        subtitle="Annual flow, 2020-2023",
        x_title="Year",
        y_title="Businesses",
        height=ui.CHART_HEIGHT_PRIMARY,
        provenance=ui.format_provenance_multiline(
            "DataEF (MEF)", "fact_business_registrations", "2020-2023", "2026-12-20 UTC"
        ),
    )
    assert fig.layout.height == ui.CHART_HEIGHT_PRIMARY
    assert len(fig.layout.shapes) == 1
    assert fig.layout.shapes[0].line.dash == "dot"
    annotation_texts = [ann.text for ann in fig.layout.annotations]
    assert any("LoI 2021" in text for text in annotation_texts)
    assert any("DataEF (MEF)" in text for text in annotation_texts)


def test_discover_pages_and_nav_groups(tmp_path: Path) -> None:
    discovered = ui.discover_pages()
    labels = [spec.label for spec, _ in discovered]
    assert "Regulation Explorer" in labels
    assert "Submit Activity" in labels

    # When all 5 pages exist, none are left with None URL.
    for spec in ui.PAGE_SPECS:
        (tmp_path / spec.filename).write_text("# page\n", encoding="utf-8")
    all_groups = ui.build_nav_groups(tmp_path)
    urls = [url for _, items in all_groups for _, _, url in items]
    assert len(urls) == sum(1 for spec in ui.PAGE_SPECS if spec.show_in_public_nav)
    assert all(url is not None and url.startswith("/") for url in urls)


def test_filter_bar_and_db_error_banner_render_via_apptest() -> None:
    def _app() -> None:
        import pandas as pd

        from cerbi.ui import components as c

        geo = pd.DataFrame(
            [
                {
                    "province_code": "KH-12",
                    "province_name_en": "Phnom Penh",
                    "province_name_kh": "ភ្នំពេញ",
                    "is_national": 0,
                }
            ]
        )
        sec = pd.DataFrame(
            [{"sector_code": "C", "sector_name_en": "Manufacturing", "source_taxonomy": "ISIC"}]
        )
        per = pd.DataFrame([{"period_key": "2024", "period_type": "YEAR"}])

        c.render_dimension_filter_bar(
            geo,
            sec,
            per,
            dataset_key="business_registrations",
            key_prefix="demo",
        )
        c.render_db_error_banner("ClickHouse", context="Metrics unavailable.")

    at = AppTest.from_function(_app, default_timeout=30).run()
    assert not at.exception
    # National-only dataset disables province and sector while keeping period enabled.
    assert at.selectbox(key="demo_province").disabled is True
    assert at.selectbox(key="demo_sector").disabled is True
    assert at.selectbox(key="demo_period").disabled is False
    assert len(at.error) == 1
    assert "Metrics unavailable." in at.error[0].value
    assert "ClickHouse" in at.error[0].value


@pytest.mark.parametrize("empty_df", [pd.DataFrame()])
def test_option_builders_handle_empty_dataframes(empty_df: pd.DataFrame) -> None:
    assert ui.build_province_options(empty_df) == []
    assert ui.build_sector_options(empty_df) == []
    assert ui.build_period_options(empty_df) == []


def test_logo_variants_exist_and_transparent_variants_have_alpha() -> None:
    import xml.etree.ElementTree as ET

    from PIL import Image

    for name, path in ui.LOGO_VARIANTS.items():
        assert path.is_file(), f"Missing logo variant: {name} ({path})"
        if path.suffix.lower() == ".svg":
            raw = path.read_text(encoding="utf-8")
            assert "—" not in raw
            root = ET.fromstring(raw)
            assert root.tag.endswith("svg")
            paths = [el for el in root.iter() if el.tag.endswith("path")]
            assert len(paths) >= 1, f"SVG {name} must contain vector <path> elements"
            continue
        with Image.open(path) as img:
            assert img.width > 0 and img.height > 0
            if not name.endswith("_white"):
                assert img.mode == "RGBA", f"Expected transparent RGBA for {name}"
                alpha_min, alpha_max = img.getchannel("A").getextrema()
                assert alpha_min == 0 and alpha_max == 255

    assert ui.get_page_icon() == str(ui.LOGO_VARIANTS["favicon"])
    uri = ui.load_logo_data_uri("icon")
    assert uri is not None and uri.startswith("data:image/png;base64,")
    svg_uri = ui.load_logo_data_uri("icon_svg")
    assert svg_uri is not None and svg_uri.startswith("data:image/svg+xml;base64,")
    with pytest.raises(KeyError):
        ui.get_logo_path("nonexistent")


def test_sidebar_shell_renders_transparent_logo_instead_of_placeholder() -> None:
    def _app() -> None:
        from cerbi.ui import components as c

        c.render_sidebar_shell(active="Overview")

    at = AppTest.from_function(_app, default_timeout=30).run()
    assert not at.exception
    sidebar = "\n".join(m.value for m in at.sidebar.markdown)
    assert "data:image/png;base64," in sidebar
    assert 'alt="CERBI logo"' in sidebar
    assert ">bar_chart<" not in sidebar
