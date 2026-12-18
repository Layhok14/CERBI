"""Paginated DataEF JSON extractor with retries."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pandas as pd
import requests

from cerbi.config import DatasetConfig, settings
from cerbi.etl_pipeline.errors import ExtractionError
from cerbi.etl_pipeline.extractors.base import BaseExtractor, ExtractResult, read_local_file

PAGE_SIZE = 100
MAX_PAGES = 1000
MAX_ATTEMPTS = 4
TIMEOUT_SECONDS = (5, 30)
RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})

# The response envelope is not confirmed: DataEF blocked scripted access on 2026-12-17.
# A shape outside these keys raises an error that lists the keys received.
RECORD_KEYS = ("items", "data", "results", "records")
TOTAL_KEYS = ("total", "total_items", "total_records")


def parse_page(body: Any) -> tuple[list[dict[str, Any]], int | None]:
    """Return the records of one page and the total record count when the API reports it."""
    if isinstance(body, list):
        records, total = body, None
    elif isinstance(body, dict):
        records = next((body[k] for k in RECORD_KEYS if isinstance(body.get(k), list)), None)
        if records is None:
            raise ExtractionError(f"No record list in DataEF response; keys: {sorted(body)}")
        total = next((body[k] for k in TOTAL_KEYS if type(body.get(k)) is int), None)
    else:
        raise ExtractionError(f"Unexpected DataEF response type: {type(body).__name__}")
    if not all(isinstance(record, dict) for record in records):
        raise ExtractionError("DataEF records must be JSON objects")
    return records, total


class DataEFExtractor(BaseExtractor):
    """Fetch every page of a DataEF dataset, or read a saved JSON response."""

    def __init__(
        self,
        raw_dir: Path | None = None,
        *,
        session: requests.Session | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        super().__init__(raw_dir)
        self.session = session if session is not None else requests.Session()
        self.sleep = sleep

    def extract(self, dataset: DatasetConfig, source_path: Path | None = None) -> ExtractResult:
        if source_path is not None:
            return self._extract_file(dataset, source_path)

        url = f"{settings.dataef_base_url.rstrip('/')}/{dataset.source_id}/json"
        bodies: list[bytes] = []
        records: list[dict[str, Any]] = []
        previous: list[dict[str, Any]] | None = None
        try:
            for page in range(1, MAX_PAGES + 1):
                content, body = self._fetch(url, page)
                bodies.append(content)
                page_records, total = parse_page(body)
                if page_records and page_records == previous:
                    raise ExtractionError(f"DataEF returned the same records twice (page {page})")
                records.extend(page_records)
                previous = page_records
                if total is not None and len(records) >= total:
                    break
                # A short page is not proof of the end: the server may cap `page_size`.
                if not page_records:
                    if total is not None:
                        raise ExtractionError(f"DataEF returned {len(records)} of {total} records")
                    break
            else:
                raise ExtractionError(f"DataEF pagination exceeded {MAX_PAGES} pages")
        except ExtractionError:
            if bodies:
                self.archive(dataset.key, _join_pages(bodies), "partial.json")
            raise

        raw_path = self.archive(dataset.key, _join_pages(bodies), "json")
        return ExtractResult(pd.DataFrame(records, dtype=object), raw_path)

    def _extract_file(self, dataset: DatasetConfig, source_path: Path) -> ExtractResult:
        """Read one saved API response or a multi-page snapshot written by this class."""
        content = read_local_file(source_path)
        raw_path = self.archive(dataset.key, content, "json")
        try:
            body = json.loads(content.decode("utf-8-sig"))
        except ValueError as exc:
            raise ExtractionError(f"{source_path.name} is not valid UTF-8 JSON: {exc}") from exc

        is_snapshot = isinstance(body, dict) and isinstance(body.get("pages"), list)
        records: list[dict[str, Any]] = []
        total: int | None = None
        for page in body["pages"] if is_snapshot else [body]:
            page_records, page_total = parse_page(page)
            records.extend(page_records)
            total = page_total if page_total is not None else total
        if total is not None and len(records) < total:
            raise ExtractionError(f"{source_path.name} holds {len(records)} of {total} records")
        return ExtractResult(pd.DataFrame(records, dtype=object), raw_path)

    def _fetch(self, url: str, page: int) -> tuple[bytes, Any]:
        """GET one page, retrying only network errors, 429, and 5xx."""
        problem = ""
        for attempt in range(MAX_ATTEMPTS):
            if attempt:
                self.sleep(2 ** (attempt - 1))
            try:
                response = self.session.get(
                    url,
                    params={"page": page, "page_size": PAGE_SIZE},
                    timeout=TIMEOUT_SECONDS,
                )
            except (requests.Timeout, requests.ConnectionError) as exc:
                problem = str(exc) or type(exc).__name__
                continue
            if response.status_code in RETRY_STATUSES:
                problem = f"HTTP {response.status_code}"
                continue
            if response.status_code != 200:
                raise ExtractionError(
                    f"DataEF refused page {page} with HTTP {response.status_code} ({url})"
                )
            try:
                return response.content, json.loads(response.content.decode("utf-8-sig"))
            except ValueError as exc:
                raise ExtractionError(f"DataEF page {page} is not JSON ({url})") from exc
        raise ExtractionError(
            f"DataEF page {page} failed after {MAX_ATTEMPTS} attempts: {problem} ({url})"
        )


def _join_pages(bodies: list[bytes]) -> bytes:
    """Wrap original page bodies in one JSON document without re-serializing them."""
    return b'{"pages":[' + b",".join(b.removeprefix(b"\xef\xbb\xbf") for b in bodies) + b"]}"
