# Visual Design System (`design.md`)

**Project:** Cambodia Economic and Regulation Business Intelligence (`cerbi`)  
**Scope:** Cambodia Business Activity Explorer (Public Portal & Admin Views)  
**UI Stack:** Streamlit (`>=1.40.0`) + Plotly (`>=5.24.0`)  
**Status:** Active Design Standard (v1.0) | **Last Updated:** 14 December 2026

These standards define the visual identity, layout, component patterns, and chart conventions for all pages under `src/cerbi/ui/pages/` and shared helpers in `src/cerbi/ui/components.py`. Analytical and architectural constraints (strict layer separation, grain separation, provenance labeling, and no causal claims) follow [`docs/rules.md`](./rules.md) and [`docs/pipeline.md`](./pipeline.md).

---

## 1. Design Principles

- **Institutional Clarity:** Present economic indicators and regulatory timelines with calm, high-contrast surfaces suited for economists, regulators, and business owners.
- **Provenance First:** Visually distinguish official DataEF/ODC batch statistics from live client CDC submissions at a glance.
- **Data Integrity Over Decoration:** Preserve `NULL` and SDMX status flags (`FINAL`, `PROVISIONAL`, `SUPPRESSED`, `MISSING`) explicitly; never style missing data as zero.
- **Zero-Clutter Hierarchy:** Prioritize KPIs, filters, and primary charts above secondary tables and metadata footnotes.

---

## 2. Typography

### 2.1 Font Families

| Role | Font Stack | Usage |
| :--- | :--- | :--- |
| **UI & Headings** | `"Inter", "Noto Sans Khmer", -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif` | Page titles, navigation, labels, body copy, chart text |
| **Monospace / Data IDs** | `"JetBrains Mono", "Fira Code", ui-monospace, SFMono-Regular, monospace` | Dataset IDs, ISO timestamps, province/ISIC codes, pipeline run IDs |

- Include `"Noto Sans Khmer"` in the fallback chain so Khmer-language law titles or province names render cleanly alongside Latin text.
- Apply `font-variant-numeric: tabular-nums;` to all KPI figures, table numeric columns, axis ticks, and timestamps so values align vertically.

### 2.2 Type Scale & Hierarchy

| Token | Element | Size | Line Height | Weight | Tracking |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `type-page-title` | Page H1 | `28px` (`1.75rem`) | `1.25` | `700` (Bold) | `-0.02em` |
| `type-section` | Section H2 | `20px` (`1.25rem`) | `1.30` | `600` (SemiBold) | `-0.01em` |
| `type-card-title` | Card / Chart H3 | `16px` (`1.00rem`) | `1.35` | `600` (SemiBold) | `0` |
| `type-kpi` | KPI Primary Value | `32px` (`2.00rem`) | `1.10` | `700` (Bold) | `-0.02em` |
| `type-body` | Body / Table Cell | `14px` (`0.875rem`) | `1.50` | `400` (Regular) | `0` |
| `type-label` | Form / Filter Label | `13px` (`0.8125rem`) | `1.35` | `500` (Medium) | `0` |
| `type-caption` | Source / Footnote / Axis | `12px` (`0.75rem`) | `1.40` | `400` (Regular) | `0.01em` |
| `type-overline` | KPI Label / Badge | `11px` (`0.6875rem`) | `1.20` | `600` (SemiBold) | `0.05em` (uppercase) |

- Limit prose width in explanatory callouts and regulation summaries to `65–75ch` (`~640px`) for readability.
- Never use font sizes smaller than `11px` anywhere in the UI or inside Plotly charts.

### 2.3 Khmer Script & Bilingual Display

- **Khmer Line Height:** Increase line height to `1.45–1.60` (rather than `1.25–1.35`) on any heading, card title, or body text containing Khmer script so stacked consonants (`ជើង`) and upper/lower vowel marks do not clip.
- **Bilingual Naming (`dim_geography`, `dim_regulation`):** Display `English Name (ខ្មែរ)` in tables, hover tooltips, and regulation headers (e.g., `Phnom Penh (ភ្នំពេញ)`). Keep dense chart axis ticks in English when space is constrained, and retain the bilingual label in the hover tooltip. If a language toggle is enabled, switch primary labels consistently across the page.

---

## 3. Color Palette

Light mode is the default theme for analytical readability and print/export fidelity.

### 3.1 Brand & Surface Tokens

| Token | Hex | Usage | Contrast vs. `#FFFFFF` |
| :--- | :--- | :--- | :--- |
| `--color-primary` | `#1B365D` | Deep institutional navy: primary actions, active nav, main series | `11.8:1` |
| `--color-primary-hover` | `#122643` | Primary button hover, active link emphasis | `14.9:1` |
| `--color-secondary` | `#0E7490` | Slate teal: secondary accents, live CDC metrics, interactive highlights | `5.4:1` |
| `--color-secondary-soft` | `#ECFEFF` | Subtle teal tint for live-stream badges and active filter chips | — |
| `--color-bg-page` | `#F8FAFC` | Main canvas background | — |
| `--color-bg-surface` | `#FFFFFF` | Cards, chart panels, tables, form containers | — |
| `--color-bg-subtle` | `#F1F5F9` | Sidebar background, table headers, input backgrounds | — |
| `--color-border` | `#E2E8F0` | Card outlines, table row dividers, input borders | — |
| `--color-border-strong` | `#CBD5E1` | Hover borders, chart axes, section dividers | — |

### 3.2 Text Tokens

| Token | Hex | Usage | Contrast vs. `#FFFFFF` |
| :--- | :--- | :--- | :--- |
| `--color-text-primary` | `#0F172A` | Headings, KPI values, primary table cells | `17.4:1` |
| `--color-text-secondary` | `#475569` | Subtitles, filter labels, secondary metadata | `7.6:1` |
| `--color-text-muted` | `#64748B` | Captions, axis ticks, provenance footers, placeholders | `4.8:1` |
| `--color-text-inverse` | `#FFFFFF` | Text on primary/semantic dark fills | — |

### 3.3 Semantic & Status Tokens

| Role | Foreground / Stroke | Background Fill | Usage |
| :--- | :--- | :--- | :--- |
| **Success / Healthy** | `#15803D` | `#F0FDF4` | Positive deltas, ETL `SUCCESS`, CDC consumer healthy |
| **Warning / Provisional** | `#B45309` | `#FFFBEB` | `PROVISIONAL` SDMX flag, elevated Kafka lag, non-blocking notices |
| **Danger / Error** | `#B91C1C` | `#FEF2F2` | Negative deltas (when unfavorable), ETL `FAILED`, validation errors, dead consumer |
| **Info / Official** | `#1D4ED8` | `#EFF6FF` | Official DataEF/ODC source badge, neutral contextual notices |
| **Neutral / Missing** | `#475569` | `#F1F5F9` | `SUPPRESSED` / `MISSING` flags, disabled filters, idle state |

- Do not rely on red/green alone for KPI trends: pair color with directional arrows (`▲`, `▼`, `—`) and explicit labels.

---

## 4. Spacing, Sizing, Layout & Responsive Rules

### 4.1 Spacing Scale (4px Base Unit)

| Token | Value | Typical Use |
| :--- | :--- | :--- |
| `--space-1` | `4px` | Icon-to-label gap, badge vertical padding |
| `--space-2` | `8px` | Compact control gaps, table cell vertical padding |
| `--space-3` | `12px` | Filter control gaps, KPI internal spacing |
| `--space-4` | `16px` | Standard card padding (`16px`–`20px`), grid column gutter |
| `--space-6` | `24px` | Vertical rhythm between dashboard sections |
| `--space-8` | `32px` | Major page section separation |

### 4.2 Shape & Elevation

- **Border Radius:** `6px` for buttons, inputs, and badges; `8px` for KPI cards, chart panels, and tables.
- **Borders over Shadows:** Use `1px solid #E2E8F0` to separate cards from the `#F8FAFC` canvas. Reserve subtle shadow (`0 1px 2px rgba(15, 23, 42, 0.05)`) for elevated cards and dropdown popovers.

### 4.3 Page Layout & Grid

Configure every page with `st.set_page_config(layout="wide")`.

- **Sidebar:** Fixed `260px` width on desktop for navigation and global context; collapsible on smaller viewports.
- **Main Content Area:** Max readable content width `1440px` centered with `24px` horizontal padding.
- **Standard Page Vertical Order:**
  1. **Page Header:** Title (`H1`), concise 1-line description, and data freshness/source summary.
  2. **Filter Bar:** Full-width horizontal container directly below the header (not buried at the bottom of the sidebar).
  3. **KPI Strip:** 3–4 equal-width metric cards (`st.columns(4)` on Overview/Explorers).
  4. **Primary Visualizations:** 1 full-width chart (`12 cols`) or 2-column split (`8/4` or `6/6` via `st.columns([2, 1])` / `st.columns(2)`).
  5. **Detail Table & Provenance:** Full-width sortable data table and source footnotes.

### 4.4 Responsive Breakpoints

| Viewport | Width | Sidebar | KPI Grid | Chart Grid | Filter Bar |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Desktop** | `>= 1200px` | Expanded (`260px`) | 4 columns | 2 columns or full-width | Single horizontal row (3–5 controls) |
| **Tablet** | `768px – 1199px` | Collapsible | 2×2 grid | Full-width stacked (or 2-col for small charts) | Wraps into 2 rows |
| **Mobile / Narrow** | `< 768px` | Collapsed drawer | 1 column stacked | 1 column stacked (`min-height: 300px`) | Vertical stack, full-width inputs |

- Keep horizontal tables scrollable inside their container (`use_container_width=True`) rather than causing page-level horizontal overflow.
- Avoid deeply nested `st.columns()` inside `st.columns()`, which breaks gracefully stacking on narrow screens.

---

## 5. Reusable UI Components

Implement shared rendering helpers in `src/cerbi/ui/components.py` so pages under `src/cerbi/ui/pages/` stay consistent and thin.

### 5.1 Buttons

| Variant | Style | Usage |
| :--- | :--- | :--- |
| **Primary** | Fill `#1B365D`, text `#FFFFFF`, hover `#122643` | Primary form submit (`Submit Report`, `Apply Filters`, `Run Pipeline`) |
| **Secondary** | Fill `#FFFFFF`, border `1px solid #CBD5E1`, text `#0F172A`, hover fill `#F1F5F9` | Secondary actions (`Save Preset`, `Export CSV`, `Reset Filters`) |
| **Tertiary / Link** | Transparent fill, text `#0E7490`, underline on hover | External ODC law links, inline "Clear all" actions |
| **Destructive (Admin)** | Fill `#B91C1C`, text `#FFFFFF`, hover `#991B1B` | Irreversible admin actions only; always require explicit confirmation |

- Minimum clickable height: `36px` (`40px` for primary form submit buttons).
- One primary button per form or toolbar section.

### 5.2 Cards (KPI & Content Containers)

- **KPI Metric Card:** White surface (`#FFFFFF`), `1px solid #E2E8F0`, `8px` radius, `16px` padding. Contains:
  1. **Overline label** (`11px`, uppercase, `#475569`) + **Source Badge** (`Official · DataEF` in Info Blue or `Live · CDC` in Soft Teal).
  2. **Primary value** (`32px`, Bold, tabular numerals, `#0F172A`) with unit.
  3. **Delta or Context line** (`12px`): period (`2024` or `Last 24h`) and directional change when comparing valid periods.
- **Chart / Content Card:** White surface (`#FFFFFF`), `1px solid #E2E8F0`, `8px` radius, `20px` padding. Contains card title (`H3`), optional subtitle with unit/grain, Plotly chart, and a compact provenance footer.

### 5.3 Tables

- Use `st.dataframe(..., use_container_width=True, hide_index=True)` with explicit `column_config`.
- **Alignment:** Left-align text/categories; right-align numbers, percentages, and currency; center-align compact status badges.
- **Formatting:**
  - **Numbers:** Thousands separators (`12,450`) and fixed decimals per column (e.g., `1` decimal for percentages, `2` for currency millions).
  - **Periods:** `YYYY` (annual), `YYYY-Q[1-4]` (quarterly), `YYYY-MM` (monthly), `YYYY-MM-DD` (daily/ISO).
  - **Currencies:** Always prefix with `USD` or `KHR` (e.g., `USD 4,920.50M`, `KHR 12,450M`)—never bare `$` signs. When any currency conversion is applied, state the exchange-rate source and vintage in the chart/table footnote.
- **Missing Values:** Display `NULL` cells as `—` alongside their SDMX status column (`FINAL`, `PROVISIONAL`, `SUPPRESSED`, `MISSING`)—never coerce to `0`.
- **Headers:** `#F1F5F9` background, `13px` SemiBold `#0F172A`, sticky on vertical scroll.

### 5.4 Forms

Applies to Client **Business Activity / Compliance Report** submissions and Admin **Batch ETL / CSV Upload** controls:

- Group related fields inside `st.form()` so edits do not trigger premature reruns before submission.
- Place labels above inputs (`13px` Medium `#0F172A`) and mark required fields with `*` plus helper text for expected format.
- Include a concise **Data Minimization Notice** on client forms reminding users to submit business-level attributes only (no PII, per `docs/rules.md` §6).
- Show inline Pydantic/Pandera validation errors directly beneath the relevant field or in a summary alert banner at the top of the form.
- Keep Admin ETL forms isolated on the **Data Management** page, clearly badged as `Admin`.

### 5.5 Navigation

- Use Streamlit multipage navigation in the left sidebar grouped into two clearly labeled sections:
  - **Explorer (Public):** `Overview`, `Business Explorer`, `Regulation Explorer`, `Submit Activity`
  - **Operations (Admin):** `Data Management` (batch ETL triggers, `pipeline_run` logs, CDC health monitor)
- Active page uses a `#1B365D` left accent bar (`3px`), `#EFF6FF` background tint, and `600` SemiBold `#1B365D` text.
- Display the project title (`CERBI`) and short subtitle (`Cambodia Business Activity Explorer`) in the sidebar header.

### 5.6 Filters

- Bind filter options dynamically to conformed ClickHouse dimensions (`dim_geography`, `dim_period`, `dim_sector`) and dataset metadata (`DATASET_REGISTRY`).
- **Capability-Driven Disabling:** When a selected dataset does not support a dimension (e.g., national-only series without provincial breakdown), render the control with `disabled=True` and a tooltip explaining why (e.g., `"Provincial breakdown unavailable for this dataset"`).
- Provide a visible **Reset Filters** secondary button and a **Save Filter Preset** control (persisted to PostgreSQL `application.saved_filter`).
- Show active filter summary chips when filters narrow the view below the full dataset.

---

## 6. Data Visualization Standards (Plotly)

Centralize a shared Plotly layout helper (e.g., `apply_cerbi_chart_theme(fig, ...)`) in `src/cerbi/ui/components.py` so every chart inherits identical typography, colors, margins, and hover styles.

### 6.1 Chart Color Palettes

**Categorical Palette (Colorblind-Safe, Ordered by Priority):**

| Order | Token | Hex | Intended Series |
| :--- | :--- | :--- | :--- |
| 1 | `chart-1` | `#1B365D` | Primary official series / national benchmark |
| 2 | `chart-2` | `#0E7490` | Secondary official series / live CDC comparison |
| 3 | `chart-3` | `#D97706` | Highlighted sector or province (amber) |
| 4 | `chart-4` | `#7C3AED` | 4th category (violet) |
| 5 | `chart-5` | `#059669` | 5th category (emerald) |
| 6 | `chart-6` | `#DC2626` | Alert / threshold / 6th category |
| Other | `chart-other` | `#94A3B8` | Grouped "Other" categories or background reference lines |

- Limit any single chart to **at most 6 categorical series**; aggregate remaining items into `"Other"` (`#94A3B8`).

**Sequential Scale (Choropleth & Magnitude Heatmaps):**
- 5-step single-hue navy/teal ramp: `#E0F2FE` → `#7DD3FC` → `#0284C7` → `#0369A1` → `#1B365D`.
- Missing or suppressed geographic areas: `#E2E8F0` with `#94A3B8` border, explicitly labeled `"No data / Suppressed"` in the legend and tooltip.

**Diverging Scale (YoY % Change / Net Variance):**
- `#B91C1C` (decline) → `#FCA5A5` → `#F8FAFC` (zero) → `#86EFAC` → `#15803D` (growth).

### 6.2 Chart Selection & Grain Rules

| Analytical Question | Chart Type | Grain Rule |
| :--- | :--- | :--- |
| Trend over time (e.g., `fact_business_registrations`) | Line chart (continuous) or vertical bar chart (discrete years) | Flow only; never overlay stock on the same axis |
| Sector comparison (`fact_sector_enterprises`, `fact_fdi_projects`) | Horizontal bar chart sorted descending by value | Label exact values at bar ends for `<= 10` bars |
| Provincial distribution (`fact_enterprise_stock`) | Cambodia choropleth map + ranked horizontal bar table | Stock only; specify snapshot year in subtitle |
| Live CDC telemetry (`cdc_events`) | Compact bar/line sparkline or time-bucketed area chart | Clearly badged `Live · CDC` |

- **Separate Grains (`docs/rules.md`):** Never plot flow measures (e.g., new registrations) and stock measures (e.g., total enterprises) on the same axis or dual-axis chart. Use separate stacked or side-by-side cards instead.
- **Regulatory Milestones (`dim_regulation`):** Render promulgation or effective dates as neutral vertical dashed lines (`#64748B`, `dash="dot"`, `width=1.5`) with concise top annotations (e.g., `"2021 Law on Investment"`). Never draw arrows or copy implying causation; include a neutral footnote: *"Regulatory milestones shown for historical context only."*

### 6.3 Labels, Axes, Legends & Tooltips

- **Title & Subtitle:** Centered sentence-case title using `<What is measured> by <group>` (`x=0.5`, `xanchor="center"`, `15px` SemiBold `#0F172A`). Omit chart subtitles when the title already states the metric and period. Avoid stacked parentheses or em-dashes in chart titles.
- **Legend Placement:** Center horizontal legends directly below the title (`x=0.5`, `y=1.02`, `yanchor="bottom"`, `margin.t >= 88`) so legends and titles never overlap at any viewport width.
- **Full-Width Charts:** Stack major charts full-width rather than placing two wide charts side-by-side so titles, labels, and bars never clip when the sidebar is open.
- **Clean Tooltips:** Use human-readable `hovertemplate` strings with units (e.g., `%{y}: %{x:,.0f} enterprises`). Never expose raw column names like `sector_name_en=...`.
- **Axes:**
  - Always label **both** axes in sentence case using `Measure (unit)` (e.g., `New registrations (count)`, `Total enterprises (count)`, `Approved projects (count)`, `Investment (USD millions)`). Never leave an axis blank (`title=None`) or use bare labels like `"Rows"` or `"%"`.
  - Keep clear spacing between axis titles and tick labels (`title_standoff=8` on x-axis, `title_standoff=10` on y-axis, `automargin=True`).
  - Start bar chart value axes at `0` (`rangemode="tozero"`).
  - Use subtle horizontal gridlines (`#E2E8F0`, `1px`); disable vertical gridlines on bar charts.
  - Abbreviate large tick values (`10K`, `1.5M`) while showing exact comma-formatted figures in hover tooltips.
  - Direct bar labels: show exact values outside bar ends (`<= 15` bars) with headroom (`1.15x`–`1.20x` on the value axis) so labels never clip; use dark ink (`#0F172A`) on light fills.
  - Log-spaced axes: keep raw unit ticks and note `using log scale` in the chart title rather than stacking parentheses on the axis title.
- **Legends:**
  - Place horizontal legends at the top-left below the subtitle (`orientation="h"`, `y=1.08`, `x=0`) to maximize plot width.
  - Omit the legend on single-series charts.
- **Tooltips (`hovermode="x unified"` for time series):**
  - White background (`#FFFFFF`), `1px solid #CBD5E1`, `#0F172A` text.
  - Always include: dimension label (province/sector/period), exact formatted value with unit, and SDMX status flag if not `FINAL`.
- **Provenance Footer (Mandatory on Every Chart):**
  - Include provenance **inside the Plotly figure** via `fig.add_annotation` anchored to the bottom margin (`y=-0.18` to `-0.22`, `xref="paper"`, `yref="paper"`, `11px` `#64748B`, with matching bottom margin `margin.b >= 70`) so exported PNGs retain their source citation when pasted into reports:
    `Source: DataEF (MEF) · Table: fact_business_registrations · Period: 2022–2024 · Updated: 2026-12-14 UTC` (or `Source: Live Client Submissions (CDC)`).
  - Use `render_provenance_footer(...)` beneath tables and KPI groups that are not Plotly figures.

### 6.4 Map Styles (Cambodia Provincial Choropleth)

- Scope to Cambodia's 25 provinces/capital (`dim_geography`) using `fitbounds="locations"` and `visible=False` on surrounding base geography so Cambodia fills the frame cleanly.
- Province borders: `1px solid #FFFFFF` (or `#94A3B8` for missing-data provinces).
- Hover highlight: deepen border to `#0F172A` (`1.5px`) and display province name (`English Name (ខ្មែរ)`), metric value, unit, share of national total (when applicable), and period.
- Pair every choropleth map with a synchronized ranked bar chart or searchable table so users can read small provinces (e.g., Phnom Penh, Kep, Pailin) accurately.

### 6.5 Standard Chart Heights & Export Config

| Chart Context | Height | Usage |
| :--- | :--- | :--- |
| **Primary Chart** | `380px` | Full-width trend lines, choropleth maps, main sector bar charts |
| **Secondary Chart** | `320px` | Side-by-side comparison charts in 2-column layouts |
| **CDC Telemetry Sparkline** | `120px` | Compact `cdc_events` ingestion rate or consumer-lag strips |

Pass a shared `PLOTLY_CONFIG` dict from `src/cerbi/ui/components.py` into every `st.plotly_chart(fig, use_container_width=True, config=PLOTLY_CONFIG)` call so downloaded PNGs are crisp (2×) and the modebar stays uncluttered:

```python
PLOTLY_CONFIG = {
    "displaylogo": False,
    "modeBarButtonsToRemove": ["lasso2d", "select2d"],
    "toImageButtonOptions": {"format": "png", "scale": 2},
}
```

---

## 7. Interaction States

| State | Visual Treatment | Implementation Notes |
| :--- | :--- | :--- |
| **Default** | Base token fill and `1px solid #E2E8F0` border | Resting state for cards, inputs, buttons |
| **Hover** | Darken primary fill to `#122643`; secondary surfaces tint to `#F1F5F9`; border strengthens to `#CBD5E1` | Smooth `150ms ease` transition |
| **Focus (Keyboard)** | `2px solid #0E7490` outer ring with `2px` offset (`box-shadow: 0 0 0 2px #FFFFFF, 0 0 0 4px #0E7490`) | Never remove browser/Streamlit focus outlines |
| **Active / Selected** | Primary navy `#1B365D` fill or `#EFF6FF` tint with `#1B365D` text and `3px` accent bar | Selected tabs, nav items, filter chips |
| **Disabled** | Fill `#F1F5F9`, text `#94A3B8`, border `#E2E8F0`, `cursor: not-allowed` | Used for unsupported filter dimensions; always pair with explanatory `help` tooltip |
| **Loading** | `st.spinner("Loading ClickHouse metrics...")` for queries; `st.status(...)` with step progress for Admin batch ETL runs | Avoid full-page blank flickers; keep filter bar visible during reruns |
| **Empty** | Centered neutral card (`#F8FAFC` dashed border `#CBD5E1`), concise reason (e.g., `"No records match the selected province and year range"`), and a **Reset Filters** button | Distinguish empty query results from backend errors |
| **Error** | `#FEF2F2` background, `1px solid #FECACA`, `#B91C1C` icon and text; concise actionable message | Never expose raw Python tracebacks or SQL strings in the UI (`docs/rules.md` §5) |

---

## 8. Accessibility & Readability Guidelines

- **Contrast (WCAG 2.1 AA):** Maintain at least `4.5:1` contrast for body/caption text and `3:1` for large text (`>= 18px` bold / `>= 24px` regular), icons, focus rings, and chart elements. All text tokens in §3.2 meet or exceed `4.5:1` on `#FFFFFF`.
- **Non-Color Indicators:** Pair status colors with text labels and icons (`✓` Success, `⚠` Warning/Provisional, `✕` Failed/Error, `—` Missing). Use distinct line styles (`solid`, `dash`, `dot`) in multi-series line charts when printing or viewing in grayscale.
- **Keyboard Operability:** Every filter, tab, form input, and button must be reachable via `Tab` / `Shift+Tab` with a visible focus ring. Avoid custom clickable `div` elements without native button semantics.
- **Domain Jargon & Tooltips:** Attach `help=` tooltips to specialized economic terms (e.g., `ISIC`, `NSSF`, `FDI`, `SDMX`, `CDC lag`) on first appearance on a page.
- **Concise Scannable Copy:** Write short, neutral labels (`"Approved FDI Projects (USD Millions)"` instead of verbose sentences). Keep numbers right-aligned and consistently rounded within each table or chart.

---

## 9. Developer Implementation Guide

### 9.1 Streamlit Theme Configuration

Define the global theme in `.streamlit/config.toml` so native Streamlit widgets match §2 and §3 without brittle CSS overrides:

```toml
[theme]
base = "light"
primaryColor = "#1B365D"
backgroundColor = "#F8FAFC"
secondaryBackgroundColor = "#F1F5F9"
textColor = "#0F172A"
font = "sans serif"
```

### 9.2 Shared UI Helpers (`src/cerbi/ui/components.py`)

Keep visual tokens and reusable widgets in `src/cerbi/ui/components.py` and import them into `src/cerbi/ui/pages/*.py`:

- **Token Constants:** Export `COLORS`, `CHART_PALETTE`, `SEQUENTIAL_SCALE`, `FONT_STACK`, and `PLOTLY_CONFIG` as the single source of truth for Plotly and controlled HTML snippets.
- **Native Streamlit vs. Controlled HTML Mapping:**
  - **Use Native Streamlit Widgets** for interactive controls, forms, tables, and operational states: `st.dataframe` (with `column_config`), `st.form`, `st.status`, `st.spinner`, `st.selectbox`, `st.multiselect`, `st.button`, `st.plotly_chart`, and `st.navigation`. Do not rebuild interactive inputs or tables in raw HTML.
  - **Use Controlled HTML Templates in `components.py`** only for compact, read-only presentation chrome where native widgets lack token-level layout control: `render_kpi_card`, `render_provenance_footer`, and `render_status_badge`. Always escape dynamic values (`html.escape`) before interpolating into HTML strings.
- **Component Helpers:**
  - `configure_page(page_title, layout="wide")`
  - `render_page_header(title, subtitle, source_badge=None)`
  - `render_kpi_card(label, value, unit, period, source_type, delta=None, status_flag="FINAL")`
  - `render_kpi_strip(items)`
  - `render_kpi_metric(label, value, caption="")`
  - `render_card_header(title, subtitle="", tag=None, tone="info")`
  - `render_status_badge(label, tone="neutral")`
  - `render_provenance_footer(source, table, period, updated_at)`
  - `render_db_error_banner(service="database", context=None, action=None)`
  - `render_empty_state(message, on_reset=None)`
  - `render_province_filter(...)`, `render_sector_filter(...)`, `render_period_filter(...)`, `render_dimension_filter_bar(...)`
  - `apply_cerbi_chart_theme(fig, title, subtitle, x_title=None, y_title=None, height=380, provenance=None)`
  - `add_regulatory_milestones(fig, regulations_df, ...)` and `render_plotly_chart(fig, ...)`
- **Layer Boundary Reminder (`docs/rules.md` §1):** UI modules only format data returned by the query/service layer. Never import `requests`, `confluent-kafka`, or raw SQL strings inside `src/cerbi/ui/`.

### 9.3 New Page Checklist

Before opening a PR for a new page in `src/cerbi/ui/pages/`:

1. Uses `st.set_page_config(layout="wide")` and standard header, filter bar, KPI strip, chart, and table order.
2. Uses tokens from `src/cerbi/ui/components.py` rather than hardcoded hex colors.
3. Disables unsupported filters dynamically with explanatory tooltips, and collapses facets that have no recorded tags into one note.
4. Labels every KPI and chart with source (`Official (DataEF)` vs. `Live (CDC)`), unit, reporting period, and last update timestamp.
5. Keeps flow and stock measures on separate axes and renders regulatory milestones without causal wording.
6. Handles `NULL`/SDMX flags (`N/A` or `Not recorded`), loading, empty, and error states cleanly without raw stack traces.
7. Passes the Anti-Slop & Human-Readable UI Rules (§10): no pastel icon tiles, no nested cards, no em-dashes, no clipped text.
8. Verified at desktop (`>= 1200px`) and narrow (`< 768px`) widths with no horizontal page overflow.

---

## 10. Anti-Slop & Human-Readable UI Rules

Every page, component, and UI string must be clear, calm, and usable for real people. Do not ship templated defaults.

### 10.1 Visual Restraint (No AI Slop)

- **No nested cards:** Do not place bordered or tinted KPI sub-cards inside another bento card. Use flat `render_kpi_metric` blocks separated by whitespace and subtle `#E2E8F0` hairline rules.
- **No pastel icon tiles:** Do not pair rainbow pastel backgrounds with saturated circular icons for neutral metrics.
- **No status colors on neutral data:** Reserve green, amber, and red strictly for real status or directional meaning (`FINAL`, `PROVISIONAL`, `ERROR`, consumer lag). Neutral counts (matching rows, topics, years, compliance points) use neutral ink (`#0F172A`, `#475569`, `#64748B`).
- **No decorative promo boxes for unbuilt features:** Do not render dark hero CTA cards or disabled primary buttons for pages that do not exist yet. Show unbuilt navigation items as muted rows with a quiet `Soon` label.
- **No clipped or truncated KPI text:** Never apply `overflow: hidden`, `-webkit-line-clamp`, or cramped fixed heights to metric values, labels, or captions.
- **No badge spam:** Show only badges that communicate source, real status, or record type. Use sentence case for labels and badges instead of tracked `ALL-CAPS`.
- **No arrow suffixes on buttons:** Write plain active verbs (`View on ODC`, `Reset`, `Export CSV`), not `View on ODC ↗` or `Open ->`.
- **No hidden core components:** Do not hide primary data, summaries, or visualizations behind `st.expander`, drawers, or extra toggle buttons. Render useful content directly on the page and remove redundant duplicate tables.
- **Adaptive single-result layout:** When filters narrow results down to 1 item, switch from the aggregate summary/spotlight grid to a single full-width detail card so the item is never duplicated and half the screen is never left empty.
- **Visible sidebar controls & grouped nav:** Group sidebar links under plain section labels (`Explorer`, `Operations`) and style both the collapse and expand sidebar toggle buttons with clear borders, hover states, and `:focus-visible` outlines. Keep generous top padding (at least `3.5rem`) so headers never clip when the sidebar collapses.
- **No clipped chart footers:** Wrap long Plotly provenance annotations across 2 lines so source metadata never clips horizontally.
- **Split square KPI boxes (2 lines, centered):** Render each metric in `render_kpi_strip` (and Admin health cells) as its own separate bordered box with sharp corners (`border-radius: 0`), centered text (`text-align: center`), and 2 lines only (label + value). Do not wrap KPI boxes in one shared outer container or add filler 3rd-line captions. Give each `st.pills` filter facet its own full-width row with `wrap=True` so options never clip behind neighboring columns.
- **Zero public engineering jargon:** Keep `OLTP`, `CDC`, `PostgreSQL`, `ClickHouse`, `Debezium`, `Official (DataEF)`/`(ODC)` badges, and sidebar footer copy off the public portal. Keep operational controls inside the 3 auth-gated Admin pages (`Health & CDC`, `Datasets & Uploads`, `Run History`).
- **Text-only SPA sidebar navigation:** Omit decorative icons from sidebar navigation links and use native `st.sidebar.page_link` in multipage mode so navigating between pages preserves `st.session_state` (including Admin sign-in). Keep sidebar width scoped to `[aria-expanded="true"]` and `.block-container` at `max-width: 100%` so content expands smoothly when collapsed.
- **Feedback on actions:** Refresh buttons show a timestamped `st.toast(...)` confirmation even when counts are unchanged. Error/attention lists on Admin pages render as structured tables (`Stage | Status | Detail`) rather than inline caption strings.

### 10.2 Copy & Punctuation (No Em-Dash Rule)

- **No em-dashes (`—`):** Do not use em-dashes in UI copy, labels, subtitles, dropdown options, or missing-value placeholders.
  - Missing numeric values: display `N/A` (or `ui.MISSING_VALUE`).
  - Missing dates or text fields: display `Not recorded` (or `ui.MISSING_TEXT`), or omit optional empty metadata parts instead of rendering placeholder separators.
  - Combining labels: use a colon (`LCE 2005: Law on Commercial Enterprises`), parentheses (`Official (ODC)`), or a vertical bar (`|`) in provenance/metadata lines.
- **Reduce middle-dot strings (`·`):** Avoid chaining metadata with `·` across headers and captions. Prefer explicit `Label: Value` pairs or clean ` | ` separators when two facts share one line.
- **Plain human language:** Name controls by what users do (`Find a regulation`, `Reset`), not internal system jargon. Explain empty states with one clear sentence telling the user what to do next.
- **Skip redundant charts:** Do not render a full bar chart for 0 or 1 category. Show a single concise summary line instead, and render the chart when comparing 2 or more categories.
