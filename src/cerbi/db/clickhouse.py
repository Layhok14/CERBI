"""ClickHouse client factory and health check using clickhouse-connect."""

from __future__ import annotations

import clickhouse_connect
from clickhouse_connect.driver.client import Client

from cerbi.config import settings


def get_clickhouse_client() -> Client:
    """Create a ClickHouse HTTP client configured exclusively from `cerbi.config.settings`."""
    return clickhouse_connect.get_client(
        host=settings.clickhouse_host,
        port=settings.clickhouse_http_port,
        username=settings.clickhouse_user,
        password=settings.clickhouse_password,
        database=settings.clickhouse_db,
    )


def check_clickhouse_health(client: Client | None = None) -> bool:
    """Return True if ClickHouse responds to `ping()`."""
    own_client = client is None
    active_client: Client | None = client
    try:
        if active_client is None:
            active_client = get_clickhouse_client()
        return bool(active_client.ping())
    except Exception:
        return False
    finally:
        if own_client and active_client is not None:
            active_client.close()
