from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from zipfile import ZipFile

import pytest

from adapters.validate_mineru_pdf import validate_package


TOOLS = ("pdfinfo", "pdftotext", "pdftoppm", "pandoc")
pytestmark = pytest.mark.skipif(any(shutil.which(tool) is None for tool in TOOLS), reason="requires Poppler and Pandoc")
FIGURE = "images/figure.png"
FIGURE_BYTES = b"archived figure bytes"
MARKDOWN = b"# Book\n\n![Figure][figure]\n\n[figure]: images/figure.png\n\n~~~\n![None](missing.png)\n~~~\n"


def write_pdf(path: Path, streams: list[bytes] | None = None) -> None:
    # Physical pages 1, 2 and 3 contain text, no marks, and a vector mark, respectively.
    if streams is None:
        streams = [b"BT /F1 12 Tf 20 50 Td (Page one) Tj ET", b"", b"10 10 70 70 re f"]
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(len(streams)))
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Count {len(streams)} /Kids [{kids}] >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for index, stream in enumerate(streams):
        content_num = 5 + 2 * index
        objects.extend([
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] /Resources << /Font << /F1 3 0 R >> >> "
            + f"/Contents {content_num} 0 R >>".encode(),
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        ])
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, obj in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend(b"%d 0 obj\n" % number + obj + b"\nendobj\n")
    xref = len(pdf)
    pdf.extend(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    for offset in offsets:
        pdf.extend(b"%010d 00000 n \n" % offset)
    pdf.extend(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref))
    path.write_bytes(pdf)


def package(tmp_path: Path, *, pages="1,3", indices=(0, 2), empty=(), omitted_blocks=False,
            extra_member=None, markdown_bytes=MARKDOWN, streams=None, page_count=3):
    source = tmp_path / "book.pdf"
    write_pdf(source, streams=streams)
    root = tmp_path / "run"
    reader = root / "reader"
    evidence = root / "evidence"
    (reader / "images").mkdir(parents=True)
    evidence.mkdir()
    markdown = reader / "custom name.md"
    markdown.write_bytes(markdown_bytes)
    (reader / FIGURE).write_bytes(FIGURE_BYTES)
    archive = evidence / "raw.zip"
    block = {"type": "text", "index": 0, "bbox": [0.1, 0.1, 0.9, 0.9],
             "content": [{"type": "text", "content": "Page content"}]}
    with ZipFile(archive, "w") as zip_file:
        zip_file.writestr("markdown.md", markdown_bytes)
        zip_file.writestr(FIGURE, FIGURE_BYTES)
        zip_file.writestr("images/unreferenced.jpg", b"archive only")
        zip_file.writestr("middle_json.json", json.dumps({
            "schema": "docvortex.middle", "schema_version": "2.0", "is_full_document": pages == "all",
            "metadata": {"file_suffix": "pdf", "producer": {"name": "mineru", "version": "4.3.0"},
                         "document": {"page_count": page_count, "page_count_kind": "physical"}},
            "pages": [{"page_idx": index} if index in empty and omitted_blocks
                      else {"page_idx": index, "blocks": [] if index in empty else [block]} for index in indices],
        }))
        if extra_member:
            zip_file.writestr(extra_member, b"unexpected")
    receipt = evidence / "publication.json"
    receipt.write_text(json.dumps({
        "status": "published", "converter_exit_code": 0,
        "source_pdf": str(source.resolve()), "source_pdf_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "archive": str(archive), "archive_sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
        "markdown": str(markdown), "pages": pages, "images": [FIGURE], "image_count": 1,
        "archive_only_image_count": 1, "reviewed_supplements": [],
    }), encoding="utf-8")
    return root, source, markdown, receipt


def test_sparse_selection_and_reference_style_image_are_verified_read_only(tmp_path: Path) -> None:
    root, source, markdown, _ = package(tmp_path)
    files = {path: (path.stat().st_mtime_ns, path.read_bytes()) for path in root.rglob("*") if path.is_file()}
    report = validate_package(root, source, "r1,1,3,42")
    assert report["status"] == "passed", report["failures"]
    assert report["physical_page_count"] == 3
    assert report["selected_pages"] == [1, 3]
    assert report["reader_markdown"] == str(markdown.resolve())
    assert report["source_sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
    assert all(report["checks"].values())
    assert files == {path: (path.stat().st_mtime_ns, path.read_bytes()) for path in root.rglob("*") if path.is_file()}


def test_pandoc_html_srcset_must_match_the_published_images(tmp_path: Path) -> None:
    markdown = b'<img src="images/figure.png" srcset="images/figure.png 1x, images/unreferenced.jpg 2x">\n'
    root, source, _, _ = package(tmp_path, markdown_bytes=markdown)
    report = validate_package(root, source, "1,3")
    assert report["status"] == "failed"
    assert report["failures"][0]["code"] == "pandoc_image_references_and_publication"


@pytest.mark.parametrize(("indices", "extra_member", "code"), [
    ((2, 0), None, "middle_json_physical_sequence"),
    ((0, 0), None, "middle_json_physical_sequence"),
    ((False, 2), None, "middle_json_physical_sequence"),
    ((0, 2), "../outside.png", "archive_sha256_crc_and_members"),
])
def test_unsafe_members_or_invalid_page_sequence_fail(tmp_path: Path, indices, extra_member, code) -> None:
    root, source, _, _ = package(tmp_path, indices=indices, extra_member=extra_member)
    report = validate_package(root, source, "1,3")
    assert report["status"] == "failed"
    assert report["failures"][0]["code"] == code


@pytest.mark.parametrize(("tamper", "code"), [
    ("markdown", "reader_markdown_matches_archive"),
    ("image_bytes", "reader_file_inventory_and_image_bytes"),
    ("image_symlink", "reader_file_inventory_and_image_bytes"),
    ("extra_file", "reader_file_inventory_and_image_bytes"),
    ("recorded_path", "publication_and_package_paths"),
    ("source_hash", "publication_source_and_selection"),
    ("archive_hash", "archive_sha256_crc_and_members"),
    ("crc", "archive_sha256_crc_and_members"),
])
def test_tampered_package_fails(tmp_path: Path, tamper: str, code: str) -> None:
    root, source, markdown, receipt = package(tmp_path)
    figure = markdown.parent / FIGURE
    if tamper == "markdown":
        markdown.write_bytes(MARKDOWN.replace(b"Book", b"Edit"))
    elif tamper == "image_bytes":
        figure.write_bytes(FIGURE_BYTES.replace(b"figure", b"forged"))
    elif tamper == "image_symlink":
        outside = tmp_path / "outside.png"
        outside.write_bytes(FIGURE_BYTES)
        figure.unlink()
        figure.symlink_to(outside)
    elif tamper == "extra_file":
        (figure.parent / "unreferenced.jpg").write_bytes(b"archive only")
    else:
        data = json.loads(receipt.read_bytes())
        if tamper == "recorded_path":
            data["markdown"] = str(tmp_path / "other.md")
        elif tamper == "source_hash":
            data["source_pdf_sha256"] = "0" * 64
        elif tamper == "archive_hash":
            data["archive_sha256"] = "0" * 64
        else:
            archive = Path(data["archive"])
            archive.write_bytes(archive.read_bytes().replace(FIGURE_BYTES, b"X" * len(FIGURE_BYTES)))
            data["archive_sha256"] = hashlib.sha256(archive.read_bytes()).hexdigest()
        receipt.write_text(json.dumps(data), encoding="utf-8")
    report = validate_package(root, source, "1,3")
    assert report["status"] == "failed"
    assert report["failures"][0]["code"] == code
    if tamper == "crc":
        assert "CRC" in report["failures"][0]["message"]


@pytest.mark.parametrize(("empty", "review"), [((1,), []), ((0, 1, 2), [1, 3])])
@pytest.mark.parametrize("omitted_blocks", [False, True])
def test_empty_middle_pages_are_checked_against_text_and_visible_marks(tmp_path: Path, empty, review,
                                                                       omitted_blocks) -> None:
    root, source, _, _ = package(tmp_path, pages="all", indices=(0, 1, 2), empty=empty,
                                 omitted_blocks=omitted_blocks)
    report = validate_package(root, source, "all")
    assert report["status"] == ("needs-review" if review else "passed"), report["failures"]
    assert report["empty_middle_pages"] == [index + 1 for index in empty]
    assert [item["page"] for item in report["failures"] if item["code"] == "suspicious-empty-page"] == review


def test_empty_page_with_only_thin_header_rule_passes_while_real_mark_fails(tmp_path: Path) -> None:
    # Page 1: text; Page 2: 0.2pt horizontal hairline rule only (x y w h re); Page 3: 10x10 vector figure.
    streams = [
        b"BT /F1 12 Tf 20 50 Td (Page one) Tj ET",
        b"10 88 80 0.2 re f",
        b"40 40 10 10 re f",
    ]
    root, source, _, _ = package(tmp_path, pages="all", indices=(0, 1, 2), empty=(1, 2), streams=streams)
    report = validate_package(root, source, "all")
    assert report["status"] == "needs-review", report["failures"]
    assert [item["page"] for item in report["failures"] if item["code"] == "suspicious-empty-page"] == [3]

    rule_dir = tmp_path / "rule_only"
    rule_dir.mkdir()
    root2, source2, _, _ = package(
        rule_dir, pages="all", indices=(0, 1), empty=(1,), streams=streams[:2], page_count=2,
    )
    report2 = validate_package(root2, source2, "all")
    assert report2["status"] == "passed", report2["failures"]


def test_markdown_with_prose_image_syntax_validates_against_archive(tmp_path: Path) -> None:
    markdown = b"# Book\n\nConverts `<img>` to `![alt](src)`: ![alt](src).\n\n![Figure](images/figure.png)\n"
    root, source, _, _ = package(tmp_path, markdown_bytes=markdown)
    report = validate_package(root, source, "1,3")
    assert report["status"] == "passed", report["failures"]


def test_empty_page_with_only_margin_header_and_footer_watermark_passes(tmp_path: Path) -> None:
    # Page 1: body text; Page 2: top-margin running header (top <= 4%) plus bottom-margin watermark (bottom >= 96%), empty body [6%..94%].
    streams = [
        b"BT /F1 12 Tf 20 50 Td (Page one) Tj ET",
        b"BT /F1 3 Tf 10 97 Td (CHAPTER 2) Tj ET 0.75 g BT /F1 3 Tf 15 1.5 Td (Licensed to User) Tj ET",
    ]
    root, source, _, _ = package(tmp_path, pages="all", indices=(0, 1), empty=(1,), streams=streams, page_count=2)
    report = validate_package(root, source, "all")
    assert report["status"] == "passed", report["failures"]
