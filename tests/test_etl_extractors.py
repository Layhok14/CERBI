"""Offline tests for DataEF pagination, retries, and CSV loading."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import requests

from cerbi.config import DATASET_REGISTRY
from cerbi.etl_pipeline import extractors
from cerbi.etl_pipeline.errors import ExtractionError
from cerbi.etl_pipeline.extractors import CSVLoader, DataEFExtractor

DATASET = DATASET_REGISTRY["enterprise_stock"]
REGULATIONS = DATASET_REGISTRY["regulations"]
SEED_CSV = Path(__file__).resolve().parents[1] / "data" / "seed" / "regulations.csv"


def _response(body, status: int = 200) -> MagicMock:
    content = body if isinstance(body, bytes) else json.dumps(body).encode()
    return MagicMock(status_code=status, content=content)


def _extractor(tmp_path: Path, *responses) -> DataEFExtractor:
    session = MagicMock()
    session.get.side_effect = list(responses)
    return DataEFExtractor(tmp_path, session=session, sleep=MagicMock())


def test_fetches_all_pages_until_total(tmp_path: Path) -> None:
    pages = [{"total": 3, "items": [{"a": 1}, {"a": 2}]}, {"total": 3, "items": [{"a": 3}]}]
    extractor = _extractor(tmp_path, *map(_response, pages))
    result = extractor.extract(DATASET)

    assert result.data["a"].tolist() == [1, 2, 3]
    assert result.rows_extracted == 3
    assert [c.kwargs["params"]["page"] for c in extractor.session.get.call_args_list] == [1, 2]
    assert DATASET.source_id in extractor.session.get.call_args.args[0]
    assert result.raw_path.parent == tmp_path / "enterprise_stock"
    assert json.loads(result.raw_path.read_bytes()) == {"pages": pages}


def test_without_total_reads_until_empty_page(tmp_path: Path) -> None:
    extractor = _extractor(tmp_path, _response([{"a": 1}]), _response([{"a": 2}]), _response([]))
    assert len(extractor.extract(DATASET).data) == 2


@pytest.mark.parametrize(
    ("second_page", "message"),
    [
        (_response({"total": 5, "items": []}), "1 of 5"),
        (_response({"total": 5, "items": [{"a": 1}]}), "same records twice"),
        (_response({"oops": 1}), "keys: \\['oops'\\]"),
    ],
)
def test_incomplete_download_fails_and_keeps_partial_snapshot(
    tmp_path: Path, second_page: MagicMock, message: str
) -> None:
    extractor = _extractor(tmp_path, _response({"total": 5, "items": [{"a": 1}]}), second_page)
    with pytest.raises(ExtractionError, match=message):
        extractor.extract(DATASET)
    assert [p.name.endswith(".partial.json") for p in tmp_path.rglob("*.json")] == [True]


def test_retries_transient_errors_with_backoff(tmp_path: Path) -> None:
    extractor = _extractor(
        tmp_path,
        requests.Timeout("slow"),
        _response(b"", 503),
        _response({"total": 1, "data": [{}]}),
    )
    assert extractor.extract(DATASET).rows_extracted == 1
    assert [c.args[0] for c in extractor.sleep.call_args_list] == [1, 2]


def test_gives_up_after_max_attempts(tmp_path: Path) -> None:
    extractor = _extractor(tmp_path, *[_response(b"", 500)] * 4)
    with pytest.raises(ExtractionError, match="after 4 attempts: HTTP 500"):
        extractor.extract(DATASET)


@pytest.mark.parametrize(
    ("response", "message"),
    [(_response(b"<html>", 403), "HTTP 403"), (_response(b"<html>", 200), "not JSON")],
)
def test_block_page_is_not_retried(tmp_path: Path, response: MagicMock, message: str) -> None:
    extractor = _extractor(tmp_path, response)
    with pytest.raises(ExtractionError, match=message):
        extractor.extract(DATASET)
    assert extractor.session.get.call_count == 1


def test_saved_json_and_snapshot_can_be_replayed(tmp_path: Path) -> None:
    saved = tmp_path / "saved.json"
    saved.write_text('{"pages": [[{"a": 1}], [{"a": 2}]]}', encoding="utf-8")
    result = DataEFExtractor(tmp_path / "raw").extract(DATASET, saved)
    assert result.data["a"].tolist() == [1, 2]
    assert result.raw_path.read_bytes() == saved.read_bytes()

    saved.write_text('{"total": 9, "items": [{"a": 1}]}', encoding="utf-8")
    with pytest.raises(ExtractionError, match="1 of 9"):
        DataEFExtractor(tmp_path / "raw").extract(DATASET, saved)


def test_csv_loader_reads_seed_and_archives_exact_copy(tmp_path: Path) -> None:
    result = CSVLoader(tmp_path).extract(REGULATIONS, SEED_CSV)
    assert result.rows_extracted == 4
    assert result.raw_path.read_bytes() == SEED_CSV.read_bytes()


def test_csv_loader_handles_bom_khmer_and_blank_cells(tmp_path: Path) -> None:
    path = tmp_path / "upload.csv"
    path.write_bytes("\ufeffprovince,total\nភ្នំពេញ,\n".encode())
    data = CSVLoader(tmp_path / "raw").extract(DATASET, path).data
    assert data.to_dict("records") == [{"province": "ភ្នំពេញ", "total": None}]


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"", "header"),
        (b"a,a\n1,2\n", "header"),
        (b"a,b\n1,2,3\n", "line 2: expected 2 fields, got 3"),
        (b'a,b\n"1,2\n', "not a valid CSV"),
        (b"a\n\xff\n", "not UTF-8"),
    ],
)
def test_csv_loader_rejects_malformed_files(tmp_path: Path, content: bytes, message: str) -> None:
    path = tmp_path / "bad.csv"
    path.write_bytes(content)
    with pytest.raises(ExtractionError, match=message):
        CSVLoader(tmp_path / "raw").extract(DATASET, path)


def test_extract_rejects_missing_and_unsupported_files(tmp_path: Path) -> None:
    with pytest.raises(ExtractionError, match="Cannot read"):
        CSVLoader(tmp_path).extract(DATASET, tmp_path / "missing.csv")
    with pytest.raises(ExtractionError, match="Unsupported file type"):
        extractors.extract(DATASET, tmp_path / "data.xlsx")
