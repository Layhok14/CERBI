"""Idempotent SQL migration runner for PostgreSQL and ClickHouse schemas."""

from __future__ import annotations

from pathlib import Path

from clickhouse_connect.driver.client import Client

from cerbi.db.clickhouse import get_clickhouse_client
from cerbi.db.postgres import get_postgres_cursor

REPO_ROOT = Path(__file__).resolve().parents[3]
POSTGRES_SQL_DIR = REPO_ROOT / "sql" / "postgres"
CLICKHOUSE_SQL_DIR = REPO_ROOT / "sql" / "clickhouse"


def list_sql_files(sql_dir: Path) -> list[Path]:
    """Return sorted `*.sql` migration files in `sql_dir`."""
    return sorted(sql_dir.glob("*.sql"))


def split_sql_statements(sql: str) -> list[str]:
    """Strip `--` line comments and split a SQL script into non-empty statements."""
    lines = [line for line in sql.splitlines() if not line.lstrip().startswith("--")]
    return [stmt.strip() for stmt in "\n".join(lines).split(";") if stmt.strip()]


def apply_postgres_migrations(sql_dir: Path = POSTGRES_SQL_DIR) -> list[str]:
    """Execute all `sql/postgres/*.sql` files in order inside a single transaction."""
    files = list_sql_files(sql_dir)
    if not files:
        return []
    with get_postgres_cursor(commit=True) as cur:
        for path in files:
            cur.execute(path.read_text(encoding="utf-8"))
    return [path.name for path in files]


def apply_clickhouse_migrations(
    sql_dir: Path = CLICKHOUSE_SQL_DIR,
    client: Client | None = None,
) -> list[str]:
    """Execute all statements from `sql/clickhouse/*.sql` in order."""
    files = list_sql_files(sql_dir)
    if not files:
        return []
    own_client = client is None
    active_client = client if client is not None else get_clickhouse_client()
    try:
        for path in files:
            for stmt in split_sql_statements(path.read_text(encoding="utf-8")):
                active_client.command(stmt)
    finally:
        if own_client:
            active_client.close()
    return [path.name for path in files]


def apply_all_migrations(
    *,
    postgres_dir: Path = POSTGRES_SQL_DIR,
    clickhouse_dir: Path = CLICKHOUSE_SQL_DIR,
) -> dict[str, list[str]]:
    """Apply all PostgreSQL and ClickHouse SQL migrations using `.env` settings."""
    return {
        "postgres": apply_postgres_migrations(postgres_dir),
        "clickhouse": apply_clickhouse_migrations(clickhouse_dir),
    }


if __name__ == "__main__":
    applied = apply_all_migrations()
    print(f"Applied migrations: {applied}")
