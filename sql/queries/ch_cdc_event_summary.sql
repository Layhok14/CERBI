-- ch_cdc_event_summary.sql
-- Live CDC event counts grouped by source table and operation (deduplicated via FINAL).
SELECT
    table_name,
    op,
    count() AS event_count,
    min(event_ts) AS first_event_ts,
    max(event_ts) AS latest_event_ts,
    max(ingested_at) AS latest_ingested_at
FROM analytics.cdc_events FINAL
GROUP BY table_name, op
ORDER BY table_name ASC, op ASC;
