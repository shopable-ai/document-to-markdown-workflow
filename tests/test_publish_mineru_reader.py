from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile

import pytest


CLI = Path(__file__).resolve().parents[1] / "adapters" / "publish_mineru_reader.py"
pytestmark = pytest.mark.skipif(shutil.which("pandoc") is None, reason="requires Pandoc")


def run_publisher(archive: Path, output: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(CLI), "--archive", str(archive), "--reader-dir", str(output), *args],
        capture_output=True, text=True, check=False, timeout=20,
    )


def test_publishes_only_referenced_images_and_keeps_code_as_text(tmp_path: Path) -> None:
    archive_path = tmp_path / "original.zip"
    markdown = b"""# Sample

~~~python
print('example')
![Example syntax](images/code.png)
~~~

![An illustration](images/figure%20one.jpg) ![By label][ref]

[ref]: images/nested/referenced.png

<img src="images/html.jpg" alt="diagram">

[Open the image](images/link.svg)

<!-- <img src="images/comment.jpg"> -->
"""
    expected = {"images/figure one.jpg", "images/nested/referenced.png", "images/html.jpg", "images/link.svg"}
    with ZipFile(archive_path, "w") as archive:
        archive.writestr("markdown.md", markdown)
        archive.writestr("structured_content.json", '{"code": "images/code.png"}')
        for name in expected | {"images/code.png", "images/table.jpg", "images/comment.jpg"}:
            archive.writestr(name, name.encode())
    original = archive_path.read_bytes()

    output = tmp_path / "reader"
    result = run_publisher(archive_path, output, "--name", "读者.md")
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["image_count"] == 4
    assert report["archive_only_image_count"] == 3
    assert set(report["images"]) == expected
    assert (output / "读者.md").read_bytes() == markdown
    assert {item.relative_to(output).as_posix() for item in output.rglob("*") if item.is_file()} == expected | {"读者.md"}
    assert all((output / name).read_bytes() == name.encode() for name in expected)
    assert archive_path.read_bytes() == original

    rerun = run_publisher(archive_path, output)
    assert rerun.returncode == 2
    assert (output / "读者.md").read_bytes() == markdown


def test_corrected_markdown_requires_explicit_review_for_each_added_asset(tmp_path: Path) -> None:
    archive_path = tmp_path / "original.zip"
    with ZipFile(archive_path, "w") as archive:
        archive.writestr("markdown.md", "![table](images/table.jpg)\n")
        archive.writestr("images/table.jpg", b"table")
        archive.writestr("images/dialogue.jpg", b"dialogue")

    output = tmp_path / "reader"
    draft = tmp_path / "draft.md"
    draft.write_text("| Header |\n| --- |\n| Content |\n\n![dialogue](images/dialogue.jpg)\n\n![contents](images/contents.jpg)\n")
    (tmp_path / "images").mkdir()
    (tmp_path / "images/contents.jpg").write_bytes(b"contents")

    result = run_publisher(archive_path, output, "--markdown", str(draft))
    assert result.returncode == 2
    assert "require individual review" in result.stderr
    assert not output.exists()

    result = run_publisher(
        archive_path, output, "--markdown", str(draft),
        "--reviewed-image", "images/dialogue.jpg", "PDF page 37: speaker icons",
        "--reviewed-image", "images/contents.jpg", "PDF page 22: column reading order",
    )
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["image_count"] == 2
    assert report["archive_only_image_count"] == 1
    assert [(review["path"], review["source"]) for review in report["reviewed_supplements"]] == [
        ("images/contents.jpg", "draft"), ("images/dialogue.jpg", "archive"),
    ]
    assert (output / "markdown.md").read_bytes() == draft.read_bytes()
    assert not (output / "images/table.jpg").exists()


@pytest.mark.parametrize("target", ["images/missing.jpg", "%2e%2e/outside.jpg"])
def test_does_not_publish_a_broken_or_escaping_image_reference(tmp_path: Path, target: str) -> None:
    archive_path = tmp_path / "original.zip"
    with ZipFile(archive_path, "w") as archive:
        archive.writestr("markdown.md", f"![image]({target})\n")

    output = tmp_path / "reader"
    assert run_publisher(archive_path, output).returncode == 2
    assert not output.exists()


def test_ignores_unescaped_prose_image_examples_in_mineru_archive(tmp_path: Path) -> None:
    archive_path = tmp_path / "original.zip"
    markdown = (
        b"# Guide\n\n"
        b"Converts `<img>` tags into Markdown images: ![alt](src).\n\n"
        b"Example URL: ![logo](https://example.com/logo.png) and ![demo](demo.png) and <img alt=\"x\">.\n\n"
        b"Real figure: ![](images/fig1.png)\n"
    )
    with ZipFile(archive_path, "w") as archive:
        archive.writestr("markdown.md", markdown)
        archive.writestr("middle_json.json", json.dumps({
            "pages": [{"page_idx": 0, "blocks": [
                {"type": "image", "index": 0, "bbox": [0.1, 0.1, 0.9, 0.9],
                 "content": [{"type": "image_body", "image_path": "images/fig1.png"}]},
            ]}],
        }))
        archive.writestr("images/fig1.png", b"real figure bytes")

    output = tmp_path / "reader"
    result = run_publisher(archive_path, output, "--name", "index.md")
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["images"] == ["images/fig1.png"]
    assert (output / "index.md").read_bytes() == markdown

    # Re-publishing a repaired draft keeps ignoring the original prose token,
    # while still blocking unreviewed real assets.
    draft = tmp_path / "draft.md"
    draft.write_bytes(markdown + b"\n![](images/new.png)\n")
    (tmp_path / "images").mkdir()
    (tmp_path / "images/new.png").write_bytes(b"new")
    blocked = run_publisher(archive_path, tmp_path / "reader2", "--markdown", str(draft))
    assert blocked.returncode == 2
    assert "require individual review" in blocked.stderr

    allowed = run_publisher(
        archive_path, tmp_path / "reader2", "--markdown", str(draft),
        "--reviewed-image", "images/new.png", "PDF page 1: supplemental diagram",
    )
    assert allowed.returncode == 0, allowed.stderr
    assert json.loads(allowed.stdout)["images"] == ["images/fig1.png", "images/new.png"]


def test_middle_json_declared_asset_missing_from_archive_still_fails(tmp_path: Path) -> None:
    archive_path = tmp_path / "original.zip"
    with ZipFile(archive_path, "w") as archive:
        archive.writestr("markdown.md", "![](custom/missing.png)\n")
        archive.writestr("middle_json.json", json.dumps({
            "pages": [{"page_idx": 0, "blocks": [
                {"type": "image", "index": 0, "bbox": [0.1, 0.1, 0.9, 0.9],
                 "content": [{"type": "image_body", "image_path": "custom/missing.png"}]},
            ]}],
        }))

    result = run_publisher(archive_path, tmp_path / "reader")
    assert result.returncode == 2
    assert "missing from the MinerU archive: custom/missing.png" in result.stderr
