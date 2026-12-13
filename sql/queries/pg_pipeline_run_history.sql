-- pg_pipeline_run_history.sql
-- Fetch recent batch ETL pipeline execution logs for the Admin Data Management view.
SELECT
    run_id,
    dataset_name,
    status,
    rows_extracted,
    rows_validated,
    rows_rejected,
    rows_loaded,
    started_at,
    finished_at,
    error_message
FROM application.pipeline_run
WHERE (%(dataset_name)s::text IS NULL OR dataset_name = %(dataset_name)s::text)
ORDER BY started_at DESC
LIMIT %(limit)s;
