-- ch_dim_period.sql
-- Current dim_period keys used by batch ETL key mapping (deduplicated via FINAL).
SELECT period_key
FROM analytics.dim_period FINAL
ORDER BY period_key;
