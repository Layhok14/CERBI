# Cambodia Economic and Regulation Business Intelligence (CERBI)

A dual-path data engineering platform unifying official Cambodian economic statistics (DataEF), curated business laws (Open Development Cambodia), and live client-submitted activity reports into a single analytical warehouse.

## Architecture

```text
Path A: Official Batch ETL
DataEF JSON / ODC CSV -> data/raw/ -> Pandera -> ClickHouse (dim_*, fact_*)
                                                        |
Path B: Real-Time Client CDC                            |
Client UI -> PostgreSQL 17 (WAL) -> Debezium -> Kafka -> Python consumer -> ClickHouse (cdc_events)
                                                                                 |
Streamlit Multipage App (Public Explorer + Auth-Gated Admin Portal) <------------+
```

- **Ownership rule:** Batch ETL owns `dim_*` and `fact_*`; CDC lands row-level events in `analytics.cdc_events` only.
- **Layer rule:** UI pages call `src/cerbi/db/queries.py` and never embed raw SQL or import database/Kafka clients directly.

## Services

| Service | Container | Address / Port | Notes |
| :--- | :--- | :--- | :--- |
| Streamlit App | local (`uv`) | `http://localhost:8501` | Run via `streamlit run main.py` |
| PostgreSQL 17 | `cerbi-postgres` | `localhost:${POSTGRES_PORT}` | OLTP + logical WAL (`wal_level = logical`) |
| ClickHouse 24.8 | `cerbi-clickhouse` | `http://localhost:${CLICKHOUSE_HTTP_PORT}` | Native port `${CLICKHOUSE_NATIVE_PORT}` |
| Apache Kafka 3.9 | `cerbi-kafka` | `localhost:9092` | KRaft mode (no ZooKeeper) |
| Debezium Connect 3.0 | `cerbi-debezium` | `http://localhost:8083` | `pgoutput` connector for `cerbi_cdc_pub` |

## Quick Start

```bash
cp .env.example .env                    # set local passwords (do not commit .env)
uv run --offline python -m cerbi.ui.auth # generate ADMIN_PASSWORD_HASH and add to .env
uv sync                                 # installs cerbi in editable mode

docker compose up -d --wait             # starts postgres, clickhouse, kafka, debezium
./infra/kafka/create-topic.sh
./infra/debezium/register-connector.sh

uv run --offline python -m cerbi.db.migrate
uv run --offline python -m cerbi.db.seed
uv run --offline python -m cerbi.etl_pipeline.runner --snapshot
```

Start the CDC consumer and web app in two terminals:

```bash
# Terminal 1: CDC consumer
uv run --offline python -m cerbi.cdc.consume --batch-size 100 --flush-interval 1.0

# Terminal 2: Streamlit multipage app
uv run --offline streamlit run main.py
```

If port `5432` is already in use locally, override `POSTGRES_PORT` in `.env` before running `docker compose up -d --wait`.

## Quick Reference

| Task | Command |
| :--- | :--- |
| Offline tests + lint | `uv run --offline python scripts/verify_all.py --offline` |
| Full live verification | `uv run --offline python scripts/verify_all.py` |
| CDC health snapshot | `uv run --offline python -m cerbi.cdc.monitor` |
| End-to-end CDC test | `uv run --offline python scripts/simulate_clients.py --count 20 --verify` |
| Generate admin password hash | `uv run --offline python -m cerbi.ui.auth` |
| Stop containers (keep data) | `docker compose down` |

Windows commands and expected row counts: [`docs/database_setup.md`](./docs/database_setup.md).

## Production Gaps

CERBI is scoped as a reproducible course platform. Before production deployment, add:

- TLS in transit across PostgreSQL, ClickHouse, Kafka, and the Streamlit reverse proxy.
- Encryption at rest for database volumes and backups.
- Database-backed RBAC, password policy/lockout, and session expiry for the Admin Portal.
- Multi-node replication and automated offsite backups for PostgreSQL and Kafka.
- External secret management (vault/KMS) instead of local `.env` files.

## Documents

- [`Demo Walkthrough`](./docs/DEMO.md)
- [`Scope`](./docs/scope.md)
- [`Architecture`](./docs/architecture.md)
- [`Pipeline`](./docs/pipeline.md)
- [`Rules`](./docs/rules.md)
- [`Design`](./docs/design.md)
- [`Test Options`](./docs/test_options.md)
- [`Database Setup`](./docs/database_setup.md)
- [`Contributing`](./CONTRIBUTING.md)
