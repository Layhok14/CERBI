# CERBI: Cambodia Economic and Regulation Business Intelligence

CERBI combines official Cambodian business statistics with client-submitted activity reports and a curated regulatory timeline. The public Streamlit app covers national KPIs, provincial and sectoral exploration, approved FDI projects, searchable business laws, and activity submission. Regulatory milestones provide historical context only, never causal claims.

## Architecture

Two paths feed the app: a batch ETL path for official DataEF and ODC datasets, and a real-time CDC path for client writes.

```mermaid
flowchart LR
  subgraph Batch["Path A: official batch ETL"]
    DEFS["DataEF APIs (4)"] --> SNAP["Saved snapshots<br/>data/seed/dataef/"]
    ODC["ODC laws CSV"] --> SNAP
    SNAP --> VALID["Pandera validation<br/>+ transform"]
    VALID --> CH[("ClickHouse analytics<br/>dim_* and fact_*")]
  end

  subgraph Realtime["Path B: client CDC"]
    UI["Streamlit client<br/>src/cerbi/ui/"] --> Q["Typed query layer<br/>src/cerbi/db/queries.py"]
    Q --> PG[("PostgreSQL 17<br/>application.*")]
    PG -->|"pgoutput WAL"| DEB["Debezium Connect"]
    DEB --> K[("Kafka KRaft<br/>cerbi.application.*")]
    K --> CONS["CDC consumer<br/>src/cerbi/cdc/consume.py"]
    CONS --> EV[("ClickHouse analytics<br/>cdc_events")]
  end

  CH --> UI
  EV --> UI
```

All UI reads and writes go through `src/cerbi/db/queries.py` and `sql/queries/`. There is no raw SQL or direct HTTP call inside `src/cerbi/ui/`.

## Prerequisites

- Python 3.12 or newer
- `uv` (https://docs.astral.sh/uv/)
- Docker Engine with the Compose plugin, or Docker Desktop running
- Git

## Quickstart

1. Create `.env` from `.env.example` and set `POSTGRES_PASSWORD` and `CLICKHOUSE_PASSWORD`. If local port `5432` is in use, set `POSTGRES_PORT` to a free port.

   ```bash
   cp .env.example .env        # Linux and macOS
   Copy-Item .env.example .env # Windows PowerShell
   ```

2. Install Python packages.

   ```bash
   uv sync
   ```

3. Start PostgreSQL, ClickHouse, Kafka, and Debezium.

   ```bash
   docker compose up -d
   docker compose ps
   ```

4. Initialize Kafka topics and the Debezium connector once per fresh volume. The connector enters `RUNNING` after `application.client_submission` and `application.explorer_event` exist in PostgreSQL.

   ```bash
   ./infra/kafka/create-topic.sh
   ./infra/debezium/register-connector.sh
   curl -s http://localhost:8083/connectors/cerbi-postgres-connector/status
   ```

5. Load dimensions and saved official datasets. These commands are idempotent.

   ```bash
   uv run --offline python -m cerbi.db.migrate
   uv run --offline python -m cerbi.db.seed
   uv run --offline python -m cerbi.etl_pipeline.load_snapshots
   ```

   Expected row counts: `dim_geography=25`, `dim_sector=29`, `dim_period=25`, `dim_regulation=4`, `fact_business_registrations=3`, `fact_enterprise_stock=25`, `fact_sector_enterprises=7`, `fact_fdi_projects=3`.

6. Start the CDC consumer in a second terminal to land client events in ClickHouse `analytics.cdc_events`.

   ```bash
   uv run --offline python -m cerbi.cdc.consume --batch-size 100 --flush-interval 1.0
   ```

7. Run the client app and open `http://localhost:8501`.

   ```bash
   uv run streamlit run main.py
   ```

   Navigation: **Overview**, **Business Explorer**, **Regulation Explorer**, and **Submit Activity**.

## Exposed Ports

| Service | Port | Configured in `.env` |
|---------|------|----------------------|
| PostgreSQL 17 | `5432` | `POSTGRES_PORT` |
| ClickHouse HTTP | `8123` | `CLICKHOUSE_HTTP_PORT` |
| ClickHouse native | `9000` | `CLICKHOUSE_NATIVE_PORT` |
| Kafka (KRaft, external listener) | `9092` | `KAFKA_BOOTSTRAP_SERVERS` |
| Debezium Connect REST | `8083` | `DEBEZIUM_CONNECT_URL` |
| Streamlit client | `8501` | Streamlit default |

## Tests and Linting

Offline checks (no Docker services required):

```bash
uv run --offline pytest
uv run --offline ruff check .
uv run --offline python scripts/verify_all.py --offline
```

Live checks (run after the quickstart with the CDC consumer active):

```bash
uv run --offline python -m cerbi.cdc.monitor --strict --lag-threshold 100
uv run --offline python scripts/simulate_clients.py --count 20 --verify
uv run --offline python scripts/verify_all.py
```

For Windows commands, expected row counts, and troubleshooting, see [`Database Setup`](./docs/database_setup.md).

## Documents

- [`Scope`](./docs/scope.md)
- [`Architecture`](./docs/architecture.md)
- [`Pipeline`](./docs/pipeline.md)
- [`Rules`](./docs/rules.md)
- [`Design`](./docs/design.md)
- [`Test Options`](./docs/test_options.md)
- [`Database Setup`](./docs/database_setup.md)
- [`Contributing`](./CONTRIBUTING.md)
