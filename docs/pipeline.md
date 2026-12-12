# Data Pipeline Architecture

**Cambodia Business Activity Explorer**

**Status:** Prototype Architecture (2-Week Scope) | **Updated:** 12 December 2026

## 1. Overview & Design Principles

This document outlines how data moves from public sources into the **Cambodia Business Activity Explorer**. Built for a 4-person team over a 10-day delivery window, it uses a lightweight, single-server batch pipeline (**Python + PostgreSQL + Streamlit**) without distributed infrastructure overhead.

**Core Principles:**

* **Respect Data Grain:** Keep flow metrics (new registrations) and stock metrics (total active enterprises) in separate fact tables so charts never distort their meaning.
* **Conformed Dimensions:** Standardize provinces, sectors, and reporting periods once in reference tables so dashboard filters work reliably across datasets.
* **Fail Loudly, Publish Safely:** Validate incoming data against strict contracts before loading, and wrap database writes in transactions so failed runs never corrupt live dashboards.
* **Workload Separation:** Keep read-heavy dashboard queries (`analytics`), user preferences/logs (`application`), and admin-triggered ETL isolated from one another.

## 2. Scoped Data Sources (5 Core Sources)

To fit the 2-week prototype timeline while supporting provincial, sectoral, and historical filtering, the pipeline ingests **4 standardized DataEF JSON APIs** and **1 curated CSV** of key Cambodian regulations.

### 2.1 Automated API Sources (DataEF)

All four APIs share a single reusable Python connector calling `https://data.mef.gov.kh/api/v1/public-datasets/{dataset_id}/json?page=1&page_size=100`.

| Dataset Name | Measure Type | Coverage | Exact API Endpoint | Target Table |
| :--- | :--- | :--- | :--- | :--- |
| **New Business Registration** | **Flow** (registrations over time) | 2022–2024 | `.../pd_688aee7f79fe4d000707d9b0/json` | `fact_business_registrations` |
| **Total Enterprises & Companies by Province** | **Stock** (provincial counts) | 2024 | `.../pd_67e4cddddbc953000126f566/json` | `fact_enterprise_stock` |
| **Registered Enterprises by NSSF Sector** | **Stock** (sector counts) | 2022 | `.../pd_67a5872666a35300013bf9c0/json` | `fact_sector_enterprises` |
| **Approved FDI Projects by Sector** | **Flow** (investment projects) | Q1 2024 | `.../pd_67726a4693d4f00001fc5770/json` | `fact_fdi_projects` |

### 2.2 Curated Regulatory Source (CSV Upload)

* **Source:** Curated CSV maintained by the team (4–5 milestone laws from [Open Development Cambodia](https://data.opendevelopmentcambodia.net/en/laws_record/)) and loaded via the Admin Data Management page into `dim_regulation`:
  1. **Law on Commercial Enterprises (2005)** — [ODC Record](https://data.opendevelopmentcambodia.net/dataset/law-on-commercial-enterprises)
  2. **Law on Investment of the Kingdom of Cambodia (2021)** — [ODC Record](https://data.opendevelopmentcambodia.net/en/laws_record/law-on-the-investment-of-the-kingdom-of-cambodia)
  3. **Sub-Decree No. 139 on Implementation of the Law on Investment (2023)** — [ODC Record](https://data.opendevelopmentcambodia.net/laws_record/sub-decree-no-139-on-the-implementation-of-the-law-on-investment-of-the-kingdom-of-cambodia)
  4. **Prakas No. 117 on Simplification of Business Registration (2025)** — [ODC Record](https://data.opendevelopmentcambodia.net/en/dataset/prakas-no-117-on-the-simplification-of-business-registration)

> **Day 1 Inspection Rule:** Inspect live JSON payloads from all four DataEF endpoints first to verify field names, data types (e.g., numeric values returned as text), pagination, and geographic granularity before finalizing DDL scripts.

## 3. End-to-End Pipeline Flow

```text
[DataEF APIs (4)] ───┐
[Curated CSVs]   ───┴─► 1. Extract & Save Raw (data/raw/ immutable files)
                                │
                                ▼
                        2. Validate Contracts (Pandera / Python checks)
                                │
                                ▼
                        3. Stage & Normalize (PostgreSQL `staging`)
                                │
                                ▼
                        4. Transactional Upsert (PostgreSQL `analytics`)
                                │
                                ▼
                        5. Serve Dashboard (Streamlit + Plotly)
```

1. **Extraction & Raw Landing (`Python Requests`):** Fetch paginated JSON from DataEF or read admin-uploaded CSVs. Save untouched payloads to `data/raw/<dataset>/<timestamp>.{json|csv}` before processing.
2. **Contract Validation (`Pandera` / `Pandas`):** Verify required columns, parseable dates, non-negative numeric values, and duplicate business keys. Reject invalid records with clear error messages and stop publication if validation fails.
3. **Staging & Normalization (`PostgreSQL staging`):** Load validated records into `stg_*` tables and map raw province or sector strings to canonical dimension keys. Preserve `NULL` for missing observations—never coerce missing values to `0`.
4. **Idempotent Publication (`PostgreSQL analytics`):** Upsert clean records inside a single SQL transaction (`ON CONFLICT ... DO UPDATE`). Re-running the same extract updates existing records without creating duplicates.

## 4. PostgreSQL Database Architecture

One PostgreSQL instance is partitioned into three logical schemas to separate processing, warehouse analytics, and application state:

### 4.1 `analytics` Schema (Star Schema for Explorer Dashboards)

* **Conformed Dimensions (Shared Reference Tables):**
  * `dim_geography`: Canonical Cambodian provinces (`geo_sk`, ISO-3166-2 `KH-*` code, English/Khmer names, region).
  * `dim_period`: Standardized reporting intervals (`period_sk`, code like `2024` or `2024-Q1`, granularity, `start_date`, `end_date`).
  * `dim_sector`: Standardized industry classifications (`sector_sk`, canonical sector name, source label mapping).
  * `dim_regulation`: Curated laws and sub-decrees (`regulation_sk`, title, regulation type, issuing body, distinct `publication_date`, `promulgation_date`, and `effective_date`, summary, `source_url`).
* **Fact Tables (Separated by Grain):**
  * `fact_business_registrations` (Flow: province/period registration counts)
  * `fact_enterprise_stock` (Stock: provincial enterprise counts)
  * `fact_sector_enterprises` (Stock: NSSF-registered enterprises by sector)
  * `fact_fdi_projects` (Flow: approved FDI projects by sector)
* **Built-in Data Integrity:** Enforce `FOREIGN KEY` relationships, `UNIQUE` composite keys, `CHECK (count >= 0)`, and SDMX-style status flags (`FINAL`, `PROVISIONAL`, `SUPPRESSED`, `MISSING`).

### 4.2 `staging` & `application` Schemas

* **`staging`:** Intermediate landing tables (`stg_*`) mirroring raw source structures plus `raw_payload JSONB`. Never queried directly by public dashboard pages.
* **`application` (OLTP Workload):**
  * `pipeline_run`: Logs run ID, dataset name, trigger timestamp, status (`SUCCESS`/`FAILED`), rows read/loaded, and error summaries.
  * `saved_filter`: Stores user-saved Business Explorer filter presets (indicator, province, year range).
  * `bookmark`: Stores user-bookmarked regulatory records from the Regulation Explorer.

## 5. Application Workflows

* **Public Explorer Flow (Read Warehouse / Write App State):** Users filter by province, indicator, or year range on the Overview, Business Explorer, or Regulation Explorer pages. Server-side Python executes parameterized SQL against `analytics` and renders Plotly charts. Saving a filter or bookmark writes only to `application` and never triggers ETL.
* **Admin Ingestion Flow (Trigger ETL):** Authorized administrators open the Data Management page, select a configured dataset (or upload a valid CSV), and click **Run Pipeline**. The backend executes the Python ETL module, logs metrics to `application.pipeline_run`, and makes refreshed data immediately available to dashboard queries.

## 6. Data Governance & Analytical Guardrails

* **No Misleading Comparisons:** Never plot flow counts (new registrations) and stock counts (total enterprises) on the same axis or present registrations as net economic growth.
* **No False Causality:** Present regulatory milestones alongside business activity for historical context only—never claim a regulation caused a statistical change based on timing alone.
* **Transparent Provenance:** Display the source agency, exact reporting period, provincial coverage gaps, and last pipeline run timestamp on every dashboard view.

## 7. Future Expansion Backlog

Additional sources discovered during research (e.g., *2022 Economic Census*, *1993–2025 Macro Indicators*, *World Bank Enterprise Survey*, and *Labor Formality datasets*) are deferred to post-MVP phases. When scale requires it, the modular connector design allows adding **Prefect/Airflow** scheduling, **dbt Core** SQL models, or **S3-compatible** raw storage without rewriting existing dashboard queries.
