"""Attempt-bound observations for a managed single-source hybrid PDF."""
from __future__ import annotations

import json
import os
import re
import threading
from contextlib import contextmanager, suppress
from datetime import datetime, timezone
from pathlib import Path


ENV = "WORKFLOW_SINGLE_HYBRID_PROGRESS"
FILE = "hybrid-progress.json"
STALE_AFTER_SECONDS = 300
PHASES = frozenset({
    "planning", "page-processing", "waiting-local-pdf-slot", "assembling",
    "reader_visual_projection", "independent_acceptance",
})


def identity(state: dict) -> dict:
    return {
        "run_id": state["run_id"], "run_root": state["run_root"], "source": state["source"],
        "attempt": state.get("resumed_at") or state["started_at"],
    }


def timestamp(value) -> float | None:
    try:
        date = datetime.fromisoformat(value)
        return date.timestamp() if date.tzinfo is not None else None
    except (TypeError, ValueError, OSError, OverflowError):
        return None


def observe(state: dict, raw: dict, *, active: bool, now: float) -> dict:
    binding = identity(state)
    activation = timestamp(binding["attempt"])
    updated = timestamp(raw.get("updated_at"))
    phase, fingerprint = raw.get("phase"), raw.get("source_sha256")
    total, pdf_total = raw.get("total_pages"), raw.get("pdf_total_pages")
    done, failed, pages = (raw.get(key) for key in ("completed_pages", "failed_pages", "active_pages"))
    valid = (
        all(raw.get(key) == value for key, value in binding.items())
        and activation is not None and updated is not None and activation <= updated <= now
        and isinstance(phase, str) and phase in PHASES
        and isinstance(fingerprint, str) and re.fullmatch(r"[a-f0-9]{64}", fingerprint)
        and type(total) is int and type(pdf_total) is int and 0 < total <= pdf_total
        and (done is None and failed is None or type(done) is int and type(failed) is int
             and done >= 0 and failed >= 0 and done + failed <= total)
        and isinstance(pages, list) and len(pages) <= total
        and all(type(page) is int and 0 < page <= pdf_total for page in pages)
        and pages == sorted(set(pages))
        and (not pages or phase == "page-processing")
    )
    last_event = updated if valid else activation
    freshness = "awaiting-checkpoint"
    if not active:
        freshness = "not-running"
    elif last_event is not None and now - last_event >= STALE_AFTER_SECONDS:
        freshness = "stale"
    elif valid:
        freshness = "recent"
    return {
        **binding, "source_sha256": fingerprint if valid else None,
        "total_pages": total if valid else None,
        "completed_pages": done if valid else None, "failed_pages": failed if valid else None,
        "phase": phase if active and valid else None,
        "active_pages": pages if active and valid and freshness == "recent" else [],
        "updated_at": raw["updated_at"] if valid else None, "freshness": freshness,
    }


class Progress:
    def __init__(self, source: Path, root: Path, fingerprint: str, selected: list[int], pdf_total: int):
        config = {}
        with suppress(ValueError):
            decoded = json.loads(os.environ.get(ENV, "{}"))
            if isinstance(decoded, dict):
                config = decoded
        self.path = (Path(config["task_root"]) / FILE if config.get("source") == str(source)
                     and config.get("run_root") == str(root)
                     and all(isinstance(config.get(key), str) for key in ("task_root", "run_id", "attempt")) else None)
        self.binding = {key: config[key] for key in ("run_id", "source", "run_root", "attempt")} if self.path else {}
        self.fingerprint = fingerprint
        self.total = len(selected)
        self.pdf_total = pdf_total
        self.selected = set(selected)
        self.finished: dict[int, bool] = {}
        self.active: set[int] = set()
        self.measured = False
        self.phase = "planning"
        self.lock = threading.Lock()
        if self.path is not None:
            self._publish()

    def _publish(self, phase: str | None = None) -> None:
        if self.path is None:
            return
        if phase is not None:
            self.phase = phase
        done = sum(self.finished.values())
        receipt = {
            **self.binding, "source_sha256": self.fingerprint,
            "total_pages": self.total, "pdf_total_pages": self.pdf_total,
            "completed_pages": done if self.measured else None,
            "failed_pages": len(self.finished) - done if self.measured else None,
            "phase": self.phase, "active_pages": sorted(self.active) if self.phase == "page-processing" else [],
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        temporary = self.path.with_suffix(".tmp")
        with suppress(OSError):  # Observational data must not end an otherwise valid conversion.
            temporary.write_text(json.dumps(receipt, ensure_ascii=False) + "\n", encoding="utf-8")
            temporary.replace(self.path)

    def stage(self, phase: str) -> None:
        with self.lock:
            if phase == "page-processing":
                self.measured = True
            self._publish(phase)

    @contextmanager
    def processing(self, page: int):
        if self.path is None:
            yield
            return
        with self.lock:
            self.active.add(page)
            self._publish()
        try:
            yield
        finally:
            with self.lock:
                self.active.remove(page)
                self._publish()

    def committed(self, page: int, *, passed: bool) -> None:
        with self.lock:
            self.measured = True
            self.finished[page] = passed
            self._publish()

    def reverified(self) -> None:
        with self.lock:
            self.measured = True
            self.finished = dict.fromkeys(self.selected, True)
            self._publish()
