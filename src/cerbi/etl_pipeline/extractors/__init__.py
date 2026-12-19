"""Batch ETL extraction stage."""

from __future__ import annotations

from pathlib import Path

from cerbi.config import DatasetConfig, SourceType
from cerbi.etl_pipeline.errors import ExtractionError
from cerbi.etl_pipeline.extractors.base import BaseExtractor, ExtractResult
from cerbi.etl_pipeline.extractors.csv_loader import CSVLoader
from cerbi.etl_pipeline.extractors.dataef import DataEFExtractor

__all__ = ["BaseExtractor", "CSVLoader", "DataEFExtractor", "ExtractResult", "extract"]


def extract(dataset: DatasetConfig, source_path: Path | None = None) -> ExtractResult:
    """Extract `dataset` from its configured source, or from a local `.csv`/`.json` file."""
    if source_path is None:
        is_csv = dataset.source_type == SourceType.CSV
    else:
        suffix = source_path.suffix.lower()
        if suffix not in {".csv", ".json"}:
            raise ExtractionError(f"Unsupported file type: {source_path.name}")
        is_csv = suffix == ".csv"
    extractor: BaseExtractor = CSVLoader() if is_csv else DataEFExtractor()
    return extractor.extract(dataset, source_path)
