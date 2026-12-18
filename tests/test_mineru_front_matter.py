from __future__ import annotations

import hashlib
import json
import shutil
import struct
import subprocess
from pathlib import Path
from zipfile import ZipFile

import pytest

from adapters import mineru_front_matter
from adapters.mineru_front_matter import FrontMatterRecovery, front_matter_recovery, illustration_sequence_recovery
from adapters.repair_mineru_pages import run_page_repair
from adapters.validate_mineru_pdf import PAGE_REPAIR_VERSION, validate_package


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


@pytest.mark.parametrize("case", ["unique-context", "duplicate-context", "unproven-native-context", "short-prose",
                                  "invisible-page", "native-text-on-target", "corrupt-opening"])
def test_repeated_page_two_heading_requires_unique_source_prose_for_missing_cover(tmp_path: Path, case: str) -> None:
    title = "Shared Title"
    prose = "The second page has a distinct introduction to this book."
    if case == "short-prose":
        prose = "A short line."
    heading = {**_text_block(title), "type": "paragraph_title", "level": 2}
    p2 = [heading, {**_text_block(prose), "index": 1}]
    p3 = [heading, {**_text_block("A later section."), "index": 1}]
    cover = {"invisible-page": b"", "native-text-on-target": _text_stream("Substantive text")}.get(case, VISIBLE_RECTANGLE)
    native_prose = ("The second page has a", "distinct introduction", "to this book.") if case != "short-prose" else (prose,)
    source = _write_source(tmp_path / "cover.pdf", cover, _text_stream(title, *native_prose),
                           _text_stream(title, "A later section."))
    if case == "unproven-native-context":
        source = _write_source(source, cover, _text_stream(title, "Different source paragraph."), _text_stream(title))
    opening = f"## {title}\n\n{prose}\n\n".encode()
    if case == "corrupt-opening":
        opening = opening.replace(b"distinct", b"distinct\x00")
    repeat = opening if case == "duplicate-context" else f"## {title}\n\nA later section.\n\n".encode()
    markdown = opening + repeat + b"<details>\n\nOld figure caption.\x00\n\n</details>\n"
    result = front_matter_recovery(source, 1, markdown, _middle([], p2, p3))
    if case != "unique-context":
        assert result is None
        return
    assert result is not None and result.offset == 0
    assert result.fragment == b"![Source PDF page 1](repairs/page-000001.png)\n\n"
    assert result.proof["anchor"]["markdown_prefix_sha256"] == hashlib.sha256(opening).hexdigest()
    assert result.proof["anchor"]["markdown_sha256"] == hashlib.sha256(markdown).hexdigest()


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


@pytest.fixture
def illustration_case(tmp_path: Path, monkeypatch):
    def build(*, fourth=VISIBLE_RECTANGLE + b" 55 90 8 8 re f"):
        source = _write_source(tmp_path / "sequence.pdf", _text_stream("Book"), VISIBLE_RECTANGLE,
                               VISIBLE_RECTANGLE, fourth, _text_stream("Overture", '"Here is an opening."'))
        prior, next_heading = _text_block("Illustrated notice"), _text_block("Overture")
        prior.update(type="paragraph_title", level=2)
        next_heading.update(type="doc_title", level=1)
        first_prose = {**_text_block('"Here is an opening."'), "index": 1}
        middle = _middle([_text_block("Book")], [prior], [], [], [next_heading, first_prose])
        opening = b'Book\n\n## Illustrated notice\n\n# Overture\n\n"Here is an opening."\n\n'
        markdown = opening + b"Original body.\n"
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        monkeypatch.setattr(mineru_front_matter, "_ILLUSTRATION_SOURCE_SHA256", digest)
        monkeypatch.setattr(mineru_front_matter, "_ILLUSTRATION_OPENING_SIZE", len(opening))
        monkeypatch.setattr(mineru_front_matter, "_ILLUSTRATION_OPENING_SHA256", hashlib.sha256(opening).hexdigest())
        reviewed_boundaries = tuple(hashlib.sha256(subprocess.check_output([
            "pdftoppm", "-f", str(page), "-l", str(page), "-cropbox", "-singlefile", "-r", "144", "-png", str(source),
        ])).hexdigest() for page in (2, 5))
        monkeypatch.setattr(mineru_front_matter, "_ILLUSTRATION_BOUNDARY_PNG_SHA256", reviewed_boundaries)
        return source, middle, markdown, digest
    return build


@pytest.mark.parametrize("case", [
    "different-source", "unreviewed-opening", "duplicate-left-heading", "duplicate-right-heading", "invalid-middle",
    "populated-target", "moved-right-prose", "different-boundary-render", "native-text", "invisible-page", "asset-present",
])
def test_illustration_sequence_requires_both_pages_and_reviewed_boundary(illustration_case, monkeypatch, case) -> None:
    options = {"fourth": _text_stream("Read this") + b" " + VISIBLE_RECTANGLE} if case == "native-text" else {}
    if case == "invisible-page":
        options = {"fourth": b""}
    source, middle, markdown, digest = illustration_case(**options)
    if case == "different-source":
        digest = "0" * 64
    elif case == "unreviewed-opening":
        markdown = markdown.replace(b"Book", b"Another book")
    elif case == "duplicate-left-heading":
        markdown += b"\n### **Illustrated notice**\n"
    elif case == "duplicate-right-heading":
        markdown += b"\n### **Overture**\n"
    elif case == "invalid-middle":
        middle["pages"][3]["page_idx"] = 2
    elif case == "populated-target":
        middle["pages"][3]["blocks"] = [_text_block("Unrelated block")]
    elif case == "moved-right-prose":
        middle["pages"][4]["blocks"][1]["content"][0]["content"] = "Different opening"
    elif case == "different-boundary-render":
        monkeypatch.setattr(mineru_front_matter, "_ILLUSTRATION_BOUNDARY_PNG_SHA256", ("0" * 64, "1" * 64))
    elif case == "asset-present":
        markdown += b"\n![Existing](repairs/page-000004.png)\n"
    assert illustration_sequence_recovery(source, markdown, middle, source_sha256=digest) == ()


@pytest.fixture
def illustration_package(tmp_path: Path, illustration_case):
    if not shutil.which("pandoc"):
        pytest.skip("requires Pandoc for whole-book validation")
    source, middle, original, digest = illustration_case()
    base, candidate = tmp_path / "base", tmp_path / "candidate"
    index, archive = base / "reader/index.md", base / "evidence/raw.zip"
    index.parent.mkdir(parents=True)
    archive.parent.mkdir()
    index.write_bytes(original)
    with ZipFile(archive, "w") as zipped:
        zipped.writestr("markdown.md", original)
        zipped.writestr("middle_json.json", json.dumps(middle))
    (archive.parent / "publication.json").write_text(json.dumps({
        "status": "published", "converter_exit_code": 0, "source_pdf": str(source.resolve()),
        "source_pdf_sha256": digest, "archive": str(archive), "archive_sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
        "markdown": str(index), "pages": "all", "images": [], "image_count": 0, "archive_only_image_count": 0,
        "reviewed_supplements": [],
    }))
    progress = []
    args = dict(base=base, source=source, candidate=candidate, pages=[3, 4], source_sha256=digest,
                repair_id="repair", task_id="book", run_id="run", cancelled=lambda: False,
                progress=lambda *state: progress.append(state))
    return args, original, progress


def test_illustration_candidate_replays_both_pages_in_one_insertion(illustration_package) -> None:
    args, original, progress = illustration_package
    base, candidate, source = (args[key] for key in ("base", "candidate", "source"))
    baseline = validate_package(base, source, "all")
    assert baseline["status"] == "needs-review" and [finding["page"] for finding in baseline["failures"]] == [3, 4]
    report = run_page_repair(**args)
    assert report["status"] == "passed", report["failures"]
    assert report["page_repair"]["restored_pages"] == [3, 4]
    assert progress == [("running", [], []), ("running", [3, 4], [3, 4]), ("validating", [3, 4], [3, 4])]
    manifest = json.loads((candidate / "evidence/page-repair.json").read_bytes())
    assert manifest["version"] == PAGE_REPAIR_VERSION
    three, four = (manifest["page_proofs"][str(page)] for page in (3, 4))
    assert three["anchor"] == four["anchor"]
    assert three["anchor"]["offset"] == original.index(b"# Overture")
    assert three["source_png_sha256"] != four["source_png_sha256"]
    offset = three["anchor"]["offset"]
    fragments = b""
    for proof in (three, four):
        assert proof["pages"] == [3, 4]
        asset = proof["asset"]
        fragments += f"![Source PDF page {proof['page']}]({asset})\n\n".encode()
        png = (candidate / "reader" / asset).read_bytes()
        assert hashlib.sha256(png).hexdigest() == report["asset_hashes"][asset] == proof["source_png_sha256"]
    assert (candidate / "reader/index.md").read_bytes() == original[:offset] + fragments + original[offset:]
    assert (base / "reader/index.md").read_bytes() == original
    assert (candidate / "evidence/raw.zip").read_bytes() == (base / "evidence/raw.zip").read_bytes()
    assert validate_package(candidate, source, "all", page_repair=True) == report


def test_illustration_candidate_retains_unresolved_findings_without_reviewed_proof(illustration_package, monkeypatch):
    args, original, progress = illustration_package
    monkeypatch.setattr(mineru_front_matter, "_ILLUSTRATION_OPENING_SHA256", "0" * 64)
    report = run_page_repair(**args)
    assert report["status"] == "needs-review", report["failures"]
    assert report["page_repair"]["unresolved_pages"] == [3, 4]
    assert all(not resolved for _, _, resolved in progress)
    assert (args["candidate"] / "reader/index.md").read_bytes() == original


def test_resume_replays_both_proofs_after_cancellation_before_candidate_copy(illustration_package):
    args, _, _ = illustration_package
    interrupted = False

    def progress(_, checked, resolved):
        nonlocal interrupted
        if checked:
            assert checked == resolved == [3, 4]
            interrupted = True

    assert run_page_repair(**(args | {"cancelled": lambda: interrupted, "progress": progress})) is None
    candidate = args["candidate"]
    assert not (candidate / "reader").exists()
    assert not (candidate / "reports/validation-result.json").exists()
    checkpoint = candidate / "evidence/page-repair.json"
    manifest = json.loads(checkpoint.read_bytes())
    assert set(manifest["page_proofs"]) == {"3", "4"}
    manifest["page_proofs"]["4"]["anchor"]["offset"] += 1
    checkpoint.write_text(json.dumps(manifest))
    report = run_page_repair(**args)
    assert report["status"] == "passed", report["failures"]
    assert report["page_repair"]["restored_pages"] == [3, 4]
    assert json.loads(checkpoint.read_bytes())["page_proofs"]["4"]["anchor"]["offset"] == (
        manifest["page_proofs"]["3"]["anchor"]["offset"]
    )


@pytest.mark.parametrize(("tamper", "check"), [
    ("partial-proof", "page_repair_evidence"),
    ("anchor-offset", "page_repair_evidence"),
    ("reverse-proof", "page_repair_evidence"),
    ("loose-number", "page_repair_evidence"),
    ("extra-field", "page_repair_evidence"),
    ("reverse-markdown", "reader_markdown_matches_repaired_projection"),
    ("missing-image", "reader_file_inventory_and_image_bytes"),
    ("swapped-image", "reader_file_inventory_and_image_bytes"),
])
def test_illustration_validator_fails_closed_on_tampering(illustration_package, tamper, check) -> None:
    args, _, _ = illustration_package
    assert run_page_repair(**args)["status"] == "passed"
    candidate = args["candidate"]
    proof_path = candidate / "evidence/page-repair.json"
    manifest = json.loads(proof_path.read_bytes())
    proofs = manifest["page_proofs"]
    three = candidate / "reader/repairs/page-000003.png"
    four = candidate / "reader/repairs/page-000004.png"
    if tamper == "partial-proof":
        proofs["4"] = None
    elif tamper == "anchor-offset":
        proofs["4"]["anchor"]["offset"] += 1
    elif tamper == "reverse-proof":
        proofs["4"]["pages"].reverse()
    elif tamper == "loose-number":
        proofs["4"]["dpi"] = float(proofs["4"]["dpi"])
    elif tamper == "extra-field":
        proofs["4"]["anchor"]["unexpected"] = "data"
    elif tamper == "reverse-markdown":
        index = candidate / "reader/index.md"
        third = b"![Source PDF page 3](repairs/page-000003.png)\n\n"
        fourth = b"![Source PDF page 4](repairs/page-000004.png)\n\n"
        index.write_bytes(index.read_bytes().replace(third + fourth, fourth + third))
    elif tamper == "missing-image":
        four.unlink()
    elif tamper == "swapped-image":
        four.write_bytes(three.read_bytes())
    proof_path.write_text(json.dumps(manifest))
    report = validate_package(candidate, args["source"], "all", page_repair=True)
    assert report["status"] == "failed" and report["failures"][-1]["code"] == check
    assert report["page_repair"]["resolved_pages"] == []
