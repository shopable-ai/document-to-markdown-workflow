from __future__ import annotations

import hashlib
import json
import shutil
import struct
import subprocess
from pathlib import Path

import pytest

from adapters.mineru_front_matter import FrontMatterRecovery, front_matter_recovery


pytestmark = pytest.mark.skipif(
    any(shutil.which(tool) is None for tool in ("pdfinfo", "pdftotext", "pdftoppm")),
    reason="requires Poppler",
)
COVER_PATH = "images/page_0_image_0.jpg"
VISIBLE_RECTANGLE = b"20 25 80 60 re f"


def _text_stream(*lines: str) -> bytes:
    pdf_lines = []
    for line in lines:
        line = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        pdf_lines.append(f"({line}) Tj T*")
    return ("BT /F1 9 Tf 12 TL 20 90 Td " + " ".join(pdf_lines) + " ET").encode("cp1252")


def _write_source(path: Path, *streams: bytes) -> Path:
    kids = " ".join(f"{4 + 2 * index} 0 R" for index in range(len(streams)))
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Count {len(streams)} /Kids [{kids}] >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    for index, stream in enumerate(streams):
        objects.extend([
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 160 140] /CropBox [10 10 130 110] "
            b"/Resources << /Font << /F1 3 0 R >> >> /Contents %d 0 R >>" % (5 + 2 * index),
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
    return path


def _middle(*pages: list[dict]) -> dict:
    return {
        "schema": "docvortex.middle", "schema_version": "2.0", "is_full_document": True,
        "metadata": {"file_suffix": "pdf", "producer": {"name": "mineru", "version": "4.3.0"},
                     "document": {"page_count": len(pages), "page_count_kind": "physical"}},
        "pages": [{"page_idx": index, **({"blocks": blocks} if blocks else {})}
                  for index, blocks in enumerate(pages)],
    }


def _text_block(*spans: str, bold: bool = False) -> dict:
    return {
        "type": "text", "index": 0, "bbox": [0.1, 0.1, 0.9, 0.2],
        "content": [{"type": "text", "content": span, **({"styles": ["bold"]} if bold and span.strip() else {})}
                    for span in spans],
    }


def _cover() -> dict:
    return {
        "type": "image", "index": 0, "bbox": [0.0, 0.0, 1.0, 1.0],
        "content": [{"type": "image_body", "index": 0, "bbox": [0.0, 0.0, 1.0, 1.0],
                     "image_path": COVER_PATH, "content": ""}],
    }


def _archive_opening(eol: bytes = b"\n") -> tuple[bytes, bytes]:
    cover = f"![]({COVER_PATH})".encode() + eol * 2
    return cover, cover + "Café Author".encode() + eol * 2 + b"Additional text." + eol


def test_page_one_prepends_cropped_source_and_binds_exact_archive_bytes(tmp_path: Path) -> None:
    source = _write_source(tmp_path / "cover.pdf", _text_stream("Café Cover"), _text_stream("The", "Title"))
    markdown = b"**The** **Title**\n\nOriginal title page.\n"
    middle = _middle([], [_text_block("The", " ", "Title", bold=True)])
    result = front_matter_recovery(source, 1, markdown, middle)
    assert isinstance(result, FrontMatterRecovery)
    assert result.asset == "repairs/page-000001.png"
    assert result.offset == 0
    assert result.fragment == "![Source PDF page 1](repairs/page-000001.png)\n\nCafé Cover\n\n".encode()
    assert struct.unpack_from(">II", result.png, 16) == (240, 200)
    png = subprocess.check_output([
        "pdftoppm", "-f", "1", "-l", "1", "-cropbox", "-singlefile", "-r", "144", "-png", str(source),
    ])
    assert result.png == png
    proof = result.proof
    assert proof["kind"] == "front-matter-source-page"
    assert proof["page"] == 1
    assert proof["source_png_sha256"] == hashlib.sha256(png).hexdigest()
    assert proof["source_text_sha256"] == hashlib.sha256("Café Cover\n\n".encode()).hexdigest()
    assert proof["fragment_sha256"] == hashlib.sha256(result.fragment).hexdigest()
    assert proof["anchor"]["next_page"] == 2
    assert proof["anchor"]["offset"] == 0
    assert proof["anchor"]["markdown_prefix_sha256"] == hashlib.sha256(b"**The** **Title**\n\n").hexdigest()
    assert json.loads(json.dumps(proof)) == proof
    assert front_matter_recovery(source, 1, markdown, middle) == result
    revised = front_matter_recovery(source, 1, markdown + b"Further text.\n", middle)
    assert revised is not None and revised.proof["anchor"]["markdown_sha256"] != proof["anchor"]["markdown_sha256"]
    assert front_matter_recovery(source, 1, result.fragment + markdown, middle) is None


def test_page_two_inserts_between_cover_and_next_page_with_original_line_endings(tmp_path: Path) -> None:
    source = _write_source(tmp_path / "publisher.pdf", VISIBLE_RECTANGLE, _text_stream("Publisher Page"),
                           _text_stream("Café Author"))
    cover, markdown = _archive_opening(b"\r\n")
    result = front_matter_recovery(source, 2, markdown, _middle([_cover()], [], [_text_block("Café Author")]))
    assert result is not None
    assert result.offset == len(cover)
    assert result.proof["anchor"]["offset"] == len(cover)
    assert result.fragment == b"![Source PDF page 2](repairs/page-000002.png)\r\n\r\nPublisher Page\r\n\r\n"
    repaired = markdown[:result.offset] + result.fragment + markdown[result.offset:]
    assert repaired.startswith(cover + result.fragment + "Café Author\r\n\r\n".encode())
    assert repaired.replace(result.fragment, b"", 1) == markdown


def test_visible_page_without_native_text_uses_only_the_source_image(tmp_path: Path) -> None:
    source = _write_source(tmp_path / "graphic-cover.pdf", VISIBLE_RECTANGLE, _text_stream("Title Page"))
    result = front_matter_recovery(source, 1, b"Title Page\n\n", _middle([], [_text_block("Title Page")]))
    assert result is not None
    assert result.fragment == b"![Source PDF page 1](repairs/page-000001.png)\n\n"
    assert result.proof["source_text_sha256"] == hashlib.sha256(b"").hexdigest()


def test_native_text_renders_as_literal_prose(tmp_path: Path) -> None:
    pandoc = shutil.which("pandoc")
    if pandoc is None:
        pytest.skip("requires Pandoc to inspect the rendered Markdown")
    source = _write_source(tmp_path / "syntax.pdf", _text_stream(
        "# Not a heading", "<img src=x>", "![x](remote)", "[x](url)",
        "https://host.test", "www.host.test", "&copy;", "1. Not a list",
    ), _text_stream("Next Page"))
    result = front_matter_recovery(source, 1, b"Next Page\n\n", _middle([], [_text_block("Next Page")]))
    assert result is not None
    html = subprocess.check_output([pandoc, "-f", "gfm", "-t", "html"], input=result.fragment).decode()
    assert html.count("<img ") == 1 and 'src="repairs/page-000001.png"' in html
    assert "<a " not in html and "<h1" not in html and "<ol>" not in html
    for content in ("# Not a heading", "&lt;img src=x&gt;", "![x](remote)", "[x](url)",
                    "https://host.test", "www.host.test", "&amp;copy;", "1. Not a list"):
        assert content in html


@pytest.mark.parametrize("case", [
    "ambiguous-anchor", "duplicate-image", "wrong-cover-link", "extra-cover-block", "inset-image",
    "wrong-native-anchor", "anchor-not-leading", "invalid-sequence", "invalid-blocks", "invalid-utf8",
    "populated-target", "wrong-source-count", "partial-middle", "invalid-source",
])
def test_page_two_declines_uncertain_or_malformed_placement(tmp_path: Path, case: str) -> None:
    cover, markdown = _archive_opening()
    middle = _middle([_cover()], [], [_text_block("Café Author")])
    source_pages = [VISIBLE_RECTANGLE, _text_stream("Publisher Page"), _text_stream("Café Author")]
    pages = middle["pages"]
    if case == "ambiguous-anchor":
        markdown += "\n## **Café Author**\n\n".encode()
    elif case == "duplicate-image":
        markdown += cover
    elif case == "wrong-cover-link":
        markdown = markdown.replace(b"image_0.jpg", b"image_1.jpg")
    elif case == "extra-cover-block":
        pages[0]["blocks"].append({**_text_block("Author"), "index": 1})
    elif case == "inset-image":
        pages[0]["blocks"][0]["content"][0]["bbox"] = [0.2, 0.0, 1.0, 1.0]
    elif case == "wrong-native-anchor":
        source_pages[-1] = _text_stream("Café Authorship")
    elif case == "anchor-not-leading":
        markdown = cover + b"Unaccounted text.\n\n" + markdown[len(cover):]
    elif case == "invalid-sequence":
        pages[2]["page_idx"] = 1
    elif case == "invalid-blocks":
        pages[1]["blocks"] = None
    elif case == "invalid-utf8":
        markdown += b"\xff"
    elif case == "populated-target":
        pages[1]["blocks"] = [_text_block("Publisher Page")]
    elif case == "wrong-source-count":
        source_pages.append(VISIBLE_RECTANGLE)
    elif case == "partial-middle":
        middle["is_full_document"] = False
    source = tmp_path / "publisher.pdf"
    if case != "invalid-source":
        _write_source(source, *source_pages)
    else:
        source.write_bytes(b"broken PDF")
    assert front_matter_recovery(source, 2, markdown, middle) is None


def test_blank_and_later_physical_pages_are_ineligible(tmp_path: Path) -> None:
    source = _write_source(tmp_path / "blank.pdf", b"", _text_stream("Title Page"), VISIBLE_RECTANGLE)
    middle = _middle([], [_text_block("Title Page")], [])
    markdown = b"Title Page\n\n"
    for page in (1, 3, 0, True):
        assert front_matter_recovery(source, page, markdown, middle) is None
