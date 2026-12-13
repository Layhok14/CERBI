-- ch_overview_kpis.sql
-- Deduplicated overview KPI summary across official fact tables, regulations, and live CDC events.
SELECT
    (
        SELECT sum(new_registrations)
        FROM analytics.fact_business_registrations FINAL
        WHERE year = (SELECT max(year) FROM analytics.fact_business_registrations FINAL)
    ) AS latest_new_registrations,
    (
        SELECT max(year)
        FROM analytics.fact_business_registrations FINAL
    ) AS latest_registration_year,
    (
        SELECT sum(total_enterprises)
        FROM analytics.fact_enterprise_stock FINAL
        WHERE year = (SELECT max(year) FROM analytics.fact_enterprise_stock FINAL)
    ) AS latest_total_enterprises,
    (
        SELECT count()
        FROM analytics.fact_enterprise_stock FINAL
        WHERE year = (SELECT max(year) FROM analytics.fact_enterprise_stock FINAL)
    ) AS covered_provinces,
    (
        SELECT sum(registered_enterprises)
        FROM analytics.fact_sector_enterprises FINAL
    ) AS nssf_sector_enterprises,
    (
        SELECT sum(approved_projects)
        FROM analytics.fact_fdi_projects FINAL
    ) AS approved_fdi_projects,
    (
        SELECT sum(investment_usd_millions)
        FROM analytics.fact_fdi_projects FINAL
    ) AS total_fdi_usd_millions,
    (
        SELECT count()
        FROM analytics.dim_regulation FINAL
    ) AS regulation_count,
    (
        SELECT count()
        FROM analytics.cdc_events FINAL
    ) AS cdc_event_count,
    (
        SELECT if(count() = 0, NULL, max(event_ts))
        FROM analytics.cdc_events FINAL
    ) AS latest_cdc_event_ts;
