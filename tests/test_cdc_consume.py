"""Unit tests for the Kafka-to-ClickHouse Debezium CDC consumer (cerbi.cdc.consume)."""

from __future__ import annotations

import importlib
import json
import sys
from datetime import UTC, datetime
from typing import Any
from unittest.mock import MagicMock

import pytest
from test_config import REQUIRED_ENV_VARS


def _load_consume(monkeypatch: pytest.MonkeyPatch):
    for key, value in REQUIRED_ENV_VARS.items():
        monkeypatch.setenv(key, value)
    if "cerbi.config" in sys.modules:
        importlib.reload(sys.modules["cerbi.config"])
    else:
        importlib.import_module("cerbi.config")
    if "cerbi.cdc" in sys.modules:
        importlib.reload(sys.modules["cerbi.cdc"])
    else:
        importlib.import_module("cerbi.cdc")
    if "cerbi.cdc.consume" in sys.modules:
        return importlib.reload(sys.modules["cerbi.cdc.consume"])
    return importlib.import_module("cerbi.cdc.consume")


class FakeKafkaError:
    """Minimal confluent_kafka.KafkaError stand-in for unit tests."""

    def __init__(self, code: int, message: str = "kafka error") -> None:
        self._code = code
        self._message = message

    def code(self) -> int:
        return self._code

    def __str__(self) -> str:
        return self._message


class FakeKafkaMessage:
    """Minimal confluent_kafka.Message stand-in for unit tests."""

    def __init__(
        self,
        value: bytes | None,
        *,
        topic: str = "cerbi.application.client_submission",
        partition: int = 0,
        offset: int = 0,
        error: FakeKafkaError | None = None,
    ) -> None:
        self._value = value
        self._topic = topic
        self._partition = partition
        self._offset = offset
        self._error = error

    def value(self) -> bytes | None:
        return self._value

    def topic(self) -> str:
        return self._topic

    def partition(self) -> int:
        return self._partition

    def offset(self) -> int:
        return self._offset

    def error(self) -> FakeKafkaError | None:
        return self._error


class FakeKafkaConsumer:
    """In-memory Kafka consumer that yields scripted messages on `poll()`."""

    def __init__(
        self,
        messages: list[FakeKafkaMessage | None],
        *,
        on_poll: Any | None = None,
    ) -> None:
        self._messages = list(messages)
        self._on_poll = on_poll
        self.subscribed_topics: list[str] = []
        self.commit_calls: list[bool] = []
        self.closed = False
        self.poll_count = 0

    def subscribe(self, topics: list[str]) -> None:
        self.subscribed_topics = list(topics)

    def poll(self, timeout: float = 0.25) -> FakeKafkaMessage | None:
        self.poll_count += 1
        msg = self._messages.pop(0) if self._messages else None
        if self._on_poll is not None:
            self._on_poll(self.poll_count, msg)
        return msg

    def commit(self, *, asynchronous: bool = False) -> None:
        self.commit_calls.append(asynchronous)

    def close(self) -> None:
        self.closed = True


def _make_envelope(
    *,
    op: str = "c",
    table: str = "client_submission",
    after: dict[str, Any] | None = None,
    before: dict[str, Any] | None = None,
    ts_ms: int = 1797588000500,
) -> bytes:
    payload = {
        "before": before,
        "after": after,
        "source": {
            "connector": "postgresql",
            "db": "cerbi_oltp",
            "schema": "application",
            "table": table,
            "ts_ms": ts_ms - 10,
        },
        "op": op,
        "ts_ms": ts_ms,
    }
    return json.dumps(payload).encode("utf-8")


# ---------------------------------------------------------------------------
# Debezium envelope parsing
# ---------------------------------------------------------------------------


def test_parse_create_envelope(monkeypatch: pytest.MonkeyPatch) -> None:
    consume = _load_consume(monkeypatch)
    fixed_now = datetime(2026, 12, 18, 12, 0, 0, tzinfo=UTC)
    raw = _make_envelope(
        op="c",
        table="client_submission",
        after={
            "submission_id": "sub-123",
            "province_code": "KH-12",
            "submission_type": "activity_report",
        },
        ts_ms=1797588000500,
    )

    record = consume.parse_debezium_message(
        raw,
        topic="cerbi.application.client_submission",
        partition=1,
        offset=42,
        ingested_at=fixed_now,
    )

    assert record is not None
    assert record.event_id == "cerbi.application.client_submission:1:42"
    assert record.op == "c"
    assert record.table_name == "client_submission"
    assert record.province_code == "KH-12"
    assert record.event_ts == datetime.fromtimestamp(1797588000.5, tz=UTC)
    assert record.kafka_topic == "cerbi.application.client_submission"
    assert record.kafka_partition == 1
    assert record.kafka_offset == 42
    assert "sub-123" in record.payload
    assert record.ingested_at == fixed_now


def test_parse_update_delete_and_snapshot_envelopes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    consume = _load_consume(monkeypatch)

    # Update (`u`) extracts province from `after`
    update_raw = _make_envelope(
        op="u",
        table="client_submission",
        before={"submission_id": "sub-1", "province_code": "KH-1"},
        after={"submission_id": "sub-1", "province_code": "KH-17"},
    )
    upd = consume.parse_debezium_message(
        update_raw,
        topic="cerbi.application.client_submission",
        partition=0,
        offset=5,
    )
    assert upd is not None
    assert upd.op == "u"
    assert upd.province_code == "KH-17"

    # Delete (`d`) extracts province from `before` when `after` is null
    delete_raw = _make_envelope(
        op="d",
        table="client_submission",
        before={"submission_id": "sub-1", "province_code": "KH-17"},
        after=None,
    )
    deleted = consume.parse_debezium_message(
        delete_raw,
        topic="cerbi.application.client_submission",
        partition=0,
        offset=6,
    )
    assert deleted is not None
    assert deleted.op == "d"
    assert deleted.province_code == "KH-17"

    # Snapshot read (`r`) on explorer_event without province defaults province_code to ""
    snap_raw = _make_envelope(
        op="r",
        table="explorer_event",
        after={"event_id": "evt-9", "event_type": "filter_query", "province_code": None},
    )
    snap = consume.parse_debezium_message(
        snap_raw,
        topic="cerbi.application.explorer_event",
        partition=2,
        offset=0,
    )
    assert snap is not None
    assert snap.op == "r"
    assert snap.table_name == "explorer_event"
    assert snap.province_code == ""


def test_parse_schema_wrapped_debezium_envelope(monkeypatch: pytest.MonkeyPatch) -> None:
    consume = _load_consume(monkeypatch)
    wrapped = json.dumps(
        {
            "schema": {"type": "struct"},
            "payload": {
                "op": "c",
                "after": {"province_code": "KH-18"},
                "source": {"table": "explorer_event"},
                "ts_ms": 1797588000000,
            },
        }
    ).encode("utf-8")

    record = consume.parse_debezium_message(
        wrapped,
        topic="cerbi.application.explorer_event",
        partition=0,
        offset=1,
    )
    assert record is not None
    assert record.op == "c"
    assert record.table_name == "explorer_event"
    assert record.province_code == "KH-18"


@pytest.mark.parametrize(
    "raw_value",
    [
        None,
        b"",
        b"   ",
        b"{not valid json",
        b'["not", "an", "object"]',
        b'{"payload": null}',
        b'{"op": "x", "after": {}}',
        b"\xff\xfe",
    ],
)
def test_parse_tombstone_and_malformed_payloads_return_none(
    monkeypatch: pytest.MonkeyPatch,
    raw_value: bytes | None,
) -> None:
    consume = _load_consume(monkeypatch)
    result = consume.parse_debezium_message(
        raw_value,
        topic="cerbi.application.client_submission",
        partition=0,
        offset=99,
    )
    assert result is None


# ---------------------------------------------------------------------------
# Micro-batching, offset commits, and graceful shutdown
# ---------------------------------------------------------------------------


def test_consumer_flushes_by_batch_size_and_commits_after_insert(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    consume = _load_consume(monkeypatch)
    messages = [
        FakeKafkaMessage(_make_envelope(op="c", after={"province_code": "KH-12"}), offset=0),
        FakeKafkaMessage(_make_envelope(op="u", after={"province_code": "KH-17"}), offset=1),
        FakeKafkaMessage(None, offset=2),  # tombstone skipped gracefully
    ]
    fake_kafka = FakeKafkaConsumer(messages)
    fake_ch = MagicMock()

    runner = consume.CDCConsumer(
        batch_size=2,
        flush_interval_seconds=60.0,
        consumer=fake_kafka,
        clickhouse_client=fake_ch,
        clock=lambda: 100.0,
    )
    flushed = runner.run(max_messages=3, install_signal_handlers=False)

    assert flushed == 2
    assert runner.total_skipped == 1
    assert fake_kafka.subscribed_topics == [
        "cerbi.application.client_submission",
        "cerbi.application.explorer_event",
    ]
    # Batch of 2 flushed on batch_size, plus tombstone offset committed on shutdown.
    assert fake_ch.insert.call_count == 1
    table_arg, rows_arg = fake_ch.insert.call_args.args[:2]
    assert table_arg == "analytics.cdc_events"
    assert len(rows_arg) == 2
    assert fake_ch.insert.call_args.kwargs["column_names"] == consume.CDC_EVENT_COLUMNS
    assert fake_kafka.commit_calls == [False, False]
    assert fake_kafka.closed is True
    fake_ch.close.assert_not_called()


def test_consumer_flushes_on_interval_elapsed(monkeypatch: pytest.MonkeyPatch) -> None:
    consume = _load_consume(monkeypatch)
    now = {"t": 10.0}

    def fake_clock() -> float:
        return now["t"]

    def advance_clock(poll_idx: int, _msg: Any) -> None:
        if poll_idx >= 2:
            now["t"] = 12.5

    messages = [
        FakeKafkaMessage(_make_envelope(op="c", after={"province_code": "KH-1"}), offset=0),
        None,
    ]
    fake_kafka = FakeKafkaConsumer(messages, on_poll=advance_clock)
    fake_ch = MagicMock()

    runner = consume.CDCConsumer(
        batch_size=50,
        flush_interval_seconds=1.0,
        consumer=fake_kafka,
        clickhouse_client=fake_ch,
        clock=fake_clock,
    )

    def stop_after_flush(poll_idx: int, _msg: Any) -> None:
        advance_clock(poll_idx, _msg)
        if poll_idx >= 3:
            runner.request_shutdown()

    fake_kafka._on_poll = stop_after_flush
    flushed = runner.run(install_signal_handlers=False)

    assert flushed == 1
    assert fake_ch.insert.call_count == 1
    assert fake_kafka.commit_calls == [False]


def test_offsets_not_committed_when_clickhouse_insert_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    consume = _load_consume(monkeypatch)
    fake_kafka = FakeKafkaConsumer(
        [FakeKafkaMessage(_make_envelope(op="c", after={"province_code": "KH-12"}), offset=10)]
    )
    fake_ch = MagicMock()
    fake_ch.insert.side_effect = RuntimeError("ClickHouse unavailable")

    runner = consume.CDCConsumer(
        batch_size=1,
        flush_interval_seconds=1.0,
        consumer=fake_kafka,
        clickhouse_client=fake_ch,
        clock=lambda: 0.0,
    )
    msg = fake_kafka.poll()
    assert runner._process_polled_message(msg) is True

    with pytest.raises(RuntimeError, match="ClickHouse unavailable"):
        runner.flush()

    assert fake_kafka.commit_calls == []
    assert runner.buffered_count == 1
    assert runner.total_flushed == 0


def test_graceful_shutdown_flushes_buffered_messages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    consume = _load_consume(monkeypatch)
    fake_ch = MagicMock()
    messages = [
        FakeKafkaMessage(_make_envelope(op="c", after={"province_code": "KH-2"}), offset=0),
        FakeKafkaMessage(
            None,
            error=FakeKafkaError(consume.PARTITION_EOF_CODE, "EOF"),
        ),
    ]
    fake_kafka = FakeKafkaConsumer(messages)
    runner = consume.CDCConsumer(
        batch_size=100,
        flush_interval_seconds=60.0,
        consumer=fake_kafka,
        clickhouse_client=fake_ch,
        clock=lambda: 0.0,
    )

    def trigger_shutdown(poll_idx: int, _msg: Any) -> None:
        if poll_idx >= 2:
            runner.request_shutdown()

    fake_kafka._on_poll = trigger_shutdown
    flushed = runner.run(install_signal_handlers=False)

    assert flushed == 1
    assert runner.buffered_count == 0
    assert fake_ch.insert.call_count == 1
    assert fake_kafka.commit_calls == [False]
    assert fake_kafka.closed is True


def test_run_retries_clickhouse_failure_without_losing_messages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    consume = _load_consume(monkeypatch)
    fake_kafka = FakeKafkaConsumer(
        [FakeKafkaMessage(_make_envelope(op="c", after={"province_code": "KH-12"}), offset=3)]
    )
    fake_ch = MagicMock()
    fake_ch.insert.side_effect = [RuntimeError("transient error"), None]
    sleeps: list[float] = []

    runner = consume.CDCConsumer(
        batch_size=1,
        flush_interval_seconds=1.0,
        retry_backoff_seconds=0.5,
        consumer=fake_kafka,
        clickhouse_client=fake_ch,
        clock=lambda: 0.0,
        sleep_fn=sleeps.append,
    )
    flushed = runner.run(max_messages=1, install_signal_handlers=False)

    assert flushed == 1
    assert fake_ch.insert.call_count == 2
    assert sleeps == [0.5]
    assert fake_kafka.commit_calls == [False]


def test_cli_parser_and_default_cdc_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    consume = _load_consume(monkeypatch)
    args = consume.build_parser().parse_args(
        ["--batch-size", "250", "--flush-interval", "2.5", "--max-messages", "10"]
    )
    assert args.batch_size == 250
    assert args.flush_interval == 2.5
    assert args.max_messages == 10
    assert consume.settings.cdc_consumer_group_id == "cerbi-cdc-consumer"
    assert consume.settings.debezium_connector_name == "cerbi-postgres-connector"
