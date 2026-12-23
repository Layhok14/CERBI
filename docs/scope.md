# Project Scope: Cambodia Economic and Regulation Business Intelligence (`cerbi` v0.2)

## 1. Purpose & Core Idea
**Cambodia Economic and Regulation Business Intelligence (CERBI)** unifies official Cambodian economic statistics (DataEF), curated business regulations (Open Development Cambodia), and live client-submitted business activity reports into a single analytical platform.

By combining official government batch datasets with high-growth client submissions and explorer telemetry, the system demonstrates both **batch dimensional warehousing** and **real-time Change Data Capture (CDC)** within a 2-week, 6-person delivery scope.

---

## 2. User Roles & Workflows

### A. Client Side (Regulators, Economists, Business Owners)
Clients interact with the public portal to explore official data and contribute firm-level activity reports:

1. **Inspect Overview:** Open the Overview page to view latest official business KPIs alongside live crowdsourced activity counters.
2. **Explore Business Trends:** Open **Business Explorer**, select an indicator, province, and year range, and submit filters.
3. **Query Analytical Warehouse:** Server-side Python validates parameters and queries **ClickHouse** (`dim_*` and `fact_*` tables) to render Plotly charts and tables.
4. **Inspect Regulations:** Open **Regulation Explorer** to browse curated Cambodian laws, promulgation/effective dates, and source URLs.
5. **Save Preferences & Submit Activity (OLTP Writes):**
   * Save filter presets or bookmark regulations (stored in PostgreSQL `application`).
   * Submit standardized **Business Activity / Compliance Reports** (e.g., firm registration status, sector, province, and regulatory feedback). Every submission writes to PostgreSQL OLTP and streams in near real time via CDC into ClickHouse.

### B. Admin Side (Data Engineers & Platform Operators)
Administrators manage official dataset ingestion and monitor real-time pipeline health:

1. **Trigger Batch ETL:** Open **Data Management**, select a configured DataEF API or upload a template CSV, and click **Run Pipeline**.
2. **Validate & Publish Official Data:** Python extracts, validates contracts (Pandera), normalizes dimensions, and loads `dim_*` and `fact_*` tables into ClickHouse.
3. **Monitor CDC & Pipeline Health:** Inspect batch run logs (`application.pipeline_run`), Kafka consumer lag, and ClickHouse `cdc_events` ingestion metrics directly in the Data Management view.

---

## 3. End-to-End Lifecycle

```text
[Official Batch Path]
Admin triggers ETL ─► Python validates & transforms ─► ClickHouse Star Schema (dim_*/fact_*) ─► Client Charts

[Real-Time Client Path]
Client submits report / filter ─► PostgreSQL 17 (OLTP) ─► Debezium WAL ─► Kafka ─► ClickHouse (cdc_events) ─► Live Metrics
