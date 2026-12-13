-- 002_facts_and_cdc.sql
-- Grain-separated fact tables and deduplicated real-time CDC event table.
-- Safe to run multiple times (idempotent).

CREATE TABLE IF NOT EXISTS analytics.fact_business_registrations (
    period_key        LowCardinality(String),
    year              UInt16,
    new_registrations Nullable(UInt64),
    unit              LowCardinality(String) DEFAULT 'businesses',
    status_flag       LowCardinality(String) DEFAULT 'FINAL',
    source_dataset    LowCardinality(String) DEFAULT 'pd_688aee7f79fe4d000707d9b0',
    updated_at        DateTime64(3, 'UTC') DEFAULT now64(3)
)
ENGINE = ReplacingMergeTree(updated_at)
PARTITION BY year
ORDER BY (period_key);

CREATE TABLE IF NOT EXISTS analytics.fact_enterprise_stock (
    period_key        LowCardinality(String),
    year              UInt16,
    province_code     LowCardinality(String),
    total_enterprises Nullable(UInt64),
    unit              LowCardinality(String) DEFAULT 'enterprises',
    status_flag       LowCardinality(String) DEFAULT 'FINAL',
    source_dataset    LowCardinality(String) DEFAULT 'pd_67e4cddddbc953000126f566',
    updated_at        DateTime64(3, 'UTC') DEFAULT now64(3)
)
ENGINE = ReplacingMergeTree(updated_at)
PARTITION BY year
ORDER BY (province_code, period_key);

CREATE TABLE IF NOT EXISTS analytics.fact_sector_enterprises (
    period_key             LowCardinality(String),
    year                   UInt16,
    sector_code            LowCardinality(String),
    registered_enterprises Nullable(UInt64),
    unit                   LowCardinality(String) DEFAULT 'enterprises',
    status_flag            LowCardinality(String) DEFAULT 'FINAL',
    source_dataset         LowCardinality(String) DEFAULT 'pd_67a5872666a35300013bf9c0',
    updated_at             DateTime64(3, 'UTC') DEFAULT now64(3)
)
ENGINE = ReplacingMergeTree(updated_at)
PARTITION BY year
ORDER BY (sector_code, period_key);

CREATE TABLE IF NOT EXISTS analytics.fact_fdi_projects (
    period_key              LowCardinality(String),
    year                    UInt16,
    sector_code             LowCardinality(String),
    approved_projects       Nullable(UInt64),
    investment_usd_millions Nullable(Float64),
    unit                    LowCardinality(String) DEFAULT 'projects',
    status_flag             LowCardinality(String) DEFAULT 'FINAL',
    source_dataset          LowCardinality(String) DEFAULT 'pd_67726a4693d4f00001fc5770',
    updated_at              DateTime64(3, 'UTC') DEFAULT now64(3)
)
ENGINE = ReplacingMergeTree(updated_at)
PARTITION BY year
ORDER BY (sector_code, period_key);

CREATE TABLE IF NOT EXISTS analytics.cdc_events (
    event_id        String,
    op              LowCardinality(String),
    table_name      LowCardinality(String),
    province_code   LowCardinality(String) DEFAULT '',
    event_ts        DateTime64(3, 'UTC'),
    kafka_topic     LowCardinality(String),
    kafka_partition Int32 DEFAULT 0,
    kafka_offset    Int64 DEFAULT 0,
    payload         String,
    ingested_at     DateTime64(3, 'UTC') DEFAULT now64(3)
)
ENGINE = ReplacingMergeTree(ingested_at)
PARTITION BY toYYYYMM(event_ts)
ORDER BY (table_name, province_code, event_ts, event_id);
