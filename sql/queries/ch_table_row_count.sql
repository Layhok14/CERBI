-- ch_table_row_count.sql
-- Deduplicated row count of one warehouse table; database and table names are bound as Identifiers.
SELECT count() AS row_count
FROM {database:Identifier}.{table:Identifier} FINAL;
