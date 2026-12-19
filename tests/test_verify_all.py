"""Unit tests for the markdown-driven verifier in `scripts/verify_all.py`."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT_PATH = Path(__file__).resolve().parent.parent / "scripts" / "verify_all.py"
TEST_OPTIONS_DOC = Path(__file__).resolve().parent.parent / "docs" / "test_options.md"


def _load_verify_all() -> ModuleType:
    spec = importlib.util.spec_from_file_location("verify_all", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_parse_code_blocks_reads_sections_and_tags() -> None:
    verify = _load_verify_all()
    md = """
# Title

## 1. Offline
```bash verify-offline
echo one
```

## 2. Live
```bash verify
echo two
```

```bash
echo skipped
```
"""
    blocks = verify.parse_code_blocks(md)
    assert [(b.section, b.tag, b.command) for b in blocks] == [
        ("1. Offline", "verify-offline", "echo one"),
        ("2. Live", "verify", "echo two"),
        ("2. Live", None, "echo skipped"),
    ]


def test_run_doc_offline_only_executes_verify_offline_blocks(tmp_path: Path) -> None:
    verify = _load_verify_all()
    doc = tmp_path / "test.md"
    doc.write_text(
        "## A\n```bash verify-offline\necho ok\n```\n"
        "## B\n```bash verify\necho live\n```\n"
        "## C\n```bash\necho manual\n```\n",
        encoding="utf-8",
    )
    executed: list[str] = []

    def fake_runner(block):
        executed.append(block.command)
        return verify.CheckResult(block.section, block.line, "PASS", "ok")

    results = verify.run_doc(doc, offline=True, runner=fake_runner)
    assert executed == ["echo ok"]
    assert [r.status for r in results] == ["PASS", "SKIP", "SKIP"]


def test_run_block_executes_and_reports_failure(tmp_path: Path) -> None:
    verify = _load_verify_all()
    ok = verify.run_block(
        verify.CodeBlock("A", 1, "verify-offline", "echo hello"),
        cwd=tmp_path,
    )
    fail = verify.run_block(
        verify.CodeBlock("B", 2, "verify-offline", "echo boom >&2; exit 3"),
        cwd=tmp_path,
    )
    assert ok.status == "PASS"
    assert fail.status == "FAIL"
    assert "exit 3: boom" in fail.detail


def test_run_block_skips_closing_brace_and_includes_tail(tmp_path: Path) -> None:
    verify = _load_verify_all()
    fail = verify.run_block(
        verify.CodeBlock(
            "Monitor",
            10,
            "verify",
            'printf "{\\n  \\"overall_status\\": \\"DEGRADED\\"\\n}\\n"; exit 1',
        ),
        cwd=tmp_path,
    )
    assert fail.status == "FAIL"
    assert '"overall_status": "DEGRADED"' in fail.detail
    assert not fail.detail.splitlines()[0].endswith(": }")


def test_real_test_options_doc_has_tagged_blocks() -> None:
    verify = _load_verify_all()
    blocks = verify.parse_code_blocks(TEST_OPTIONS_DOC.read_text(encoding="utf-8"))
    tags = {b.tag for b in blocks}
    assert "verify-offline" in tags
    assert "verify" in tags
    # Guard against recursive self-invocation in tagged blocks.
    for block in blocks:
        if block.tag is not None:
            assert "verify_all.py" not in block.command


def test_main_returns_nonzero_when_any_block_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    verify = _load_verify_all()
    monkeypatch.setattr(
        verify,
        "run_doc",
        lambda doc_path, offline=False: [
            verify.CheckResult("A", 1, "PASS", "ok"),
            verify.CheckResult("B", 5, "FAIL", "exit 1"),
        ],
    )
    assert verify.main(["--offline"]) == 1
