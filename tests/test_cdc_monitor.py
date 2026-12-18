"""Unit tests for the CDC pipeline health monitor (cerbi.cdc.monitor)."""

from __future__ import annotations

import ast
import importlib
import json
import re
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pandas as pd
import pytest
from test_config import REQUIRED_ENV_VARS

MONITOR_PATH = Path(__file__).resolve().parent.parent / "src" / "cerbi" / "cdc" / "monitor.py"


def _load_monitor(monkeypatch: pytest.MonkeyPatch):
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
    if "cerbi.cdc.monitor" in sys.modules:
        return importlib.reload(sys.modules["cerbi.cdc.monitor"])
    return importlib.import_module("cerbi.cdc.monitor")


class FakeResponse:
    """Minimal requests.Response stand-in for Debezium Connect API tests."""

    def __init__(self, status_code: int, payload: Any = None, *, json_error: bool = False) -> None:
        self.status_code = status_code
        self._payload = payload
        self._json_error = json_error

    def json(self) -> Any:
        if self._json_error:
            raise ValueError("malformed json")
        return self._payload


@dataclass
class FakeTopicPartition:
    topic: str
    partition: int
    offset: int = -1001


class FakeKafkaConsumerForMonitor:
    """In-memory Kafka consumer exposing topic metadata, committed offsets, and watermarks."""

    def __init__(
        self,
        *,
        topics_partitions: dict[str, list[int]],
        committed: dict[tuple[str, int], int],
        watermarks: dict[tuple[str, int], tuple[int, int]],
    ) -> None:
        self._topics_partitions = topics_partitions
        self._committed = committed
        self._watermarks = watermarks
        self.closed = False

    def list_topics(self, timeout: float = 3.0) -> Any:
        topics = {
            name: SimpleNamespace(
                error=None,
                partitions={pid: SimpleNamespace(id=pid) for pid in pids},
            )
            for name, pids in self._topics_partitions.items()
        }
        return SimpleNamespace(topics=topics)

    def committed(self, tps: list[FakeTopicPartition], timeout: float = 3.0) -> list[Any]:
        return [
            FakeTopicPartition(
                topic=tp.topic,
                partition=tp.partition,
                offset=self._committed.get((tp.topic, tp.partition), -1001),
            )
            for tp in tps
        ]

    def get_watermark_offsets(
        self,
        tp: FakeTopicPartition,
        timeout: float = 3.0,
        cached: bool = False,
    ) -> tuple[int, int]:
        return self._watermarks[(tp.topic, tp.partition)]

    def close(self) -> None:
        self.closed = True


class FakeFuture:
    def __init__(self, value: Any = None, error: Exception | None = None) -> None:
        self._value = value
        self._error = error

    def result(self, timeout: float = 3.0) -> Any:
        if self._error is not None:
            raise self._error
        return self._value


class FakeAdminClient:
    def __init__(self, *, group_id: str, state: str = "STABLE", member_count: int = 1) -> None:
        self._group_id = group_id
        self._state = state
        self._member_count = member_count

    def describe_consumer_groups(
        self,
        group_ids: list[str],
        request_timeout: float = 3.0,
    ) -> dict[str, FakeFuture]:
        desc = SimpleNamespace(
            state=SimpleNamespace(name=self._state),
            members=[SimpleNamespace(member_id=f"m-{i}") for i in range(self._member_count)],
        )
        return {gid: FakeFuture(desc) for gid in group_ids}


# ---------------------------------------------------------------------------
# Debezium status checks
# ---------------------------------------------------------------------------


def test_debezium_running_connector_and_tasks_is_healthy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monitor = _load_monitor(monkeypatch)
    body = {
        "name": "cerbi-postgres-connector",
        "connector": {"state": "RUNNING", "worker_id": "debezium:8083"},
        "tasks": [{"id": 0, "state": "RUNNING", "worker_id": "debezium:8083"}],
    }
    status = monitor.get_debezium_status(
        http_get=lambda url, timeout: FakeResponse(200, body),
    )

    assert status.status == monitor.StageStatus.HEALTHY
    assert status.connector_state == "RUNNING"
    assert len(status.tasks) == 1
    assert status.tasks[0].state == "RUNNING"
    assert status.error is None


def test_debezium_failed_task_and_paused_connector_degrade_cleanly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monitor = _load_monitor(monkeypatch)

    failed_body = {
        "connector": {"state": "RUNNING"},
        "tasks": [{"id": 0, "state": "FAILED", "trace": "PSQLException: slot busy"}],
    }
    failed = monitor.get_debezium_status(
        http_get=lambda url, timeout: FakeResponse(200, failed_body),
    )
    assert failed.status == monitor.StageStatus.DEGRADED
    assert failed.tasks[0].trace == "PSQLException: slot busy"
    assert "failed task" in (failed.error or "")

    paused_body = {
        "connector": {"state": "PAUSED"},
        "tasks": [{"id": 0, "state": "PAUSED"}],
    }
    paused = monitor.get_debezium_status(
        http_get=lambda url, timeout: FakeResponse(200, paused_body),
    )
    assert paused.status == monitor.StageStatus.DEGRADED
    assert paused.connector_state == "PAUSED"


def test_debezium_not_found_and_unreachable_fallbacks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monitor = _load_monitor(monkeypatch)

    not_found = monitor.get_debezium_status(
        http_get=lambda url, timeout: FakeResponse(404),
    )
    assert not_found.status == monitor.StageStatus.DEGRADED
    assert not_found.connector_state == "NOT_FOUND"

    def raise_timeout(url: str, timeout: float) -> Any:
        raise TimeoutError("connect timed out")

    offline = monitor.get_debezium_status(http_get=raise_timeout)
    assert offline.status == monitor.StageStatus.OFFLINE
    assert offline.connector_state == "OFFLINE"
    assert "unreachable" in (offline.error or "").lower()


# ---------------------------------------------------------------------------
# Kafka lag & consumer liveness
# ---------------------------------------------------------------------------


def test_kafka_per_partition_and_total_lag_including_uncommitted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monitor = _load_monitor(monkeypatch)
    sub_topic = "cerbi.application.client_submission"
    exp_topic = "cerbi.application.explorer_event"

    fake_consumer = FakeKafkaConsumerForMonitor(
        topics_partitions={sub_topic: [0, 1], exp_topic: [0]},
        committed={
            (sub_topic, 0): 10,  # lag = 15 - 10 = 5
            (sub_topic, 1): -1001,  # uncommitted -> lag = high(4) - low(1) = 3
            (exp_topic, 0): 20,  # lag = 20 - 20 = 0
        },
        watermarks={
            (sub_topic, 0): (0, 15),
            (sub_topic, 1): (1, 4),
            (exp_topic, 0): (0, 20),
        },
    )
    fake_admin = FakeAdminClient(group_id="cerbi-cdc-consumer", state="STABLE", member_count=1)

    status = monitor.get_kafka_status(
        consumer=fake_consumer,
        admin_client=fake_admin,
        topic_partition_cls=FakeTopicPartition,
    )

    assert status.status == monitor.StageStatus.HEALTHY
    assert status.total_lag == 8
    assert status.lag_by_topic == {sub_topic: 8, exp_topic: 0}
    assert status.active_members == 1
    assert status.group_state == "STABLE"
    assert len(status.partitions) == 3
    uncommitted_part = [p for p in status.partitions if p.partition == 1][0]
    assert uncommitted_part.committed_offset is None
    assert uncommitted_part.lag == 3


def test_kafka_missing_topic_and_broker_offline_handling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monitor = _load_monitor(monkeypatch)
    sub_topic = "cerbi.application.client_submission"
    exp_topic = "cerbi.application.explorer_event"

    partial_consumer = FakeKafkaConsumerForMonitor(
        topics_partitions={sub_topic: [0]},
        committed={(sub_topic, 0): 5},
        watermarks={(sub_topic, 0): (0, 5)},
    )
    partial = monitor.get_kafka_status(
        consumer=partial_consumer,
        admin_client=FakeAdminClient(group_id="cerbi-cdc-consumer", member_count=1),
        topic_partition_cls=FakeTopicPartition,
    )
    assert partial.status == monitor.StageStatus.DEGRADED
    assert partial.missing_topics == [exp_topic]

    class BrokenConsumer:
        def list_topics(self, timeout: float = 3.0) -> Any:
            raise RuntimeError("broker down")

    offline = monitor.get_kafka_status(
        consumer=BrokenConsumer(),
        admin_client=FakeAdminClient(group_id="cerbi-cdc-consumer"),
        topic_partition_cls=FakeTopicPartition,
    )
    assert offline.status == monitor.StageStatus.OFFLINE
    assert offline.group_state == "OFFLINE"


def test_derive_consumer_status_distinguishes_idle_active_lagging_and_stopped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monitor = _load_monitor(monkeypatch)
    t_ingested = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
    warehouse = monitor.WarehouseCDCMetrics(
        status=monitor.StageStatus.HEALTHY,
        total_events=50,
        latest_ingested_at=t_ingested,
    )

    # Idle: active member + 0 lag
    idle_kafka = monitor.KafkaStatus(
        status=monitor.StageStatus.HEALTHY,
        bootstrap_servers="localhost:9092",
        consumer_group_id="cerbi-cdc-consumer",
        group_state="STABLE",
        active_members=1,
        total_lag=0,
    )
    idle = monitor.derive_consumer_status(idle_kafka, warehouse)
    assert idle.status == monitor.StageStatus.HEALTHY
    assert idle.state == monitor.ConsumerState.IDLE
    assert idle.latest_ingested_at == t_ingested

    # Stopped (dead): 0 active members even when lag is 0
    stopped_kafka = idle_kafka.model_copy(update={"active_members": 0, "group_state": "EMPTY"})
    stopped = monitor.derive_consumer_status(stopped_kafka, warehouse)
    assert stopped.status == monitor.StageStatus.OFFLINE
    assert stopped.state == monitor.ConsumerState.STOPPED

    # Active draining: active member + small lag
    active_kafka = idle_kafka.model_copy(update={"total_lag": 12})
    active = monitor.derive_consumer_status(active_kafka, warehouse, lag_warning_threshold=100)
    assert active.status == monitor.StageStatus.HEALTHY
    assert active.state == monitor.ConsumerState.ACTIVE

    # Lagging: active member + lag above threshold
    lagging_kafka = idle_kafka.model_copy(update={"total_lag": 250})
    lagging = monitor.derive_consumer_status(lagging_kafka, warehouse, lag_warning_threshold=100)
    assert lagging.status == monitor.StageStatus.DEGRADED
    assert lagging.state == monitor.ConsumerState.LAGGING


# ---------------------------------------------------------------------------
# Warehouse metrics & combined health snapshot
# ---------------------------------------------------------------------------


def test_warehouse_cdc_metrics_groups_by_table_and_handles_empty_or_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monitor = _load_monitor(monkeypatch)
    t1 = datetime(2026, 12, 18, 10, 0, tzinfo=UTC)
    t2 = datetime(2026, 12, 18, 11, 0, tzinfo=UTC)
    t3 = datetime(2026, 12, 18, 11, 5, tzinfo=UTC)

    df = pd.DataFrame(
        [
            {
                "table_name": "client_submission",
                "op": "c",
                "event_count": 10,
                "first_event_ts": t1,
                "latest_event_ts": t2,
                "latest_ingested_at": t2,
            },
            {
                "table_name": "client_submission",
                "op": "u",
                "event_count": 2,
                "first_event_ts": t2,
                "latest_event_ts": t3,
                "latest_ingested_at": t3,
            },
            {
                "table_name": "explorer_event",
                "op": "c",
                "event_count": 7,
                "first_event_ts": t1,
                "latest_event_ts": t2,
                "latest_ingested_at": t2,
            },
        ]
    )

    metrics = monitor.get_warehouse_cdc_metrics(summary_fn=lambda: df)
    assert metrics.status == monitor.StageStatus.HEALTHY
    assert metrics.total_events == 19
    assert metrics.latest_event_ts == t3
    assert metrics.latest_ingested_at == t3
    assert len(metrics.tables) == 2
    sub = metrics.tables[0]
    assert sub.table_name == "client_submission"
    assert sub.event_count == 12
    assert sub.op_counts == {"c": 10, "u": 2}

    empty = monitor.get_warehouse_cdc_metrics(summary_fn=pd.DataFrame)
    assert empty.status == monitor.StageStatus.HEALTHY
    assert empty.total_events == 0
    assert empty.tables == []

    def fail_query() -> pd.DataFrame:
        raise ConnectionError("clickhouse offline")

    offline = monitor.get_warehouse_cdc_metrics(summary_fn=fail_query)
    assert offline.status == monitor.StageStatus.OFFLINE
    assert "clickhouse offline" in (offline.error or "")


def test_health_snapshot_healthy_degraded_and_all_offline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monitor = _load_monitor(monkeypatch)
    sub_topic = "cerbi.application.client_submission"
    exp_topic = "cerbi.application.explorer_event"
    fixed_now = datetime(2026, 12, 18, 12, 30, tzinfo=UTC)

    healthy_debezium = {
        "connector": {"state": "RUNNING"},
        "tasks": [{"id": 0, "state": "RUNNING"}],
    }
    healthy_kafka = FakeKafkaConsumerForMonitor(
        topics_partitions={sub_topic: [0], exp_topic: [0]},
        committed={(sub_topic, 0): 5, (exp_topic, 0): 5},
        watermarks={(sub_topic, 0): (0, 5), (exp_topic, 0): (0, 5)},
    )
    summary_df = pd.DataFrame(
        [
            {
                "table_name": "client_submission",
                "op": "c",
                "event_count": 5,
                "first_event_ts": fixed_now,
                "latest_event_ts": fixed_now,
                "latest_ingested_at": fixed_now,
            }
        ]
    )

    healthy_snap = monitor.get_cdc_health_snapshot(
        postgres_health_fn=lambda: True,
        http_get=lambda url, timeout: FakeResponse(200, healthy_debezium),
        kafka_consumer=healthy_kafka,
        kafka_admin_client=FakeAdminClient(group_id="cerbi-cdc-consumer", member_count=1),
        topic_partition_cls=FakeTopicPartition,
        warehouse_summary_fn=lambda: summary_df,
        now_fn=lambda: fixed_now,
    )
    assert healthy_snap.overall_status == monitor.StageStatus.HEALTHY
    assert healthy_snap.warnings == []
    assert healthy_snap.consumer.state == monitor.ConsumerState.IDLE
    serialized = json.loads(healthy_snap.model_dump_json())
    assert serialized["overall_status"] == "HEALTHY"

    # Partial outage (Debezium down) -> DEGRADED without crashing
    degraded_snap = monitor.get_cdc_health_snapshot(
        postgres_health_fn=lambda: True,
        http_get=lambda url, timeout: (_ for _ in ()).throw(ConnectionError("refused")),
        kafka_consumer=healthy_kafka,
        kafka_admin_client=FakeAdminClient(group_id="cerbi-cdc-consumer", member_count=1),
        topic_partition_cls=FakeTopicPartition,
        warehouse_summary_fn=lambda: summary_df,
        now_fn=lambda: fixed_now,
    )
    assert degraded_snap.overall_status == monitor.StageStatus.DEGRADED
    assert any("Debezium" in w for w in degraded_snap.warnings)

    # All core services unreachable -> OFFLINE without crashing
    class DownConsumer:
        def list_topics(self, timeout: float = 3.0) -> Any:
            raise ConnectionError("kafka down")

    offline_snap = monitor.get_cdc_health_snapshot(
        postgres_health_fn=lambda: False,
        http_get=lambda url, timeout: (_ for _ in ()).throw(ConnectionError("debezium down")),
        kafka_consumer=DownConsumer(),
        kafka_admin_client=FakeAdminClient(group_id="cerbi-cdc-consumer"),
        topic_partition_cls=FakeTopicPartition,
        warehouse_summary_fn=lambda: (_ for _ in ()).throw(ConnectionError("ch down")),
        now_fn=lambda: fixed_now,
    )
    assert offline_snap.overall_status == monitor.StageStatus.OFFLINE
    assert len(offline_snap.warnings) == 5


def test_monitor_has_no_raw_sql_and_uses_query_layer() -> None:
    source = MONITOR_PATH.read_text(encoding="utf-8")
    sql_pattern = re.compile(
        r"\b(SELECT\s+.+\s+FROM|INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM)\b",
        re.IGNORECASE,
    )
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            assert not sql_pattern.search(node.value), "raw SQL string found in monitor.py"
    assert "queries.get_cdc_event_summary" in source
