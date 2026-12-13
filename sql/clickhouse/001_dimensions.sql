-- 001_dimensions.sql
-- Conformed ClickHouse dimension tables for CERBI analytical star schema.
-- Safe to run multiple times (idempotent).

CREATE DATABASE IF NOT EXISTS analytics;

CREATE TABLE IF NOT EXISTS analytics.dim_geography (
    province_code    LowCardinality(String),
    province_name_en String,
    province_name_kh String DEFAULT '',
    region           LowCardinality(String) DEFAULT '',
    is_national      UInt8 DEFAULT 0,
    updated_at       DateTime64(3, 'UTC') DEFAULT now64(3)
)
ENGINE = ReplacingMergeTree(updated_at)
ORDER BY (province_code);

CREATE TABLE IF NOT EXISTS analytics.dim_sector (
    sector_code     LowCardinality(String),
    isic_section    LowCardinality(String) DEFAULT '',
    sector_name_en  String,
    source_taxonomy LowCardinality(String),
    updated_at      DateTime64(3, 'UTC') DEFAULT now64(3)
)
ENGINE = ReplacingMergeTree(updated_at)
ORDER BY (source_taxonomy, sector_code);

CREATE TABLE IF NOT EXISTS analytics.dim_regulation (
    regulation_id    String,
    title            String,
    short_name       String DEFAULT '',
    category         LowCardinality(String),
    promulgated_date Nullable(Date),
    effective_date   Nullable(Date),
    effective_year   Nullable(UInt16),
    summary          String DEFAULT '',
    source_url       String DEFAULT '',
    status_flag      LowCardinality(String) DEFAULT 'FINAL',
    updated_at       DateTime64(3, 'UTC') DEFAULT now64(3)
)
ENGINE = ReplacingMergeTree(updated_at)
ORDER BY (regulation_id);

CREATE TABLE IF NOT EXISTS analytics.dim_period (
    period_key  LowCardinality(String),
    year        UInt16,
    quarter     Nullable(UInt8),
    period_type LowCardinality(String),
    start_date  Date,
    end_date    Date,
    updated_at  DateTime64(3, 'UTC') DEFAULT now64(3)
)
ENGINE = ReplacingMergeTree(updated_at)
ORDER BY (period_key);
