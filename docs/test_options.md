# Test Options

Commands for testing each implemented part of the CERBI pipeline. Keep this file aligned with the repo whenever a module, script, test file, or service is added or changed.

## 1. Unit Tests & Lint (Offline)

```bash
uv run --offline pytest
uv run --offline ruff check .
```

| Area | Command | Covers |
|------|---------|--------|
| Config & registry | `uv run --offline pytest tests/test_config.py` | `src/cerbi/config.py` |
| DB clients, migrations & seeds | `uv run --offline pytest tests/test_db_and_seeds.py tests/test_migrate.py` | `postgres.py`, `clickhouse.py`, `migrate.py`, `seed.py`, `data/seed/*.csv` |
| SQL & query layer | `uv run --offline pytest tests/test_queries.py` | `sql/queries/*.sql`, `src/cerbi/db/queries.py` |
| Regulation Explorer | `uv run --offline pytest tests/test_regulation_explorer.py` | `src/cerbi/ui/pages/3_regulation_explorer.py` |

## 2. Local Infrastructure

Requires `.env` copied from `.env.example`.

```bash
docker compose up -d
./infra/kafka/create-topic.sh
./infra/debezium/register-connector.sh
curl -s http://localhost:8083/connectors/cerbi-postgres-connector/status
```

Verify DB connections:

```bash
uv run --offline python -c "from cerbi.db.postgres import check_postgres_health; from cerbi.db.clickhouse import check_clickhouse_health; print('pg:', check_postgres_health(), 'ch:', check_clickhouse_health())"
```

## 3. Migrations & Seed Loader (Live DBs)

Run after `git pull` when `sql/postgres/` or `sql/clickhouse/` changes. Safe to re-run on existing volumes (reads `.env` automatically; no manual `docker exec` needed).

```bash
uv run --offline python -m cerbi.db.migrate
uv run --offline python -m cerbi.db.seed
```

Expected dimension counts: `dim_geography=25`, `dim_sector=26`, `dim_regulation=4`, `dim_period=25`.

## 4. Typed Query Layer & CDC (Live DBs)

Read checks:

```bash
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

## 5. Regulation Explorer Page (Live ClickHouse)

Requires seeded `dim_regulation` (section 3).

```bash
uv run --offline streamlit run src/cerbi/ui/pages/3_regulation_explorer.py
```

Check: 4 detail cards with ODC source links; keyword `INVEST` returns only Law on Investment; unmatched keyword shows empty state and **Reset Filters** restores all records.

## Not Yet Implemented

Update this file with test commands once these stubs are implemented:

- Batch ETL runner (`src/cerbi/etl_pipeline/runner.py`)
- CDC consumer & monitor (`src/cerbi/cdc/consume.py`, `src/cerbi/cdc/monitor.py`)
- Client simulator (`scripts/simulate_clients.py`)
- Streamlit UI pages other than Regulation Explorer (`src/cerbi/ui/pages/`) and the multipage entry point
