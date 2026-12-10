"""Build and verify an independent copy of an accepted reader on this machine."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

from adapters import ebook_md_repair
from preview.book_export import Reader, copy_reader_file


ROOT = Path(__file__).resolve().parents[1]


def executor() -> str | None:
    return shutil.which("pandoc")


def markdown_structure(pandoc: str, path: Path) -> dict:
    with path.open("rb") as source:
        parsed = subprocess.run(
            [pandoc, "--sandbox", "--from=gfm+tex_math_dollars", "--to=json"],
            stdin=source, capture_output=True, check=True, timeout=60,
        )
    # Soft wrapping can change without changing the rendered prose. Keep hard
    # breaks, raw HTML, literal code, link targets and image nodes intact.
    return json.loads(parsed.stdout, object_hook=lambda node: {"t": "Space"} if node == {"t": "SoftBreak"} else node)


def prepare(reader: Reader, staging: Path, pandoc: str) -> dict:
    original = staging / "original.md"
    digest = copy_reader_file(reader.markdown, original)
    if digest != reader.digest:
        raise OSError("The accepted reader changed")

    bundle = staging / "result"
    bundle.mkdir()
    formatted = bundle / "reader" / "index.md"
    report_path = bundle / "repair-report.json"
    process = subprocess.run(
        [sys.executable, "-m", "adapters.ebook_md_repair", "--mode", "deterministic",
         "--source", str(original), "--output", str(formatted), "--report", str(report_path)],
        cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=120,
    )
    if process.returncode not in (0, 2) or not report_path.is_file():
        raise RuntimeError("The ebook repair adapter did not produce a report")
    repair = json.loads(report_path.read_bytes())
    blockers = list(repair["blockers"])
    asset_hashes = {}
    output_digest = None
    if not blockers:
        output_digest = ebook_md_repair.sha256(formatted)
        if output_digest != repair["output"]["sha256"]:
            raise OSError("The candidate does not match the repair report")
        for relative, source in reader.assets.items():
            asset_hashes[relative] = copy_reader_file(source, formatted.parent / relative)
        if markdown_structure(pandoc, original) != markdown_structure(pandoc, formatted):
            blockers.append("markdown_structure_or_content_changed")

    result = {
        "status": "needs-review" if blockers else "completed", "rules_version": 1,
        "task_id": reader.id, "book": reader.name, "source_sha256": digest,
        "output_sha256": output_digest,
        "asset_hashes": asset_hashes, "blockers": blockers,
    }
    (bundle / "format-validation.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result
