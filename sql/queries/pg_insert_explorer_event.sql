-- pg_insert_explorer_event.sql
-- Append a client filter query, indicator view, or bookmark telemetry event.
INSERT INTO application.explorer_event (
    event_type,
    dataset_key,
    province_code,
    isic_section,
    reporting_period,
    filters
)
VALUES (
    %(event_type)s,
    %(dataset_key)s,
    %(province_code)s,
    %(isic_section)s,
    %(reporting_period)s,
    %(filters)s::jsonb
)
RETURNING
    event_id,
    event_type,
    dataset_key,
    province_code,
    isic_section,
    reporting_period,
    filters,
    event_ts;
