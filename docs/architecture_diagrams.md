# Architecture Diagrams

Visual overview of the Admin batch ETL flow, Client CDC flow, and monitoring status path.

## 1. Overall Architecture (Admin ETL + Client CDC + Monitoring)

```mermaid
flowchart TB
    subgraph Admin["Admin Side (Batch ETL Path)"]
        Sources["5 Official Data Sources (API)"]
        AdminUI["Admin Site Upload"]
        Raw["data/raw (JSON / CSV)"]
        Seed["data/seed (Dimensions)"]
        ETL["etl_pipeline (Extract -> Validate -> Transform -> Validate -> Load)"]
        RunLog[("Postgres: application.pipeline_run")]
    end

    subgraph Client["Client Side (Event / CDC Path)"]
        UI["Streamlit UI"]
        PG[("PostgreSQL")]
        WAL["WAL (Committed flushes only)"]
        Debezium["Debezium Connect (cerbi_cdc_pub: client_submission, explorer_event)"]
        Kafka["Kafka Topics (buffer, isolation, slot advance)"]
        Consumer["CDC Consumer (src/cerbi/cdc/consume.py) - pulls from Kafka"]
    end

    subgraph Warehouse["Data Warehouse"]
        CH[("ClickHouse (dims + facts + analytics.cdc_events)")]
    end

    subgraph Monitoring["CDC Status Page (per-render fetch)"]
        Monitor["src/cerbi/cdc/monitor.py"]
    end

    %% Admin flow
    Sources -->|"extract scripts"| Raw
    AdminUI --> ETL
    Raw --> ETL
    Seed -->|"load dimensions"| CH
    CH -->|"read dimension columns"| ETL
    ETL -->|"log counts per stage"| RunLog
    ETL -->|"load validated data"| CH

    %% Client flow
    UI -->|"upload docs / events"| PG
    PG -->|"flush on commit"| WAL
    WAL -->|"read committed ops (c, u, d, r)"| Debezium
    Debezium -->|"publish key + op + payload"| Kafka
    Consumer -.->|"subscribe & pull"| Kafka
    Consumer -->|"insert full payload to analytics.cdc_events"| CH
    CH -->|"commit offset after insert"| Consumer
    UI -->|"query & visualize"| CH

    %% Monitoring flow
    Monitor -.->|"status"| PG
    Monitor -.->|"status"| Debezium
    Monitor -.->|"status / lag"| Kafka
    Monitor -.->|"gap: needs heartbeat (lag + ingested_at)"| Consumer
    Monitor -.->|"status / ingested_at"| CH
```

## 2. Admin Side: `etl_pipeline` Stages and Logging

```mermaid
flowchart LR
    Src["5 API Sources or Admin Upload"] --> E["Extract to data/raw (JSON/CSV)"]
    Seed["data/seed -> ClickHouse Dims"] -.->|"read dim columns"| T
    E --> V1["Validate (Pandera contract)"]
    V1 --> T["Transform"]
    T --> V2["Validate (warehouse contract)"]
    V2 --> L["Load into ClickHouse"]

    E -.->|"rows_extracted"| Log[("application.pipeline_run")]
    V1 -.->|"rows_validated / rows_rejected"| Log
    V2 -.->|"rows_validated / rows_rejected"| Log
    L -.->|"rows_loaded (ends on success)"| Log

    Err["Error at any stage"] -.->|"field = 0 + console error"| Log
```

## 3. Client Side: CDC Sequence and Durability Guarantees

```mermaid
sequenceDiagram
    actor User
    participant UI as Streamlit UI
    participant PG as PostgreSQL (WAL)
    participant DBZ as Debezium Connect
    participant K as Kafka Topic
    participant C as CDC Consumer (consume.py)
    participant CH as ClickHouse (analytics.cdc_events)

    User->>UI: Upload document / trigger event
    UI->>PG: Write to client_submission / explorer_event
    PG->>PG: Write to WAL & flush on commit
    Note over PG: Rollback or crash before flush = nothing reaches Debezium

    DBZ->>PG: Read committed changes (cerbi_cdc_pub)
    Note over DBZ: op = c (create), u (update), d (delete), r (snapshot read)
    DBZ->>K: Send operation, key, and payload

    loop Pull loop (Kafka does not push)
        C->>K: Poll / pull messages from topic
        K-->>C: Batch of CDC events
        C->>CH: Insert all ops (c, u, d, r) with full payload
        CH-->>C: Insert accepted
        C->>K: Commit Kafka offset (only after CH accepts)
    end

    User->>UI: Request visualization
    UI->>CH: Query updated analytics data
    CH-->>UI: Query results
```

## Key Notes

- **Kafka role** (vs. Debezium Engine directly): isolates Debezium and the CDC consumer, buffers when one side lags, and lets the PostgreSQL replication slot keep advancing.
- **Pull model**: Kafka does not push; the CDC consumer subscribes and pulls from the topic.
- **CDC consumer status gap** (`src/cerbi/cdc/consume.py` and `src/cerbi/cdc/monitor.py`): status fetching for this custom component is not yet implemented. Pairing Kafka consumer-group lag with `ingested_at` in `analytics.cdc_events` distinguishes an idle consumer from a dead one.
