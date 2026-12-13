-- ch_sector_enterprises.sql
-- Registered enterprises by NSSF sector joined to dim_sector (deduplicated via FINAL).
SELECT
    f.period_key,
    f.year,
    f.sector_code,
    coalesce(nullIf(s.sector_name_en, ''), f.sector_code) AS sector_name_en,
    s.isic_section,
    f.registered_enterprises,
    f.unit,
    f.status_flag,
    f.source_dataset,
    f.updated_at
FROM analytics.fact_sector_enterprises AS f FINAL
LEFT JOIN analytics.dim_sector AS s FINAL
    ON f.sector_code = s.sector_code
   AND s.source_taxonomy = 'NSSF'
WHERE ({year:UInt16} = 0 OR f.year = {year:UInt16})
  AND ({sector_code:String} = '' OR f.sector_code = {sector_code:String})
ORDER BY f.year DESC, f.registered_enterprises DESC NULLS LAST, f.sector_code ASC;
