# Engineering & Architecture Standards (`rules.md`)

**Project:** Cambodia Economic and Regulation Business Intelligence (`cerbi`)  
**Status:** Active Hybrid Standards (v0.2) | **Last Updated:** 13 December 2026

These standards govern our 4-person engineering team across the batch ETL pipeline, real-time CDC stream, databases, and Streamlit application.

---

## 1. Modularity & Service Boundaries
* **Strict Layer Separation:** Enforce `UI (Streamlit) → Query/Service Layer → Storage/Messaging`. UI pages must never import `requests`, `confluent-kafka`, or raw SQL strings directly.
* **Workload Isolation:** Keep transactional writes (`PostgreSQL 17`), event streaming (`Kafka + Debezium`), and analytical reads (`ClickHouse`) decoupled. Dashboard filters must never trigger batch ETL jobs.
* **Headless Execution:** Both the Batch ETL runner (`cerbi.etl_pipeline.runner`) and the CDC consumer (`cerbi.cdc.consume`) must run independently via CLI and Docker Compose without Streamlit.
* **No Distributed Compute Overkill:** Use Pandas/Python and ClickHouse SQL for transforms. **Do not** add Apache Spark or Kubernetes during the 2-week scope.

---

## 2. Extensibility (Datasets, Filters & Events)
* **Config-Driven Batch Registry:** Register all official datasets in `DATASET_REGISTRY` (`config.py`) with endpoint ID, Pandera contract, transformer, target ClickHouse table, and supported filter dimensions (`province`, `sector`, `year`).
* **Capability-Driven Client Filters:** Bind Streamlit controls dynamically to dataset metadata and conformed dimension bounds (`dim_geography`, `dim_period`). Automatically disable unsupported filters (e.g., province selector for national-only series).
* **Schema-Evolution-Safe CDC Events:** Store raw Debezium payloads (`payload String` / JSON) alongside extracted routing columns (`op`, `table_name`, `province_code`, `event_ts`) in ClickHouse `cdc_events` so new client form fields never break the CDC consumer.

---

## 3. Data Pipelines (Batch ETL & Real-Time CDC)
* **Immutable Raw Landing:** Save untouched DataEF JSON and uploaded CSV files to `data/raw/<dataset>/<ISO8601_timestamp>.{json|csv}` before validation.
* **Fail-Loud Batch Validation:** Enforce Pandera contracts before loading ClickHouse. Reject malformed schemas or negative counts with clear error logs; preserve `NULL` with SDMX status flags (`FINAL`, `PROVISIONAL`, `SUPPRESSED`, `MISSING`)—never coerce missing values to `0`.
* **Idempotent Batch Loads:** Use ClickHouse `ReplacingMergeTree(updated_at)` (`ingested_at` for `cdc_events`) with deterministic business keys on `dim_*` and `fact_*` tables so re-running an extract never inflates counts.
* **Micro-Batched CDC Inserts:** Configure the Python Kafka consumer to flush micro-batches (e.g., every 100–500 messages or 1–2 seconds) into ClickHouse rather than 1-row-per-insert calls, preventing `MergeTree` part fragmentation.
* **Observability:** Log batch runs in `application.pipeline_run` and expose Kafka consumer status and ClickHouse `cdc_events` row counts on the Admin Data Management page.

---

## 4. Database Standards (PostgreSQL 17 & ClickHouse)
* **PostgreSQL 17 (OLTP):**
  * Enable `wal_level = logical` and create a scoped `PUBLICATION` covering only high-growth client tables (`client_submission`, `explorer_event`).
  * Enforce `PRIMARY KEY`, `FOREIGN KEY`, `NOT NULL`, and `CHECK` constraints in versioned SQL migrations (`sql/postgres/`).
* **ClickHouse (OLAP Warehouse):**
  * Maintain conformed dimension tables (`dim_geography`, `dim_period`, `dim_sector`, `dim_regulation`) and grain-separated `fact_*` tables in `sql/clickhouse/`.
  * Use `LowCardinality(String)` for repeated codes (`province_code`, `isic_section`, `op`) and define explicit `PARTITION BY` and `ORDER BY` sort keys aligned with dashboard filter patterns.

---

## 5. Security & Access Control
* **Secrets & TLS:** Store credentials, Kafka SASL/TLS settings, and database URLs in git-ignored `.env` files and local certificates (`security/certs/`). Never commit secrets.
* **Parameterized Queries & Input Validation:** Validate all client submissions and CSV uploads with Pydantic/Pandera. Use bound query parameters (`%(param)s`) in all PostgreSQL and `clickhouse-connect` queries—never string interpolation.
* **Restricted Admin Actions:** Isolate Data Management controls from public Explorer views and never expose raw SQL execution or shell commands in the UI.

---

## 6. Data Governance & Ethics
* **Source & Grain Transparency:** Every KPI and chart must display its source (DataEF official vs. live client submission), reporting period, unit, and last update timestamp.
* **No Causal Claims:** Present regulatory milestones alongside business trends strictly as historical context, never as proof of causal impact.
* **Data Minimization:** Collect only business-level attributes in client submissions—no personal identifiable information (PII).

---

## 7. Development, Testing & Demo Readiness
* **Git Workflow:** Use feature branches (`feat/*`, `fix/*`, `docs/*`) from `main` with peer review before merge.
* **Testing & Load Simulation:**
  * Unit-test Pandera contracts, province/period normalizers, and batch idempotency using offline JSON fixtures in `tests/fixtures/`.
  * Maintain `scripts/simulate_clients.py` to generate realistic bursts of client submissions and explorer events, verifying end-to-end **PostgreSQL WAL → Debezium → Kafka → ClickHouse → Dashboard** latency before final demo.
* **Reproducible Environment:** Manage Python dependencies with `uv` (`pyproject.toml` + `uv.lock`), lint with `ruff`, and orchestrate PostgreSQL 17, Kafka (KRaft), Debezium Connect, and ClickHouse via `docker-compose.yaml`.
