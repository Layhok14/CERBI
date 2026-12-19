-- 003_regulation_metadata.sql
-- Classification and compliance for the Regulation Explorer (`dim_regulation`)
-- Safe to run multiple times (idempotent). Runs automatically only on a fresh volume.

ALTER TABLE analytics.dim_regulation
    ADD COLUMN IF NOT EXISTS regulation_type LowCardinality(String) DEFAULT '' AFTER category,
    ADD COLUMN IF NOT EXISTS document_ref String DEFAULT '' AFTER regulation_type,
    ADD COLUMN IF NOT EXISTS issuing_body LowCardinality(String) DEFAULT '' AFTER document_ref,
    ADD COLUMN IF NOT EXISTS implementing_body LowCardinality(String) DEFAULT '' AFTER issuing_body,
    ADD COLUMN IF NOT EXISTS compliance_highlights Array(String) DEFAULT [] AFTER summary;