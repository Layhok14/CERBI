-- ch_cdc_simulation_verify.sql
-- Which of the given PostgreSQL row IDs have reached analytics.cdc_events (deduplicated via FINAL).
-- An ID matches when it equals event_id or appears in the raw Debezium payload, so the check
-- works however the CDC consumer derives event_id. {since} only prunes older rows.
SELECT
    matched_id,
    min(ingested_at) AS first_ingested_at,
    count() AS event_rows
FROM (
    SELECT
        arrayJoin(
            arrayFilter(
                row_id -> (event_id = row_id OR position(payload, row_id) > 0),
                {ids:Array(String)}
            )
        ) AS matched_id,
        ingested_at
    FROM analytics.cdc_events FINAL
    WHERE ingested_at >= {since:DateTime64(3, 'UTC')}
)
GROUP BY matched_id
ORDER BY matched_id ASC;
