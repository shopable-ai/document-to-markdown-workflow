from threading import Event, current_thread
from time import monotonic, sleep

import pytest

from adapters.pdf_render_lookahead import RenderLookahead, RenderRequest


REQUEST = RenderRequest(("source-sha", 24, "bounded-220dpi", "attempt-1"), 40, 20)
OTHER = RenderRequest(("source-sha", 24, "bounded-220dpi", "attempt-2"), 40, 20)


def window(reserve):
    return RenderLookahead(max_pixel_bytes=40, max_disk_bytes=20, reserve=reserve)


def test_one_render_overlaps_foreground_without_waiting_for_a_second():
    events = []
    entered = Event()
    committed = Event()
    owner = current_thread()

    def reserve(request):
        assert request == REQUEST
        events.append("reserve")
        return lambda: events.append("release")

    def render(stop):
        assert current_thread() is not owner
        assert events == ["reserve"]
        entered.set()
        assert committed.wait(5)
        assert not stop.is_set()
        return "speculative.png"

    def cleanup():
        assert current_thread() is owner
        events.append("cleanup")

    with window(reserve) as lookahead:
        assert lookahead.try_start(REQUEST, render, cleanup)
        try:
            assert entered.wait(5)
            pending = lookahead.snapshot()
            assert pending.phase == "pending"
            assert pending.pending_at <= pending.started_at <= pending.captured_at
            assert lookahead.take(OTHER) is None
            assert not lookahead.discard(OTHER)
            assert not lookahead.try_start(OTHER, render, cleanup)
            events.append("foreground commit")
        finally:
            committed.set()

        lease = lookahead.take(REQUEST)
        assert lease is not None
        with lease:
            assert lease.value == "speculative.png"
            assert lookahead.take(REQUEST) is None
            assert not lookahead.try_start(OTHER, render, cleanup)
            consumed = lookahead.snapshot()
            assert consumed.phase == "consumed"
            assert consumed.started_at <= consumed.ready_at <= consumed.consumed_at
            assert consumed.take_wait_seconds >= 0
            assert events == ["reserve", "foreground commit"]
        assert events == ["reserve", "foreground commit", "cleanup", "release"]
        with pytest.raises(RuntimeError, match="disposed"):
            _ = lease.value
        finished = lookahead.snapshot()
        assert finished.consumed_at <= finished.released_at
        assert finished.elapsed_seconds == finished.released_at - finished.pending_at


def test_ineligible_over_cap_and_denied_reservations_do_not_launch_work():
    reservations = []

    def reserve(request):
        reservations.append(request)
        return None

    def unexpected(*_args):
        pytest.fail("skipped jobs must not run or need cleanup")

    with window(reserve) as lookahead:
        assert not lookahead.try_start(REQUEST, unexpected, unexpected, eligible=False)
        assert not lookahead.try_start(RenderRequest("pixels", 41, 20), unexpected, unexpected)
        assert not lookahead.try_start(RenderRequest("disk", 40, 21), unexpected, unexpected)
        assert not lookahead.try_start(REQUEST, unexpected, unexpected)
        assert reservations == [REQUEST]
        assert lookahead.snapshot() is None


def test_close_signals_and_drains_even_if_renderer_fails_during_cancellation():
    events = []
    entered = Event()

    def render(stop):
        events.append("partial written")
        entered.set()
        assert stop.wait(5)
        events.append("render exited")
        raise RuntimeError("canceled render")

    with window(lambda _: lambda: events.append("release")) as lookahead:
        assert lookahead.try_start(REQUEST, render, lambda: events.append("cleanup"))
        assert entered.wait(5)
        lookahead.close()
        assert lookahead.take(REQUEST) is None
        assert events == ["partial written", "render exited", "cleanup", "release"]
        timing = lookahead.snapshot()
        assert timing.phase == "discarded"
        assert timing.discard_requested_at <= timing.finished_at <= timing.discarded_at
        assert timing.discarded_at <= timing.released_at
        assert timing.ready_at is timing.consumed_at is None
    assert events.count("release") == 1


def test_failed_render_cleans_partial_output_and_window_can_be_reused():
    artifacts = set()
    releases = []
    workers = []

    def failed_render(_stop):
        workers.append(current_thread())
        artifacts.add("partial")
        raise ValueError("fake render failure")

    def recovered_render(_stop):
        workers.append(current_thread())
        artifacts.add("ready")
        return "ready"

    with window(lambda request: lambda: releases.append(request)) as lookahead:
        assert lookahead.try_start(REQUEST, failed_render, lambda: artifacts.remove("partial"))
        with pytest.raises(ValueError, match="fake render failure"):
            lookahead.take(REQUEST)
        assert not artifacts
        assert releases == [REQUEST]
        assert lookahead.snapshot().phase == "discarded"

        assert lookahead.try_start(OTHER, recovered_render, lambda: artifacts.remove("ready"))
        with lookahead.take(OTHER) as lease:
            assert lease.value == "ready"
        assert not artifacts
        assert releases == [REQUEST, OTHER]
        assert workers[0] is workers[1]


def test_cleanup_failure_retains_reservation_and_retries_without_exposing_artifact():
    attempts = []
    released = []

    def cleanup():
        attempts.append("cleanup")
        if len(attempts) == 1:
            raise OSError("fake unlink failure")

    def render(_stop):
        raise ValueError("failed with partial output")

    with window(lambda req: lambda: released.append(req)) as lookahead:
        assert lookahead.try_start(REQUEST, render, cleanup)
        with pytest.raises(OSError, match="fake unlink failure") as error:
            lookahead.take(REQUEST)
        assert isinstance(error.value.__context__, ValueError)
        assert lookahead.take(REQUEST) is None
        assert not lookahead.try_start(OTHER, render, cleanup)
        assert lookahead.snapshot().released_at is None
        assert not released

        assert lookahead.discard(REQUEST)
        assert len(attempts) == 2
        assert released == [REQUEST]


def test_discard_ready_result_and_close_disposes_an_outstanding_lease():
    disposed = []
    with window(lambda _: lambda: disposed.append("release")) as lookahead:
        assert lookahead.try_start(REQUEST, lambda _: "first", lambda: disposed.append("first"))
        deadline = monotonic() + 5
        while lookahead.snapshot().phase == "pending" and monotonic() < deadline:
            sleep(0.001)
        ready = lookahead.snapshot()
        assert ready.phase == "ready"
        assert ready.started_at <= ready.ready_at <= ready.captured_at
        assert not lookahead.try_start(OTHER, lambda _: "second", lambda: None)
        assert lookahead.discard(REQUEST)
        assert lookahead.take(REQUEST) is None
        assert lookahead.snapshot().ready_at == ready.ready_at

        assert lookahead.try_start(OTHER, lambda _: "second", lambda: disposed.append("second"))
        lease = lookahead.take(OTHER)
        assert lease.value == "second"
        lookahead.close()
        with pytest.raises(RuntimeError, match="disposed"):
            _ = lease.value
        lease.release()
    assert disposed == ["first", "release", "second", "release"]


def test_release_failure_keeps_window_full_without_repeating_cleanup():
    events = []

    def release():
        events.append("release")
        if events.count("release") == 1:
            raise OSError("fake ledger error")

    with window(lambda _: release) as lookahead:
        assert lookahead.try_start(REQUEST, lambda _: "artifact", lambda: events.append("cleanup"))
        lease = lookahead.take(REQUEST)
        with pytest.raises(OSError, match="fake ledger error"):
            lease.release()
        with pytest.raises(RuntimeError, match="disposed"):
            _ = lease.value
        assert not lookahead.try_start(OTHER, lambda _: "other", lambda: None)
        assert lookahead.snapshot().released_at is None
        lease.release()
        assert lookahead.snapshot().released_at is not None
    assert events == ["cleanup", "release", "release"]
