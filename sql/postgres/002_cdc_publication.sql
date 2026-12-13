-- 002_cdc_publication.sql
-- Configure logical replication identity and scoped Debezium publication.
-- Safe to run multiple times (idempotent).

ALTER TABLE application.client_submission REPLICA IDENTITY FULL;
ALTER TABLE application.explorer_event REPLICA IDENTITY FULL;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_publication WHERE pubname = 'cerbi_cdc_pub'
    ) THEN
        CREATE PUBLICATION cerbi_cdc_pub FOR TABLE
            application.client_submission,
            application.explorer_event;
    ELSE
        ALTER PUBLICATION cerbi_cdc_pub SET TABLE
            application.client_submission,
            application.explorer_event;
    END IF;
END
$$;
