# Data Pipeline Architecture

**Project:** Cambodia Economic and Regulation Business Intelligence (`cerbi`)  
**Status:** Hybrid Batch + Real-Time CDC Architecture (v0.2) | **Updated:** 13 December 2026

---

## 1. Overview & Architectural Strategy

The platform uses a **dual-path data architecture** modeled on modern transactional-analytical systems:
1. **Batch ETL Path (Official Statistics):** Ingests periodic government datasets from DataEF APIs and curated ODC regulatory CSVs into structured `dim_*` and `fact_*` tables in **ClickHouse**.
2. **Real-Time CDC Path (Client-Driven Growth):** Captures continuous client submissions, saved filters, and query telemetry written to **PostgreSQL 17** and streams row-level changes via **Debezium** and **Apache Kafka** into **ClickHouse** (`cdc_events`).

---

## 2. Data Sources

### 2.1 Official Batch Sources (4 DataEF APIs + 1 Regulatory CSV)
All DataEF endpoints share one reusable Python connector: `https://data.mef.gov.kh/api/v1/public-datasets/{dataset_id}/json?page=1&page_size=100`.

| Dataset Name | Measure Type | Coverage | API Endpoint / Source | ClickHouse Target Table |
| :--- | :--- | :--- | :--- | :--- |
| **New Business Registration** | Flow (time series) | 2022–2024 | `.../pd_688aee7f79fe4d000707d9b0/json` | `analytics.fact_business_registrations` |
| **Total Enterprises by Province** | Stock (spatial) | 2024 | `.../pd_67e4cddddbc953000126f566/json` | `analytics.fact_enterprise_stock` |
| **Registered Enterprises by NSSF Sector** | Stock (sectoral) | 2022 | `.../pd_67a5872666a35300013bf9c0/json` | `analytics.fact_sector_enterprises` |
| **Approved FDI Projects by Sector** | Flow (investment) | Q1 2024 | `.../pd_67726a4693d4f00001fc5770/json` | `analytics.fact_fdi_projects` |
| **Cambodian Business Laws (4 Acts)** | Reference timeline | 2005–2025 | Curated CSV from [ODC Laws Record](https://data.opendevelopmentcambodia.net/en/laws_record/) | `analytics.dim_regulation` |

### 2.2 High-Growth Client OLTP Tables (PostgreSQL 17 → CDC)
* `application.client_submission`: Firm-level registration updates, provincial business activity reports, and regulatory feedback submitted by clients.
* `application.explorer_event`: Append-only log of client filter queries, indicator views, and regulation bookmarks.

---

## 3. End-to-End Data Flow

```text
PATH A: OFFICIAL BATCH ETL
DataEF APIs (4) + ODC CSV ─► Raw Landing (data/raw/) ─► Pandera Validation ─► ClickHouse (dim_* / fact_*)

PATH B: REAL-TIME CLIENT CDC
Client UI (Submissions & Telemetry)
        │ (Pydantic validation)
        ▼
PostgreSQL 17 (application schema, wal_level = logical)
        │ (pgoutput WAL stream)
        ▼
Debezium Connect ─► Apache Kafka (KRaft) ─► Python CDC Consumer ─► ClickHouse (cdc_events)
                                                                          │
Streamlit Dashboard (Overview, Explorers, & CDC Health Monitor) ◄─────────┘
```

### Stage Breakdown
1. **OLTP & Client Ingestion (PostgreSQL 17):** Streamlit validates client inputs with Pydantic and writes transactional records to `application.*`. PostgreSQL runs with `wal_level = logical` and a dedicated `PUBLICATION` for high-growth client tables.
2. **Real-Time CDC Stream (Debezium + Kafka KRaft + Python Consumer):**
   * **Debezium Connect** reads committed changes from PostgreSQL's Write-Ahead Log (WAL) via `pgoutput` and publishes JSON change events to Kafka topics. Only tables in publication `cerbi_cdc_pub` (`client_submission`, `explorer_event`) are streamed. Each event carries an `op` (`c` create, `u` update, `d` delete, `r` snapshot read) and the row key and values.
   * **Apache Kafka (KRaft mode)** buffers event streams without ZooKeeper overhead. It isolates Debezium from the consumer, holds events when one side is slower, and lets the replication slot keep advancing.
   * **Python CDC Consumer (`confluent-kafka` + `clickhouse-connect`)** polls the topics, batches messages, and inserts every event (`c`, `u`, `d`, `r`) with the full payload into ClickHouse `analytics.cdc_events`. It commits the Kafka offset only after ClickHouse accepts the insert; redelivered duplicates are removed by `ReplacingMergeTree` and `FINAL`.
3. **Batch ETL Path (Python + Pandera → ClickHouse):**
   * Admin triggers `cerbi.etl_pipeline.runner` from the Data Management page (or CLI).
   * Raw JSON/CSV responses are saved unmodified to `data/raw/<dataset>/<timestamp>.{json|csv}`.
   * Pandera validates schema types, non-negative counts, and business keys before transformation, and the transformed output is validated again before loading conformed dimensions (`dim_geography`, `dim_period`, `dim_sector`, `dim_regulation`) and fact tables into ClickHouse. Dimension keys are checked against the `dim_*` tables seeded from `data/seed/`.
   * Each run writes one row to `application.pipeline_run`: inserted as `RUNNING`, updated per stage with `rows_extracted`, `rows_validated`, `rows_rejected`, `rows_loaded`, then closed as `SUCCESS`. On error the row is marked `FAILED` with `error_message`; counts of stages not reached stay `0`.
   * Admin-uploaded files are saved to `data/raw/` and follow the same stages.
   * DataEF blocks scripted requests (HTTP 403). Responses saved from a browser are kept in `data/seed/dataef/<dataset>.json` and loaded with `python -m cerbi.etl_pipeline.load_snapshots`.
4. **Warehouse Serving & Health Monitoring (ClickHouse → Streamlit):**
   * **ClickHouse** serves both star-schema queries (`fact_*` joined to `dim_*`) and live client event rollups (`cdc_events`).
   * The Admin Data Management page queries Kafka topic offsets and ClickHouse `cdc_events` counts to display live CDC pipeline health. Each stage (PostgreSQL, Debezium, Kafka, consumer, ClickHouse) is checked separately on page render. Consumer status (`src/cerbi/cdc/monitor.py`) uses consumer-group lag (log-end offset minus committed offset) paired with the newest `cdc_events.ingested_at` to tell idle from dead.

---

## 4. Storage Architecture

### 4.1 PostgreSQL 17 (OLTP & Operational Metadata)
* `application.client_submission`: Client-submitted firm activity & regulatory compliance reports (CDC-enabled).
* `application.explorer_event`: Client filter and bookmark audit stream (CDC-enabled).
* `application.saved_filter` & `application.bookmark`: User workspace preferences.
* `application.pipeline_run`: Batch ETL execution logs (run ID, dataset, rows read/loaded, status, errors).

### 4.2 ClickHouse (Analytical Data Warehouse)
* **Conformed Dimensions (`ReplacingMergeTree`):** `dim_geography`, `dim_period`, `dim_sector`, `dim_regulation`.
* **Official Fact Tables (`ReplacingMergeTree`):** `fact_business_registrations`, `fact_enterprise_stock`, `fact_sector_enterprises`, `fact_fdi_projects` (strictly separated by flow vs. stock grain).
* **Real-Time Event Stream (`MergeTree`):** `cdc_events` partitioned by `toYYYYMM(event_ts)` and ordered by `(table_name, province_code, event_ts)` for sub-second aggregations as client volume scales.

---

## 5. Governance & Analytical Guardrails
* **Separate Grains:** Never plot registration flows and enterprise stocks on the same axis.
* **No False Causality:** Display regulatory milestones (`dim_regulation`) for historical context only; never claim timing proves causation.
* **Transparent Provenance:** Label every chart with its source agency, reporting period, unit, and whether metrics come from official DataEF batch loads or live client submissions.
