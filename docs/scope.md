# Scope of this project (v0.1).

## 2 user-side:
- Admin: the one that ingest new datasets into and trigger the workflow.
- Client: regulator, economists, and business owners. They only come and select options to view different graphs, and insights. But the data has to sync and close to real-time that the admin side has input relevant new dataset.

## Flow

### Client (Use the dashboard)
1.  Open the Overview page and inspect the latest available business
    indicators.
2.  Open Business Explorer tab.
3.  Select an indicator like: province or  year range.
4.  Submit the filter or change the controls.
5.  The application sends validated parameters to its query function.
6.  The query function executes parameterized SQL against the analytics
    schema in PostgreSQL.
7.  The application displays the returned data as KPI values, tables, or
    charts.
8.  Open Regulation Explorer tab to inspect curated regulatory records and
    their source links.
9.  They can optionally save the current filter or bookmark a regulation. These
    user-specific records are written to the application schema (OLTP).
**Note**: All data is fetched form the data warehouse. Any interaction in here will not update the data in the data warehouse.

### Admin
1.  Open the Data Management page.
2.  Choose a configured source and select “Run Pipeline”, or upload a
    CSV that follows the documented template.
3.  The application invokes the relevant Python ingestion function.
4.  The pipeline extracts or reads the source data, validates its
    structure and values, transforms it, and loads it into PostgreSQL.
5.  The system records the run status, start/end time, row counts, and
    any error message.
6.  After a successful load, dashboard queries can use the newly
    available data.
7.  The administrator returns to the dashboard to verify the updated
    results.

### Overall Lifecycle
1. Administrator updates source data 
2. ETL validates and transforms 
3. PostgreSQL warehouse is updated
4. Dashboard user selects filters 
5. SQL queries the warehouse 
6. Results are visualized
7. Dashboard user saves a preference 
8. Application schema stores that operational record
