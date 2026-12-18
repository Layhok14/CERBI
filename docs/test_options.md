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
| Regulation Explorer | `uv run --offline pytest tests/test_regulation_explorer.py` | `src/cerbi/ui/pages/3_regulation_explorer.py` (headless `AppTest`, mocked queries), no raw SQL or forbidden imports in `src/cerbi/ui/` |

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

Check ClickHouse dimension row counts (expected: `dim_geography=25`, `dim_sector=26`, `dim_regulation=4`, `dim_period=25`):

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

`sql/clickhouse/003_regulation_metadata.sql` (adds `regulation_type`, `document_ref`, `issuing_body`, `implementing_body`, `compliance_highlights` to `dim_regulation`) also only runs on a fresh volume. On an existing one, apply it, then re-run the seed loader:

```bash
docker exec -i cerbi-clickhouse clickhouse-client --user "$CLICKHOUSE_USER" --password "$CLICKHOUSE_PASSWORD" --multiquery < sql/clickhouse/003_regulation_metadata.sql
uv run --offline python -m cerbi.db.seed
```

## 4. Typed Query Layer (Live DBs)

Read checks via `src/cerbi/db/queries.py`:

```bash
uv run --offline python -c "
from cerbi.db import queries
print('KPIs:', queries.get_overview_kpis())
print('Regulations:\n', queries.get_regulations())
print('Regulation search:\n', queries.get_regulations(keyword='INVEST', regulation_types=['law']))
print('Regulation filters:', queries.get_regulation_filter_options())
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

## 6. Regulation Explorer Page (Live ClickHouse)

Requires the seeded `dim_regulation` from section 3. Run from the repo root so `.streamlit/config.toml` applies:

```bash
uv run --offline streamlit run src/cerbi/ui/pages/3_regulation_explorer.py
```

Check: 4 detail cards with dates, document refs, compliance highlights, and an ODC source button each; keyword `INVEST` (any case) returns only the Law on Investment; an unmatched keyword shows the empty state and **Reset Filters** restores all records.

## Not Yet Implemented

Update this file with test commands once these stubs are implemented:

- Batch ETL runner (`src/cerbi/etl_pipeline/runner.py`)
- CDC consumer & monitor (`src/cerbi/cdc/consume.py`, `src/cerbi/cdc/monitor.py`)
- Client simulator (`scripts/simulate_clients.py`)
- Streamlit UI pages other than Regulation Explorer (`src/cerbi/ui/pages/`) and the multipage entry point
