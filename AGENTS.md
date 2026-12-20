# AGENTS.md

Project: **CERBI** (Cambodia Economic and Regulation Business Intelligence).

## Repo Pointers

Read the relevant doc before changing code or specs in that area:
- `docs/architecture.md` — directory layout and module placement.
- `docs/pipeline.md` — official data sources, DataEF IDs, ClickHouse tables, and dual-path flow.
- `docs/rules.md` — layer boundaries, ETL/CDC contracts, DB standards, and security rules.
- `docs/design.md` — visual tokens, layout, UI anti-slop rules, and no-em-dash copy rules.
- `docs/scope.md` — project scope and boundaries.
- `docs/test_options.md` — test commands for each implemented part of the pipeline.
- `CONTRIBUTING.md` — branch prefixes (`feat/`, `infra/`, `fix/`, `docs/`), Conventional Commits, and PR checks.

## Documentation Rules

### 1. Preserve Human Authorship
- Treat existing docs as human-owned: make **surgical edits** only to the specific lines affected by your task.
- Match the file's existing voice, heading hierarchy, formatting, and terminology.
- When a doc needs a larger restructure, propose the change first and wait for confirmation rather than rewriting the file.

### 2. Doc-to-Code Alignment
- Before finishing any code change that affects paths, env vars, ports, dependencies, table names, endpoints, dataset IDs, or CLI commands, check the matching doc line for drift.
- Whenever you add, change, or remove a pipeline component, infra service, script, or test file, update `docs/test_options.md` in the same change (move finished stubs out of "Not Yet Implemented" and tag safe, non-blocking commands with `bash verify-offline` or `bash verify` so `scripts/verify_all.py` picks them up).
- Verify every claim in a doc against the actual repo (`pyproject.toml`, `.env.example`, `docker-compose.yaml`, `src/cerbi/`). Treat the code and config files as the source of truth when they conflict with prose.
- Report out-of-scope drift you notice in other docs as a brief note instead of silently rewriting them.

### 3. Write Concise, Human-Readable Docs
- Lead with the fact, rule, or command; keep sentences short and direct.
- Prefer concrete names (`src/cerbi/config.py`, `POSTGRES_PORT`) and tables/bullets over long prose paragraphs.
- Keep one meaning in one authoritative file and link to it instead of duplicating it.

### 4. Slop Check
Before finalizing any doc edit or new markdown file, scan and remove:
- Filler intros/outros ("In this document, we will explore...", "Let's dive in", generic summaries of what was just said).
- Hype or marketing language ("seamless", "robust", "powerful", "cutting-edge", "enterprise-grade").
- Redundant restatements of directory trees, config keys, or obvious defaults already legible in code.
- Invented facts, unverified URLs, or speculative future features outside `docs/scope.md`.

## Verification Checklist
- Docs: every modified path, variable, command, and table name checked against the repo; `docs/test_options.md` updated if pipeline/test options changed; human phrasing preserved; slop removed.
- Code: `uv run --offline python scripts/verify_all.py --offline` (runs `verify-offline` blocks in `docs/test_options.md`, including `pytest` and `ruff check .`) passes when Python files change.
