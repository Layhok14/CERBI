"""Batch ETL load stage."""

from cerbi.etl_pipeline.loaders.clickhouse import load

__all__ = ["load"]
