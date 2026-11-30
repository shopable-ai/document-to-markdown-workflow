from __future__ import annotations

from argparse import Namespace
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
from threading import Barrier, Lock
import time

import pytest

from adapters import pdf_isolated_benchmark as bench, pdf_resource_slots as slots


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    production = tmp_path / "production" / "conversions"
    machine = tmp_path / "machine"
    task = tmp_path / "background" / bench.PRODUCTION_RUN_ID
    for directory in (production / "hybrid", machine, task):
        directory.mkdir(parents=True)
    monkeypatch.setattr(slots, "production_collection_root", lambda: production)
    monkeypatch.setattr(slots, "machine_slot_root", lambda: machine)
    monkeypatch.setattr(bench, "_production_task_root", lambda: task)
    monkeypatch.setenv(slots.SLOT_ROOT_ENV, str(tmp_path / "alternate"))
    for path in slots._experiment_lock_paths():
        path.write_bytes(b"original lock metadata\n")
    return production, machine, task


@contextmanager
def held(path):
    with path.open("rb") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


@pytest.mark.parametrize("busy_index", (0, 1))
def test_busy_lock_refuses_without_modifying_metadata(sandbox, tmp_path, busy_index):
    paths = slots._experiment_lock_paths()
    with held(paths[busy_index]):
        with pytest.raises(slots.ExperimentAdmissionError, match="cannot reserve"):
            with slots.offline_experiment_lease(slots=5, variant="A", batch_root=tmp_path / "arm"):
                pytest.fail("busy lock was bypassed")
    for path in paths:
        with held(path):
            assert path.read_bytes() == b"original lock metadata\n"
    assert not slots.experiment_pass_fds()


def test_variant_and_capacity_require_validated_lease(sandbox, tmp_path, monkeypatch):
    with slots.offline_experiment_lease(slots=5, variant="A", batch_root=tmp_path / "arm"):
        assert slots.SLOT_ROOT_ENV not in os.environ
        assert slots.local_page_capacity() == 5
        assert slots.experiment_variant() == "A"
        for name, value in ((slots.EXPERIMENT_VARIANT_ENV, "B"),
                            (slots._EXPERIMENT_FDS_ENV, "30,31,32"),
                            (slots.SLOT_ROOT_ENV, str(sandbox[1]))):
            with monkeypatch.context() as env:
                env.setenv(name, value)
                with pytest.raises(slots.ExperimentAdmissionError):
                    slots.experiment_variant()
    assert slots.local_page_capacity() == 4
    assert slots.slot_root() == tmp_path / "alternate"


def test_child_needs_descriptors_and_keeps_both_locks_after_parent_closes(sandbox, tmp_path):
    script = """
import sys
from pathlib import Path
from adapters import pdf_resource_slots as slots
slots.production_collection_root = lambda: Path(sys.argv[1])
slots.machine_slot_root = lambda: Path(sys.argv[2])
print(slots.experiment_variant(), flush=True)
sys.stdin.read()
"""
    command = [sys.executable, "-B", "-c", script, *map(str, sandbox[:2])]
    child = None
    try:
        with slots.offline_experiment_lease(slots=5, variant="A", batch_root=tmp_path / "arm"):
            refused = subprocess.run(command, input="", text=True, capture_output=True, timeout=5)
            assert refused.returncode and "invalid offline PDF experiment lease" in refused.stderr
            child = subprocess.Popen(command, stdin=subprocess.PIPE, text=True, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, pass_fds=slots.experiment_pass_fds())
        for path in slots._experiment_lock_paths():
            with pytest.raises(BlockingIOError), held(path):
                pytest.fail("child failed to retain an inherited lock")
        stdout, stderr = child.communicate("", timeout=5)
        assert (child.returncode, stdout.strip(), stderr) == (0, "A", "")
    finally:
        if child is not None and child.poll() is None:
            child.kill()
            child.communicate(timeout=5)
    for path in slots._experiment_lock_paths():
        with held(path):
            assert path.read_bytes() == b"original lock metadata\n"


@pytest.mark.parametrize("capacity,books,control", ((4, 6, None), (5, 6, None), (5, 1, None), (4, 1, 1)))
def test_canonical_managed_scheduler(sandbox, tmp_path, monkeypatch, capacity, books, control):
    sources = [tmp_path / f"book{i}.pdf" for i in range(books)]
    for source in sources:
        source.write_text(source.stem)
    entries = bench.batch.entries_from_paths(sources, source_root=None, route="hybrid")
    arm = tmp_path / "output" / "hybrid"
    monkeypatch.setattr(bench.batch, "_preflight_entries", lambda entries: None)
    monkeypatch.setattr(bench.batch, "_active_conversion_processes", lambda *args: [])
    file_limit = min(capacity, books)
    jobs = (control or capacity) if books == 1 else 1
    started = Barrier(file_limit, timeout=5)
    guard = Lock()
    active = peak = count = 0

    def fake(entry, *, local_ocr_jobs, **_):
        nonlocal active, peak, count
        assert slots.experiment_variant() == "A" and local_ocr_jobs == jobs
        with guard:
            active += 1
            peak = max(peak, active)
            count += 1
            first_wave = count <= file_limit
        if first_wave:
            started.wait()
        with guard:
            active -= 1
        return {"status": "needs-review"}

    config = dict(pages="all", evidence_level="compact", batch_size=1, timeout_seconds=5,
                  local_ocr_jobs=control)
    with slots.offline_experiment_lease(slots=capacity, variant="A", batch_root=arm):
        code, result = bench.batch.run_batch(entries, batch_root=arm, origin={}, config=config, executor=fake)
        with pytest.raises(slots.ExperimentAdmissionError):
            bench.batch.run_batch(entries, batch_root=tmp_path / "wrong", origin={}, config=config, executor=fake)
    manifest = json.loads(Path(result["manifest"]).read_text())
    assert code == 1 and count == books and peak == file_limit
    assert manifest["config"]["concurrency"]["pages_per_file_limit"] == jobs
    assert manifest["config"]["machine_resource_policy"]["local_page_capacity"] == capacity


def test_five_real_page_locks_are_journaled_with_fake_work(sandbox, tmp_path, monkeypatch):
    root = tmp_path / "arm"
    package = root / "book"
    monkeypatch.setenv(slots.MANAGED_ATTEMPT_ENV, "fake-attempt")
    monkeypatch.setenv(slots.MANAGED_PACKAGE_ENV, str(package))
    monkeypatch.setenv(slots.MANAGED_PAGE_JOBS_ENV, "10")
    simultaneous = Barrier(5, timeout=5)

    def page(i):
        with slots.managed_work("fake-page", i, local=True):
            simultaneous.wait()

    with slots.offline_experiment_lease(slots=5, variant="A", batch_root=root):
        assert slots.managed_page_jobs() == 5
        with ThreadPoolExecutor(max_workers=5) as pool:
            list(pool.map(page, range(1, 6)))
    journal = [json.loads(line) for line in (package / slots.MANAGED_ACTIVITY_JOURNAL).read_text().splitlines()]
    assert {row["local_slot"] for row in journal if row["event"] == "started"} == set(range(1, 6))
    assert len([row for row in journal if row["event"] == "finished"]) == 5
    assert (sandbox[1] / "local-page-05.lock").is_file()


def test_original_task_probe_refuses_running_and_residual_states(sandbox, monkeypatch):
    production, _, task = sandbox
    state = dict(run_id=bench.PRODUCTION_RUN_ID, task_type="pdf-collection", status="running",
                 run_root=str(production / "hybrid"), output_root=str(production.parent),
                 pid=100, process_group_id=100, worker_token="fake-worker-token", expected_sources=1)
    state_path = task / "progress-current.json"
    state_path.write_text(json.dumps(state))
    with pytest.raises(slots.ExperimentAdmissionError, match="inactive state"):
        bench._verify_production_inactive()
    state.update(status="completed")
    state_path.write_text(json.dumps(state))

    def dead(*args):
        raise ProcessLookupError

    monkeypatch.setattr(bench.os, "kill", dead)
    monkeypatch.setattr(bench.os, "killpg", dead)
    proc = Namespace(stdout=f"{os.getpid()} supervisor\n123 orphan --run-root {production}/hybrid/test\n")
    monkeypatch.setattr(bench.subprocess, "run", lambda *args, **kw: proc)
    with pytest.raises(slots.ExperimentAdmissionError, match="residual production process"):
        bench._verify_production_inactive()
    proc.stdout = f"{os.getpid()} supervisor\n"
    manifest = production / "hybrid" / "manifest.json"
    manifest.write_text(json.dumps({"run_roots": {"source": {"path": str(manifest.parent / "book")}}}))
    assert bench._verify_production_inactive() == state
    assert json.loads(state_path.read_text()) == state


def test_arm_refuses_active_collection_before_creating_output(sandbox, tmp_path, monkeypatch):
    monkeypatch.setattr(bench.sys, "platform", "darwin")
    output = tmp_path / "arm"
    args = Namespace(output_root=output, slots=5, variant="A")
    with held(slots._experiment_lock_paths()[0]):
        with pytest.raises(slots.ExperimentAdmissionError, match="cannot reserve"):
            bench.run_arm(args)
    assert not output.exists()


def test_source_rules_for_long_and_prefetch_experiments(tmp_path, monkeypatch):
    source = tmp_path / "book.pdf"
    source.touch()
    inventory = tmp_path / "sources.txt"
    inventory.write_text(f"{source}\n{source}\n")
    monkeypatch.setattr(bench.batch, "_pdf_page_count", lambda _: 300)
    for variant in ("B", "C"):
        with pytest.raises(ValueError, match="requires one book and --local-ocr-jobs 1"):
            bench._load_sources(inventory, slot_count=4, variant=variant, local_ocr_jobs=None)
    with pytest.raises(ValueError, match="requires variant A"):
        bench._load_sources(inventory, slot_count=5, variant="B", local_ocr_jobs=1)
    assert bench._load_sources(inventory, slot_count=4, variant="C", local_ocr_jobs=1)[1] == [300]
    assert bench._load_sources(inventory, slot_count=5, variant="A", local_ocr_jobs=None)[1] == [300]
    monkeypatch.setattr(bench.batch, "_pdf_page_count", lambda _: 12)
    for variant in ("A", "B", "C"):
        assert bench._load_sources(inventory, slot_count=4, variant=variant, local_ocr_jobs=1)[1] == [12]
    for capacity in (4, 5):
        with pytest.raises(ValueError, match="at least 300 pages"):
            bench._load_sources(inventory, slot_count=capacity, variant="A", local_ocr_jobs=None)


def test_sigterm_drains_graph_groups_and_stops_dispatch(sandbox, tmp_path):
    production, machine, _ = sandbox
    started = tmp_path / "started"
    started.mkdir()
    fake_graph = tmp_path / "fake_graph.py"
    fake_graph.write_text(f"""
import fcntl, os, signal, subprocess, sys, time
from pathlib import Path
for fd in map(int, os.environ[{slots._EXPERIMENT_FDS_ENV!r}].split(',')):
    os.fstat(fd)
leaf = subprocess.Popen([sys.executable, '-B', '-c', 'import time; time.sleep(60)'])
def stop(*_):
    if leaf.wait(timeout=0.75) != -signal.SIGTERM:
        raise RuntimeError('graph descendant was not terminated by the group signal')
    for path in {list(map(str, slots._experiment_lock_paths()))!r}:
        with open(path, 'rb') as contender:
            try:
                fcntl.flock(contender, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                continue
            raise RuntimeError('production lock released before graph exit')
    (Path({str(started)!r}) / f'{{os.getpid()}}.drained').touch()
    raise SystemExit(0)
signal.signal(signal.SIGTERM, stop)
(Path({str(started)!r}) / f'{{os.getpid()}}.pid').touch()
while True:
    time.sleep(.05)
""")
    inventory = tmp_path / "inventory.txt"
    sources = [tmp_path / f"{i}.pdf" for i in range(6)]
    for path in sources:
        path.write_text(path.stem)
    inventory.write_text("\n".join(map(str, sources)))
    for language in ("chi_sim", "eng"):
        (tmp_path / f"{language}.traineddata").write_text("fake model")
    script = f"""
from pathlib import Path
from adapters import pdf_isolated_benchmark as bench
bench.sys.platform = 'darwin'
bench.slots.production_collection_root = lambda: Path({str(production)!r})
bench.slots.machine_slot_root = lambda: Path({str(machine)!r})
bench._verify_production_inactive = lambda: {{}}
bench.batch._pdf_page_count = lambda _: 12
bench.batch._preflight_entries = lambda _: None
bench.batch._active_conversion_processes = lambda *_: []
bench.batch.GRAPH_ADAPTER = Path({str(fake_graph)!r})
raise SystemExit(bench.main(['--slots', '4', '--variant', 'A', '--source-list', {str(inventory)!r},
    '--output-root', {str(tmp_path / 'arm')!r}, '--tessdata-dir', {str(tmp_path)!r}]))
"""
    with subprocess.Popen([sys.executable, "-B", "-c", script], stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True) as supervisor:
        try:
            deadline = time.monotonic() + 8
            while len(list(started.glob("*.pid"))) < 4 and supervisor.poll() is None and time.monotonic() < deadline:
                time.sleep(0.05)
            assert len(list(started.glob("*.pid"))) == 4
            supervisor.send_signal(signal.SIGTERM)
            stdout, stderr = supervisor.communicate(timeout=8)
            assert supervisor.returncode == 143, (stdout, stderr)
            assert json.loads(stdout)["halt_reason"] == "experiment-cancelled"
            assert len(list(started.glob("*.drained"))) == len(list(started.glob("*.pid"))) == 4
            for path in started.glob("*.pid"):
                with pytest.raises(ProcessLookupError):
                    os.killpg(int(path.stem), 0)
        finally:
            if supervisor.poll() is None:
                supervisor.terminate()
                supervisor.communicate(timeout=8)
    for path in slots._experiment_lock_paths():
        with held(path):
            assert path.read_bytes() == b"original lock metadata\n"
