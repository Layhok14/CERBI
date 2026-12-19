"""Unit tests for the idempotent PostgreSQL and ClickHouse migration runner."""

from __future__ import annotations

import importlib
import sys
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from test_config import REQUIRED_ENV_VARS

SQL_ROOT = Path(__file__).resolve().parent.parent / "sql"


def _load_migrate(monkeypatch: pytest.MonkeyPatch):
    for key, value in REQUIRED_ENV_VARS.items():
        monkeypatch.setenv(key, value)
    if "cerbi.config" in sys.modules:
        importlib.reload(sys.modules["cerbi.config"])
    else:
        importlib.import_module("cerbi.config")
    if "cerbi.db.migrate" in sys.modules:
        return importlib.reload(sys.modules["cerbi.db.migrate"])
    return importlib.import_module("cerbi.db.migrate")


def test_list_sql_files_returns_sorted_repo_migrations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migrate = _load_migrate(monkeypatch)
    pg_files = [p.name for p in migrate.list_sql_files(SQL_ROOT / "postgres")]
    ch_files = [p.name for p in migrate.list_sql_files(SQL_ROOT / "clickhouse")]

    assert pg_files == sorted(pg_files)
    assert ch_files == sorted(ch_files)
    assert "001_init_oltp.sql" in pg_files
    assert "003_user_workspace.sql" in pg_files
    assert "001_dimensions.sql" in ch_files
    assert "003_regulation_metadata.sql" in ch_files


def test_split_sql_statements_strips_comments_and_blanks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migrate = _load_migrate(monkeypatch)
    sql = """
    -- header comment
    CREATE DATABASE IF NOT EXISTS analytics;
      -- inline comment line
    ALTER TABLE analytics.dim_regulation ADD COLUMN IF NOT EXISTS x String;
    ;
    """
    assert migrate.split_sql_statements(sql) == [
        "CREATE DATABASE IF NOT EXISTS analytics",
        "ALTER TABLE analytics.dim_regulation ADD COLUMN IF NOT EXISTS x String",
    ]


def test_real_clickhouse_sql_splits_cleanly(monkeypatch: pytest.MonkeyPatch) -> None:
    migrate = _load_migrate(monkeypatch)
    for path in migrate.list_sql_files(SQL_ROOT / "clickhouse"):
        stmts = migrate.split_sql_statements(path.read_text(encoding="utf-8"))
        assert stmts, f"{path.name} produced no statements"
        assert all(not s.startswith("--") for s in stmts)


def test_apply_postgres_migrations_runs_in_order(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    migrate = _load_migrate(monkeypatch)
    (tmp_path / "002_second.sql").write_text("SELECT 2;", encoding="utf-8")
    (tmp_path / "001_first.sql").write_text("SELECT 1;", encoding="utf-8")

    fake_cur = MagicMock()

    @contextmanager
    def fake_cursor(*, commit: bool = False):
        assert commit is True
        yield fake_cur

    monkeypatch.setattr(migrate, "get_postgres_cursor", fake_cursor)

    applied = migrate.apply_postgres_migrations(tmp_path)
    assert applied == ["001_first.sql", "002_second.sql"]
    assert [call.args[0] for call in fake_cur.execute.call_args_list] == [
        "SELECT 1;",
        "SELECT 2;",
    ]


def test_apply_clickhouse_migrations_runs_statements_and_closes_owned_client(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    migrate = _load_migrate(monkeypatch)
    (tmp_path / "001_test.sql").write_text(
        "-- comment\nCREATE TABLE a (x UInt8);\nALTER TABLE a ADD COLUMN y UInt8;\n",
        encoding="utf-8",
    )

    fake_client = MagicMock()
    monkeypatch.setattr(migrate, "get_clickhouse_client", lambda: fake_client)

    applied = migrate.apply_clickhouse_migrations(tmp_path)
    assert applied == ["001_test.sql"]
    assert [call.args[0] for call in fake_client.command.call_args_list] == [
        "CREATE TABLE a (x UInt8)",
        "ALTER TABLE a ADD COLUMN y UInt8",
    ]
    fake_client.close.assert_called_once()


def test_apply_clickhouse_migrations_keeps_injected_client_open(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    migrate = _load_migrate(monkeypatch)
    (tmp_path / "001_test.sql").write_text("SELECT 1;", encoding="utf-8")

    fake_client = MagicMock()
    applied = migrate.apply_clickhouse_migrations(tmp_path, client=fake_client)
    assert applied == ["001_test.sql"]
    fake_client.close.assert_not_called()


def test_apply_all_migrations_returns_both_targets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migrate = _load_migrate(monkeypatch)
    monkeypatch.setattr(migrate, "apply_postgres_migrations", lambda _dir: ["001.sql"])
    monkeypatch.setattr(migrate, "apply_clickhouse_migrations", lambda _dir: ["002.sql"])

    assert migrate.apply_all_migrations() == {
        "postgres": ["001.sql"],
        "clickhouse": ["002.sql"],
    }
