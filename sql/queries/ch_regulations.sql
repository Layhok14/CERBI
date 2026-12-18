-- ch_regulations.sql
-- Curated Cambodian regulations timeline (deduplicated via FINAL).
-- Optional filters use empty-means-all semantics:
--   {regulation_types} / {issuing_bodies}: lower-cased values; [] returns every row.
--   {keyword}: case-insensitive substring match on title, short name, and summary; '' returns every row.
SELECT
    regulation_id,
    title,
    short_name,
    category,
    regulation_type,
    document_ref,
    issuing_body,
    implementing_body,
    promulgated_date,
    effective_date,
    effective_year,
    summary,
    compliance_highlights,
    source_url,
    status_flag,
    updated_at
FROM analytics.dim_regulation FINAL
WHERE (
        effective_year IS NULL
        OR (effective_year >= {start_year:UInt16} AND effective_year <= {end_year:UInt16})
    )
    AND (
        empty({regulation_types:Array(String)})
        OR has({regulation_types:Array(String)}, lowerUTF8(toString(regulation_type)))
    )
    AND (
        empty({issuing_bodies:Array(String)})
        OR has({issuing_bodies:Array(String)}, lowerUTF8(toString(issuing_body)))
    )
    AND (
        {keyword:String} = ''
        OR positionCaseInsensitiveUTF8(title, {keyword:String}) > 0
        OR positionCaseInsensitiveUTF8(short_name, {keyword:String}) > 0
        OR positionCaseInsensitiveUTF8(summary, {keyword:String}) > 0
    )
ORDER BY effective_date ASC NULLS LAST, regulation_id ASC;
