"""Read-only projection of managed PDF timing receipts. No acceptance decisions."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
import json
import math
from pathlib import Path
from statistics import median
import uuid

try:
    from pdf_resource_slots import COLLECTION_TIMING_JOURNAL, MANAGED_ACTIVITY_JOURNAL
except ImportError:  # package-style test imports
    from .pdf_resource_slots import COLLECTION_TIMING_JOURNAL, MANAGED_ACTIVITY_JOURNAL

_MAX_JOURNAL = 32 * 1024**2
_MAX_QUERY_BYTES = 96 * 1024**2


def timestamp(value):
    if isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value)
            if dt.tzinfo is not None:
                return dt.timestamp()
        except (ValueError, OverflowError, OSError):
            pass
    return None


def _seconds(value):
    return (float(value) if type(value) in (int, float) and 0 <= value < 10**10 else None)


def _attempt(value):
    try:
        return uuid.UUID(value).hex if isinstance(value, str) else None
    except ValueError:
        return None


def _page(value):
    return value if type(value) is int and value > 0 else None


def _rounded(value):
    return round(value, 6) if value is not None else None


def _stats(values):
    values = sorted(values)
    if not values:
        return None
    return {"samples": len(values), "total_seconds": _rounded(sum(values)),
            "median_seconds": _rounded(median(values)),
            "p95_seconds": _rounded(values[math.ceil(.95 * len(values)) - 1]),
            "max_seconds": _rounded(values[-1])}


def _union(intervals):
    end = float("-inf")
    wall = 0.0
    for start, stop in sorted(intervals):
        if stop > end:
            wall += stop - max(start, end)
            end = stop
    return _rounded(wall)


@dataclass
class Evidence:
    bytes_read: int = 0
    bad_rows: int = 0
    omitted_journals: list[str] = field(default_factory=list)
    missing_journal_count: int = 0

    def rows(self, path: Path):
        try:
            # Do not follow an evidence symlink out of the registered package.
            if path.resolve() != path:
                self.omitted_journals.append(str(path))
                return
            with path.open("rb") as stream:
                size = stream.seek(0, 2)
                if size > _MAX_JOURNAL or self.bytes_read + size > _MAX_QUERY_BYTES:
                    self.omitted_journals.append(str(path))
                    return
                stream.seek(0)
                remaining = size
                while remaining:
                    line = stream.readline(remaining)
                    if not line:
                        self.omitted_journals.append(str(path))
                        return
                    remaining -= len(line)
                    self.bytes_read += len(line)
                    if not line.endswith(b"\n"):
                        self.bad_rows += 1
                        return
                    try:
                        row = json.loads(line)
                    except (ValueError, RecursionError):
                        self.bad_rows += 1
                        continue
                    if not isinstance(row, dict):
                        self.bad_rows += 1
                        continue
                    yield row
        except FileNotFoundError:
            self.missing_journal_count += 1  # Older workers may have no journal at all.
        except (OSError, ValueError, RuntimeError):
            self.omitted_journals.append(str(path))


@dataclass
class Work:
    phase: str
    page: int | None
    resource: str | None
    start: float
    end: float
    duration: float
    wait: float | None
    outcome: str | None


@dataclass
class Attempt:
    id: str
    starts: dict = field(default_factory=dict)
    waiting: set = field(default_factory=set)
    finished: dict = field(default_factory=dict)
    work: list[Work] = field(default_factory=list)
    notes: dict = field(default_factory=lambda: defaultdict(dict))
    retries: dict = field(default_factory=lambda: defaultdict(dict))
    book: dict = field(default_factory=dict)
    oldest: float = float("inf")

    def point(self, phase, page, at, details):
        self.oldest = min(self.oldest, at)
        if phase == "page-retry" and page is not None:
            self.retries[page].setdefault((at, str(details.get("stage")), str(details.get("reason"))), details)
        self.notes[phase].setdefault(page, (at, details))

    def event(self, row, at):
        self.oldest = min(self.oldest, at)
        phase, page = row.get("phase"), _page(row.get("page"))
        if not isinstance(phase, str) or not phase:
            return
        event = row.get("event")
        if event == "note":
            if isinstance(row.get("details"), dict):
                self.point(phase, page, at, row["details"])
            return
        work_id = row.get("work_id")
        pid = row.get("pid")
        if not isinstance(work_id, str) or type(pid) is not int or pid <= 0:
            return
        resource = ("local-pdf" if row.get("local") is True else
                    "visual-model" if row.get("visual") is True else None)
        key = work_id, pid, phase, page, resource
        if event == "waiting":
            self.waiting.add(key)
        elif event == "started":
            self.starts.setdefault(key, at)
        elif event == "finished":
            elapsed = _seconds(row.get("elapsed_seconds"))
            wait = _seconds(row.get("wait_seconds")) if resource else None
            if elapsed is not None:
                self.finished.setdefault(key, (at, elapsed, wait, row.get("outcome")))

    def pair(self):
        for key, start in self.starts.items():
            if key not in self.finished:
                continue
            _, _, phase, page, resource = key
            _, duration, wait, outcome = self.finished[key]
            # A time correction can move UTC backwards. Keep the measured
            # duration and use the start plus monotonic duration for overlap.
            self.work.append(Work(phase, page, resource, start, start + duration,
                                  duration, wait, outcome))


def _stage_stats(work):
    grouped = defaultdict(list)
    for item in work:
        grouped[item.phase].append(item)
    return {phase: {**_stats(item.duration for item in rows),
                    "observed_wall_seconds": _union((item.start, item.end) for item in rows),
                    "explicit_exception_count": sum(item.outcome == "raised" for item in rows),
                    "legacy_outcome_unknown_count": sum(item.outcome is None for item in rows)}
            for phase, rows in sorted(grouped.items())}


def _slow(rows, limit=8):
    return [
        {"source_path": source, "attempt": attempt, "page": item.page, "phase": item.phase,
         "elapsed_seconds": _rounded(item.duration), "resource_wait_seconds": _rounded(item.wait),
         "outcome": item.outcome}
        for source, attempt, item in sorted(rows, key=lambda row: row[2].duration, reverse=True)[:limit]
    ]


def _waits(work):
    waits = defaultdict(list)
    for item in work:
        if item.wait is not None:
            waits[item.resource, item.phase].append(item.wait)
    return {f"{resource}:{phase}": _stats(values) for (resource, phase), values in sorted(waits.items())}


def _points(attempt, phase):
    return {page: pair for page, pair in attempt.notes.get(phase, {}).items() if page is not None}


def _pages(attempt, phase, detail):
    raw = attempt.notes.get(phase, {}).get(None, (None, {}))[1].get(detail)
    return {value for value in raw if _page(value)} if isinstance(raw, list) else None


def _reader_eta(attempt, now, active):
    plans = attempt.notes.get("reader-scan-plan", {})
    if not active or not plans:
        return {"status": "withheld", "reason": "no-live-exact-reader-scan-worklist"}
    first, (planned_at, plan) = max(plans.items(), key=lambda row: row[1][0])
    expected = {_page(page) for page in plan.get("pages", [])} if isinstance(plan.get("pages"), list) else set()
    if not expected or None in expected:
        return {"status": "withheld", "reason": "no-live-exact-reader-scan-worklist"}
    commits = {page: (at, details) for page, (at, details) in _points(attempt, "reader-scan-committed").items()
               if page in expected and at >= planned_at}
    if any(details.get("status") not in {"ok", "layout_uncertain"} for _, details in commits.values()):
        return {"status": "withheld", "reason": "reader-scan-commit-evidence-not-comparable"}
    remaining = len(expected - commits.keys())
    if not remaining:
        return {"status": "withheld", "reason": "no-remaining-scan-checkpoints"}
    recent = sorted(at for at, _ in commits.values())[-25:]
    if len(recent) < 25:
        return {"status": "withheld", "reason": "fewer-than-25-comparable-scan-checkpoints",
                "remaining_scan_checkpoints": remaining}
    blocks = [(recent[i + 8] - recent[i]) / 8 for i in (0, 8, 16)]
    if (min(blocks) <= 0 or max(blocks) > 1.5 * min(blocks)
            or not 0 <= now - recent[-1] <= max(30.0, 4 * max(blocks))):
        return {"status": "withheld", "reason": "scan-cadence-varies-or-has-gone-stale",
                "remaining_scan_checkpoints": remaining}
    return {"status": "conditional", "scope": "current-reader-scan-window-only",
            "source_page_window": [first, plan.get("last_source_page")],
            "remaining_scan_checkpoints": remaining, "sample_checkpoints": len(recent),
            "seconds_range": [_rounded(min(blocks) * remaining), _rounded(max(blocks) * remaining)],
            "assumption": "Same scan workload mix, slot availability and cadence as three recent 8-page blocks in this window; excludes unclassified source pages, projection and acceptance."}


def _book(source, attempt, now, active, page, detailed, evidence_incomplete):
    work = [item for item in attempt.work if page is None or item.page == page]
    elapsed = attempt.book.get("book-finished", {}).get("elapsed_seconds")
    dispatch = attempt.book.get("book-dispatched", {})
    selected = _pages(attempt, "book-plan", "selected_pages")
    reused = _pages(attempt, "book-reuse", "reused_pages") or set()
    reused.update(_points(attempt, "page-reused"))
    committed = _points(attempt, "page-committed")
    scan_committed = _points(attempt, "reader-scan-committed")
    cache_phases = ("native-reused", "render-reused", "visual-reused", "reader-scan-reused")
    cache_hits = {phase: _points(attempt, phase) for phase in cache_phases}
    retry_pages = attempt.retries if page is None else {page: attempt.retries.get(page, {})}
    report = {
        "source_path": source, "attempt": attempt.id, "active": active,
        "kind": "startup-revalidation" if "startup-revalidation" in attempt.book else "conversion",
        "book_wall_seconds": elapsed, "queue_after_ready_seconds": dispatch.get("queue_seconds"),
        "resume": dispatch.get("resume", attempt.notes.get("book-plan", {}).get(None, (None, {}))[1].get("resume")),
        "selected_pages": len(selected) if selected is not None else None,
        "fresh_page_checkpoints": len(committed) if "book-plan" in attempt.notes else None,
        "reused_pages_observed": len(reused) if "book-plan" in attempt.notes else None,
        "fresh_reader_scan_checkpoints": len(scan_committed) if "book-plan" in attempt.notes else None,
        "cache_hits_by_phase_observed": {phase: len(rows) if page is None else int(page in rows)
                                         for phase, rows in cache_hits.items() if rows},
        "retry_events_observed": sum(len(rows) for rows in retry_pages.values()),
        "accepted": attempt.book.get("book-finished", {}).get("accepted"),
        "paired_intervals": len(work),
    }
    if detailed or active:
        report["eta"] = ({"status": "withheld", "reason": "incomplete-timing-evidence"}
                         if evidence_incomplete else _reader_eta(attempt, now, active))
    if detailed:
        report.update(
            phases=_stage_stats(work),
            resource_wait=_stats(item.wait for item in work if item.wait is not None),
            resource_wait_by_phase=_waits(work),
            observed_work_wall_seconds=_union((item.start, item.end) for item in work),
            local_slot_seconds=_rounded(sum(item.duration for item in work if item.resource == "local-pdf")),
            local_slot_wall_seconds=_union((item.start, item.end) for item in work if item.resource == "local-pdf"),
            unmatched_started=sum(key not in attempt.finished and (page is None or key[3] == page) for key in attempt.starts),
            unmatched_waiting=sum(key not in attempt.starts and (page is None or key[3] == page) for key in attempt.waiting),
            book_receipts=attempt.book,
            slow_work=_slow((source, attempt.id, item) for item in work if item.page is not None),
        )
        if page is not None:
            report["page"] = {"number": page, "fresh_checkpoint": committed.get(page),
                              "reused": page in reused if "book-plan" in attempt.notes else None,
                              "reader_scan_checkpoint": scan_committed.get(page),
                              "retry_events": list(retry_pages.get(page, {}).values())}
        elif (clocks := sorted(at for at, _ in committed.values())) and len(clocks) >= 2 and clocks[-1] > clocks[0]:
            report["fresh_page_checkpoints_per_minute_between_commits"] = _rounded(
                (len(clocks) - 1) * 60 / (clocks[-1] - clocks[0]))
    return report


def report(batch_root, packages, *, since, now, active_attempts, source=None, page=None, history=False,
           legacy_accepts=(), ended_at=None):
    """Summarize registered journals. 'History' keeps every attempt of one book separate."""
    evidence = Evidence()
    attempts = defaultdict(dict)
    incomplete_packages = set()

    def selected_attempt(row):
        at, key = timestamp(row.get("timestamp")), _attempt(row.get("attempt"))
        if at is None or key is None or (not history and (since is None or at < since)):
            return None, None
        return at, key

    for row in evidence.rows(batch_root / COLLECTION_TIMING_JOURNAL):
        book, phase, details = row.get("source_path"), row.get("phase"), row.get("details")
        if (not isinstance(book, str) or book not in packages or (source is not None and book != source)
                or not isinstance(phase, str) or not isinstance(details, dict) or row.get("event") != "note"):
            continue
        at, key = selected_attempt(row)
        if key is not None:
            attempt = attempts[book].setdefault(key, Attempt(key))
            attempt.oldest = min(attempt.oldest, at)
            attempt.book.setdefault(phase, details)
    for book, package in packages.items():
        if source is not None and source != book:
            continue
        before = evidence.bad_rows, len(evidence.omitted_journals)
        for row in evidence.rows(package / MANAGED_ACTIVITY_JOURNAL):
            at, key = selected_attempt(row)
            if key is not None:
                if key not in attempts[book]:
                    attempts[book][key] = Attempt(key)
                attempts[book][key].event(row, at)
        if before != (evidence.bad_rows, len(evidence.omitted_journals)):
            incomplete_packages.add(book)

    books, work, unique_pages, unique_scans, accepted = [], [], set(), set(), set()
    supervisor = defaultdict(list)
    for book, by_attempt in sorted(attempts.items()):
        for attempt in sorted(by_attempt.values(), key=lambda value: value.oldest):
            attempt.pair()
            active = _attempt(active_attempts.get(book)) == attempt.id
            books.append(_book(book, attempt, now, active, page, source is not None, book in incomplete_packages))
            work.extend((book, attempt.id, item) for item in attempt.work if page is None or item.page == page)
            unique_pages.update((book, number) for number in _points(attempt, "page-committed"))
            unique_scans.update((book, number) for number in _points(attempt, "reader-scan-committed"))
            if attempt.book.get("book-finished", {}).get("accepted") is True:
                accepted.add(book)
            for phase, detail in attempt.book.items():
                duration = _seconds(detail.get("queue_seconds" if phase == "book-dispatched" else "elapsed_seconds"))
                if duration is not None:
                    supervisor["queue-after-ready" if phase == "book-dispatched" else phase].append(duration)
    intervals = [item for _, _, item in work]
    local = [item for item in intervals if item.resource == "local-pdf"]
    end = now if ended_at is None else ended_at
    wall = end - since if not history and since is not None and end > since else None
    legacy_only = set(legacy_accepts) - accepted
    accepted.update(legacy_only)
    rates = {"scope": "current-activation-wall-clock-including-queue-and-startup", "wall_seconds": _rounded(wall),
             "fresh_page_checkpoints_observed": len(unique_pages), "fresh_reader_scan_checkpoints_observed": len(unique_scans),
             "strict_accepted_new_books_observed": len(accepted),
             "of_which_from_bound_result_rows_only": len(legacy_only),
             "distinct_pages_with_paired_work_per_minute": _rounded(len({(book, item.page) for book, _, item in work
                                                                         if item.page is not None}) * 60 / wall)
             if wall and work else None,
             "pages_per_minute": _rounded(len(unique_pages) * 60 / wall) if wall and unique_pages else None,
             "reader_scan_checkpoints_per_minute": _rounded(len(unique_scans) * 60 / wall) if wall and unique_scans else None,
             "strict_accepted_books_per_hour": _rounded(len(accepted) * 3600 / wall) if wall and accepted else None}
    return {"scope": "source-attempt-history" if history else "current-activation", "source_filter": source, "page_filter": page,
            "bytes_read": evidence.bytes_read, "bad_or_partial_rows": evidence.bad_rows,
            "omitted_journals": evidence.omitted_journals,
            "missing_journal_count": evidence.missing_journal_count,
            "phases": _stage_stats(intervals),
            "supervisor_phases": {phase: _stats(values) for phase, values in sorted(supervisor.items())} if page is None else None,
            "resource_wait": _stats(item.wait for item in intervals if item.wait is not None),
            "resource_wait_by_phase": _waits(intervals),
            "observed_work_wall_seconds": _union((item.start, item.end) for item in intervals),
            "local_slot_seconds": _rounded(sum(item.duration for item in local)),
            "local_slot_wall_seconds": _union((item.start, item.end) for item in local),
            "slow_work": _slow((book, attempt, item) for book, attempt, item in work if item.page is not None),
            "throughput": rates if not history and page is None else None, "books": books,
            "collection_eta": {"status": "withheld", "reason": "remaining-books-lack-comparable-phase-workloads"}}
