# Contributing to CERBI

Thank you for contributing to the **Cambodia Business Activity Explorer (CERBI)**. Please follow these conventions so our 4-person team maintains a clean history and reproducible environment.

## 1. Local Environment Setup
1. Copy `.env.example` to `.env` and fill in local credentials:
   ```bash
   cp .env.example .env
   ```
2. Install dependencies via `uv`:
   ```bash
   uv sync
   ```
3. Start the local data services (`PostgreSQL 17`, `ClickHouse`, `Kafka`, `Debezium`):
   ```bash
   docker compose up -d
   ```

## 2. Branching & Commit Conventions
* Always branch off `main` using a descriptive prefix:
  * `feat/<short-topic>` (e.g., `feat/etl-dataef-extractor`)
  * `infra/<short-topic>` (e.g., `infra/docker-compose-cdc`)
  * `fix/<short-topic>` (e.g., `fix/clickhouse-upsert-dedup`)
  * `docs/<short-topic>` (e.g., `docs/update-pipeline-specs`)
* Write **Conventional Commits** matching our issue tags:
  * `feat(etl): implement DataEF paginated extractor`
  * `feat(cdc): add Kafka consumer offset commit handling`
  * `feat(client): implement province filter on overview dashboard`
  * `feat(admin): add CSV upload validation preview`
  * `infra(db): add logical WAL settings to postgres.conf`

## 3. Code Quality & Architecture Rules
Before opening a Pull Request, ensure:
* **Architectural Boundaries (`docs/rules.md`):** No raw SQL strings or HTTP API calls inside `src/cerbi/ui/`. All database access goes through `src/cerbi/db/queries.py` and `sql/queries/`.
* **Linting & Formatting:** Run `uv run ruff check .` and `uv run ruff format --check .`.
* **Tests:** Run `uv run pytest` and ensure all unit tests pass against `tests/fixtures/`.
* **Secrets & Raw Data:** Never commit `.env` or files inside `data/raw/`.

## 4. Pull Request Workflow
1. Link the corresponding GitHub Issue in your PR description (`Closes #<issue-number>`).
2. Keep PRs focused on a single sub-issue so reviews stay fast.
3. Require at least **1 teammate approval** before merging into `main`.

See [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) for team collaboration standards.
