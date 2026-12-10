import json
import time
from datetime import datetime, timedelta, timezone

from adapters import pdf_single_book_progress as progress


def test_ordered_commit_and_live_page_set(tmp_path, monkeypatch):
    source, package = tmp_path / "sample.pdf", tmp_path / "output"
    state = {"run_id": "book-sample", "source": str(source), "run_root": str(package),
             "started_at": (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()}
    monkeypatch.setenv(progress.ENV, json.dumps({**progress.identity(state), "task_root": str(tmp_path)}))
    tracker = progress.Progress(source, package, "a" * 64, [3, 7, 9], 9)

    def snapshot(**options):
        raw = json.loads((tmp_path / progress.FILE).read_text())
        return progress.observe(state, raw, active=options.get("active", True), now=options.get("now", time.time()))

    waiting = snapshot()
    assert waiting["phase"] == "planning" and waiting["completed_pages"] is None
    tracker.stage("page-processing")
    with tracker.processing(7):
        with tracker.processing(3):
            active = snapshot()
            assert (active["active_pages"], active["completed_pages"], active["total_pages"]) == ([3, 7], 0, 3)
            assert snapshot() == active
            stale = snapshot(now=time.time() + progress.STALE_AFTER_SECONDS)
            assert stale["freshness"] == "stale" and stale["active_pages"] == []
            assert stale["updated_at"] == active["updated_at"]
        assert snapshot()["completed_pages"] == 0
        tracker.committed(3, passed=True)
        assert (snapshot()["active_pages"], snapshot()["completed_pages"]) == ([7], 1)
    tracker.committed(7, passed=False)
    tracker.stage("waiting-local-pdf-slot")
    waiting = snapshot()
    assert (waiting["active_pages"], waiting["completed_pages"], waiting["failed_pages"]) == ([], 1, 1)
    tracker.stage("independent_acceptance")
    tracker.reverified()
    assert (snapshot()["phase"], snapshot()["completed_pages"], snapshot()["failed_pages"]) == ("independent_acceptance", 3, 0)
    assert snapshot(active=False)["phase"] is None
    state["resumed_at"] = datetime.now(timezone.utc).isoformat()
    resumed = snapshot()
    assert resumed["attempt"] == state["resumed_at"]
    assert (resumed["completed_pages"], resumed["active_pages"], resumed["updated_at"]) == (None, [], None)
