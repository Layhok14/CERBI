-- pg_insert_pipeline_run.sql
-- Record the start of a batch ETL run in PostgreSQL application.pipeline_run.
INSERT INTO application.pipeline_run (
    dataset_name,
    status
)
VALUES (
    %(dataset_name)s,
    %(status)s
)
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
