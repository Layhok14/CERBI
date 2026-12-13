-- 003_user_workspace.sql
-- User workspace preferences: saved filter presets and regulation bookmarks.
-- Not part of the CDC publication. Safe to run multiple times (idempotent).

CREATE TABLE IF NOT EXISTS application.saved_filter (
    filter_id    UUID         PRIMARY KEY DEFAULT gen_random_uuid(),
    name         VARCHAR(100) NOT NULL CHECK (char_length(name) > 0),
    dataset_key  VARCHAR(64),
    filters      JSONB        NOT NULL DEFAULT '{}'::jsonb,
    created_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_saved_filter_created_at
    ON application.saved_filter (created_at DESC);


CREATE TABLE IF NOT EXISTS application.bookmark (
    bookmark_id    UUID         PRIMARY KEY DEFAULT gen_random_uuid(),
    regulation_id  VARCHAR(64)  NOT NULL CHECK (char_length(regulation_id) > 0),
    note           TEXT,
    created_at     TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_bookmark_regulation UNIQUE (regulation_id)
);
