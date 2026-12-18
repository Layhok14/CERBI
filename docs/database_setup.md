# Database Setup

Brings PostgreSQL and ClickHouse to the same state on every machine. All data comes from files in this repo, so no DataEF access is needed.

Commands are the same on Linux and Windows unless a step shows both. On Windows, use **PowerShell** and **Docker Desktop**.

## Requirements

| Tool | Linux | Windows |
|------|-------|---------|
| Docker | Docker Engine with the Compose plugin | Docker Desktop (running) |
| uv | `curl -LsSf https://astral.sh/uv/install.sh \| sh` | `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 \| iex"` |
| git | Package manager | Git for Windows |

## 1. Create `.env`

Linux:

```bash
cp .env.example .env
```

Windows (PowerShell):

```powershell
Copy-Item .env.example .env
```

Set `POSTGRES_PASSWORD` and `CLICKHOUSE_PASSWORD` in `.env`. If port `5432` is already in use, set `POSTGRES_PORT` to a free port (for example `5436`).

Check whether a port is in use:

| Linux | Windows |
|-------|---------|
| `ss -ltn \| grep 5432` | `netstat -ano \| findstr :5432` |

## 2. Start the databases

```bash
docker compose up -d postgres clickhouse
docker compose ps
```

Wait until both containers show `healthy`. Tables are created on the first start from `sql/postgres/` and `sql/clickhouse/`. Kafka and Debezium are only needed for the CDC path (see the README quick start).

## 3. Install Python packages

```bash
uv sync
```

## 4. Load the data

```bash
uv run python -m cerbi.db.seed
uv run python -m cerbi.etl_pipeline.load_snapshots
```

`cerbi.db.seed` loads the `dim_*` tables from `data/seed/`. `load_snapshots` loads the 4 DataEF datasets and the regulations CSV, then prints the row counts. Every machine must show:

```text
analytics.dim_geography                    25
analytics.dim_sector                       29
analytics.dim_period                       25
analytics.dim_regulation                   4
analytics.fact_business_registrations      3
analytics.fact_enterprise_stock            25
analytics.fact_sector_enterprises          7
analytics.fact_fdi_projects                3
```

Both commands are safe to repeat: re-running never creates duplicates.

## Updating After `git pull`

Repeat step 4.

If you seeded before 18 December 2026, `dim_sector` still holds 6 old NSSF rows and shows 35 instead of 29. Remove them (replace `YOUR_PASSWORD` with `CLICKHOUSE_PASSWORD` from `.env`; works in bash and PowerShell):

```bash
docker exec cerbi-clickhouse clickhouse-client --user cerbi_analytics --password YOUR_PASSWORD --query "ALTER TABLE analytics.dim_sector DELETE WHERE sector_code IN ('NSSF-AGR','NSSF-MFG','NSSF-CON','NSSF-TRD','NSSF-TOU','NSSF-FIN') SETTINGS mutations_sync = 2"
```

## Start From Scratch

This **deletes all local CERBI data**, including client submissions in PostgreSQL:

```bash
docker compose down -v
```

Then repeat steps 2–4.

## Data Files

| File | Source |
|------|--------|
| `data/seed/dim_geography.csv`, `dim_sector.csv` | Reference lookups |
| `data/seed/regulations.csv` | Curated ODC laws |
| `data/seed/dataef/<dataset>.json` | DataEF API responses saved from a browser on 18 December 2026 |

DataEF blocks scripted requests (HTTP 403). To refresh a dataset, open its URL from `docs/pipeline.md` in a browser, save the JSON under the same file name, and repeat step 4.

## Troubleshooting

| Message | Fix |
|---------|-----|
| `POSTGRES_PASSWORD is required in .env` | `.env` is missing; do step 1 |
| `port is already allocated` | Change the port in `.env`, then `docker compose up -d postgres clickhouse` |
| `Dimension tables are empty` | Run `uv run python -m cerbi.db.seed` first |
| `FAILED <dataset>: ...` | The message lists the bad columns or rows; nothing was loaded for that dataset |
