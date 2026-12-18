-- ch_dim_sector.sql
-- Current dim_sector keys used by batch ETL key mapping (deduplicated via FINAL).
SELECT sector_code, sector_name_en, source_taxonomy
FROM analytics.dim_sector FINAL
ORDER BY source_taxonomy, sector_code;
