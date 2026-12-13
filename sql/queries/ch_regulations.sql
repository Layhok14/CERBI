-- ch_regulations.sql
-- Curated Cambodian business laws timeline (deduplicated via FINAL).
SELECT
    regulation_id,
    title,
    short_name,
    category,
    promulgated_date,
    effective_date,
    effective_year,
    summary,
    source_url,
    status_flag,
    updated_at
FROM analytics.dim_regulation FINAL
WHERE (effective_year IS NULL)
   OR (effective_year >= {start_year:UInt16} AND effective_year <= {end_year:UInt16})
ORDER BY effective_date ASC NULLS LAST, regulation_id ASC;
