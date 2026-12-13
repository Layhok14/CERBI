-- pg_insert_client_submission.sql
-- Insert a validated business activity / compliance report into PostgreSQL OLTP.
INSERT INTO application.client_submission (
    province_code,
    isic_section,
    reporting_period,
    submission_type,
    business_count,
    notes,
    source_channel
)
VALUES (
    %(province_code)s,
    %(isic_section)s,
    %(reporting_period)s,
    %(submission_type)s,
    %(business_count)s,
    %(notes)s,
    %(source_channel)s
)
RETURNING
    submission_id,
    province_code,
    isic_section,
    reporting_period,
    submission_type,
    business_count,
    notes,
    source_channel,
    created_at,
    updated_at;
