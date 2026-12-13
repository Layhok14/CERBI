-- ch_enterprise_stock_by_province.sql
-- Enterprise stock counts by province joined to dim_geography (deduplicated via FINAL).
SELECT
    f.period_key,
    f.year,
    f.province_code,
    g.province_name_en,
    g.province_name_kh,
    g.region,
    f.total_enterprises,
    f.unit,
    f.status_flag,
    f.source_dataset,
    f.updated_at
FROM analytics.fact_enterprise_stock AS f FINAL
LEFT JOIN analytics.dim_geography AS g FINAL
    ON f.province_code = g.province_code
WHERE ({year:UInt16} = 0 OR f.year = {year:UInt16})
  AND ({province_code:String} = '' OR f.province_code = {province_code:String})
ORDER BY f.year DESC, f.total_enterprises DESC NULLS LAST, f.province_code ASC;
