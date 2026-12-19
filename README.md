# Regulator effect on the business growth in Cambodia
## Description
- CERBI is a shortform of Cambodia Economic and Regulation Business Intelligence (CERBI).
- A simple dashboard website that show analytics of how regulation affects the business growth in Cambodia in selected areas, and between specified time range.
- Scope:  explore business activity by available province and
time period, compare selected indicators, and inspect regulatory events
as historical context.
- Overall, we have to build one website for dashboard and an admin side.

## Quick start
```bash
cp .env.example .env        # set local POSTGRES_PASSWORD and CLICKHOUSE_PASSWORD
uv sync                     # installs cerbi in editable mode
docker compose up -d        # starts postgres, clickhouse, kafka, debezium
./infra/kafka/create-topic.sh
./infra/debezium/register-connector.sh
uv run --offline python -m cerbi.db.seed  # loads dim_* tables from data/seed/
uv run --offline python -m cerbi.etl_pipeline.load_snapshots  # loads official datasets into fact_* tables
```

Run checks:
```bash
uv run --offline pytest
uv run --offline ruff check .
```

Windows commands and expected row counts: [`Database Setup`](./docs/database_setup.md).

If port `5432` is already in use locally, override `POSTGRES_PORT` in `.env` before running `docker compose up -d`.

Note: `cerbi-postgres-connector` requires `application.client_submission` and `application.explorer_event` to exist in PostgreSQL before its replication task enters `RUNNING`.

## Documents
- [`Scope`](./docs/scope.md)
- [`Architecture`](./docs/architecture.md)
- [`Pipeline`](./docs/pipeline.md)
- [`Rules`](./docs/rules.md)
- [`Design`](./docs/design.md)
- [`Test Options`](./docs/test_options.md)
- [`Database Setup`](./docs/database_setup.md)
- [`Contributing`](./CONTRIBUTING.md)

