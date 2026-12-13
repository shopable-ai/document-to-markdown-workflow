from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from adapters import mineru_press_blank
from adapters.mineru_press_blank import press_blank_proof


pytestmark = pytest.mark.skipif(
    any(shutil.which(tool) is None for tool in ("pdfinfo", "pdftotext", "pdftoppm")),
    reason="requires Poppler",
)
BOXES = b"/MediaBox [0 0 196 268] /CropBox [26 26 170 242] /TrimBox [26 26 170 242]"
MARKS = b"0.25 w 26 255 m 26 267 l S 170 255 m 170 267 l S\n"
SLUG = b"Sample_Section.indd 42 Trim Size: 2 x 3 in. 17 Dec 2025 08:15:05 PM"
REGISTRY = (Path(__file__).resolve().parents[1]
            / ".audit/2026-12-13-remaining-preview-books/source-check/registered-books.json")


def write_pdf(path: Path, *, boxes: bytes = BOXES, marks: bytes = MARKS,
              slug: bytes = SLUG, extra: bytes = b"") -> Path:
    footer = b"BT /F1 4 Tf 29 5 Td (" + slug + b") Tj ET\n"
    content = marks + footer + extra
    objects = (
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R " + boxes
        + b" /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
    )
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend(b"%d 0 obj\n" % number + body + b"\nendobj\n")
    xref = len(pdf)
    pdf.extend(b"xref\n0 6\n0000000000 65535 f \n")
    for offset in offsets:
        pdf.extend(b"%010d 00000 n \n" % offset)
    pdf.extend(b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % xref)
    path.write_bytes(pdf)
    return path


def test_press_proof_is_repeatable_and_contains_only_text_digests(tmp_path):
    source = write_pdf(tmp_path / "press book.pdf")
    before = source.read_bytes()

    proof = press_blank_proof(source, 1)

    assert proof == press_blank_proof(source, 1)
    assert proof["kind"] == "press-trim-blank"
    assert proof["page"] == 1
    assert proof["geometry"] == {"media_box": [0, 0, 196, 268], "crop_box": [26, 26, 170, 242],
                                 "trim_box": [26, 26, 170, 242], "rotation": 0}
    assert len(proof["geometry_sha256"]) == 64
    assert proof["raster"]["pixel_size"] == [576, 864]
    assert proof["raster"]["rgb_sha256"] == hashlib.sha256(b"\xff" * (576 * 864 * 3)).hexdigest()
    assert proof["raster"]["rgb_sha256"] != proof["raster"]["media_rgb_sha256"]
    assert set(proof["text"]) == {"text_sha256", "layout_sha256", "word_count"}
    assert proof["text"]["word_count"] == 13
    assert "Sample_Section" not in json.dumps(proof)
    assert source.read_bytes() == before
    assert proof["source_sha256"] == hashlib.sha256(before).hexdigest()


@pytest.mark.parametrize("boxes", [
    b"/MediaBox [0 0 196 268]",
    b"/MediaBox [0 0 196 268] /CropBox [26 26 170 242]",
    BOXES.replace(b"/TrimBox [26", b"/TrimBox [25"),
    BOXES.replace(b"/TrimBox [26", b"/TrimBox [25.999"),
    BOXES.replace(b"/CropBox [26", b"/CropBox [25.999"),
    BOXES.replace(b"[26 26", b"[0 26"),
    BOXES + b" /Rotate 90",
], ids=["media-only", "implicit-trim", "trim-differs", "rounded-trim", "rounded-crop", "no-left-inset", "rotated"])
def test_requires_declared_exact_interior_geometry(tmp_path, boxes):
    assert press_blank_proof(write_pdf(tmp_path / "geometry.pdf", boxes=boxes), 1) is None


@pytest.mark.parametrize("extra", [
    b"BT /F1 4 Tf 70 100 Td 3 Tr (Invisible interior text) Tj ET",
    b"BT /F1 4 Tf 35 16 Td (Outside editorial text) Tj ET",
    b"BT /F1 4 Tf 45 27 Td (Text overlaps trim) Tj ET",
    b"0.99 1 1 rg 26 26 0.25 0.25 re f",
], ids=["invisible-interior-text", "unknown-footer", "trim-edge-text", "near-white-trim-pixel"])
def test_rejects_other_text_and_any_tinted_trim_pixel(tmp_path, extra):
    assert press_blank_proof(write_pdf(tmp_path / "content.pdf", extra=extra), 1) is None


@pytest.mark.parametrize("changes", [
    {"slug": b""},
    {"slug": SLUG.replace(b"2 x 3", b"3 x 2")},
    {"slug": SLUG.replace(b".indd", b".pdf")},
    {"marks": b""},
], ids=["no-slug", "wrong-trim-dimensions", "unknown-slug", "no-visible-marks"])
def test_requires_press_media_evidence(tmp_path, changes):
    assert press_blank_proof(write_pdf(tmp_path / "margin.pdf", **changes), 1) is None


def test_invalid_page_and_poppler_failure_are_inconclusive(tmp_path, monkeypatch):
    source = write_pdf(tmp_path / "press.pdf")
    for page in (0, True, 2):
        assert press_blank_proof(source, page) is None
    assert press_blank_proof(tmp_path / "missing.pdf", 1) is None

    def noisy_probe(command, **options):
        return subprocess.CompletedProcess(command, 0, b"output", b"diagnostic")

    monkeypatch.setattr(mineru_press_blank.subprocess, "run", noisy_probe)
    assert press_blank_proof(source, 1) is None


def test_registered_untangling_ai_press_pages_and_neighbors():
    if not REGISTRY.is_file():
        pytest.skip("local registered book evidence is unavailable")
    entries = json.loads(REGISTRY.read_text(encoding="utf-8"))
    source = next((Path(entry["source"]) for entry in entries
                   if Path(entry["source"]).name.startswith("Untangling AI ")), None)
    if source is None or not source.is_file():
        pytest.skip("local registered Untangling AI PDF is unavailable")

    proofs = [press_blank_proof(source, page) for page in range(461, 466)]

    assert proofs[0] is None and proofs[4] is None
    blank = proofs[1:4]
    assert [proof["page"] for proof in blank] == [462, 463, 464]
    assert all(proof["kind"] == "press-trim-blank" for proof in blank)
    assert all(proof["geometry"]["trim_box"] == [33, 33, 465, 681] for proof in blank)
    assert len({proof["raster"]["rgb_sha256"] for proof in blank}) == 1
    assert len({proof["text"]["text_sha256"] for proof in blank}) == 3
