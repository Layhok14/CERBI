# Test Options

Commands for testing each implemented part of the CERBI pipeline. Keep this file aligned with the repo whenever a module, script, test file, or service is added or changed.

## 1. Unit Tests & Lint (Offline)

No Docker services required. Runs mocked unit tests and lint checks.

```bash
uv run --offline pytest
uv run --offline ruff check .
```

Target a single area:

| Area | Command | Covers |
|------|---------|--------|
| Config & registry | `uv run --offline pytest tests/test_config.py` | `src/cerbi/config.py` env validation, `postgres_dsn`, `DATASET_REGISTRY` |
| DB clients & seeds | `uv run --offline pytest tests/test_db_and_seeds.py` | `src/cerbi/db/postgres.py`, `src/cerbi/db/clickhouse.py`, `src/cerbi/db/seed.py`, `data/seed/*.csv` |
| SQL & query layer | `uv run --offline pytest tests/test_queries.py` | `sql/queries/ch_*.sql` (`FINAL`), `sql/queries/pg_*.sql` (`%(param)s`), `src/cerbi/db/queries.py` |
| ETL extractors | `uv run --offline pytest tests/test_etl_extractors.py` | `src/cerbi/etl_pipeline/extractors/` pagination, retries, CSV parsing, raw snapshots |
| ETL validators | `uv run --offline pytest tests/test_etl_validators.py` | `src/cerbi/etl_pipeline/validators/` source contracts, rejected-row metrics |
| ETL transform & load | `uv run --offline pytest tests/test_etl_transform_load.py` | `src/cerbi/etl_pipeline/transformers/`, `src/cerbi/etl_pipeline/loaders/`, output contracts against `sql/clickhouse/*.sql` |
| CDC consumer | `uv run --offline pytest tests/test_cdc_consume.py` | `src/cerbi/cdc/consume.py` Debezium envelope parsing, micro-batching, manual commits, graceful shutdown |

ETL tests read the saved DataEF responses in `data/seed/dataef/` and `data/seed/regulations.csv`.

## 2. Docker Infrastructure

Requires `.env` copied from `.env.example` with `POSTGRES_PASSWORD` and `CLICKHOUSE_PASSWORD` set.

```bash
docker compose up -d
docker compose ps
```

Verify Kafka topics and Debezium connector:

```bash
./infra/kafka/create-topic.sh
./infra/debezium/register-connector.sh
curl -s http://localhost:8083/connectors/cerbi-postgres-connector/status
```

Verify DB client health checks:

```bash
uv run --offline python -c "from cerbi.db.postgres import check_postgres_health; from cerbi.db.clickhouse import check_clickhouse_health; print('pg:', check_postgres_health(), 'ch:', check_clickhouse_health())"
```

## 3. Schemas & Seed Loader (Live DBs)

Load ClickHouse dimensions from `data/seed/` (run twice to verify idempotent `ReplacingMergeTree` behavior with `FINAL`):

```bash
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

Expected tables: `client_submission`, `explorer_event`, `pipeline_run`, `saved_filter`, `bookmark`. `sql/postgres/003_user_workspace.sql` only runs on a fresh volume; on an existing one, apply it manually:

```bash
docker exec -i cerbi-postgres psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" < sql/postgres/003_user_workspace.sql
```

Load the saved official datasets (`data/seed/dataef/*.json`, `data/seed/regulations.csv`) into the `fact_*` tables and `dim_regulation`. Run it twice: counts with `FINAL` must not change.

```bash
uv run --offline python -m cerbi.etl_pipeline.load_snapshots
docker exec -it cerbi-clickhouse clickhouse-client --query "SELECT 'fact_business_registrations', count() FROM analytics.fact_business_registrations FINAL UNION ALL SELECT 'fact_enterprise_stock', count() FROM analytics.fact_enterprise_stock FINAL UNION ALL SELECT 'fact_sector_enterprises', count() FROM analytics.fact_sector_enterprises FINAL UNION ALL SELECT 'fact_fdi_projects', count() FROM analytics.fact_fdi_projects FINAL"
```

Expected: `fact_business_registrations=3`, `fact_enterprise_stock=25`, `fact_sector_enterprises=7`, `fact_fdi_projects=3`.

## 4. Typed Query Layer (Live DBs)

Read checks via `src/cerbi/db/queries.py`:

```bash
uv run --offline python -c "
from cerbi.db import queries
print('KPIs:', queries.get_overview_kpis())
print('Regulations:\n', queries.get_regulations())
print('Pipeline history:\n', queries.get_pipeline_run_history())
print('CDC summary:\n', queries.get_cdc_event_summary())
"
```

Write checks (inserts real rows into PostgreSQL and emits Debezium CDC events):

```bash
uv run --offline python -c "
from cerbi.db import queries
print(queries.insert_client_submission(province_code='KH-12', reporting_period='2024', submission_type='activity_report', business_count=3))
print(queries.insert_explorer_event(event_type='filter_query', dataset_key='enterprise_stock', province_code='KH-12', filters={'year': 2024}))
"
```

## 5. Debezium → Kafka CDC Stream

After inserting a row via section 4, confirm the event is published to Kafka (replace `cerbi` if `CDC_TOPIC_PREFIX` differs):

```bash
docker exec -it cerbi-kafka /opt/kafka/bin/kafka-console-consumer.sh \
  --bootstrap-server localhost:9092 \
  --topic cerbi.application.client_submission \
  --from-beginning --max-messages 1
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

## Not Yet Implemented

Update this file with test commands once these stubs are implemented:

- Batch ETL runner (`src/cerbi/etl_pipeline/runner.py`)
- CDC monitor (`src/cerbi/cdc/monitor.py`)
- Client simulator (`scripts/simulate_clients.py`)
- Streamlit UI (`src/cerbi/ui/components.py`, `src/cerbi/ui/pages/`)
