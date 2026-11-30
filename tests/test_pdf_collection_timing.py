from datetime import datetime, timezone
import json
from pathlib import Path
import uuid

from adapters import pdf_background_task as background
from adapters import pdf_collection_timing as timing
from adapters import pdf_resource_slots as slots


def _iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat()


def _write_rows(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"".join((json.dumps(row) + "\n").encode() for row in rows))


def _note(attempt, at, phase, page=None, **details):
    return dict(attempt=attempt, event="note", phase=phase, page=page, timestamp=_iso(at), details=details)


def _work(attempt, key, page, start, stop, *, phase="ocr", local=True, wait=.3, outcome="returned"):
    row = dict(attempt=attempt, pid=123, page=page, phase=phase, work_id=key, local=local, visual=False)
    return [dict(row, event="started", timestamp=_iso(start)),
            dict(row, event="finished", timestamp=_iso(stop), elapsed_seconds=stop - start,
                 wait_seconds=wait, outcome=outcome)]


def test_attempt_partition_overlap_retries_legacy_and_bad_rows(tmp_path):
    old, new = uuid.uuid4().hex, uuid.uuid4().hex
    source, package = "/books/two.pdf", tmp_path / "two"
    evidence = package / slots.MANAGED_ACTIVITY_JOURNAL
    old_intervals = _work(old, "old", 1, 10, 30)
    first = _work(new, "first", 2, 102, 112)
    second = _work(new, "second", 3, 107, 120, outcome="raised")
    third = _work(new, "retry", 3, 120, 126)
    nested = _work(new, "inner", 2, 104, 109, phase="ocr-render", local=False)
    _write_rows(evidence, [*old_intervals, *first, first[-1], *second, *third, *nested,
                           _work(new, "missing-finish", 4, 121, 128)[0],
                           dict(first[0], event="waiting", page=5, work_id="waiting"),
                           _note(new, 100, "book-plan", selected_pages=list(range(1, 6)), resume=True),
                           _note(new, 101, "book-reuse", reused_pages=[1, 5]),
                           _note(new, 103, "native-reused", 2),
                           _note(new, 119, "page-retry", 3, stage="ocr"),
                           _note(new, 119, "page-retry", 3, stage="ocr"),
                           _note(new, 104, "page-reused", 1), _note(new, 112, "page-committed", 2),
                           _note(new, 126, "page-committed", 3), _note(new, 127, "page-committed", 3)])
    with evidence.open("ab") as stream:
        stream.write(b"{bad row}\n{partial")
    supervisor = tmp_path / slots.COLLECTION_TIMING_JOURNAL
    _write_rows(supervisor, [dict(_note(new, 100, "book-dispatched", queue_seconds=4, resume=True), source_path=source),
                             dict(_note(new, 128, "book-finished", elapsed_seconds=28, accepted=True), source_path=source)])
    before = evidence.read_bytes(), supervisor.read_bytes()
    snapshot = timing.report(tmp_path, {source: package}, since=100, now=160, active_attempts={},
                             source=source, legacy_accepts={source})
    assert snapshot["bad_or_partial_rows"] == 2
    assert snapshot["local_slot_seconds"] == 29
    assert snapshot["local_slot_wall_seconds"] == snapshot["observed_work_wall_seconds"] == 24
    assert snapshot["phases"]["ocr"]["samples"] == 3
    assert snapshot["phases"]["ocr"]["explicit_exception_count"] == 1
    assert snapshot["phases"]["ocr"]["median_seconds"] == 10
    assert snapshot["phases"]["ocr"]["p95_seconds"] == 13
    book, = snapshot["books"]
    assert book["unmatched_started"] == book["unmatched_waiting"] == 1
    assert book["book_wall_seconds"] == 28
    assert book["queue_after_ready_seconds"] == 4
    assert book["fresh_page_checkpoints"] == 2
    assert book["reused_pages_observed"] == 2
    assert book["cache_hits_by_phase_observed"] == {"native-reused": 1}
    assert book["retry_events_observed"] == 1
    assert snapshot["throughput"]["pages_per_minute"] == 2
    assert snapshot["throughput"]["strict_accepted_books_per_hour"] == 60
    assert snapshot["throughput"]["of_which_from_bound_result_rows_only"] == 0
    hist = timing.report(tmp_path, {source: package}, since=100, now=160,
                         active_attempts={}, source=source, page=1, history=True)
    assert [row["attempt"] for row in hist["books"]] == [old, new]
    assert hist["books"][1]["page"]["reused"] is True
    assert hist["local_slot_wall_seconds"] == 20
    assert hist["throughput"] is None
    terminal = timing.report(tmp_path, {source: package}, since=100, now=2000, active_attempts={}, ended_at=160)
    assert terminal["throughput"]["wall_seconds"] == 60
    assert (evidence.read_bytes(), supervisor.read_bytes()) == before


def test_eta_requires_exact_worklist_recent_stable_samples_and_live_attempt(tmp_path):
    attempt = uuid.uuid4().hex
    source, package = "/books/scan.pdf", tmp_path / "scan"
    evidence = package / slots.MANAGED_ACTIVITY_JOURNAL
    commits = [_note(attempt, 100 + 2 * page, "reader-scan-committed", page, status="ok") for page in range(1, 26)]
    plan = _note(attempt, 101, "reader-scan-plan", 1, pages=list(range(1, 36)), last_source_page=36)

    def eta(now=152, live=attempt):
        report = timing.report(tmp_path, {source: package}, since=100, now=now,
                               active_attempts={source: live}, source=source)
        return report["books"][0]["eta"]

    _write_rows(evidence, commits)
    assert eta()["reason"] == "no-live-exact-reader-scan-worklist"
    _write_rows(evidence, [plan, *commits[:-1]])
    assert eta()["reason"] == "fewer-than-25-comparable-scan-checkpoints"
    _write_rows(evidence, [plan, *commits])
    assert eta()["seconds_range"] == [20, 20]
    assert eta()["source_page_window"] == [1, 36]
    assert eta(live="old")["status"] == "withheld"
    assert eta(now=200)["status"] == "withheld"
    _write_rows(evidence, [plan, *commits[:-1], dict(commits[-1], details={"status": "failed"})])
    assert eta()["status"] == "withheld"


def test_legacy_registration_and_strict_book_counts_without_loading_pdf(tmp_path):
    source, package = str(tmp_path / "removed.pdf"), tmp_path / "batch" / "package"
    batch = package.parent
    attempt = uuid.uuid4().hex
    _write_rows(package / slots.MANAGED_ACTIVITY_JOURNAL, _work(attempt, "first", 1, 202, 203))
    frozen = tmp_path / "frozen.txt"
    frozen.write_text(source + "\n")
    state = {"source_list_snapshot": str(frozen), "run_root": str(batch),
             "started_at": _iso(100), "resumed_at": _iso(200), "route": "hybrid", "pages": "all"}
    progress = {"updated_at": _iso(205)}
    manifest = {"mode": "lan-pdf-route-aware-batch", "batch_id": "batch", **progress, "config": {"pages": "all"},
                "inputs": [dict(source_path=source, route="hybrid", source_sha256=None)],
                "run_roots": {source: {"path": str(package), "source_sha256": "test-digest"}}}
    (batch / "manifest.json").write_text(json.dumps(manifest))
    row = {"source_path": source, "run_root": str(package), "source_sha256": "test-digest",
           "execution": "completed", "status": "passed", "accepted": True, "full_pdf_coverage": True,
           "started_at": _iso(202), "finished_at": _iso(204)}
    results = batch / "results.json"
    results.write_text(json.dumps(dict(progress, batch_id="batch", items=[row])))
    kwargs = dict(source=source, page=None, history=False)
    data = background._collection_timing_report(state, progress, {}, **kwargs)
    assert data["unbound_sources"] == 0
    assert data["phases"]["ocr"]["samples"] == 1
    assert data["throughput"]["of_which_from_bound_result_rows_only"] == 1
    results.write_text(json.dumps(dict(progress, batch_id="batch", items=[dict(row, execution="skipped-existing")])))
    assert background._collection_timing_report(state, progress, {}, **kwargs)["throughput"]["strict_accepted_new_books_observed"] == 0
