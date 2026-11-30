from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import threading
import time

import pytest

from adapters import pdf_resource_slots as slots


@pytest.fixture(autouse=True)
def isolated_slot_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv(slots.SLOT_ROOT_ENV, str(tmp_path / "slots"))
    for name in (
        *slots.SLOT_ENV_VARS.values(), slots.MANAGED_ATTEMPT_ENV,
        slots.MANAGED_PACKAGE_ENV, slots.MANAGED_LOCAL_CHILD_ENV,
    ):
        monkeypatch.delenv(name, raising=False)


def test_machine_policy_has_one_independent_slot_per_heavy_resource():
    assert slots.resource_slot_capacity(slots.LOCAL_PDF_SLOT) == 1
    assert slots.resource_slot_capacity(slots.VISUAL_MODEL_SLOT) == 1
    assert slots.resource_policy_summary() == {
        "local_pdf_capacity": 1,
        "local_page_capacity": 4,
        "visual_model_capacity": 1,
        "policy": "fixed-singleton-slots",
    }


def test_independent_slots_can_be_held_at_the_same_time():
    with slots.acquire_local_pdf_slot(purpose="local-test") as local:
        with slots.acquire_visual_model_slot(purpose="visual-test") as visual:
            assert local.slot == slots.LOCAL_PDF_SLOT
            assert visual.slot == slots.VISUAL_MODEL_SLOT
            assert local.inherited is False
            assert visual.inherited is False


def test_same_slot_rejects_an_unrelated_thread_nonblocking():
    result: list[str] = []

    def contend() -> None:
        try:
            with slots.acquire_visual_model_slot(
                purpose="thread-contender", blocking=False
            ):
                result.append("acquired")
        except slots.ResourceSlotBusy:
            result.append("busy")

    with slots.acquire_visual_model_slot(purpose="owner"):
        thread = threading.Thread(target=contend)
        thread.start()
        thread.join(timeout=5)

    assert not thread.is_alive()
    assert result == ["busy"]
    assert not _local_queue().exists()


def test_same_slot_blocking_contender_waits_until_owner_releases():
    waiting = threading.Event()
    acquired = threading.Event()
    reports: list[str] = []

    def report_wait() -> None:
        reports.append("waiting")
        waiting.set()

    def contend() -> None:
        with slots.acquire_local_pdf_slot(purpose="queued-contender", on_wait=report_wait):
            acquired.set()

    with slots.acquire_local_pdf_slot(purpose="owner"):
        thread = threading.Thread(target=contend)
        thread.start()
        assert waiting.wait(timeout=2)
        assert not acquired.is_set()

    assert acquired.wait(timeout=2)
    thread.join(timeout=2)
    assert not thread.is_alive()
    assert reports == ["waiting"]


def test_same_thread_nested_acquisition_is_inherited_and_restores_environment():
    env_name = slots.SLOT_ENV_VARS[slots.LOCAL_PDF_SLOT]
    assert env_name not in os.environ

    with slots.acquire_local_pdf_slot(purpose="outer") as outer:
        owner_value = os.environ[env_name]
        with slots.acquire_local_pdf_slot(purpose="inner", blocking=False) as inner:
            assert inner.inherited is True
            assert inner.token == outer.token
            assert os.environ[env_name] == owner_value

    assert env_name not in os.environ


def test_child_process_inherits_parent_slot_without_self_deadlock():
    root = Path(__file__).resolve().parents[1]
    code = """
from adapters import pdf_resource_slots as slots
with slots.acquire_local_pdf_slot(purpose='child', blocking=False) as lease:
    print('inherited=' + str(lease.inherited).lower())
"""
    with slots.acquire_local_pdf_slot(purpose="parent"), (
        _local_queue() / "gate.lock"
    ).open("r+b") as gate:
        # An inherited lease bypasses even a busy admission gate.
        fcntl.flock(gate, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with slots.acquire_local_pdf_slot(purpose="nested", blocking=False) as nested:
            assert nested.inherited
        completed = subprocess.run(
            [sys.executable, "-c", code],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )

    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "inherited=true"
    assert not _tickets()


_MANAGED_WORKER = r"""
import os
import sys
from adapters import pdf_resource_slots as slots

page = int(sys.argv[1])
mode = sys.argv[2]
with slots.managed_work(mode, page, local=mode == 'native', visual=mode == 'lan'):
    if mode == 'lan':
        assert slots.SLOT_ENV_VARS[slots.VISUAL_MODEL_SLOT] not in os.environ
        with slots.acquire_visual_model_slot(purpose='request', blocking=False) as lease:
            assert lease.inherited
    print('acquired', flush=True)
    assert sys.stdin.readline() == 'release\n'
"""


@contextmanager
def _managed_worker(package: Path, page: int, mode: str = "native"):
    env = os.environ.copy()
    env.pop(slots.SLOT_ENV_VARS[slots.VISUAL_MODEL_SLOT], None)
    env[slots.MANAGED_ATTEMPT_ENV] = "test-attempt"
    env[slots.MANAGED_PACKAGE_ENV] = str(package)
    with subprocess.Popen(
        [sys.executable, "-c", _MANAGED_WORKER, str(page), mode],
        cwd=Path(__file__).resolve().parents[1], env=env,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0,
    ) as process:
        try:
            yield process
        finally:
            if process.poll() is None:
                process.kill()


def _activity(package: Path, *processes: subprocess.Popen) -> list[dict]:
    return slots.read_managed_activity(
        package, "test-attempt", [process.pid for process in processes if process.poll() is None]
    )


def _wait_for_activity(package: Path, process: subprocess.Popen, state: str) -> dict:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        for entry in _activity(package, process):
            if entry["state"] == state:
                return entry
        assert process.poll() is None
        time.sleep(0.01)
    pytest.fail(f"no {state} activity for PID {process.pid}")


def _journal(package: Path) -> list[dict]:
    return [
        json.loads(line) for line in
        (package / "reports/local-page-activity.jsonl").read_text().splitlines()
    ]


def _timestamp(entry: dict) -> datetime:
    value = datetime.fromisoformat(entry["timestamp"])
    assert value.utcoffset() == timezone.utc.utcoffset(value)
    assert "." in entry["timestamp"]
    return value


def test_managed_pool_caps_overlapping_processes_and_filters_dead_owner(tmp_path: Path):
    packages = [tmp_path / f"book-{i}" for i in range(1, 6)]
    with ExitStack() as children:
        workers = [
            children.enter_context(_managed_worker(package, page))
            for page, package in enumerate(packages[:4], 1)
        ]
        for worker in workers:
            _expect(worker, b"acquired")
        for package, worker in zip(packages, workers):
            (entry,) = _activity(package, worker)
            assert entry["state"] == "started" and entry["local"] is True

        fifth = children.enter_context(_managed_worker(packages[4], 5))
        waiting = _wait_for_activity(packages[4], fifth, "waiting")
        assert waiting["elapsed_seconds"] == 0
        with pytest.raises(slots.ResourceSlotBusy):
            with slots.acquire_local_pdf_slot(purpose="legacy", blocking=False):
                pytest.fail("legacy exclusive lock overlapped managed pages")
        assert not select.select([fifth.stdout], [], [], 0)[0]

        _send(workers[0], b"release")
        assert workers[0].wait(timeout=5) == 0
        _expect(fifth, b"acquired")
        fourth_to_finish = workers[3]
        killed_entry = _activity(packages[3], fourth_to_finish)[0]
        fourth_to_finish.kill()
        assert fourth_to_finish.wait(timeout=5) == -signal.SIGKILL
        assert not _activity(packages[3], fourth_to_finish)
        assert not slots.read_managed_activity(packages[3], "next-attempt", [fourth_to_finish.pid])
        assert [r["event"] for r in _journal(packages[3]) if r["work_id"] == killed_entry["work_id"]][-1] == "started"

        replacement = children.enter_context(_managed_worker(packages[3], 6))
        _finish(replacement)
        for worker in [*workers[1:3], fifth]:
            _send(worker, b"release")
            assert worker.wait(timeout=5) == 0
        assert not _activity(packages[4], fifth)

    with slots.acquire_local_pdf_slot(purpose="legacy-after-drain", blocking=False):
        pass
    first_events = _journal(packages[0])
    fifth_events = _journal(packages[4])
    assert [r["event"] for r in fifth_events] == ["waiting", "started", "finished"]
    assert len({r["work_id"] for r in fifth_events}) == 1
    assert fifth_events[1]["wait_seconds"] > 0
    assert fifth_events[2]["elapsed_seconds"] > 0
    assert all(
        _timestamp(next(r for r in _journal(package) if r["event"] == "started"))
        < _timestamp(first_events[-1]) for package in packages[:4]
    )
    assert _timestamp(first_events[-1]) <= _timestamp(fifth_events[1])


def test_managed_visual_wait_is_independent_of_legacy_local(tmp_path: Path):
    with slots.acquire_local_pdf_slot(purpose="legacy-local"), ExitStack() as children:
        with slots.acquire_visual_model_slot(purpose="legacy-lan"):
            visual = children.enter_context(_managed_worker(tmp_path, 1, mode="lan"))
            local = children.enter_context(_managed_worker(tmp_path, 2))
            assert _wait_for_activity(tmp_path, local, "waiting")["local"] is True
            waiting = _wait_for_activity(tmp_path, visual, "waiting")
            assert waiting["visual"] is True and waiting["local"] is False
        _finish(visual)
        assert _activity(tmp_path, local)[0]["state"] == "waiting"
        assert [r["event"] for r in _journal(tmp_path) if r["pid"] == visual.pid] == [
            "waiting", "started", "finished",
        ]


def test_managed_local_child_bypass_requires_paired_environment(tmp_path):
    script = """
from adapters import pdf_resource_slots as slots
try:
    with slots.acquire_local_pdf_slot(purpose='child', blocking=False) as lease:
        if lease is None:
            print('bypassed')
except slots.ResourceSlotBusy:
    print('busy')
"""
    with slots.acquire_local_pdf_slot(purpose="exclusive-compatibility-probe"):
        env = os.environ.copy()
        env.pop(slots.SLOT_ENV_VARS[slots.LOCAL_PDF_SLOT], None)
        env[slots.MANAGED_LOCAL_CHILD_ENV] = "1"
        env[slots.MANAGED_ATTEMPT_ENV] = "test-attempt"
        for package, expected in [("relative", "busy"), (str(tmp_path), "bypassed")]:
            env[slots.MANAGED_PACKAGE_ENV] = package
            assert subprocess.check_output(
                [sys.executable, "-c", script], env=env, text=True, timeout=5,
            ).strip() == expected


def test_local_decorator_skips_legacy_only_for_opted_in_managed_attempt(tmp_path, monkeypatch):
    env_name = slots.SLOT_ENV_VARS[slots.LOCAL_PDF_SLOT]

    def holds_legacy():
        return env_name in os.environ

    opted_in = slots.uses_local_pdf_slot("opted-in", managed_bypass=True)(holds_legacy)
    default = slots.uses_local_pdf_slot("default")(holds_legacy)

    monkeypatch.setenv(slots.MANAGED_ATTEMPT_ENV, "test-attempt")
    assert opted_in() is True
    monkeypatch.setenv(slots.MANAGED_PACKAGE_ENV, str(tmp_path))
    assert opted_in() is False
    assert default() is True


def test_managed_tracking_only_with_valid_pair_and_cleans_up_on_exception(tmp_path, monkeypatch):
    monkeypatch.setenv(slots.MANAGED_PACKAGE_ENV, str(tmp_path))
    with slots.managed_work("unmanaged", local=True):
        assert slots.managed_attempt() is None
    assert not list(tmp_path.iterdir())

    monkeypatch.setenv(slots.MANAGED_ATTEMPT_ENV, "test-attempt")
    assert slots.managed_attempt() == ("test-attempt", tmp_path)
    before = dict(os.environ)
    with pytest.raises(ValueError, match="cannot hold"):
        with slots.managed_work("invalid", local=True, visual=True):
            pytest.fail("acquired both resources")
    with pytest.raises(RuntimeError, match="interrupted"):
        with slots.managed_work("validate"):
            (entry,) = slots.read_managed_activity(tmp_path, "test-attempt", [os.getpid()])
            assert entry["state"] == "started"
            assert entry["local"] is False and entry["wait_seconds"] == 0
            raise RuntimeError("interrupted")
    assert dict(os.environ) == before
    assert not slots.read_managed_activity(tmp_path, "test-attempt", [os.getpid()])
    assert [r["event"] for r in _journal(tmp_path)] == ["started", "finished"]


def test_managed_threads_share_a_package_without_changing_environment(tmp_path, monkeypatch):
    monkeypatch.setenv(slots.MANAGED_PACKAGE_ENV, str(tmp_path))
    monkeypatch.setenv(slots.MANAGED_ATTEMPT_ENV, "test-attempt")
    before = dict(os.environ)
    barrier = threading.Barrier(5, timeout=5)
    release = threading.Event()

    def convert(page):
        with slots.managed_work("ocr", page, local=True):
            assert dict(os.environ) == before
            barrier.wait()
            assert release.wait(timeout=5)

    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(convert, page) for page in range(1, 5)]
        try:
            barrier.wait()
            active = slots.read_managed_activity(tmp_path, "test-attempt", [os.getpid()])
            assert {entry["page"] for entry in active if entry["state"] == "started"} == {1, 2, 3, 4}
        finally:
            release.set()
        for future in futures:
            future.result()
    assert dict(os.environ) == before
    assert not slots.read_managed_activity(tmp_path, "test-attempt", [os.getpid()])
    journal = _journal(tmp_path)
    for page in range(1, 5):
        actual_work = [entry for entry in journal if entry["page"] == page and entry["event"] != "waiting"]
        assert [entry["event"] for entry in actual_work] == ["started", "finished"]
        assert len({entry["work_id"] for entry in actual_work}) == 1


def _local_queue() -> Path:
    return slots.slot_lock_path(slots.LOCAL_PDF_SLOT).with_suffix(".queue")


def _tickets() -> set[Path]:
    return set(_local_queue().glob("*.ticket"))


_WAITER = r"""
import sys
from adapters import pdf_resource_slots as slots

mode = sys.argv[1]

class Cancelled(Exception):
    pass

def on_wait():
    print('queued', flush=True)
    if mode in {'pause', 'cancel', 'sigkill'}:
        assert sys.stdin.readline() == 'continue\n'
    if mode == 'cancel':
        raise Cancelled

try:
    with slots.acquire_local_pdf_slot(
        purpose=mode, on_wait=on_wait, timeout_seconds=1 if mode == 'timeout' else 12,
    ):
        print('acquired', flush=True)
        assert sys.stdin.readline() == 'release\n'
except Cancelled:
    print('cancelled', flush=True)
except slots.ResourceSlotBusy:
    print('busy', flush=True)
"""


@contextmanager
def _waiter(mode: str):
    env = os.environ.copy()
    env.pop(slots.SLOT_ENV_VARS[slots.LOCAL_PDF_SLOT], None)
    with subprocess.Popen(
        [sys.executable, "-c", _WAITER, mode],
        cwd=Path(__file__).resolve().parents[1],
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        bufsize=0,
    ) as process:
        try:
            yield process
        finally:
            if process.poll() is None:
                process.kill()


def _expect(process: subprocess.Popen, line: bytes) -> None:
    assert process.stdout is not None
    assert select.select([process.stdout], [], [], 5)[0], line
    assert process.stdout.readline() == line + b"\n"


def _send(process: subprocess.Popen, line: bytes) -> None:
    assert process.stdin is not None
    process.stdin.write(line + b"\n")


def _finish(process: subprocess.Popen) -> None:
    _expect(process, b"acquired")
    _send(process, b"release")
    assert process.wait(timeout=5) == 0


def test_queued_arrival_precedes_immediate_reacquisition():
    with ExitStack() as children, ExitStack() as holder:
        holder.enter_context(slots.acquire_local_pdf_slot(purpose="initial-owner"))
        first = children.enter_context(_waiter("pause"))
        _expect(first, b"queued")
        assert len(_tickets()) == 1
        second = children.enter_context(_waiter("pause"))
        _expect(second, b"queued")
        assert len(_tickets()) == 2
        holder.close()

        # Both waiters are paused. The previous holder would take the free
        # flock immediately if it ignored the admission queue.
        with pytest.raises(slots.ResourceSlotBusy):
            with slots.acquire_local_pdf_slot(purpose="initial-owner", blocking=False):
                pytest.fail("the previous holder barged ahead of the queue")
        assert len(_tickets()) == 2
        reacquirer = children.enter_context(_waiter("pause"))
        _expect(reacquirer, b"queued")
        assert len(_tickets()) == 3
        _send(reacquirer, b"continue")
        _send(second, b"continue")
        _send(first, b"continue")
        _finish(first)
        _finish(second)
        _finish(reacquirer)
    assert not _tickets()


def test_nonblocking_local_contender_does_not_wait_at_gate():
    queue = _local_queue()
    queue.mkdir(parents=True)
    with (queue / "gate.lock").open("w+b") as gate:
        fcntl.flock(gate, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(slots.ResourceSlotBusy):
            with slots.acquire_local_pdf_slot(purpose="busy-gate", blocking=False):
                pytest.fail("the contender bypassed the gate")
    assert not _tickets()


@pytest.mark.parametrize("mode", ["cancel", "timeout", "sigkill"])
def test_abandoned_head_does_not_block_follower(mode: str):
    path = slots.slot_lock_path(slots.LOCAL_PDF_SLOT)
    path.parent.mkdir()
    with path.open("a+b") as legacy, ExitStack() as children:
        fcntl.flock(legacy, fcntl.LOCK_EX | fcntl.LOCK_NB)
        inode = path.stat().st_ino
        with _waiter(mode) as head:
            _expect(head, b"queued")
            (head_ticket,) = _tickets()
            if mode != "timeout":
                follower = children.enter_context(_waiter("pause"))
                _expect(follower, b"queued")
                assert len(_tickets()) == 2
            if mode == "cancel":
                _send(head, b"continue")
                _expect(head, b"cancelled")
                assert head.wait(timeout=5) == 0
                assert not head_ticket.exists()
            elif mode == "timeout":
                _expect(head, b"busy")
                assert head.wait(timeout=5) == 0
                assert not head_ticket.exists()
            else:
                head.kill()
                assert head.wait(timeout=5) == -signal.SIGKILL
                assert head_ticket.exists()

        if mode == "timeout":
            follower = children.enter_context(_waiter("pause"))
            _expect(follower, b"queued")
            assert len(_tickets()) == 1

        fcntl.flock(legacy, fcntl.LOCK_UN)
        _send(follower, b"continue")
        _expect(follower, b"acquired")
        assert path.stat().st_ino == inode
        assert not head_ticket.exists()
        with pytest.raises(BlockingIOError):
            fcntl.flock(legacy, fcntl.LOCK_EX | fcntl.LOCK_NB)
        _send(follower, b"release")
        assert follower.wait(timeout=5) == 0
    assert not _tickets()
