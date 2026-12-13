-- 001_init_oltp.sql
-- Transactional PostgreSQL 17 schema for CERBI client submissions, telemetry, and ETL logs.
-- Safe to run multiple times (idempotent).

CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE SCHEMA IF NOT EXISTS application;

CREATE TABLE IF NOT EXISTS application.client_submission (
    submission_id    UUID         PRIMARY KEY DEFAULT gen_random_uuid(),
    province_code    VARCHAR(16)  NOT NULL CHECK (char_length(province_code) > 0),
    isic_section     VARCHAR(16),
    reporting_period VARCHAR(16)  NOT NULL CHECK (char_length(reporting_period) > 0),
    submission_type  VARCHAR(32)  NOT NULL CHECK (
        submission_type IN ('registration_update', 'activity_report', 'regulatory_feedback')
    ),
    business_count   INTEGER      CHECK (business_count IS NULL OR business_count >= 0),
    notes            TEXT,
    source_channel   VARCHAR(32)  NOT NULL DEFAULT 'web_ui' CHECK (
        source_channel IN ('web_ui', 'api', 'simulator')
    ),
    created_at       TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at       TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_client_submission_province_period
    ON application.client_submission (province_code, reporting_period);

CREATE INDEX IF NOT EXISTS idx_client_submission_created_at
    ON application.client_submission (created_at DESC);


CREATE TABLE IF NOT EXISTS application.explorer_event (
    event_id         UUID         PRIMARY KEY DEFAULT gen_random_uuid(),
    event_type       VARCHAR(32)  NOT NULL CHECK (
        event_type IN ('filter_query', 'indicator_view', 'regulation_bookmark', 'csv_export')
    ),
    dataset_key      VARCHAR(64),
    province_code    VARCHAR(16),
    isic_section     VARCHAR(16),
    reporting_period VARCHAR(16),
    filters          JSONB        NOT NULL DEFAULT '{}'::jsonb,
    event_ts         TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_explorer_event_type_ts
    ON application.explorer_event (event_type, event_ts DESC);

CREATE INDEX IF NOT EXISTS idx_explorer_event_dataset
    ON application.explorer_event (dataset_key);


CREATE TABLE IF NOT EXISTS application.pipeline_run (
    run_id          UUID         PRIMARY KEY DEFAULT gen_random_uuid(),
    dataset_name    VARCHAR(64)  NOT NULL CHECK (char_length(dataset_name) > 0),
    status          VARCHAR(16)  NOT NULL CHECK (
        status IN ('RUNNING', 'SUCCESS', 'FAILED', 'PARTIAL')
    ),
    rows_extracted  INTEGER      NOT NULL DEFAULT 0 CHECK (rows_extracted >= 0),
    rows_validated  INTEGER      NOT NULL DEFAULT 0 CHECK (rows_validated >= 0),
    rows_rejected   INTEGER      NOT NULL DEFAULT 0 CHECK (rows_rejected >= 0),
    rows_loaded     INTEGER      NOT NULL DEFAULT 0 CHECK (rows_loaded >= 0),
    started_at      TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    finished_at     TIMESTAMPTZ,
    error_message   TEXT,
    CONSTRAINT chk_pipeline_run_timestamps
        CHECK (finished_at IS NULL OR finished_at >= started_at)
);

CREATE INDEX IF NOT EXISTS idx_pipeline_run_dataset_started
    ON application.pipeline_run (dataset_name, started_at DESC);

CREATE INDEX IF NOT EXISTS idx_pipeline_run_status
    ON application.pipeline_run (status);
