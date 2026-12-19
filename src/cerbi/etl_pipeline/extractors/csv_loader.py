"""CSV extractor for curated seed files and admin uploads."""

from __future__ import annotations

import csv
import io
from pathlib import Path

import pandas as pd

from cerbi.config import DatasetConfig, SourceType, settings
from cerbi.etl_pipeline.errors import ExtractionError
from cerbi.etl_pipeline.extractors.base import BaseExtractor, ExtractResult, read_local_file


class CSVLoader(BaseExtractor):
    """Read a UTF-8 CSV as text; type parsing belongs to validation."""

    def extract(self, dataset: DatasetConfig, source_path: Path | None = None) -> ExtractResult:
        if source_path is None:
            if dataset.source_type != SourceType.CSV:
                raise ExtractionError(f"{dataset.key} has no default CSV; pass a file path")
            source_path = settings.seed_data_dir / dataset.source_id

        content = read_local_file(source_path)
        raw_path = self.archive(dataset.key, content, "csv")
        return ExtractResult(_parse_csv(content, source_path.name), raw_path)


def _parse_csv(content: bytes, name: str) -> pd.DataFrame:
    try:
        # utf-8-sig drops the BOM Excel adds before the first header.
        text = content.decode("utf-8-sig")
        reader = csv.reader(io.StringIO(text, newline=""), strict=True)
        header = [column.strip() for column in next(reader, [])]
        if not header or not all(header) or len(set(header)) != len(header):
            raise ExtractionError(f"{name} needs a header row with unique, non-empty names")
        rows = []
        for row in reader:
            if not row:
                continue
            if len(row) != len(header):
                raise ExtractionError(
                    f"{name} line {reader.line_num}: expected {len(header)} fields, got {len(row)}"
                )
            rows.append([value if value.strip() else None for value in row])
    except UnicodeDecodeError as exc:
        raise ExtractionError(f"{name} is not UTF-8: {exc}") from exc
    except csv.Error as exc:
        raise ExtractionError(f"{name} is not a valid CSV: {exc}") from exc
    return pd.DataFrame(rows, columns=header, dtype=object)
