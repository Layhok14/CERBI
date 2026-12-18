"""CDC pipeline health monitor inspecting Postgres, Debezium, Kafka, consumer, and ClickHouse."""

from __future__ import annotations

import argparse
from collections import defaultdict
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Final

import pandas as pd
import requests
from pydantic import BaseModel, Field

from cerbi.cdc import get_cdc_topics
from cerbi.config import settings
from cerbi.db import queries
from cerbi.db.postgres import check_postgres_health

DEFAULT_TIMEOUT_SECONDS: Final[float] = 3.0
DEFAULT_LAG_WARNING_THRESHOLD: Final[int] = 100


class StageStatus(StrEnum):
    """Normalized health status for each CDC pipeline stage."""

    HEALTHY = "HEALTHY"
    DEGRADED = "DEGRADED"
    OFFLINE = "OFFLINE"


class ConsumerState(StrEnum):
    """Fine-grained consumer liveness classification separating idle from dead."""

    ACTIVE = "ACTIVE"
    IDLE = "IDLE"
    LAGGING = "LAGGING"
    STOPPED = "STOPPED"
    OFFLINE = "OFFLINE"


class PostgresStatus(BaseModel):
    """Health probe result for PostgreSQL 17 OLTP source."""

    status: StageStatus
    reachable: bool
    error: str | None = None


class DebeziumTaskStatus(BaseModel):
    """State of a single Debezium Connect task."""

    id: int
    state: str
    worker_id: str = ""
    trace: str | None = None


class DebeziumStatus(BaseModel):
    """Health probe result for the Debezium PostgreSQL connector."""

    status: StageStatus
    connector_name: str
    connector_state: str
    tasks: list[DebeziumTaskStatus] = Field(default_factory=list)
    error: str | None = None


class PartitionLag(BaseModel):
    """Per-partition Kafka consumer-group offset and lag metrics."""

    topic: str
    partition: int
    committed_offset: int | None
    low_watermark: int
    high_watermark: int
    lag: int


class KafkaStatus(BaseModel):
    """Kafka broker metadata, consumer-group state, and per-partition lag."""

    status: StageStatus
    bootstrap_servers: str
    consumer_group_id: str
    group_state: str
    active_members: int = 0
    total_lag: int = 0
    lag_by_topic: dict[str, int] = Field(default_factory=dict)
    partitions: list[PartitionLag] = Field(default_factory=list)
    missing_topics: list[str] = Field(default_factory=list)
    error: str | None = None


class ConsumerStatus(BaseModel):
    """Derived CDC consumer liveness combining Kafka group membership, lag, and ingest time."""

    status: StageStatus
    state: ConsumerState
    consumer_group_id: str
    active_members: int = 0
    total_lag: int = 0
    latest_ingested_at: datetime | None = None
    message: str = ""


class TableCDCMetrics(BaseModel):
    """Aggregated ClickHouse `analytics.cdc_events` counts and timestamps for one source table."""

    table_name: str
    event_count: int
    op_counts: dict[str, int] = Field(default_factory=dict)
    first_event_ts: datetime | None = None
    latest_event_ts: datetime | None = None
    latest_ingested_at: datetime | None = None


class WarehouseCDCMetrics(BaseModel):
    """ClickHouse warehouse ingestion summary for `analytics.cdc_events`."""

    status: StageStatus
    total_events: int = 0
    latest_event_ts: datetime | None = None
    latest_ingested_at: datetime | None = None
    tables: list[TableCDCMetrics] = Field(default_factory=list)
    error: str | None = None


class CDCHealthSnapshot(BaseModel):
    """Complete per-stage CDC observability snapshot for the Admin Monitoring Dashboard (#68)."""

    checked_at: datetime
    overall_status: StageStatus
    warnings: list[str] = Field(default_factory=list)
    postgres: PostgresStatus
    debezium: DebeziumStatus
    kafka: KafkaStatus
    consumer: ConsumerStatus
    warehouse: WarehouseCDCMetrics


def _normalize_timestamp(value: Any) -> datetime | None:
    """Convert pandas/ClickHouse timestamp values into UTC `datetime` or `None`."""
    if value is None:
        return None
    try:
        if pd.isna(value):
            return None
    except TypeError:
        pass

    if isinstance(value, pd.Timestamp):
        dt = value.to_pydatetime()
    elif isinstance(value, datetime):
        dt = value
    elif isinstance(value, str) and value.strip():
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    else:
        return None

    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _format_group_state(raw_state: Any) -> str:
    """Normalize confluent-kafka ConsumerGroupState enum or string to a readable label."""
    if raw_state is None:
        return "UNKNOWN"
    name = getattr(raw_state, "name", None)
    if isinstance(name, str) and name:
        return name
    text = str(raw_state).strip()
    if "." in text:
        text = text.rsplit(".", 1)[-1]
    return text or "UNKNOWN"


def get_postgres_status(
    *,
    health_fn: Callable[[], bool] | None = None,
) -> PostgresStatus:
    """Check PostgreSQL OLTP reachability without raising."""
    checker = health_fn if health_fn is not None else check_postgres_health
    try:
        ok = bool(checker())
    except Exception as exc:
        return PostgresStatus(status=StageStatus.OFFLINE, reachable=False, error=str(exc))

    if ok:
        return PostgresStatus(status=StageStatus.HEALTHY, reachable=True)
    return PostgresStatus(
        status=StageStatus.OFFLINE,
        reachable=False,
        error="PostgreSQL health check returned unhealthy.",
    )


def get_debezium_status(
    *,
    connect_url: str | None = None,
    connector_name: str | None = None,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    http_get: Callable[..., Any] | None = None,
) -> DebeziumStatus:
    """Inspect Debezium Connect REST API for connector and task states."""
    base_url = (connect_url or settings.debezium_connect_url).rstrip("/")
    name = connector_name or settings.debezium_connector_name
    url = f"{base_url}/connectors/{name}/status"
    getter = http_get if http_get is not None else requests.get

    try:
        response = getter(url, timeout=timeout_seconds)
    except Exception as exc:
        return DebeziumStatus(
            status=StageStatus.OFFLINE,
            connector_name=name,
            connector_state="OFFLINE",
            error=f"Debezium Connect unreachable: {exc}",
        )

    if response.status_code == 404:
        return DebeziumStatus(
            status=StageStatus.DEGRADED,
            connector_name=name,
            connector_state="NOT_FOUND",
            error=f"Debezium connector '{name}' is not registered.",
        )

    if response.status_code >= 400:
        return DebeziumStatus(
            status=StageStatus.OFFLINE,
            connector_name=name,
            connector_state="ERROR",
            error=f"Debezium Connect returned HTTP {response.status_code}.",
        )

    try:
        body = response.json()
    except Exception as exc:
        return DebeziumStatus(
            status=StageStatus.DEGRADED,
            connector_name=name,
            connector_state="UNKNOWN",
            error=f"Invalid JSON from Debezium Connect: {exc}",
        )

    connector_info = body.get("connector") if isinstance(body, dict) else None
    connector_state = (
        str(connector_info.get("state", "UNKNOWN")).upper()
        if isinstance(connector_info, dict)
        else "UNKNOWN"
    )

    raw_tasks = body.get("tasks") if isinstance(body, dict) else None
    tasks: list[DebeziumTaskStatus] = []
    if isinstance(raw_tasks, list):
        for idx, task in enumerate(raw_tasks):
            if not isinstance(task, dict):
                continue
            tasks.append(
                DebeziumTaskStatus(
                    id=int(task.get("id", idx)),
                    state=str(task.get("state", "UNKNOWN")).upper(),
                    worker_id=str(task.get("worker_id", "")),
                    trace=str(task["trace"]) if task.get("trace") else None,
                )
            )

    failed_tasks = [t for t in tasks if t.state == "FAILED"]
    all_tasks_running = bool(tasks) and all(t.state == "RUNNING" for t in tasks)

    if connector_state == "RUNNING" and all_tasks_running:
        return DebeziumStatus(
            status=StageStatus.HEALTHY,
            connector_name=name,
            connector_state=connector_state,
            tasks=tasks,
        )

    error_parts: list[str] = []
    if connector_state != "RUNNING":
        error_parts.append(f"connector state is {connector_state}")
    if not tasks:
        error_parts.append("no connector tasks reported")
    elif failed_tasks:
        failed_ids = ", ".join(str(t.id) for t in failed_tasks)
        error_parts.append(f"failed task(s): {failed_ids}")
    elif not all_tasks_running:
        non_running = ", ".join(f"{t.id}={t.state}" for t in tasks if t.state != "RUNNING")
        error_parts.append(f"non-running task(s): {non_running}")

    return DebeziumStatus(
        status=StageStatus.DEGRADED,
        connector_name=name,
        connector_state=connector_state,
        tasks=tasks,
        error="; ".join(error_parts) or None,
    )


def _describe_consumer_group(
    admin_client: Any,
    group_id: str,
    timeout_seconds: float,
) -> tuple[str, int]:
    """Return `(group_state, active_members)` for a Kafka consumer group."""
    try:
        futures = admin_client.describe_consumer_groups(
            [group_id],
            request_timeout=timeout_seconds,
        )
        future = futures.get(group_id)
        if future is None:
            return "UNKNOWN", 0
        description = future.result(timeout=timeout_seconds)
        state = _format_group_state(getattr(description, "state", None))
        members = getattr(description, "members", None) or []
        return state, len(members)
    except Exception:
        return "UNKNOWN", 0


def get_kafka_status(
    *,
    topics: Sequence[str] | None = None,
    group_id: str | None = None,
    bootstrap_servers: str | None = None,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    consumer: Any | None = None,
    admin_client: Any | None = None,
    topic_partition_cls: Any | None = None,
) -> KafkaStatus:
    """Compute per-partition and total consumer-group lag across CDC Kafka topics."""
    brokers = bootstrap_servers or settings.kafka_bootstrap_servers
    target_group = group_id or settings.cdc_consumer_group_id
    target_topics = list(topics) if topics is not None else get_cdc_topics()

    own_consumer = consumer is None
    active_consumer = consumer
    active_admin = admin_client
    tp_cls = topic_partition_cls

    try:
        if active_consumer is None or active_admin is None or tp_cls is None:
            from confluent_kafka import Consumer, TopicPartition
            from confluent_kafka.admin import AdminClient

            if tp_cls is None:
                tp_cls = TopicPartition
            if active_consumer is None:
                active_consumer = Consumer(
                    {
                        "bootstrap.servers": brokers,
                        "group.id": target_group,
                        "enable.auto.commit": False,
                        "socket.timeout.ms": int(timeout_seconds * 1000),
                    }
                )
            if active_admin is None:
                active_admin = AdminClient(
                    {
                        "bootstrap.servers": brokers,
                        "socket.timeout.ms": int(timeout_seconds * 1000),
                    }
                )

        cluster_metadata = active_consumer.list_topics(timeout=timeout_seconds)
        broker_topics = getattr(cluster_metadata, "topics", {}) or {}

        missing_topics: list[str] = []
        topic_partitions: list[Any] = []
        lag_by_topic: dict[str, int] = {topic: 0 for topic in target_topics}

        for topic in target_topics:
            topic_meta = broker_topics.get(topic)
            topic_err = getattr(topic_meta, "error", None) if topic_meta is not None else None
            partitions_map = getattr(topic_meta, "partitions", None) if topic_meta else None
            if topic_meta is None or topic_err is not None or not partitions_map:
                missing_topics.append(topic)
                continue
            for partition_id in sorted(partitions_map.keys()):
                topic_partitions.append(tp_cls(topic, int(partition_id)))

        committed_map: dict[tuple[str, int], int | None] = {}
        if topic_partitions:
            committed_tps = active_consumer.committed(topic_partitions, timeout=timeout_seconds)
            for tp in committed_tps:
                offset = getattr(tp, "offset", -1001)
                committed_map[(tp.topic, int(tp.partition))] = (
                    int(offset) if isinstance(offset, int) and offset >= 0 else None
                )

        partition_lags: list[PartitionLag] = []
        total_lag = 0
        for tp in topic_partitions:
            low, high = active_consumer.get_watermark_offsets(
                tp,
                timeout=timeout_seconds,
                cached=False,
            )
            low_int = max(0, int(low))
            high_int = max(low_int, int(high))
            committed = committed_map.get((tp.topic, int(tp.partition)))
            effective_offset = committed if committed is not None else low_int
            lag = max(0, high_int - effective_offset)

            partition_lags.append(
                PartitionLag(
                    topic=tp.topic,
                    partition=int(tp.partition),
                    committed_offset=committed,
                    low_watermark=low_int,
                    high_watermark=high_int,
                    lag=lag,
                )
            )
            lag_by_topic[tp.topic] = lag_by_topic.get(tp.topic, 0) + lag
            total_lag += lag

        group_state, active_members = _describe_consumer_group(
            active_admin,
            target_group,
            timeout_seconds,
        )

        status = StageStatus.DEGRADED if missing_topics else StageStatus.HEALTHY
        error = (
            f"Missing Kafka CDC topic(s): {', '.join(missing_topics)}" if missing_topics else None
        )
        return KafkaStatus(
            status=status,
            bootstrap_servers=brokers,
            consumer_group_id=target_group,
            group_state=group_state,
            active_members=active_members,
            total_lag=total_lag,
            lag_by_topic=lag_by_topic,
            partitions=partition_lags,
            missing_topics=missing_topics,
            error=error,
        )
    except Exception as exc:
        return KafkaStatus(
            status=StageStatus.OFFLINE,
            bootstrap_servers=brokers,
            consumer_group_id=target_group,
            group_state="OFFLINE",
            error=f"Kafka broker unreachable: {exc}",
        )
    finally:
        if own_consumer and active_consumer is not None:
            try:
                active_consumer.close()
            except Exception:
                pass


def get_warehouse_cdc_metrics(
    *,
    summary_fn: Callable[[], pd.DataFrame] | None = None,
) -> WarehouseCDCMetrics:
    """Query ClickHouse `analytics.cdc_events` counts and timestamps grouped by source table."""
    fetcher = summary_fn if summary_fn is not None else queries.get_cdc_event_summary
    try:
        df = fetcher()
    except Exception as exc:
        return WarehouseCDCMetrics(
            status=StageStatus.OFFLINE,
            error=f"ClickHouse CDC query failed: {exc}",
        )

    if df is None or df.empty:
        return WarehouseCDCMetrics(status=StageStatus.HEALTHY)

    grouped: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "event_count": 0,
            "op_counts": {},
            "first_event_ts": None,
            "latest_event_ts": None,
            "latest_ingested_at": None,
        }
    )

    overall_latest_event_ts: datetime | None = None
    overall_latest_ingested_at: datetime | None = None
    total_events = 0

    for row in df.to_dict(orient="records"):
        table_name = str(row.get("table_name", "")).strip() or "unknown"
        op = str(row.get("op", "")).strip() or "unknown"
        count = int(row.get("event_count") or 0)
        first_ts = _normalize_timestamp(row.get("first_event_ts"))
        latest_ts = _normalize_timestamp(row.get("latest_event_ts"))
        ingested_ts = _normalize_timestamp(row.get("latest_ingested_at"))

        entry = grouped[table_name]
        entry["event_count"] += count
        entry["op_counts"][op] = entry["op_counts"].get(op, 0) + count

        if first_ts is not None and (
            entry["first_event_ts"] is None or first_ts < entry["first_event_ts"]
        ):
            entry["first_event_ts"] = first_ts
        if latest_ts is not None and (
            entry["latest_event_ts"] is None or latest_ts > entry["latest_event_ts"]
        ):
            entry["latest_event_ts"] = latest_ts
        if ingested_ts is not None and (
            entry["latest_ingested_at"] is None or ingested_ts > entry["latest_ingested_at"]
        ):
            entry["latest_ingested_at"] = ingested_ts

        total_events += count
        if latest_ts is not None and (
            overall_latest_event_ts is None or latest_ts > overall_latest_event_ts
        ):
            overall_latest_event_ts = latest_ts
        if ingested_ts is not None and (
            overall_latest_ingested_at is None or ingested_ts > overall_latest_ingested_at
        ):
            overall_latest_ingested_at = ingested_ts

    tables = [
        TableCDCMetrics(
            table_name=table_name,
            event_count=data["event_count"],
            op_counts=dict(sorted(data["op_counts"].items())),
            first_event_ts=data["first_event_ts"],
            latest_event_ts=data["latest_event_ts"],
            latest_ingested_at=data["latest_ingested_at"],
        )
        for table_name, data in sorted(grouped.items())
    ]

    return WarehouseCDCMetrics(
        status=StageStatus.HEALTHY,
        total_events=total_events,
        latest_event_ts=overall_latest_event_ts,
        latest_ingested_at=overall_latest_ingested_at,
        tables=tables,
    )


def derive_consumer_status(
    kafka: KafkaStatus,
    warehouse: WarehouseCDCMetrics,
    *,
    lag_warning_threshold: int = DEFAULT_LAG_WARNING_THRESHOLD,
) -> ConsumerStatus:
    """Combine Kafka consumer-group membership, lag, and warehouse `ingested_at`."""
    latest_ingested = warehouse.latest_ingested_at

    if kafka.status == StageStatus.OFFLINE:
        return ConsumerStatus(
            status=StageStatus.OFFLINE,
            state=ConsumerState.OFFLINE,
            consumer_group_id=kafka.consumer_group_id,
            active_members=0,
            total_lag=0,
            latest_ingested_at=latest_ingested,
            message="Cannot inspect CDC consumer while Kafka is offline.",
        )

    if kafka.active_members == 0:
        msg = (
            f"No active members in consumer group '{kafka.consumer_group_id}' "
            f"(group state: {kafka.group_state}, pending lag: {kafka.total_lag})."
        )
        return ConsumerStatus(
            status=StageStatus.OFFLINE,
            state=ConsumerState.STOPPED,
            consumer_group_id=kafka.consumer_group_id,
            active_members=0,
            total_lag=kafka.total_lag,
            latest_ingested_at=latest_ingested,
            message=msg,
        )

    if kafka.total_lag > lag_warning_threshold:
        return ConsumerStatus(
            status=StageStatus.DEGRADED,
            state=ConsumerState.LAGGING,
            consumer_group_id=kafka.consumer_group_id,
            active_members=kafka.active_members,
            total_lag=kafka.total_lag,
            latest_ingested_at=latest_ingested,
            message=(
                f"Consumer group '{kafka.consumer_group_id}' has {kafka.total_lag} "
                f"unprocessed message(s) (threshold: {lag_warning_threshold})."
            ),
        )

    if kafka.total_lag == 0:
        return ConsumerStatus(
            status=StageStatus.HEALTHY,
            state=ConsumerState.IDLE,
            consumer_group_id=kafka.consumer_group_id,
            active_members=kafka.active_members,
            total_lag=0,
            latest_ingested_at=latest_ingested,
            message="Consumer active and caught up (0 lag).",
        )

    return ConsumerStatus(
        status=StageStatus.HEALTHY,
        state=ConsumerState.ACTIVE,
        consumer_group_id=kafka.consumer_group_id,
        active_members=kafka.active_members,
        total_lag=kafka.total_lag,
        latest_ingested_at=latest_ingested,
        message=f"Consumer active and draining ({kafka.total_lag} message(s) in flight).",
    )


def get_cdc_health_snapshot(
    *,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    lag_warning_threshold: int = DEFAULT_LAG_WARNING_THRESHOLD,
    group_id: str | None = None,
    connector_name: str | None = None,
    postgres_health_fn: Callable[[], bool] | None = None,
    http_get: Callable[..., Any] | None = None,
    kafka_consumer: Any | None = None,
    kafka_admin_client: Any | None = None,
    topic_partition_cls: Any | None = None,
    warehouse_summary_fn: Callable[[], pd.DataFrame] | None = None,
    now_fn: Callable[[], datetime] | None = None,
) -> CDCHealthSnapshot:
    """Collect an end-to-end CDC health snapshot without crashing on service outages."""
    checked_at = now_fn() if now_fn is not None else datetime.now(UTC)

    postgres = get_postgres_status(health_fn=postgres_health_fn)
    debezium = get_debezium_status(
        connector_name=connector_name,
        timeout_seconds=timeout_seconds,
        http_get=http_get,
    )
    kafka = get_kafka_status(
        group_id=group_id,
        timeout_seconds=timeout_seconds,
        consumer=kafka_consumer,
        admin_client=kafka_admin_client,
        topic_partition_cls=topic_partition_cls,
    )
    warehouse = get_warehouse_cdc_metrics(summary_fn=warehouse_summary_fn)
    consumer = derive_consumer_status(
        kafka,
        warehouse,
        lag_warning_threshold=lag_warning_threshold,
    )

    warnings: list[str] = []
    if postgres.status != StageStatus.HEALTHY:
        warnings.append(f"PostgreSQL: {postgres.error or postgres.status}")
    if debezium.status != StageStatus.HEALTHY:
        warnings.append(
            f"Debezium ({debezium.connector_name}): {debezium.error or debezium.connector_state}"
        )
    if kafka.status != StageStatus.HEALTHY:
        warnings.append(f"Kafka: {kafka.error or kafka.status}")
    if consumer.status != StageStatus.HEALTHY:
        warnings.append(f"CDC Consumer: {consumer.message}")
    if warehouse.status != StageStatus.HEALTHY:
        warnings.append(f"ClickHouse: {warehouse.error or warehouse.status}")

    core_statuses = (postgres.status, debezium.status, kafka.status, warehouse.status)
    all_statuses = (*core_statuses, consumer.status)
    if all(st == StageStatus.OFFLINE for st in core_statuses):
        overall = StageStatus.OFFLINE
    elif any(st != StageStatus.HEALTHY for st in all_statuses):
        overall = StageStatus.DEGRADED
    else:
        overall = StageStatus.HEALTHY

    return CDCHealthSnapshot(
        checked_at=checked_at,
        overall_status=overall,
        warnings=warnings,
        postgres=postgres,
        debezium=debezium,
        kafka=kafka,
        consumer=consumer,
        warehouse=warehouse,
    )


def build_parser() -> argparse.ArgumentParser:
    """Build CLI argument parser for `python -m cerbi.cdc.monitor`."""
    parser = argparse.ArgumentParser(
        prog="cerbi.cdc.monitor",
        description="Inspect CERBI real-time CDC pipeline health and Kafka consumer lag.",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_SECONDS,
        help="Timeout in seconds for Debezium and Kafka network probes (default: 3.0).",
    )
    parser.add_argument(
        "--lag-threshold",
        type=int,
        default=DEFAULT_LAG_WARNING_THRESHOLD,
        help="Total Kafka consumer lag above which status degrades (default: 100).",
    )
    parser.add_argument(
        "--group-id",
        type=str,
        default=None,
        help="Override Kafka consumer group ID (defaults to CDC_CONSUMER_GROUP_ID).",
    )
    parser.add_argument(
        "--connector-name",
        type=str,
        default=None,
        help="Override Debezium connector name (defaults to DEBEZIUM_CONNECTOR_NAME).",
    )
    parser.add_argument(
        "--compact",
        action="store_true",
        help="Print single-line JSON instead of indented JSON.",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit with code 1 when overall pipeline status is not HEALTHY.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint printing a JSON CDC health snapshot."""
    args = build_parser().parse_args(argv)
    snapshot = get_cdc_health_snapshot(
        timeout_seconds=args.timeout,
        lag_warning_threshold=args.lag_threshold,
        group_id=args.group_id,
        connector_name=args.connector_name,
    )
    indent = None if args.compact else 2
    print(snapshot.model_dump_json(indent=indent))
    if args.strict and snapshot.overall_status != StageStatus.HEALTHY:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
