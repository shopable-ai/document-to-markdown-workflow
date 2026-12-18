import fcntl
import hashlib
import io
import json
import os
import subprocess
import sys
from contextlib import contextmanager
from datetime import datetime, timezone
from http.client import HTTPConnection, IncompleteRead
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from zipfile import ZipFile

import pytest

from adapters.mineru_pdf_runtime import conversion_stage_prefix
from preview import server


WINDOW = "mineru.backend.analysis.pdf.window:_log_processing_window:116 - Hybrid processing window "
FINISHED = "mineru.backend.analyze:_log_infer_performance:26 - model_list infer finished, file_suffix=pdf, pages=104, cost=1s\n"


def log_line(at, line):
    return f"{at} | INFO     | {line}"


@contextmanager
def running(httpd):
    with httpd:
        worker = Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.01})
        worker.start()
        try:
            yield httpd.server_port
        finally:
            httpd.shutdown()
            worker.join()


def vision_request(port, method="GET", body=None, *, test=False, headers=None):
    connection = HTTPConnection("127.0.0.1", port, timeout=10)
    endpoint = server.API + "vision-settings" + ("/test" if test else "")
    try:
        connection.request(method, endpoint, json.dumps(body) if body is not None else None,
                           headers or {"Content-Type": "application/json"})
        response = connection.getresponse()
        return response.status, json.loads(response.read())
    finally:
        connection.close()


def test_workbench_link_opens_only_as_top_level_navigation(tmp_path):
    app = server.Preview(tmp_path / "state", tmp_path / "out")
    headers = {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"}
    with running(server.Server(0, app)) as port:
        base = f"http://127.0.0.1:{port}"
        for site in ("cross-site", "same-site"):
            request = Request(base + "/preview/index.html", headers={**headers, "Sec-Fetch-Site": site})
            with urlopen(request, timeout=5) as response:
                assert response.status == 200
                assert response.headers.get_content_type() == "text/html"

        for request in (
            Request(base + "/preview/index.html", headers={**headers, "Sec-Fetch-Dest": "iframe"}),
            Request(base + "/preview/index.html", headers={**headers, "Sec-Fetch-Mode": "cors"}),
            Request(base + "/preview/index.html", headers={**headers, "Origin": "https://elsewhere.invalid"}),
            Request(base + "/preview/index.html", headers={**headers, "Host": "elsewhere.invalid"}),
            Request(base + "/preview/index.html", method="POST", headers=headers),
            Request(base + "/preview/conversion.js", headers=headers),
            Request(base + server.API + "state", headers=headers),
        ):
            with pytest.raises(HTTPError) as error:
                urlopen(request, timeout=5)
            assert error.value.code == 403
            assert json.load(error.value)["error"]["code"] == "local_only"


def test_vision_settings_persist_independently_of_conversion(tmp_path):
    state_dir, output = tmp_path / "state", tmp_path / "out"
    config = {"address": " HTTP://Ollama.Local:11434/ ", "model": " qwen3-vl:30b "}
    saved = {"vision": {"address": "http://ollama.local:11434", "model": "qwen3-vl:30b"}}
    state_dir.mkdir()
    snapshot = {"version": 1, "batches": [{"id": "old-batch"}], "pending": [{"id": "old-upload"}]}
    state_path = state_dir / "state.json"
    state_path.write_text(json.dumps(snapshot))
    with running(server.Server(0, server.Preview(state_dir, output))) as port:
        assert vision_request(port) == (200, {"vision": None})
        status, _ = vision_request(port, "POST", {"vision": config}, headers={
            "Content-Type": "application/json", "Origin": "https://elsewhere.invalid",
        })
        assert status == 403
        assert vision_request(port, "POST", {"vision": config}) == (200, saved)
        assert json.loads(state_path.read_text()) == {**snapshot, **saved}
    with running(server.Server(0, server.Preview(state_dir, output))) as port:
        assert vision_request(port) == (200, saved)
        assert vision_request(port, "POST", {"vision": None}) == (200, {"vision": None})
        assert json.loads(state_path.read_text()) == {**snapshot, "vision": None}


@pytest.mark.parametrize("address", [
    "https://8.8.8.8", "http://[2001:4860:4860::8888]", "http://127.0.0.1:0",
    "http://127.0.0.1/api/show", "http://local:11434?", "http://user@localhost",
    "http://2130706433", "http://0x7f000001", "file:///tmp/model", "https://[::1]junk",
])
def test_vision_rejects_invalid_origin_or_public_ip(address):
    with pytest.raises(server.APIError) as error:
        server.vision_settings({"vision": {"address": address, "model": "model"}})
    assert error.value.status == 400


def test_vision_requires_all_resolved_addresses_to_be_local(monkeypatch):
    monkeypatch.setattr(server.socket, "getaddrinfo", lambda *args, **kwargs: [
        (0, 0, 0, "", ("192.168.1.20", 11434)), (0, 0, 0, "", ("8.8.8.8", 11434)),
    ])
    with pytest.raises(server.APIError) as error:
        server.probe_vision({"address": "http://ollama.local:11434", "model": "model"})
    assert error.value.payload["error"]["code"] == "vision_non_lan"


def test_vision_probe_only_queries_metadata_and_preserves_saved_settings(tmp_path, monkeypatch):
    replies = {
        "vision:latest": (200, {"capabilities": ["completion", "vision"]}),
        "text:latest": (200, {"capabilities": ["completion"]}),
        "unknown:latest": (200, {"details": {}}),
        "missing:latest": (404, {"error": "model not found"}),
        "redirect:latest": (307, {}),
    }
    calls = []

    class OllamaStub(BaseHTTPRequestHandler):
        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append((self.path, request))
            status, body = replies[request["model"]]
            self.send_response(status)
            if status == 307:
                self.send_header("Location", "/redirect-target")
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

    app = server.Preview(tmp_path / "state", tmp_path / "out")
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:1")
    with running(ThreadingHTTPServer(("127.0.0.1", 0), OllamaStub)) as ollama_port:
        with running(server.Server(0, app)) as port:
            address = f"http://localhost:{ollama_port}"
            for model, code in [("vision", None), ("text", "vision_unsupported"), ("unknown", "vision_unknown"),
                                ("missing", "vision_model_missing"), ("redirect", "vision_invalid_response")]:
                status, result = vision_request(port, "POST", {"vision": {
                    "address": address, "model": model + ":latest",
                }}, test=True)
                if code is None:
                    assert (status, result) == (200, {"vision": "supported"})
                else:
                    assert status in {422, 502}
                    assert result["error"]["code"] == code
            assert vision_request(port) == (200, {"vision": None})
    assert calls == [("/api/show", {"model": model}) for model in replies]


def test_mineru_progress_and_elapsed_use_current_source_attempt(tmp_path, monkeypatch):
    app = server.Preview(tmp_path / "state", tmp_path / "out", None)
    package = tmp_path / "book"
    file = {"id": "c" * 32, "name": "扫描版.pdf", "size": 100, "sha256": "fixture-hash", "pages": 104}
    source = app.source(file)
    other = {**file, "id": "d" * 32, "name": "另一份.pdf", "sha256": "another"}
    other_source = app.source(other)
    attempt, old_attempt = "a" * 32, "b" * 32
    started = "2026-12-06T08:00:00+08:00"
    generation = "2026-12-06T08:00:01+08:00"
    identity = {"source_path": str(source), "run_root": str(package), "started_at": started}
    result = {**identity, "attempt": attempt, "source_sha256": file["sha256"], "status": "running", "route": "mineru"}

    def commit(updated_at, result, scheduled):
        for name, data in {
            "manifest.json": {"mode": "lan-pdf-route-aware-batch", "run_roots": {
                str(source): {"path": str(package), "source_sha256": file["sha256"]},
                str(other_source): {"path": str(tmp_path / "other"), "source_sha256": other["sha256"]},
            }},
            "results.json": {"items": [result]},
            "progress-current.json": {"status": "running" if scheduled else "completed",
                                      "scheduled_sources": scheduled},
        }.items():
            (tmp_path / name).write_text(json.dumps({"batch_id": "batch", "updated_at": updated_at, **data}))

    commit(generation, result, [{**identity, "attempt": attempt}])
    clock = datetime(2026, 12, 6, 0, 1, 20, tzinfo=timezone.utc)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock.astimezone(tz)

    monkeypatch.setattr(server, "datetime", Clock)

    def make_log(attempt: str, content: str) -> Path:
        path = tmp_path / (conversion_stage_prefix(attempt) + "random") / "evidence" / "converter.log"
        path.parent.mkdir(parents=True)
        path.write_text(content)
        return path

    snapshot = {"status": "running", "started_at": started, "concurrency": {"active_sources": [str(source)]}}

    def task(file=file, **changes):
        manager = {**snapshot, **changes}
        return app.task(file, manager, server.CollectionEvidence(tmp_path, manager))[0]

    def observe(file=file, **changes):
        recorded = task(file, **changes)
        return tuple(recorded[key] for key in ("status", "processed_pages", "processing_window", "elapsed_seconds"))

    make_log(old_attempt, FINISHED)
    assert observe() == ("running", None, None, 80)
    assert task()["stage"] == "parsing"
    assert observe(concurrency={}) == ("queued", None, None, 80)
    assert task(concurrency={})["stage"] == "dispatched"
    wait = {"concurrency": {"waiting_sources": [str(source)]},
            "source_activity": [{"source_path": str(source), "started_at": started}]}
    waiting = task(**wait)
    assert (waiting["status"], waiting["stage"], waiting["elapsed_seconds"]) == ("queued", "waiting-resource", 80)
    assert waiting["dispatched_at"] == started
    assert waiting["finished_at"] is None
    assert task(other, **wait)["stage"] is None
    assert task(**{**wait, "source_activity": [{"source_path": str(source), "started_at": generation}]})["stage"] == "dispatched"

    first_window = log_line("2026-12-06 08:00:02.122 +08:00", WINDOW + "1/2: pages 1-64/104 (64 pages)\n")
    next_window = log_line("2026-12-06 08:01:21.840 +08:00", WINDOW + "2/2: pages 65-104/104 (40 pages)\n")
    log = make_log(attempt, first_window + "\rOCR-rec Predict: 100%| 839/839\r")
    assert observe() == ("running", 0, {"first": 1, "last": 64}, 80)
    assert task()["checkpoint_at"] == "2026-12-06T08:00:02.122000+08:00"

    log.write_text(first_window + next_window + WINDOW + "2/2: pages 65-105/105 (41 pages)\n")
    clock = datetime(2026, 12, 6, 0, 1, 23, tzinfo=timezone.utc)
    assert observe() == ("running", 64, {"first": 65, "last": 104}, 83)
    assert task()["checkpoint_at"] == "2026-12-06T08:01:21.840000+08:00"
    assert observe(other) == ("queued", None, None, None)
    with log.open("a") as stream:
        stream.write(first_window)
        stream.write("\rOCR-rec Predict: 100%| 839/839" * (server.BLOCK // 10))
    assert observe() == ("running", 64, {"first": 65, "last": 104}, 83)
    clock = datetime(2026, 12, 6, 0, 1, 24, tzinfo=timezone.utc)
    assert (task()["elapsed_seconds"], task()["checkpoint_at"]) == (84, "2026-12-06T08:01:21.840000+08:00")
    log.write_text(first_window + next_window + log_line("2026-12-06 08:01:23.391 +08:00", FINISHED))
    assert observe() == ("running", 104, None, 84)
    assert (task()["stage"], task()["checkpoint_at"]) == ("inference-finished", "2026-12-06T08:01:23.391000+08:00")
    assert observe({**file, "sha256": "another"}) == ("running", None, None, None)
    assert observe(resumed_at=generation) == ("running", None, None, None)
    cancel = {"status": "cancelled", "cancelled_at": "2026-12-06T08:01:24+08:00"}
    assert observe(**cancel) == ("cancelled", None, None, 84)
    assert (task(**cancel)["dispatched_at"], task(**cancel)["finished_at"]) == (started, cancel["cancelled_at"])
    assert (task(other, **cancel)["dispatched_at"], task(other, **cancel)["finished_at"]) == (None, None)
    assert task(status="paused")["finished_at"] is None

    journal = tmp_path / ".collection-attempts/timing.jsonl"
    journal.parent.mkdir()
    finish_note = {"phase": "book-finished", "source_path": str(source), "attempt": old_attempt,
                   "timestamp": "2026-12-06T08:01:23+08:00", "details": {"started_at": started}}
    journal.write_text(json.dumps(finish_note) + "\n")
    assert task(**cancel)["finished_at"] == cancel["cancelled_at"]
    journal.write_text(json.dumps({**finish_note, "attempt": attempt, "source_path": str(other_source)}) + "\n")
    assert task(**cancel)["finished_at"] == cancel["cancelled_at"]
    journal.write_text(json.dumps({**finish_note, "attempt": attempt}) + "\n")
    assert observe(**cancel) == ("cancelled", None, None, None)
    assert task(**cancel)["finished_at"] is None

    wrong_package = {**result, "run_root": str(tmp_path / "other")}
    commit(generation, wrong_package, [wrong_package])
    assert observe() == ("running", None, None, None)

    second_started = "2026-12-06T08:01:22+08:00"
    switched = {**result, "source_path": str(other_source), "source_sha256": other["sha256"],
                "run_root": str(tmp_path / "other"), "attempt": "e" * 32, "started_at": second_started}
    commit(second_started, switched, [switched])
    new_activity = {"active_sources": [str(other_source)]}
    assert observe(concurrency=new_activity) == ("queued", None, None, None)
    assert observe(other, concurrency=new_activity) == ("running", None, None, 2)

    interrupted = {"status": "failed", "current_phase": "worker-unverified", "active": False}
    assert task(**interrupted)["status"] == "unknown"
    stopped = task(other, **interrupted)
    assert stopped["status"] == "failed" and "中断" in stopped["reason"]
    assert stopped["dispatched_at"] == second_started and stopped["finished_at"] is None
    assert not stopped["markdown"]

    resumed_at = "2026-12-06T08:01:25+08:00"
    resumed = {**result, "attempt": "f" * 32, "started_at": resumed_at}
    commit(resumed_at, resumed, [resumed])
    clock = datetime(2026, 12, 6, 0, 1, 28, tzinfo=timezone.utc)
    assert observe(resumed_at=resumed_at) == ("running", None, None, 3)
    make_log(resumed["attempt"], first_window)
    assert observe(resumed_at=resumed_at) == ("running", 0, {"first": 1, "last": 64}, 3)
    assert task(resumed_at=resumed_at)["checkpoint_at"] is None
    assert task(resumed_at=resumed_at)["dispatched_at"] == resumed_at
    assert task(**cancel)["dispatched_at"] is None
    assert task(**cancel)["finished_at"] is None

    finished = "2026-12-06T08:01:40+08:00"
    commit(finished, {**result, "status": "failed", "finished_at": finished}, [])
    assert observe(status="failed") == ("failed", None, None, 100)
    assert task(status="failed")["dispatched_at"] is None
    assert task(status="failed")["finished_at"] == finished
    clock = datetime(2026, 12, 6, 0, 2, tzinfo=timezone.utc)
    assert observe(status="failed") == ("failed", None, None, 100)
    commit(finished, {**result, "status": "failed", "started_at": None, "finished_at": finished}, [])
    assert observe(status="failed") == ("failed", None, None, None)


def test_mineru_checkpoint_across_stream_chunks(tmp_path):
    window = WINDOW + "2/2: pages 65-104/104 (40 pages)\n"
    wanted = log_line("2026-12-06 08:01:21.840 +08:00", window)
    attempt = "a" * 32
    log = tmp_path / (conversion_stage_prefix(attempt) + "random") / "evidence" / "converter.log"
    log.parent.mkdir(parents=True)
    log.write_bytes(b"x" * (server.BLOCK - 30) + wanted.encode())
    assert server.mineru_page_progress(tmp_path, attempt, 104) == (64, {"first": 65, "last": 104})
    assert server.mineru_page_checkpoint(tmp_path, attempt, 104)[2] == datetime.fromisoformat("2026-12-06T08:01:21.840+08:00")
    log.write_text(log_line("2026-12-06 08:01:21.840", window))
    assert server.mineru_page_checkpoint(tmp_path, attempt, 104) == (64, {"first": 65, "last": 104}, None)


@pytest.mark.parametrize(("status", "markdown", "destination"), [
    ("passed", True, "reader"),
    ("needs-review", False, "."),
    ("failed", False, "."),
    ("running", False, None),
    ("awaiting-validation", False, None),
    ("unknown", False, None),
])
def test_open_result_uses_registered_task_and_gates_active_packages(tmp_path, monkeypatch, status, markdown, destination):
    app = server.Preview(tmp_path / "state", tmp_path / "out", None)
    package = tmp_path / "out" / "registered"
    (package / "reader").mkdir(parents=True)
    task_id = "c" * 32
    opened = []

    def result(requested_id):
        assert requested_id == task_id
        return {"status": status, "markdown": markdown}, package, None

    monkeypatch.setattr(app, "result", result)
    monkeypatch.setattr(server, "open_local", opened.append)
    if destination is None:
        with pytest.raises(server.APIError, match="暂时没有可打开"):
            app.open_result({"id": task_id})
        assert opened == []
    else:
        app.open_result({"id": task_id})
        assert opened == [package / destination]


@pytest.fixture
def staged_app(tmp_path, monkeypatch):
    def facts(path):
        data = path.read_bytes()
        if not data.startswith(b"%PDF-"):
            raise server.APIError(400, "invalid_pdf", "invalid PDF")
        return hashlib.sha256(data).hexdigest(), 1, server.file_identity(path)

    monkeypatch.setattr(server, "source_facts", facts)
    return server.Preview(tmp_path / "state", tmp_path / "output")


def test_published_progress_and_downloads_follow_current_dispatch(staged_app, monkeypatch):
    app = staged_app
    data = b"%PDF-fixture"
    app.import_file("book.pdf", io.BytesIO(data), len(data))
    file, = app.data["pending"]
    batch = {"id": "batch", "run_id": "run-1", "output": str(app.output_root), "files": [file]}
    app.save(batches=[batch], pending=[])
    root = app.root(batch)
    package = root / "book"
    source, digest = str(app.source(file)), file["sha256"]
    started, dispatched, finished = "2026-12-06T00:00:00Z", "2026-12-06T00:01:00Z", "2026-12-06T00:02:00Z"
    dispatch = {"source_path": source, "run_root": str(package), "attempt": "a" * 32, "started_at": dispatched}
    running_row = {**dispatch, "source_sha256": digest, "route": "mineru", "status": "running"}
    snapshot = {"status": "running", "started_at": started, "current_phase": "between-sources"}

    def write_json(path, record):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record))

    def commit(generation, rows, scheduled):
        checkpoint = {"batch_id": batch["id"], "updated_at": generation}
        write_json(root / "manifest.json", {**checkpoint, "mode": "lan-pdf-route-aware-batch", "run_roots": {
            source: {"path": str(package), "source_sha256": digest},
        }})
        write_json(root / "results.json", {**checkpoint, "items": rows})
        write_json(root / "progress-current.json", {**checkpoint, "status": snapshot["status"],
                                                    "scheduled_sources": scheduled})

    def timing(phase, recorded_at, started_at, *, attempt=dispatch["attempt"], **details):
        journal = root / ".collection-attempts/timing.jsonl"
        journal.parent.mkdir(exist_ok=True)
        entry = {"phase": phase, "timestamp": recorded_at, "source_path": source, "attempt": attempt,
                 "details": {"started_at": started_at, **details}}
        with journal.open("a") as stream:
            stream.write(json.dumps(entry) + "\n")

    monkeypatch.setattr(server.Preview, "batch_snapshot", lambda *_: (snapshot, {"resume_command": ["resume"]}))
    index, archive, receipt, log, report = (package / name for name in (
        server.INDEX, "evidence/raw.zip", "evidence/publication.json", "evidence/converter.log", server.REPORT,
    ))
    image = package / "reader/images/example.png"
    image.parent.mkdir(parents=True)
    image.write_bytes(b"image data")
    index.write_bytes(b"![example](images/example.png)")
    archive.parent.mkdir()
    archive.write_bytes(b"original archive")
    archive_hash = hashlib.sha256(archive.read_bytes()).hexdigest()
    write_json(receipt, {"status": "published", "pages": "all", "images": ["images/example.png"], "image_count": 1,
                         "markdown": str(index), "source_pdf": source, "source_pdf_sha256": digest,
                         "archive": str(archive), "archive_sha256": archive_hash})
    before_dispatch = datetime.fromisoformat(started).timestamp() + 30
    os.utime(receipt, (before_dispatch, before_dispatch))
    log.write_text(FINISHED.replace("104", "1"))

    with running(server.Server(0, app)) as port:
        url = f"http://127.0.0.1:{port}{server.API}"
        task_url = f"{url}task/{file['id']}/"

        def load_task():
            with urlopen(url + "state", timeout=5) as response:
                task, = json.load(response)["batches"][0]["tasks"]
                assert task["pages"] == 1
                return task

        def observe():
            task = load_task()
            return tuple(task[key] for key in ("status", "processed_pages", "markdown", "report"))

        commit(dispatched, [], [])
        assert observe() == ("queued", None, False, False)
        commit(dispatched, [running_row], [dispatch])
        snapshot.update(current_phase="source-processing", concurrency={"active_sources": [source]})
        assert observe() == ("running", None, False, False)
        assert load_task()["dispatched_at"] == "2026-12-06T00:01:00+00:00"

        # A fresh publication establishes the stage. Only the current log can establish the count.
        published_at = datetime.fromisoformat(dispatched).timestamp() + 1
        os.utime(receipt, (published_at, published_at))
        log.write_text("OCR-rec Predict: 100%| 1/1\n")
        assert observe() == ("awaiting-validation", None, False, False)
        assert load_task()["stage"] == "awaiting-validation"
        assert load_task()["checkpoint_at"] is None
        checkpoint = "2026-12-06T08:01:42.511000+08:00"
        log.write_text(log_line("2026-12-06 08:01:42.511 +08:00", FINISHED.replace("104", "1")))
        assert observe() == ("awaiting-validation", 1, False, False)
        refreshed = server.Preview(app.state_dir, app.output_root)
        refreshed_task, = refreshed.state()["batches"][0]["tasks"]
        assert (refreshed_task["status"], refreshed_task["processed_pages"]) == ("awaiting-validation", 1)
        assert refreshed_task["checkpoint_at"] == checkpoint

        write_json(report, {"validator": "mineru-pdf-package-validator", "status": "passed", "source_sha256": digest,
                            "physical_page_count": 1, "selected_pages": [1], "failures": [],
                            "checks": {"middle_json_physical_sequence": True}, "reader_markdown": str(index),
                            "archive_sha256": archive_hash})
        assert observe() == ("awaiting-validation", 1, False, False)
        for action in ("markdown", "report", "asset/images/example.png", "zip"):
            with pytest.raises(HTTPError) as rejected:
                urlopen(task_url + action, timeout=5)
            assert rejected.value.code == 404

        snapshot.update(status="completed", current_phase="completed", concurrency={})
        accepted = {**running_row, "status": "passed", "accepted": True, "full_pdf_coverage": True, "total_pages": 1,
                    "selected_page_count": 1, "validation_report": str(report), "finished_at": finished,
                    "execution": "converted", "started_at": "2026-12-06T00:01:00.020Z",
                    "index_sha256": hashlib.sha256(index.read_bytes()).hexdigest()}
        commit(finished, [accepted], [])
        assert observe() == ("passed", 1, True, True)
        legacy = load_task()
        assert legacy["dispatched_at"] is None
        assert legacy["finished_at"] == "2026-12-06T00:02:00+00:00"
        assert legacy["completed_at"] == legacy["finished_at"]
        assert legacy["elapsed_seconds"] == 59
        assert legacy["checkpoint_at"] is None

        timing("book-dispatched", "2026-12-06T00:01:00.001Z", dispatched, attempt="b" * 32)
        assert load_task()["dispatched_at"] is None
        timing("book-dispatched", "2026-12-06T00:01:00.001Z", dispatched)
        completed = load_task()
        assert completed["dispatched_at"] == "2026-12-06T00:01:00+00:00"
        assert completed["elapsed_seconds"] == 60
        assert completed["checkpoint_at"] == checkpoint
        assert completed["stage"] is None
        for action, path in (("markdown", index), ("report", report), ("asset/images/example.png", image)):
            with urlopen(task_url + action, timeout=5) as response:
                assert response.read() == path.read_bytes()
        with urlopen(task_url + "zip", timeout=5) as response, ZipFile(io.BytesIO(response.read())) as exported:
            assert exported.testzip() is None
            assert exported.namelist() == ["index.md", "images/example.png", server.REPORT]

        resumed_at = "2026-12-06T00:03:00Z"
        replay_started = "2026-12-06T00:03:02Z"
        replay_finished = "2026-12-06T00:03:05Z"
        replayed = {**accepted, "execution": "skipped-existing"}
        timing("startup-revalidation", "2026-12-06T00:02:05Z", finished, reused=True)
        snapshot.update(status="running", resumed_at=resumed_at)
        commit(resumed_at, [replayed], [])
        assert observe() == ("queued", None, False, False)
        assert load_task()["stage"] == "pending-revalidation"
        write_json(root / "progress-current.json", {
            "status": "running", "registry_updated_at": resumed_at, "updated_at": "2026-12-06T00:03:03Z",
            "startup_revalidation": {"active_source": source, "active_started_at": replay_started, "finished_at": None},
        })
        replaying = load_task()
        assert replaying["stage"] == "revalidating"
        assert replaying["revalidation_started_at"] == "2026-12-06T00:03:02+00:00"
        assert replaying["completed_at"] is None
        assert all(replaying[key] is None for key in ("dispatched_at", "finished_at", "revalidated_at", "checkpoint_at"))

        timing("startup-revalidation", replay_finished, replay_started, attempt="c" * 32, reused=True)
        assert observe() == ("queued", None, False, False)
        snapshot.update(status="completed", completed_at="2026-12-06T00:03:07Z")
        commit("2026-12-06T00:03:06Z", [replayed], [])
        assert observe() == ("passed", 1, True, True)
        revalidated = load_task()
        assert revalidated["revalidation_started_at"] == "2026-12-06T00:03:02+00:00"
        assert revalidated["revalidated_at"] == "2026-12-06T00:03:05+00:00"
        assert revalidated["completed_at"] == legacy["completed_at"]
        assert revalidated["elapsed_seconds"] == 3
        assert all(revalidated[key] is None for key in ("stage", "dispatched_at", "finished_at", "checkpoint_at"))
        commit("2026-12-06T00:03:06Z", [{**replayed, "finished_at": None}], [])
        assert load_task()["completed_at"] is None


@pytest.mark.parametrize("requested, chosen", [(None, 2), (1, 1), (3, 3)])
def test_preview_starts_batch_with_valid_book_limit(staged_app, monkeypatch, requested, chosen):
    app = staged_app
    policy = {"cpu_cores": 8, "memory_gib": 32, "recommended": 2, "max": 3}
    monkeypatch.setattr(app, "concurrency_policy", policy)
    args = []

    def command(action, *options):
        assert action == "start"
        args.extend(options)
        return {"status": "fixture-no-worker"}

    monkeypatch.setattr(app, "command", command)
    data = b"%PDF-jobs"
    file = app.import_file("Parallel.pdf", io.BytesIO(data), len(data))["file"]
    for invalid in (0, 4, True, 2.5, "2"):
        with pytest.raises(server.APIError, match="并发数必须在 1 到 3 本之间"):
            app.start({"ids": [file["id"]], "book_jobs": invalid})
    assert not args and len(app.state()["pending"]) == 1

    result = app.start({"ids": [file["id"]], "book_jobs": requested})
    assert result["concurrency_policy"] == policy
    assert result["batches"][0]["concurrency"] == {
        "requested_limit": chosen, "file_limit": 1, "active": 0, "queued": 0,
    }
    if chosen > 1:
        assert args[args.index("--mineru-book-jobs") + 1] == str(chosen)
    else:
        assert "--mineru-book-jobs" not in args
    reopened = server.Preview(app.state_dir, app.output_root)
    assert reopened.data["batches"][0]["book_jobs"] == chosen


def test_waiting_batches_survive_restart_and_dispatch_in_order_without_an_http_client(staged_app, monkeypatch):
    app = staged_app
    registrations = {}
    dispatched = []
    launched = {}

    def fake_launch(preview, batch):
        name = batch["files"][0]["name"]
        assert not any(record["active"] for record in registrations.values())
        registrations[batch["run_id"]] = {
            "run_id": batch["run_id"], "run_root": str(preview.root(batch)), "active": True,
            "status": "running", "route": "mineru", "task_type": "pdf-collection",
        }
        dispatched.append(name)
        launched[name].set()

    monkeypatch.setattr(server.Preview, "launch", fake_launch)
    monkeypatch.setattr(server.Preview, "registration", lambda _, batch: registrations.get(batch["run_id"], {}))
    monkeypatch.setattr(server.Preview, "command", lambda _, action, run_id: registrations[run_id])
    files = {}
    for name in ("active.pdf", "next.pdf", "later.pdf", "withdraw.pdf", "unselected.pdf"):
        data = f"%PDF-{name}".encode()
        files[name] = app.import_file(name, io.BytesIO(data), len(data))["file"]["id"]
        launched[name] = Event()

    def request(port, endpoint, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = Request(f"http://127.0.0.1:{port}{server.API}{endpoint}", data=data,
                      headers={"Content-Type": "application/json"})
        with urlopen(req, timeout=10) as response:
            return json.load(response)

    with running(server.Server(0, app)) as port:
        current, = request(port, "start", {"ids": [files["active.pdf"]]})["batches"]
        _, queued = request(port, "start", {"ids": [files["next.pdf"]]})["batches"]
        assert queued["status"] == "queued" and queued["phase"] == "waiting-for-dispatch"
        assert queued["run_id"] is None and queued["can_cancel"] and not queued["can_resume"]
        assert [task["status"] for task in queued["tasks"]] == ["queued"]
        repeated = request(port, "start", {"ids": [files["next.pdf"]]})
        assert [batch["id"] for batch in repeated["batches"]] == [current["id"], queued["id"]]
        _, _, later = request(port, "start", {"ids": [files["later.pdf"]]})["batches"]
        _, _, _, withdrawn = request(port, "start", {"ids": [files["withdraw.pdf"]]})["batches"]
        state = request(port, "cancel", {"id": withdrawn["id"], "queued_only": True})
        assert [file["name"] for file in state["pending"]] == ["unselected.pdf", "withdraw.pdf"]
        assert [batch["id"] for batch in state["batches"]] == [current["id"], queued["id"], later["id"]]
        assert dispatched == ["active.pdf"]

    reopened = server.Preview(app.state_dir, app.output_root)
    with running(server.Server(0, reopened)) as port:
        assert [batch["status"] for batch in request(port, "state")["batches"]] == ["running", "queued", "queued"]
        with reopened.lock:
            registrations[current["run_id"]].update(status="completed", active=False)
        assert launched["next.pdf"].wait(5)
        assert dispatched == ["active.pdf", "next.pdf"]
        next_batch = request(port, "state")["batches"][1]
        assert next_batch["id"] == queued["id"] and next_batch["status"] == "running"
        with pytest.raises(HTTPError) as error:
            request(port, "cancel", {"id": queued["id"], "queued_only": True})
        assert error.value.code == 409
        assert json.load(error.value)["error"]["code"] == "already_dispatched"
        with reopened.lock:
            registrations[next_batch["run_id"]].update(status="failed", active=False)
        assert launched["later.pdf"].wait(5)
        assert dispatched == ["active.pdf", "next.pdf", "later.pdf"]


@pytest.mark.parametrize("cores, memory, recommended, limit", [
    (8, 24, 2, 2), (12, 40, 3, 4), (8, 16, 1, 1), (32, None, 1, 1), (None, 64, 1, 1),
])
def test_concurrency_recommendation_accounts_for_cpu_and_memory(monkeypatch, cores, memory, recommended, limit):
    monkeypatch.setattr(server.sys, "platform", "darwin")
    monkeypatch.setattr(server.os, "process_cpu_count", lambda: cores, raising=False)
    monkeypatch.setattr(server.os, "cpu_count", lambda: cores)

    def sysctl(*args, **kwargs):
        if memory is None:
            raise OSError("unavailable")
        return subprocess.CompletedProcess(args, 0, str(memory * 1024**3).encode())

    monkeypatch.setattr(server.subprocess, "run", sysctl)
    assert server.concurrency_policy() == {
        "cpu_cores": cores, "memory_gib": memory, "recommended": recommended, "max": limit,
    }


def test_upload_removal_and_duplicate_keep_only_registered_copies(staged_app, tmp_path):
    app = staged_app
    original = tmp_path / "original.pdf"
    data = b"%PDF-example"
    original.write_bytes(data)
    with original.open("rb") as stream:
        item = app.import_file(original.name, stream, len(data))
    assert item["duplicate"] is False
    imported = item["file"]["imported_at"]
    assert datetime.fromisoformat(imported).tzinfo is not None
    assert app.import_file("duplicate.pdf", io.BytesIO(data), len(data)) == {"duplicate": True, "file": item["file"]}
    assert server.Preview(app.state_dir, app.output_root).state()["pending"][0]["imported_at"] == imported
    with pytest.raises(server.APIError, match="上传中断"):
        app.import_file("short.pdf", io.BytesIO(data), len(data) + 1)
    with pytest.raises(server.APIError, match="invalid PDF"):
        app.import_file("invalid.pdf", io.BytesIO(b"bad"), 3)

    source = app.source(app.data["pending"][0])
    assert list(app.sources.iterdir()) == [source.parent]
    assert source.read_bytes() == data
    result = app.remove({"ids": [item["file"]["id"]]})
    assert result["pending"] == [] and result["cleanup_deferred"] == 0
    assert list(app.sources.iterdir()) == []
    assert original.read_bytes() == data


def test_legacy_import_time_uses_registered_copy_identity():
    file = {"id": "older", "name": "old.pdf", "size": 1, "pages": 1, "sha256": "digest",
            "identity": [1, 2, 1, 1_700_000_000_123_456_789, 1_700_000_005_000_000_000]}
    assert server.public_file(file)["imported_at"] == "2023-11-14T22:13:25+00:00"
    assert server.public_file({**file, "identity": file["identity"][:4]})["imported_at"] == "2023-11-14T22:13:20.123456+00:00"
    assert server.public_file({**file, "identity": None})["imported_at"] is None


def test_restart_rechecks_remounted_copies_before_updating_device(staged_app):
    app = staged_app
    for name in ("pending", "submitted", "wrong-hash", "replaced"):
        data = b"%PDF-" + name.encode()
        app.import_file(name + ".pdf", io.BytesIO(data), len(data))
    pending, submitted, wrong_hash, replaced = app.data["pending"]
    for file in app.inputs():
        file["identity"][0] += 1
    wrong_hash["sha256"] = "0" * 64
    replaced["identity"][1] += 1
    app.save(pending=[pending], batches=[{"files": [submitted, wrong_hash, replaced]}])

    restarted = server.Preview(app.state_dir, app.output_root)
    assert [restarted.source_intact(file) for file in restarted.inputs()] == [True, True, False, False]
    restarted.save()
    reloaded = server.Preview(app.state_dir, app.output_root)
    assert reloaded.inputs() == restarted.inputs()
    reloaded.source(submitted).write_bytes(b"%PDF-different")
    assert not reloaded.source_intact(reloaded.inputs()[1])


@pytest.mark.parametrize("remounted", [False, True])
def test_removal_defers_disk_failure_and_reclaims_after_restart(staged_app, monkeypatch, remounted):
    app = staged_app
    data = b"%PDF-remove"
    app.import_file("read-only.pdf", io.BytesIO(data), len(data))
    file, = app.data["pending"]
    source = app.source(file)
    unlink = Path.unlink

    def deny(path, *args, **kwargs):
        if path == source:
            raise PermissionError("cleanup denied")
        return unlink(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", deny)
        result = app.remove({"ids": [file["id"]]})
    assert result["pending"] == [] and result["cleanup_deferred"] == 1
    assert source.read_bytes() == data

    if remounted:
        app.data["source_cleanup"][0]["identity"][0] += 1
        app.save()
    restarted = server.Preview(app.state_dir, app.output_root)
    restarted.reclaim_startup_drafts()
    restarted.reclaim_startup_drafts()
    assert not source.parent.exists()
    assert restarted.data["source_cleanup"] == []


def test_abrupt_import_exit_after_rename_is_recovered_from_disk(tmp_path):
    state = tmp_path / "state"
    output = tmp_path / "output"
    process = subprocess.run([sys.executable, "-c", """
import fcntl, io, os, sys
from pathlib import Path
from preview import server

app = server.Preview(Path(sys.argv[1]), Path(sys.argv[2]))
with (app.state_dir / 'service.lock').open('a') as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    save = app.save
    def interrupted_save(**updates):
        if 'pending' in updates:
            os._exit(37)
        save(**updates)
    app.save = interrupted_save
    server.source_facts = lambda path: ('fixture', 1, ())
    app.import_file('staged.pdf', io.BytesIO(b'%PDF-draft'), 10)
""", str(state), str(output)], check=False, cwd=server.ROOT, timeout=15)
    assert process.returncode == 37
    app = server.Preview(state, output)
    entry, = app.data["source_cleanup"]
    assert app.source(entry).read_bytes() == b"%PDF-draft"
    assert len(list(app.sources.glob(".upload-*"))) == 1
    app.reclaim_startup_drafts()
    assert list(app.sources.iterdir()) == [] and app.data["pending"] == []
    assert app.data["source_cleanup"] == []


def test_second_service_does_not_touch_active_upload(staged_app):
    app = staged_app
    upload = app.sources / ".upload-deadbeef"
    upload.mkdir()
    (upload / "source.pdf").write_bytes(b"upload in progress")
    with (app.state_dir / "service.lock").open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        process = subprocess.run([sys.executable, str(server.HERE / "server.py"), "--port", "0",
                                  "--state-dir", str(app.state_dir), "--output-root", str(app.output_root)],
                                 capture_output=True, text=True, timeout=10, check=False)
    assert process.returncode == 1 and "已有一个预览服务" in process.stderr
    assert (upload / "source.pdf").read_bytes() == b"upload in progress"


def test_startup_reclaims_only_owned_drafts_and_keeps_revalidation_inputs(staged_app, tmp_path):
    app = staged_app
    for title in ("待提交", "已取消", "已通过", "异常"):
        data = b"%PDF-" + title.encode()
        app.import_file(title + ".pdf", io.BytesIO(data), len(data))
    pending, *submitted = app.data["pending"]
    app.save(pending=[pending], batches=[{"files": [file]} for file in submitted], source_cleanup=[pending, *submitted])
    outside = tmp_path / "external.pdf"
    outside.write_bytes(b"external")
    incomplete_upload = app.sources / ".upload-aaaabbbb"
    incomplete_upload.mkdir()
    (incomplete_upload / "source.pdf").write_bytes(b"incomplete")
    unknown_upload = app.sources / ".upload-aaaacccc"
    unknown_upload.mkdir()
    (unknown_upload / "source.pdf").symlink_to(outside)
    write_draft = app.state_dir / ".write-aaaabbbb"
    write_draft.write_text("incomplete JSON")
    partial = app.manager_state / (".partial-collection-" + "1" * 24 + "-" + "2" * 32)
    partial.mkdir(parents=True)
    (partial / "source-list.txt").touch()
    real_task = app.manager_state / ("collection-" + "1" * 24)
    real_task.mkdir()
    (real_task / "progress-current.json").touch()
    unrelated = app.sources / ("c" * 32)
    unrelated.mkdir()
    (unrelated / "untracked.pdf").touch()

    app.reclaim_startup_drafts()
    assert not any(path.exists() for path in (incomplete_upload, write_draft, partial))
    assert (unknown_upload / "source.pdf").is_symlink() and outside.read_bytes() == b"external"
    assert (real_task / "progress-current.json").is_file() and (unrelated / "untracked.pdf").is_file()
    assert all(app.source_intact(file) for file in (pending, *submitted))


def test_recovery_preserves_a_replaced_removed_source(staged_app):
    app = staged_app
    data = b"%PDF-before"
    app.import_file("replaced.pdf", io.BytesIO(data), len(data))
    file, = app.data["pending"]
    source = app.source(file)
    source.write_bytes(b"replacement")
    result = app.remove({"ids": [file["id"]]})
    app.reclaim_startup_drafts()
    assert result["cleanup_deferred"] == 1
    assert source.read_bytes() == b"replacement"


def test_clear_completed_persists_only_verified_history_and_preserves_outputs(staged_app, monkeypatch):
    app = staged_app
    for name in ("pending", "passed", "unverified"):
        data = b"%PDF-" + name.encode()
        app.import_file(name + ".pdf", io.BytesIO(data), len(data))
    pending, passed, unverified = app.data["pending"]
    batch = {"id": "batch", "run_id": "run-1", "output": str(app.output_root), "files": [passed, unverified]}
    root = app.root(batch)
    package = root / "book"
    index, archive, report = (package / name for name in (server.INDEX, "evidence/raw.zip", server.REPORT))
    index.parent.mkdir(parents=True)
    index.write_text("# Reader\n")
    archive.parent.mkdir()
    archive.write_bytes(b"retained raw evidence")
    archive_digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    source, digest = str(app.source(passed)), passed["sha256"]
    started, finished = "2026-12-06T00:00:00Z", "2026-12-06T00:01:00Z"
    checkpoint = {"batch_id": batch["id"], "updated_at": finished}
    accepted = {"route": "mineru", "status": "passed", "source_path": source, "source_sha256": digest,
                "run_root": str(package), "started_at": started, "finished_at": finished, "accepted": True,
                "full_pdf_coverage": True, "total_pages": 1, "selected_page_count": 1,
                "validation_report": str(report), "index_sha256": hashlib.sha256(index.read_bytes()).hexdigest()}
    for path, data in {
        root / "manifest.json": {**checkpoint, "mode": "lan-pdf-route-aware-batch",
                                 "run_roots": {source: {"path": str(package), "source_sha256": digest}}},
        root / "progress-current.json": checkpoint,
        root / "results.json": {**checkpoint, "items": [accepted, {
            **accepted, "source_path": str(app.source(unverified)), "source_sha256": unverified["sha256"],
        }]},
        report: {"validator": "mineru-pdf-package-validator", "status": "passed", "source_sha256": digest,
                 "physical_page_count": 1, "selected_pages": [1], "checks": {"middle_json_physical_sequence": True},
                 "failures": [], "reader_markdown": str(index), "archive_sha256": archive_digest},
        package / "evidence/publication.json": {
            "status": "published", "pages": "all", "images": [], "image_count": 0, "markdown": str(index),
            "source_pdf": source, "source_pdf_sha256": digest, "archive": str(archive), "archive_sha256": archive_digest,
        },
    }.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))
    app.save(batches=[batch], pending=[pending])
    original_files = {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}
    status = "running"

    def observe_batch(self, registered_batch):
        assert registered_batch == batch
        return {"status": status, "started_at": started}, {"resume_command": ["resume"]}

    monkeypatch.setattr(server.Preview, "batch_snapshot", observe_batch)

    def clear(port):
        request = Request(f"http://127.0.0.1:{port}{server.API}clear-completed", data=b"{}",
                          headers={"Content-Type": "application/json"})
        with urlopen(request, timeout=5) as response:
            return json.load(response)

    def visible(snapshot):
        return {task["name"]: task["status"] for task in snapshot["batches"][0]["tasks"] if not task["history_cleared"]}

    before = {"passed.pdf": "passed", "unverified.pdf": "needs-review"}
    with running(server.Server(0, app)) as port:
        for status in ("running", "paused"):
            snapshot = clear(port)
            assert snapshot["cleared_count"] == 0
            assert visible(snapshot) == before
        status = "needs-review"
        snapshot = clear(port)
        assert snapshot["cleared_count"] == 1
        assert visible(snapshot) == {"unverified.pdf": "needs-review"}
        assert snapshot["pending"] == [server.public_file(pending)]
        assert clear(port)["cleared_count"] == 0
        with urlopen(f"http://127.0.0.1:{port}{server.API}task/{passed['id']}/markdown", timeout=5) as response:
            assert response.read() == b"# Reader\n"

    restarted = server.Preview(app.state_dir, app.output_root)
    assert visible(restarted.state()) == {"unverified.pdf": "needs-review"}
    assert restarted.data["batches"] == [batch]
    assert restarted.data["cleared_history"] == [passed["id"]]
    assert all(restarted.source_intact(file) for file in (pending, passed, unverified))
    assert {path: path.read_bytes() for path in root.rglob("*") if path.is_file()} == original_files
    report.unlink()
    assert visible(restarted.state()) == {"passed.pdf": "needs-review", "unverified.pdf": "needs-review"}


@pytest.fixture
def submitted_books(staged_app, monkeypatch, tmp_path, request):
    app = staged_app
    original = tmp_path / "Original.pdf"
    original.write_bytes(b"%PDF-first")
    app.import_file(original.name, io.BytesIO(original.read_bytes()), original.stat().st_size)
    app.import_file("Second.pdf", io.BytesIO(b"%PDF-second"), len(b"%PDF-second"))
    for number in range(2, getattr(request, "param", 2)):
        payload = f"%PDF-sample-{number}".encode()
        app.import_file(f"Sample-{number}.pdf", io.BytesIO(payload), len(payload))
    books = app.data["pending"]
    monkeypatch.setattr(app, "launch", lambda batch: None)
    app.start({"ids": [file["id"] for file in books]})
    batch, = app.data["batches"]
    root = app.root(batch)
    manager = app.manager_state / batch["run_id"]
    manager.mkdir(parents=True)
    source_list = "".join(f"{app.source(file)}\n" for file in books)
    app.source_list(batch).write_text(source_list)
    frozen = manager / "source-list.txt"
    frozen.write_text(source_list)
    started, finished = "2026-12-07T01:00:00Z", "2026-12-07T01:01:00Z"
    snapshot = {"run_id": batch["run_id"], "task_type": "pdf-collection", "route": "mineru", "status": "needs-review",
                "active": False, "started_at": started, "run_root": str(root), "output_root": batch["output"],
                "resume_command": ["resume"], "pages": "all", "source": str(app.source_list(batch)),
                "source_list_snapshot": str(frozen)}
    (manager / "progress-current.json").write_text(json.dumps(snapshot))
    monkeypatch.setattr(server.Preview, "command", lambda self, action, value: snapshot if action == "status" else pytest.fail(action))
    binding, rows, artifacts = {}, [], []
    for number, file in enumerate(books, start=1):
        source = str(app.source(file))
        entry = server.SourceEntry(source, file["name"], source_sha256=file["sha256"])
        package = server.run_root_for_entry(root, entry)
        attempt = f"{number:032x}"
        stage = root / (conversion_stage_prefix(attempt) + "abcdef01")
        stage.mkdir(parents=True)
        (stage / "raw.zip").write_bytes(b"partial parser output")
        binding[source] = {"path": str(package), "source_sha256": file["sha256"]}
        report = package / server.REPORT
        for rel, data in {server.INDEX: b"# Reader", "reader/images/one.png": b"image",
                          "evidence/raw.zip": b"raw_zip", server.REPORT: json.dumps({
                              "validator": "mineru-pdf-package-validator", "status": "needs-review",
                              "source_sha256": file["sha256"],
                          }).encode()}.items():
            path = package / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        rows.append({"source_path": source, "source_sha256": file["sha256"], "route": "mineru", "attempt": attempt,
                     "run_root": str(package), "status": "needs-review", "validation_report": str(report),
                     "started_at": started, "finished_at": finished})
        artifacts.append((package, stage))
    checkpoint = {"batch_id": root.name, "updated_at": finished}
    manifest = {**checkpoint, "mode": "lan-pdf-route-aware-batch", "package_layout": server.FLAT_LAYOUT,
                "paths": {"batch_root": str(root)}, "config": {"pages": "all"}, "run_roots": binding}
    (root / "manifest.json").write_text(json.dumps(manifest))
    (root / "results.json").write_text(json.dumps({**checkpoint, "items": rows}))
    (root / "progress-current.json").write_text(json.dumps(checkpoint))
    for package, _ in artifacts:
        log = server._child_log_root(package)
        log.mkdir(parents=True)
        (log / "convert.log").write_bytes(b"book-owned log")
    return app, batch, books, artifacts, original, snapshot


@pytest.mark.parametrize("expected_tier", [None, "basic"])
def test_retry_book_registers_one_new_run_and_preserves_prior_evidence(submitted_books, monkeypatch, expected_tier):
    app, original_batch, books, artifacts, original, snapshot = submitted_books
    first, second = books
    if expected_tier == "basic":
        path = artifacts[0][0] / server.REPORT
        report = json.loads(path.read_bytes())
        report["failures"] = [{"code": "suspicious-empty-page", "page": 1}]
        path.write_text(json.dumps(report))
    launched = []
    monkeypatch.setattr(app, "launch", launched.append)
    files = [original, app.source(first), app.source(second)]
    files += [path for package, _ in artifacts for path in (package / server.REPORT, package / "evidence/raw.zip")]
    prior = {path: path.read_bytes() for path in files}
    assert app.state()["batches"][0]["tasks"][0]["can_retry"]

    with running(server.Server(0, app)) as port:
        endpoint = f"http://127.0.0.1:{port}{server.API}retry-book"

        def retry():
            request = Request(endpoint, json.dumps({"id": first["id"]}).encode(),
                              headers={"Content-Type": "application/json"})
            with urlopen(request, timeout=10) as response:
                return json.load(response)

        snapshot.update(status="running", active=True)
        with pytest.raises(HTTPError) as blocked:
            retry()
        assert blocked.value.code == 409
        assert launched == []
        snapshot.update(status="needs-review", active=False)

        result = retry()
        assert retry() == result

    assert len(launched) == 1
    new = launched[0]
    assert new["run_id"] != original_batch["run_id"]
    assert new["output"] != original_batch["output"]
    assert new["book_jobs"] == 1
    assert new.get("mineru_tier") == expected_tier
    retried, = new["files"]
    assert retried["id"] != first["id"]
    assert retried["sha256"] == first["sha256"]
    assert retried["imported_at"] == server.public_file(first)["imported_at"]
    assert app.source(retried).read_bytes() == prior[original]
    assert result["pending"] == []
    prior_tasks = result["batches"][0]["tasks"]
    assert prior_tasks[0]["superseded_by"] == retried["id"]
    assert prior_tasks[0]["report"] is True
    assert prior_tasks[0]["can_retry"] is False
    assert prior_tasks[1]["superseded_by"] is None
    assert all(path.read_bytes() == content for path, content in prior.items())

    # A retry registered by the older server has a new copy but the same original import time.
    del retried["imported_at"]
    assert app.state()["batches"][-1]["tasks"][0]["imported_at"] == server.public_file(first)["imported_at"]


@pytest.mark.parametrize("deleted_sibling", [False, True])
def test_retry_stopped_book_without_a_package_keeps_sibling_out_of_queue(submitted_books, monkeypatch, deleted_sibling):
    app, original_batch, (book, sibling), artifacts, _, snapshot = submitted_books
    package, _ = artifacts[0]
    package.rename(package.with_name("unpublished-package"))
    snapshot.update(status="paused")
    launched = []
    monkeypatch.setattr(app, "launch", launched.append)
    body = {"id": book["id"]}

    if deleted_sibling:
        app.save(book_deletions={sibling["id"]: None})
    batch, = app.state()["batches"]
    assert batch["can_resume"] == (not deleted_sibling)
    assert batch["tasks"][0]["package_path"] is None
    assert batch["tasks"][0]["can_retry"] is True
    retry = app.retry_book(body)
    assert retry["batches"][0]["tasks"][1:] == batch["tasks"][1:]
    assert app.retry_book(body) == retry
    new, = launched
    assert new["retry_of"] == book["id"]
    assert new["run_id"] != original_batch["run_id"]
    retried, = new["files"]
    assert retried["sha256"] == book["sha256"]
    assert app.source(retried).read_bytes() == app.source(book).read_bytes()


def test_multi_book_resume_requires_whole_confirmed_list(submitted_books, monkeypatch):
    app, owner, books, _, _, snapshot = submitted_books
    ids = [book["id"] for book in books]
    calls = []

    def command(action, run_id):
        if action == "status":
            return snapshot
        calls.append((action, run_id))
        return {}

    monkeypatch.setattr(app, "command", command)
    for extra in ({}, {"confirmed_ids": ids[:1]}, {"confirmed_ids": [ids[0], ids[0]]}):
        with pytest.raises(server.APIError, match="核对书单"):
            app.control("resume", {"id": owner["id"], **extra})
    assert not calls
    app.control("resume", {"id": owner["id"], "confirmed_ids": ids})
    assert calls == [("resume", owner["run_id"])]


def test_mineru_attempt_summary_distinguishes_rechecks_and_failed_conversions(submitted_books):
    app, owner, books, _, _, snapshot = submitted_books
    journal = app.root(owner) / ".collection-attempts/timing.jsonl"
    journal.parent.mkdir(exist_ok=True)
    events = []
    for index, book in enumerate(books):
        for attempt in range(3):
            converted = index == 1 or attempt == 0
            events.append(json.dumps({
                "source_path": str(app.source(book)), "timestamp": "2026-12-07T00:40:00Z",
                "phase": "book-finished", "attempt": f"{index * 3 + attempt:032x}",
                "details": {"started_at": "2026-12-07T00:39:00Z", "status": "failed" if index else "needs-review",
                            "execution": "converted" if converted else "revalidated-existing"},
            }))
    journal.write_text("\n".join([*events, events[-1], ""]))
    snapshot["resumed_at"] = snapshot["started_at"]
    first, second = app.state()["batches"][0]["tasks"]
    assert first["attempt_counts"] == {"converted": 1, "revalidated": 2, "failed": 0}
    assert second["attempt_counts"] == {"converted": 3, "revalidated": 0, "failed": 3}
    assert first["dispatched_at"] is second["dispatched_at"] is None


def test_pdf_recovery_skips_no_scope_and_respects_prior_queue(submitted_books, monkeypatch):
    app, owner, books, artifacts, _, snapshot = submitted_books
    app.concurrency_policy.update(max=2, recommended=2)
    results = app.root(owner) / "results.json"
    data = json.loads(results.read_bytes())
    data["items"][0].update(status="failed", error="MinerU exited with code 1\nMissing materialized HTML image: fig3.png")
    results.write_text(json.dumps(data))
    artifacts[0][0].rename(artifacts[0][0].with_name("unpublished"))
    set_page_repair_report(books[1], artifacts[1][0])
    snapshot.update(status="running", active=True)
    launched = []
    monkeypatch.setattr(app, "launch", launched.append)
    other = app.import_file("next.pdf", io.BytesIO(b"%PDF-next"), 9)["file"]
    app.start({"ids": [other["id"]]})
    request = {"ids": [book["id"] for book in books], "request_id": "a" * 32, "book_jobs": 2}
    state = app.recover_books(request)
    assert app.recover_books(request) == state
    no_scope, repairable = state["batches"][0]["tasks"]
    assert no_scope["page_recovery_block_reason"] and "recovery" not in no_scope
    assert repairable["recovery"]["phase"] == "waiting"
    with pytest.raises(server.APIError, match="未找到可核验的原转换包"):
        app.recover_books({**request, "ids": [books[0]["id"]], "request_id": "b" * 32})
    with pytest.raises(server.APIError, match="撤回"):
        app.delete_book({"id": books[1]["id"]})
    app.dispatch_next_batch()
    assert not launched
    snapshot.update(status="needs-review", active=False)
    app.dispatch_next_batch()
    assert launched[0]["files"][0]["id"] == other["id"]
    assert len(launched) == 1 and not app.retries()
    assert list(app.pending_recoveries()) == [books[1]["id"]]


def set_page_repair_report(book, base):
    path = base / server.REPORT
    report = json.loads(path.read_bytes())
    report.update(archive_sha256=hashlib.sha256((base / "evidence/raw.zip").read_bytes()).hexdigest(),
                  physical_page_count=book["pages"], selected_pages=list(range(1, book["pages"] + 1)),
                  failures=[{"code": "suspicious-empty-page", "page": book["pages"]}],
                  checks={"middle_json_physical_sequence": True, "source_sha256_still_matches": True,
                          "empty_middle_pages_checked_against_source": False})
    path.write_text(json.dumps(report))
    return report


@pytest.mark.parametrize(("condition", "reason"), [
    ("source", "在原路径恢复登记的文件"),
    ("report", "缺少可核验的独立验收报告"),
    ("scope", "没有可单独核查的物理页范围"),
])
def test_pdf_recovery_identifies_blocker_without_dispatch(submitted_books, condition, reason):
    app, _, (book, _), ((package, _), _), _, _ = submitted_books
    if condition == "source":
        app.source(book).write_bytes(b"%PDF-changed")
    elif condition == "report":
        (package / server.REPORT).unlink()
    projected = app.state()["batches"][0]["tasks"][0]
    assert reason in projected["page_recovery_block_reason"] and not projected.get("recovery_action")
    with pytest.raises(server.APIError, match=reason):
        app.recover_books({"ids": [book["id"]], "request_id": "a" * 32})
    assert not app.pending_recoveries()


@pytest.mark.parametrize("fallback", [False, True])
@pytest.mark.parametrize("already_basic", [False, True])
def test_recovery_page_check_never_retries_the_whole_pdf(submitted_books, monkeypatch, fallback, already_basic):
    from adapters import repair_mineru_pages

    app, owner, (book, sibling), ((base, _), _), _, _ = submitted_books
    if already_basic:
        owner["mineru_tier"] = "basic"
    report = set_page_repair_report(book, base)
    repaired = Event()
    release = Event()

    def check(*, candidate, **kwargs):
        assert kwargs["task_id"] == book["id"] and kwargs["pages"] == [1]
        kwargs["progress"]("validating", [1], [])
        repaired.set()
        assert release.wait(5)
        result = candidate / server.REPORT
        result.parent.mkdir(parents=True)
        result.write_text(json.dumps(report))
        return report

    monkeypatch.setattr(repair_mineru_pages, "run_page_repair", check)
    launched = []
    monkeypatch.setattr(app, "launch", launched.append)
    request = {"ids": [book["id"], sibling["id"]], "request_id": "f" * 32, "retry_after_repair": fallback}
    app.recover_books(request)
    assert app.pending_recoveries()[book["id"]]["retry_after_repair"] is False
    assert sibling["id"] not in app.pending_recoveries()
    app.dispatch_next_batch()
    assert repaired.wait(5)
    assert app.pending_recoveries()[book["id"]]["phase"] == "repairing"
    other = app.import_file("next.pdf", io.BytesIO(b"%PDF-next"), 9)["file"]
    assert app.start({"ids": [other["id"]]})["batches"][-1]["phase"] == "waiting-for-dispatch"
    assert not launched
    done = Event()
    save = app.save_page_repair

    def finished(*args):
        save(*args)
        done.set()

    monkeypatch.setattr(app, "save_page_repair", finished)
    release.set()
    assert done.wait(5)
    for _ in range(3):
        app.dispatch_next_batch()
    assert len(launched) == 1 and not app.retries()
    assert launched[-1]["files"][0]["id"] == other["id"]
    assert not app.pending_recoveries() and sibling["id"] not in app.retries()
    if already_basic:
        reopened = server.Preview(app.state_dir, app.output_root)
        held = reopened.state()["batches"][0]["tasks"][0]
        assert held["recovery_hold"] and not held["can_retry"] and not held.get("recovery_action")
        assert held["page_repair"]["report"] and not held["page_repair"]["can_start"]
        with pytest.raises(server.APIError, match="人工复核"):
            reopened.recover_books({**request, "ids": [book["id"]], "request_id": "1" * 32})


@pytest.mark.parametrize("submitted_books", [21], indirect=True)
@pytest.mark.parametrize("automatic", [False, True])
def test_twenty_pdf_page_repairs_preserve_original_batch(submitted_books, monkeypatch, automatic):
    app, owner, books, artifacts, _, _ = submitted_books
    expected = {book["id"]: book["pages"] for book in books[:20]}
    for book, (base, _) in zip(books[:20], artifacts):
        set_page_repair_report(book, base)
    # A missing package or page finding must never become the 21st repair or a full conversion.
    all_ids = [book["id"] for book in books]
    repair_order = []

    def finish(task, base):
        assert base is not None and task["page_repair"]["pages"] == [expected[task["id"]]]
        repair_order.append(task["id"])
        app.save_page_repair(task["id"], {"id": task["id"], "status": "needs-review"})

    monkeypatch.setattr(app, "launch_page_repair", finish)
    monkeypatch.setattr(app, "launch", lambda batch: pytest.fail("queued a whole PDF conversion"))
    if automatic:
        owner["auto_recover"] = True
        app.dispatch_next_batch()
    else:
        app.recover_books({"ids": all_ids, "request_id": "a" * 32})
    assert set(app.pending_recoveries()) == expected.keys()
    for _ in range(20):
        app.dispatch_next_batch()
    assert repair_order == all_ids[:20]
    assert not app.pending_recoveries() and not app.retries()
    current, = app.data["batches"]
    assert current["run_id"] == owner["run_id"]
    assert all(app.source_intact(book) for book in books)


def test_existing_queued_pdf_retries_are_blocked_without_starting_conversion(submitted_books, monkeypatch):
    app, _, books, _, _, _ = submitted_books
    app.save(recoveries={book["id"]: {"request_id": "a" * 32, "order": 1, "book_jobs": 1,
                                     "action": action, "phase": phase, "retry_after_repair": True,
                                     "tier": "basic", "pages": pages}
                         for book, (action, phase, pages) in zip(books, [("retry", "waiting", None), ("repair", "retry", [1])])})
    monkeypatch.setattr(app, "stage_retry", lambda book: pytest.fail("staged a whole PDF conversion"))
    app.dispatch_next_batch()
    assert not app.pending_recoveries() and not app.retries()
    assert all(task["recovery"]["phase"] == "blocked" for task in app.state()["batches"][0]["tasks"])


def test_auto_recovery_skips_deterministic_and_unknown_ebook_failures(staged_app, monkeypatch):
    app = staged_app

    def inspect(path, name):
        return {"sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "identity": server.file_identity(path),
                "pages": 1, "format": "epub", "unit_label": "章"}

    monkeypatch.setattr(server.ebook_converter, "inspect_ebook", inspect)
    launched = []
    monkeypatch.setattr(app, "launch", launched.append)
    files = [app.import_file(name, io.BytesIO(name.encode()), len(name))["file"]
             for name in ("legacy.epub", "broken.epub", "unknown.epub", "timeout.epub")]
    legacy, broken, unknown, timeout = [file["id"] for file in files]
    app.start({"ids": [legacy, broken, unknown, timeout], "auto_recover": True})
    batch, = launched
    failures = {
        legacy: {"status": "needs-review", "reason": "正文包含无法解析的图片引用（cover.jpeg）"},
        broken: {"status": "needs-review", "reason": "EPUB 源文件缺少清单声明的图片（cover.jpeg）",
                 "ebook_conversion_revision": server.EPUB_CONVERSION_REVISION},
        unknown: {"status": "failed", "reason": "unknown failure"},
        timeout: {"status": "failed", "transient_failure": True, "reason": "temporary unavailable"},
    }
    app.write_ebook_state(batch, failures)
    tasks = {task["id"]: task for task in app.state()["batches"][0]["tasks"]}
    assert tasks[broken]["recovery_hold"] and not tasks[broken]["can_retry"]
    assert tasks[legacy]["can_retry"] and tasks[legacy]["recovery_action"] == "retry"
    for action in (app.retry_book, lambda body: app.control("resume", {"id": batch["id"]})):
        with pytest.raises(server.APIError, match="核验 EPUB|人工复核"):
            action({"id": broken})
    app.dispatch_next_batch()
    assert list(app.pending_recoveries()) == [timeout]
    app.dispatch_next_batch()
    retry = launched[-1]
    assert len(launched) == 2 and retry["files"][0]["retry_of"] == timeout
    successor = retry["files"][0]["id"]
    app.write_ebook_state(retry, {successor: failures[timeout]})
    for _ in range(3):
        app.dispatch_next_batch()
    assert not app.pending_recoveries() and len(launched) == 2
    assert app.state()["batches"][-1]["tasks"][0]["conversion_attempt_count"] == 2


def test_recovery_receipt_changes_and_delayed_duplicates_survive_restart(submitted_books, monkeypatch):
    app, _, (book, _), ((base, _), _), _, _ = submitted_books
    task_id = book["id"]
    path = base / server.REPORT
    report = json.loads(path.read_bytes())
    archive_hash = hashlib.sha256((base / "evidence/raw.zip").read_bytes()).hexdigest()
    report.update(archive_sha256=archive_hash, physical_page_count=1, selected_pages=[1],
                  failures=[{"code": "suspicious-empty-page", "page": 1}],
                  checks={"middle_json_physical_sequence": True, "source_sha256_still_matches": True,
                          "empty_middle_pages_checked_against_source": False})
    path.write_text(json.dumps(report))
    review_path = app.state_dir / "page-reviews" / f"{task_id}.json"
    review_path.parent.mkdir()
    receipt = {"method": "visual-inspection", "source_sha256": book["sha256"], "archive_sha256": archive_hash,
               "index_sha256": hashlib.sha256((base / server.INDEX).read_bytes()).hexdigest(), "pages": {
                   "1": {"action": "omit-noncontent", "note": "Reviewed mark.", "png_sha256": "1" * 64}}}
    first = {"ids": [task_id], "request_id": "a" * 32}
    second = {"ids": [task_id], "request_id": "b" * 32}
    app.recover_books(first)
    review_path.write_text(json.dumps(receipt))
    started = []
    monkeypatch.setattr(app, "launch_page_repair", lambda *args: started.append(args))
    app.dispatch_next_batch()
    assert not started and app.data["recoveries"][task_id]["phase"] == "blocked"
    assert "复核记录已更改" in app.data["recoveries"][task_id]["reason"]

    review_path.write_text("invalid")
    task = app.state()["batches"][0]["tasks"][0]
    assert not task["page_repair"]["can_start"]
    assert task["page_repair"]["review_path"] == str(review_path)
    assert "无法核验本机复核记录" in task["page_recovery_block_reason"]
    with monkeypatch.context() as patch:
        def unreadable(*_args):
            raise PermissionError

        patch.setattr(app, "page_review_bytes", unreadable)
        assert len(app.state()["batches"][0]["tasks"]) == 2
        with pytest.raises(server.APIError, match="无法核验本机复核记录"):
            app.recover_books(second)

    review_path.write_text(json.dumps(receipt))
    app.recover_books(second)
    app.dispatch_next_batch()
    assert len(started) == 1
    latest = app.data["recoveries"][task_id]
    app.save(recoveries={task_id: {**latest, "phase": "blocked"}})
    restarted = server.Preview(app.state_dir, app.output_root)
    assert restarted.recover_books(first) == restarted.state()
    assert restarted.data["recoveries"][task_id]["request_id"] == second["request_id"]
    assert not restarted.pending_recoveries()


def test_retry_history_skips_deleted_intermediate_attempt(submitted_books):
    app, original_batch, (book, _), _, _, _ = submitted_books
    middle = {**book, "id": "a" * 32}
    latest = {**book, "id": "b" * 32}
    middle_batch = {**app.new_batch([middle], 1), "retry_of": book["id"]}
    latest_batch = {**app.new_batch([latest], 1), "retry_of": middle["id"]}
    app.save(batches=[original_batch, middle_batch, latest_batch], book_deletions={middle["id"]: None})

    state = app.state()
    original_task = state["batches"][0]["tasks"][0]
    assert original_task["superseded_by"] == latest["id"]
    assert original_task["can_retry"] is False
    assert app.retry_book({"id": book["id"]}) == state

    app.save(book_deletions={middle["id"]: None, latest["id"]: None})
    original_task = app.state()["batches"][0]["tasks"][0]
    assert original_task["superseded_by"] is None
    assert original_task["can_retry"] is True


def test_http_reader_uses_latest_accepted_attempt_and_keeps_prior_report(tmp_path, monkeypatch):
    app = server.Preview(tmp_path / "state", tmp_path / "out")
    app.save(auto_reclaim_sources=False)
    payload = "# 正文\n\n核对最新版本。\n".encode()
    app.import_file("example.md", io.BytesIO(payload), len(payload))
    old, = app.data["pending"]
    old_batch = app.new_batch([old], 1)
    app.save(pending=[], batches=[old_batch])
    app._run_ebook_batch(old_batch, [old], Event())
    latest = app.stage_retry(old)
    new_batch = {**app.new_batch([latest], 1), "waiting_for_dispatch": True}
    export_dir = tmp_path / "downloads"

    def verify(port, newest_status):
        prefix = f"http://127.0.0.1:{port}{server.API}"
        old_url = prefix + f"task/{old['id']}/"
        new_url = prefix + f"task/{latest['id']}/"
        with urlopen(prefix + "state", timeout=5) as response:
            former, current = [batch["tasks"][0] for batch in json.load(response)["batches"]]
        assert former["status"] == "passed" and former["superseded_by"] == latest["id"]
        assert not former["markdown"]
        assert current["status"] == newest_status and not current["superseded_by"]
        for suffix in ("markdown", "zip", "revision/" + "a" * 64 + "/zip"):
            with pytest.raises(HTTPError) as error:
                urlopen(old_url + suffix, timeout=5)
            assert error.value.code == 404
        with urlopen(old_url + "report", timeout=5) as response:
            assert json.load(response)["status"] == "passed"
        for ids in ([old["id"]], [latest["id"]] if newest_status != "passed" else [old["id"], latest["id"]]):
            req = Request(prefix + "export", json.dumps({"ids": ids, "directory": str(export_dir)}).encode(),
                          {"Content-Type": "application/json"})
            with pytest.raises(HTTPError) as error:
                urlopen(req, timeout=5)
            assert error.value.code == 409
        if newest_status != "passed":
            for suffix in ("markdown", "zip"):
                with pytest.raises(HTTPError) as error:
                    urlopen(new_url + suffix, timeout=5)
                assert error.value.code == 404
            assert not export_dir.exists()
        else:
            with urlopen(new_url + "zip", timeout=5) as response, ZipFile(io.BytesIO(response.read())) as output:
                assert output.testzip() is None
                assert "核对最新版本" in output.read("index.md").decode()
                assert json.loads(output.read(server.REPORT))["status"] == "passed"

    assert app.result(old["id"])[2] == {}
    app.save(batches=[old_batch, new_batch])
    monkeypatch.setattr(server.Preview, "dispatch_next_batch", lambda self: None)
    for status in ("queued", "failed", "needs-review", "passed"):
        if status != "queued":
            new_batch.pop("waiting_for_dispatch", None)
            app.save(batches=[old_batch, new_batch])
            if status == "passed":
                app._run_ebook_batch(new_batch, [latest], Event())
            else:
                app.write_ebook_state(new_batch, {latest["id"]: {"status": status, "reason": "Controlled test"}})
        app = server.Preview(app.state_dir, app.output_root)
        with running(server.Server(0, app, janitor_interval=0)) as port:
            verify(port, status)
    app.save(book_deletions={old["id"]: {}})
    restarted = server.Preview(app.state_dir, app.output_root)
    former, current = [batch["tasks"][0] for batch in restarted.state()["batches"]]
    assert former["status"] == "cleanup-pending" and former["superseded_by"] == current["id"]
    assert current["status"] == "passed" and current["markdown"]


@pytest.mark.parametrize("change", ["revision", "tool", "receipt"])
def test_finished_page_review_retries_only_after_new_evidence(submitted_books, monkeypatch, change):
    from adapters import repair_mineru_pages

    app, batch, (book, sibling), ((base, _), _), _, _ = submitted_books
    report = set_page_repair_report(book, base)
    records = []
    completed = Event()
    save = app.save_page_repair
    tools = {name: [name, 1] for name in server.PDF_PAGE_EVIDENCE_TOOLS}
    monkeypatch.setattr(server, "repair_tool_facts", tools.get)

    def worker(*, candidate, repair_id, task_id, run_id, pages, progress, review_receipt, **_):
        assert (task_id, run_id, pages) == (book["id"], batch["run_id"], [1])
        assert (review_receipt is not None) == (change == "receipt" and bool(records))
        progress("validating", pages, [])
        result = {**report, "page_repair": {"id": repair_id, "task_id": task_id, "run_id": run_id,
                                           "target_pages": pages, "resolved_pages": []}}
        path = candidate / server.REPORT
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(result))
        records.append((repair_id, path, path.read_bytes()))
        return result

    def track_terminal(task_id, record):
        save(task_id, record)
        if record["status"] == "needs-review":
            completed.set()

    def request(key):
        return {"ids": [book["id"]], "request_id": key * 32}

    def task():
        return next(task for task in app.state()["batches"][0]["tasks"] if task["id"] == book["id"])

    monkeypatch.setattr(repair_mineru_pages, "run_page_repair", worker)
    monkeypatch.setattr(app, "save_page_repair", track_terminal)
    app.recover_books(request("1"))
    app.dispatch_next_batch()
    assert completed.wait(5)
    assert task()["recovery"]["phase"] == "done" and task()["status"] == "needs-review"
    assert not task()["markdown"] and not task().get("recovery_action")
    assert "PDF 物理页 1" in task()["page_recovery_block_reason"]
    with pytest.raises(server.APIError, match="不会重复排队"):
        app.recover_books(request("2"))
    assert len(records) == 1 and not app.pending_recoveries()

    if change == "revision":
        monkeypatch.setattr(server, "PDF_PAGE_REPAIR_REVISION", server.PDF_PAGE_REPAIR_REVISION + 1)
    elif change == "tool":
        tools["pdftotext"] = ["pdftotext", 2]
    else:
        review_path = Path(task()["page_repair"]["review_path"])
        review_path.parent.mkdir()
        review_path.write_text(json.dumps({
            "method": "visual-inspection", "source_sha256": book["sha256"],
            "archive_sha256": report["archive_sha256"],
            "index_sha256": hashlib.sha256((base / server.INDEX).read_bytes()).hexdigest(),
            "pages": {"1": {"action": "omit-noncontent", "note": "Reviewed mark.", "png_sha256": "1" * 64}},
        }))
    assert task()["recovery_action"] == "repair" and not task()["recovery_automatic"]
    assert "可重新核查 PDF 物理页 1" in task()["page_repair"]["reason"]
    completed.clear()
    app.recover_books(request("3"))
    app.dispatch_next_batch()
    assert completed.wait(5) and len(records) == 2
    old_id, old_report, old_bytes = records[0]
    assert task()["page_repair"]["history"] == [{"id": old_id}]
    assert app.repair_report_file(book["id"], historical_id=old_id) == old_report
    assert old_report.read_bytes() == old_bytes and records[1][0] != old_id
    assert app.repair_report_file(sibling["id"], historical_id=old_id) is None
    assert not task().get("recovery_action") and not app.retries()
    assert len(app.data["batches"]) == 1
    old_report.write_bytes(b"{}")
    assert app.repair_report_file(book["id"], historical_id=old_id) is None


def test_resumed_candidate_retains_validation_failure_report_and_scope(submitted_books, monkeypatch):
    from adapters import repair_mineru_pages

    app, batch, (book, sibling), ((base, _), _), _, _ = submitted_books
    original = set_page_repair_report(book, base)
    original_bytes = (base / server.REPORT).read_bytes()
    finished = Event()
    results = []
    original_save = server.Preview.save_page_repair

    def failure(*, candidate, repair_id, task_id, run_id, pages, progress, **_):
        assert (task_id, run_id, pages) == (book["id"], batch["run_id"], [book["pages"]])
        progress("validating", pages, [])
        report = {**original, "status": "failed", "attempt_marker": len(results),
                  "failures": [{"code": "page_repair_base", "message": "Controlled validation failure"}]}
        path = candidate / server.REPORT
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report))
        results.append((repair_id, path.read_bytes()))
        return report

    def save(self, task_id, record):
        original_save(self, task_id, record)
        if record["status"] in {"failed", "paused"}:
            finished.set()

    monkeypatch.setattr(repair_mineru_pages, "run_page_repair", failure)
    monkeypatch.setattr(server.Preview, "save_page_repair", save)
    monkeypatch.setattr(server.Preview, "launch_retries", lambda *_: pytest.fail("unexpected whole-book retry"))
    for key in ("1", "2"):
        finished.clear()
        app.recover_books({"ids": [book["id"]], "request_id": key * 32})
        app.dispatch_next_batch()
        assert finished.wait(5)
        app = server.Preview(app.state_dir, app.output_root)
        if key == "1":
            current_report = app.repair_report_file(book["id"])
            current_report.write_bytes(b"{}")
            with pytest.raises(server.APIError, match="报告缺失或摘要不符"):
                app.recover_books({"ids": [book["id"]], "request_id": "f" * 32})
            assert not app.pending_recoveries() and len(results) == 1
            current_report.write_bytes(results[0][1])
    assert len(results) == 2 and results[0][0] == results[1][0]
    task, _, assets = app.result(book["id"])
    assert task["status"] == "needs-review" and task["page_repair"]["status"] == "paused" and assets is None
    with pytest.raises(server.APIError, match="人工复核"):
        app.recover_books({"ids": [book["id"]], "request_id": "3" * 32})
    assert len(results) == 2 and not app.pending_recoveries()
    previous, = task["page_repair"]["history"]
    history_id = previous["id"]
    assert app.repair_report_file(book["id"], historical_id=history_id).read_bytes() == results[0][1]
    assert app.repair_report_file(sibling["id"], historical_id=history_id) is None
    assert app.repair_report_file(book["id"]).read_bytes() == results[1][1]
    assert (base / server.REPORT).read_bytes() == original_bytes
    # Candidate history remains addressable if the original package is later unavailable.
    base.rename(base.with_name("unavailable-base"))
    assert app.result(book["id"])[0]["page_repair"]["history"] == [previous]
    with running(server.Server(0, app, janitor_interval=0)) as port:
        url = f"http://127.0.0.1:{port}{server.API}task/{book['id']}/"
        with urlopen(url + "page-repair-report/" + history_id, timeout=5) as response:
            assert response.read() == results[0][1]
        with pytest.raises(HTTPError) as error:
            urlopen(url + "zip", timeout=5)
        assert error.value.code == 404


def test_page_repair_http_deduplicates_and_resumes_the_same_candidate(submitted_books, monkeypatch):
    from adapters import repair_mineru_pages

    app, batch, (book, sibling), ((base, _), (other, _)), _, snapshot = submitted_books
    raw, index = (base / "evidence/raw.zip").read_bytes(), (base / server.INDEX).read_bytes()
    archive_hash = hashlib.sha256(raw).hexdigest()
    pages = list(range(1, book["pages"] + 1))
    original_report = {
        "status": "needs-review", "validator": "mineru-pdf-package-validator", "source_sha256": book["sha256"],
        "archive_sha256": archive_hash, "physical_page_count": book["pages"], "selected_pages": pages,
        "checks": {"middle_json_physical_sequence": True, "source_sha256_still_matches": True,
                   "empty_middle_pages_checked_against_source": False},
        "failures": [{"code": "suspicious-empty-page", "page": pages[-1]}],
    }
    (base / server.REPORT).write_text(json.dumps(original_report))
    previous = {path: path.read_bytes() for root in (base, other) for path in root.rglob("*") if path.is_file()}
    checked = Event()
    stop_requested = Event()
    runs = []
    finished = Event()

    def worker(*, source, base, candidate, pages, source_sha256, repair_id, task_id, run_id, cancelled, progress,
               base_archive_sha256, review_receipt):
        assert review_receipt is None
        runs.append((repair_id, candidate, pages, task_id, run_id))
        progress("running", pages, pages)
        checked.set()
        if len(runs) == 1:
            assert stop_requested.wait(5) and cancelled()
            return None
        archive = candidate / "evidence/raw.zip"
        reader = candidate / server.INDEX
        validation = candidate / server.REPORT
        for path in (archive, reader, validation):
            path.parent.mkdir(parents=True, exist_ok=True)
        archive.write_bytes(raw)
        reader.write_bytes(index)
        receipt = {"status": "published", "pages": "all", "source_pdf": str(source),
                   "source_pdf_sha256": source_sha256, "archive": str(archive), "archive_sha256": archive_hash,
                   "markdown": str(reader), "images": [], "image_count": 0}
        (archive.parent / "publication.json").write_text(json.dumps(receipt))
        report = {**original_report, "status": "passed", "reader_markdown": str(reader), "failures": [], "asset_hashes": {},
                  "index_sha256": hashlib.sha256(index).hexdigest(),
                  "checks": {key: True for key in original_report["checks"]},
                  "page_repair": {"id": repair_id, "task_id": task_id, "run_id": run_id,
                                  "target_pages": pages, "resolved_pages": pages}}
        validation.write_text(json.dumps(report))
        return report

    monkeypatch.setattr(repair_mineru_pages, "run_page_repair", worker)
    save = app.save_page_repair

    def track_terminal(task_id, record):
        save(task_id, record)
        if record["status"] in {"interrupted", "passed", "failed"}:
            finished.set()

    monkeypatch.setattr(app, "save_page_repair", track_terminal)

    def repair_task(state):
        return next(task for task in state["batches"][0]["tasks"] if task["id"] == book["id"])

    with running(server.Server(0, app)) as port:
        prefix = f"http://127.0.0.1:{port}{server.API}"

        def post(action, task_id=book["id"]):
            request = Request(prefix + action, json.dumps({"id": task_id}).encode(),
                              headers={"Content-Type": "application/json"})
            with urlopen(request, timeout=5) as response:
                return json.load(response)

        assert repair_task(app.state())["page_repair"]["pages"] == [pages[-1]]
        with pytest.raises(HTTPError) as blocked:
            post("page-repair", sibling["id"])
        assert blocked.value.code == 409
        repair_id = repair_task(post("page-repair"))["page_repair"]["id"]
        assert checked.wait(5)
        assert repair_task(post("page-repair"))["page_repair"]["id"] == repair_id
        assert len(runs) == 1
        with pytest.raises(HTTPError) as blocked:
            post("retry-book")
        assert blocked.value.code == 409
        post("cancel-page-repair")
        restarted = server.Preview(app.state_dir, app.output_root)
        assert restarted.page_repair_record(book["id"])["stop_requested"] is True
        assert repair_task(restarted.state())["page_repair"]["status"] == "interrupted"
        stop_requested.set()
        assert finished.wait(5)
        assert repair_task(app.state())["page_repair"]["status"] == "interrupted"
        assert not app.page_repair_record(book["id"]).get("failures")
        finished.clear()
        snapshot["active"] = False
        assert repair_task(post("page-repair"))["page_repair"]["id"] == repair_id
        assert finished.wait(5)
        assert runs[0] == runs[1]
        assert repair_task(app.state())["status"] == "passed"
        assert repair_task(post("page-repair"))["page_repair"]["id"] == repair_id
        assert len(runs) == 2
        result = prefix + "task/" + book["id"] + "/"
        with urlopen(result + "report", timeout=5) as response:
            assert json.load(response)["status"] == "needs-review"
        with urlopen(result + "page-repair-report", timeout=5) as response:
            assert json.load(response)["status"] == "passed"
        with urlopen(result + "markdown", timeout=5) as response:
            assert response.read() == index
        assert app.export_readers([book["id"]])[0].markdown.read_bytes() == index

    assert all(path.read_bytes() == original for path, original in previous.items())
    assert repair_task(server.Preview(app.state_dir, app.output_root).state())["status"] == "passed"
    (runs[-1][1] / server.INDEX).write_text("changed")
    assert repair_task(app.state())["status"] == "needs-review"


def test_delete_book_http_removes_only_owned_files_and_survives_restart(submitted_books):
    app, batch, (book, sibling), ((package, stage), (other_package, other_stage)), original, _ = submitted_books
    root = app.root(batch)
    unknown = root / (conversion_stage_prefix("f" * 32) + "deadbeef")
    unknown.mkdir()
    retained = [original, app.source_list(batch), app.source(sibling), root / "manifest.json",
                other_package / server.INDEX, other_stage / "raw.zip", server._child_log_root(other_package) / "convert.log"]
    bytes_before = {path: path.read_bytes() for path in retained}
    with running(server.Server(0, app)) as port:
        base = f"http://127.0.0.1:{port}{server.API}"
        request = Request(base + "delete-book", data=json.dumps({"id": book["id"]}).encode(),
                          headers={"Content-Type": "application/json"})
        with urlopen(request, timeout=5) as response:
            result = json.load(response)
        assert result["cleanup_pending"] is False
        assert result["batches"][0]["resume_blocked_by_deletion"] is True
        assert result["batches"][0]["can_resume"] is False
        assert [task["id"] for task in result["batches"][0]["tasks"]] == [sibling["id"]]
        for kind in ("report", "markdown", "zip"):
            with pytest.raises(HTTPError) as error:
                urlopen(base + f"task/{book['id']}/{kind}", timeout=5)
            assert error.value.code == 404
        with urlopen(base + f"task/{sibling['id']}/report", timeout=5) as response:
            assert response.read() == (other_package / server.REPORT).read_bytes()
    assert not any(path.exists() for path in (package, stage, app.source(book).parent, server._child_log_root(package)))
    assert unknown.is_dir()
    assert {path: path.read_bytes() for path in retained} == bytes_before
    restarted = server.Preview(app.state_dir, app.output_root)
    assert restarted.delete_book({"id": book["id"]}) == result
    with pytest.raises(server.APIError) as error:
        restarted.control("resume", {"id": batch["id"]})
    assert error.value.status == 409
    with original.open("rb") as stream:
        imported = restarted.import_file(original.name, stream, original.stat().st_size)
    assert not imported["duplicate"] and imported["file"]["id"] != book["id"]


def test_delete_book_rejects_active_lock_residuals_and_linked_artifacts(submitted_books, monkeypatch):
    app, batch, (book, _), ((package, stage), _), original, snapshot = submitted_books
    request = {"id": book["id"]}
    snapshot.update(status="running", active=True)
    assert app.state()["batches"][0]["tasks"][0]["can_delete"] is False
    with pytest.raises(server.APIError, match="正在运行"):
        app.delete_book(request)
    snapshot.update(status="cancelled", active=False)
    with (app.root(batch).parent / ".pdf-collection-queue.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(server.APIError, match="写入者"):
            app.delete_book(request)
    with monkeypatch.context() as patch:
        patch.setattr(server, "_process_group_members", lambda pgid: [{"pid": 99}])
        with pytest.raises(server.APIError, match="转换进程"):
            app.delete_book(request)
    (stage / "linked.pdf").symlink_to(original)
    with pytest.raises(server.APIError, match="文件归属"):
        app.delete_book(request)
    assert package.exists() and stage.exists() and app.source_intact(book) and not app.book_deletions()


def test_partial_book_delete_is_retryable_and_refuses_replaced_targets(submitted_books, monkeypatch):
    app, _, (book, _), ((package, stage), _), _, _ = submitted_books
    request = {"id": book["id"]}
    log = server._child_log_root(package)
    remove_tree = server.remove_cleanup_tree

    def fail_log(path, identity):
        if path == log:
            raise PermissionError("fixture write denied")
        remove_tree(path, identity)

    with monkeypatch.context() as patch:
        patch.setattr(server, "remove_cleanup_tree", fail_log)
        result = app.delete_book(request)
    assert result["cleanup_pending"] is True
    task = result["batches"][0]["tasks"][0]
    assert task["status"] == "cleanup-pending" and task["can_delete"]
    assert not package.exists() and log.exists() and stage.exists() and app.source_intact(book)

    restarted = server.Preview(app.state_dir, app.output_root)
    assert restarted.state() == {key: value for key, value in result.items() if key != "cleanup_pending"}
    moved = log.with_name("retained-log")
    log.rename(moved)
    log.mkdir()
    with pytest.raises(server.APIError, match="文件归属"):
        restarted.delete_book(request)
    assert log.is_dir() and stage.exists() and restarted.source_intact(book)
    log.rmdir()
    moved.rename(log)
    assert restarted.delete_book(request)["cleanup_pending"] is False
    assert not log.exists() and not stage.exists() and not restarted.source(book).exists()


def test_reader_revision_pins_download_preview_and_evidence_to_accepted_task(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "ROOT", tmp_path)
    app = server.Preview(tmp_path / "state", tmp_path / "output")
    package = app.output_root / "package"
    task = {"id": "a" * 32, "name": "Book.pdf", "status": "passed", "report": True, "sha256": "b" * 64, "pages": 380}
    monkeypatch.setattr(app, "result", lambda _: (task, package, {}))
    baseline = b"# Original"
    index = package / server.INDEX
    index.parent.mkdir(parents=True)
    index.write_bytes(baseline)
    report = package / server.REPORT
    report.parent.mkdir()
    binding = {"run_id": "run", "id": "repair"}
    report.write_text(json.dumps({"page_repair": binding, "archive_sha256": "c" * 64,
                                  "index_sha256": hashlib.sha256(baseline).hexdigest()}))
    files = {"index.md": b"![cover](images/cover.png)", "images/cover.png": b"cover"}
    evidence = {
        "archive_root": "revision", "source_pdf": {"sha256": task["sha256"], "physical_pages": 380},
        "provenance": {"task_id": task["id"], "run_id": "run", "repair_id": "repair", "raw_zip_sha256": "c" * 64,
                       "baseline_index_sha256": hashlib.sha256(baseline).hexdigest(),
                       "report_sha256": hashlib.sha256(report.read_bytes()).hexdigest()},
        "reader_files_sha256": {key: hashlib.sha256(data).hexdigest() for key, data in files.items()},
    }
    archive = tmp_path / "runs/revision.zip"
    archive.parent.mkdir()
    registration = app.state_dir / "reader-revisions" / (task["id"] + ".json")
    registration.parent.mkdir()

    def register():
        with ZipFile(archive, "w") as bundle:
            for key, data in files.items():
                bundle.writestr("revision/reader/" + key, data)
            bundle.writestr("revision/repair-evidence.json", json.dumps(evidence))
            bundle.writestr("revision/REPORT.md", b"Scoped review")
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        registration.write_text(json.dumps({"archive": archive.name, "summary": "cover", "sha256": digest}))
        return digest

    assert server.reader_revision(app.state_dir, task, package) == (None, {})
    version = register()
    with running(server.Server(0, app)) as port:
        url = f"http://127.0.0.1:{port}{server.API}task/{task['id']}/"
        revised = url + "revision/" + version + "/"
        for suffix, content in [("markdown", files["index.md"]), ("asset/images/cover.png", b"cover"),
                                ("zip", archive.read_bytes()), ("report", b"Scoped review")]:
            with urlopen(revised + suffix, timeout=5) as response:
                assert response.read() == content
        for blocked in [revised + "asset/REPORT.md", revised.replace(version, "0" * 64) + "zip"]:
            with pytest.raises(HTTPError) as error:
                urlopen(blocked, timeout=5)
            assert error.value.code == 404
        archive.write_bytes(b"changed")
        with pytest.raises(HTTPError) as error:
            urlopen(revised + "zip", timeout=5)
        assert error.value.code == 404
        with urlopen(url + "markdown", timeout=5) as response:
            assert response.read() == baseline

    def unavailable():
        assert server.reader_revision(app.state_dir, task, package) == ({"status": "unavailable"}, {})

    archive.unlink()
    unavailable()
    for field in ["task_id", "repair_id", "run_id", "raw_zip_sha256", "baseline_index_sha256", "report_sha256"]:
        with monkeypatch.context() as patch:
            patch.setitem(evidence["provenance"], field, "different")
            register()
            unavailable()
    files["images/cover.png"] = b"changed"
    register()
    unavailable()


def test_http_zip_repeated_export_and_disconnect_leave_no_server_copies(tmp_path, monkeypatch):
    app = server.Preview(tmp_path / "state", tmp_path / "output")
    package = app.output_root / "package"
    files = {
        server.INDEX: b"![reference](images/figure.png)",
        "reader/images/figure.png": b"image data",
        server.REPORT: b'{"status":"passed"}',
        "evidence/raw.zip": b"raw evidence",
    }
    for relative, data in files.items():
        path = package / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    assets = {"images/figure.png": package / "reader/images/figure.png"}
    monkeypatch.setattr(app, "result", lambda _: ({"name": "book.pdf", "report": True}, package, assets))
    before = set(tmp_path.rglob("*"))

    with running(server.Server(0, app)) as port:
        endpoint = f"http://127.0.0.1:{port}/api/preview/task/" + "c" * 32 + "/zip"
        for _ in range(3):
            with urlopen(endpoint, timeout=5) as response, ZipFile(io.BytesIO(response.read())) as zip_file:
                assert zip_file.testzip() is None
                assert {name: zip_file.read(name) for name in zip_file.namelist()} == {
                    "index.md": files[server.INDEX], "images/figure.png": files["reader/images/figure.png"],
                    server.REPORT: files[server.REPORT],
                }
        copy = server.shutil.copyfileobj
        zip_streams = []

        def disconnect(source, destination, length=0):
            if length != server.BLOCK:
                return copy(source, destination, length)
            zip_streams.append(source)
            destination.write(source.read(10))
            raise BrokenPipeError("download disconnected")

        with monkeypatch.context() as patch:
            patch.setattr(server.shutil, "copyfileobj", disconnect)
            with urlopen(endpoint, timeout=5) as response, pytest.raises(IncompleteRead):
                response.read()
        assert len(zip_streams) == 1 and zip_streams[0].closed
    assert set(tmp_path.rglob("*")) == before
    assert {name: (package / name).read_bytes() for name in files} == files


def test_batch_export_preserves_readers_and_makes_zip_and_attachments_optional(submitted_books, tmp_path, monkeypatch):
    app, batch, books, artifacts, _, _ = submitted_books
    batch_root = app.root(batch)
    results = batch_root / "results.json"
    checkpoint = json.loads(results.read_text())
    asset_name = "images/one.png"
    for number, (book, (package, _), row) in enumerate(zip(books, artifacts, checkpoint["items"])):
        image_names = [asset_name] if number == 0 else []
        index = package / server.INDEX
        index.write_text("# Reader\n\n![Figure](images/one.png)\n" if image_names else "# Reader\n\nNo images.\n")
        archive = package / "evidence/raw.zip"
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        report = package / server.REPORT
        report.write_text(json.dumps({
            "validator": "mineru-pdf-package-validator", "status": "passed", "source_sha256": book["sha256"],
            "physical_page_count": book["pages"], "selected_pages": list(range(1, book["pages"] + 1)),
            "checks": {"middle_json_physical_sequence": True}, "failures": [],
            "reader_markdown": str(index), "archive_sha256": digest,
        }))
        (archive.parent / "publication.json").write_text(json.dumps({
            "status": "published", "pages": "all", "images": image_names, "image_count": len(image_names),
            "markdown": str(index), "source_pdf": str(app.source(book)), "source_pdf_sha256": book["sha256"],
            "archive": str(archive), "archive_sha256": digest,
        }))
        row.update(status="passed", accepted=True, full_pdf_coverage=True, total_pages=book["pages"],
                   selected_page_count=book["pages"], index_sha256=hashlib.sha256(index.read_bytes()).hexdigest())
    results.write_text(json.dumps(checkpoint))
    export_root = tmp_path / "downloads"
    monkeypatch.setattr(server.book_export, "DEFAULT_DIRECTORY", export_root)
    opened = []
    monkeypatch.setattr(server, "open_local", opened.append)
    ids = [book["id"] for book in books]
    expected = {
        "Original/index.md": (artifacts[0][0] / server.INDEX).read_bytes(),
        "Original/" + asset_name: b"image",
        "Second.md": (artifacts[1][0] / server.INDEX).read_bytes(),
    }

    with running(server.Server(0, app)) as port:
        def post(endpoint, body):
            request = Request(f"http://127.0.0.1:{port}{server.API}{endpoint}",
                              data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
            with urlopen(request, timeout=10) as response:
                return json.load(response)

        receipt = post("export", {"ids": ids})
        directory = Path(receipt["path"])
        assert directory.parent == export_root and receipt["count"] == 2 and receipt["archive"] is None
        assert {file.relative_to(directory).as_posix(): file.read_bytes()
                for file in directory.rglob("*") if file.is_file()} == expected
        assert post("export/open", {"id": receipt["id"]}) == {"opened": True}
        assert opened == [directory]

        packed = post("export", {"ids": ids, "directory": str(tmp_path), "mode": "zip"})
        with ZipFile(Path(packed["path"]) / packed["archive"]) as archive:
            assert {name: archive.read(name) for name in archive.namelist()} == expected

        attached = post("export", {"ids": ids, "mode": "attachments", "group_size": 1})
        groups = Path(attached["path"]) / "排版附件"
        assert sorted(path.name for path in (groups / "第01组").iterdir()) == ["Original.md"]
        assert sorted(path.name for path in (groups / "第02组").iterdir()) == ["Second.md"]
        assert (groups / "第01组/Original.md").read_bytes() == expected["Original/index.md"]
        assert "Original.md → Original.md（仅排版" in post("export/prompt", {"id": attached["id"], "group": "第01组"})["prompt"]
        before = set(export_root.iterdir())
        (artifacts[0][0] / "reader" / asset_name).unlink()
        with pytest.raises(HTTPError) as error:
            post("export", {"ids": ids})
        assert error.value.code == 409
        assert "Original.pdf" in json.load(error.value)["error"]["message"]
        assert set(export_root.iterdir()) == before


def test_folder_export_separates_colliding_names_and_cleans_a_failed_batch(tmp_path):
    export_root = tmp_path / "export"
    export_root.mkdir()
    markdown = tmp_path / "reader.md"
    markdown.write_text("# Example\n")
    image = tmp_path / "cover.png"
    image.write_bytes(b"example image")
    digest = hashlib.sha256(markdown.read_bytes()).hexdigest()
    readers = [
        server.book_export.Reader("a" * 32, "Example.pdf", markdown, digest, {}),
        server.book_export.Reader("b" * 32, "example.md.pdf", markdown, digest, {"images/cover.png": image}),
        server.book_export.Reader("c" * 32, "EXAMPLE.pdf", markdown, digest, {}),
    ]
    broken = server.book_export.Reader("d" * 32, "Changed.pdf", markdown, "0" * 64, {})
    with pytest.raises(server.APIError, match="Changed.pdf"):
        server.book_export.publish_export(export_root, [*readers, broken], "folder", 3)
    assert not list(export_root.iterdir())

    receipt = server.book_export.publish_export(export_root, readers, "folder", 3)
    published = Path(receipt["path"])
    assert sorted(path.name for path in published.iterdir()) == [
        "EXAMPLE-cccccccc.md", "Example.md", "example.md-bbbbbbbb",
    ]
    assert (published / "example.md-bbbbbbbb/images/cover.png").read_bytes() == image.read_bytes()


def test_mineru_substage_progress_eta_and_incremental_cache(tmp_path, monkeypatch):
    app = server.Preview(tmp_path / "state", tmp_path / "out", None)
    attempt = "a" * 32
    file = {"id": "1" * 32, "name": "book.pdf", "size": 7, "pages": 200, "sha256": "b" * 64}
    source = app.source(file)
    source.parent.mkdir(parents=True)
    source.write_bytes(b"%PDF-1.7\n")
    package = tmp_path / "pkg"
    package.mkdir()
    started = "2026-12-06T08:00:00+08:00"
    clock = datetime(2026, 12, 6, 0, 0, 20, tzinfo=timezone.utc)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock if tz is timezone.utc else clock.replace(tzinfo=None)

    monkeypatch.setattr(server, "datetime", Clock)
    snapshot = {
        "status": "running", "started_at": started, "concurrency": {"active_sources": [str(source)]},
        "source_activity": [{"source_path": str(source), "started_at": started}],
    }
    row = {"source_path": str(source), "run_root": str(package), "attempt": attempt,
           "source_sha256": file["sha256"], "status": "running", "route": "mineru", "started_at": started}
    (tmp_path / "manifest.json").write_text(json.dumps({
        "mode": "lan-pdf-route-aware-batch", "batch_id": "batch-1", "updated_at": started,
        "run_roots": {str(source): {"path": str(package), "source_sha256": file["sha256"]}},
    }))
    (tmp_path / "results.json").write_text(json.dumps({"batch_id": "batch-1", "updated_at": started, "items": [row]}))
    (tmp_path / "progress-current.json").write_text(json.dumps({
        "status": "running", "updated_at": started, "registry_updated_at": started,
        "scheduled_sources": [{"source_path": str(source), "run_root": str(package), "attempt": attempt, "started_at": started}],
    }))
    log = tmp_path / (conversion_stage_prefix(attempt) + "stage") / "evidence" / "converter.log"
    log.parent.mkdir(parents=True)

    def current_task():
        return app.task(file, snapshot, server.CollectionEvidence(tmp_path, snapshot))[0]

    # Pre-window: loading weights
    log.write_text("\rLoading weights:  50%|█████     | 480/961 [00:01<00:01]\r")
    t0 = current_task()
    assert t0["processed_pages"] is None
    assert t0["substage"] == {"phase": "loading-weights", "label": "加载推理模型", "done": 480, "total": 961}
    assert 0.0 < t0["progress_fraction"] < 0.02

    # Window 1 (1-16/200) starts + Layout + OCR-det + OCR-rec
    win1 = log_line("2026-12-06 08:00:05.000 +08:00", WINDOW + "1/13: pages 1-16/200 (16 pages)\n")
    with log.open("a") as stream:
        stream.write(win1 + "\rLayout Predict:  50%|█████     | 8/16 [00:02<00:02]\r")
    t1 = current_task()
    assert t1["processed_pages"] == 0
    assert t1["substage"] == {"phase": "layout", "label": "版面分析", "done": 8, "total": 16}
    assert 0.0 < t1["progress_fraction"] < 0.02

    with log.open("a") as stream:
        stream.write("\rOCR-det:  50%|█████     | 50/100 [00:05<00:05]\r")
    t2 = current_task()
    assert t2["progress_fraction"] > t1["progress_fraction"]
    assert t2["substage"]["phase"] == "ocr-det"

    clock = datetime(2026, 12, 6, 0, 0, 35, tzinfo=timezone.utc)
    with log.open("a") as stream:
        stream.write("\rOCR-rec Predict:  50%|█████     | 250/500 [00:10<00:10]\r")
    t3 = current_task()
    assert t3["processed_pages"] == 0
    assert t3["progress_fraction"] > t2["progress_fraction"]
    assert t3["estimated_pages"] >= 5
    assert t3["eta_seconds"] is not None and t3["eta_seconds"] > 0
    assert t3["substage"] == {"phase": "ocr-rec", "label": "文字识别", "done": 250, "total": 500}

    # Window 2 starts -> processed_pages advances to 16, window fraction resets cleanly
    win2 = log_line("2026-12-06 08:00:40.000 +08:00", WINDOW + "2/13: pages 17-32/200 (16 pages)\n")
    clock = datetime(2026, 12, 6, 0, 0, 42, tzinfo=timezone.utc)
    with log.open("a") as stream:
        stream.write(win2)
    t4 = current_task()
    assert t4["processed_pages"] == 16
    assert t4["processing_window"] == {"first": 17, "last": 32}
    assert t4["substage"] is None
    assert abs(t4["progress_fraction"] - 16 / 200) < 1e-4

    # In-place rewrite/truncation invalidates cache cleanly
    log.write_text(win1)
    t5 = current_task()
    assert t5["processed_pages"] == 0
    assert t5["processing_window"] == {"first": 1, "last": 16}

    # Inference finished -> 200/200, packaging substage
    done_line = "mineru.backend.analyze:_log_infer_performance:26 - model_list infer finished, file_suffix=pdf, pages=200, cost=10s\n"
    log.write_text(win1 + win2 + log_line("2026-12-06 08:02:00.000 +08:00", done_line))
    t6 = current_task()
    assert t6["processed_pages"] == 200
    assert t6["progress_fraction"] == 1.0
    assert t6["substage"]["phase"] == "packaging"


def test_preview_command_status_runs_in_process_without_subprocess(tmp_path, monkeypatch):
    app = server.Preview(tmp_path / "state", tmp_path / "out", None)
    called = []

    def fake_status_task(state_root, run_id):
        called.append((state_root, run_id))
        return {"run_id": run_id, "status": "completed"}

    monkeypatch.setattr(server, "manager_status_task", fake_status_task)
    monkeypatch.setattr(server, "manager_command", server._ORIGINAL_MANAGER_COMMAND)
    assert app.command("status", "collection-abc") == {"run_id": "collection-abc", "status": "completed"}
    assert called == [(app.manager_state, "collection-abc")]

    def failing_status_task(_state_root, _run_id):
        raise ValueError("missing run")

    monkeypatch.setattr(server, "manager_status_task", failing_status_task)
    assert app.command("status", "missing") == {"status": "failed", "error": "missing run"}


def test_bulk_delete_books_and_cleanup_estimate_reclaim_formatted_and_empty_batches(submitted_books):
    app, batch, (book, sibling), ((package, stage), (other_package, other_stage)), original, _ = submitted_books
    # Add formatted output for `book` and mark `book` as previously hidden.
    fmt_run = "a" * 32
    fmt_dir = app.state_dir / "formatted" / fmt_run
    (fmt_dir / "reader").mkdir(parents=True)
    (fmt_dir / "reader/index.md").write_bytes(b"formatted markdown content")
    app.save(
        cleared_history=[book["id"]],
        formatting={book["id"]: {"status": "completed", "run": fmt_run}},
    )
    with running(server.Server(0, app)) as port:
        base = f"http://127.0.0.1:{port}{server.API}"
        est_req = Request(
            base + "cleanup-estimate",
            data=json.dumps({"ids": [book["id"], sibling["id"]]}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urlopen(est_req, timeout=5) as response:
            estimate = json.load(response)
        assert estimate["by_id"][book["id"]] > 0
        assert estimate["by_id"][sibling["id"]] > 0
        assert estimate["bytes"] == estimate["by_id"][book["id"]] + estimate["by_id"][sibling["id"]]

        # Delete ONLY the previously hidden book first; sibling and shared batch files must stay intact.
        del_one = Request(
            base + "delete-books",
            data=json.dumps({"ids": [book["id"]]}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urlopen(del_one, timeout=5) as response:
            first = json.load(response)
        assert first["deleted_count"] == 1
        assert first["pending_count"] == 0
        assert first["failed_count"] == 0
        assert first["reclaimed_bytes"] >= estimate["by_id"][book["id"]]
        assert not fmt_dir.exists()
        assert not package.exists()
        assert not stage.exists()
        assert not app.source(book).exists()
        assert other_package.exists()
        assert app.source(sibling).exists()
        assert app.source_list(batch).exists()
        assert [task["id"] for task in first["batches"][0]["tasks"]] == [sibling["id"]]

        # Now delete the last remaining book in the batch -> empty batch directory & manager files are reclaimed too.
        del_two = Request(
            base + "delete-books",
            data=json.dumps({"ids": [sibling["id"]]}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urlopen(del_two, timeout=5) as response:
            second = json.load(response)
        assert second["deleted_count"] == 1
        assert second["failed_count"] == 0
        assert second["batches"] == []
        assert second["reclaimed_bytes"] >= estimate["by_id"][sibling["id"]]

    assert not other_package.exists()
    assert not other_stage.exists()
    assert not app.source(sibling).exists()
    assert not app.source_list(batch).exists()
    assert not (app.manager_state / batch["run_id"]).exists()
    assert not Path(batch["output"]).exists()
    assert original.exists()
    restarted = server.Preview(app.state_dir, app.output_root)
    assert restarted.state()["batches"] == []
    assert book["id"] not in restarted.data.get("cleared_history", [])
    assert book["id"] not in restarted.data.get("formatting", {})


def test_import_paths_zero_copy_reference_lifecycle_preserves_original_file(tmp_path):
    app = server.Preview(tmp_path / "state", tmp_path / "output")
    library = tmp_path / "library"
    nested = library / "sub"
    nested.mkdir(parents=True)
    book1 = nested / "notes.txt"
    book1.write_text("第一章 路径直引\n零复制测试正文。\n", encoding="utf-8")
    book2 = library / "guide.md"
    book2.write_text("# 标题\n\n指南正文。\n", encoding="utf-8")
    ignored = library / "cover.png"
    ignored.write_bytes(b"not an ebook")

    with running(server.Server(0, app, janitor_interval=0)) as port:
        base = f"http://127.0.0.1:{port}{server.API}"

        def post(endpoint, body):
            req = Request(base + endpoint, data=json.dumps(body).encode(),
                          headers={"Content-Type": "application/json"})
            with urlopen(req, timeout=10) as resp:
                return json.load(resp)

        res = post("import-paths", {"paths": [str(library)]})
        assert len(res["imported"]) == 2
        assert res["duplicates"] == []
        assert res["errors"] == []
        assert res["skipped_unsupported"] == 1
        assert list(app.sources.iterdir()) == []
        for entry in res["imported"]:
            assert entry["file"]["source_mode"] == "reference"
            assert Path(entry["file"]["source_path"]).is_file()

        # Re-importing the same directory classifies all as pending duplicates with zero copies.
        dup_res = post("import-paths", {"paths": [str(library)]})
        assert dup_res["imported"] == []
        assert len(dup_res["duplicates"]) == 2
        assert all(d["duplicate_kind"] == "pending" and d["can_force_reimport"] is False for d in dup_res["duplicates"])
        assert list(app.sources.iterdir()) == []

        # Removing one pending reference never deletes the user's original file.
        by_name = {e["file"]["name"]: e["file"] for e in res["imported"]}
        post("remove", {"ids": [by_name["guide.md"]["id"]]})
        assert book2.is_file()

        # Converting the remaining reference book succeeds with zero files in state/sources.
        txt_id = by_name["notes.txt"]["id"]
        post("start", {"ids": [txt_id], "book_jobs": 1})
        import time
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            with urlopen(base + "state", timeout=5) as resp:
                snap = json.load(resp)
            if snap["batches"][0]["status"] not in server.ACTIVE:
                break
            time.sleep(0.05)
        assert snap["batches"][0]["status"] == "completed"
        task = snap["batches"][0]["tasks"][0]
        assert task["status"] == "passed" and task["markdown"] is True and task["source_mode"] == "reference"
        assert list(app.sources.iterdir()) == []

        # Even if the user moves/renames the original file later, accepted Markdown remains readable.
        moved = tmp_path / "notes-moved.txt"
        book1.rename(moved)
        with urlopen(base + f"task/{txt_id}/markdown", timeout=5) as resp:
            assert "零复制测试正文" in resp.read().decode("utf-8")

        # Deleting the converted book leaves the moved original file untouched.
        moved.rename(book1)
        del_res = post("delete-book", {"id": txt_id})
        assert del_res["cleanup_pending"] is False
        assert del_res["batches"] == []
        assert book1.is_file()


def test_preflight_dedup_classification_superseded_hidden_history_and_force(staged_app, tmp_path):
    app = staged_app
    data_a = b"%PDF-book-alpha"
    data_b = b"%PDF-book-beta"
    sha_a = hashlib.sha256(data_a).hexdigest()
    sha_b = hashlib.sha256(data_b).hexdigest()

    with running(server.Server(0, app, janitor_interval=0)) as port:
        base = f"http://127.0.0.1:{port}{server.API}"

        def post_json(endpoint, body):
            req = Request(base + endpoint, data=json.dumps(body).encode(),
                          headers={"Content-Type": "application/json"})
            with urlopen(req, timeout=10) as resp:
                return json.load(resp)

        def post_upload(name, raw, *, force=False):
            headers = {"Content-Type": "application/pdf", "X-File-Name": server.quote(name, safe="")}
            if force:
                headers["X-Force-Import"] = "1"
            req = Request(base + "import", data=raw, headers=headers)
            with urlopen(req, timeout=10) as resp:
                return json.load(resp)

        first = post_upload("alpha.pdf", data_a)
        assert first["duplicate"] is False

        # Preflight catches pending duplicate without uploading bytes.
        pre = post_json("import/preflight", {"files": [
            {"name": "alpha-copy.pdf", "size": len(data_a), "sha256": sha_a},
            {"name": "beta.pdf", "size": len(data_b), "sha256": sha_b},
        ]})
        assert pre["results"][0]["duplicate"] is True
        assert pre["results"][0]["duplicate_kind"] == "pending"
        assert pre["results"][0]["can_force_reimport"] is False
        assert pre["results"][1]["duplicate"] is False

        # Force upload is still ignored for pending duplicates.
        dup_pending = post_upload("alpha-copy.pdf", data_a, force=True)
        assert dup_pending["duplicate"] is True and dup_pending["duplicate_kind"] == "pending"

        # Now convert an ebook (passed) -> clear-completed -> test passed-hidden, restore-hidden, force reimport, history.
        txt_bytes = "第一章 重复测试\n内容。\n".encode("utf-8")
        txt_sha = hashlib.sha256(txt_bytes).hexdigest()
        txt_imp = post_upload("dup.txt", txt_bytes)
        txt_id = txt_imp["file"]["id"]
        post_json("start", {"ids": [txt_id], "book_jobs": 1})
        import time
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            with urlopen(base + "state", timeout=5) as resp:
                snap = json.load(resp)
            if snap["batches"] and snap["batches"][0]["status"] not in server.ACTIVE:
                break
            time.sleep(0.05)

        pre_passed = post_json("import/preflight", {"files": [{"name": "dup2.txt", "size": len(txt_bytes), "sha256": txt_sha}]})
        assert pre_passed["results"][0]["duplicate"] is True
        assert pre_passed["results"][0]["duplicate_kind"] == "passed"
        assert pre_passed["results"][0]["can_force_reimport"] is True

        # Hide the passed book -> preflight reports passed-hidden; restore-hidden unhides it.
        post_json("clear-completed", {})
        pre_hidden = post_json("import/preflight", {"files": [{"name": "dup2.txt", "size": len(txt_bytes), "sha256": txt_sha}]})
        assert pre_hidden["results"][0]["duplicate_kind"] == "passed-hidden"
        assert pre_hidden["results"][0]["history_cleared"] is True

        restored = post_json("restore-hidden", {"ids": [txt_id]})
        assert restored["restored_count"] == 1
        pre_restored = post_json("import/preflight", {"files": [{"name": "dup2.txt", "size": len(txt_bytes), "sha256": txt_sha}]})
        assert pre_restored["results"][0]["duplicate_kind"] == "passed"

        # Force reimport of a passed book succeeds into pending.
        forced = post_upload("dup-again.txt", txt_bytes, force=True)
        assert forced["duplicate"] is False and forced["file"]["id"] != txt_id
        post_json("remove", {"ids": [forced["file"]["id"]]})

        # Delete the passed book -> records conversion_history; re-importing is allowed and reports previously_converted.
        post_json("delete-book", {"id": txt_id})
        pre_hist = post_json("import/preflight", {"files": [{"name": "dup.txt", "size": len(txt_bytes), "sha256": txt_sha}]})
        assert pre_hist["results"][0]["duplicate"] is False
        assert pre_hist["results"][0]["previously_converted"]["sha256"] == txt_sha

        reimp = post_upload("dup.txt", txt_bytes)
        assert reimp["duplicate"] is False
        assert reimp["previously_converted"]["sha256"] == txt_sha


def test_reclaim_cache_frees_passed_sources_and_empty_batches_keeping_preview(submitted_books):
    app, batch, books, artifacts, original, snapshot = submitted_books
    batch_root = app.root(batch)
    results = batch_root / "results.json"
    checkpoint = json.loads(results.read_text())
    for book, (package, _), row in zip(books, artifacts, checkpoint["items"]):
        index = package / server.INDEX
        index.write_text("# Reader\n\nBody.\n")
        archive = package / "evidence/raw.zip"
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        report = package / server.REPORT
        report.write_text(json.dumps({
            "validator": "mineru-pdf-package-validator", "status": "passed", "source_sha256": book["sha256"],
            "physical_page_count": book["pages"], "selected_pages": list(range(1, book["pages"] + 1)),
            "checks": {"middle_json_physical_sequence": True}, "failures": [],
            "reader_markdown": str(index), "archive_sha256": digest,
        }))
        (archive.parent / "publication.json").write_text(json.dumps({
            "status": "published", "pages": "all", "images": [], "image_count": 0,
            "markdown": str(index), "source_pdf": str(app.source(book)), "source_pdf_sha256": book["sha256"],
            "archive": str(archive), "archive_sha256": digest,
        }))
        row.update(status="passed", accepted=True, full_pdf_coverage=True, total_pages=book["pages"],
                   selected_page_count=book["pages"], index_sha256=hashlib.sha256(index.read_bytes()).hexdigest())
    results.write_text(json.dumps(checkpoint))
    snapshot.update(status="completed", active=False)

    # Also create a zombie emptied batch with historical leftovers like selected-sources.txt & .collection-attempts.
    zombie_id = "f" * 32
    zombie_file_id = "e" * 32
    zombie_out = app.output_root / zombie_id
    zombie_mineru = zombie_out / "conversions" / "mineru"
    (zombie_mineru / ".collection-attempts").mkdir(parents=True)
    (zombie_mineru / ".collection-attempts" / "timing.jsonl").write_text("{}\n")
    (zombie_mineru / "selected-sources.txt").write_text("/tmp/old.pdf\n")
    (zombie_mineru / "source-output-map.csv").write_text("a,b\n")
    (zombie_mineru / ".DS_Store").write_bytes(b"ds")
    app.save(
        batches=[*app.data["batches"], {
            "id": zombie_id, "run_id": "collection-" + "9" * 24, "output": str(zombie_out),
            "files": [{"id": zombie_file_id, "name": "old.pdf", "size": 10, "pages": 1, "sha256": "0" * 64}],
        }],
        book_deletions={zombie_file_id: None},
    )

    with running(server.Server(0, app, janitor_interval=0)) as port:
        base = f"http://127.0.0.1:{port}{server.API}"
        with urlopen(base + "storage", timeout=5) as resp:
            before = json.load(resp)
        assert before["reclaimable_source_count"] == 2
        assert before["reclaimable_source_bytes"] > 0
        assert before["empty_batches_count"] == 1
        assert before["empty_batches_bytes"] > 0

        req = Request(base + "reclaim-cache", data=b"{}", headers={"Content-Type": "application/json"})
        with urlopen(req, timeout=10) as resp:
            reclaimed = json.load(resp)
        assert reclaimed["reclaimed_sources"] == 2
        assert reclaimed["reclaimed_empty_batches"] == 1
        assert reclaimed["reclaimed_bytes"] >= before["reclaimable_source_bytes"]
        assert reclaimed["storage"]["reclaimable_source_count"] == 0
        assert reclaimed["storage"]["empty_batches_count"] == 0

        # Source copies and zombie batch directory are gone, yet passed books remain readable & exportable.
        assert not app.source(books[0]).exists()
        assert not app.source(books[1]).exists()
        assert not zombie_out.exists()
        assert len(reclaimed["batches"]) == 1
        assert reclaimed["batches"][0]["can_resume"] is False
        for task in reclaimed["batches"][0]["tasks"]:
            assert task["status"] == "passed" and task["markdown"] is True and task["source_reclaimed"] is True
        with urlopen(base + f"task/{books[0]['id']}/markdown", timeout=5) as resp:
            assert resp.read() == b"# Reader\n\nBody.\n"
        with urlopen(base + f"task/{books[0]['id']}/zip", timeout=5) as resp, ZipFile(io.BytesIO(resp.read())) as zf:
            assert zf.testzip() is None

    restarted = server.Preview(app.state_dir, app.output_root)
    assert len(restarted.data["batches"]) == 1
    assert zombie_file_id not in restarted.book_deletions()
    assert all(t["status"] == "passed" for t in restarted.state()["batches"][0]["tasks"])


def test_auto_reclaim_toggle_and_retry_preserves_original_identity(tmp_path):
    app = server.Preview(tmp_path / "state", tmp_path / "output")
    with running(server.Server(0, app, janitor_interval=0)) as port:
        base = f"http://127.0.0.1:{port}{server.API}"

        def post(endpoint, body):
            req = Request(base + endpoint, data=json.dumps(body).encode(),
                          headers={"Content-Type": "application/json"})
            with urlopen(req, timeout=10) as resp:
                return json.load(resp)

        # Turn auto_reclaim off -> copy source stays after completion.
        toggled_off = post("storage-settings", {"auto_reclaim_sources": False})
        assert toggled_off["auto_reclaim_sources"] is False
        b1_data = "第一章 保留副本\n内容一。\n".encode("utf-8")
        b1 = app.import_file("keep.txt", io.BytesIO(b1_data), len(b1_data))["file"]
        post("start", {"ids": [b1["id"]], "book_jobs": 1})
        import time
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if app.state()["batches"][0]["status"] not in server.ACTIVE:
                break
            time.sleep(0.05)
        assert app.source(app.data["batches"][0]["files"][0]).is_file()

        # Turn auto_reclaim back on -> next completed ebook automatically reclaims its source copy.
        toggled_on = post("storage-settings", {"auto_reclaim_sources": True})
        assert toggled_on["auto_reclaim_sources"] is True
        b2_data = "第一章 自动释放\n内容二。\n".encode("utf-8")
        b2 = app.import_file("auto.txt", io.BytesIO(b2_data), len(b2_data))["file"]
        post("start", {"ids": [b2["id"]], "book_jobs": 1})
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if app.state()["batches"][1]["status"] not in server.ACTIVE:
                break
            time.sleep(0.05)
        f2 = app.data["batches"][1]["files"][0]
        assert f2.get("source_reclaimed_at") is not None
        assert not app.source(f2).exists()
        assert app.state()["batches"][1]["tasks"][0]["status"] == "passed"
        with urlopen(base + f"task/{b2['id']}/markdown", timeout=5) as resp:
            assert "内容二" in resp.read().decode("utf-8")

        # Test retry_book preserves original copy's file_identity (st_ctime_ns untouched via clonefile/copy).
        bad_md = "# Broken\n\n![missing](images/none.png)\n".encode("utf-8")
        b3 = app.import_file("broken.md", io.BytesIO(bad_md), len(bad_md))["file"]
        post("start", {"ids": [b3["id"]], "book_jobs": 1})
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if app.state()["batches"][2]["status"] not in server.ACTIVE:
                break
            time.sleep(0.05)
        orig_file = app.data["batches"][2]["files"][0]
        orig_id_before = server.file_identity(app.source(orig_file))
        post("retry-book", {"id": b3["id"]})
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if app.state()["batches"][3]["status"] not in server.ACTIVE:
                break
            time.sleep(0.05)
        assert server.file_identity(app.source(orig_file)) == orig_id_before
        assert app.source_intact(orig_file) is True



def test_page_repair_repeated_precheckpoint_failure_pauses_across_restart(submitted_books, monkeypatch):
    from adapters import repair_mineru_pages

    app, batch, (book, sibling), ((base, _), (sibling_base, _)), _, _ = submitted_books
    book['pages'] = 3
    report = set_page_repair_report(book, base)
    report['failures'].insert(0, {'code': 'suspicious-empty-page', 'page': 1})
    (base / server.REPORT).write_text(json.dumps(report))
    finished = Event()
    seen = []
    dependency = ["original"]

    def fault(**options):
        seen.append((options['run_id'], options['task_id'], options['repair_id'], options['pages']))
        options['progress']('running', [], [])
        raise subprocess.TimeoutExpired('pdftoppm', 1)

    monkeypatch.setattr(repair_mineru_pages, 'run_page_repair', fault)
    monkeypatch.setattr(server, 'repair_tool_facts', lambda tool: [tool, *dependency])
    original_save = server.Preview.save_page_repair

    def save(self, task_id, record):
        original_save(self, task_id, record)
        if record['status'] in {'failed', 'paused'}:
            finished.set()

    monkeypatch.setattr(server.Preview, 'save_page_repair', save)
    monkeypatch.setattr(server.Preview, 'launch', lambda *_: pytest.fail('unexpected whole-book dispatch'))
    monkeypatch.setattr(server.Preview, 'launch_retries', lambda *_: pytest.fail('unexpected whole-book retry'))

    def submit(instance, nonce):
        finished.clear()
        response = instance.recover_books({'ids': [book['id']], 'request_id': nonce * 32})
        instance.dispatch_next_batch()
        return response

    for nonce in ('a', 'b'):
        submit(app, nonce)
        assert finished.wait(5)
    assert len(seen) == 2 and seen[0] == seen[1]
    assert seen[0][:2] == (batch['run_id'], book['id']) and seen[0][-1] == [1, 3]
    reopened = server.Preview(app.state_dir, app.output_root)
    task, _, _ = reopened.result(book['id'])
    assert task['page_repair']['status'] == 'paused'
    assert task['page_repair']['failure']['count'] == 2
    assert not task['page_repair']['can_start']
    assert task['page_repair']['checked_pages'] == []
    with pytest.raises(server.APIError, match='人工复核'):
        submit(reopened, 'c')
    assert len(seen) == 2
    submit(reopened, 'a')
    assert len(seen) == 2  # An older request is still idempotent after a newer one.
    set_page_repair_report(sibling, sibling_base)
    finished.clear()
    reopened.recover_books({'ids': [book['id'], sibling['id']], 'request_id': 'e' * 32})
    assert list(reopened.pending_recoveries()) == [sibling['id']]
    reopened.dispatch_next_batch()
    assert finished.wait(5)
    assert seen.pop()[1] == sibling['id']
    dependency[:] = ['replacement']
    task, _, _ = reopened.result(book['id'])
    assert task['page_repair']['can_start']
    assert '依赖恢复或更新' in task['page_repair']['reason']
    submit(reopened, 'd')
    assert finished.wait(5)
    assert len(seen) == 3 and seen[0] == seen[-1]
    assert reopened.result(book['id'])[0]['page_repair']['status'] == 'paused'
    assert len(reopened.page_repair_record(book['id'])['failures']) == 3
    assert not reopened.pending_recoveries()
    (base / server.INDEX).write_text('Base changed')
    blocked = reopened.result(book['id'])[0]['page_repair']
    assert blocked['status'] == 'blocked' and not blocked['can_start']
    assert '原转换包文件身份' in blocked['reason']
