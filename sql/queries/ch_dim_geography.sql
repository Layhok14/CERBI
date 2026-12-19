-- ch_dim_geography.sql
-- Current dim_geography keys used by batch ETL key mapping (deduplicated via FINAL).
SELECT province_code, province_name_en, province_name_kh
FROM analytics.dim_geography FINAL
ORDER BY province_code;
