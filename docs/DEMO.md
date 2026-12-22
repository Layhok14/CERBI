# Demo Walkthrough

A 10-minute walkthrough of CERBI covering both the official batch ETL path and the real-time CDC path.

## Before the demo

| Check | Command / Action |
| :--- | :--- |
| Services healthy | `docker compose up -d --wait && docker compose ps` (all 4 `healthy`) |
| Debezium connector running | `curl -s http://localhost:8083/connectors/cerbi-postgres-connector/status` (`RUNNING`) |
| CDC consumer running | Terminal 1: `uv run --offline python -m cerbi.cdc.consume --batch-size 100 --flush-interval 1.0` |
| Official data seeded | `uv run --offline python -m cerbi.db.migrate && uv run --offline python -m cerbi.db.seed && uv run --offline python -m cerbi.etl_pipeline.runner --snapshot` |
| Admin credentials set | `ADMIN_USERNAME` and `ADMIN_PASSWORD_HASH` in `.env` (generate with `uv run --offline python -m cerbi.ui.auth`) |
| Web app open | Terminal 2: `uv run --offline streamlit run main.py` |

## 1. Public Portal (3 minutes)

1. **Overview (`/`):** Show the national snapshot KPIs (stock enterprises, registration flow, approved FDI) and the top-10 provinces bar chart. Point out that registration flow and enterprise stock are kept on separate charts because they have different grains.
2. **Business Explorer (`/business-explorer`):** Filter by year, province, and sector. Show how the provincial stock bar chart, NSSF sector breakdown, FDI chart, and detail table update together.
3. **Regulation Explorer (`/regulation-explorer`):** Filter by topic tag, search by name, and open **View source on ODC**. Emphasize that regulatory milestones provide historical context only, never causal claims.

## 2. Real-Time Client CDC Path (3 minutes)

1. Open **Submit Activity (`/submit-activity`)**.
2. Submit an activity report without selecting a province to show Pydantic validation blocking the write.
3. Select a province, period, activity type, and optional count/notes, then click **Submit Report**.
4. Show the delivery status card flipping to **Delivered to ClickHouse** with latency once the consumer flushes the micro-batch.
5. Optional burst test in Terminal 3:
   ```bash
   uv run --offline python scripts/simulate_clients.py --count 20 --verify
   ```
   Expected: `PASS: all 20 records reached analytics.cdc_events (0 dropped).`

## 3. Admin Batch ETL & Observability (4 minutes)

1. Open **Admin Portal (`/admin`)**. Point out the sign-in gate blocking unauthenticated access.
2. Sign in with your configured `.env` credentials.
3. **Health strip:** Show ClickHouse, Debezium CDC, Kafka lag, and batch sources. Mention how the monitor uses consumer-group lag plus newest `cdc_events.ingested_at` to tell idle from stopped.
4. **CSV upload validation:** Upload a CSV with a negative count to show `Extracted | Validated | Rejected` and row-level errors with no load button.
5. **Run ETL:** Run a saved snapshot pipeline and verify idempotency (re-running does not inflate `FINAL` counts).
6. **Run history:** Inspect `application.pipeline_run` status and click **Download run history (CSV)**.

## Questions to expect

| Question | Answer |
| :--- | :--- |
| Why separate PostgreSQL and ClickHouse? | PostgreSQL handles OLTP writes and logical WAL safely; ClickHouse handles analytical reads independently so dashboard queries never contend with writes. |
| Who owns which tables? | Batch ETL owns `dim_*` and `fact_*`; the CDC consumer appends events to `analytics.cdc_events` only. |
| What prevents duplicate rows? | Deterministic business keys with ClickHouse `ReplacingMergeTree` and `FINAL` on reads; the CDC consumer commits Kafka offsets only after ClickHouse accepts the insert. |
| Why are there saved DataEF snapshots? | DataEF blocks scripted requests (HTTP 403). Browser-saved JSON snapshots in `data/seed/dataef/` keep runs reproducible offline. |
| Is it production-ready? | It is a course baseline. See **Production Gaps** in `README.md` for what would be added before production deployment (TLS, encryption at rest, RBAC, HA replication, automated backups). |
