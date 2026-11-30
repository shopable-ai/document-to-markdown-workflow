import json
import shutil
import sys
from contextlib import nullcontext
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest
from PIL import Image

from adapters import apple_vision_pdf_to_markdown as apple
from adapters import pdf_experimental_render as render
from adapters import run_pdf_batches as batch


INFO = "Page    24 rot:  0\nPage   24 MediaBox: 0.00 0.00 4344.00 6322.00\nPage   24 CropBox: 0.00 0.00 4344.00 6322.00\n"
IMAGES = " 24 0 image 4344 6322 rgb 3 8 jpeg no 20 0 72 72 2.5M 10%\n"


def test_limit_applies_only_to_unambiguous_oversized_scan():
    plan = render.parse_plan(24, 220, INFO, IMAGES)
    assert plan.scan_pixels == (4344, 6322)
    assert plan.baseline_pixels == (13274, 19318)
    assert plan.max_edge == 6322 and plan.pixel_budget <= render.MAX_PIXELS
    assert render.parse_plan(24, 72, INFO, IMAGES) is None
    assert render.parse_plan(24, 220, INFO.replace("rot:  0", "rot:  90"), IMAGES) is None
    assert render.parse_plan(24, 220, INFO.replace("CropBox: 0.00", "CropBox: 2.00"), IMAGES) is None
    assert render.parse_plan(24, 220, INFO, IMAGES + IMAGES) is None
    assert render.parse_plan(24, 220, INFO, IMAGES.replace("72 72", "144 72")) is None


def test_stream_ceiling_and_cancel(tmp_path):
    target = tmp_path / "partial.png"
    command = [sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'x' * 4096)"]
    with pytest.raises(ValueError, match="byte budget"):
        render._copy_png(command, target, 32, 2, None)
    assert target.stat().st_size <= 32
    stopped = Event()
    stopped.set()
    with pytest.raises(InterruptedError):
        render._copy_png(command, tmp_path / "cancelled.png", 4096, 2, stopped)


@pytest.mark.skipif(any(shutil.which(x) is None for x in ("pdftoppm", "pdfinfo", "pdfimages")), reason="requires Poppler")
def test_small_synthetic_poppler_and_staged_apple_handoff(tmp_path, monkeypatch):
    source = tmp_path / "synthetic.pdf"
    Image.new("RGB", (120, 180), "white").save(source, resolution=72)
    monkeypatch.setattr(render, "MAX_PIXELS", 32_000)
    plan = render.probe(source, 1, 220)
    assert plan is not None and plan.max_edge == 180
    binding = dict(source=source, source_sha=batch.sha256(source), source_stamp=render.source_stat_signature(source),
                   page=1, dpi=220)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    receipt = render.prepare(source, binding["source_sha"], binding["source_stamp"], plan, scratch, 5)
    staged = tmp_path / "book" / "pages" / "page-001" / "visual"
    image = staged / "assets" / "page-001.png"
    record = render.publish(receipt, target=image, **binding)
    with Image.open(image) as frame:
        assert frame.size == (120, 180)
    assert not (scratch / render.IMAGE).exists()
    for key, wrong in [("page", 2), ("dpi", 250), ("source_sha", "another source"), ("source_stamp", (1,))]:
        with pytest.raises(ValueError, match="binding mismatch"):
            render.verify(record, image=image, **{**binding, key: wrong})
    fake_geometry = {**record, "plan": {**record["plan"], "max_edge": 181}}
    with pytest.raises(ValueError, match="receipt"):
        render.verify(fake_geometry, image=image, **binding)
    original = image.read_bytes()
    image.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
    with pytest.raises(ValueError, match="receipt"):
        render.verify(record, image=image, **binding)
    image.write_bytes(original)
    monkeypatch.setattr(apple.resource_slots, "managed_attempt", lambda: ("test", tmp_path / "book"))
    variant = "A"
    monkeypatch.setattr(apple.resource_slots, "experiment_variant", lambda: variant)
    kwargs = dict(source=source, run_root=staged, page_selector="1", resume=False, dpi=220,
                  timeout_seconds=5, progress_every=1, jobs=1, staged_render=record)
    with pytest.raises(apple.OcrRunFailure, match="isolated benchmark"):
        apple.run.__wrapped__(**kwargs)
    variant = "B"
    monkeypatch.setattr(apple, "_run_apple_vision", lambda path, *_a, **_k: ({"status": "complete", "candidates": []}, 0.1))
    monkeypatch.setattr(apple.package, "render_or_reuse_page", lambda *_a, **_k: pytest.fail("staged image rendered twice"))
    result = apple.run.__wrapped__(**kwargs)
    assert result["status"] == "passed"
    assert json.loads((staged / "evidence" / "page-result-p001.json").read_text())["asset"]["sha256"] == record["sha256"]


def test_experimental_reuse_requires_matching_package_binding(tmp_path, monkeypatch):
    root = tmp_path / "book"
    (root / ".pdf-task-locks").mkdir(parents=True)
    monkeypatch.setattr(batch.resource_slots, "managed_attempt", lambda: ("test", root))
    slots = 4
    monkeypatch.setattr(batch.resource_slots, "local_page_capacity", lambda: slots)

    def bind(variant, **kwargs):
        batch.bind_experimental_package(root, "hash", [1, 2], 220, variant, **kwargs)

    with pytest.raises(ValueError, match="new package"):
        bind("B", initialize=False)
    bind("B")
    bind("B", initialize=False)
    with pytest.raises(ValueError, match="binding mismatch"):
        bind("C")
    with pytest.raises(ValueError, match="production entrypoint"):
        bind(None)
    slots = 5
    with pytest.raises(ValueError, match="binding mismatch"):
        bind("B")
    (root / render.PLAN_FILE).unlink()
    (root / "summary.json").touch()
    with pytest.raises(ValueError, match="new package"):
        bind("B")


@pytest.mark.parametrize("variant,pause", [("B", False), ("C", False), ("C", True)])
def test_hybrid_lookahead_overlaps_only_with_c_and_commits_in_order(tmp_path, monkeypatch, variant, pause):
    source = tmp_path / "synthetic.pdf"
    source.write_bytes(b"fake converter input")
    root = tmp_path / "book"
    root.mkdir()
    digest = batch.sha256(source)
    monkeypatch.setattr(batch.resource_slots, "managed_attempt", lambda: ("test", root))
    monkeypatch.setattr(batch.resource_slots, "experiment_variant", lambda: variant)
    monkeypatch.setattr(batch.resource_slots, "managed_work", lambda *_a, **_k: nullcontext())
    monkeypatch.setattr(batch.resource_slots, "managed_note", lambda *_a, **_k: None)
    monkeypatch.setattr(batch.subprocess, "run", lambda *_a, **_k: SimpleNamespace(
        stdout="Pages: 2\n", returncode=0, stderr="",
    ))
    monkeypatch.setattr(batch, "_collect_page_image_stats", lambda *_a, **_k: ({}, {"status": "passed"}))
    monkeypatch.setattr(batch, "_page_route_decision", lambda *, page, **_k: {
        "page": page, "status": "passed", "route": "visual-only", "reason_codes": [],
        "signals": {"page_image_required": True},
    })
    monkeypatch.setattr(batch, "_can_limit_scan", lambda *_a: True)
    monkeypatch.setattr(render, "probe", lambda _source, page, _dpi: page)
    second_render = Event()
    first_ocr_started = Event()
    resumed = False

    def prepare(_source, _digest, _stamp, page, folder, _timeout, stop):
        if page == 2:
            assert first_ocr_started.wait(5)
            assert (stop is not None) == (variant == "C" and not resumed)
            second_render.set()
            if pause:
                raise batch.disk_guard.DiskFloorReached(
                    phase="experimental-render", floor_bytes=100, free_bytes=50, page=page,
                )
        receipt = folder / "stub.png"
        receipt.write_bytes(b"fake staged image")
        return receipt

    def publish(receipt, *, target, **binding):
        assert receipt.parent.name == str(binding["page"])
        target.parent.mkdir(parents=True)
        receipt.rename(target)
        return {"page": binding["page"]}

    def native(_command, _timeout, _root, page):
        _, summary_path, evidence_path = batch._page_package_paths(root / "pages", page)
        summary = {"status": "passed", "source_sha256": digest}
        batch._write_json_atomic(summary_path, summary)
        batch._write_json_atomic(evidence_path, {**summary, "text": "", "page": page})
        return {"returncode": 0, "stdout": json.dumps(summary)}

    def command(cmd, _timeout, **_k):
        if cmd[1] == str(batch.NOISE_CLEANUP_ADAPTER):
            return {"returncode": 1, "stdout": '{"status":"needs-review"}'}
        assert cmd[1] == str(batch.APPLE_OCR_ADAPTER)
        page = int(cmd[cmd.index("--pages") + 1])
        visual = Path(cmd[cmd.index("--run-root") + 1])
        image = visual / "assets" / f"page-{page:03d}.png"
        assert image.is_file() and json.loads(cmd[-1]) == {"page": page}
        if page == 1:
            first_ocr_started.set()
            if variant == "C":
                assert second_render.wait(5)
            else:
                assert not second_render.is_set()
            assert not (root / "evidence/page-routes/p002.json").exists()
        unit = visual / "page-units" / f"p{page:03d}.md"
        raw = visual / "evidence" / f"apple-vision-p{page:03d}.json"
        batch._write_text_atomic(unit, f"<!-- page:{page} -->\n\nOCR fixture {page}\n")
        batch._write_json_atomic(raw, {"status": "complete"})
        summary = {"status": "passed", "source_sha256": digest}
        batch._write_json_atomic(visual / "summary.json", summary)
        batch._write_json_atomic(visual / "evidence" / f"page-result-p{page:03d}.json", {
            **summary, "page": page, "route": batch.LOCAL_PAGE_OCR_ROUTE,
            "asset": {"sha256": batch.sha256(image)}, "ocr_evidence_sha256": batch.sha256(raw),
            "markdown": {"current_sha256": batch.sha256(unit)},
        })
        return {"returncode": 0, "stdout": json.dumps(summary)}

    monkeypatch.setattr(render, "prepare", prepare)
    monkeypatch.setattr(render, "publish", publish)
    monkeypatch.setattr(batch, "_run_native_page", native)
    monkeypatch.setattr(batch, "_run_command", command)
    monkeypatch.setattr(batch, "_background_process_matches", lambda *_: [])
    batch.bind_experimental_package(root, digest, [1, 2], 220, variant)

    def run():
        batch.run_page_batches(source, tmp_path, resume_package=root, hybrid=True,
                               hybrid_slot_progress=lambda _: None)

    if pause:
        with pytest.raises(batch.disk_guard.DiskFloorReached):
            run()
        assert not (root / "evidence/page-routes/p002.json").exists()
        pause, resumed = False, True
        run()  # Same binding; only page two needs recognition after the pause.
        assert batch._read_json(root / "evidence/page-routes/p001.json")["resume_reused"]
    else:
        run()
    assert second_render.is_set()
    assert not list(root.glob(".experimental-renders-*"))
    for page in (1, 2):
        assert batch._read_json(root / "evidence/page-routes" / f"p{page:03d}.json")["status"] == "passed"
