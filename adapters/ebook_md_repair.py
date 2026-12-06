#!/usr/bin/env python3
"""Standalone ebook Markdown repair entrypoint with immutable input and output guards.

This is an orchestration adapter, not a new repair engine. Semantic repair is delegated
to the repository's existing markdown_post_merge_formatter/model router.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

from adapters.markdown_post_merge_formatter import format_run_root

IMAGE_RE = re.compile(r"!\[[^\]]*\]\(([^)]+)\)")
FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def image_references(markdown: str) -> list[str]:
    """Return complete image reference strings in source order, including duplicates."""
    return [match.group(0) for match in IMAGE_RE.finditer(markdown)]


def preflight(markdown: str) -> dict[str, Any]:
    lines = markdown.splitlines()
    headings: list[dict[str, Any]] = []
    fenced = False
    fence_token = ""
    unclosed_fence = False
    for number, line in enumerate(lines, 1):
        fence = FENCE_RE.match(line)
        if fence:
            token = fence.group(1)
            if not fenced:
                fenced, fence_token = True, token[0]
            elif token[0] == fence_token:
                fenced = False
            continue
        if not fenced:
            match = HEADING_RE.match(line)
            if match:
                headings.append({"line": number, "level": len(match.group(1)), "text": match.group(2)})
    unclosed_fence = fenced
    levels = [item["level"] for item in headings]
    return {
        "line_count": len(lines),
        "character_count": len(markdown),
        "h1_count": sum(level == 1 for level in levels),
        "heading_count": len(headings),
        "heading_jump_lines": [
            headings[i]["line"] for i in range(1, len(headings))
            if headings[i]["level"] > headings[i - 1]["level"] + 1
        ],
        "unclosed_code_fence": unclosed_fence,
        "image_reference_count": len(image_references(markdown)),
        "image_references": image_references(markdown),
        "table_line_count": sum(1 for line in lines if line.strip().startswith("|")),
    }


def run(source: Path, destination: Path, report_path: Path, *, mode: str, config: Path | None) -> dict[str, Any]:
    source = source.expanduser().resolve(strict=True)
    destination = destination.expanduser().resolve()
    report_path = report_path.expanduser().resolve()
    if source.suffix.lower() != ".md" or not source.is_file():
        raise ValueError("input must be an explicitly selected .md file")
    if destination == source or report_path == source or report_path == destination:
        raise ValueError("source, output, and report paths must be distinct")
    if destination.exists():
        raise FileExistsError(f"refusing to overwrite existing output: {destination}")
    original = source.read_text(encoding="utf-8")
    before = preflight(original)
    source_hash = sha256(source)

    with tempfile.TemporaryDirectory(prefix="ebook-md-repair-") as temp:
        root = Path(temp)
        staged_source = root / "source.md"
        staged_output = root / "repaired.md"
        staged_source.write_text(original, encoding="utf-8")
        formatter_report = format_run_root(
            run_root=root / "run",
            source=staged_source,
            destination=staged_output,
            mode=mode,
            config_path=config,
        )
        repaired = staged_output.read_text(encoding="utf-8")
        after = preflight(repaired)
        blockers: list[str] = []
        if not repaired.strip():
            blockers.append("empty_output")
        if after["h1_count"] != 1:
            blockers.append("output_must_have_exactly_one_h1")
        if before["image_references"] != after["image_references"]:
            blockers.append("image_reference_sequence_changed")
        if before["unclosed_code_fence"] != after["unclosed_code_fence"] or after["unclosed_code_fence"]:
            blockers.append("code_fence_integrity_failed")
        if len(repaired) < max(1, int(len(original) * 0.80)):
            blockers.append("possible_body_truncation_over_20_percent")
        if sha256(source) != source_hash:
            blockers.append("source_changed_during_repair")

        result: dict[str, Any] = {
            "schemaVersion": "ebook-md-repair-report/1.0",
            "productId": "ebook-md-repair",
            "status": "needs-review" if blockers else "passed",
            "source": {"name": source.name, "sha256": source_hash, "bytes": source.stat().st_size},
            "output": {"name": destination.name, "sha256": hashlib.sha256(repaired.encode()).hexdigest(),
                       "bytes": len(repaired.encode("utf-8"))},
            "mode": mode,
            "formatter": formatter_report,
            "preflightBefore": before,
            "preflightAfter": after,
            "blockers": blockers,
            "source_overwritten": False,
        }
        if not blockers:
            destination.parent.mkdir(parents=True, exist_ok=True)
            staged_final = destination.with_name(f".{destination.name}.staged")
            staged_final.write_text(repaired, encoding="utf-8")
            staged_final.replace(destination)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--mode", choices=("model-required", "model-optional", "deterministic"), default="model-required")
    parser.add_argument("--config", type=Path)
    args = parser.parse_args()
    result = run(args.source, args.output, args.report, mode=args.mode, config=args.config)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "passed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
