"""One reserved speculative render alongside a serial caller's page pipeline."""

from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from threading import Event, Lock, current_thread
from time import monotonic
from typing import Callable, Generic, Hashable, TypeVar


T = TypeVar("T")
Release = Callable[[], None]


@dataclass(frozen=True)
class RenderRequest:
    # Include source identity, page, render parameters, and attempt where applicable.
    key: Hashable
    pixel_bytes: int
    disk_bytes: int

    def __post_init__(self) -> None:
        if any(type(bound) is not int or bound <= 0 for bound in (self.pixel_bytes, self.disk_bytes)):
            raise ValueError("render bounds must be positive integer bytes")


@dataclass(frozen=True)
class RenderTiming:
    request: RenderRequest
    captured_at: float
    pending_at: float
    started_at: float | None
    finished_at: float | None
    ready_at: float | None
    consumed_at: float | None
    discard_requested_at: float | None
    discarded_at: float | None
    released_at: float | None
    take_wait_seconds: float

    @property
    def phase(self) -> str:
        if self.discarded_at is not None:
            return "discarded"
        if self.discard_requested_at is not None:
            return "draining"
        if self.consumed_at is not None:
            return "consumed"
        if self.ready_at is not None:
            return "ready"
        if self.finished_at is not None:
            return "failed"
        return "pending"

    @property
    def elapsed_seconds(self) -> float:
        end = self.released_at if self.released_at is not None else self.captured_at
        return end - self.pending_at


@dataclass
class _Job(Generic[T]):
    request: RenderRequest
    cancel: Event
    cleanup: Release
    release: Release
    pending_at: float
    future: Future[T] | None = None
    started_at: float | None = None
    finished_at: float | None = None
    ready_at: float | None = None
    consumed_at: float | None = None
    discard_requested_at: float | None = None
    discarded_at: float | None = None
    released_at: float | None = None
    take_wait_seconds: float = 0.0
    cleaned: bool = False


class RenderLease(Generic[T]):
    """The speculative artifact remains reserved while its lease is in use."""

    def __init__(self, owner: RenderLookahead[T], job: _Job[T]) -> None:
        self._owner = owner
        self._job = job

    @property
    def value(self) -> T:
        self._owner._check_owner()
        future = self._job.future
        if future is None:
            raise RuntimeError("render lease has been disposed")
        return future.result()

    def release(self) -> None:
        self._owner._check_owner()
        if self._job.released_at is None:
            self._owner._dispose(self._job)

    def __enter__(self) -> RenderLease[T]:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.release()


class RenderLookahead(Generic[T]):
    """A one-request window; all public operations run on the creating thread.

    Only render runs in the background. It must honor the reserved bounds and
    write only speculative artifacts. The caller owns eligibility, OCR, and
    ordered commits. Reserve returns a release callback, or None without making
    a reservation. Cleanup must cover partial output and be safe to retry, as
    must release. Neither callback may reenter the window. Close waits for the
    render to exit; a renderer that needs prompt cancellation must honor its
    stop event and reap any subprocesses before returning.
    """

    def __init__(
        self,
        *,
        max_pixel_bytes: int,
        max_disk_bytes: int,
        reserve: Callable[[RenderRequest], Release | None],
    ) -> None:
        if any(type(bound) is not int or bound <= 0 for bound in (max_pixel_bytes, max_disk_bytes)):
            raise ValueError("lookahead caps must be positive integer bytes")
        self._max_pixel_bytes = max_pixel_bytes
        self._max_disk_bytes = max_disk_bytes
        self._reserve = reserve
        self._owner = current_thread()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pdf-render-lookahead")
        self._lock = Lock()
        self._job: _Job[T] | None = None
        self._last: RenderTiming | None = None
        self._closed = False

    def _check_owner(self) -> None:
        if current_thread() is not self._owner:
            raise RuntimeError("lookahead operations must run on the owner thread")

    def try_start(
        self,
        request: RenderRequest,
        render: Callable[[Event], T],
        cleanup: Release,
        *,
        eligible: bool = True,
    ) -> bool:
        """Reserve before submitting; skip without queuing if the window is full."""
        self._check_owner()
        if self._closed:
            raise RuntimeError("lookahead is closed")
        if (
            not eligible
            or self._job is not None
            or request.pixel_bytes > self._max_pixel_bytes
            or request.disk_bytes > self._max_disk_bytes
        ):
            return False
        release = self._reserve(request)
        if release is None:
            return False
        job = _Job[T](request, Event(), cleanup, release, monotonic())
        self._job = job
        try:
            job.future = self._executor.submit(self._render, job, render)
        except BaseException:
            # Submission can fail after queuing; close the executor before cleanup.
            self.close()
            raise
        return True

    def _render(self, job: _Job[T], render: Callable[[Event], T]) -> T:
        with self._lock:
            job.started_at = monotonic()
        succeeded = False
        try:
            value = render(job.cancel)
            succeeded = True
            return value
        finally:
            with self._lock:
                job.finished_at = monotonic()
                if succeeded:
                    job.ready_at = job.finished_at

    def take(self, request: RenderRequest) -> RenderLease[T] | None:
        """Get this request as soon as it is ready; dispose before raising a render error."""
        self._check_owner()
        job = self._job
        if (
            job is None
            or job.request != request
            or job.consumed_at is not None
            or job.discard_requested_at is not None
        ):
            return None
        future = job.future
        assert future is not None
        if not future.done():
            started = monotonic()
            try:
                wait((future,))
            finally:
                job.take_wait_seconds += monotonic() - started
        try:
            future.result()
        except BaseException:
            self._discard(job)
            raise
        job.consumed_at = monotonic()
        return RenderLease(self, job)

    def discard(self, request: RenderRequest) -> bool:
        """Cancel/drain the exact unconsumed request and remove speculative artifacts."""
        self._check_owner()
        job = self._job
        if job is None or job.request != request or job.consumed_at is not None:
            return False
        self._discard(job)
        return True

    def _signal_discard(self, job: _Job[T]) -> None:
        if job.discard_requested_at is None:
            job.discard_requested_at = monotonic()
        job.cancel.set()

    def _discard(self, job: _Job[T]) -> None:
        self._signal_discard(job)
        # Do not call Future.cancel(): waiting on a running render (including one
        # that fails) must finish before cleanup can touch the same path.
        if job.future is not None:
            wait((job.future,))
        if job.discarded_at is None:
            job.discarded_at = monotonic()
        self._dispose(job)

    def _dispose(self, job: _Job[T]) -> None:
        # On cleanup/release failure retain backpressure until the caller retries.
        job.future = None
        if not job.cleaned:
            job.cleanup()
            job.cleaned = True
        job.release()
        job.released_at = monotonic()
        self._last = self._timing(job)
        self._job = None

    def _timing(self, job: _Job[T]) -> RenderTiming:
        with self._lock:
            return RenderTiming(
                job.request, monotonic(), job.pending_at, job.started_at, job.finished_at,
                job.ready_at, job.consumed_at, job.discard_requested_at, job.discarded_at,
                job.released_at, job.take_wait_seconds,
            )

    def snapshot(self) -> RenderTiming | None:
        """Return the current or most recently disposed request; timestamps are monotonic."""
        self._check_owner()
        return self._timing(self._job) if self._job is not None else self._last

    def close(self) -> None:
        """Drain any outstanding render and dispose its artifacts before returning."""
        self._check_owner()
        self._closed = True
        job = self._job
        if job is not None and job.consumed_at is None:
            self._signal_discard(job)
        # Also join the render thread if submission failed before publishing its Future.
        self._executor.shutdown(wait=True)
        if job is not None:
            if job.consumed_at is None:
                self._discard(job)
            else:
                self._dispose(job)

    def __enter__(self) -> RenderLookahead[T]:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()
