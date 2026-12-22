-- ch_cdc_throughput.sql
-- CDC events ingested per hour over the last {hours} hours (deduplicated with FINAL).
SELECT
    toStartOfHour(ingested_at) AS bucket,
    count() AS events
FROM analytics.cdc_events FINAL
WHERE ingested_at >= now64(3) - toIntervalHour({hours:UInt32})
GROUP BY bucket
ORDER BY bucket ASC;
