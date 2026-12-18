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
DECIMAL_BOXES = (b"/MediaBox [0 0 198.2 270.36] /CropBox [26.12 26.09 172.34 243.65] "
                 b"/TrimBox [26.12 26.09 172.34 243.65]")
DECIMAL_SLUG = "演示书稿 测试AI Agent 2校 样张.indd 7 2020/1/2 03:04:05"
REGISTRY = (Path(__file__).resolve().parents[1]
            / ".audit/2026-12-13-remaining-preview-books/source-check/registered-books.json")


def write_pdf(path: Path, *, boxes: bytes = BOXES, marks: bytes = MARKS,
              slug: bytes = SLUG, extra: bytes = b"", to_unicode: bytes = b"",
              footer_position: bytes = b"29 5") -> Path:
    footer = b"BT /F1 4 Tf " + footer_position + b" Td (" + slug + b") Tj ET\n"
    content = marks + footer + extra
    objects = (
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R " + boxes
        + b" /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica" + (b" /ToUnicode 6 0 R" if to_unicode else b"") + b" >>",
        b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
    )
    if to_unicode:
        objects += (b"<< /Length %d >>\nstream\n" % len(to_unicode) + to_unicode + b"\nendstream",)
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend(b"%d 0 obj\n" % number + body + b"\nendobj\n")
    xref = len(pdf)
    pdf.extend(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    for offset in offsets:
        pdf.extend(b"%010d 00000 n \n" % offset)
    pdf.extend(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref))
    path.write_bytes(pdf)
    return path


def write_decimal_pdf(path: Path, *, slug: str = DECIMAL_SLUG, **kwargs) -> Path:
    # Render with Helvetica and have Poppler extract synthetic Chinese via a ToUnicode map.
    glyphs = {ord(char): char for char in map(chr, range(32, 127))}
    replacements = dict(zip(sorted({char for char in slug if not char.isascii()}), "BCDEFGHJKLMNOPQRSTUVWXYZ"))
    glyphs.update({ord(glyph): char for char, glyph in replacements.items()})
    cmap = b"begincmap\n1 begincodespacerange\n<00> <FF>\nendcodespacerange\n%d beginbfchar\n" % len(glyphs)
    cmap += b"".join(b"<%02X> <%s>\n" % (glyph, char.encode("utf-16-be").hex().encode())
                     for glyph, char in glyphs.items()) + b"endbfchar\nendcmap"
    kwargs.setdefault("boxes", DECIMAL_BOXES)
    return write_pdf(path, slug="".join(replacements.get(char, char) for char in slug).encode(), to_unicode=cmap, **kwargs)


@pytest.fixture
def allow_synthetic_footer(monkeypatch):
    monkeypatch.setattr(mineru_press_blank, "_DECIMAL_FOOTER_SHA256",
                        frozenset({hashlib.sha256(DECIMAL_SLUG.encode()).hexdigest()}))


def test_press_proof_is_repeatable_and_contains_only_text_digests(tmp_path):
    source = write_pdf(tmp_path / "press book.pdf")
    before = source.read_bytes()

    proof = press_blank_proof(source, 1)

    assert proof == press_blank_proof(source, 1)
    assert proof["kind"] == "press-trim-blank"
    assert proof["version"] == 1
    assert proof["page"] == 1
    assert proof["geometry"] == {"media_box": [0, 0, 196, 268], "crop_box": [26, 26, 170, 242],
                                 "trim_box": [26, 26, 170, 242], "rotation": 0}
    assert proof["geometry_sha256"] == "872c2595fcae3b064825a199a6660d73a21b3209fd322a2524b6aede8e8a76a0"
    assert proof["raster"]["pixel_size"] == [576, 864]
    assert proof["raster"]["rgb_sha256"] == hashlib.sha256(b"\xff" * (576 * 864 * 3)).hexdigest()
    assert proof["raster"]["rgb_sha256"] != proof["raster"]["media_rgb_sha256"]
    assert set(proof["text"]) == {"text_sha256", "layout_sha256", "word_count"}
    assert proof["text"]["word_count"] == 13
    assert "Sample_Section" not in json.dumps(proof)
    assert source.read_bytes() == before
    assert proof["source_sha256"] == hashlib.sha256(before).hexdigest()


def test_decimal_press_proof(tmp_path, allow_synthetic_footer):
    source = write_decimal_pdf(tmp_path / "decimal.pdf")
    proof = press_blank_proof(source, 1)
    assert proof == press_blank_proof(source, 1)
    assert proof["kind"] == "press-trim-blank" and proof["version"] == 2
    assert proof["geometry"]["media_box"] == ["0", "0", "198.2", "270.36"]
    assert proof["geometry"]["trim_box"] == proof["geometry"]["crop_box"] == ["26.12", "26.09", "172.34", "243.65"]
    assert proof["text"]["word_count"] == 8
    assert proof["raster"]["pixel_size"] == [586, 872]
    assert proof["raster"]["rgb_sha256"] == hashlib.sha256(b"\xff" * (586 * 872 * 3)).hexdigest()
    assert proof["source_sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
    assert DECIMAL_SLUG not in json.dumps(proof, ensure_ascii=False)


def test_unknown_decimal_footer_is_ineligible(tmp_path, allow_synthetic_footer):
    source = write_decimal_pdf(tmp_path / "other-footer.pdf", slug=DECIMAL_SLUG.replace("03:04:05", "03:04:06"))
    assert press_blank_proof(source, 1) is None


@pytest.mark.parametrize("changes", [
    {"boxes": DECIMAL_BOXES.replace(b"/TrimBox [26.12", b"/TrimBox [26.121")},
    {"boxes": DECIMAL_BOXES.split(b" /TrimBox")[0]},
    {"boxes": DECIMAL_BOXES + b" /Rotate 90"},
    {"marks": b""},
    {"extra": b"0 0 0 rg 25.8 100 0.2 1 re f\n"},
    {"extra": b"BT /F1 4 Tf 70 100 Td 3 Tr (Invisible text) Tj ET"},
    {"footer_position": b"29 50"},
], ids=["rounded-only-match", "implicit-trim", "rotation", "no-press-marks", "trim-adjacent-pixel",
         "invisible-interior-text", "footer-inside-trim"])
def test_decimal_proof_rejects_unverified_geometry_or_page_content(tmp_path, allow_synthetic_footer, changes):
    source = write_decimal_pdf(tmp_path / "unsafe.pdf", **changes)
    assert press_blank_proof(source, 1) is None


def test_decimal_proof_rejects_marks_inside_trim(tmp_path, allow_synthetic_footer):
    source = write_decimal_pdf(tmp_path / "marked-trim.pdf", extra=b"0 0 0 rg 100 100 10 10 re f\n")
    assert press_blank_proof(source, 1) is None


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
