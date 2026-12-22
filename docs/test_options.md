# Test Options

Commands for testing each implemented part of the CERBI pipeline. Keep this file aligned with the repo whenever a module, script, test file, or service is added or changed.

## Quick All-in-One Check

Runs tagged bash blocks directly from this file without stopping on the first failure:

- ```` ```bash verify-offline ```` — runs in both default and `--offline` modes.
- ```` ```bash verify ```` — runs against live Docker services (skipped with `--offline`).
- Plain ```` ```bash ```` — skipped automatically (interactive, blocking, or mutating commands).

Offline only (no setup needed):

```bash
uv run --offline python scripts/verify_all.py --offline
```

Full live check (run Docker + consumer first, then verify in another terminal):

```bash
# Terminal 1: start stack (at project root, init scripts once per fresh volume) and keep consumer running
docker compose up -d
./infra/kafka/create-topic.sh
./infra/debezium/register-connector.sh
uv run --offline python -m cerbi.cdc.consume --batch-size 100 --flush-interval 1.0

# Terminal 2: run all verify-offline + verify blocks
uv run --offline python scripts/verify_all.py
```

## 1. Unit Tests & Lint (Offline)

```bash verify-offline
uv run --offline pytest
uv run --offline ruff check .
```

| Area | Command | Covers |
|------|---------|--------|
| Config & registry | `uv run --offline pytest tests/test_config.py` | `src/cerbi/config.py` env validation, `postgres_dsn`, `DATASET_REGISTRY` |
| DB clients, migrations & seeds | `uv run --offline pytest tests/test_db_and_seeds.py tests/test_migrate.py` | `postgres.py`, `clickhouse.py`, `migrate.py`, `seed.py`, `data/seed/*.csv` |
| SQL & query layer | `uv run --offline pytest tests/test_queries.py` | `sql/queries/ch_*.sql` (`FINAL`), `sql/queries/pg_*.sql` (`%(param)s`), `src/cerbi/db/queries.py` |
| Shared UI components | `uv run --offline pytest tests/test_ui_components.py` | `src/cerbi/ui/components.py` KPI/number helpers, capability-driven dimension filters, chart milestones, DB error banners, nav discovery |
| Regulation Explorer | `uv run --offline pytest tests/test_regulation_explorer.py` | `src/cerbi/ui/pages/3_regulation_explorer.py` (headless `AppTest`) |
| Regulation filters | `uv run --offline pytest tests/test_regulation_filters.py` | `src/cerbi/ui/regulation_filters.py` cascading tag filters; every offered option keeps at least one result |
| Submit Activity page | `uv run --offline pytest tests/test_submit_activity.py` | `src/cerbi/ui/submission.py` Pydantic validation and `src/cerbi/ui/pages/4_submit_activity.py` (headless `AppTest`) |
| Multipage navigation | `uv run --offline pytest tests/test_main_navigation.py` | `main.py` page discovery, `st.navigation` integration, layer boundary checks |
| Client simulator | `uv run --offline pytest tests/test_simulate_clients.py` | `scripts/simulate_clients.py` record generation, Pydantic contracts, CLI flags, `--verify` pass/fail (fake DBs) |
| ETL extractors | `uv run --offline pytest tests/test_etl_extractors.py` | `src/cerbi/etl_pipeline/extractors/` pagination, retries, CSV parsing, raw snapshots |
| ETL validators | `uv run --offline pytest tests/test_etl_validators.py` | `src/cerbi/etl_pipeline/validators/` source contracts, rejected-row metrics |
| ETL transform & load | `uv run --offline pytest tests/test_etl_transform_load.py` | `src/cerbi/etl_pipeline/transformers/`, `src/cerbi/etl_pipeline/loaders/`, output contracts against `sql/clickhouse/*.sql` |
| CDC monitor | `uv run --offline pytest tests/test_cdc_monitor.py` | `src/cerbi/cdc/monitor.py` Debezium status, Kafka lag, idle/dead consumer state, warehouse metrics, offline fallbacks |
| CDC consumer | `uv run --offline pytest tests/test_cdc_consume.py` | `src/cerbi/cdc/consume.py` Debezium envelope parsing, micro-batching, manual commits, graceful shutdown |

ETL tests read the saved DataEF responses in `data/seed/dataef/` and `data/seed/regulations.csv`.

## 2. Local Infrastructure

Requires `.env` copied from `.env.example`.

```bash
docker compose up -d
./infra/kafka/create-topic.sh
./infra/debezium/register-connector.sh
curl -s http://localhost:8083/connectors/cerbi-postgres-connector/status
```

Verify DB connections:

```bash verify
uv run --offline python -c "from cerbi.db.postgres import check_postgres_health; from cerbi.db.clickhouse import check_clickhouse_health; pg, ch = check_postgres_health(), check_clickhouse_health(); print('pg:', pg, 'ch:', ch); assert pg and ch"
```

## 3. Migrations & Seed Loader (Live DBs)

Run after `git pull` when `sql/postgres/` or `sql/clickhouse/` changes. Safe to re-run on existing volumes (reads `.env` automatically; no manual `docker exec` needed).

```bash verify
uv run --offline python -m cerbi.db.migrate
uv run --offline python -m cerbi.db.seed
```

Check ClickHouse dimension row counts (expected: `dim_geography=25`, `dim_sector=29`, `dim_regulation=4`, `dim_period=25`):

```bash
docker exec -it cerbi-clickhouse clickhouse-client --query "SELECT 'dim_geography', count() FROM analytics.dim_geography FINAL UNION ALL SELECT 'dim_sector', count() FROM analytics.dim_sector FINAL UNION ALL SELECT 'dim_regulation', count() FROM analytics.dim_regulation FINAL UNION ALL SELECT 'dim_period', count() FROM analytics.dim_period FINAL"
```

Check PostgreSQL tables and CDC publication (`cerbi_cdc_pub`):

```bash
docker exec -it cerbi-postgres psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "\dt application.*" -c "\dRp+"
```

Expected tables: `client_submission`, `explorer_event`, `pipeline_run`, `saved_filter`, `bookmark`.

Load the saved official datasets (`data/seed/dataef/*.json`, `data/seed/regulations.csv`) into the `fact_*` tables and `dim_regulation`. Run it twice: counts with `FINAL` must not change.

```bash verify
uv run --offline python -m cerbi.etl_pipeline.load_snapshots
```

```bash
docker exec -it cerbi-clickhouse clickhouse-client --query "SELECT 'fact_business_registrations', count() FROM analytics.fact_business_registrations FINAL UNION ALL SELECT 'fact_enterprise_stock', count() FROM analytics.fact_enterprise_stock FINAL UNION ALL SELECT 'fact_sector_enterprises', count() FROM analytics.fact_sector_enterprises FINAL UNION ALL SELECT 'fact_fdi_projects', count() FROM analytics.fact_fdi_projects FINAL"
```

Expected: `fact_business_registrations=3`, `fact_enterprise_stock=25`, `fact_sector_enterprises=7`, `fact_fdi_projects=3`.

## 4. Typed Query Layer (Live DBs)

Read checks:

```bash verify
uv run --offline python -c "
from cerbi.db import queries
print('KPIs:', queries.get_overview_kpis())
print('Regulations:', len(queries.get_regulations()))
print('Search:', queries.get_regulations(keyword='INVEST', regulation_types=['law'])['regulation_id'].tolist())
print('Filters:', queries.get_regulation_filter_options())
print('Pipeline runs:', len(queries.get_pipeline_run_history()))
print('CDC summary:', queries.get_cdc_event_summary())
"
```

Write check (inserts into PostgreSQL and emits Debezium CDC events):

```bash
uv run --offline python -c "
from cerbi.db import queries
print(queries.insert_client_submission(province_code='KH-12', reporting_period='2024', submission_type='activity_report', business_count=3))
print(queries.insert_explorer_event(event_type='filter_query', dataset_key='enterprise_stock', province_code='KH-12', filters={'year': 2024}))
"
```

Confirm event reached Kafka (replace `cerbi` if `CDC_TOPIC_PREFIX` differs):

```bash
docker exec -it cerbi-kafka /opt/kafka/bin/kafka-console-consumer.sh \
  --bootstrap-server localhost:9092 \
  --topic cerbi.application.client_submission \
  --from-beginning --max-messages 1
```

## 5. CDC Pipeline Health Monitor (Live Services)

Inspect PostgreSQL, Debezium connector/tasks, Kafka consumer-group lag, CDC consumer liveness, and ClickHouse `cdc_events` counts as structured JSON:

```bash
uv run --offline python -m cerbi.cdc.monitor
```

Use `--strict` to exit with code `1` when `overall_status` is not `HEALTHY` (requires `cerbi.cdc.consume` from section 6 running, or it reports `group state: DEAD`):

```bash verify
uv run --offline python -m cerbi.cdc.monitor --strict --lag-threshold 100
```

## 6. Kafka CDC Consumer (Live Services)

Run the headless CDC consumer to batch-insert `cerbi.application.*` Kafka events into ClickHouse `analytics.cdc_events`:

```bash
uv run --offline python -m cerbi.cdc.consume --batch-size 100 --flush-interval 1.0
```

Insert rows via section 4, stop the consumer cleanly with `Ctrl+C`, and verify rows landed in ClickHouse:

```bash
uv run --offline python -c "from cerbi.db import queries; print(queries.get_cdc_event_summary()); print(queries.get_cdc_events_feed(limit=5))"
```

## 7. Client Traffic Simulator & End-to-End CDC Check

`scripts/simulate_clients.py` inserts realistic `client_submission` and `explorer_event` rows (provinces, ISIC sections, and periods from `data/seed/`, Pydantic-validated, `source_channel = 'simulator'`) through `src/cerbi/db/queries.py`.

Offline preview (writes nothing):

```bash verify-offline
uv run --offline python scripts/simulate_clients.py --count 5 --dry-run --seed 42
```

Insert into PostgreSQL only (needs `postgres` running):

```bash
uv run --offline python scripts/simulate_clients.py --count 20
```

Full CDC check (needs PostgreSQL, Debezium connector RUNNING, Kafka, ClickHouse, and the CDC consumer `cerbi.cdc.consume` running). Waits until every inserted row appears in `analytics.cdc_events`, matched by row ID in `event_id` or the raw Debezium payload, then prints latency:

```bash
uv run --offline python scripts/simulate_clients.py --count 20 --verify
uv run --offline python scripts/simulate_clients.py --count 50 --interval 0.2 --verify --timeout 120
```

Expected: `PASS: all 20 records reached analytics.cdc_events (0 dropped).` Exit codes: `0` pass, `1` an insert failed, `2` records missing from `cdc_events` after `--timeout`, `130` interrupted. Then check that the CDC monitor (`src/cerbi/cdc/monitor.py`) shows the new event counts and near-zero consumer lag.

Other flags: `--submission-share` (default `0.4`), `--seed` (repeatable traffic), `--poll-interval` (default `1`s). Remove simulated rows afterwards with `DELETE FROM application.client_submission WHERE source_channel = 'simulator';` (explorer events carry `"source": "simulator"` in `filters`).
## 8. Regulation Explorer Page (Live ClickHouse)

Requires seeded `dim_regulation` (section 3).

```bash
uv run --offline streamlit run src/cerbi/ui/pages/3_regulation_explorer.py
```

Check (bento layout, filters update instantly with no loading spinner and cards do not move):

- 4 regulation cards with ODC source links; the summary tiles show **4 of 4**.
- Click **Investment · 1** under Category: 1 card remains, and **Effective period** only offers `2020–2024 · 1`.
- Every tag shows a count and only tags that still have matches are offered, so no combination can return zero results.
- Top-bar search: typing `commerce` lists the two matching laws **even when other tags are selected**; picking one shows that card and clears conflicting tags.
- Sidebar shows the CERBI navigation with **Regulation Explorer** active, **Submit Activity** linked, and pages not built yet greyed out ("Coming soon").
- **Reset** restores all records.

## 9. Client Activity Submission & Multipage App (Live Services)

Requires seeded ClickHouse dimensions (section 3), PostgreSQL running, and for live CDC verification, Debezium + Kafka + `cerbi.cdc.consume` (section 6).

```bash
uv run --offline streamlit run main.py
```

Check:

- Sidebar navigation switches cleanly between **Regulation Explorer** (`/regulation-explorer`) and **Submit Activity** (`/submit-activity`); unbuilt pages stay muted with `Soon`.
- On **Submit Activity**, submitting without selecting a province shows a validation error without writing to PostgreSQL.
- Submitting a valid report inserts into PostgreSQL `application.client_submission` (`source_channel = 'web_ui'`), displays the returned `submission_id`, and updates the **Live CDC Propagation** card to **Delivered to ClickHouse** with latency once `cerbi.cdc.consume` flushes the event to `analytics.cdc_events`.
- The **Recent Live Client Submissions** table lists the new event after clicking **Refresh feed**.

## Not Yet Implemented

Update this file with test commands once these stubs are implemented:

- Remaining Streamlit UI pages (`1_overview.py`, `2_business_explorer.py`, and Admin Data Management under `src/cerbi/ui/pages/`)
