# Data Pipeline Architecture

## Cambodia Business Activity Explorer

**Document status:** MVP architecture\
**Last updated:** 12 December 2026

## 1. Purpose and scope

This document describes how data moves through the Cambodia Business
Activity Explorer: from public sources and administrator uploads,
through extraction, validation, transformation, and PostgreSQL storage,
to the public dashboard.

The MVP is a small, manually triggered batch-processing system. It is
designed for a single application deployment and a modest data volume.
It does not require Kafka, Kubernetes, distributed storage, or
distributed computation.

The architecture should remain modular so that additional datasets and
ingestion methods can be added without rewriting the existing
application.

## 2. Initial data sources

The MVP uses two structured DataEF datasets and one curated regulatory
dataset.

  ---------------------------------------------------------------------------------------------------------------------------------------------------
  Dataset           Source                                                                                  Initial coverage / use  Ingestion method
  ----------------- --------------------------------------------------------------------------------------- ----------------------- -----------------
  New Business      [DataEF                                                                                 Dataset identified as   Python API
  Registration      API](https://data.mef.gov.kh/api/v1/public-datasets/pd_688aee7f79fe4d000707d9b0/json)   covering 2022--2024;    extraction
                                                                                                            business-registration   
                                                                                                            activity over time      

  Total Enterprises [DataEF                                                                                 Dataset identified as   Python API
  and Companies by  API](https://data.mef.gov.kh/api/v1/public-datasets/pd_67e4cddddbc953000126f566/json)   covering 2024;          extraction
  Province                                                                                                  provincial              
                                                                                                            enterprise/company      
                                                                                                            counts                  

  Regulatory        [Open Development Cambodia](https://opendevelopmentcambodia.net/)                       Selected Cambodian      Curated CSV
  Information                                                                                               regulatory records      maintained by the
                                                                                                            relevant to the         project
                                                                                                            business environment    
  ---------------------------------------------------------------------------------------------------------------------------------------------------

**Source inspection requirement:** The stated coverage is based on the
initial project inventory. Before implementation, inspect the live API
responses and source documentation to confirm field names, definitions,
units, geographic coverage, reporting periods, pagination, update
frequency, and licensing or reuse conditions. Do not assume that the API
response fields match the names used in this document.

For the regulatory dataset, the team should curate a small, manageable
set of records for the prototype. Store at least the title, regulation
type, issuing body, relevant dates, short description, original source
URL, and date the record was reviewed. Distinguish publication,
promulgation, and effective dates where the source provides them. Do not
infer legal status from a title alone.

### 2.1 Dataset grain and interpretation

Keep datasets with different grains in separate analytical tables.

-   **New business registrations:** A flow measure. Its grain must be
    confirmed from the source; it may be a reporting period and
    geographic unit, possibly with additional categories.
-   **Total enterprises and companies:** A stock/count measure at the
    geographic and reporting-period level supplied by the source.
-   **Regulatory records:** One row per curated regulation or regulatory
    document.

Registration counts and enterprise counts are not interchangeable. A
registration flow does not directly measure the total number of active
businesses or overall economic growth. Do not combine them into one
measure or join them at an incompatible grain.

Missing observations must remain missing unless the source explicitly
defines them as zero. Provincial coverage and reporting-period
differences must be visible to users.

## 3. End-to-end pipeline

The MVP pipeline follows this sequence:

``` text
DataEF APIs ───────────────┐
                          ├─> Extract
Admin CSV upload ─────────┤
                          │
Curated regulation CSV ───┘
          |
          v
Raw file storage
          |
          v
Schema and data-quality validation
          |
          v
Transformation and normalization
          |
          v
PostgreSQL staging schema
          |
          v
Transactional, idempotent load
          |
          v
PostgreSQL analytics schema
          |
          v
Streamlit application queries
          |
          v
Plotly charts, KPIs, and tables
```

### 3.1 Extraction

**Tools:** Python, Requests, Pandas.

-   Retrieve DataEF datasets through their public JSON API endpoints.
-   Handle pagination using the API's documented pagination parameters.
-   Check HTTP status codes, timeouts, and response structure.
-   Support administrator CSV uploads only for documented templates.
-   Read the curated regulation CSV as a project-managed input.
-   Record the source URL or upload identity and retrieval timestamp.

Extraction should be implemented as source-specific connectors that
return a consistent internal result, rather than embedding API calls
inside Streamlit page code.

### 3.2 Raw storage

**Tool:** Local filesystem.

Preserve the original API response or uploaded file before
transformation. Use a predictable structure, for example:

``` text
data/
  raw/
    dataef_new_business_registration/
      2026-12-12T120000Z.json
    dataef_enterprises_by_province/
      2026-12-12T120000Z.json
    regulations/
      regulations_2026-12-12.csv
```

Use unique run identifiers or timestamps to avoid overwriting previous
extracts. Raw files should be treated as immutable inputs. Do not store
secrets or unnecessary personal information in raw files.

### 3.3 Validation

**Tools:** Python, Pandas, explicit validation functions.

Validate before publishing data to analytical tables:

-   Required columns and expected data types.
-   Valid reporting periods and geographic values.
-   Numeric fields that should be non-negative, where appropriate.
-   Missing values in required fields.
-   Duplicate records according to a dataset-specific business key.
-   Unexpected categories or schema changes.
-   Basic plausibility checks and row-count changes.

Separate accepted and rejected records where practical. Record rejection
counts and reasons. A validation failure should stop the production load
rather than silently publish invalid data.

Do not automatically convert missing values to zero, remove unusual
observations, or guess changed column meanings.

### 3.4 Transformation

**Tools:** Python and Pandas.

Apply documented, reproducible transformations, such as:

-   Normalize column names and data types.
-   Parse dates and reporting periods.
-   Standardize geographic labels using a controlled mapping.
-   Normalize category labels where definitions are known.
-   Preserve source values when normalization could lose information.
-   Add source identifiers, retrieval timestamps, and pipeline version
    metadata.

Transformations must respect each dataset's grain and meaning. Keep
dataset-specific transformation logic separate from shared utility
functions.

### 3.5 Staging

**Tool:** PostgreSQL `staging` schema.

Load validated intermediate records into staging tables before updating
the analytical tables. Staging provides a boundary between processing
and publication and makes it easier to inspect failed or rejected runs.

The staging schema is an implementation layer; it is not the public
dashboard's data source.

### 3.6 Loading and publication

**Tool:** PostgreSQL, SQL transactions.

Load accepted records into the `analytics` schema using dataset-specific
keys and upsert or replace strategies appropriate to the source.

-   Use transactions so a failed load does not leave production tables
    partially updated.
-   Make ingestion idempotent: rerunning the same source extract should
    not create duplicate records.
-   Preserve historical observations when the source provides history.
-   Record which pipeline run produced or updated the data.
-   Publish data only after validation succeeds.

The precise upsert key and update strategy must be defined after
inspecting each source's actual grain and fields. Do not assume a key
before source profiling.

## 4. PostgreSQL organization

Use one PostgreSQL instance with three logical schemas.

  -----------------------------------------------------------------------------------
  Schema                  Responsibility          Example objects
  ----------------------- ----------------------- -----------------------------------
  `staging`               Validated intermediate  `stg_new_business_registration`,
                          data awaiting           `stg_enterprises_by_province`,
                          publication             `stg_regulation`

  `analytics`             Cleaned datasets used   `fact_new_business_registration`,
                          for analysis and        `fact_enterprises_by_province`,
                          visualization           `regulation_event`, optional
                                                  province dimension and views

  `application`           Operational application `pipeline_run`, optional
                          and pipeline metadata   `dataset_source`, optional saved
                                                  filters/bookmarks
  -----------------------------------------------------------------------------------

These table names are proposed names, not verified source schemas. Final
columns, types, primary keys, and constraints must be decided after
source inspection.

Keep the two business datasets in separate fact tables because they
represent different measures and may have different grains. Store
regulation records separately from quantitative business facts.

The Streamlit server accesses PostgreSQL through server-side Python
code. The browser must never connect directly to the database.

## 5. Client and administrator data flows

### 5.1 Public client flow

1.  A user opens the overview or an explorer page.
2.  The user selects available filters, such as province, indicator, or
    reporting period.
3.  Streamlit validates the filter values.
4.  Server-side application logic executes parameterized SQL against
    `analytics`.
5.  Query results are displayed as KPIs, charts, or tables using Plotly
    and Streamlit.

Public users query already processed data. Changing dashboard filters
does not trigger ingestion or modify source data.

### 5.2 Administrator flow

1.  An administrator opens Data Management.
2.  The administrator selects a configured dataset and triggers its
    pipeline, or uploads a supported CSV.
3.  The application invokes the relevant backend pipeline service.
4.  The pipeline extracts, preserves, validates, transforms, stages, and
    loads the data.
5.  The pipeline records its status and processing metrics in
    `application.pipeline_run`.
6.  After a successful load, subsequent client queries can retrieve the
    updated analytical data.

The admin interface should call a pipeline service rather than contain
extraction or transformation logic itself. Administrative actions should
be restricted to authorized users. If full authentication is outside the
MVP, document that limitation and do not expose the admin interface as a
secured production service.

## 6. Pipeline observability and provenance

**MVP tools:** Python logging and PostgreSQL metadata tables.

For each run, record at least:

-   Run ID and pipeline/dataset name.
-   Source identifier and source URL, where applicable.
-   Start time, finish time, duration, and status.
-   Rows extracted, validated, rejected, and loaded.
-   Error summary and failed stage.
-   Source file name or checksum, where available.
-   Pipeline/code version.

Use structured logs where practical. Do not expose stack traces,
credentials, or sensitive internal details in the public interface.

Data lineage should allow a dashboard result to be traced to its
analytical table, pipeline run, source extract, and transformation
version. For the MVP, run metadata and preserved raw files provide a
lightweight lineage mechanism.

## 7. Reliability and failure handling

The pipeline should follow these rules:

1.  Preserve raw inputs before processing.
2.  Validate before loading production analytical tables.
3.  Use dataset-specific keys to prevent duplicates.
4.  Use database transactions for publication.
5.  Keep the last successful analytical data available if a new run
    fails.
6.  Record failed runs and actionable error messages.
7.  Make a run safely repeatable where possible.

For larger loads, use a temporary table or run-specific staging table
and publish only after validation. Avoid deleting the last valid dataset
before a replacement has passed validation.

## 8. Tools by pipeline stage

  -----------------------------------------------------------------------
  Stage                   MVP tool                Purpose
  ----------------------- ----------------------- -----------------------
  API extraction          Python Requests         Retrieve DataEF JSON

  File ingestion          Streamlit upload +      Accept supported CSV
                          Pandas                  files

  Raw storage             Local filesystem        Preserve original
                                                  inputs

  Validation              Python / Pandas         Schema and quality
                                                  checks

  Transformation          Python / Pandas         Normalize and prepare
                                                  records

  Staging and warehouse   PostgreSQL              Store intermediate and
                                                  analytical data

  Loading                 SQL transactions /      Publish data safely and
                          upsert                  idempotently

  Application             Streamlit               Client and admin
                                                  interfaces

  Visualization           Plotly                  Charts and interactive
                                                  plots

  Observability           Python logging +        Run history, metrics,
                          PostgreSQL              and errors

  Version control         Git                     Track pipeline and
                                                  application changes
  -----------------------------------------------------------------------

## 9. Expansion path

The architecture should support future growth through modular connectors
and pipeline interfaces. Add capabilities when workload or operational
requirements justify them.

  -----------------------------------------------------------------------
  Future capability       Possible technology     When it becomes useful
  ----------------------- ----------------------- -----------------------
  More source connectors  Python connector        Additional APIs, files,
                          modules, API clients    or databases are
                                                  introduced

  Scheduled ingestion and Prefect or Airflow      Multiple dependent
  retries                                         pipelines need
                                                  scheduling, retries,
                                                  and backfills

  Containerized           Docker                  Consistent development
  deployment                                      and deployment
                                                  environments are needed

  Distributed event       Kafka                   Continuous streams and
  ingestion                                       multiple independent
                                                  consumers are required

  Distributed compute     Spark or similar        Data volume or
                                                  transformations exceed
                                                  single-machine capacity

  Object storage / data   S3-compatible storage   Raw data volume,
  lake                    or cloud object storage retention, or multiple
                                                  processing systems
                                                  justify it

  Container orchestration Kubernetes              Multiple
                                                  services/workers need
                                                  coordinated deployment,
                                                  scaling, and recovery

  Centralized metrics and Prometheus and Grafana  Operational monitoring
  dashboards                                      needs exceed database
                                                  run history and logs

  LLM/agent-assisted      LLM APIs or agent       Unstructured documents
  processing              workflows               need classification or
                                                  metadata extraction
  -----------------------------------------------------------------------

### 9.1 Multi-source ingestion

For a future system with 10 or more sources, each source should have an
independent connector and dataset-specific configuration. Shared
pipeline stages should handle common concerns such as run tracking,
validation interfaces, retries, and publication.

New sources should not require changes to unrelated connectors or client
pages. Dataset metadata should describe source identity, schema/version,
update method, and destination.

### 9.2 LLM or agent-assisted processing

LLMs or agents may eventually assist with unstructured source discovery,
document classification, field extraction, or metadata enrichment. They
must not directly write unverified outputs into trusted analytical
tables.

Use a controlled flow:

``` text
Source document
    -> LLM/agent extraction or classification
    -> Structured candidate output
    -> Deterministic schema and quality validation
    -> Human review when uncertain or consequential
    -> Approved staging data
    -> Analytics publication
```

Retain source references and distinguish machine-generated fields from
verified source facts. Log model/version and review status where
relevant.

### 9.3 Distributed infrastructure

Do not introduce Kafka, Spark, Kubernetes, or distributed storage in the
MVP. Reassess them using measurable requirements such as ingestion
frequency, data volume, processing duration, concurrency, availability,
and recovery objectives. A modular single-machine pipeline is the
initial design, not a claim that distributed processing will never be
needed.

## 10. Data governance and ethical use

-   Record source attribution, retrieval date, and applicable licensing
    or reuse conditions.
-   Prefer aggregated business statistics and avoid collecting personal
    data that is not necessary.
-   Document coverage gaps, reporting changes, missingness, and
    potential geographic bias.
-   Do not present registration counts as active-business counts or as a
    direct measure of economic growth.
-   Do not claim that a regulation caused a change in business activity
    based only on temporal coincidence.
-   Preserve links to original regulatory sources and represent dates
    accurately.
-   Clearly communicate limitations in the interface and documentation.

## 11. MVP implementation boundary

The MVP includes:

-   The two DataEF API datasets and a small curated regulation CSV.
-   Manual batch ingestion and supported CSV upload.
-   Local raw-data preservation.
-   Python/Pandas validation and transformation.
-   PostgreSQL staging, analytics, and application schemas.
-   Idempotent, transactional loading.
-   Basic run logs, metrics, and provenance.
-   Streamlit client and admin interfaces.

The MVP excludes Kafka, Kubernetes, distributed storage/compute,
automated multi-source orchestration, production-grade centralized
monitoring, and autonomous LLM ingestion. These remain documented
expansion options.

## 12. Implementation checklist

-   [ ] Inspect and document actual source schemas and coverage.
-   [ ] Define dataset grain, keys, and transformation rules.
-   [ ] Implement source connectors and raw-data preservation.
-   [ ] Implement validation and rejection reporting.
-   [ ] Create PostgreSQL schemas and migrations.
-   [ ] Implement staging and transactional, idempotent loading.
-   [ ] Record pipeline runs, row counts, errors, and provenance.
-   [ ] Connect the admin interface to the pipeline service.
-   [ ] Connect client pages to analytics queries.
-   [ ] Test successful runs, repeated runs, invalid inputs, and failed
    loads.
-   [ ] Document source limitations and data governance considerations.
