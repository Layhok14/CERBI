"""PostgreSQL 17 connection helpers using psycopg3."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import psycopg
from psycopg.rows import dict_row

from cerbi.config import settings


def get_connection_kwargs() -> dict[str, Any]:
    """Build psycopg connection arguments exclusively from `cerbi.config.settings`."""
    return {
        "host": settings.postgres_host,
        "port": settings.postgres_port,
        "dbname": settings.postgres_db,
        "user": settings.postgres_user,
        "password": settings.postgres_password,
        "row_factory": dict_row,
    }


@contextmanager
def get_postgres_connection() -> Iterator[psycopg.Connection[dict[str, Any]]]:
    """Yield an open psycopg3 connection and close it cleanly on exit."""
    conn = psycopg.connect(**get_connection_kwargs())
    try:
        yield conn
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@contextmanager
def get_postgres_cursor(
    *, commit: bool = False
) -> Iterator[psycopg.Cursor[dict[str, Any]]]:
    """Yield a dict-row cursor; optionally commit when the block exits cleanly."""
    with get_postgres_connection() as conn:
        with conn.cursor() as cur:
            yield cur
        if commit:
            conn.commit()


def check_postgres_health() -> bool:
    """Return True if PostgreSQL accepts connections and answers `SELECT 1`."""
    try:
        with get_postgres_cursor() as cur:
            cur.execute("SELECT 1 AS ok")
            row = cur.fetchone()
            return bool(row and row.get("ok") == 1)
    except Exception:
        return False
