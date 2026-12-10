from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from adapters import lan_pdf_to_markdown as worker
from adapters import pdf_a2_shadow as shadow


def make_pdf(path, labels, *, rotated_page=None):
    canvas = pytest.importorskip("reportlab.pdfgen.canvas").Canvas(str(path), invariant=True)
    for page, label in enumerate(labels, 1):
        canvas.setPageRotation(90 if page == rotated_page else 0)
        if label:
            canvas.drawString(50, 500 if page == rotated_page else 750, label)
        canvas.showPage()
    canvas.save()


@pytest.fixture
def native_pdf(tmp_path):
    if not all(worker.tool_path(name) for name in ("pdftotext", "pdfinfo")):
        pytest.skip("requires local Poppler")
    source = tmp_path / "public-fixture.pdf"
    make_pdf(source, [f"Physical page {page:02d}. Station observation {page}." for page in range(1, 4)])
    return source


def run_worker(source, root, *, pages="all", enabled=True):
    return worker.execute_pure_native(source, root, pages, a2_shadow=enabled, write_source_markdown_alias=False)


def get_report(result):
    return json.loads(Path(result["a2_shadow_report"]).read_bytes())


def assert_same_baseline(baseline, observed, pages):
    assert baseline["status"] == observed["status"]
    assert baseline["source_sha256"] == observed["source_sha256"]
    assert baseline["selected_pages"] == observed["selected_pages"] == pages
    for page in pages:
        name = f"page-{page:03d}.json"
        actual = (Path(observed["evidence"]) / name).read_bytes()
        assert actual == (Path(baseline["evidence"]) / name).read_bytes()
        record = json.loads(actual)
        assert record["page"] == page
        assert ET.fromstring(record["layout"]["command"]["stdout"]).tag == f"{shadow.XHTML}html"
    assert Path(baseline["markdown"]).read_bytes() == Path(observed["markdown"]).read_bytes()


@pytest.mark.parametrize("fault, mode, reason, mismatches", [
    ("swap", "-layout", "page-comparison-failed", {"-layout": [1, 2]}),
    ("swap", "-bbox-layout", "page-comparison-failed", {"-bbox-layout": [1, 2]}),
    ("swap", "both", "page-comparison-failed", {"-layout": [1, 2], "-bbox-layout": [1, 2]}),
    ("duplicate", "both", "page-comparison-failed", {"-layout": [1], "-bbox-layout": [1]}),
    ("missing-page", "-bbox-layout", "invalid-output", {}),
    ("missing-delimiter", "-layout", "invalid-output", {}),
    ("bad-xml", "-bbox-layout", "invalid-output", {}),
    ("bad-coordinates", "-bbox-layout", "invalid-output", {}),
    ("timeout", "-layout", "timeout", {}),
    ("nonzero-exit", "-bbox-layout", "nonzero-exit", {}),
    ("command-unavailable", "-bbox-layout", "command-unavailable", {}),
    ("warning", "-bbox-layout", "stderr-warning", {}),
    ("missing-output", "-layout", "missing-output", {}),
    ("stdout-limit", "-bbox-layout", "stdout-limit", {}),
])
def test_faults_use_physical_page_baseline_and_retry(native_pdf, tmp_path, monkeypatch, fault, mode, reason, mismatches):
    baseline = run_worker(native_pdf, tmp_path / "base", enabled=False)
    assert "a2_shadow_report" not in baseline
    assert not (Path(baseline["markdown"]).parent / "reports").exists()
    actual_command = shadow.bounded_command

    def inject(command):
        status, raw, stderr, rc = actual_command(command)
        option = command[1]
        if option not in shadow.MODES or mode not in (option, "both"):
            return status, raw, stderr, rc
        if fault in {"swap", "duplicate", "missing-page"}:
            if option == "-layout":
                a, b, c = shadow.layout_fragments(raw.decode(), 3)
                raw = ((b + a + c) if fault == "swap" else (b + b + c)).encode()
            else:
                # Keep the same dimensions, XHTML envelope and page count in the swap/duplicate cases.
                a, b, c = list(shadow.PAGE_SPANS.finditer(raw.decode()))
                second = b.group() + a.group() if fault == "swap" else b.group() * 2
                if fault == "missing-page":
                    second = a.group()
                raw = (raw.decode()[:a.start()] + second + c.group() + raw.decode()[c.end():]).encode()
        elif fault == "warning":
            stderr = b"Synthetic Poppler warning"
        elif fault == "missing-output":
            raw = b""
        elif fault == "missing-delimiter":
            raw = raw.rstrip(b"\f")
        elif fault == "bad-xml":
            raw = raw[:-9]
        elif fault == "bad-coordinates":
            raw = raw.replace(b'xMin="50.000000"', b'xMin="nan"', 1)
        else:
            rc = 1 if fault == "nonzero-exit" else None
            return fault, b"", b"", rc
        return status, raw, stderr, rc

    with monkeypatch.context() as patch:
        patch.setattr(shadow, "bounded_command", inject)
        result = run_worker(native_pdf, tmp_path / "fault")
    assert_same_baseline(baseline, result, [1, 2, 3])
    report = get_report(result)
    segment, = report["segments"]
    assert segment["verdict"] == "fallback"
    assert reason in segment["reasons"]
    for option in shadow.MODES:
        assert [row["page"] for row in segment["pages"] if row["modes"][option]["verdict"] == "mismatch"] == mismatches.get(option, [])
    for row in segment["pages"]:
        assert row["downstream"] == "per-page-baseline"
        for option, check in row["modes"].items():
            assert check["baseline_command"][1:6] == [option, "-f", str(row["page"]), "-l", str(row["page"])]
        evidence_path = Path(result["markdown"]).parent / row["baseline_evidence"]
        assert row["baseline_evidence_sha256"] == shadow.digest(evidence_path.read_bytes())
    retry = run_worker(native_pdf, tmp_path / "retry")
    assert_same_baseline(baseline, retry, [1, 2, 3])
    assert get_report(retry)["segments"][0]["verdict"] == "matched-content"
    assert not list((tmp_path / "fault").rglob(".a2-shadow-*"))
    assert get_report(result) == report


def test_gaps_limit_physical_pages_and_keep_singletons(native_pdf, tmp_path, monkeypatch):
    make_pdf(native_pdf, [f"Source page {page}. Printed page {page + 30}." for page in range(1, 8)], rotated_page=4)
    monkeypatch.setattr(shadow, "MAX_PAGES", 2)
    selector = "7,5,2-4,2"
    baseline = run_worker(native_pdf, tmp_path / "baseline", pages=selector, enabled=False)
    observed = run_worker(native_pdf, tmp_path / "observed", pages=selector)
    assert_same_baseline(baseline, observed, [2, 3, 4, 5, 7])
    segments = get_report(observed)["segments"]
    assert [segment["range"] for segment in segments] == [[2, 3], [4, 5], [7, 7]]
    assert [segment["verdict"] for segment in segments] == ["matched-content", "matched-content", "fallback"]
    assert not segments[-1]["commands"]
    assert segments[-1]["reasons"] == ["singleton"]
    source_four = json.loads((Path(observed["evidence"]) / "page-004.json").read_bytes())
    assert "Printed page 34" in source_four["text"]


def test_preflight_receipt_with_wrong_hash_cannot_prefetch(native_pdf, tmp_path):
    root = tmp_path / "wrong-receipt"
    stamp = shadow.source_stat_signature(native_pdf)
    with pytest.raises(shadow.SourceChanged, match="does not match preflight SHA-256"):
        worker.execute_pure_native(native_pdf, root, "all", a2_shadow=True, _source_receipt=("0" * 64, stamp))
    package = root / "pages-001-003"
    report = json.loads((package / "reports/a2-shadow.json").read_bytes())
    assert report["abort_reason"] == "source-changed"
    assert report["segments"][0]["commands"] == []
    assert not list((package / "evidence").iterdir())
    assert not list(root.rglob(".a2-shadow-*"))


def test_empty_and_duplicate_content_do_not_prove_identity(native_pdf, tmp_path, monkeypatch):
    make_pdf(native_pdf, ["Same page", "Distinct page", "Same page", None])
    monkeypatch.setattr(shadow, "MAX_PAGES", 2)
    report = get_report(run_worker(native_pdf, tmp_path / "duplicate"))
    first, second = report["segments"]
    assert first["verdict"] == second["verdict"] == "fallback"
    for segment in (first, second):
        assert all(value["verdict"] == "ambiguous-baseline-content" for value in segment["pages"][0]["modes"].values())
    assert second["pages"][1]["reason"] == "empty-native-identity"


@pytest.mark.parametrize("change", ["replace", "delete"])
def test_source_change_discards_inflight_candidates(native_pdf, tmp_path, monkeypatch, change):
    run_command = worker.run_command

    def replace_after_first_layout(command, **kwargs):
        result = run_command(command, **kwargs)
        if command[1:6] == ["-layout", "-f", "2", "-l", "2"]:
            if change == "delete":
                native_pdf.unlink()
            else:
                replacement = tmp_path / "replacement.pdf"
                make_pdf(replacement, ["New first", "New second", "New third"])
                replacement.replace(native_pdf)
        return result

    root = tmp_path / "aborted"
    monkeypatch.setattr(worker, "run_command", replace_after_first_layout)
    with pytest.raises(shadow.SourceChanged):
        run_worker(native_pdf, root)
    package = root / "pages-001-003"
    report = json.loads((package / "reports/a2-shadow.json").read_bytes())
    assert report["status"] == "aborted"
    assert report["abort_reason"] == "source-changed"
    assert report["segments"][0]["verdict"] == "fallback"
    assert all(row["downstream"] == "not-published" for row in report["segments"][0]["pages"])
    assert not (package / "index.md").exists()
    assert not (package / "summary.json").exists()
    assert sorted(path.name for path in (package / "evidence").iterdir()) == ["page-001.json"]
    assert not list(root.rglob(".a2-shadow-*"))


def test_separate_retry_after_baseline_failure(native_pdf, tmp_path, monkeypatch):
    actual_command = worker.run_command

    def fail_page_two(command, **kwargs):
        if command[1:6] == ["-layout", "-f", "2", "-l", "2"]:
            return {"status": "failed", "command": command}
        return actual_command(command, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(worker, "run_command", fail_page_two)
        with pytest.raises(ValueError, match="native text extraction failed on page 2"):
            run_worker(native_pdf, tmp_path / "aborted")
    path = tmp_path / "aborted/pages-001-003/reports/a2-shadow.json"
    failed = json.loads(path.read_bytes())
    rows = failed["segments"][0]["pages"]
    assert failed["status"] == "aborted"
    assert [row["baseline_status"] for row in rows] == ["passed", "failed", "not-run"]
    assert get_report(run_worker(native_pdf, tmp_path / "retry"))["segments"][0]["verdict"] == "matched-content"
    assert json.loads(path.read_bytes()) == failed


@pytest.mark.parametrize("mode,code,expected", [
    ("timeout", "import time; time.sleep(60)", "timeout"),
    ("stdout", "import os; os.write(1, b'x' * 1024)", "stdout-limit"),
    ("stderr", "import os; os.write(2, b'x' * 1024)", "stderr-limit"),
])
def test_real_bounded_subprocess(mode, code, expected, monkeypatch):
    monkeypatch.setattr(shadow, "TIMEOUT_SECONDS", 0.5 if mode == "timeout" else 5)
    monkeypatch.setattr(shadow, "STDOUT_LIMIT", 100)
    monkeypatch.setattr(shadow, "STDERR_LIMIT", 100)
    command = [sys.executable, "-c", code]
    processes = []
    popen = subprocess.Popen

    def track(*args, **kwargs):
        result = popen(*args, **kwargs)
        processes.append(result)
        return result

    monkeypatch.setattr(shadow.subprocess, "Popen", track)
    status, stdout, stderr, returncode = shadow.bounded_command(command)
    assert status == expected
    assert len(stdout) <= 100 and len(stderr) <= 100
    assert returncode is not None and processes[0].poll() == returncode
