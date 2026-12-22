-- pg_update_pipeline_run.sql
-- Update stage row counts, terminal status, and error details for an ETL run.
UPDATE application.pipeline_run
SET
    status = %(status)s,
    rows_extracted = %(rows_extracted)s,
    rows_validated = %(rows_validated)s,
    rows_rejected = %(rows_rejected)s,
    rows_loaded = %(rows_loaded)s,
    finished_at = CASE WHEN %(finished)s THEN NOW() ELSE finished_at END,
    error_message = %(error_message)s
WHERE run_id = %(run_id)s::uuid
RETURNING
    run_id,
    dataset_name,
    status,
    rows_extracted,
    rows_validated,
    rows_rejected,
    rows_loaded,
    started_at,
    finished_at,
    error_message;
