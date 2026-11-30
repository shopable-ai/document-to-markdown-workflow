from pathlib import Path
import io
import json
import os
import shutil
import subprocess
import sys

from PIL import Image
import pytest

from adapters import lan_pdf_markdown_batch as batch
from adapters import lan_pdf_vision_to_markdown as vision
from adapters import pdf_disk_guard as guard
from adapters import run_pdf_batches as pages


def test_floor_and_whole_next_write_are_checked(monkeypatch, tmp_path):
    reads = []
    free = guard.MINIMUM_FLOOR_BYTES + 40
    monkeypatch.setattr(guard, "free_bytes_at", lambda p: reads.append(p) or free)
    monkeypatch.delenv(guard.ENV, raising=False)
    guard.check(tmp_path, phase="inactive", write_bytes=100)
    assert not reads
    monkeypatch.setenv(guard.ENV, str(guard.MINIMUM_FLOOR_BYTES))
    guard.check(tmp_path, phase="page-image", page=4, write_bytes=40)
    with pytest.raises(guard.DiskFloorReached) as hit:
        guard.check(tmp_path, phase="page-image", page=4, write_bytes=41)
    assert hit.value.details == {"free_bytes": free, "floor_bytes": guard.MINIMUM_FLOOR_BYTES,
                                 "page": 4, "phase": "page-image", "next_write_bytes": 41}
    free = guard.MINIMUM_FLOOR_BYTES
    with pytest.raises(guard.DiskFloorReached):
        guard.check(tmp_path, phase="page-start")


def test_page_runner_does_not_convert_floor_into_page_failure(monkeypatch, tmp_path):
    monkeypatch.setenv(guard.ENV, str(guard.MINIMUM_FLOOR_BYTES))
    monkeypatch.setattr(guard, "free_bytes_at", lambda _: guard.MINIMUM_FLOOR_BYTES)
    attempted = []

    def page(n):
        attempted.append(n)
        guard.check(tmp_path, phase="page-start", page=n)

    with pytest.raises(guard.DiskFloorReached):
        pages._run_page_jobs_continue([1, 2], page)
    assert attempted == [1]


def test_first_managed_disk_pause_reaches_peer_at_its_next_safe_boundary(monkeypatch, tmp_path):
    marker = tmp_path / "attempts" / "pause.json"
    floor = guard.MINIMUM_FLOOR_BYTES
    monkeypatch.setenv(guard.ENV, str(floor))
    monkeypatch.setenv(guard.COLLECTION_PAUSE_ENV, str(marker))
    monkeypatch.setattr(guard, "free_bytes_at", lambda _: floor + 10)
    with pytest.raises(guard.DiskFloorReached) as first:
        guard.check(tmp_path / "book-a", phase="page-image", page=3, write_bytes=11)
    assert json.loads(marker.read_text()) == first.value.details

    def unexpected_read(_):
        pytest.fail("a peer must stop at the stored pause even if free space has recovered")

    monkeypatch.setattr(guard, "free_bytes_at", unexpected_read)
    with pytest.raises(guard.DiskFloorReached) as peer:
        guard.check(tmp_path / "book-b", phase="page-route", page=4)
    assert peer.value.details["page"] == 4
    guard.publish_collection_pause(marker, peer.value.details)
    assert json.loads(marker.read_text()) == first.value.details


def test_fast_png_reserves_encoded_size_before_any_file_write(monkeypatch, tmp_path):
    target = tmp_path / "new.png"
    monkeypatch.setattr(vision, "_bounded_poppler_ppm", lambda _: io.BytesIO(b"P6\n1 1\n255\n\x00\x00\x00"))
    monkeypatch.setenv(guard.ENV, str(guard.MINIMUM_FLOOR_BYTES))
    free = guard.MINIMUM_FLOOR_BYTES + 1
    monkeypatch.setattr(guard, "free_bytes_at", lambda _: free)
    with pytest.raises(guard.DiskFloorReached) as hit:
        vision._render_fast_png(["unused"], 220, target, page=6)
    assert not target.exists()
    assert hit.value.details["page"] == 6
    png_bytes = hit.value.details["next_write_bytes"]
    assert png_bytes > 1
    free += png_bytes
    assert vision._render_fast_png(["unused"], 220, target, page=6) is not None
    assert target.stat().st_size == png_bytes


@pytest.mark.skipif(not shutil.which("pdfinfo"), reason="uses real Poppler in isolated subprocess")
def test_graph_emits_structured_pause_without_claiming_page_failure(tmp_path):
    source = tmp_path / "book.pdf"
    Image.new("RGB", (32, 32), "white").save(source)
    root = tmp_path / "package"
    floor = str(2**60)  # No disk fill; exercise the guard directly in the real graph.
    proc = subprocess.run([sys.executable, str(batch.GRAPH_ADAPTER), "--source", str(source),
                           "--run-root", str(root), "--batch-size", "1"], check=False,
                          capture_output=True, text=True, timeout=30,
                          env={**os.environ, guard.ENV: floor,
                               "WORKFLOW_PDF_RESOURCE_SLOT_ROOT": str(tmp_path / "slots")})
    assert proc.returncode == guard.PAUSE_EXIT, (proc.stdout, proc.stderr)
    result = json.loads(proc.stdout.splitlines()[-1])
    assert result["reason"] == guard.PAUSE_REASON
    assert result["disk_pause"]["page"] == 1
    assert result["disk_pause"]["floor_bytes"] == int(floor)
    assert not (root / "index.md").exists()
    assert not list((root / "evidence/page-routes").glob("*.json"))


def test_collection_saves_in_book_pause_and_resumes_same_package(tmp_path, monkeypatch):
    sources = [tmp_path / name for name in ("a.pdf", "b.pdf")]
    for p in sources:
        p.write_bytes(b"%PDF-1.7\n")
    entries = batch.entries_from_paths(sources, source_root=tmp_path, route="hybrid")
    root = tmp_path / "conversions/hybrid"
    monkeypatch.setattr(batch, "_free_bytes_for_run_root", lambda _: 600_000_000)
    monkeypatch.setattr(batch, "_active_conversion_processes", lambda *_: [])
    config = {"pages": "all", "evidence_level": "compact", "batch_size": 1,
              "timeout_seconds": 30, "min_free_bytes": 2**31, "disk_floor_bytes": 500_000_000}
    pause = {"phase": "reader-copy", "page": 2, "free_bytes": 502_000_000,
             "floor_bytes": 500_000_000, "next_write_bytes": 3_000_000}
    called: list[tuple[Path, Path, bool]] = []

    def fake(entry, *, run_root, resume, **_):
        called.append((entry.source, run_root, resume))
        if len(called) == 1:
            run_root.mkdir()
            (run_root / "retained-checkpoint").write_text("checkpoint", encoding="utf-8")
            return {"status": "interrupted", "execution": "paused-for-disk",
                    "accepted": False, "returncode": guard.PAUSE_EXIT, "disk_pause": pause}
        if len(called) == 2:
            assert (run_root / "retained-checkpoint").read_text() == "checkpoint"
        return {"status": "needs-review", "execution": "completed", "returncode": 1}

    rc, result = batch.run_batch(entries, batch_root=root, origin={}, config=config, executor=fake)
    assert rc == guard.PAUSE_EXIT
    assert result["status"] == "paused" and result["disk_pause"] == pause
    assert result["summary"]["failed"] == result["summary"]["completed_total"] == 0
    assert result["summary"]["pending_total"] == 2
    assert json.loads((root / "progress-current.json").read_text())["disk_pause"] == pause
    assert len(called) == 1
    rc, result = batch.run_batch(entries, batch_root=root, origin={}, config=config, executor=fake)
    assert rc == 1 and result["summary"]["needs_review"] == 2
    assert called[1] == (*called[0][:2], True)
    assert called[-1][0] == sources[-1]
