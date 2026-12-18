from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path
from zipfile import ZipFile

import pytest

from adapters import mineru_reviewed_pages, repair_mineru_pages, validate_mineru_pdf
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
            extra_member=None, markdown_bytes=MARKDOWN, streams=None, page_count=3, reader_name="custom name.md"):
    source = tmp_path / "book.pdf"
    write_pdf(source, streams=streams)
    root = tmp_path / "run"
    reader = root / "reader"
    evidence = root / "evidence"
    (reader / "images").mkdir(parents=True)
    evidence.mkdir()
    markdown = reader / reader_name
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


@pytest.mark.parametrize("change", [None, "text", "missing-bounds", "moved-glyph", "extra-margin-mark", "body-mark"])
def test_page_proof_requires_exact_text_layout_and_pixels(tmp_path, monkeypatch, change) -> None:
    # A synthetic fingerprint exercises the real recognizer without embedding the downloader text.
    raw_text = b"x" * 337
    dimensions = ["432", "648"]
    word = ["word", "417", "14", "420", "37"]
    layout = [*dimensions, [word] * 42]
    layout_bytes = json.dumps(layout, separators=(",", ":")).encode()
    expected_pixels = bytearray(b"\xff" * (800 * 1200 * 3))
    expected_pixels[3 * (800 * 26 + 771)] = 0
    pixels = expected_pixels.copy()
    if change == "extra-margin-mark":
        pixels[3 * (800 * 26 + 772)] = 0
    if change == "body-mark":
        pixels[3 * (800 * 26 + 400)] = 254
        expected_pixels = pixels  # Even a matching raster digest cannot waive the white area check.
    def digest(value):
        return hashlib.sha256(value).hexdigest()

    proof = {"text_sha256": digest(raw_text), "layout_sha256": digest(layout_bytes),
             "rgb_sha256": digest(expected_pixels)}
    if change == "moved-glyph":
        word[1] = "415"
    xmin = "" if change == "missing-bounds" else f' xMin="{word[1]}"'
    xml = ('<page xmlns="http://www.w3.org/1999/xhtml" width="432" height="648">'
           + f'<word{xmin} yMin="14" xMax="420" yMax="37">word</word>' * 42 + '</page>').encode()

    raster_calls = []

    def inspect(command, **kwargs):
        assert kwargs["strict"] is True
        if command[0] == "pdftoppm":
            raster_calls.append(command)
            return b"P6\n800 1200\n255\n" + pixels
        if "-bbox" in command:
            return xml
        return (b"y" if change == "text" else b"x") + raw_text[1:] + b"\n\f"

    monkeypatch.setattr(validate_mineru_pdf, "WILEY_WATERMARK_PROOF", proof)
    monkeypatch.setattr(validate_mineru_pdf, "_pdf_tool", inspect)
    assert validate_mineru_pdf.wiley_watermark_proof(tmp_path / "book.pdf", 2) == (proof if change is None else None)
    if change in {"text", "missing-bounds", "moved-glyph"}:
        assert not raster_calls


def test_watermark_probes_reject_success_with_tool_diagnostics(tmp_path, monkeypatch) -> None:
    output = subprocess.CompletedProcess(["pdftotext"], 0, b"partial output", b"private diagnostic details")
    monkeypatch.setattr(validate_mineru_pdf.subprocess, "run", lambda *_args, **_kwargs: output)
    with pytest.raises(ValueError, match=r"^pdftotext could not inspect the source without diagnostics$"):
        validate_mineru_pdf.wiley_watermark_proof(tmp_path / "book.pdf", 2)


@pytest.fixture
def repair_case(tmp_path, monkeypatch):
    streams = [b"BT /F1 12 Tf 20 50 Td (Page one) Tj ET", b"BT /F1 12 Tf 20 50 Td (Page two) Tj ET",
               b"10 10 70 70 re f", b"BT /F1 12 Tf 20 50 Td (Page four) Tj ET"]
    base, source, _, _ = package(tmp_path, pages="all", indices=(0, 1, 2, 3), empty=(1, 2),
                                 streams=streams, page_count=4, reader_name="index.md")
    calls = {"worker": [], "validator": []}
    watermark_pages = {2}

    def recognize(role, page):
        calls[role].append(page)
        if page in watermark_pages:
            return validate_mineru_pdf.WILEY_WATERMARK_PROOF.copy()
        return None

    monkeypatch.setattr(repair_mineru_pages, "wiley_watermark_proof", lambda _source, page: recognize("worker", page))
    monkeypatch.setattr(validate_mineru_pdf, "wiley_watermark_proof", lambda _source, page: recognize("validator", page))
    args = {"base": base, "source": source, "candidate": tmp_path / "private" / "candidate", "pages": [2, 3],
            "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(), "repair_id": "one", "task_id": "book",
            "run_id": "collection", "cancelled": lambda: False, "progress": lambda *_: None}
    return args, watermark_pages, calls


def test_candidate_resume_reuses_exact_checkpoint_and_keeps_visual_page_unresolved(repair_case) -> None:
    args, _, calls = repair_case
    progress = []
    kwargs = {**args, "progress": lambda *row: progress.append(row),
              "cancelled": lambda: bool(progress and progress[-1][1] == [2])}
    worker = repair_mineru_pages.run_page_repair
    candidate = args["candidate"]
    evidence = candidate / "evidence/page-repair.json"
    report_path = candidate / "reports/validation-result.json"
    assert worker(**kwargs) is None
    assert not report_path.exists() and not (candidate / "reader").exists()
    assert json.loads(evidence.read_bytes())["page_proofs"] == {"2": validate_mineru_pdf.WILEY_WATERMARK_PROOF}
    assert calls == {"worker": [2], "validator": []}

    progress.clear()
    report = worker(**{**args, "progress": lambda *row: progress.append(row)})
    assert calls == {"worker": [2, 3], "validator": [2]}
    assert progress[0] == ("running", [2], [2])
    assert progress[-1] == ("validating", [2, 3], [2])
    assert json.loads(report_path.read_bytes()) == report
    assert report["status"] == "needs-review"
    assert report["page_repair"]["resolved_pages"] == [2]
    assert report["page_repair"]["unresolved_pages"] == [3]
    assert [failure["page"] for failure in report["failures"]] == [3]

    forged = json.loads(evidence.read_bytes())
    forged["page_proofs"]["3"] = forged["page_proofs"]["2"]
    evidence.write_text(json.dumps(forged), encoding="utf-8")
    replay = validate_package(candidate, args["source"], "all", page_repair=True)
    assert replay["status"] == "failed"
    assert replay["failures"][-1]["code"] == "page_repair_evidence"


@pytest.mark.parametrize("terminal_status", ["passed", "needs-review"])
def test_resume_replays_terminal_report_without_rewriting_candidate(repair_case, terminal_status) -> None:
    args, watermark_pages, calls = repair_case
    if terminal_status == "passed":
        watermark_pages.add(3)
    worker = repair_mineru_pages.run_page_repair
    report = worker(**args)
    assert report["status"] == terminal_status, report["failures"]
    candidate = args["candidate"]
    report_path = candidate / "reports/validation-result.json"
    assert json.loads(report_path.read_bytes()) == report

    def snapshot():
        files = {}
        for path in [candidate, *candidate.rglob("*")]:
            info = path.stat()
            files[path] = (info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns,
                           path.read_bytes() if path.is_file() else None)
        return files

    before = snapshot()
    calls["worker"].clear()
    calls["validator"].clear()
    assert worker(**args) == report
    assert calls == {"worker": [], "validator": report["page_repair"]["resolved_pages"]}
    assert snapshot() == before


@pytest.mark.parametrize("tamper", ["asset", "report"])
def test_resume_rebuilds_instead_of_reusing_invalid_terminal_candidate(repair_case, tamper) -> None:
    args, _, _ = repair_case
    worker = repair_mineru_pages.run_page_repair
    report = worker(**args)
    assert report["status"] == "needs-review"
    candidate = args["candidate"]
    report_path = candidate / "reports/validation-result.json"
    asset = candidate / "reader" / FIGURE
    if tamper == "asset":
        asset.write_bytes(b"tampered image bytes")
    else:
        report_path.write_text(json.dumps({**report, "status": "passed"}), encoding="utf-8")

    assert worker(**args) == report
    assert asset.read_bytes() == FIGURE_BYTES
    assert json.loads(report_path.read_bytes()) == report
    assert validate_package(candidate, args["source"], "all", page_repair=True) == report


def test_resume_rejects_terminal_candidate_with_stale_base_archive(repair_case) -> None:
    args, _, _ = repair_case
    worker = repair_mineru_pages.run_page_repair
    report = worker(**args)
    assert report["status"] == "needs-review"
    archive_path = args["base"] / "evidence/raw.zip"
    with ZipFile(archive_path, "a") as archive:
        archive.comment = b"Updated base archive"
    publication_path = args["base"] / "evidence/publication.json"
    publication = json.loads(publication_path.read_bytes())
    publication["archive_sha256"] = hashlib.sha256(archive_path.read_bytes()).hexdigest()
    publication_path.write_text(json.dumps(publication), encoding="utf-8")

    assert validate_package(args["candidate"], args["source"], "all", page_repair=True) == report
    with pytest.raises(ValueError, match="does not match the current base archive and reader"):
        worker(**args)


def test_resume_rechecks_changed_checkpoint_and_rejects_other_attempt(repair_case) -> None:
    args, _, calls = repair_case
    worker = repair_mineru_pages.run_page_repair
    assert worker(**args)["status"] == "needs-review"
    evidence = args["candidate"] / "evidence/page-repair.json"
    data = json.loads(evidence.read_bytes())
    data["page_proofs"]["2"]["layout_sha256"] = "0" * 64
    evidence.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="belongs to another attempt"):
        worker(**(args | {"run_id": "other"}))
    assert json.loads(evidence.read_bytes()) == data
    calls["worker"].clear()
    assert worker(**args)["page_repair"]["resolved_pages"] == [2]
    assert calls["worker"] == [2]


def test_inspection_only_reports_verifiable_pages_and_blocks_foreign_binding(repair_case) -> None:
    args, _, _ = repair_case
    assert repair_mineru_pages.run_page_repair(**args)["status"] == "needs-review"
    evidence = args["candidate"] / "evidence"
    manifest = json.loads((evidence / "page-repair.json").read_bytes())
    binding = {key: value for key, value in manifest["binding"].items() if key != "index_sha256"}
    inspect = repair_mineru_pages.inspect_page_checkpoints
    assert inspect(args["candidate"], args["base"], binding) == ([2, 3], [2], "saved")
    (evidence / "page-repair-checkpoints/2.json").unlink()
    assert inspect(args["candidate"], args["base"], binding) == ([3], [], "invalid")
    assert inspect(args["candidate"], args["base"], {**binding, "run_id": "other"}) == ([], [], "identity")
    assert json.loads((evidence / "page-repair.json").read_bytes()) == manifest


def _stop_after(args, pages, progress):
    return repair_mineru_pages.run_page_repair(**(args | {
        "progress": lambda *row: progress.append(row),
        "cancelled": lambda: bool(progress and progress[-1][1] == pages),
    }))


def test_resume_keeps_unmatched_page_checked_and_replays_blank_proof(repair_case, monkeypatch) -> None:
    args, watermark_pages, calls = repair_case
    watermark_pages.clear()
    proof = {"kind": "press-trim-blank", "version": 1, "page": 3, "source_sha256": args["source_sha256"]}
    blank_calls = {"worker": [], "validator": []}

    def recognize(role, page):
        blank_calls[role].append(page)
        return proof if page == 3 else None

    monkeypatch.setattr(repair_mineru_pages, "press_blank_proof", lambda _, page: recognize("worker", page))
    monkeypatch.setattr(validate_mineru_pdf, "press_blank_proof", lambda _, page: recognize("validator", page))
    progress = []
    assert _stop_after(args, [2], progress) is None
    progress.clear()
    assert _stop_after(args, [2, 3], progress) is None
    assert progress == [("running", [2], []), ("running", [2, 3], [3])]
    assert not (args["candidate"] / "reader").exists()
    progress.clear()

    options = args | {"progress": lambda *row: progress.append(row)}
    worker = repair_mineru_pages.run_page_repair
    report = worker(**options)
    assert progress == [("running", [2, 3], [3]), ("validating", [2, 3], [3])]
    assert blank_calls == {"worker": [2, 3], "validator": [3]}
    assert calls == {"worker": [2, 3], "validator": []}
    assert report["status"] == "needs-review"
    assert report["page_repair"]["blank_pages"] == [3]
    assert report["page_repair"]["unresolved_pages"] == [2]
    assert [finding["page"] for finding in report["failures"]] == [2]

    monkeypatch.setattr(validate_mineru_pdf, "press_blank_proof", lambda *_: None)
    report = worker(**options)
    assert report["status"] == "failed"
    assert report["failures"][-1]["code"] == "page_repair_evidence"


def test_resume_retries_explicit_probe_error(repair_case, monkeypatch) -> None:
    args, _, calls = repair_case

    def unavailable(*_):
        raise subprocess.TimeoutExpired("pdftoppm", timeout=1)

    progress = []
    with monkeypatch.context() as patch:
        patch.setattr(repair_mineru_pages, "wiley_watermark_proof", unavailable)
        with pytest.raises(subprocess.TimeoutExpired) as failure:
            _stop_after(args, [2], progress)
        assert (failure.value.page_repair_stage, failure.value.page_repair_page) == ("probe", 2)
    assert progress == [("running", [], [])]
    progress.clear()
    report = repair_mineru_pages.run_page_repair(**(args | {"progress": lambda *row: progress.append(row)}))
    assert progress[0] == ("running", [], [])
    assert calls == {"worker": [2, 3], "validator": [2]}
    assert report["page_repair"]["resolved_pages"] == [2]


@pytest.mark.parametrize("incompatible", ["legacy", "manifest-version", "rules", "receipt-binding", "orphan"])
def test_resume_checks_incompatible_or_uncommitted_entries(repair_case, monkeypatch, incompatible) -> None:
    args, watermark_pages, calls = repair_case
    watermark_pages.clear()
    worker = repair_mineru_pages.run_page_repair
    evidence = args["candidate"] / "evidence"
    checkpoint = evidence / "page-repair.json"
    receipt = evidence / "page-repair-checkpoints/2.json"
    if incompatible == "orphan":
        save = repair_mineru_pages._write_json_atomic

        def interrupted(path, record):
            if path == checkpoint and record["page_proofs"]:
                raise OSError("interrupted before page commit")
            save(path, record)

        with monkeypatch.context() as patch:
            patch.setattr(repair_mineru_pages, "_write_json_atomic", interrupted)
            with pytest.raises(OSError, match="interrupted before page commit"):
                worker(**args)
        assert receipt.exists()
        assert json.loads(checkpoint.read_bytes())["page_proofs"] == {}
    else:
        assert _stop_after(args, [2], []) is None
        if incompatible == "legacy":
            receipt.unlink()
        else:
            path, key = {"manifest-version": (checkpoint, "version"), "rules": (receipt, "rules_sha256"),
                         "receipt-binding": (receipt, "binding_sha256")}[incompatible]
            data = json.loads(path.read_bytes())
            data[key] = "incompatible"
            path.write_text(json.dumps(data))

    calls["worker"].clear()
    progress = []
    watermark_pages.add(2)
    report = worker(**(args | {"progress": lambda *row: progress.append(row)}))
    assert progress[0] == ("running", [], [])
    assert calls == {"worker": [2, 3], "validator": [2]}
    assert report["page_repair"]["unresolved_pages"] == [3]


@pytest.mark.parametrize("change", ["source", "archive", "reader"])
def test_resume_rejects_changed_base_inputs(repair_case, change) -> None:
    args, _, calls = repair_case
    worker = repair_mineru_pages.run_page_repair
    assert _stop_after(args, [2], []) is None
    checkpoint = args["candidate"] / "evidence/page-repair.json"
    committed = checkpoint.read_bytes()
    archive = args["base"] / "evidence/raw.zip"
    if change == "archive":
        with ZipFile(archive, "a") as zipped:
            zipped.comment = b"new archive fingerprint"
        receipt = archive.with_name("publication.json")
        data = json.loads(receipt.read_bytes())
        data["archive_sha256"] = hashlib.sha256(archive.read_bytes()).hexdigest()
        receipt.write_text(json.dumps(data))
        with pytest.raises(ValueError, match="does not match the current base archive and reader"):
            worker(**args)
    else:
        if change == "source":
            with args["source"].open("ab") as source:
                source.write(b"\n% changed PDF\n")
        else:
            (args["base"] / "reader/index.md").write_bytes(b"changed reader\n")
        report = worker(**args)
        assert report["status"] == "failed" and report["failures"][-1]["code"] == "page_repair_base"
    assert checkpoint.read_bytes() == committed
    assert calls == {"worker": [2], "validator": []}


def test_visual_review_requires_matching_receipt_raster_and_reader(repair_case):
    args, _, _ = repair_case
    source, base, candidate = (args[key] for key in ("source", "base", "candidate"))
    original = (base / "reader/index.md").read_bytes()
    raster = mineru_reviewed_pages.render_review_page(source, 3)
    receipt = {"method": "visual-inspection", "source_sha256": args["source_sha256"],
               "archive_sha256": hashlib.sha256((base / "evidence/raw.zip").read_bytes()).hexdigest(),
               "index_sha256": hashlib.sha256(original).hexdigest(), "pages": {
                   "3": {"action": "keep-page-image", "note": "Preserve the source mark at the end.",
                         "png_sha256": hashlib.sha256(raster).hexdigest(), "offset": len(original)},
               }}
    report = repair_mineru_pages.run_page_repair(**args, review_receipt=receipt)
    assert report["status"] == "passed", report["failures"]
    assert report["page_repair"]["restored_pages"] == [3]
    assert (candidate / "reader/repairs/page-000003.png").read_bytes() == raster
    assert (candidate / "reader/index.md").read_bytes().startswith(original)
    assert validate_package(candidate, source, "all", page_repair=True, review_receipt=receipt) == report
    manifest_path = candidate / "evidence/page-repair.json"
    manifest = json.loads(manifest_path.read_bytes())
    manifest_path.write_text(json.dumps({**manifest, "version": "mineru-page-repair-v2"}), encoding="utf-8")
    assert validate_package(candidate, source, "all", page_repair=True, review_receipt=receipt) == report
    assert validate_package(candidate, source, "all", page_repair=True)["status"] == "failed"
    receipt["pages"]["3"]["png_sha256"] = "0" * 64
    rejected = validate_package(candidate, source, "all", page_repair=True, review_receipt=receipt)
    assert rejected["status"] == "failed" and rejected["failures"][-1]["code"] == "page_repair_evidence"


@pytest.mark.parametrize("out_of_order", [False, True])
def test_adjacent_reviewed_pages_must_follow_physical_order(repair_case, out_of_order):
    args, _, _ = repair_case
    base, source, candidate = (args[key] for key in ("base", "source", "candidate"))
    original = (base / "reader/index.md").read_bytes()
    receipt = {
        "method": "visual-inspection", "source_sha256": args["source_sha256"],
        "archive_sha256": hashlib.sha256((base / "evidence/raw.zip").read_bytes()).hexdigest(),
        "index_sha256": hashlib.sha256(original).hexdigest(),
        "pages": {
            str(page): {"action": "keep-page-image", "note": "Keep the reviewed source page.",
                        "png_sha256": hashlib.sha256(mineru_reviewed_pages.render_review_page(source, page)).hexdigest(),
                        "offset": 0 if page == 3 and out_of_order else len(original)}
            for page in (3, 2)
        },
    }
    if out_of_order:
        with pytest.raises(ValueError, match="physical page order"):
            repair_mineru_pages.run_page_repair(**args, review_receipt=receipt)
        assert not (candidate / "reports/validation-result.json").exists()
        assert (base / "reader/index.md").read_bytes() == original
    else:
        report = repair_mineru_pages.run_page_repair(**args, review_receipt=receipt)
        assert report["status"] == "passed", report["failures"]
        reader = (candidate / "reader/index.md").read_bytes()
        assert len(original) < reader.index(b"repairs/page-000002.png") < reader.index(b"repairs/page-000003.png")
        assert validate_package(candidate, source, "all", page_repair=True, review_receipt=receipt) == report


@pytest.mark.parametrize("action", ["keep-page-image", "omit-noncontent"])
def test_reviewed_checkpoints_require_the_same_bound_receipt(repair_case, monkeypatch, action):
    args, _, _ = repair_case
    base, source, candidate = (args[key] for key in ("base", "source", "candidate"))
    archive_sha256 = hashlib.sha256((base / "evidence/raw.zip").read_bytes()).hexdigest()
    original = (base / "reader/index.md").read_bytes()
    raster = mineru_reviewed_pages.render_review_page(source, 3)
    review = {"action": action, "note": "Reviewed source page.", "png_sha256": hashlib.sha256(raster).hexdigest()}
    if action == "keep-page-image":
        review["offset"] = len(original)
    receipt = {"method": "visual-inspection", "source_sha256": args["source_sha256"],
               "archive_sha256": archive_sha256, "index_sha256": hashlib.sha256(original).hexdigest(),
               "pages": {"3": review}}
    options = args | {"base_archive_sha256": archive_sha256, "review_receipt": receipt}
    assert _stop_after(options, [2, 3], []) is None

    registered = {"id": args["repair_id"], "task_id": args["task_id"], "run_id": args["run_id"],
                  "source_sha256": args["source_sha256"], "archive_sha256": archive_sha256,
                  "target_pages": args["pages"]}
    inspect = repair_mineru_pages.inspect_page_checkpoints
    assert inspect(candidate, base, registered, review_receipt=receipt) == ([2, 3], [2, 3], "saved")
    assert inspect(candidate, base, registered) == ([], [], "invalid")

    worker_replays = []
    replay = repair_mineru_pages.reviewed_page

    def track(source, page, original, review):
        worker_replays.append(page)
        return replay(source, page, original, review)

    monkeypatch.setattr(repair_mineru_pages, "reviewed_page", track)
    worker = repair_mineru_pages.run_page_repair
    assert worker(**options)["status"] == "passed"
    assert worker_replays == []

    review["note"] = "Updated visual review."
    assert inspect(candidate, base, registered, review_receipt=receipt) == ([], [], "invalid")
    revised = worker(**options)
    assert worker_replays == [3]
    assert revised["status"] == "passed"
    assert revised["page_repair"]["visual_reviews"][0]["note"] == review["note"]


def test_explicit_repair_passes_with_exact_archive_reader_and_assets(repair_case) -> None:
    args, watermark_pages, _ = repair_case
    watermark_pages.add(3)
    base, source, candidate = (args[key] for key in ("base", "source", "candidate"))
    old = {path: path.read_bytes() for path in base.rglob("*") if path.is_file()}
    report = repair_mineru_pages.run_page_repair(**args)
    assert report["status"] == "passed", report["failures"]
    assert report["page_repair"] == {"id": "one", "task_id": "book", "run_id": "collection", "target_pages": [2, 3],
                                     "resolved_pages": [2, 3], "unresolved_pages": []}
    assert report["index_sha256"] == hashlib.sha256(MARKDOWN).hexdigest()
    assert report["asset_hashes"] == {FIGURE: hashlib.sha256(FIGURE_BYTES).hexdigest()}
    assert report == validate_package(candidate, source, "all", page_repair=True)
    original = validate_package(candidate, source, "all")
    assert original["status"] == "needs-review"
    assert "asset_hashes" not in original and "index_sha256" not in original and "page_repair" not in original
    assert old == {path: path.read_bytes() for path in old}
    assert all((candidate / path.relative_to(base)).read_bytes() == raw
               for path, raw in old.items() if path.name != "publication.json")
    assert validate_package(candidate, source, "2-3", page_repair=True)["status"] == "failed"
    manifest_path = candidate / "evidence/page-repair.json"
    manifest = json.loads(manifest_path.read_bytes())
    for version in ("wiley-side-watermark-v1", "mineru-page-repair-v2"):
        manifest_path.write_text(json.dumps({**manifest, "version": version}), encoding="utf-8")
        assert validate_package(candidate, source, "all", page_repair=True) == report
        assert repair_mineru_pages.run_page_repair(**args) == report
        assert json.loads(manifest_path.read_bytes())["version"] == version


@pytest.mark.parametrize("tamper", ["source_sha256", "archive_sha256", "index_sha256", "asset", "extra-proof"])
def test_independent_repair_rejects_tampered_binding_and_reader(repair_case, tamper) -> None:
    args, watermark_pages, _ = repair_case
    watermark_pages.add(3)
    assert repair_mineru_pages.run_page_repair(**args)["status"] == "passed"
    candidate = args["candidate"]
    if tamper == "asset":
        (candidate / "reader" / FIGURE).write_bytes(b"tampered image bytes")
    else:
        path = candidate / "evidence/page-repair.json"
        data = json.loads(path.read_bytes())
        if tamper == "extra-proof":
            data["page_proofs"]["1"] = data["page_proofs"]["2"]
        else:
            data["binding"][tamper] = "0" * 64
        path.write_text(json.dumps(data), encoding="utf-8")
    report = validate_package(candidate, args["source"], "all", page_repair=True)
    assert report["status"] == "failed"
    assert report["failures"][-1]["code"] == ("reader_file_inventory_and_image_bytes" if tamper == "asset"
                                               else "page_repair_evidence")


@pytest.mark.parametrize("change", [{"pages": [2]}, {"pages": [1, 2, 3]}, {"source_sha256": "0" * 64}])
def test_worker_writes_failure_without_dispatching_unbound_targets(repair_case, change) -> None:
    args, _, calls = repair_case
    report = repair_mineru_pages.run_page_repair(**(args | change))
    assert report["status"] == "failed"
    assert report["failures"][-1]["code"] == "page_repair_base"
    assert report["index_sha256"] is None and report["page_repair"]["resolved_pages"] == []
    assert json.loads((args["candidate"] / "reports/validation-result.json").read_bytes()) == report
    assert calls == {"worker": [], "validator": []}


def test_worker_keeps_probe_exceptions_unresolved_and_rejects_duplicate_workers(repair_case, monkeypatch) -> None:
    args, _, _ = repair_case
    worker = repair_mineru_pages.run_page_repair
    attempted = []

    def progress(*_):
        if not attempted:
            with pytest.raises(BlockingIOError):
                worker(**args)
            attempted.append(True)

    def failed_probe(_source, page):
        raise subprocess.TimeoutExpired("pdftoppm", timeout=60)

    monkeypatch.setattr(repair_mineru_pages, "wiley_watermark_proof", failed_probe)
    with pytest.raises(subprocess.TimeoutExpired):
        worker(**(args | {"progress": progress}))
    manifest = args["candidate"] / "evidence/page-repair.json"
    assert attempted and json.loads(manifest.read_bytes())["page_proofs"] == {}
    assert not (args["candidate"] / "reports/validation-result.json").exists()
    with pytest.raises(ValueError, match="separate output directory"):
        worker(**(args | {"candidate": args["base"] / "candidate"}))


@pytest.mark.parametrize("first_run", ["fresh", "interrupted", "damaged-payload"])
def test_front_matter_candidate_replays_insertion_and_new_asset(tmp_path, monkeypatch, first_run) -> None:
    old_markdown = b"Page content\n\n" + MARKDOWN
    streams = [b"10 10 70 70 re f BT /F1 10 Tf 18 50 Td (Cover) Tj ET",
               b"BT /F1 10 Tf 18 50 Td (Page content) Tj ET", b""]
    base, source, index, _ = package(tmp_path, pages="all", indices=(0, 1, 2), empty=(0, 2),
                                     streams=streams, reader_name="index.md", markdown_bytes=old_markdown)
    original_archive = (base / "evidence/raw.zip").read_bytes()
    candidate = tmp_path / "candidate"
    progress = []
    options = dict(
        base=base, source=source, candidate=candidate, pages=[1],
        source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
        repair_id="repair", task_id="book", run_id="collection", cancelled=lambda: False,
        progress=lambda *row: progress.append(row),
    )
    if first_run != "fresh":
        assert _stop_after(options, [1], []) is None
        assert not (candidate / "reader").exists()
        if first_run == "damaged-payload":
            receipt = candidate / "evidence/page-repair-checkpoints/1.json"
            data = json.loads(receipt.read_bytes())
            data["png"] = "d3Jvbmc="
            receipt.write_text(json.dumps(data))
    worker_replays = []
    recover = repair_mineru_pages.front_matter_recovery

    def track(source, page, *args):
        worker_replays.append(page)
        return recover(source, page, *args)

    monkeypatch.setattr(repair_mineru_pages, "front_matter_recovery", track)
    report = repair_mineru_pages.run_page_repair(**options)
    assert worker_replays == ([] if first_run == "interrupted" else [1])
    assert progress[0] == (("running", [1], [1]) if first_run == "interrupted" else ("running", [], []))
    assert report["status"] == "passed", report["failures"]
    assert report["page_repair"]["restored_pages"] == [1]
    assert report["selected_pages"] == [1, 2, 3]
    restored = (candidate / "reader/index.md").read_bytes()
    assert restored.endswith(old_markdown) and b"Cover" in restored[:-len(old_markdown)]
    assert index.read_bytes() == old_markdown
    assert (candidate / "evidence/raw.zip").read_bytes() == original_archive
    supplemental = candidate / "reader/repairs/page-000001.png"
    assert report["asset_hashes"]["repairs/page-000001.png"] == hashlib.sha256(supplemental.read_bytes()).hexdigest()
    assert validate_package(candidate, source, "all", page_repair=True) == report
    assert validate_package(candidate, source, "all")["status"] == "failed"
    supplemental.write_bytes(b"wrong image")
    failure = validate_package(candidate, source, "all", page_repair=True)
    assert failure["status"] == "failed"
    assert failure["failures"][-1]["code"] == "reader_file_inventory_and_image_bytes"


@pytest.mark.skipif(not getattr(repair_mineru_pages, "ILLUSTRATION_SEQUENCE_PAGES", ()),
                    reason="requires paired illustration support")
@pytest.mark.parametrize("missing_receipt", [False, True])
def test_resume_reuses_or_rebuilds_illustration_pair_together(tmp_path, monkeypatch, missing_receipt) -> None:
    text = b"BT /F1 12 Tf 20 50 Td (Page content) Tj ET"
    marks = b"10 10 70 70 re f"
    base, source, _, _ = package(tmp_path, pages="all", indices=range(5), empty=(2, 3),
                                 streams=[text, text, marks, marks, text], page_count=5, reader_name="index.md")
    candidate = tmp_path / "candidate"
    options = dict(base=base, source=source, candidate=candidate, pages=[3, 4],
                   source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                   repair_id="repair", task_id="book", run_id="collection", cancelled=lambda: False)
    calls = {"worker": 0, "validator": 0}

    def replay(role, original):
        calls[role] += 1
        result = []
        for page in options["pages"]:
            asset = f"repairs/page-{page:06d}.png"
            png = f"mock PNG for page {page}".encode()
            fragment = f"![Page {page}]({asset})\n\n".encode()
            proof = {"kind": repair_mineru_pages.ILLUSTRATION_SEQUENCE_KIND, "page": page, "pages": options["pages"],
                     "asset": asset, "source_png_sha256": hashlib.sha256(png).hexdigest(),
                     "fragment_sha256": hashlib.sha256(fragment).hexdigest(),
                     "anchor": {"offset": 0, "markdown_sha256": hashlib.sha256(original).hexdigest()}}
            result.append(repair_mineru_pages.FrontMatterRecovery(proof, asset, png, 0, fragment))
        return tuple(result)

    for module, role in [(repair_mineru_pages, "worker"), (validate_mineru_pdf, "validator")]:
        monkeypatch.setattr(module, "illustration_sequence_recovery",
                            lambda _, original, *_args, role=role, **_kw: replay(role, original))
    assert _stop_after(options, [3, 4], []) is None
    if missing_receipt:
        (candidate / "evidence/page-repair-checkpoints/4.json").unlink()
    progress = []
    report = repair_mineru_pages.run_page_repair(**(options | {"progress": lambda *row: progress.append(row)}))
    assert progress[0] == (("running", [], []) if missing_receipt else ("running", [3, 4], [3, 4]))
    assert calls == {"worker": 2 if missing_receipt else 1, "validator": 1}
    assert report["status"] == "passed", report["failures"]
    assert report["page_repair"]["restored_pages"] == [3, 4]


def tail_case(tmp_path, *, markdown=MARKDOWN, empty=(3, 4)):
    text = b"BT /F1 12 Tf 20 50 Td (Body text) Tj ET"
    mark = b"10 10 70 70 re f"
    base, source, _, _ = package(tmp_path, pages="all", indices=tuple(range(5)), empty=empty,
                                 omitted_blocks=True, streams=[text, mark, text, mark + b" " + text, mark],
                                 page_count=5, reader_name="index.md", markdown_bytes=markdown)
    return {"base": base, "source": source, "candidate": tmp_path / "candidate",
            "pages": [index + 1 for index in empty], "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
            "repair_id": "tail", "task_id": "book", "run_id": "collection",
            "cancelled": lambda: False, "progress": lambda *_: None}


def test_tail_images_are_standalone_ordered_and_preserve_archive(tmp_path):
    original = MARKDOWN.rstrip(b"\n").replace(b"\n", b"\r\n")
    args = tail_case(tmp_path, markdown=original)
    base, source, candidate = (args[key] for key in ("base", "source", "candidate"))
    report = repair_mineru_pages.run_page_repair(**args)
    assert report["status"] == "passed", report["failures"]
    assert report["page_repair"]["restored_pages"] == [4, 5]
    assert "blank_pages" not in report["page_repair"]
    repaired = (candidate / "reader/index.md").read_bytes()
    assert repaired.startswith(original + b"\r\n\r\n")
    assert repaired.index(b"repairs/page-000004.png") < repaired.index(b"repairs/page-000005.png")
    assert b"Body text" not in repaired[len(original):]
    assert (base / "reader/index.md").read_bytes() == original
    assert (candidate / "evidence/raw.zip").read_bytes() == (base / "evidence/raw.zip").read_bytes()
    proof = json.loads((candidate / "evidence/page-repair.json").read_bytes())["page_proofs"]["4"]
    assert proof["kind"] == "trailing-source-page"
    assert proof["anchor"] == {"offset": len(original), "last_block_page": 3,
                               "markdown_sha256": hashlib.sha256(original).hexdigest()}
    assert report == validate_package(candidate, source, "all", page_repair=True)


@pytest.mark.parametrize("suffix", [b"\n~~~\nopen fence", b"\n<details>\n\nUnclosed HTML",
                                     b"\n<!-- incomplete HTML comment"])
def test_tail_rejects_unproven_markdown_boundary(tmp_path, suffix):
    original = MARKDOWN + suffix
    args = tail_case(tmp_path, markdown=original)
    report = repair_mineru_pages.run_page_repair(**args)
    assert report["status"] == "needs-review", report["failures"]
    assert report["page_repair"]["unresolved_pages"] == [4, 5]
    assert (args["candidate"] / "reader/index.md").read_bytes() == original


def test_resolving_tail_does_not_release_a_book_with_unproven_interior_page(tmp_path):
    args = tail_case(tmp_path, empty=(1, 3, 4))
    report = repair_mineru_pages.run_page_repair(**args)
    assert report["status"] == "needs-review", report["failures"]
    assert report["page_repair"]["restored_pages"] == [4, 5]
    assert report["page_repair"]["unresolved_pages"] == [2]
    assert not (args["candidate"] / "reader/repairs/page-000002.png").exists()


def test_tail_rejects_a_book_without_any_archived_page_blocks(tmp_path):
    args = tail_case(tmp_path, empty=tuple(range(5)))
    report = repair_mineru_pages.run_page_repair(**args)
    assert report["status"] == "needs-review", report["failures"]
    assert report["page_repair"]["unresolved_pages"] == [1, 2, 3, 4, 5]
    assert not (args["candidate"] / "reader/repairs").exists()


@pytest.mark.parametrize("offset", [None, 0, len(MARKDOWN)])
def test_tail_respects_registered_visual_decisions(tmp_path, offset):
    args = tail_case(tmp_path)
    evidence = args["base"] / "evidence/raw.zip"
    png = mineru_reviewed_pages.render_review_page(args["source"], 5)
    review = {"action": "omit-noncontent", "note": "Visually checked.",
              "png_sha256": hashlib.sha256(png).hexdigest()}
    if offset is not None:
        review.update(action="keep-page-image", offset=offset)
    receipt = {"method": "visual-inspection", "source_sha256": args["source_sha256"],
               "archive_sha256": hashlib.sha256(evidence.read_bytes()).hexdigest(),
               "index_sha256": hashlib.sha256(MARKDOWN).hexdigest(), "pages": {"5": review}}
    report = repair_mineru_pages.run_page_repair(**args, review_receipt=receipt)
    summary = report["page_repair"]
    assert summary["visual_reviews"][0]["action"] == review["action"]
    if offset == 0:
        assert report["status"] == "needs-review" and summary["unresolved_pages"] == [4]
        assert summary["restored_pages"] == [5]
    else:
        assert report["status"] == "passed", report["failures"]
        assert summary["restored_pages"] == ([4] if offset is None else [4, 5])


@pytest.mark.parametrize("tamper", ["last-page", "offset", "fragment", "png", "reader", "v2"])
def test_independent_tail_replay_rejects_tampering(tmp_path, tamper):
    args = tail_case(tmp_path)
    assert repair_mineru_pages.run_page_repair(**args)["status"] == "passed"
    candidate = args["candidate"]
    code = "page_repair_evidence"
    if tamper == "png":
        (candidate / "reader/repairs/page-000005.png").write_bytes(b"tampered PNG")
        code = "reader_file_inventory_and_image_bytes"
    elif tamper == "reader":
        reader = candidate / "reader/index.md"
        reader.write_bytes(reader.read_bytes().replace(b"page-000004.png", b"page-000005.png"))
        code = "reader_markdown_matches_repaired_projection"
    else:
        path = candidate / "evidence/page-repair.json"
        manifest = json.loads(path.read_bytes())
        proof = manifest["page_proofs"]["5"]
        if tamper == "last-page":
            proof["anchor"]["last_block_page"] = 4
        elif tamper == "offset":
            proof["anchor"]["offset"] -= 1
        elif tamper == "fragment":
            proof["fragment_sha256"] = "0" * 64
        else:
            manifest["version"] = "mineru-page-repair-v2"
        path.write_text(json.dumps(manifest), encoding="utf-8")
    report = validate_package(candidate, args["source"], "all", page_repair=True)
    assert report["status"] == "failed" and report["failures"][-1]["code"] == code


@pytest.mark.parametrize("corrupt", [False, True])
def test_tail_resume_reuses_only_intact_page_checkpoints(tmp_path, monkeypatch, corrupt):
    args = tail_case(tmp_path)
    checked = []
    worker = repair_mineru_pages.run_page_repair
    assert worker(**(args | {"progress": lambda _, pages, __: checked.extend(pages),
                             "cancelled": lambda: checked == [4]})) is None
    if corrupt:
        path = args["candidate"] / "evidence/page-repair-checkpoints/4.json"
        record = json.loads(path.read_bytes())
        record["fragment"] = "YQ=="
        path.write_text(json.dumps(record), encoding="utf-8")
    originally = repair_mineru_pages.tail_page_recovery
    rerendered = []

    def record_probe(source, page, *rest):
        rerendered.append(page)
        return originally(source, page, *rest)

    monkeypatch.setattr(repair_mineru_pages, "tail_page_recovery", record_probe)
    report = worker(**args)
    assert report["status"] == "passed", report["failures"]
    assert rerendered == ([4, 5] if corrupt else [5])
    assert report == validate_package(args["candidate"], args["source"], "all", page_repair=True)


def test_resume_reconsiders_historical_unresolved_tail(tmp_path, monkeypatch):
    args = tail_case(tmp_path)
    worker = repair_mineru_pages.run_page_repair
    with monkeypatch.context() as mock:
        mock.setattr(repair_mineru_pages, "tail_page_recovery", lambda *_: None)
        prior = worker(**args)
    assert prior["status"] == "needs-review"
    path = args["candidate"] / "evidence/page-repair.json"
    manifest = json.loads(path.read_bytes())
    manifest["version"] = "mineru-page-repair-v2"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    assert validate_package(args["candidate"], args["source"], "all", page_repair=True) == prior
    assert worker(**args)["status"] == "passed"
