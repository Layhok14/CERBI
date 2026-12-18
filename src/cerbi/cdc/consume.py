"""Kafka CDC consumer batch-inserting Debezium WAL events into ClickHouse."""

from __future__ import annotations

import argparse
import json
import logging
import signal
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final

from clickhouse_connect.driver.client import Client

from cerbi.cdc import get_cdc_topics
from cerbi.config import settings
from cerbi.db.clickhouse import get_clickhouse_client

logger = logging.getLogger(__name__)

# Standard librdkafka RD_KAFKA_RESP_ERR__PARTITION_EOF error code (-191).
PARTITION_EOF_CODE: Final[int] = -191

CDC_EVENTS_TABLE: Final[str] = "analytics.cdc_events"
CDC_EVENT_COLUMNS: Final[list[str]] = [
    "event_id",
    "op",
    "table_name",
    "province_code",
    "event_ts",
    "kafka_topic",
    "kafka_partition",
    "kafka_offset",
    "payload",
    "ingested_at",
]
VALID_DEBEZIUM_OPS: Final[frozenset[str]] = frozenset({"c", "u", "d", "r"})


@dataclass(frozen=True)
class CDCEventRecord:
    """Normalized Debezium CDC event row ready for ClickHouse insertion."""

    event_id: str
    op: str
    table_name: str
    province_code: str
    event_ts: datetime
    kafka_topic: str
    kafka_partition: int
    kafka_offset: int
    payload: str
    ingested_at: datetime

    def to_row(self) -> list[Any]:
        """Return values ordered to match `CDC_EVENT_COLUMNS`."""
        return [
            self.event_id,
            self.op,
            self.table_name,
            self.province_code,
            self.event_ts,
            self.kafka_topic,
            self.kafka_partition,
            self.kafka_offset,
            self.payload,
            self.ingested_at,
        ]


def _extract_event_ts(envelope: dict[str, Any], fallback: datetime) -> datetime:
    """Convert Debezium `ts_ms` (or `source.ts_ms`) epoch milliseconds to UTC datetime."""
    raw_ts_ms = envelope.get("ts_ms")
    if raw_ts_ms is None and isinstance(envelope.get("source"), dict):
        raw_ts_ms = envelope["source"].get("ts_ms")
    if isinstance(raw_ts_ms, (int, float)) and not isinstance(raw_ts_ms, bool):
        return datetime.fromtimestamp(float(raw_ts_ms) / 1000.0, tz=UTC)
    return fallback


def parse_debezium_message(
    raw_value: bytes | str | None,
    *,
    topic: str,
    partition: int,
    offset: int,
    ingested_at: datetime | None = None,
) -> CDCEventRecord | None:
    """Parse a Debezium JSON Kafka message into a `CDCEventRecord`.

    Returns `None` for tombstone (`None`/empty) payloads or non-CDC/malformed messages
    so the consumer loop can skip them cleanly without crashing.
    """
    if raw_value is None:
        return None

    if isinstance(raw_value, bytes):
        if not raw_value.strip():
            return None
        try:
            payload_str = raw_value.decode("utf-8")
        except UnicodeDecodeError:
            logger.warning("Skipping non-UTF-8 CDC message at %s[%d]@%d", topic, partition, offset)
            return None
    else:
        if not raw_value.strip():
            return None
        payload_str = raw_value

    try:
        parsed = json.loads(payload_str)
    except json.JSONDecodeError:
        logger.warning("Skipping malformed JSON CDC message at %s[%d]@%d", topic, partition, offset)
        return None

    if not isinstance(parsed, dict):
        logger.warning("Skipping non-object CDC payload at %s[%d]@%d", topic, partition, offset)
        return None

    # Support both schemaless envelopes (default) and schema+payload wrapped envelopes.
    envelope: Any = parsed
    if "op" not in parsed and "payload" in parsed:
        envelope = parsed["payload"]
        if envelope is None:
            return None
        if not isinstance(envelope, dict):
            logger.warning(
                "Skipping malformed wrapped CDC payload at %s[%d]@%d",
                topic,
                partition,
                offset,
            )
            return None

    op = envelope.get("op")
    if not isinstance(op, str) or op not in VALID_DEBEZIUM_OPS:
        logger.warning(
            "Skipping message with unsupported Debezium op=%r at %s[%d]@%d",
            op,
            topic,
            partition,
            offset,
        )
        return None

    source = envelope.get("source")
    source_table = source.get("table") if isinstance(source, dict) else None
    table_name = (
        source_table.strip()
        if isinstance(source_table, str) and source_table.strip()
        else topic.rsplit(".", 1)[-1]
    )

    if op == "d":
        row_data = envelope.get("before") or envelope.get("after")
    else:
        row_data = envelope.get("after") or envelope.get("before")

    province_code = ""
    if isinstance(row_data, dict):
        raw_province = row_data.get("province_code")
        if isinstance(raw_province, str):
            province_code = raw_province.strip()

    now_utc = ingested_at if ingested_at is not None else datetime.now(UTC)
    event_ts = _extract_event_ts(envelope, fallback=now_utc)
    event_id = f"{topic}:{partition}:{offset}"

    return CDCEventRecord(
        event_id=event_id,
        op=op,
        table_name=table_name,
        province_code=province_code,
        event_ts=event_ts,
        kafka_topic=topic,
        kafka_partition=int(partition),
        kafka_offset=int(offset),
        payload=payload_str,
        ingested_at=now_utc,
    )


def create_kafka_consumer(
    *,
    group_id: str | None = None,
    bootstrap_servers: str | None = None,
) -> Any:
    """Create a manual-commit Kafka consumer configured from `cerbi.config.settings`."""
    from confluent_kafka import Consumer

    config = {
        "bootstrap.servers": bootstrap_servers or settings.kafka_bootstrap_servers,
        "group.id": group_id or settings.cdc_consumer_group_id,
        "auto.offset.reset": "earliest",
        "enable.auto.commit": False,
    }
    return Consumer(config)


class CDCConsumer:
    """Micro-batching Kafka-to-ClickHouse consumer with manual offset commits."""

    def __init__(
        self,
        *,
        topics: Sequence[str] | None = None,
        batch_size: int = 100,
        flush_interval_seconds: float = 1.0,
        poll_timeout_seconds: float = 0.25,
        retry_backoff_seconds: float = 1.0,
        group_id: str | None = None,
        consumer: Any | None = None,
        clickhouse_client: Client | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        if batch_size < 1:
            raise ValueError("batch_size must be >= 1")
        if flush_interval_seconds <= 0:
            raise ValueError("flush_interval_seconds must be > 0")
        if poll_timeout_seconds <= 0:
            raise ValueError("poll_timeout_seconds must be > 0")

        self.topics = list(topics) if topics is not None else get_cdc_topics()
        self.batch_size = batch_size
        self.flush_interval_seconds = flush_interval_seconds
        self.poll_timeout_seconds = poll_timeout_seconds
        self.retry_backoff_seconds = retry_backoff_seconds
        self._clock = clock
        self._sleep = sleep_fn

        self._own_consumer = consumer is None
        self._consumer = (
            consumer if consumer is not None else create_kafka_consumer(group_id=group_id)
        )
        self._own_ch_client = clickhouse_client is None
        self._ch_client = (
            clickhouse_client if clickhouse_client is not None else get_clickhouse_client()
        )

        self._buffer: list[CDCEventRecord] = []
        self._pending_commit = False
        self._last_flush_ts = self._clock()
        self._running = False
        self.total_flushed = 0
        self.total_skipped = 0

    @property
    def buffered_count(self) -> int:
        """Number of parsed CDC records currently buffered awaiting ClickHouse flush."""
        return len(self._buffer)

    def request_shutdown(self, *_args: Any) -> None:
        """Signal the consumer loop to drain its buffer and exit cleanly."""
        if self._running:
            logger.info("Shutdown requested; draining buffered CDC events...")
        self._running = False

    def flush(self) -> int:
        """Insert buffered CDC records into ClickHouse, then commit Kafka offsets.

        Offsets are never committed if the ClickHouse insert raises an error.
        """
        if not self._buffer and not self._pending_commit:
            self._last_flush_ts = self._clock()
            return 0

        flushed = 0
        if self._buffer:
            rows = [record.to_row() for record in self._buffer]
            self._ch_client.insert(
                CDC_EVENTS_TABLE,
                rows,
                column_names=CDC_EVENT_COLUMNS,
            )
            flushed = len(rows)

        # Commit offsets only after ClickHouse has accepted the micro-batch.
        self._consumer.commit(asynchronous=False)
        self._buffer.clear()
        self._pending_commit = False
        self._last_flush_ts = self._clock()
        self.total_flushed += flushed
        if flushed:
            logger.info(
                "Flushed %d CDC event(s) to %s (total=%d)",
                flushed,
                CDC_EVENTS_TABLE,
                self.total_flushed,
            )
        return flushed

    def _should_flush(self) -> bool:
        if len(self._buffer) >= self.batch_size:
            return True
        if self._pending_commit and (
            self._clock() - self._last_flush_ts >= self.flush_interval_seconds
        ):
            return True
        return False

    def _process_polled_message(self, msg: Any) -> bool:
        """Process one polled Kafka message. Returns True if a data/tombstone message arrived."""
        err = msg.error()
        if err is not None:
            if err.code() == PARTITION_EOF_CODE:
                return False
            logger.error("Kafka consumer error: %s", err)
            return False

        record = parse_debezium_message(
            msg.value(),
            topic=msg.topic(),
            partition=msg.partition(),
            offset=msg.offset(),
        )
        self._pending_commit = True
        if record is None:
            self.total_skipped += 1
        else:
            self._buffer.append(record)
        return True

    def run(
        self,
        *,
        max_messages: int | None = None,
        install_signal_handlers: bool = True,
    ) -> int:
        """Subscribe to CDC topics and stream micro-batches until shutdown or `max_messages`."""
        if max_messages is not None and max_messages < 1:
            raise ValueError("max_messages must be >= 1")

        self._consumer.subscribe(self.topics)
        self._running = True
        self._last_flush_ts = self._clock()
        processed_messages = 0

        prev_sigint = None
        prev_sigterm = None
        if install_signal_handlers:
            prev_sigint = signal.getsignal(signal.SIGINT)
            signal.signal(signal.SIGINT, self.request_shutdown)
            if hasattr(signal, "SIGTERM"):
                prev_sigterm = signal.getsignal(signal.SIGTERM)
                signal.signal(signal.SIGTERM, self.request_shutdown)

        logger.info(
            "CDC consumer started (topics=%s, batch_size=%d, flush_interval=%.2fs)",
            self.topics,
            self.batch_size,
            self.flush_interval_seconds,
        )

        try:
            while self._running:
                if len(self._buffer) < self.batch_size:
                    msg = self._consumer.poll(self.poll_timeout_seconds)
                    if msg is not None and self._process_polled_message(msg):
                        processed_messages += 1

                if self._should_flush():
                    try:
                        self.flush()
                    except Exception:
                        logger.exception(
                            "ClickHouse insert failed for %d buffered event(s); "
                            "offsets NOT committed. Retrying in %.2fs.",
                            len(self._buffer),
                            self.retry_backoff_seconds,
                        )
                        if self._running:
                            self._sleep(self.retry_backoff_seconds)
                        continue

                if max_messages is not None and processed_messages >= max_messages:
                    break
        finally:
            try:
                if self._buffer or self._pending_commit:
                    self.flush()
            except Exception:
                logger.exception(
                    "Final flush failed during shutdown with %d buffered event(s); "
                    "offsets were NOT committed.",
                    len(self._buffer),
                )
            finally:
                if install_signal_handlers:
                    if prev_sigint is not None:
                        signal.signal(signal.SIGINT, prev_sigint)
                    if prev_sigterm is not None and hasattr(signal, "SIGTERM"):
                        signal.signal(signal.SIGTERM, prev_sigterm)
                self.close()

        return self.total_flushed

    def close(self) -> None:
        """Close Kafka consumer and owned ClickHouse client."""
        try:
            if self._own_consumer or hasattr(self._consumer, "close"):
                self._consumer.close()
        finally:
            if self._own_ch_client and self._ch_client is not None:
                self._ch_client.close()


def build_parser() -> argparse.ArgumentParser:
    """Build CLI argument parser for `python -m cerbi.cdc.consume`."""
    parser = argparse.ArgumentParser(
        prog="cerbi.cdc.consume",
        description="Consume Debezium CDC Kafka topics into ClickHouse analytics.cdc_events.",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=100,
        help="Maximum buffered CDC events per ClickHouse micro-batch (default: 100).",
    )
    parser.add_argument(
        "--flush-interval",
        type=float,
        default=1.0,
        help="Maximum seconds between ClickHouse flushes (default: 1.0).",
    )
    parser.add_argument(
        "--poll-timeout",
        type=float,
        default=0.25,
        help="Kafka poll timeout in seconds (default: 0.25).",
    )
    parser.add_argument(
        "--group-id",
        type=str,
        default=None,
        help="Override Kafka consumer group ID (defaults to CDC_CONSUMER_GROUP_ID).",
    )
    parser.add_argument(
        "--max-messages",
        type=int,
        default=None,
        help="Optional message cap before exiting cleanly (useful for testing).",
    )
    parser.add_argument(
        "--log-level",
        type=str,
        default=settings.log_level,
        help="Logging level (default: LOG_LEVEL from .env).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for headless CDC consumer execution."""
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )
    runner = CDCConsumer(
        batch_size=args.batch_size,
        flush_interval_seconds=args.flush_interval,
        poll_timeout_seconds=args.poll_timeout,
        group_id=args.group_id,
    )
    runner.run(max_messages=args.max_messages)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
