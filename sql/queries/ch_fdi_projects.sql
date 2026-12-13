-- ch_fdi_projects.sql
-- Approved FDI projects and investment volume by sector (deduplicated via FINAL).
SELECT
    f.period_key,
    f.year,
    f.sector_code,
    coalesce(nullIf(s.sector_name_en, ''), f.sector_code) AS sector_name_en,
    s.isic_section,
    f.approved_projects,
    f.investment_usd_millions,
    f.unit,
    f.status_flag,
    f.source_dataset,
    f.updated_at
FROM analytics.fact_fdi_projects AS f FINAL
LEFT JOIN analytics.dim_sector AS s FINAL
    ON f.sector_code = s.sector_code
WHERE ({year:UInt16} = 0 OR f.year = {year:UInt16})
  AND ({sector_code:String} = '' OR f.sector_code = {sector_code:String})
ORDER BY f.year DESC, f.period_key ASC, f.approved_projects DESC NULLS LAST;
