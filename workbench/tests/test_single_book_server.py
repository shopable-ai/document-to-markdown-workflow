import hashlib
import json
import os
import threading
import time
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import quote

import pytest

from workbench import single_book_server as server


def write_record(root, relative, value):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


@pytest.fixture
def registered(tmp_path, monkeypatch):
    tmp_path = tmp_path.resolve()
    app = server.SingleBook(tmp_path / "state", tmp_path / "output")
    run_id = "book-" + "a" * 32
    root = app.default_output / "Book Package"
    source = tmp_path / "测试 PDF.pdf"
    source.write_text("%PDF-test", encoding="utf-8")
    record = {"run_id": run_id, "source": str(source), "output_root": str(root.parent),
              "run_root": str(root), "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
              "total_pages": 5, "activated_at": time.time() - 1}
    app.save(record)
    write_record(app.manager_state, f"{run_id}/progress-current.json", {})
    backend = {**record, "task_type": "hybrid-pdf", "status": "running", "active": True,
               "completed_pages": 0, "failed_pages": 0, "updated_at": "2026-12-05T12:00:00+00:00"}
    monkeypatch.setattr(server, "manager_command", lambda *args: backend)
    root.mkdir(parents=True)
    return app, record, backend, root


def passing_reports(record, root):
    index = root / "index.md"
    reader = root / "reader/index.md"
    reader.parent.mkdir()
    index.write_text("Canonical Markdown", encoding="utf-8")
    reader.write_text("Reader projection with different bytes", encoding="utf-8")
    source_fields = {key: record[key] for key in ("source", "source_sha256")}
    engineering = write_record(root, server.ENGINEERING, {
        **source_fields, "validator": "pdf-hybrid-output-validator", "status": "passed",
        "actual_full_pdf_coverage": True, "index_sha256": hashlib.sha256(index.read_bytes()).hexdigest(),
    })
    audit = write_record(root, server.READER_AUDIT, {"pages": []})
    reader_fields = {
        "schema": "pdf-hybrid-reader-visual-validation", "status": "passed", "bytes_verified": True,
        "semantic_status": "resolved", "unresolved_pages": [],
        "audit_sha256": hashlib.sha256(audit.read_bytes()).hexdigest(),
        "projection_index_sha256": hashlib.sha256(reader.read_bytes()).hexdigest(),
    }
    receipt = write_record(root, server.READER_RECEIPT, reader_fields)
    write_record(root, "progress.json", {**source_fields, "status": "passed",
                                         "reader_visual": {"stage": "reader_visual_projection", **reader_fields}})
    write_record(root, "reports/page-completion.json", {"completed_pages": [1, 2, 3, 4, 5], "failed_pages": []})
    return index, reader, engineering, receipt


def test_stop_rejects_a_previous_attempt_of_the_same_run(registered, monkeypatch):
    app, record, backend, _ = registered
    old_attempt = "2026-12-05T11:00:00+00:00"
    new_attempt = "2026-12-05T12:00:00+00:00"
    backend["started_at"] = new_attempt
    calls = []

    def command(action, *args):
        if action == "status":
            return backend
        calls.append((action, args))
        return {**backend, "status": "cancelled", "active": False}

    monkeypatch.setattr(app, "command", command)
    target = {"run_id": record["run_id"], "attempt": old_attempt}
    with pytest.raises(server.APIError) as stale:
        app.control("cancel", target)
    assert stale.value.payload["error"]["code"] == "attempt_changed"
    assert calls == []

    terminal = app.control("cancel", {**target, "attempt": new_attempt})["task"]
    assert terminal["status"] == "cancelled"
    assert calls == [("cancel", (record["run_id"],))]


@pytest.mark.parametrize("changed", ["index", "reader", "report", "blank-proof", "audit", "receipt"])
def test_delivery_requires_separate_index_and_reader_digests(registered, changed, monkeypatch):
    app, record, backend, root = registered
    backend.update(status="completed", active=False, completed_pages=5)
    index, reader, engineering, receipt = passing_reports(record, root)
    proof = None
    if changed == "blank-proof":
        proof = write_record(root, server.BLANK_PROOF, {"schema": "synthetic-proof"})
        write_record(root, server.READER_RECEIPT, {**json.loads(receipt.read_text()), "status": "needs-review",
                                                 "semantic_status": "needs-review", "unresolved_pages": [{"page": 2}]})
        progress = json.loads((root / "progress.json").read_text())
        progress["reader_visual"].update(status="passed", blank_page_proof_sha256=hashlib.sha256(proof.read_bytes()).hexdigest())
        write_record(root, "progress.json", progress)
    opened = []
    monkeypatch.setattr(server, "open_local", opened.append)
    task = app.current()["task"]
    assert (task["status"], task["validation_status"], task["completed_pages"]) == ("completed", "passed", 5)
    assert task["updated_at"] == backend["updated_at"]
    request = {"run_id": record["run_id"], "kind": "markdown"}
    assert app.open_result(request) == {"ok": True}
    if changed == "report":
        engineering.unlink()
    elif changed == "receipt":
        data = json.loads(receipt.read_text())
        del data["semantic_status"]
        write_record(root, server.READER_RECEIPT, data)
    else:
        path = {"index": index, "reader": reader, "blank-proof": proof, "audit": root / server.READER_AUDIT}[changed]
        path.write_text("Changed after independent validation", encoding="utf-8")
    task = app.current()["task"]
    assert (task["status"], task["backend_status"], task["validation_status"]) == ("needs-review", "completed", "not-run")
    assert not task["can_open_markdown"]
    with pytest.raises(server.APIError) as caught:
        app.open_result(request)
    assert caught.value.status == 409
    assert opened == [index]


def test_live_observation_requires_same_run_source_and_attempt(registered):
    app, record, backend, root = registered
    from datetime import datetime, timezone

    attempt = datetime.now(timezone.utc).isoformat()
    live = {key: record[key] for key in ("run_id", "source", "source_sha256", "run_root", "total_pages")}
    live.update(attempt=attempt, updated_at=attempt, phase="page-processing", active_pages=[3, 4],
                completed_pages=2, failed_pages=0, freshness="recent")
    backend.update(started_at=attempt, hybrid_progress=live)
    task = app.current()["task"]
    assert (task["completed_pages"], task["active_pages"], task["current_page"]) == (2, [3, 4], None)
    assert task["progress_updated_at"] == attempt and task["updated_at"] != attempt
    live.update(phase="independent_acceptance", active_pages=[], completed_pages=5)
    passing_reports(record, root)
    task = app.current()["task"]
    assert (task["phase"], task["completed_pages"], task["validation_status"]) == ("independent_acceptance", 5, "not-run")
    assert not task["can_open_markdown"]
    with pytest.raises(server.APIError) as denied:
        app.open_result({"run_id": record["run_id"], "kind": "markdown"})
    assert denied.value.status == 409

    for field in ("attempt", "source_sha256", "source", "run_root", "run_id", "total_pages"):
        backend["hybrid_progress"] = {**live, field: "mismatch"}
        task = app.current()["task"]
        assert (task["completed_pages"], task["phase"], task["progress_updated_at"]) == (None, None, None)


def test_review_failure_active_and_stale_progress(registered):
    app, record, backend, root = registered
    task = app.current()["task"]
    assert task["completed_pages"] is None and task["phase"] is None
    assert task["can_cancel"] and not task["can_open_directory"]
    _, _, _, receipt = passing_reports(record, root)
    progress = json.loads((root / "progress.json").read_text())
    progress.update(status="needs-review")
    progress["reader_visual"].update(status="needs-review", semantic_status="needs-review",
                                     unresolved_pages=[{"page": 3}, {"page": 2}])
    write_record(root, "progress.json", progress)
    write_record(root, server.READER_RECEIPT, progress["reader_visual"])
    backend.update(status="failed", active=False)
    task = app.current()["task"]
    assert task["status"] == "needs-review" and task["validation_status"] == "needs-review"
    assert task["validation_report_path"] == str(receipt) and task["can_open_report"]
    assert task["review_pages"] == [2, 3]
    assert not task["can_open_markdown"]
    write_record(app.manager_state, f"{record['run_id']}/progress-current.json", {"resumed_at": "2099-01-01T00:00:00+00:00"})
    backend.update(status="running", active=True)
    task = app.current()["task"]
    assert task["status"] == "running" and task["phase"] is None and task["completed_pages"] is None
    assert task["validation_status"] == "not-run"
    backend.update(status="failed", active=False)
    log = app.manager_state / record["run_id"] / "run.log"
    log.write_text("Failure details", encoding="utf-8")
    task = app.current()["task"]
    assert task["status"] == "failed" and task["can_resume"] and task["log_path"] == str(log)
    with pytest.raises(server.APIError) as unknown:
        app.open_result({"run_id": "../other", "kind": "log"})
    assert unknown.value.status == 404
    log.unlink()
    log.symlink_to(Path(record["source"]))
    assert not app.current()["task"]["can_open_log"]


@pytest.mark.parametrize("pages, expected", [([{"page": 4}, {"page": 1}], "needs-review"),
                                             ([{"page": 6}], "not-run"), ([], "not-run")])
def test_engineering_and_reader_bytes_pass_with_unresolved_semantics(registered, monkeypatch, pages, expected):
    app, record, backend, root = registered
    backend.update(status="completed", active=False, completed_pages=5)
    _, _, _, receipt = passing_reports(record, root)
    checkpoint = json.loads((root / "progress.json").read_text())
    checkpoint["reader_visual"].update(semantic_status="needs-review", unresolved_pages=pages)
    write_record(root, "progress.json", checkpoint)
    write_record(root, server.READER_RECEIPT, checkpoint["reader_visual"])
    opened = []
    monkeypatch.setattr(server, "open_local", opened.append)
    task = app.current()["task"]
    assert (task["backend_status"], task["completed_pages"], task["validation_status"]) == ("completed", 5, expected)
    assert task["markdown_path"] is None and not task["can_open_markdown"]
    with pytest.raises(server.APIError) as blocked:
        app.open_result({"run_id": record["run_id"], "kind": "markdown"})
    assert blocked.value.status == 409 and not opened
    if expected == "needs-review":
        assert task["review_pages"] == [1, 4]
        assert app.open_result({"run_id": record["run_id"], "kind": "report"}) == {"ok": True}
        assert opened == [receipt]


def test_fresh_stage_does_not_borrow_old_attempt_page_count(registered):
    app, record, backend, root = registered
    assert backend["completed_pages"] == backend["failed_pages"] == 0
    page_report = write_record(root, "reports/page-completion.json", {"completed_pages": 5, "failed_pages": 0})
    stale = record["activated_at"] - 1
    os.utime(page_report, (stale, stale))
    source = {key: record[key] for key in ("source", "source_sha256")}
    checkpoint = {**source, "stage": "independent_acceptance"}
    write_record(root, "progress.json", checkpoint)
    task = app.current()["task"]
    assert task["phase"] == "independent_acceptance"
    assert (task["completed_pages"], task["failed_pages"]) == (None, None)
    write_record(root, "progress.json", {**checkpoint, "page_completion": {"completed_pages": 5, "failed_pages": 0}})
    task = app.current()["task"]
    assert task["completed_pages"] == 5 and task["validation_status"] == "not-run"
    assert not task["can_open_markdown"]


def test_same_source_worker_check_explains_failed_recovery(registered):
    app, record, backend, root = registered
    backend.update(status="failed", active=False)
    source = {key: record[key] for key in ("source", "source_sha256")}
    write_record(root, "progress.json", {**source, "status": "failed"})
    result = {**source, "status": "failed", "checks": {"no_background_processes": False}}
    write_record(root, "acceptance.json", {**result, "source_sha256": "different-source"})
    assert app.current()["task"]["recovery_hint"] is None
    write_record(root, "acceptance.json", result)
    task = app.current()["task"]
    assert task["status"] == "failed" and not task["can_open_markdown"]
    assert "确认该来源已停止转换" in task["recovery_hint"]


def test_attempt_elapsed_uses_lifecycle_and_freezes_at_end(registered, monkeypatch):
    app, _, backend, _ = registered
    backend.update(started_at="2026-12-05T13:01:54+00:00")
    monkeypatch.setattr(server.time, "time", lambda: server.single_progress.timestamp("2026-12-05T13:02:59+00:00"))
    running = app.current()["task"]
    assert (running["attempt"], running["attempt_ended_at"], running["elapsed_seconds"]) == (backend["started_at"], None, 65)

    backend.update(status="completed", active=False, completed_at="2026-12-05T13:09:21+00:00")
    finished = app.current()["task"]
    assert (finished["attempt_ended_at"], finished["elapsed_seconds"]) == (backend["completed_at"], 447)

    backend.update(status="cancelled", resumed_at="2026-12-05T13:13:40+00:00",
                   cancelled_at="2026-12-05T13:14:22+00:00")
    cancelled = app.current()["task"]
    assert (cancelled["attempt"], cancelled["attempt_ended_at"], cancelled["elapsed_seconds"]) == (
        backend["resumed_at"], backend["cancelled_at"], 42,
    )
    del backend["cancelled_at"]
    assert app.current()["task"]["elapsed_seconds"] is None

    backend.update(status="running", active=True)
    assert app.current()["task"]["elapsed_seconds"] is None


def test_recognition_counts_are_bound_to_completed_full_package(registered):
    app, record, backend, root = registered
    rows = [{"page": 1, "route": "native-only"}, {"page": 2, "recognition_route": "apple-vision-ocr"},
            {"page": 3, "recognition_route": "apple-vision-ocr"},
            {"page": 4, "recognition_route": "apple-vision-ocr-fallback"},
            {"page": 5, "recognition_route": "lan-visual-model"}]
    summary = {key: record[key] for key in ("source", "source_sha256", "run_root")}
    summary.update(status="passed", page_routes=rows)
    write_record(root, "summary.json", summary)
    assert app.current()["task"]["page_recognition_counts"] == {}
    backend.update(status="completed", active=False)
    task = app.current()["task"]
    assert task["task_type"] == "hybrid-pdf"
    assert task["page_recognition_counts"] == {
        "native-text": 1, "apple-vision-ocr": 2, "apple-vision-ocr-fallback": 1, "lan-visual-model": 1,
    }
    write_record(root, "summary.json", {**summary, "source_sha256": "another source"})
    assert app.current()["task"]["page_recognition_counts"] == {}
    write_record(root, "summary.json", {**summary, "page_routes": rows[:-1] + [rows[0]]})
    assert app.current()["task"]["page_recognition_counts"] == {}


def test_preflight_binding_and_recovery(registered, monkeypatch):
    app, record, backend, _ = registered
    backend.update(status="cancelled", active=False)
    source = Path(record["source"])
    monkeypatch.setattr(server, "source_facts", lambda path: (
        hashlib.sha256(path.read_bytes()).hexdigest(), 5, server.file_identity(path),
    ))
    data = {"source": str(source), "output": record["output_root"]}
    with pytest.raises(server.APIError) as no_confirmation:
        app.start(data)
    assert no_confirmation.value.payload["error"]["code"] == "preflight_changed"
    plan = app.preflight(data)
    assert plan["preflight"]["resume_run_id"] == record["run_id"]
    assert plan["run_root"] == record["run_root"]
    with pytest.raises(server.APIError) as existing:
        app.start({**data, "run_root": plan["run_root"], "sha256": plan["sha256"]})
    assert existing.value.payload["error"]["code"] == "resume_existing"
    source.write_text("%PDF-new-version", encoding="utf-8")
    with pytest.raises(server.APIError) as stale:
        app.start({**data, "preflight_token": plan["preflight"]["token"]})
    assert stale.value.payload["error"]["code"] == "preflight_changed"
    reopened = server.SingleBook(app.state_dir, app.default_output)
    assert reopened.current()["task"]["run_id"] == record["run_id"]
    with pytest.raises(server.APIError) as changed:
        reopened.control("resume", {"run_id": record["run_id"]})
    assert changed.value.payload["error"]["code"] == "source_changed"


def test_http_static_and_local_request_boundaries(tmp_path, monkeypatch):
    tmp_path = tmp_path.resolve()
    app = server.SingleBook(tmp_path / "state", tmp_path / "output")
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("Single book", encoding="utf-8")
    outside = tmp_path / "private.js"
    outside.write_text("Private", encoding="utf-8")
    (static / "escape.js").symlink_to(outside)
    monkeypatch.setattr(server, "native_pick", lambda kind: None if kind == "source" else str(app.default_output))
    with server.Server(0, app, static) as http:
        thread = threading.Thread(target=http.serve_forever)
        thread.start()

        def request(method, path, *, headers=None, body=None):
            connection = HTTPConnection("127.0.0.1", http.server_port, timeout=5)
            try:
                connection.request(method, path, body=body, headers=headers or {})
                response = connection.getresponse()
                payload = response.read()
                return response.status, payload
            finally:
                connection.close()

        try:
            assert request("GET", "/") == (200, b"Single book")
            for path in ("/escape.js", "/%2e%2e/private.js", "/../private.js"):
                assert request("GET", path)[0] == 404
            for path in ("/api/status", "/api/task"):
                assert json.loads(request("GET", path)[1]) == {"task": None}
            assert request("GET", "/api/info", headers={"Host": f"remote.invalid:{http.server_port}"})[0] == 403
            pick = {"Content-Type": "application/json"}
            assert request("POST", "/api/pick/source", body="{}", headers={**pick, "Origin": "https://remote.invalid"})[0] == 403
            assert request("POST", "/api/pick/source", body="{}", headers={"Content-Type": "text/plain"})[0] == 415
            assert json.loads(request("POST", "/api/pick/source", body="{}", headers=pick)[1]) == {"path": None}
            assert json.loads(request("POST", "/api/pick/output", body="{}", headers=pick)[1]) == {"path": str(app.default_output)}

            upload = "/api/source/import"
            name = "本地 PDF.pdf"
            pdf = b"%PDF-1.7 bytes for import" + b"x" * (1024 * 1024)
            headers = {"Content-Type": "application/pdf", "X-PDF-Name": quote(name)}
            assert request("POST", upload, body=pdf[:40], headers={**headers, "Origin": "https://remote.invalid"})[0] == 403
            assert request("POST", upload, body=b"not a PDF", headers=headers)[0] == 400
            assert request("POST", upload, body=pdf[:40], headers={**headers, "X-PDF-Name": quote("../elsewhere.pdf")})[0] == 400
            status, payload = request("POST", upload, body=pdf, headers=headers)
            assert status == 200
            source = Path(json.loads(payload)["path"])
            assert source == app.state_dir / server.IMPORTED_SOURCES / hashlib.sha256(pdf).hexdigest() / name
            assert source.read_bytes() == pdf
            assert request("POST", upload, body=pdf, headers=headers) == (status, payload)
            assert json.loads(request("GET", "/api/status")[1]) == {"task": None}
            assert not app.default_output.exists()
        finally:
            http.shutdown()
            thread.join(timeout=5)
