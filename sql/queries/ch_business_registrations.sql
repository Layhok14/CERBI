-- ch_business_registrations.sql
-- Annual new business registrations flow time series (deduplicated via FINAL).
SELECT
    period_key,
    year,
    new_registrations,
    unit,
    status_flag,
    source_dataset,
    updated_at
FROM analytics.fact_business_registrations FINAL
WHERE year >= {start_year:UInt16}
  AND year <= {end_year:UInt16}
ORDER BY year ASC;
