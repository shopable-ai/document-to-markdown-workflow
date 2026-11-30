#!/usr/bin/env python3
"""Machine-wide PDF resource slots and managed collection work evidence.

Legacy local conversions queue for an exclusive lock. Managed page work
shares that lock while holding one of four independent page slots. Visual
requests use a separate singleton slot.
"""

from __future__ import annotations

from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import datetime, timezone
import errno
import fcntl
from functools import wraps
import json
import os
from pathlib import Path
import stat
import tempfile
import threading
import time
from typing import Any, Callable, Iterable, Iterator, TypeVar
import uuid


LOCAL_PDF_SLOT = "local-pdf"
VISUAL_MODEL_SLOT = "visual-model"
SLOTS = {LOCAL_PDF_SLOT, VISUAL_MODEL_SLOT}
SLOT_ROOT_ENV = "WORKFLOW_PDF_RESOURCE_SLOT_ROOT"
MANAGED_ATTEMPT_ENV = "WORKFLOW_PDF_MANAGED_ATTEMPT"
MANAGED_PACKAGE_ENV = "WORKFLOW_PDF_MANAGED_PACKAGE"
MANAGED_LOCAL_CHILD_ENV = "WORKFLOW_PDF_MANAGED_LOCAL_CHILD"
MANAGED_PAGE_JOBS_ENV = "WORKFLOW_PDF_MANAGED_PAGE_JOBS"
LOCAL_PAGE_CAPACITY = 4
EXPERIMENT_VARIANT_ENV = "WORKFLOW_PDF_EXPERIMENT_VARIANT"
_EXPERIMENT_FDS_ENV = "WORKFLOW_PDF_EXPERIMENT_LEASE_FDS"
_MANAGED_ACTIVITY_DIR = Path("evidence/collection-activity")
MANAGED_ACTIVITY_JOURNAL = Path("reports/local-page-activity.jsonl")
COLLECTION_TIMING_JOURNAL = Path(".collection-attempts/timing.jsonl")
HYBRID_LOCAL_WAIT_RECORD = Path("evidence/local-pdf-slot-wait.json")
SLOT_ENV_VARS = {
    LOCAL_PDF_SLOT: "WORKFLOW_PDF_LOCAL_SLOT_OWNER",
    VISUAL_MODEL_SLOT: "WORKFLOW_PDF_VISUAL_SLOT_OWNER",
}

_thread_state = threading.local()
_ReturnT = TypeVar("_ReturnT")
_POLL_SECONDS = 0.1


class ResourceSlotBusy(RuntimeError):
    """Raised when a requested machine-wide slot is already occupied."""


class ExperimentAdmissionError(RuntimeError):
    """An offline experiment cannot prove its isolation."""


@dataclass(frozen=True)
class ResourceSlotLease:
    slot: str
    token: str
    inherited: bool
    lock_path: Path
    owner_pid: int
    purpose: str
    slot_number: int
    capacity: int


def machine_slot_root() -> Path:
    return Path.home() / ".codex" / "resource-slots" / "pdf-markdown"


def production_collection_root() -> Path:
    return Path.home() / "Downloads" / "ebook-markdown" / "conversions"


def slot_root() -> Path:
    configured = os.environ.get(SLOT_ROOT_ENV)
    if configured:
        return Path(configured).expanduser().resolve()
    return machine_slot_root()


def _experiment_lock_paths() -> tuple[Path, Path]:
    return (production_collection_root() / ".pdf-collection-queue.lock",
            machine_slot_root() / "local-pdf.lock")


def _open_existing_lock(path: Path) -> int:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or not os.path.samestat(info, path.stat()):
            raise ExperimentAdmissionError(f"not the existing regular lock: {path}")
    except BaseException:
        os.close(fd)
        raise
    return fd


def _experiment_lease() -> tuple[dict[str, Any], tuple[int, ...]] | None:
    variant = os.environ.get(EXPERIMENT_VARIANT_ENV)
    raw = os.environ.get(_EXPERIMENT_FDS_ENV)
    if variant is None and raw is None:
        return None
    try:
        if variant not in {"A", "B", "C"} or SLOT_ROOT_ENV in os.environ or raw is None:
            raise ValueError("variant, descriptor list or slot namespace is invalid")
        fds = tuple(int(item) for item in raw.split(","))
        if len(fds) != 3 or len(set(fds)) != 3 or min(fds) < 3:
            raise ValueError("expected three distinct lease descriptors")
        receipt = json.loads(os.pread(fds[2], 16384, 0))
        if (receipt["fds"] != list(fds[:2]) or receipt["variant"] != variant
                or type(receipt["slots"]) is not int or receipt["slots"] not in (4, 5)):
            raise ValueError("lease does not match the selected arm")
        for fd, path in zip(fds[:2], _experiment_lock_paths()):
            probe = _open_existing_lock(path)
            try:
                if not os.path.samestat(os.fstat(fd), os.fstat(probe)):
                    raise ValueError(f"lease descriptor does not refer to {path}")
                if fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE != os.O_RDONLY:
                    raise ValueError(f"lease descriptor must be read-only: {path}")
                try:
                    fcntl.flock(probe, fcntl.LOCK_SH | fcntl.LOCK_NB)
                except BlockingIOError:
                    pass
                else:
                    raise ValueError(f"exclusive lease is missing: {path}")
                # An independent fd for the same inode fails here. Reasserting
                # the inherited flock is idempotent on the shared description.
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            finally:
                os.close(probe)
        return receipt, fds
    except (OSError, TypeError, ValueError, KeyError) as exc:
        raise ExperimentAdmissionError(f"invalid offline PDF experiment lease: {exc}") from exc


@contextmanager
def offline_experiment_lease(*, slots: int, variant: str, batch_root: Path) -> Iterator[None]:
    """Reserve both real locks in the supervisor; never write their contents."""
    if slots not in (4, 5) or type(slots) is not int or variant not in {"A", "B", "C"}:
        raise ExperimentAdmissionError("expected slots 4 or 5 and variant A, B or C")
    if EXPERIMENT_VARIANT_ENV in os.environ or _EXPERIMENT_FDS_ENV in os.environ:
        raise ExperimentAdmissionError("offline experiments cannot be nested")
    locks: list[int] = []
    try:
        for path in _experiment_lock_paths():
            try:
                fd = _open_existing_lock(path)
                locks.append(fd)
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise ExperimentAdmissionError(f"cannot reserve existing lock {path}: {exc}") from exc
        with tempfile.TemporaryFile() as receipt:
            receipt.write(json.dumps({"fds": locks, "variant": variant, "slots": slots,
                                      "batch_root": str(batch_root.resolve()),
                                      "supervisor_pid": os.getpid()}).encode())
            receipt.flush()
            alternate_root = os.environ.pop(SLOT_ROOT_ENV, None)
            os.environ[EXPERIMENT_VARIANT_ENV] = variant
            os.environ[_EXPERIMENT_FDS_ENV] = ",".join(map(str, (*locks, receipt.fileno())))
            try:
                yield
            finally:
                os.environ.pop(EXPERIMENT_VARIANT_ENV, None)
                os.environ.pop(_EXPERIMENT_FDS_ENV, None)
                if alternate_root is not None:
                    os.environ[SLOT_ROOT_ENV] = alternate_root
    finally:
        # Close, never explicitly unlock: surviving children keep both locks.
        for fd in reversed(locks):
            os.close(fd)


def experiment_variant() -> str | None:
    lease = _experiment_lease()
    return lease[0]["variant"] if lease else None


def experiment_pass_fds() -> tuple[int, ...]:
    lease = _experiment_lease()
    return lease[1] if lease else ()


def experiment_batch_root() -> Path | None:
    lease = _experiment_lease()
    return Path(lease[0]["batch_root"]) if lease else None


def local_page_capacity() -> int:
    lease = _experiment_lease()
    return lease[0]["slots"] if lease else LOCAL_PAGE_CAPACITY


def resource_slot_capacity(slot: str) -> int:
    if slot in SLOTS:
        return 1
    raise ValueError(f"unknown PDF resource slot: {slot}")


def resource_policy_summary() -> dict[str, Any]:
    return {
        "local_pdf_capacity": 1,
        "local_page_capacity": local_page_capacity(),
        "visual_model_capacity": 1,
        "policy": "fixed-singleton-slots",
    }


def slot_lock_path(slot: str, slot_number: int = 1) -> Path:
    if slot not in SLOTS:
        raise ValueError(f"unknown PDF resource slot: {slot}")
    capacity = resource_slot_capacity(slot)
    if not 1 <= slot_number <= capacity:
        raise ValueError(
            f"slot number must be from 1 to {capacity} for {slot}: {slot_number}"
        )
    # Preserve the legacy inode path used for exclusive/shared coordination.
    suffix = "" if slot_number == 1 else f"-{slot_number:02d}"
    return slot_root() / f"{slot}{suffix}.lock"


def slot_lock_paths(slot: str) -> list[Path]:
    return [
        slot_lock_path(slot, slot_number)
        for slot_number in range(1, resource_slot_capacity(slot) + 1)
    ]


def _thread_tokens() -> dict[str, str]:
    tokens = getattr(_thread_state, "tokens", None)
    if tokens is None:
        tokens = {}
        _thread_state.tokens = tokens
    return tokens


def _read_metadata(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _owner_from_environment(slot: str) -> dict[str, Any]:
    raw = os.environ.get(SLOT_ENV_VARS[slot])
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


def _pid_is_running(pid: int) -> bool:
    if pid < 1:
        return False
    try:
        os.kill(pid, 0)
    except OSError as exc:
        return exc.errno == errno.EPERM
    return True


def _lock_is_held(path: Path) -> bool:
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)


def _inherited_owner(slot: str) -> tuple[dict[str, Any], Path] | None:
    owner = None
    if slot == VISUAL_MODEL_SLOT:
        owner = getattr(_thread_state, "managed_visual_owner", None)
    if owner is None:
        owner = _owner_from_environment(slot)
    token = owner.get("token")
    owner_pid = owner.get("owner_pid")
    if not isinstance(token, str) or not token or not isinstance(owner_pid, int):
        return None
    slot_number = owner.get("slot_number", 1)
    if not isinstance(slot_number, int) or slot_number < 1:
        return None
    try:
        path = slot_lock_path(slot, slot_number)
    except ValueError:
        return None
    if owner_pid == os.getpid():
        return (owner, path) if _thread_tokens().get(slot) == token else None
    metadata = _read_metadata(path)
    if (
        metadata.get("status") == "held"
        and metadata.get("token") == token
        and metadata.get("owner_pid") == owner_pid
        and _pid_is_running(owner_pid)
        and _lock_is_held(path)
    ):
        return owner, path
    return None


def _write_metadata(fd: int, value: dict[str, Any]) -> None:
    payload = (json.dumps(value, ensure_ascii=False, sort_keys=True) + "\n").encode(
        "utf-8"
    )
    os.lseek(fd, 0, os.SEEK_SET)
    os.ftruncate(fd, 0)
    os.write(fd, payload)
    os.fsync(fd)


def _busy_message(slot: str, paths: list[Path]) -> str:
    owners = []
    for path in paths:
        owner = _read_metadata(path)
        if owner:
            owners.append(
                f"{owner.get('slot_number', 1)}/{len(paths)}"
                f" pid={owner.get('owner_pid')}"
                f" purpose={owner.get('purpose')}"
                f" acquired_at={owner.get('acquired_at')}"
            )
    detail = f" owners=[{'; '.join(owners)}]" if owners else ""
    return f"PDF resource slot pool is busy: {slot} capacity={len(paths)}.{detail}"


def _try_acquire_path(paths: list[Path]) -> tuple[int, Path, int] | None:
    for slot_number, path in enumerate(paths, 1):
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            continue
        except BaseException:
            os.close(fd)
            raise
        return fd, path, slot_number
    return None


def _try_lock(fd: int) -> bool:
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def _first_live_ticket(tickets: list[Path], own_ticket: Path | None) -> Path | None:
    # Only the gate holder creates or reclaims tickets. A live waiter may
    # independently unlink its own ticket while still holding its ticket lock.
    for path in tickets:
        if path == own_ticket:
            return path
        try:
            fd = os.open(path, os.O_RDWR)
        except FileNotFoundError:
            continue
        try:
            if not _try_lock(fd):
                return path
            path.unlink(missing_ok=True)
        finally:
            os.close(fd)
    return None


@contextmanager
def _slot_attempts(
    slot: str, paths: list[Path], blocking: bool
) -> Iterator[Callable[[], tuple[int, Path, int] | None]]:
    if slot != LOCAL_PDF_SLOT:
        yield lambda: _try_acquire_path(paths)
        return

    queue = paths[0].with_suffix(".queue")
    queue.mkdir(exist_ok=True, mode=0o700)
    gate_fd = os.open(queue / "gate.lock", os.O_RDWR | os.O_CREAT, 0o600)
    ticket: Path | None = None
    ticket_fd: int | None = None

    def attempt() -> tuple[int, Path, int] | None:
        nonlocal ticket, ticket_fd
        if not _try_lock(gate_fd):
            return None
        try:
            tickets = sorted(
                (path for path in queue.iterdir() if path.suffix == ".ticket"),
                key=lambda path: int(path.stem),
            )
            head = _first_live_ticket(tickets, ticket)
            if head is None or head == ticket:
                acquired = _try_acquire_path(paths)
                if acquired is not None:
                    return acquired
            if blocking and ticket is None:
                number = int(tickets[-1].stem) + 1 if tickets else 1
                path = queue / f"{number}.ticket"
                ticket_fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
                ticket = path
                # The file is new and readers must hold the gate to inspect it.
                if not _try_lock(ticket_fd):
                    raise RuntimeError(f"new PDF resource ticket already locked: {path}")
            return None
        finally:
            fcntl.flock(gate_fd, fcntl.LOCK_UN)

    try:
        yield attempt
    finally:
        try:
            if ticket is not None:
                ticket.unlink(missing_ok=True)
        finally:
            try:
                if ticket_fd is not None:
                    os.close(ticket_fd)
            finally:
                os.close(gate_fd)


def managed_attempt() -> tuple[str, Path] | None:
    """Return the caller's attempt ID and absolute package path, if paired."""

    attempt = os.environ.get(MANAGED_ATTEMPT_ENV)
    package = Path(os.environ.get(MANAGED_PACKAGE_ENV, ""))
    if (lease := _experiment_lease()) is not None:
        root = Path(lease[0]["batch_root"])
        if attempt and attempt.strip() and package.is_absolute() and package.resolve().parent == root:
            return attempt, package
        if os.getpid() != lease[0]["supervisor_pid"] or attempt is not None or MANAGED_PACKAGE_ENV in os.environ:
            raise ExperimentAdmissionError("experiment conversion must carry a managed package under its arm root")
        return None
    if attempt and attempt.strip() and package.is_absolute():
        return attempt, package
    return None


def managed_page_jobs() -> int:
    if managed_attempt() is None:
        return 1
    return min(local_page_capacity(), max(1, int(os.environ.get(MANAGED_PAGE_JOBS_ENV, "1"))))


def _append_activity(path: Path, entry: dict[str, Any]) -> None:
    payload = (json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    # A single append write prevents interleaving between page processes.
    with path.open("ab", buffering=0) as stream:
        if stream.write(payload) != len(payload):
            raise OSError(errno.EIO, "short write to managed PDF activity journal", path)


def _timing_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def _timing_note(path: Path, entry: dict[str, Any]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        _append_activity(path, {"event": "note", "timestamp": _timing_timestamp(), **entry})
    except OSError:
        # Observational receipts must not replace the workflow's disk pause or errors.
        pass


def managed_note(phase: str, page: int | None = None, **details: Any) -> None:
    """Append an observation at a real checkpoint, without acquiring resources."""
    if (managed := managed_attempt()) is not None:
        attempt, package = managed
        _timing_note(package / MANAGED_ACTIVITY_JOURNAL, {
            "phase": phase, "page": page, "attempt": attempt, "details": details,
        })


def collection_timing_note(
    batch_root: Path, phase: str, source: str, attempt: str, **details: Any,
) -> None:
    """Record batch supervisor timing without writing inside an unowned package."""
    _timing_note(batch_root / COLLECTION_TIMING_JOURNAL, {
        "phase": phase, "source_path": source, "attempt": attempt, "details": details,
    })


@contextmanager
def _managed_local_page(on_wait: Callable[[], None]) -> Iterator[int]:
    lease = _experiment_lease()
    legacy = slot_lock_path(LOCAL_PDF_SLOT)
    legacy.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    paths = [
        legacy.with_name(f"local-page-{i:02d}.lock")
        for i in range(1, (lease[0]["slots"] if lease else LOCAL_PAGE_CAPACITY) + 1)
    ]
    if lease:
        waited = False
        while (acquired := _try_acquire_path(paths)) is None:
            if not waited:
                on_wait()
                waited = True
            time.sleep(_POLL_SECONDS)
        try:
            yield acquired[2]
        finally:
            os.close(acquired[0])
        return
    queue = legacy.with_suffix(".queue")
    queue.mkdir(exist_ok=True, mode=0o700)
    gate_fd = os.open(queue / "gate.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        legacy_fd = os.open(legacy, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            waited = False
            while True:
                acquired = None
                if _try_lock(gate_fd):
                    try:
                        # Let queued exclusive work drain the active pages.
                        if _first_live_ticket(list(queue.glob("*.ticket")), None) is None:
                            try:
                                fcntl.flock(legacy_fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
                            except BlockingIOError:
                                pass
                            else:
                                acquired = _try_acquire_path(paths)
                                if acquired is None:
                                    fcntl.flock(legacy_fd, fcntl.LOCK_UN)
                    finally:
                        fcntl.flock(gate_fd, fcntl.LOCK_UN)
                if acquired is not None:
                    break
                if not waited:
                    on_wait()
                    waited = True
                time.sleep(_POLL_SECONDS)
            try:
                yield acquired[2]
            finally:
                os.close(acquired[0])
        finally:
            os.close(legacy_fd)
    finally:
        os.close(gate_fd)


@contextmanager
def managed_work(
    phase: str, page: int | None = None, *, local: bool = False, visual: bool = False,
    optional: bool = False,
) -> Iterator[None]:
    """Record actual managed work, optionally claiming one local or visual slot."""

    if local and visual:
        raise ValueError("managed PDF work cannot hold local and visual slots together")
    if optional and (local or visual):
        raise ValueError("optional timing cannot claim a resource")
    managed = managed_attempt()
    if managed is None:
        yield
        return

    attempt, package = managed
    work_id = uuid.uuid4().hex
    current = package / _MANAGED_ACTIVITY_DIR / f"{work_id}.json"
    staging = current.with_suffix(".tmp")
    journal = package / MANAGED_ACTIVITY_JOURNAL
    try:
        current.parent.mkdir(parents=True, exist_ok=True)
        journal.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        if not optional:
            raise
        yield
        return
    requested = time.monotonic()
    started: float | None = None
    outcome = None
    local_slot = None

    def record(event: str) -> None:
        now = time.monotonic()
        elapsed = now - started if event == "finished" and started is not None else 0.0
        entry = {
            "event": event,
            "phase": phase,
            "page": page,
            "local": local,
            "visual": visual,
            "timestamp": _timing_timestamp(),
            "attempt": attempt,
            "wait_seconds": ((started if started is not None else now) - requested)
            if local or visual else 0.0,
            "elapsed_seconds": elapsed,
            "work_id": work_id,
            "pid": os.getpid(),
            **({"local_slot": local_slot} if local_slot is not None else {}),
            **({"outcome": outcome} if event == "finished" else {}),
        }
        try:
            _append_activity(journal, entry)
            if event != "finished":
                staging.write_text(json.dumps({**entry, "state": event}) + "\n", encoding="utf-8")
                staging.replace(current)
        except OSError:
            if not optional:
                raise

    def remove(path: Path) -> None:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            if not optional:
                raise

    def on_wait() -> None:
        record("waiting")

    resource = nullcontext()
    if local:
        resource = _managed_local_page(on_wait)
    elif visual:
        resource = acquire_resource_slot(
            VISUAL_MODEL_SLOT, purpose=phase, on_wait=on_wait, _publish_env=False
        )
    try:
        with resource as claimed:
            if local and EXPERIMENT_VARIANT_ENV in os.environ:
                local_slot = claimed
            started = time.monotonic()
            record("started")
            try:
                yield
                outcome = "returned"
            except BaseException:
                outcome = "raised"
                raise
            finally:
                remove(current)
                record("finished")
    finally:
        remove(current)
        remove(staging)


def read_managed_activity(
    package: str | Path, attempt: str, live_pids: Iterable[int]
) -> list[dict[str, Any]]:
    """Read a best-effort snapshot of current work by live attempt members."""

    pids = set(live_pids)
    if not attempt or not pids:
        return []
    records = []
    for path in sorted((Path(package) / _MANAGED_ACTIVITY_DIR).glob("*.json")):
        entry = _read_metadata(path)
        pid = entry.get("pid")
        if (
            type(pid) is int and pid in pids and pid > 0
            and entry.get("attempt") == attempt
            and entry.get("work_id") == path.stem
            and entry.get("state") in ("waiting", "started")
            and entry.get("event") == entry["state"]
        ):
            records.append(entry)
    return records


@contextmanager
def acquire_resource_slot(
    slot: str,
    *,
    purpose: str,
    blocking: bool = True,
    timeout_seconds: float | None = None,
    on_wait: Callable[[], None] | None = None,
    _publish_env: bool = True,
) -> Iterator[ResourceSlotLease]:
    """Acquire one machine-wide slot, or inherit the active parent lease."""

    paths = slot_lock_paths(slot)
    paths[0].parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    inherited = _inherited_owner(slot)
    if inherited:
        inherited_owner, inherited_path = inherited
        yield ResourceSlotLease(
            slot=slot,
            token=str(inherited_owner["token"]),
            inherited=True,
            lock_path=inherited_path,
            owner_pid=int(inherited_owner["owner_pid"]),
            purpose=purpose,
            slot_number=int(inherited_owner.get("slot_number", 1)),
            capacity=int(inherited_owner.get("capacity", len(paths))),
        )
        return

    fd: int | None = None
    path: Path | None = None
    slot_number: int | None = None
    started = time.monotonic()
    try:
        with _slot_attempts(slot, paths, blocking) as try_acquire:
            while True:
                attempt = try_acquire()
                if attempt is not None:
                    fd, path, slot_number = attempt
                    break
                if not blocking or (
                    timeout_seconds is not None
                    and time.monotonic() - started >= timeout_seconds
                ):
                    raise ResourceSlotBusy(_busy_message(slot, paths))
                if on_wait is not None:
                    on_wait()
                    on_wait = None
                delay = _POLL_SECONDS
                if slot == LOCAL_PDF_SLOT and timeout_seconds is not None:
                    remaining = started + timeout_seconds - time.monotonic()
                    delay = min(delay, remaining)
                    if delay > 0:
                        time.sleep(delay)
                    if time.monotonic() - started >= timeout_seconds:
                        raise ResourceSlotBusy(_busy_message(slot, paths))
                else:
                    time.sleep(delay)

        assert fd is not None and path is not None and slot_number is not None
        token = uuid.uuid4().hex
        owner = {
            "status": "held",
            "slot": slot,
            "token": token,
            "owner_pid": os.getpid(),
            "thread_id": threading.get_ident(),
            "purpose": purpose,
            "slot_number": slot_number,
            "capacity": len(paths),
            "acquired_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        _write_metadata(fd, owner)
        env_name = SLOT_ENV_VARS[slot]
        previous_env = os.environ.get(env_name)
        previous_thread_token = _thread_tokens().get(slot)
        if _publish_env:
            os.environ[env_name] = json.dumps(
                owner, ensure_ascii=False, separators=(",", ":")
            )
        else:
            _thread_state.managed_visual_owner = owner
        _thread_tokens()[slot] = token
        try:
            yield ResourceSlotLease(
                slot=slot,
                token=token,
                inherited=False,
                lock_path=path,
                owner_pid=os.getpid(),
                purpose=purpose,
                slot_number=slot_number,
                capacity=len(paths),
            )
        finally:
            if previous_thread_token is None:
                _thread_tokens().pop(slot, None)
            else:
                _thread_tokens()[slot] = previous_thread_token
            if not _publish_env:
                del _thread_state.managed_visual_owner
            elif previous_env is None:
                os.environ.pop(env_name, None)
            else:
                os.environ[env_name] = previous_env
            released = dict(owner)
            released.update(
                status="released",
                released_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            )
            _write_metadata(fd, released)
    finally:
        if fd is not None:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)


def acquire_local_pdf_slot(
    *, purpose: str, blocking: bool = True, timeout_seconds: float | None = None,
    on_wait: Callable[[], None] | None = None,
):
    if os.environ.get(MANAGED_LOCAL_CHILD_ENV) == "1" and managed_attempt() is not None:
        return nullcontext()
    if _experiment_lease() is not None:
        raise ExperimentAdmissionError("experiment local work requires managed page admission")
    return acquire_resource_slot(
        LOCAL_PDF_SLOT,
        purpose=purpose,
        blocking=blocking,
        timeout_seconds=timeout_seconds,
        on_wait=on_wait,
    )


def acquire_visual_model_slot(
    *, purpose: str, blocking: bool = True, timeout_seconds: float | None = None
):
    return acquire_resource_slot(
        VISUAL_MODEL_SLOT,
        purpose=purpose,
        blocking=blocking,
        timeout_seconds=timeout_seconds,
    )


def uses_local_pdf_slot(purpose: str, *, managed_bypass: bool = False):
    """Use the legacy lock unless an opted-in managed caller owns admission."""

    def decorate(function: Callable[..., _ReturnT]) -> Callable[..., _ReturnT]:
        @wraps(function)
        def wrapped(*args: Any, **kwargs: Any) -> _ReturnT:
            if managed_bypass and managed_attempt() is not None:
                return function(*args, **kwargs)
            with acquire_local_pdf_slot(purpose=purpose):
                return function(*args, **kwargs)

        return wrapped

    return decorate


def uses_visual_model_slot(purpose: str):
    """Decorate one real visual-model request boundary."""

    def decorate(function: Callable[..., _ReturnT]) -> Callable[..., _ReturnT]:
        @wraps(function)
        def wrapped(*args: Any, **kwargs: Any) -> _ReturnT:
            with acquire_visual_model_slot(purpose=purpose):
                return function(*args, **kwargs)

        return wrapped

    return decorate
