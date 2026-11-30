from __future__ import annotations

import fcntl
import json
import multiprocessing
from contextlib import ExitStack
from pathlib import Path

import pytest

from adapters import pdf_task_guard as guard


def test_task_lock_blocks_the_same_source_output_and_pages(tmp_path: Path):
    source = tmp_path / "book.pdf"
    source.write_bytes(b"pdf")
    output_root = tmp_path / "output"
    output_root.mkdir()

    with guard.acquire_task_lock(
        source=source,
        source_sha256="sha-1",
        output_root=output_root,
        pages="1-3",
        entrypoint="tests",
    ):
        with pytest.raises(guard.TaskLockError):
            with guard.acquire_task_lock(
                source=source,
                source_sha256="sha-1",
                output_root=output_root,
                pages="1-3",
                entrypoint="tests",
            ):
                pass

    with guard.acquire_task_lock(
        source=source,
        source_sha256="sha-1",
        output_root=output_root,
        pages="1-3",
        entrypoint="tests",
    ):
        pass

    assert not list((output_root / ".pdf-task-locks").glob("*.json"))


def test_releasing_one_page_does_not_remove_another_pages_lock_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    output_root = tmp_path / "output"
    args = dict(
        source=tmp_path / "book.pdf", source_sha256="sha-1",
        output_root=output_root, entrypoint="tests",
    )
    write_atomic = guard._write_json_atomic
    second_lock = guard.task_lock_path("sha-1", output_root, "46")

    with ExitStack() as first:
        first_lock = first.enter_context(guard.acquire_task_lock(**args, pages="45"))

        def publish_after_first_page_exits(path, payload):
            if path == second_lock:
                first.close()
            write_atomic(path, payload)

        monkeypatch.setattr(guard, "_write_json_atomic", publish_after_first_page_exits)
        with guard.acquire_task_lock(**args, pages="46") as acquired:
            assert acquired == second_lock and acquired.is_file()
            assert not first_lock.exists()
    assert not second_lock.exists()


def _lock_contender(connection, output_root: Path, first: bool) -> None:
    if first:
        write_atomic = guard._write_json_atomic

        def pause_before_publish(path, payload):
            connection.send("publishing")
            assert connection.poll(10) and connection.recv() == "publish"
            write_atomic(path, payload)

        guard._write_json_atomic = pause_before_publish
    else:
        flock = fcntl.flock

        def confirm_contention(fd, operation):
            assert operation == fcntl.LOCK_EX
            try:
                flock(fd, operation | fcntl.LOCK_NB)
            except BlockingIOError:
                connection.send("contended")
                flock(fd, operation)
            else:
                connection.send("uncontended")

        guard.fcntl.flock = confirm_contention

    try:
        with guard.acquire_task_lock(
            source=output_root / "book.pdf", source_sha256="sha-1",
            output_root=output_root, pages="all", entrypoint="tests",
        ):
            connection.send("acquired")
            assert connection.poll(10) and connection.recv() == "release"
    except guard.TaskLockError:
        connection.send("rejected")


def _expect(connection, message: str) -> None:
    assert connection.poll(10), f"timed out waiting for {message}"
    assert connection.recv() == message


@pytest.mark.parametrize("stale", [False, True], ids=["new", "stale"])
def test_same_key_publish_keeps_live_owner_under_concurrent_acquisition(tmp_path: Path, stale: bool):
    lock_path = guard.task_lock_path("sha-1", tmp_path, "all")
    stale_json = '{"pid": 0, "process_identity": "stale"}'
    if stale:
        lock_path.parent.mkdir()
        lock_path.write_text(stale_json, encoding="utf-8")

    context = multiprocessing.get_context("spawn")
    with ExitStack() as cleanup:
        def launch(first: bool):
            parent, child = context.Pipe()
            cleanup.callback(parent.close)
            with child:
                process = context.Process(target=_lock_contender, args=(child, tmp_path, first))
                process.start()

            def stop():
                if process.is_alive():
                    process.kill()
                process.join(timeout=10)
                process.close()

            cleanup.callback(stop)
            return parent, process

        first, writer = launch(first=True)
        _expect(first, "publishing")
        gate = guard._task_lock_gate(lock_path)
        inode = gate.stat().st_ino
        second, contender = launch(first=False)
        _expect(second, "contended")
        if stale:
            assert lock_path.read_text(encoding="utf-8") == stale_json
        else:
            assert not lock_path.exists()

        first.send("publish")
        _expect(first, "acquired")
        _expect(second, "rejected")
        contender.join(timeout=10)
        assert contender.exitcode == 0
        owner = json.loads(lock_path.read_text(encoding="utf-8"))
        assert owner["pid"] == writer.pid
        assert owner["process_identity"] == guard._process_identity(writer.pid)
        assert owner["process_identity"]

        first.send("release")
        writer.join(timeout=10)
        assert writer.exitcode == 0
        assert not lock_path.exists()
        assert gate.stat().st_ino == inode


def test_write_cancelled_run_state_marks_resume_required(tmp_path: Path):
    summary_path = tmp_path / "summary.json"
    progress_path = tmp_path / "progress-current.json"

    guard.write_cancelled_run_state(
        summary_paths=[summary_path],
        progress_paths=[progress_path],
        reason="signal-received",
        source=str(tmp_path / "book.pdf"),
        selected_pages=[1, 2, 3],
        total_pages=10,
    )

    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    progress = json.loads(progress_path.read_text(encoding="utf-8"))

    assert summary["status"] == "cancelled"
    assert progress["status"] == "cancelled"
    assert summary["resume_required"] is True
    assert progress["resume_required"] is True
    assert summary["next_step"] == "rerun with --resume after inspecting the cancelled run"
    assert progress["cancel_reason"] == "signal-received"


def test_task_lock_does_not_treat_a_reused_pid_as_the_old_owner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    source = tmp_path / "book.pdf"
    source.write_bytes(b"pdf")
    output_root = tmp_path / "output"
    lock_path = guard.task_lock_path("sha-1", output_root, "all")
    lock_path.parent.mkdir(parents=True)
    lock_path.write_text(
        json.dumps(
            {
                "status": "running",
                "pid": 4321,
                "process_identity": "identity-from-old-process",
                "entrypoint": "old.py",
                "source": str(source),
                "source_sha256": "sha-1",
                "output_root": str(output_root),
                "pages": "all",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(guard, "_pid_is_running", lambda _pid: True)
    monkeypatch.setattr(
        guard,
        "_process_identity",
        lambda pid: "identity-from-reused-process" if pid == 4321 else "current-owner",
    )

    with guard.acquire_task_lock(
        source=source,
        source_sha256="sha-1",
        output_root=output_root,
        pages="all",
        entrypoint="new.py",
    ):
        current = json.loads(lock_path.read_text(encoding="utf-8"))
        assert current["process_identity"] == "current-owner"

    assert not lock_path.exists()
