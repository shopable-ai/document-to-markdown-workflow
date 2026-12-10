from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile

import pytest


CLI = Path(__file__).resolve().parents[1] / "adapters" / "repair_mineru_tables.py"
pytestmark = pytest.mark.skipif(shutil.which("pandoc") is None, reason="requires Pandoc")
FENCE = chr(96) * 3
BBOX = [0.1, 0.2, 0.8, 0.9]
FALLBACK = "甲   乙\n左   右"
CODE = f"{FENCE}\n{FALLBACK}\n{FENCE}"
FENCED_CROP = "images/page_9_table_2.jpg"
IMAGE_CROP = "images/abc123.png"
FIGURE = "images/figure.png"
ORPHAN = "images/page_99_table_2.jpg"


def run_cli(archive: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(CLI), "--archive", str(archive), *args],
        capture_output=True, text=True, timeout=20,
    )


def build_zip(root: Path, markdown: str, table_specs: list[tuple], extra=()) -> Path:
    path = root / "raw.zip"
    structured, middle = [], []
    for index, asset, content, body in table_specs:
        table = {"type": "table", "bbox": BBOX}
        structured.append({"page_idx": index, "blocks": [{**table, "image_source": asset, "content": content}]})
        middle.append({"page_idx": index, "blocks": [{**table, "content": [
            {"type": "table_body", "image_path": asset, "content": body},
        ]}]})
    with ZipFile(path, "w") as archive:
        archive.writestr("markdown.md", markdown.encode())
        archive.writestr("structured_content.json", json.dumps({"pages": structured}))
        archive.writestr("middle_json.json", json.dumps({"pages": middle}))
        for asset in {item[1] for item in table_specs} | set(extra):
            archive.writestr(asset, b"fixture asset")
    return path


def run_apply(archive: Path, inventory: dict, targets: dict, output: Path, *, archive_hash=None) -> subprocess.CompletedProcess[str]:
    source = archive.with_suffix(".pdf")
    source.write_bytes(b"%PDF-1.7\nfixture")
    review = archive.with_suffix(".json")
    review.write_text(json.dumps({
        "archive_sha256": archive_hash or inventory["archive_sha256"],
        "source_pdf_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "reviewer": "Fixture reviewer",
        "tables": [
            {"asset": item["asset"], "physical_page": item["physical_page"], "raw_lines": item["raw_lines"],
             "verified_from": "same-page-visual", "rows": targets[item["asset"]]}
            for item in inventory["tables"] if item["asset"] in targets
        ],
    }))
    return run_cli(archive, "apply", "--source-pdf", str(source), "--review", str(review), "--output", str(output))


def test_replaces_reviewed_code_and_standalone_image_preserving_other_content(tmp_path: Path) -> None:
    retained = f"---\n\n![Diagram]({FIGURE})\n\n{FENCE}python\nprint(1)\n{FENCE}\n"
    markdown = f"# Example\n\n{CODE}\n\n![]({IMAGE_CROP})\n\n{retained}".replace("\n", "\r\n")
    archive = build_zip(tmp_path, markdown, [
        (9, FENCED_CROP, CODE, FALLBACK), (19, IMAGE_CROP, "", ""),
    ], extra=[FIGURE])
    before = archive.read_bytes()
    scan = run_cli(archive, "scan")
    assert scan.returncode == 0, scan.stderr
    inventory = json.loads(scan.stdout)
    assert inventory["filename_candidates"] == [FENCED_CROP]
    assert inventory["counts"] == {"review_required": 2}
    assert [(t["physical_page"], t["format"]) for t in inventory["tables"]] == [(10, "fenced"), (20, "image")]
    targets = {
        FENCED_CROP: [["甲", "乙"], ["左", "右"]],
        IMAGE_CROP: [["*字面*|列", "值"], ["[文] <字> & \\ 代码", "https://example.test/a/b"]],
    }
    output = tmp_path / "draft.md"
    apply = run_apply(archive, inventory, targets, output)
    assert apply.returncode == 0, apply.stderr
    report = json.loads(apply.stdout)
    assert report["status"] == "draft-ready"
    assert report["counts"] == {"replaced": 2}
    assert report["draft_image_paths"] == [FIGURE]
    draft = output.read_bytes()
    assert draft.endswith(retained.replace("\n", "\r\n").encode())
    assert draft.count(b"\n") == draft.count(b"\r\n")
    assert archive.read_bytes() == before
    assert run_apply(archive, inventory, targets, output).returncode == 2
    assert output.read_bytes() == draft


def test_unresolved_candidates_stay_in_the_draft_and_block_completion(tmp_path: Path) -> None:
    image = f"![Required label]({IMAGE_CROP})"
    archive = build_zip(tmp_path, f"{CODE}\n\n{image}\n\n![]({ORPHAN})\n", [
        (9, FENCED_CROP, CODE, FALLBACK), (19, IMAGE_CROP, image, ""),
    ], extra=[ORPHAN])
    inventory = json.loads(run_cli(archive, "scan").stdout)
    assert inventory["counts"] == {"review_required": 1, "needs-review": 2}
    output = tmp_path / "draft.md"
    targets = {FENCED_CROP: [["甲", "乙"], ["左", "右"]]}
    assert run_apply(archive, inventory, targets, output, archive_hash="stale").returncode == 2
    assert not output.exists()
    apply = run_apply(archive, inventory, targets, output)
    assert apply.returncode == 1, apply.stderr
    assert json.loads(apply.stdout)["draft_image_paths"] == [IMAGE_CROP, ORPHAN]
    assert output.read_text().endswith(f"{image}\n\n![]({ORPHAN})\n")


@pytest.mark.parametrize(("tail", "body"), [(f"\nText\n\n{CODE}\n", FALLBACK), ("", "different content")])
def test_ambiguous_or_conflicting_code_is_never_selected(tmp_path: Path, tail: str, body: str) -> None:
    archive = build_zip(tmp_path, f"{CODE}\n{tail}", [(9, FENCED_CROP, CODE, body)])
    audit = run_cli(archive, "scan")
    assert audit.returncode == 0, audit.stderr
    assert json.loads(audit.stdout)["counts"] == {"needs-review": 1}


def test_publication_requires_passed_verification_of_the_exact_inputs(tmp_path: Path) -> None:
    archive = build_zip(tmp_path, f"{CODE}\n", [(9, FENCED_CROP, CODE, FALLBACK)])
    inventory = json.loads(run_cli(archive, "scan").stdout)
    draft = tmp_path / "draft.md"
    applied = run_apply(archive, inventory, {FENCED_CROP: [["甲", "乙"], ["左", "右"]]}, draft)
    assert applied.returncode == 0, applied.stderr
    source = archive.with_suffix(".pdf")
    verification = tmp_path / "independent.json"
    fingerprints = {
        "source_pdf": hashlib.sha256(source.read_bytes()).hexdigest(),
        "raw_zip": inventory["archive_sha256"],
        "reader_markdown": hashlib.sha256(draft.read_bytes()).hexdigest(),
    }
    reader = tmp_path / "reader"
    cli = ("publish", "--source-pdf", str(source), "--markdown", str(draft),
           "--verification", str(verification), "--reader-dir", str(reader))
    verification.write_text(json.dumps({"status": "needs-review", "sha256": fingerprints}))
    assert run_cli(archive, *cli).returncode == 2
    independent_pass = {"status": "passed", "sha256": fingerprints}
    verification.write_text(json.dumps(independent_pass))
    original = draft.read_bytes()
    draft.write_bytes(original.replace("左".encode(), "错".encode()))
    assert run_cli(archive, *cli).returncode == 2
    assert not reader.exists()
    draft.write_bytes(original)
    result = run_cli(archive, *cli)
    assert result.returncode == 0, result.stderr
    assert (reader / "markdown.md").read_bytes() == original
    assert json.loads(result.stdout)["archive_only_image_count"] == 1


def test_scan_and_apply_tolerate_unescaped_prose_image_syntax(tmp_path: Path) -> None:
    prose = "Converts `<img>` tags into Markdown images:![alt](src).\n\n"
    archive = build_zip(tmp_path, f"# Guide\n\n{prose}{CODE}\n", [(9, FENCED_CROP, CODE, FALLBACK)])
    scan = run_cli(archive, "scan")
    assert scan.returncode == 0, scan.stderr
    inventory = json.loads(scan.stdout)
    assert inventory["markdown_image_paths"] == []
    draft = tmp_path / "draft.md"
    apply = run_apply(archive, inventory, {FENCED_CROP: [["甲", "乙"], ["左", "右"]]}, draft)
    assert apply.returncode == 0, apply.stderr
    assert "![alt](src)" in draft.read_text(encoding="utf-8")
