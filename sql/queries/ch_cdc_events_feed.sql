-- ch_cdc_events_feed.sql
-- Recent deduplicated real-time Debezium change events (deduplicated via FINAL).
SELECT
    event_id,
    op,
    table_name,
    province_code,
    event_ts,
    kafka_topic,
    kafka_partition,
    kafka_offset,
    payload,
    ingested_at
FROM analytics.cdc_events FINAL
WHERE ({table_name:String} = '' OR table_name = {table_name:String})
  AND ({province_code:String} = '' OR province_code = {province_code:String})
ORDER BY event_ts DESC
LIMIT {limit:UInt32};
