"""Real-time Change Data Capture (CDC) consumer and health monitoring package."""

from __future__ import annotations

from typing import Final

from cerbi.config import settings

CDC_SOURCE_TABLES: Final[tuple[str, ...]] = (
    "client_submission",
    "explorer_event",
)


def get_cdc_topics(topic_prefix: str | None = None) -> list[str]:
    """Return Kafka topic names for all PostgreSQL tables in `cerbi_cdc_pub`."""
    prefix = (topic_prefix if topic_prefix is not None else settings.cdc_topic_prefix).strip()
    return [f"{prefix}.application.{table}" for table in CDC_SOURCE_TABLES]
