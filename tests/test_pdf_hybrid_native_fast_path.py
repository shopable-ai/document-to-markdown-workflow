from pathlib import Path
import json
import os
import shutil
import subprocess
import sys

import pytest

from adapters import run_pdf_batches as batch
from adapters import lan_pdf_markdown_batch as collection
from adapters import lan_pdf_markdown_graph as graph
from adapters import pdf_hybrid_blank_page_proof as blank_proof
from adapters import pdf_hybrid_output_validator as validator


def _synthetic_text_pdf(path: Path, *, blank: bool = False, contents: tuple[bytes | None, ...] | None = None) -> None:
    content = (
        b"BT /F1 12 Tf 72 44 Td "
        b"(This synthetic source has three ordinary lines of visible native text.) Tj "
        b"0 -18 Td (The second line keeps its punctuation and position in the page.) Tj "
        b"0 -18 Td (The last line confirms that the reader retains the entire text.) Tj ET"
    )
    streams = [content if value is None else value for value in contents] if contents else [b"" if blank else content]
    kids = b" ".join(b"%d 0 R" % (4 + 2 * i) for i in range(len(streams)))
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Count %d /Kids [%s] >>" % (len(streams), kids),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for i, stream in enumerate(streams):
        objects += [
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 56] "
            b"/Resources << /Font << /F1 3 0 R >> >> /Contents %d 0 R >>" % (5 + 2 * i),
            b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        ]
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for number, obj in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf += b"%d 0 obj\n%s\nendobj\n" % (number, obj)
    startxref = len(pdf)
    pdf += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets[1:]:
        pdf += b"%010d 00000 n \n" % offset
    pdf += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, startxref)
    path.write_bytes(pdf)


def test_synthetic_native_pdf_reaches_reader_without_any_page_render(tmp_path, monkeypatch):
    if not all(shutil.which(tool) for tool in ("pdfinfo", "pdftotext", "pdfimages")):
        pytest.skip("Poppler tools unavailable")
    python = batch.BUNDLED_PDF_PYTHON if batch.BUNDLED_PDF_PYTHON.is_file() else sys.executable
    if subprocess.run([str(python), "-c", "import pdfplumber"], capture_output=True, timeout=10).returncode:
        pytest.skip("production PDF extraction runtime unavailable")
    source = tmp_path / "source.pdf"
    _synthetic_text_pdf(source)
    monkeypatch.setenv("WORKFLOW_PDF_RESOURCE_SLOT_ROOT", str(tmp_path / "slots"))
    root = tmp_path / "engineering"
    root.mkdir()
    monkeypatch.setattr(batch.page_router, "inspect_rendered_structure",
                        lambda *args: pytest.fail("plain native page should not render"))
    monkeypatch.setattr(batch, "_ollama_healthcheck", lambda: pytest.fail("no remote model should be required"))
    from adapters import pdf_scan_ocr
    monkeypatch.setattr(pdf_scan_ocr, "collect", lambda *a, **k: pytest.fail("no OCR on the native fast path"))
    def observe_slot(stage):
        assert stage is None
        slot_calls.append(stage)

    slot_calls = []
    code, result = batch.run_page_batches(source=source, output_root=tmp_path, pages="all", batch_size=1,
                                          timeout=30, context_mode="independent", context_window=1,
                                          resume_package=root, hybrid=True, local_ocr_jobs=4,
                                          hybrid_slot_progress=observe_slot)
    assert code == 0, result
    assert slot_calls == [None, None]  # Image probe and first pass; no second OCR slot.
    assert validator.validate_package(root, source, replay_jobs=4)["status"] == "passed"
    audit = json.loads((root / "reports/reader-visual-audit.json").read_bytes())
    assert audit["version"] == "3.1.0"
    assert audit["verified_no_page_image"] == [1]
    assert audit["unverified_no_page_image"] == []
    assert not any((root / "assets").iterdir())
    assert not (root / "reader/assets").exists()
    assert (root / "reader/index.md").read_bytes() == (root / "index.md").read_bytes()


@pytest.mark.parametrize("change", ["replace-source", "wrong-parent", "out-of-range-page"])
def test_native_child_rejects_invalid_parent_preflight_before_output(tmp_path, monkeypatch, change):
    source = tmp_path / "source.pdf"
    _synthetic_text_pdf(source)
    parent = os.getpid() + (1 if change == "wrong-parent" else 0)
    receipt = json.dumps([parent, str(source.resolve()), batch.sha256(source),
                          batch.task_guard.source_stat_signature(source), 1])
    if change == "replace-source":
        replacement = tmp_path / "replacement.pdf"
        replacement.write_bytes(source.read_bytes())
        replacement.replace(source)  # Same bytes and size, different file identity.
    output = tmp_path / "engineering"
    monkeypatch.setenv("WORKFLOW_PDF_RESOURCE_SLOT_ROOT", str(tmp_path / "slots"))
    command = batch._native_page_command(
        page_python=sys.executable, source=source.resolve(), pages_root=output,
        page=2 if change == "out-of-range-page" else 1, parent_pdf_preflight=receipt,
    )
    result = subprocess.run(command, capture_output=True, text=True, timeout=15)
    assert result.returncode == 2, result.stderr
    report = json.loads(result.stdout)
    assert report["status"] == "failed"
    expected = {"replace-source": "source changed after parent PDF preflight",
                "wrong-parent": "invalid parent PDF preflight",
                "out-of-range-page": "outside source range"}
    assert expected[change] in report["error"]
    assert not list(output.glob("page-*"))


def test_blank_page_proof_replays_through_full_validator(tmp_path, monkeypatch):
    if not all(shutil.which(tool) for tool in ("pdfinfo", "pdftotext", "pdftoppm", "pdfimages")):
        pytest.skip("Poppler tools unavailable")
    pytest.importorskip("pdfplumber")
    pytest.importorskip("PIL")
    monkeypatch.setenv("WORKFLOW_PDF_RESOURCE_SLOT_ROOT", str(tmp_path / "slots"))
    source = tmp_path / "blank.pdf"
    _synthetic_text_pdf(source, blank=True)
    root = tmp_path / "engineering"
    root.mkdir()
    code, result = batch.run_page_batches(source=source, output_root=tmp_path, pages="all", batch_size=1,
                                          timeout=30, context_mode="independent", context_window=1,
                                          resume_package=root, hybrid=True)
    assert code == 1 and result["status"] == "needs-review", result
    tracked = [root / name for name in ("index.md", "reader/index.md", "page-units/p001.md",
                                        validator.READER_AUDIT, validator.READER_VALIDATION)]
    before = {path: path.read_bytes() for path in tracked}
    original, original_sha = validator.read_reader_audit(root / validator.READER_AUDIT)
    proof = blank_proof.build(root, source, original, original_sha, [1])
    proof_path = root / validator.READER_BLANK_PROOF
    proof_path.write_text(json.dumps(proof))
    verified = validator.validate_package(root, source)
    assert verified["status"] == "passed", verified
    assert verified["reader_visual"]["verified_blank_pages"] == [1]
    assert verified["reader_visual"]["unverified_no_page_image"] == []
    assert {path: path.read_bytes() for path in tracked} == before
    proof["pages"][0]["raster"]["rgb_sha256"] = "0" * 64
    proof_path.write_text(json.dumps(proof))
    assert validator.validate_package(root, source)["status"] == "failed"
    proof_path.write_text('{"pages":[')  # interrupted or corrupt sidecar fails closed
    assert validator.validate_package(root, source)["status"] == "failed"
    source.write_bytes(source.read_bytes() + b"\n% changed source fingerprint\n")
    with pytest.raises(ValueError, match="does not bind the live source"):
        blank_proof.build(root, source, original, original_sha, [1])


@pytest.mark.parametrize("stop", ["disk", "nonwhite", "interrupt"])
def test_windowed_reader_uses_independent_blank_proof_without_rewriting_evidence(tmp_path, monkeypatch, stop):
    if not all(shutil.which(tool) for tool in ("pdfinfo", "pdftotext", "pdftoppm", "pdfimages")):
        pytest.skip("Poppler tools unavailable")
    pytest.importorskip("pdfplumber")
    pytest.importorskip("PIL")
    monkeypatch.setenv("WORKFLOW_PDF_RESOURCE_SLOT_ROOT", str(tmp_path / "slots"))
    source, root = tmp_path / "source.pdf", tmp_path / "engineering"
    _synthetic_text_pdf(source, contents=(b"", b"", None))
    root.mkdir()

    def run():
        return batch.run_page_batches(source=source, output_root=tmp_path, resume_package=root,
                                      hybrid=True, local_ocr_jobs=4, batch_size=1, timeout=30,
                                      hybrid_slot_progress=lambda _stage: None)

    proof = root / validator.READER_BLANK_PROOF
    receipt = root / validator.READER_VALIDATION
    with monkeypatch.context() as changes:
        if stop == "disk":
            def disk_check(_path, *, phase, write_bytes=0, **_kwargs):
                if phase == "reader-blank-proof":
                    raise batch.disk_guard.DiskFloorReached(free_bytes=100, floor_bytes=100,
                                                           phase=phase, write_bytes=write_bytes)

            changes.setattr(batch.disk_guard, "check", disk_check)
            with pytest.raises(batch.disk_guard.DiskFloorReached, match="reader-blank-proof"):
                run()  # The graph CLI translates this sentinel to a resumable exit.
            assert not receipt.exists()
        elif stop == "interrupt":
            replace = Path.replace

            def replace_receipt(path, target):
                if target == receipt:
                    assert proof.is_file()
                    raise KeyboardInterrupt
                return replace(path, target)

            changes.setattr(Path, "replace", replace_receipt)
            with pytest.raises(KeyboardInterrupt):
                run()
            assert not receipt.exists()
        else:
            raster = blank_proof._raster

            def nonwhite(pdf, page):
                if page == 2:
                    raise ValueError("not a white raster")
                return raster(pdf, page)

            changes.setattr(blank_proof, "_raster", nonwhite)
            code, result = run()
            assert code == 1 and result["status"] == "needs-review", result
            assert json.loads(receipt.read_text())["status"] == "needs-review"
    assert proof.exists() is (stop == "interrupt")

    tracked = [root / rel for rel in (validator.READER_AUDIT, "page-units/p001.md", "page-units/p002.md",
                                      "index.md", "reader/index.md")]
    before = {path: path.read_bytes() for path in tracked}
    code, result = run()
    if stop == "nonwhite":
        # Committed evidence never gets regenerated during an ordinary replay.
        assert code == 1 and not proof.exists(), result
    else:
        assert code == 0, result
        assert json.loads(receipt.read_text())["status"] == "needs-review"
        verdict = validator.validate_package(root, source, replay_jobs=4)
        assert verdict["status"] == "passed", verdict
        assert verdict["reader_visual"]["verified_blank_pages"] == [1, 2]
        assert collection._inspect_final_completion(
            root, source_path=str(source), source_sha256=batch.sha256(source), requested_pages="all",
            replay_hybrid=True, replay_jobs=4,
        )["accepted"] is True
    assert {path: path.read_bytes() for path in tracked} == before


def test_blank_proof_partially_verified_then_replayed_into_strict_ledger(tmp_path, monkeypatch):
    from adapters import consolidate_pdf_collection_sources as ledger

    if not all(shutil.which(tool) for tool in ("pdfinfo", "pdftotext", "pdftoppm", "pdfimages")):
        pytest.skip("Poppler tools unavailable")
    pytest.importorskip("pdfplumber")
    pytest.importorskip("PIL")
    monkeypatch.setenv("WORKFLOW_PDF_RESOURCE_SLOT_ROOT", str(tmp_path / "slots"))
    source = tmp_path / "three-pages.pdf"
    _synthetic_text_pdf(source, contents=(b"", b"", None))
    output_root = tmp_path / "collection"
    batch_root = output_root / "conversions/hybrid"
    root = batch_root / "book"
    root.mkdir(parents=True)
    code, result = batch.run_page_batches(source=source, output_root=tmp_path, pages="all", batch_size=1,
                                          timeout=30, context_mode="independent", context_window=1,
                                          resume_package=root, hybrid=True)
    assert code == 1 and result["status"] == "needs-review", result
    original, sha = validator.read_reader_audit(root / validator.READER_AUDIT)
    assert original["unverified_no_page_image"] == [1, 2]
    candidate = tmp_path / "candidate.json"
    candidate.write_text(json.dumps(blank_proof.build(root, source, original, sha, [1])))
    partial = validator.validate_package(root, source, blank_proof_candidate=candidate)
    assert partial["status"] == "needs-review"
    assert partial["reader_visual"]["verified_blank_pages"] == [1]
    assert partial["reader_visual"]["unverified_no_page_image"] == [2]
    proof_path = root / validator.READER_BLANK_PROOF
    assert not proof_path.exists()

    with pytest.raises(ValueError, match="live PDF text layer"):
        blank_proof._raster(source, 3)
    drawing = tmp_path / "drawing.pdf"
    _synthetic_text_pdf(drawing, contents=(b"0 0 0 RG 4 w 1 1 m 400 50 l S",))
    with pytest.raises(ValueError, match="not completely white"):
        blank_proof._raster(drawing, 1)

    source_list = tmp_path / "list.txt"
    source_list.write_text(f"{source}\n")
    registry = output_root / "conversions/_current/directory-registry.json"
    registry.parent.mkdir()
    registry.write_text(json.dumps([{"run_root": str(batch_root), "source_list": str(source_list)}]))
    (batch_root / "manifest.json").write_text(json.dumps({
        "mode": "lan-pdf-route-aware-batch", "config": {"pages": "all"},
        "inputs": [{"source_path": str(source)}],
        "run_roots": {str(source): {"path": str(root), "source_sha256": collection.sha256(source)}},
    }))
    with pytest.raises(ValueError, match="did not independently clear"):
        ledger.consolidate(output_root, publish_blank_proof=(source, root, candidate))
    assert not proof_path.exists()
    candidate.write_text(json.dumps(blank_proof.build(root, source, original, sha, [1, 2])))
    with collection.acquire_collection_lock(lock_root=batch_root.parent, batch_root=batch_root, entries=[]):
        with pytest.raises(collection.BatchLockError, match="already owns"):
            ledger.consolidate(output_root, publish_blank_proof=(source, root, candidate))
    assert not proof_path.exists()
    assert ledger.consolidate(output_root, publish_blank_proof=(source, root, candidate))["strict_accepted_count"] == 0
    assert proof_path.read_bytes() == candidate.read_bytes()
    with pytest.raises(ValueError, match="did not independently clear"):
        ledger.consolidate(output_root, publish_blank_proof=(source, root, candidate))

    def no_ocr_slot(*args, **kwargs):
        pytest.fail("committed reader replay must not wait for an OCR slot")

    monkeypatch.setattr(graph.resource_slots, "acquire_local_pdf_slot", no_ocr_slot)
    graph_result = graph.run_page_hybrid_graph(source=source, run_root=root, pages="all", batch_size=1,
                                              timeout_seconds=30, dpi=220, resume=True, local_ocr_jobs=4)
    assert graph_result["final_status"] == "passed", graph_result
    assert graph_result["file_paths"]["source_named_markdown"]
    assert ledger.consolidate(output_root)["strict_accepted_count"] == 1
    assert validator.read_reader_audit(root / validator.READER_AUDIT) == (original, sha)

    proof_path.write_text('{"schema":"pdf-hybrid-reader-blank-page-proof","version":1,"pages":[true]}')
    assert ledger.consolidate(output_root)["strict_accepted_count"] == 0
    graph_result = graph.run_page_hybrid_graph(source=source, run_root=root, pages="all", batch_size=1,
                                              timeout_seconds=30, dpi=220, resume=True, local_ocr_jobs=4)
    assert graph_result["final_status"] == "failed"
