"""Parse and execute tagged bash code blocks from `docs/test_options.md`.

Fence tags:
- ```` ```bash verify-offline ````: safe to run without Docker services.
- ```` ```bash verify ````: safe to run against live Docker services.
- Plain ```` ```bash ````: skipped (interactive, blocking, or mutating commands).
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DOC = REPO_ROOT / "docs" / "test_options.md"

Tag = Literal["verify-offline", "verify"]
Status = Literal["PASS", "FAIL", "SKIP"]

_HEADING_RE = re.compile(r"^(#{2,3})\s+(.*)$")
_FENCE_START_RE = re.compile(r"^```bash(?:\s+(verify-offline|verify))?\s*$")
_FENCE_END_RE = re.compile(r"^```\s*$")


@dataclass(frozen=True)
class CodeBlock:
    """A single bash code block extracted from a markdown file."""

    section: str
    line: int
    tag: Tag | None
    command: str


@dataclass(frozen=True)
class CheckResult:
    """Outcome of running (or skipping) one markdown code block."""

    section: str
    line: int
    status: Status
    detail: str
    elapsed_s: float = 0.0


def parse_code_blocks(markdown: str) -> list[CodeBlock]:
    """Extract all ```` ```bash ```` blocks and their enclosing heading/tag."""
    blocks: list[CodeBlock] = []
    section = "top"
    in_fence = False
    fence_line = 0
    fence_tag: Tag | None = None
    buf: list[str] = []

    for lineno, raw_line in enumerate(markdown.splitlines(), start=1):
        if not in_fence:
            heading = _HEADING_RE.match(raw_line)
            if heading:
                section = heading.group(2).strip()
                continue
            start = _FENCE_START_RE.match(raw_line)
            if start:
                in_fence = True
                fence_line = lineno
                fence_tag = start.group(1)  # type: ignore[assignment]
                buf = []
        elif _FENCE_END_RE.match(raw_line):
            command = "\n".join(buf).strip()
            if command:
                blocks.append(
                    CodeBlock(section=section, line=fence_line, tag=fence_tag, command=command)
                )
            in_fence = False
            fence_tag = None
            buf = []
        else:
            buf.append(raw_line)

    return blocks


def _last_error_line(text: str, *, max_len: int = 160) -> str:
    lines = [
        line.strip()
        for line in text.splitlines()
        if line.strip() and line.strip() not in {"}", "]", ")"}
    ]
    if not lines:
        return "failed with no output"
    line = lines[-1]
    return line if len(line) <= max_len else f"{line[: max_len - 3]}..."


def _format_failure_detail(returncode: int, output: str) -> str:
    summary = f"exit {returncode}: {_last_error_line(output)}"
    non_empty = [line.rstrip() for line in output.splitlines() if line.strip()]
    if len(non_empty) <= 1:
        return summary
    tail = "\n".join(f"       {line}" for line in non_empty[-12:])
    return f"{summary}\n{tail}"


def run_block(block: CodeBlock, *, cwd: Path = REPO_ROOT, timeout: int = 180) -> CheckResult:
    """Execute a code block via bash and capture pass/fail status without raising."""
    start = time.monotonic()
    try:
        proc = subprocess.run(
            ["bash", "-euo", "pipefail", "-c", block.command],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return CheckResult(
            section=block.section,
            line=block.line,
            status="FAIL",
            detail=f"timed out after {timeout}s",
            elapsed_s=time.monotonic() - start,
        )
    elapsed = time.monotonic() - start
    if proc.returncode == 0:
        return CheckResult(
            section=block.section,
            line=block.line,
            status="PASS",
            detail="ok",
            elapsed_s=elapsed,
        )
    output = f"{proc.stderr}\n{proc.stdout}"
    return CheckResult(
        section=block.section,
        line=block.line,
        status="FAIL",
        detail=_format_failure_detail(proc.returncode, output),
        elapsed_s=elapsed,
    )


def run_doc(
    doc_path: Path = DEFAULT_DOC,
    *,
    offline: bool = False,
    runner: object | None = None,
) -> list[CheckResult]:
    """Run all tagged bash blocks from `doc_path` without stopping on the first failure."""
    blocks = parse_code_blocks(doc_path.read_text(encoding="utf-8"))
    exec_fn = runner if callable(runner) else run_block
    results: list[CheckResult] = []

    for block in blocks:
        if block.tag is None:
            res = CheckResult(block.section, block.line, "SKIP", "untagged bash block")
        elif offline and block.tag != "verify-offline":
            res = CheckResult(block.section, block.line, "SKIP", "live check (--offline)")
        else:
            res = exec_fn(block)
        results.append(res)
        if res.status != "SKIP":
            print(
                f"[{res.status:4s}] L{res.line:<4d} {res.section} "
                f"({res.elapsed_s:.1f}s) — {res.detail}"
            )
    return results


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run tagged ```bash verify-offline / verify blocks from docs/test_options.md."
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Run only ```bash verify-offline blocks.",
    )
    parser.add_argument(
        "--file",
        type=Path,
        default=DEFAULT_DOC,
        help=f"Markdown file to parse (default: {DEFAULT_DOC.relative_to(REPO_ROOT)}).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    results = run_doc(args.file, offline=args.offline)
    passed = sum(1 for r in results if r.status == "PASS")
    failed = [r for r in results if r.status == "FAIL"]
    skipped = sum(1 for r in results if r.status == "SKIP")
    print(f"\nSummary: {passed} passed, {len(failed)} failed, {skipped} skipped.")
    if failed:
        print("Failed blocks: " + ", ".join(f"L{r.line} ({r.section})" for r in failed))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
