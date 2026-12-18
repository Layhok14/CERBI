"""Shared extractor interface and immutable raw snapshot storage."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd

from cerbi.config import DatasetConfig, settings
from cerbi.etl_pipeline.errors import ExtractionError

MAX_FILE_BYTES = 10 * 1024 * 1024


@dataclass(frozen=True)
class ExtractResult:
    """Raw records plus the location of their untouched snapshot."""

    data: pd.DataFrame
    raw_path: Path

    @property
    def rows_extracted(self) -> int:
        return len(self.data)


class BaseExtractor(ABC):
    """Read one dataset and archive its raw content before anything else happens."""

    def __init__(self, raw_dir: Path | None = None) -> None:
        self.raw_dir = raw_dir if raw_dir is not None else settings.raw_data_dir

    @abstractmethod
    def extract(self, dataset: DatasetConfig, source_path: Path | None = None) -> ExtractResult:
        """Return the raw records of `dataset`, optionally from a local file."""

    def archive(self, dataset_key: str, content: bytes, suffix: str) -> Path:
        """Write `content` unmodified to `<raw_dir>/<dataset>/<UTC timestamp>.<suffix>`.

        The path never uses an uploaded file name. Basic ISO 8601 (no colons) keeps the
        name valid on Windows, and mode `xb` refuses to overwrite an existing snapshot.
        """
        directory = self.raw_dir / dataset_key
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{datetime.now(UTC):%Y%m%dT%H%M%S.%fZ}.{suffix}"
        with path.open("xb") as fh:
            fh.write(content)
        return path


def read_local_file(path: Path) -> bytes:
    """Read a local source file, enforcing the upload size limit."""
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            raise ExtractionError(f"{path.name} is larger than {MAX_FILE_BYTES} bytes")
        return path.read_bytes()
    except OSError as exc:
        raise ExtractionError(f"Cannot read {path}: {exc}") from exc
