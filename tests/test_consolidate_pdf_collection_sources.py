from pathlib import Path
import json
import shutil

import pytest

from adapters import consolidate_pdf_collection_sources as consolidation
from adapters import lan_pdf_markdown_batch as batch
from tests.test_lan_pdf_markdown_batch import _write_complete_hybrid_run, _write_native_replay_run
from tests.test_pdf_hybrid_native_fast_path import _synthetic_text_pdf


def _json(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def _collection(tmp_path, *names):
    tmp_path = tmp_path.resolve()
    root = tmp_path / "output"
    sources = [tmp_path / f"{name}.pdf" for name in names]
    for source in sources:
        _synthetic_text_pdf(source)
    source_list = tmp_path / "original-sources.txt"
    source_list.write_text("".join(f"{source}\n" for source in sources), encoding="utf-8")
    return root, source_list, sources


def _registry(root, records):
    path = root / "conversions/_current/directory-registry.json"
    _json(path, records)
    return path


def _manifest(root, sources, *, pages="all", route=None):
    packages = {source: root / "runs" / f"registered-{source.stem}" for source in sources}
    path = root / "manifest.json"
    inputs = [{"source_path": str(source), "source_sha256": None} for source in sources]
    if route is not None:
        for item in inputs:
            item["route"] = route
    _json(path, {
        "mode": "lan-pdf-route-aware-batch",
        "config": {"pages": pages},
        "inputs": inputs,
        "run_roots": {
            str(source): {"path": str(package), "source_sha256": batch.sha256(source)}
            for source, package in packages.items()
        },
    })
    return packages


def _result(source, package, status, finish=None):
    return {"source_path": str(source), "source_sha256": batch.sha256(source), "run_root": str(package),
            "status": status, "finished_at": finish}


def _hybrid_package(package, source):
    _write_complete_hybrid_run(package, source=source, selected_pages=[1], total_pages=1)
    page = package / "page-units/p001.md"
    page.parent.mkdir()
    page.write_text("Page 1 text.\n", encoding="utf-8")
    _json(package / "evidence/page-routes/p001.json", {
        "page": 1, "status": "passed", "source_sha256": batch.sha256(source),
        "page_unit_sha256": batch.sha256(page),
    })
    _json(package / "reports/page-completion.json", {
        "status": "passed", "expected_pages": [1], "completed_pages": [1],
        **{key: [] for key in batch.hybrid_validator.COVERAGE_EXCEPTIONS},
    })
    _json(package / "reports/heading-repair.json", {
        "status": "passed", "index_sha256": batch.sha256(package / "index.md"),
        "validation": {"heading_prefix_only": True}, "formatting_validation": {"passed": True},
    })
    report = batch.hybrid_validator.validate_package(package, source)
    assert report["status"] == "passed"
    _json(package / batch.FINAL_VALIDATION_REPORT, report)
    return page


@pytest.mark.skipif(shutil.which("pdfinfo") is None, reason="strict replay requires pdfinfo")
def test_cli_selects_latest_strict_package_and_keeps_unresolved_candidates(tmp_path, capsys):
    root, source_list, sources = _collection(tmp_path, "two-routes", "native", "review", "failed", "pending", "unstarted")
    book, native_book, review, failed, pending, unstarted = sources
    current = root / "conversions/hybrid"
    historical = tmp_path.resolve() / "historical/native-only"
    later = root / "conversions/vision-only"
    _registry(root, [{"run_root": str(current), "source_list": str(source_list)},
                     {"run_root": str(historical)}, {"run_root": str(later)}])
    hybrid = _manifest(current, [book, review, pending])
    native = _manifest(historical, [book, native_book])
    unresolved = _manifest(later, [book, failed])
    for source in (book, native_book):
        _write_native_replay_run(native[source], source=source, selected_pages=[1], total_pages=1)
    _hybrid_package(hybrid[book], book)
    _hybrid_package(hybrid[review], review).unlink()
    _json(historical / "results.json", {"items": [_result(book, native[book], "passed", "2024-01-01T00:00:00Z")]})
    _json(current / "results.json", {"items": [
        _result(book, hybrid[book], "running"), _result(review, hybrid[review], "passed"),
    ]})
    _json(later / "results.json", {"items": [
        _result(book, unresolved[book], "needs-review", "2099-01-01T00:00:00Z"),
        _result(failed, unresolved[failed], "failed"),
    ]})

    assert consolidation.main(["--output-root", str(root)]) == 0
    verdict = json.loads(capsys.readouterr().out)
    path = Path(verdict["ledger_path"])
    assert path == root / "conversions/_consolidated/source-consolidation.json"
    assert verdict["status"] == "incomplete"
    serial_ledger = path.read_bytes()
    assert consolidation.main(["--output-root", str(root), "--replay-jobs", "4"]) == 0
    assert json.loads(capsys.readouterr().out) == verdict
    assert path.read_bytes() == serial_ledger
    ledger = json.loads(serial_ledger)
    assert ledger["expected_source_count"] == 6
    assert ledger["strict_accepted_count"] == 2
    assert ledger["unaccepted_count"] == 4
    assert ledger["counts"] == {"strict-accepted": 2, "needs-review": 1, "failed": 1, "pending": 2}
    assert ledger["registered_run_roots"] == [str(p) for p in (current, historical, later)]
    assert set(ledger["selected_run_roots"]) == {str(historical), str(current)}
    rows = ledger["sources"]
    assert list(rows) == [str(source) for source in sources]
    assert rows[str(book)]["selected_package_root"] == str(hybrid[book])
    assert rows[str(native_book)]["selected_package_root"] == str(native[native_book])
    assert [c["status"] for c in rows[str(book)]["candidates"]] == ["strict-accepted", "strict-accepted", "needs-review"]
    assert rows[str(book)]["candidates"][0]["recorded_status"] == "running"
    assert rows[str(review)]["status"] == "needs-review"
    assert rows[str(review)]["candidates"][0]["recorded_status"] == "passed"
    assert rows[str(failed)]["status"] == "failed"
    assert rows[str(pending)]["candidates"][0]["package_root"] == str(hybrid[pending])
    assert rows[str(unstarted)]["candidates"] == []
    assert all(rows[str(source)]["source_sha256"] == batch.sha256(source) for source in sources)


@pytest.mark.skipif(shutil.which("pdfinfo") is None, reason="strict replay requires pdfinfo")
def test_ignores_result_redirect_and_verifies_real_native_page_count(tmp_path):
    root, source_list, [redirected, wrong_count] = _collection(tmp_path, "redirected", "page-count")
    batch_root = root / "conversions/native-only"
    _registry(root, [{"run_root": str(batch_root), "source_list": str(source_list)}])
    packages = _manifest(batch_root, [redirected, wrong_count])
    alternate = batch_root / "unregistered"
    _write_native_replay_run(alternate, source=redirected, selected_pages=[1], total_pages=1)
    _write_native_replay_run(packages[wrong_count], source=wrong_count, selected_pages=[1, 2], total_pages=2)
    _json(batch_root / "results.json", {"items": [_result(redirected, alternate, "passed")]})

    verdict = consolidation.consolidate(root)
    assert verdict["strict_accepted_count"] == 0
    assert verdict["sources"][str(redirected)]["status"] == "pending"
    assert verdict["sources"][str(redirected)]["candidates"][0]["package_root"] == str(packages[redirected])
    assert verdict["sources"][str(wrong_count)]["candidates"][0]["reason"] == "package page count differs from the original PDF"


@pytest.mark.skipif(shutil.which("pdfinfo") is None, reason="strict replay requires pdfinfo")
@pytest.mark.parametrize(("pages", "total_pages", "index_matches", "reason"), [
    ("all", 1, True, None),
    ("1", 1, True, "manifest did not request all pages"),
    ("all", 2, True, "package page count differs from the original PDF"),
    ("all", 1, False, "SHA-256 mismatch"),
])
def test_mineru_replay_is_bound_to_manifest_and_reader(tmp_path, monkeypatch, pages, total_pages, index_matches, reason):
    root, source_list, [source] = _collection(tmp_path, "book")
    batch_root = root / "conversions/mineru"
    _registry(root, [{"run_root": str(batch_root), "source_list": str(source_list)}])
    package = _manifest(batch_root, [source], pages=pages, route="mineru")[source]
    index = package / "reader/index.md"
    index.parent.mkdir(parents=True)
    index.write_text("# Book\n", encoding="utf-8")
    _json(package / "evidence/publication.json", {"images": []})
    _json(package / batch.FINAL_VALIDATION_REPORT, {"status": "passed"})
    # An old result row cannot redirect the replay or select the route.
    _json(batch_root / "results.json", {"items": [_result(source, batch_root / "unregistered", "passed")]})

    def replay(run_root, *, source_path, source_sha256, requested_pages):
        assert (run_root, source_path, source_sha256, requested_pages) == (
            package, str(source), batch.sha256(source), pages,
        )
        return {"accepted": True, "status": "passed", "full_pdf_coverage": True, "total_pages": total_pages,
                "index_path": index, "index_sha256": batch.sha256(index) if index_matches else "0" * 64}

    monkeypatch.setattr(batch, "_inspect_mineru_completion", replay)
    verdict = consolidation.consolidate(root)
    row = verdict["sources"][str(source)]
    candidate, = row["candidates"]
    assert candidate["route"] == "mineru" and candidate["recorded_status"] is None
    if reason is None:
        assert row["status"] == "strict-accepted" and row["selected_package_root"] == str(package)
        assert candidate["index_markdown"] == str(index) and candidate["index_sha256"] == batch.sha256(index)
        assert candidate["reader_asset_sha256"] == {}
    else:
        assert row["status"] == "needs-review" and row["selected_package_root"] is None
        assert reason in candidate["reason"]


@pytest.mark.parametrize("problem", ["ambiguous-list", "duplicate-source", "source-changed", "escape", "missing-bind"])
def test_invalid_authoritative_input_keeps_previous_ledger(tmp_path, problem, capsys):
    root, source_list, [source] = _collection(tmp_path, "book")
    batch_root = root / "conversions/hybrid"
    _manifest(batch_root, [source])
    registry = [{"run_root": str(batch_root), "source_list": str(source_list)}]
    if problem == "ambiguous-list":
        second_list = source_list.with_name("not-original.txt")
        second_list.write_bytes(source_list.read_bytes())
        second = root / "conversions/native-only"
        _manifest(second, [source])
        registry.append({"run_root": str(second), "source_list": str(second_list)})
    elif problem == "duplicate-source":
        source_list.write_text(f"{source}\n{source}\n", encoding="utf-8")
    elif problem == "source-changed":
        source.write_bytes(source.read_bytes() + b"\n% changed after registration\n")
    else:
        path = batch_root / "manifest.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        if problem == "escape":
            data["run_roots"][str(source)]["path"] = str(root / "not-within-batch")
        else:
            del data["run_roots"][str(source)]
        _json(path, data)
    _registry(root, registry)
    path = root / "conversions/_consolidated/source-consolidation.json"
    _json(path, {"kept": True})
    original = path.read_bytes()

    assert consolidation.main(["--output-root", str(root)]) == 1
    stderr = capsys.readouterr().err
    assert {
        "ambiguous-list": "exactly one original source_list", "duplicate-source": "duplicate source list entry",
        "source-changed": "SHA-256 mismatch", "escape": "package path outside batch", "missing-bind": "missing manifest registration",
    }[problem] in stderr
    assert path.read_bytes() == original


@pytest.mark.parametrize("external", [False, True])
@pytest.mark.parametrize("publish_repair", [False, True])
def test_busy_official_queue_keeps_previous_ledger(tmp_path, external, publish_repair, capsys):
    root, source_list, [source] = _collection(tmp_path, "book")
    batch_root = (tmp_path.resolve() / "historical" if external else root / "conversions") / "hybrid"
    packages = _manifest(batch_root, [source])
    _registry(root, [{"run_root": str(batch_root), "source_list": str(source_list)}])
    path = root / "conversions/_consolidated/source-consolidation.json"
    _json(path, {"kept": True})
    original = path.read_bytes()
    command = ["--output-root", str(root)]
    if publish_repair:
        command.extend(["--publish-retained-render", str(source), str(packages[source]),
                        str(tmp_path / "nonexistent-isolated-candidate")])

    with batch.acquire_collection_lock(lock_root=batch_root.parent, batch_root=batch_root, entries=[]):
        assert consolidation.main(command) == 1
        assert "active PDF collection queue" in capsys.readouterr().err
    assert path.read_bytes() == original


@pytest.mark.parametrize(("option", "publisher"), [
    ("--publish-native-literal", "publish_native_literal"),
    ("--publish-retained-render", "publish"),
])
def test_cli_registers_distinct_repairs_under_one_lock(tmp_path, monkeypatch, capsys, option, publisher):
    from adapters import pdf_hybrid_retained_render_recovery as recovery

    root, source_list, sources = _collection(tmp_path, "one", "two")
    batch_root = root / "conversions/hybrid"
    packages = _manifest(batch_root, sources)
    _registry(root, [{"run_root": str(batch_root), "source_list": str(source_list)}])
    expected, options, calls = {}, [], []
    for source in sources:
        package = packages[source]
        candidate = tmp_path.resolve() / f"candidate-{source.stem}"
        candidate.mkdir()
        package.mkdir(parents=True)
        options.append([option, str(source), str(package), str(candidate)])
        expected[str(package)] = str(tmp_path.resolve() / f"preserved-{source.stem}")

    def publish(package, source, fingerprint, candidate, *, replay_jobs):
        assert packages[source] == package and fingerprint == batch.sha256(source)
        assert candidate.name == f"candidate-{source.stem}" and replay_jobs == 4
        with pytest.raises(batch.BatchLockError, match="active PDF collection queue"):
            with batch.acquire_collection_lock(lock_root=batch_root.parent, batch_root=batch_root, entries=[]):
                pytest.fail("lost collection lock while publishing distinct repairs")
        calls.append(source)
        return Path(expected[str(package)])

    monkeypatch.setattr(recovery, publisher, publish)
    command = ["--output-root", str(root), "--replay-jobs", "4"]
    assert consolidation.main(command + options[0] + options[0]) == 1
    assert "same package" in capsys.readouterr().err and not calls
    assert consolidation.main(command + options[0] + options[1]) == 0
    assert json.loads(capsys.readouterr().out)["preserved_original_packages"] == expected
    assert calls == sources


def test_atomic_replace_failure_preserves_ledger_and_removes_temporary_file(tmp_path, monkeypatch):
    root, source_list, [source] = _collection(tmp_path, "book")
    batch_root = root / "conversions/hybrid"
    _manifest(batch_root, [source])
    _registry(root, [{"run_root": str(batch_root), "source_list": str(source_list)}])
    path = root / "conversions/_consolidated/source-consolidation.json"
    _json(path, {"kept": True})
    original = path.read_bytes()

    def fail_replace(temporary, destination):
        assert temporary.parent == destination.parent == path.parent
        assert json.loads(temporary.read_bytes())["strict_accepted_count"] == 0
        assert destination.read_bytes() == original
        with pytest.raises(batch.BatchLockError, match="active PDF collection queue"):
            with batch.acquire_collection_lock(lock_root=batch_root.parent, batch_root=batch_root, entries=[]):
                pytest.fail("queue lock was released before publication")
        raise OSError("rename failed")

    monkeypatch.setattr(consolidation.os, "replace", fail_replace)
    with pytest.raises(OSError, match="rename failed"):
        consolidation.consolidate(root)
    assert path.read_bytes() == original
    assert list(path.parent.iterdir()) == [path]
