from pathlib import Path
import errno
import json
import os
import shutil
import stat
import sys

import pytest

from adapters import pdf_hybrid_retained_render_recovery as recovery


pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="uses macOS atomic directory exchange")


def _write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


@pytest.fixture
def images_only(tmp_path, monkeypatch):
    root, stage, source = (tmp_path.resolve() / name for name in ("registered", "candidate", "《书》.pdf"))
    root.mkdir()
    source.write_bytes(b"source fixture")
    fingerprint = recovery.audit.digest(source)
    original = b"<!-- page:1 -->\n\nOriginal text.\n"
    rel_asset = Path("assets/page-001.png")
    route_path = Path("evidence/page-routes/p001.json")
    page_unit = Path("page-units/p001.md")
    native_evidence = Path("pages/page-001/raw.json")
    for path in (root / "index.md", root / "reader/index.md", root / page_unit):
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(original)
    _write(root / native_evidence, {"text": "Original text."})
    route = {"page": 1, "status": "passed", "route": "native-only", "source_sha256": fingerprint,
             "native_evidence": str(root / native_evidence), "page_unit": str(root / page_unit),
             "page_unit_sha256": recovery.audit.digest(root / page_unit), "signals": {}}
    _write(root / route_path, route)
    validator = recovery.batch.hybrid_validator
    _write(root / validator.READER_AUDIT, {"selected_pages": [1], "unverified_no_page_image": [1]})
    _write(root / validator.READER_VALIDATION, {"status": "needs-review",
           "audit_sha256": recovery.audit.digest(root / validator.READER_AUDIT)})
    shutil.copytree(root, stage)
    for package in (root, stage):
        _write(package / "plan.json", {"visual_dpi": 220, "run_id": package.name,
                                      "output_layout": {"run_root": str(package)}})
        for name in ("summary.json", "progress.json", "acceptance.json", "evidence.json"):
            _write(package / name, {"run_root": str(package), "run_id": package.name,
                                     "paths": {"index": str(package / "index.md")}})
    for rel in (rel_asset, "reader" / rel_asset):
        (stage / rel).parent.mkdir(exist_ok=True)
        (stage / rel).write_bytes(b"fresh raster")
    for rel in (Path("index.md"), Path("reader/index.md"), page_unit):
        prefix = "../" if rel == page_unit else ""
        (stage / rel).write_bytes(original.replace(b"Original", f"![第1页原始页面图]({prefix}{rel_asset})\n\nOriginal".encode()))
    (stage / "书.md").write_bytes((stage / "reader/index.md").read_bytes())
    _write(stage / route_path, {**route, "native_evidence": str(native_evidence), "page_unit": str(page_unit),
                                "page_unit_sha256": recovery.audit.digest(stage / page_unit),
                                "visual_asset": str(rel_asset), "visual_asset_sha256": recovery.audit.digest(stage / rel_asset),
                                "signals": {"native_image_objects_retained": True}})

    def render(pdf, page, dpi, scratch):
        assert (pdf, page, dpi) == (source, 1, 220)
        target = scratch / rel_asset.name
        target.write_bytes(b"fresh raster")
        return target

    monkeypatch.setattr(recovery.routing, "_render_native_source_asset", render)
    monkeypatch.setattr(recovery.batch, "_pdf_page_count", lambda _: 1)
    monkeypatch.setattr(recovery.batch.disk_guard, "free_bytes_at", lambda _: 20 * 1024**3)
    return root, stage, source, fingerprint, original


@pytest.mark.parametrize("post_swap_passes", [True, False])
@pytest.mark.parametrize("retention_signal", ["native_image_objects_retained", recovery.SOURCE_RENDER_RECOVERY])
def test_atomic_exchange_preserves_prior_bytes_or_rolls_back(images_only, monkeypatch, post_swap_passes, retention_signal):
    root, stage, source, fingerprint, original = images_only
    (root / ".DS_Store").write_bytes(b"original Finder view preferences")
    (stage / ".DS_Store").write_bytes(b"candidate Finder view preferences")
    route_path = stage / "evidence/page-routes/p001.json"
    route = recovery.audit.read_json(route_path)
    _write(route_path, {**route, "signals": {retention_signal: True}})
    original_inode = root.stat().st_ino
    prior = {p: recovery.audit.digest(root / p) for p in recovery._regular_files(root)}
    calls = []

    def strict(path, **kwargs):
        assert (path / "assets/page-001.png").is_file()
        assert kwargs["source_sha256"] == fingerprint and kwargs["replay_jobs"] == 4
        calls.append(path)
        with pytest.raises(recovery.guard.TaskLockError, match="active PDF task lock"):
            with recovery.guard.acquire_task_lock(source=source, source_sha256=fingerprint, output_root=root,
                                                   pages="all", entrypoint="competing test publisher"):
                pytest.fail("an independent package writer acquired the lock")
        return {"accepted": path != root or post_swap_passes, "full_pdf_coverage": True, "total_pages": 1}

    monkeypatch.setattr(recovery.batch, "_inspect_final_completion", strict)
    if post_swap_passes:
        backup = recovery.publish(root, source, fingerprint, stage, replay_jobs=4)
        assert backup.stat().st_ino == original_inode != root.stat().st_ino
        assert {p: recovery.audit.digest(backup / p) for p in recovery._regular_files(backup)} == prior
        assert (root / "index.md").read_bytes() == (stage / "index.md").read_bytes() != original
        assert (root / "plan.json").read_bytes() == (backup / "plan.json").read_bytes()
        assert recovery.audit.read_json(root / "summary.json") == {
            "run_root": str(root), "run_id": root.name, "paths": {"index": str(root / "index.md")},
        }
    else:
        with pytest.raises(ValueError, match="failed independent strict replay"):
            recovery.publish(root, source, fingerprint, stage, replay_jobs=4)
        assert not list(root.parent.glob(".retained-render-*"))
        assert root.stat().st_ino == original_inode
        assert {p: recovery.audit.digest(root / p) for p in recovery._regular_files(root)} == prior
    assert len(calls) == 2 and calls[-1] == root
    assert not list(root.glob(".pdf-task-locks/*.json"))


@pytest.mark.parametrize("clone_outcome", ["success", "unsupported", "error"])
def test_staging_clones_only_full_page_renders(images_only, monkeypatch, clone_outcome):
    root, candidate, source, fingerprint, original = images_only
    retained_evidence = {Path("visual/assets/page-002.png"), Path("visual-attempt-002/assets/page-002.png")}
    for relative in retained_evidence:
        for package in (root, candidate):
            render = package / relative
            render.parent.mkdir(parents=True, exist_ok=True)
            render.write_bytes(b"fresh raster")
    renders = {Path("assets/page-001.png"), Path("reader/assets/page-001.png"), *retained_evidence}
    for relative in renders:
        render = candidate / relative
        render.chmod(0o640)
        os.utime(render, ns=(1_700_000_000_000_000_000,) * 2)
    cloned = set()
    copied = set()
    copy2 = shutil.copy2

    def clone(src, dst):
        relative = src.relative_to(candidate)
        assert relative in renders
        cloned.add(relative)
        if clone_outcome == "error":
            raise OSError(errno.EIO, "clone failed", dst)
        if clone_outcome == "unsupported":
            return False
        shutil.copyfile(src, dst)  # Model an independent clone without copying metadata.
        return True

    def copy(src, dst):
        copied.add(src.relative_to(candidate))
        return copy2(src, dst)

    monkeypatch.setattr(recovery, "try_clone_render", clone)
    monkeypatch.setattr(recovery.shutil, "copy2", copy)
    replayed = []

    def strict(path, **kwargs):
        replayed.append(path)
        return {"accepted": True, "full_pdf_coverage": True, "total_pages": 1}

    monkeypatch.setattr(recovery.batch, "_inspect_final_completion", strict)
    if clone_outcome == "error":
        with pytest.raises(OSError, match="clone failed"):
            recovery.publish(root, source, fingerprint, candidate, replay_jobs=4)
        assert not replayed
        assert not list(root.parent.glob(".retained-render-*"))
        assert (root / "index.md").read_bytes() == original
        assert not list(root.glob(".pdf-task-locks/*.json"))
    else:
        recovery.publish(root, source, fingerprint, candidate, replay_jobs=4)
        assert len(replayed) == 2 and replayed[-1] == root
        for relative in renders:
            staged, candidate_render = root / relative, candidate / relative
            assert stat.S_IMODE(staged.stat().st_mode) == 0o640
            assert staged.stat().st_mtime_ns == candidate_render.stat().st_mtime_ns
            assert not staged.samefile(candidate_render)
            staged.write_bytes(b"modified published render")
            assert candidate_render.read_bytes() == b"fresh raster"
    assert cloned == renders
    assert Path("index.md") in copied
    assert copied & renders == (renders if clone_outcome == "unsupported" else set())


def test_staging_reserves_disk_for_full_copy_fallback(images_only, monkeypatch):
    root, candidate, source, fingerprint, original = images_only
    disk_needed = sum((candidate / rel).stat().st_size for rel in recovery._regular_files(candidate))
    monkeypatch.setattr(recovery.batch.disk_guard, "free_bytes_at", lambda _: 2_147_483_648 + disk_needed - 1)
    monkeypatch.setattr(recovery, "try_clone_render", lambda *_: pytest.fail("clone attempted below disk precheck"))
    with pytest.raises(OSError, match="insufficient disk headroom"):
        recovery.publish(root, source, fingerprint, candidate, replay_jobs=4)
    assert not list(root.parent.glob(".retained-render-*"))
    assert (root / "index.md").read_bytes() == original


@pytest.mark.parametrize(("relative", "content", "message"), [
    ("pages/page-001/raw.json", b"drift", "changes original evidence"),
    ("index.md", b"other text", "expected one new source image link"),
    ("assets/page-001.png", b"different raster", "does not match a fresh render"),
])
def test_candidate_drift_never_reaches_exchange(images_only, monkeypatch, relative, content, message):
    root, stage, source, fingerprint, original = images_only
    (stage / relative).write_bytes(content)
    monkeypatch.setattr(recovery.batch, "_inspect_final_completion", lambda *a, **k: pytest.fail("accepted drift"))
    with pytest.raises(ValueError, match=message):
        recovery.publish(root, source, fingerprint, stage, replay_jobs=4)
    assert (root / "index.md").read_bytes() == original
    assert not list(root.parent.glob(".retained-render-*"))


@pytest.fixture
def native_literal(tmp_path, monkeypatch):
    root, stage, source = (tmp_path.resolve() / name for name in ("registered", "candidate", "《书》.pdf"))
    source.write_bytes(b"source fixture")
    fingerprint = recovery.audit.digest(source)
    first = "<!-- page:1 -->\n\nThe item C\n- 2 has\nvalue.\n\n"
    other = "<!-- page:2 -->\n\nAdjacent page.\n"
    final = "<!-- page:1 -->\n\nThe item C&#45; 2 has value.\n\n"
    route_paths = [Path(f"evidence/page-routes/p{page:03d}.json") for page in (1, 2)]
    units = [Path(f"page-units/p{page:03d}.md") for page in (1, 2)]
    evidence_rel = Path("pages/page-001/evidence/page-001.json")
    for package, prefix in ((root, first), (stage, final)):
        for rel, body in ((Path("index.md"), prefix + other), (Path("reader/index.md"), prefix + other),
                          (units[0], first if package == root else first.replace("- 2", "&#45; 2")),
                          (units[1], other)):
            (package / rel).parent.mkdir(parents=True, exist_ok=True)
            (package / rel).write_text(body, encoding="utf-8")
        _write(package / evidence_rel, {"page": 1, "status": "passed", "source_sha256": fingerprint,
               "text": "The item C\n- 2 has\nvalue.", "layout": {"status": "complete", "command": {"stdout":
               '<pdf><page width="100" height="100"><line><word xMin="1" yMin="2" xMax="70" yMax="12">'
               'The item C - 2 has value.</word></line></page></pdf>'}}})
        for page, route_rel, unit in zip((1, 2), route_paths, units, strict=True):
            _write(package / route_rel, {"page": page, "status": "passed", "route": "native-only",
                   "source_sha256": fingerprint, "page_unit": str(unit),
                   "page_unit_sha256": recovery.audit.digest(package / unit), "native_evidence": str(evidence_rel),
                   "native_evidence_sha256": recovery.audit.digest(package / evidence_rel)})
        _write(package / "plan.json", {"run_id": package.name, "output_layout": {"run_root": str(package)},
               **({"local_ocr_jobs": 4} if package == stage else {})})
        for report in ("summary.json", "progress.json", "acceptance.json", "evidence.json"):
            _write(package / report, {"run_id": package.name, "run_root": str(package)})
    validator = recovery.batch.hybrid_validator
    old_audit = {"source_sha256": fingerprint, "index_sha256": recovery.audit.digest(root / "index.md"),
                 "selected_pages": [1, 2], "unverified_no_page_image": [1], "pages": [
                     {"page": 1, "reader_action": "no-reference-unverified",
                      "reason_code": "unproven-native-final-text-or-reading-order",
                      "body_sha256": recovery.audit.sha(first.partition("-->")[2].encode()),
                      "route_sha256": recovery.audit.digest(root / route_paths[0]),
                      "evidence_sha256": {str(evidence_rel): recovery.audit.digest(root / evidence_rel)}}]}
    for package in (root, stage):
        _write(package / validator.READER_AUDIT, old_audit)
        _write(package / validator.READER_VALIDATION, {"status": "needs-review",
               "audit_sha256": recovery.audit.digest(package / validator.READER_AUDIT)})
    (root / ".DS_Store").write_bytes(b"old finder metadata")
    (stage / "书.md").write_bytes((stage / "reader/index.md").read_bytes())
    monkeypatch.setattr(recovery.batch, "_pdf_page_count", lambda _: 2)
    monkeypatch.setattr(recovery.batch.disk_guard, "free_bytes_at", lambda _: 20 * 1024**3)
    return root, stage, source, fingerprint


@pytest.mark.parametrize(("relative", "before", "after", "message"), [
    ("index.md", b"has value", b"was changed", "beyond the source literal encoding"),
    ("index.md", b"Adjacent page", b"Near page", "beyond the source literal encoding"),
    ("index.md", b"&#45;", b"&#43;", "beyond the source literal encoding"),
    ("pages/page-001/evidence/page-001.json", b"value.", b"extra.", "changes original evidence"),
    ("evidence/page-routes/p001.json", b"native-only", b"visual-only", "changes an existing routing decision"),
    ("plan.json", b'"local_ocr_jobs": 4', b'"local_ocr_jobs": 9', "changes the original conversion plan"),
])
def test_literal_rejects_unproven_changes(native_literal, monkeypatch, relative, before, after, message):
    root, stage, source, fingerprint = native_literal
    old_index = (root / "index.md").read_bytes()
    file = stage / relative
    assert before in file.read_bytes()
    file.write_bytes(file.read_bytes().replace(before, after))
    monkeypatch.setattr(recovery.batch, "_inspect_final_completion", lambda *a, **k: pytest.fail("accepted drift"))
    with pytest.raises(ValueError, match=message):
        recovery.publish_native_literal(root, source, fingerprint, stage, replay_jobs=4)
    assert (root / "index.md").read_bytes() == old_index
    assert not list(root.parent.glob(".native-literal-*"))


def test_literal_projection_targets_all_and_only_bound_pages():
    before = ("<!-- page:1 -->\n\n1. First\n1. First\n 2) Second\n\n"
              "<!-- page:2 -->\n\n3. Intended list\n\n<!-- page:3 -->\n\n4. Fourth.\n")
    after = before.replace("1. First", "1&#46; First").replace("2) Second", "2&#41; Second").replace(
        "4. Fourth", "4&#46; Fourth")
    targets = {1: recovery._literal_lines("1. First\n1. First\n 2) Second"),
               3: recovery._literal_lines("4. Fourth.")}
    bound = recovery._literal_projection(before, after, targets=targets, formatted=True)
    assert list(bound) == [1, 3]
    for bad in (after.replace("3. Intended", "3&#46; Intended"),
                after.replace("4&#46; Fourth", "4. Fourth"),
                after.replace("1&#46; First\n", "", 1), after.replace("2&#41; Second", "2&#46; Second"),
                after.replace("Fourth.", "Fourth!"), after.replace("<!-- page:3 -->", "<!-- page:1 -->")):
        with pytest.raises(ValueError, match="beyond the source literal encoding"):
            recovery._literal_projection(before, bad, targets=targets, formatted=True)


@pytest.mark.parametrize("rollback", [False, True])
def test_literal_exchange_and_rollback(native_literal, monkeypatch, rollback):
    root, stage, source, fingerprint = native_literal
    prior = {rel: recovery.audit.digest(root / rel) for rel in recovery._regular_files(root)}
    visited = []

    def strict_replay(path, **_):
        visited.append(path)
        assert (path / "plan.json").read_bytes() and recovery.audit.digest(path / "plan.json") == prior[Path("plan.json")]
        with pytest.raises(recovery.guard.TaskLockError, match="active PDF task lock"):
            with recovery.guard.acquire_task_lock(source=source, source_sha256=fingerprint, output_root=root,
                                                   pages="all", entrypoint="competing literal publisher"):
                pytest.fail("an independent writer acquired the package lock")
        return {"accepted": path != root or not rollback, "full_pdf_coverage": True, "total_pages": 2}

    monkeypatch.setattr(recovery.batch, "_inspect_final_completion", strict_replay)
    if rollback:
        with pytest.raises(ValueError, match="failed independent strict replay"):
            recovery.publish_native_literal(root, source, fingerprint, stage, replay_jobs=4)
        preserved = root
        assert not list(root.parent.glob(".native-literal-*"))
    else:
        preserved = recovery.publish_native_literal(root, source, fingerprint, stage, replay_jobs=4)
        assert (root / "index.md").read_bytes() == (stage / "index.md").read_bytes()
        assert (root / ".DS_Store").read_bytes() == (preserved / ".DS_Store").read_bytes()
    assert len(visited) == 2 and visited[-1] == root
    assert prior == {rel: recovery.audit.digest(preserved / rel) for rel in recovery._regular_files(preserved)}
