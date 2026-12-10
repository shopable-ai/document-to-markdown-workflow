from __future__ import annotations

import base64
import csv
import json
from pathlib import Path
import shutil
from zipfile import ZipFile

import pytest

import adapters.export_pdf_markdown_collection as exporter
from adapters import pdf_hybrid_visual_audit as audit
from tests.test_consolidate_pdf_collection_sources import _hybrid_package, _json, _manifest, _registry
from tests.test_lan_pdf_markdown_batch import _write_complete_run, _write_native_replay_run, _write_pdf
from tests.test_pdf_hybrid_native_fast_path import _synthetic_text_pdf


def _route_report(path: Path, source_root: Path, sources: list[Path]) -> Path:
    records = []
    for source in sources:
        records.append(
            {
                "status": "complete",
                "source_path": str(source),
                "source_sha256": exporter._sha256(source),
                "decision": {"route": "native-only"},
            }
        )
    path.write_text(json.dumps({"records": records}), encoding="utf-8")
    return path


def _results(path: Path, items: list[dict]) -> Path:
    path.write_text(json.dumps({"items": items}), encoding="utf-8")
    return path


def _passed_item(source: Path, run_root: Path) -> dict:
    _write_complete_run(run_root, source=source, selected_pages=[1, 2], total_pages=2)
    return {
        "status": "passed",
        "source_path": str(source),
        "source_sha256": exporter._sha256(source),
        "run_root": str(run_root),
        "finished_at": "2026-08-24T01:00:00+08:00",
    }


def test_collection_preserves_nested_unicode_names_and_records_sizes(tmp_path: Path):
    source_root = tmp_path / "私域话术"
    source = _write_pdf(source_root / "3、社群" / "原始 文件名.PDF", b"pdf-one")
    report = _route_report(tmp_path / "report.json", source_root, [source])
    item = _passed_item(source, tmp_path / "run-one")
    results = _results(tmp_path / "results.json", [item])
    delivery = tmp_path / "Markdown成品"

    manifest = exporter.build_collection(
        route_report=report,
        result_paths=[results],
        source_root=source_root,
        delivery_root=delivery,
    )

    output = delivery / "3、社群" / "原始 文件名.md"
    assert manifest["status"] == "passed"
    assert manifest["expected_count"] == manifest["published_count"] == 1
    assert output.read_bytes() == (tmp_path / "run-one" / "index.md").read_bytes()
    assert manifest["items"][0]["markdown_sha256"] == exporter._sha256(output)
    assert manifest["items"][0]["package_total_bytes"] > manifest["items"][0]["index_bytes"] > 0
    with (delivery / "source-output-map.csv").open(encoding="utf-8", newline="") as handle:
        row = next(csv.DictReader(handle))
    assert row["delivery_relative_path"] == "3、社群/原始 文件名.md"


def test_collection_rewrites_and_publishes_local_image_references(tmp_path: Path, monkeypatch):
    source_root = tmp_path / "books"
    source = _write_pdf(source_root / "图解.pdf", b"source")
    report = _route_report(tmp_path / "report.json", source_root, [source])
    run_root = tmp_path / "run"
    item = _passed_item(source, run_root)
    asset = run_root / "assets" / "page-001.png"
    asset.parent.mkdir(parents=True)
    asset.write_bytes(b"png-bytes")
    index = run_root / "index.md"
    index.write_text(
        index.read_text(encoding="utf-8")
        + "\n![第1页原始页面图](assets/page-001.png)\n![再次引用](assets/page-001.png)\n",
        encoding="utf-8",
    )
    results = _results(tmp_path / "results.json", [item])
    delivery = tmp_path / "delivery"
    saved_publish = exporter._publish_asset_atomic
    attempts = []

    def publish(source, target):
        attempts.append(source)
        saved_publish(source, target)

    monkeypatch.setattr(exporter, "_publish_asset_atomic", publish)

    manifest = exporter.build_collection(
        route_report=report,
        result_paths=[results],
        source_root=source_root,
        delivery_root=delivery,
    )

    output = delivery / "图解.md"
    published_asset = delivery / "assets" / "图解" / "page-001.png"
    assert output.read_text(encoding="utf-8").count("assets/图解/page-001.png") == 2
    assert attempts == [asset]
    assert published_asset.read_bytes() == asset.read_bytes()
    assert not published_asset.samefile(asset)
    published_asset.write_bytes(b"local edit")
    assert asset.read_bytes() == b"png-bytes"
    assert manifest["asset_count"] == 1
    assert manifest["items"][0]["delivery_asset_count"] == 1


def test_collection_publishes_nothing_when_any_source_is_unresolved(tmp_path: Path):
    source_root = tmp_path / "books"
    passed = _write_pdf(source_root / "passed.pdf", b"passed")
    missing = _write_pdf(source_root / "missing.pdf", b"missing")
    report = _route_report(tmp_path / "report.json", source_root, [passed, missing])
    results = _results(
        tmp_path / "results.json",
        [
            _passed_item(passed, tmp_path / "run-passed"),
            {"status": "needs-review", "source_path": str(missing)},
        ],
    )
    delivery = tmp_path / "delivery"

    with pytest.raises(ValueError, match="1/2 sources lack a validated passed result"):
        exporter.build_collection(
            route_report=report,
            result_paths=[results],
            source_root=source_root,
            delivery_root=delivery,
        )

    assert not delivery.exists()


def test_collection_revalidates_passed_package_content(tmp_path: Path):
    source_root = tmp_path / "books"
    source = _write_pdf(source_root / "empty-body.pdf", b"source")
    report = _route_report(tmp_path / "report.json", source_root, [source])
    item = _passed_item(source, tmp_path / "run")
    (tmp_path / "run" / "index.md").write_text("# 只有标题\n", encoding="utf-8")
    results = _results(tmp_path / "results.json", [item])

    with pytest.raises(ValueError, match="lack a validated passed result"):
        exporter.build_collection(
            route_report=report,
            result_paths=[results],
            source_root=source_root,
            delivery_root=tmp_path / "delivery",
        )


def test_collection_rejects_destination_collision(tmp_path: Path):
    source_root = tmp_path / "books"
    lower = _write_pdf(source_root / "same.pdf", b"lower")
    upper = _write_pdf(source_root / "same.PDF", b"upper")
    report = _route_report(tmp_path / "report.json", source_root, [lower, upper])
    results = _results(
        tmp_path / "results.json",
        [
            _passed_item(lower, tmp_path / "run-lower"),
            _passed_item(upper, tmp_path / "run-upper"),
        ],
    )

    with pytest.raises(ValueError, match="same Markdown destination"):
        exporter.build_collection(
            route_report=report,
            result_paths=[results],
            source_root=source_root,
            delivery_root=tmp_path / "delivery",
        )


def test_collection_rejects_unexpected_existing_markdown(tmp_path: Path):
    source_root = tmp_path / "books"
    source = _write_pdf(source_root / "one.pdf", b"one")
    report = _route_report(tmp_path / "report.json", source_root, [source])
    results = _results(
        tmp_path / "results.json", [_passed_item(source, tmp_path / "run")]
    )
    delivery = tmp_path / "delivery"
    delivery.mkdir()
    (delivery / "stale.md").write_text("stale", encoding="utf-8")

    with pytest.raises(ValueError, match="unexpected Markdown"):
        exporter.build_collection(
            route_report=report,
            result_paths=[results],
            source_root=source_root,
            delivery_root=delivery,
        )


@pytest.fixture
def official_collection(tmp_path):
    if shutil.which("pdfinfo") is None:
        pytest.skip("strict replay requires pdfinfo")
    tmp_path = tmp_path.resolve()
    output = tmp_path / "output"
    source_root = tmp_path / "sources"
    native = source_root / "原生.pdf"
    mixed = source_root / "子目录/插图.PDF"
    mixed.parent.mkdir(parents=True)
    for path in (native, mixed):
        _synthetic_text_pdf(path)
    source_list = tmp_path / "original.txt"
    source_list.write_text(f"{mixed}\n{native}\n", encoding="utf-8")
    current = output / "conversions/hybrid"
    historical = tmp_path / "historical/native-only"
    _registry(output, [{"run_root": str(current), "source_list": str(source_list)}, {"run_root": str(historical)}])
    native_package = _manifest(historical, [native])[native]
    _write_native_replay_run(native_package, source=native, selected_pages=[1], total_pages=1)
    hybrid_package = _manifest(current, [mixed])[mixed]
    _hybrid_package(hybrid_package, mixed)
    asset = hybrid_package / "assets/page-001.png"
    asset.parent.mkdir(exist_ok=True)
    asset.write_bytes(base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jZ1sAAAAASUVORK5CYII="
    ))
    engineering_index = hybrid_package / "index.md"
    with engineering_index.open("ab") as handle:
        handle.write(b"\n![Page](assets/page-001.png)\n")
    heading_path = hybrid_package / "reports/heading-repair.json"
    _json(heading_path, {**exporter._read_json(heading_path), "index_sha256": exporter._sha256(engineering_index)})
    route_path = hybrid_package / "evidence/page-routes/p001.json"
    _json(route_path, {**exporter._read_json(route_path), "visual_asset_sha256": exporter._sha256(asset)})
    acceptance = hybrid_package / "acceptance.json"
    _json(acceptance, {**exporter._read_json(acceptance), exporter.hybrid.READER_REQUIRED: True,
                       exporter.hybrid.READER_AUDIT_VERSION: audit.VERSION})
    audit_report = audit.audit_package(hybrid_package, mixed, [1])
    audit_path = hybrid_package / exporter.hybrid.READER_AUDIT
    _json(audit_path, audit_report)
    reader = hybrid_package / "reader"
    (reader / "assets").mkdir(parents=True)
    shutil.copyfile(asset, reader / "assets/page-001.png")
    shutil.copyfile(engineering_index, reader / "index.md")
    replay = exporter.projection.validate_reader(hybrid_package, audit_report, reader)
    assert replay["status"] == "passed", replay
    _json(hybrid_package / exporter.hybrid.READER_VALIDATION,
          exporter.hybrid.reader_acceptance(exporter._sha256(audit_path), audit_report, replay))
    _json(hybrid_package / "reports/validation-result.json",
          exporter.hybrid.validate_engineering_package(hybrid_package, mixed))
    return output, current, historical, native_package, hybrid_package


def test_official_exports_mixed_registry_under_all_locks(official_collection, monkeypatch, capsys):
    output, current, historical, native, hybrid = official_collection
    delivery = output / "Markdown成品"
    original_rename = Path.rename
    lock = exporter.consolidation.batch

    def check_locks_and_publish(staged, destination):
        assert destination == delivery and not delivery.exists()
        for root in (current, historical):
            with pytest.raises(lock.BatchLockError, match="already owns"):
                with lock.acquire_collection_lock(lock_root=root.parent, batch_root=root, entries=[]):
                    pytest.fail("export lost its collection lock")
        return original_rename(staged, destination)

    monkeypatch.setattr(Path, "rename", check_locks_and_publish)
    assert exporter.main(["--output-root", str(output), "--replay-jobs", "4"]) == 0
    manifest = json.loads(capsys.readouterr().out)
    row, native_row = manifest["items"]
    assert manifest["expected_count"] == manifest["published_count"] == 2
    assert row["source_markdown"] == str(hybrid / "reader/index.md")
    assert native_row["source_markdown"] == str(native / "index.md")
    assert (delivery / "原生/index.md").read_bytes() == (native / "index.md").read_bytes()
    published = delivery / "子目录/插图"
    assert (published / "index.md").read_bytes() == (hybrid / "reader/index.md").read_bytes()
    assert (published / "assets/page-001.png").read_bytes() == (hybrid / "reader/assets/page-001.png").read_bytes()
    assert (published / "assets/page-001.png").stat().st_nlink == 1
    assert row["delivery_asset_sha256"]["assets/page-001.png"] == exporter._sha256(published / "assets/page-001.png")
    assert exporter._read_json(Path(manifest["ledger_path"]))["strict_accepted_count"] == 2
    (published / "assets/page-001.png").write_bytes(b"delivery edit")
    assert exporter._sha256(hybrid / "reader/assets/page-001.png") == row["delivery_asset_sha256"]["assets/page-001.png"]
    assert exporter._sha256(hybrid / "assets/page-001.png") == row["delivery_asset_sha256"]["assets/page-001.png"]


@pytest.mark.parametrize("damage", ["missing-reader", "changed-image"])
def test_official_replays_instead_of_trusting_previously_complete_ledger(official_collection, damage):
    output, _, _, _, hybrid = official_collection
    assert exporter.consolidation.consolidate(output)["strict_accepted_count"] == 2
    if damage == "missing-reader":
        (hybrid / "reader/index.md").unlink()
    else:
        (hybrid / "reader/assets/page-001.png").write_bytes(b"changed")
    with pytest.raises(ValueError, match="1/2 sources strictly accepted"):
        exporter.build_official_collection(output_root=output, replay_jobs=4)
    assert not (output / "Markdown成品").exists()


@pytest.fixture
def official_mineru_book(official_collection):
    if shutil.which("pandoc") is None:
        pytest.skip("MinerU reader references require Pandoc")
    output, _, _, _, _ = official_collection
    registry = output / "conversions/_current/directory-registry.json"
    registrations = json.loads(registry.read_text(encoding="utf-8"))
    original_sources = Path(registrations[0]["source_list"])
    source = output.parent / "sources/子目录/MinerU.pdf"
    _synthetic_text_pdf(source)
    with original_sources.open("a", encoding="utf-8") as handle:
        handle.write(f"{source}\n")
    batch_root = output / "conversions/mineru"
    _registry(output, [*registrations, {"run_root": str(batch_root)}])
    package = _manifest(batch_root, [source], route="mineru")[source]
    reader = package / "reader"
    name = "images/subdir/chapter figure.png"
    asset = reader / name
    asset.parent.mkdir(parents=True)
    asset.write_bytes(b"MinerU image")
    index = reader / "index.md"
    index.write_text("# MinerU\n\n![Figure][ref]\n\n[ref]: images/subdir/chapter%20figure.png\n", encoding="utf-8")
    archive = package / "evidence/raw.zip"
    archive.parent.mkdir()
    with ZipFile(archive, "w") as raw:
        raw.write(index, "markdown.md")
        raw.write(asset, name)
        raw.writestr("images/unreferenced.png", b"archive only")
        raw.writestr("middle_json.json", json.dumps({
            "schema": "docvortex.middle", "schema_version": "2.0", "is_full_document": True,
            "metadata": {"file_suffix": "pdf", "producer": {"name": "mineru", "version": "4.3.0"},
                         "document": {"page_count": 1, "page_count_kind": "physical"}},
            "pages": [{"page_idx": 0, "blocks": [
                {"type": "text", "index": 0, "bbox": [0.1, 0.1, 0.7, 0.2], "content": "A figure"},
            ]}],
        }))
    _json(archive.parent / "publication.json", {
        "status": "published", "converter_exit_code": 0, "pages": "all",
        "archive": str(archive), "archive_sha256": exporter._sha256(archive), "markdown": str(index),
        "source_pdf": str(source), "source_pdf_sha256": exporter._sha256(source),
        "images": [name], "image_count": 1, "archive_only_image_count": 1, "reviewed_supplements": [],
    })
    completion = exporter.consolidation.batch._inspect_mineru_completion(
        package, source_path=str(source), source_sha256=exporter._sha256(source), requested_pages="all", write_report=True,
    )
    assert completion["accepted"], completion
    return output, index, asset


def test_official_exports_only_referenced_mineru_reader_files(official_mineru_book, capsys):
    output, index, asset = official_mineru_book
    assert exporter.main(["--output-root", str(output)]) == 0
    manifest = json.loads(capsys.readouterr().out)
    row = next(item for item in manifest["items"] if item["source_markdown"] == str(index))
    book = output / "Markdown成品/子目录/MinerU"
    name = "images/subdir/chapter figure.png"
    assert manifest["published_count"] == 3
    assert row["delivery_asset_sha256"] == {name: exporter._sha256(asset)}
    assert {path.relative_to(book).as_posix() for path in book.rglob("*") if path.is_file()} == {"index.md", name}
    assert (book / "index.md").read_bytes() == index.read_bytes()
    assert (book / name).read_bytes() == asset.read_bytes()


@pytest.mark.parametrize("when", ["before-replay", "after-replay"])
def test_official_rejects_changed_mineru_asset(official_mineru_book, monkeypatch, when):
    output, _, asset = official_mineru_book
    if when == "before-replay":
        assert exporter.consolidation.consolidate(output)["status"] == "complete"
        asset.write_bytes(b"changed after the previous ledger")
        reason = "2/3 sources strictly accepted"
    else:
        stage = exporter._stage_official_collection

        def mutate_then_stage(ledger, source_root, delivery):
            asset.write_bytes(b"changed after the fresh replay")
            return stage(ledger, source_root, delivery)

        monkeypatch.setattr(exporter, "_stage_official_collection", mutate_then_stage)
        reason = "invalid or changed export file"
    with pytest.raises(ValueError, match=reason):
        exporter.build_official_collection(output_root=output)
    assert not (output / "Markdown成品").exists()
    assert not list(output.glob(".pdf-collection-*"))


@pytest.mark.parametrize("interrupt", [True, False])
def test_official_copy_failure_leaves_no_visible_export(official_collection, monkeypatch, interrupt):
    output, _, _, _, _ = official_collection
    delivery = output / "Markdown成品"
    copy = shutil.copyfileobj

    def interrupted(source, target):
        assert not delivery.exists()
        if Path(target.name).name == "page-001.png":
            target.write(b"partial bytes")
            if interrupt:
                raise OSError("interrupted fixture copy")
            return
        return copy(source, target)

    monkeypatch.setattr(exporter, "try_clone_render", lambda *_: False)
    monkeypatch.setattr(exporter.shutil, "copyfileobj", interrupted)
    failure = (OSError, "interrupted fixture copy") if interrupt else (ValueError, "invalid or changed export file")
    with pytest.raises(failure[0], match=failure[1]):
        exporter.build_official_collection(output_root=output)
    assert not delivery.exists()
    assert not list(output.glob(".pdf-collection-*"))


@pytest.mark.parametrize("fault", ["bad-bytes", "hardlink", "disk-full"])
def test_official_clone_failure_leaves_no_visible_export(official_collection, monkeypatch, fault):
    output, _, _, _, hybrid = official_collection
    original = hybrid / "reader/assets/page-001.png"
    expected_hash = exporter._sha256(original)

    def bad_clone(source, destination):
        assert source == original
        if fault == "hardlink":
            destination.hardlink_to(source)
        elif fault == "bad-bytes":
            destination.write_bytes(b"wrong content")
        else:
            raise OSError("clone disk full")
        return True

    monkeypatch.setattr(exporter, "try_clone_render", bad_clone)
    failure = (OSError, "clone disk full") if fault == "disk-full" else (ValueError, "invalid or changed export file")
    with pytest.raises(failure[0], match=failure[1]):
        exporter.build_official_collection(output_root=output)
    assert exporter._sha256(original) == expected_hash and original.stat().st_nlink == 1
    assert not (output / "Markdown成品").exists()
    assert not list(output.glob(".pdf-collection-*"))


def test_official_leaves_existing_export_untouched(official_collection):
    output, _, _, _, _ = official_collection
    delivery = output / "Markdown成品"
    delivery.mkdir()
    marker = delivery / "existing.md"
    marker.write_bytes(b"prior export")
    with pytest.raises(FileExistsError, match="official delivery root must be new"):
        exporter.build_official_collection(output_root=output)
    assert list(delivery.iterdir()) == [marker]
    assert marker.read_bytes() == b"prior export"
