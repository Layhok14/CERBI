## Summary
<!-- Briefly describe what this PR changes and why. -->

Closes #

## Layer Affected
- [ ] Infrastructure / Docker (`infra/`, `docker-compose.yaml`)
- [ ] Database DDL / Queries (`sql/`, `src/cerbi/db/`)
- [ ] Batch ETL Pipeline (`src/cerbi/etl_pipeline/`)
- [ ] Real-Time CDC (`src/cerbi/cdc/`)
- [ ] Client / Admin UI (`src/cerbi/ui/`)
- [ ] Documentation / Tests (`docs/`, `tests/`)

## Verification & Testing
<!-- Describe how you tested these changes locally. -->
- [ ] `uv run ruff check .` passes with zero errors
- [ ] `uv run pytest` passes locally
- [ ] Verified against local Docker stack (`postgres`, `clickhouse`, `kafka`, `debezium`) if applicable

## Checklist
- [ ] Follows boundaries in `docs/architecture.md` and `docs/rules.md` (no raw SQL/HTTP in UI)
- [ ] No `.env` secrets or `data/raw/` runtime files staged
- [ ] Updated documentation if config or schema changed
