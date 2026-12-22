-- ch_table_freshness.sql
-- Row count and newest `updated_at` of one warehouse table for the Admin Data Management page.
SELECT
    count() AS row_count,
    max(updated_at) AS last_updated
FROM {database:Identifier}.{table:Identifier} FINAL;
