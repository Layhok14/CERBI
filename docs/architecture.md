# How the folder and files are structured in this project 
## directories-only description.
```
.
├── data # Data from runtime (admin side, no user side data will be saved here.)
│   ├── raw # the json/csv files from the 5 dataset files we defined or from admin side upload.
│   └── seed # for reference lookup. since raw/ will not be shared via github, this is to ensures reproducibility when others seed and create `data/raw`.
├── docs # documentation.
├── infra # configuration of each data tools.
│   ├── debezium
│   ├── kafka
│   └── postgres
├── scripts # for simulation of many client requests when demo.
├── sql # sql scripts act as function definition to each tool (will be used in the src/db).  
│   ├── clickhouse
│   ├── postgres
│   └── queries
├── src # core implementation
│   └── cerbi # I created this to make sure than import is obvious that it is user-defined not built-in. Ex: `import cerbi.db.sth` not just `import db.sth`
│       ├── cdc # monitor data flow for client upload data workflow (client side).
│       ├── db # modules calling specific sql expressions from `sql/`.
│       ├── etl_pipeline # for admin-side maintanence(admin upload and the 5 dataset files). 
│       │   ├── extractors # Extract data from the admin upload.
│       │   ├── loaders # load to cloud warehouse(clickhouse)
│       │   ├── transformers # transform extracted data to load.
│       │   └── validators # checking of transformation after extract and before load.
│       └── ui
│           └── pages # each page is one files.
└── tests # testing of each module with pytest.
    └── fixtures  # static dummy data to be used for testing scripts.
```

