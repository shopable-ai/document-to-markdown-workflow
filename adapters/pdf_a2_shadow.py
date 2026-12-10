"""Bounded Poppler comparison for the isolated, opt-in A2 worker."""
from __future__ import annotations

from collections import Counter
import hashlib
import json
import math
import os
from pathlib import Path
import re
import selectors
import shutil
import subprocess
import tempfile
import time
from xml.etree import ElementTree as ET

try:
    from pdf_task_guard import source_stat_signature
except ImportError:  # package-style imports
    from .pdf_task_guard import source_stat_signature

MAX_PAGES = 32
TIMEOUT_SECONDS = 30
STDOUT_LIMIT = 8 * 1024 * 1024
STDERR_LIMIT = 16 * 1024
SNAPSHOT_RESERVE = 64 * 1024 * 1024
MODES = ("-layout", "-bbox-layout")
XHTML = "{http://www.w3.org/1999/xhtml}"
# The R2 projection keeps the exact page bytes and XHTML envelope. A future
# serialization that does not have these boundaries is a segment fallback.
PAGE_SPANS = re.compile(r"^ {2}<page\b[^>]*>.*?^ {2}</page>\n", re.MULTILINE | re.DOTALL)


def digest(data: bytes | str) -> str:
    return hashlib.sha256(data.encode("utf-8") if isinstance(data, str) else data).hexdigest()


def page_segments(pages: list[int], limit: int) -> list[list[int]]:
    segments: list[list[int]] = []
    for page in pages:
        if not segments or len(segments[-1]) == limit or page != segments[-1][-1] + 1:
            segments.append([])
        segments[-1].append(page)
    return segments


def bbox_fragments(xml: str, expected: int) -> list[str]:
    root = ET.fromstring(xml)
    doc = root.find(f"{XHTML}body/{XHTML}doc")
    pages = list(doc) if root.tag == f"{XHTML}html" and doc is not None else []
    if len(pages) != expected or any(node.tag != f"{XHTML}page" for node in pages):
        raise ValueError("unexpected bbox page structure or count")
    child_names = {"page": "flow", "flow": "block", "block": "line", "line": "word"}
    for page in pages:
        dimensions = [float(page.attrib[axis]) for axis in ("width", "height")]
        if any(not math.isfinite(value) or value <= 0 for value in dimensions):
            raise ValueError("invalid bbox page dimensions")
        for node in page.iter():
            name = node.tag.removeprefix(XHTML)
            if any(child.tag != f"{XHTML}{child_names.get(name)}" for child in node):
                raise ValueError("unexpected bbox children")
            if name in ("block", "line", "word"):
                x0, y0, x1, y1 = coords = [float(node.attrib[key]) for key in ("xMin", "yMin", "xMax", "yMax")]
                if not all(map(math.isfinite, coords)) or x0 > x1 or y0 > y1:
                    raise ValueError("invalid bbox coordinates")
    fragments = list(PAGE_SPANS.finditer(xml))
    if len(fragments) != expected or any(xml[a.end():b.start()].strip() for a, b in zip(fragments, fragments[1:])):
        raise ValueError("unsupported bbox XHTML page serialization")
    header = xml[:fragments[0].start()]
    footer = xml[fragments[-1].end():]
    return [header + part.group() + footer for part in fragments]


def layout_fragments(raw: str, expected: int) -> list[str]:
    if not raw.endswith("\f") or raw.count("\f") != expected:
        raise ValueError("unexpected layout page delimiter count")
    return [page + "\f" for page in raw.split("\f")[:-1]]


def bounded_command(command: list[str]) -> tuple[str, bytes, bytes, int | None]:
    """Drain both pipes under one deadline, killing and reaping the child on a limit."""
    deadline = time.monotonic() + TIMEOUT_SECONDS
    buffers = (bytearray(), bytearray())
    status = "complete"
    try:
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process, selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ, 0)
            selector.register(process.stderr, selectors.EVENT_READ, 1)
            try:
                while selector.get_map():
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise subprocess.TimeoutExpired(command, TIMEOUT_SECONDS)
                    for key, _ in selector.select(remaining):
                        index = key.data
                        limit = (STDOUT_LIMIT, STDERR_LIMIT)[index]
                        chunk = os.read(key.fd, min(65536, limit - len(buffers[index]) + 1))
                        if not chunk:
                            selector.unregister(key.fileobj)
                        elif len(buffers[index]) + len(chunk) > limit:
                            status = ("stdout-limit", "stderr-limit")[index]
                            break
                        else:
                            buffers[index].extend(chunk)
                    if status != "complete":
                        break
                if status == "complete":
                    process.wait(timeout=max(0, deadline - time.monotonic()))
                    if process.returncode:
                        status = "nonzero-exit"
            except subprocess.TimeoutExpired:
                status = "timeout"
            finally:
                if process.poll() is None:
                    process.kill()
                returncode = process.wait()
    except OSError:
        return "command-unavailable", b"", b"", None
    return status, bytes(buffers[0]), bytes(buffers[1]), returncode


def prefetch(tool: str, source: Path, pages: list[int]) -> tuple[dict[str, list[str]], list[dict]]:
    parts = {}
    commands = []
    for mode, split in zip(MODES, (layout_fragments, bbox_fragments), strict=True):
        command = [tool, mode, "-f", str(pages[0]), "-l", str(pages[-1]), str(source), "-"]
        started = time.monotonic()
        status, raw, stderr, returncode = bounded_command(command)
        row = {"mode": mode, "command": command, "returncode": returncode,
               "stdout_sha256": digest(raw), "stdout_bytes": len(raw), "stderr_bytes": len(stderr),
               "stdout_complete": status in {"complete", "nonzero-exit"},
               "stderr_preview": stderr[:1024].decode("utf-8", errors="replace")}
        if status == "complete":
            if stderr:
                status = "stderr-warning"
            elif not raw:
                status = "missing-output"
            else:
                try:
                    parts[mode] = split(raw.decode("utf-8"), len(pages))
                except (ValueError, KeyError, ET.ParseError) as exc:
                    status = "invalid-output"
                    row["detail"] = str(exc)
        row.update(status=status, seconds=time.monotonic() - started)
        commands.append(row)
    return parts, commands


class SourceChanged(ValueError):
    pass


class ShadowComparison:
    def __init__(self, source: Path, fingerprint: str, stamp: tuple[int, ...],
                 pages: list[int], total_pages: int, tool: str | None, report_path: Path):
        self.source = source
        self.fingerprint = fingerprint
        self.stamp = stamp
        self.tool = tool
        self.report_path = report_path
        self.scratch = None
        self.snapshot = None
        self.snapshot_error = None
        self.markdown_sha256 = None
        self.version = None
        self.segments = [{"range": [segment[0], segment[-1]], "commands": [],
                          "pages": [{"page": page, "baseline_status": "not-run"} for page in segment]}
                         for segment in page_segments(pages, MAX_PAGES)]
        self.page_locations = {row["page"]: (segment, offset)
                               for segment in self.segments for offset, row in enumerate(segment["pages"])}
        self.parts = {}
        self.active = None
        self.total_pages = total_pages
        self.started = time.monotonic()
        self.setup_seconds = 0.0

    def check_source(self) -> None:
        try:
            unchanged = source_stat_signature(self.source) == self.stamp
        except OSError:
            unchanged = False
        if not unchanged:
            raise SourceChanged(f"source changed during A2 shadow comparison: {self.source}")

    def __enter__(self) -> ShadowComparison:
        return self

    def _prepare_snapshot(self) -> None:
        started = time.monotonic()
        try:
            self.scratch = tempfile.TemporaryDirectory(prefix=".a2-shadow-", dir=self.report_path.parent.parent)
            snapshot = Path(self.scratch.name) / self.source.name
            if shutil.disk_usage(snapshot.parent).free < self.stamp[2] + SNAPSHOT_RESERVE:
                raise OSError("insufficient space for source snapshot")
            remaining = self.stamp[2]
            fingerprint = hashlib.sha256()
            with self.source.open("rb") as original, snapshot.open("xb") as copy:
                while remaining:
                    chunk = original.read(min(remaining, 1024 * 1024))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                    fingerprint.update(chunk)
                    copy.write(chunk)
            self.check_source()
            if remaining or fingerprint.hexdigest() != self.fingerprint:
                raise SourceChanged(f"A2 shadow snapshot does not match preflight SHA-256: {self.source}")
            snapshot.chmod(0o400)
            status, stdout, stderr, _ = bounded_command([self.tool, "-v"])
            version = (stdout or stderr).decode("utf-8", errors="replace").splitlines()
            if status != "complete" or not version:
                raise OSError("can't identify Poppler build")
            self.version = version[0]
            self.snapshot = snapshot
        except OSError as exc:
            self.check_source()
            self.snapshot_error = str(exc)
        finally:
            self.setup_seconds = time.monotonic() - started

    def before_page(self, page: int) -> None:
        segment, offset = self.page_locations[page]
        self.active = segment
        self.check_source()
        if offset:
            return
        self.parts = {}
        if len(segment["pages"]) == 1:
            segment["reason"] = "singleton"
            return
        if self.tool and self.snapshot is None and self.snapshot_error is None:
            self._prepare_snapshot()
        if self.snapshot is None:
            segment["reason"] = "snapshot-unavailable" if self.tool else "tool-unavailable"
            return
        self.parts, segment["commands"] = prefetch(self.tool, self.snapshot, [row["page"] for row in segment["pages"]])
        self.check_source()

    def observe(self, page: int, layout_record: dict, evidence: dict, evidence_path: Path) -> None:
        segment, offset = self.page_locations[page]
        row = segment["pages"][offset]
        records = (layout_record, evidence["layout"].get("command", {}))
        row.update(baseline_status=evidence["status"], baseline_evidence=f"evidence/{evidence_path.name}",
                   baseline_evidence_sha256=digest(evidence_path.read_bytes()),
                   table_count=evidence["table_count_pdfplumber_find_tables"], modes={})
        if not evidence["text"].strip() or not evidence["layout"].get("word_count"):
            row["reason"] = "empty-native-identity"
        for mode, record in zip(MODES, records, strict=True):
            raw = record.get("stdout")
            candidate = self.parts[mode][offset] if mode in self.parts else None
            available = record.get("status") == "complete" and not record.get("stderr") and bool(raw)
            row["modes"][mode] = {
                "baseline_command": record.get("command"), "baseline_sha256": digest(raw) if raw else None,
                "candidate_sha256": digest(candidate) if candidate is not None else None,
                "verdict": ("baseline-unusable" if not available else "unavailable" if candidate is None
                            else "match" if raw == candidate else "mismatch"),
            }

    def baseline_failed(self, page: int, record: dict) -> None:
        segment, offset = self.page_locations[page]
        segment["pages"][offset].update(baseline_status="failed", reason="baseline-layout-failed",
                                         failed_baseline_command=record.get("command"))

    def __exit__(self, exc_type, exc, traceback) -> None:
        try:
            if exc is None:
                try:
                    self.check_source()
                except SourceChanged as changed:
                    self._write_report(changed)
                    raise
            self._write_report(exc)
        finally:
            if self.scratch is not None:
                self.scratch.cleanup()

    def _write_report(self, error: BaseException | None) -> None:
        baseline_counts = {mode: Counter(row.get("modes", {}).get(mode, {}).get("baseline_sha256")
                                        for segment in self.segments for row in segment["pages"])
                           for mode in MODES}
        changed = isinstance(error, SourceChanged)
        if error is not None and self.active is not None:
            self.active["reason"] = "source-changed" if changed else "baseline-aborted"
        for segment in self.segments:
            reasons = ["source-changed"] if changed else []
            if segment.get("reason"):
                reasons.append(segment["reason"])
            reasons.extend(command["status"] for command in segment["commands"] if command["status"] != "complete")
            for row in segment["pages"]:
                if row["baseline_status"] == "not-run":
                    row["reason"] = "baseline-not-run"
                elif not row.get("reason") and not segment.get("reason"):
                    for mode, comparison in row.get("modes", {}).items():
                        if comparison["verdict"] == "match" and baseline_counts[mode][comparison["baseline_sha256"]] > 1:
                            comparison["verdict"] = "ambiguous-baseline-content"
                        if comparison["verdict"] != "match":
                            row["reason"] = "page-comparison-failed"
                if row.get("reason"):
                    reasons.append(row["reason"])
            segment["reasons"] = list(dict.fromkeys(reasons))
            segment["verdict"] = "fallback" if reasons else "matched-content"
            for row in segment["pages"]:
                row["verdict"] = segment["verdict"]
                row["downstream"] = ("per-page-baseline" if error is None and row["baseline_status"] in {"passed", "needs-review"}
                                     else "not-published")
        report = {
            "format_version": 1, "status": "aborted" if error else "completed", "source": str(self.source),
            "abort_reason": ("source-changed" if changed else "baseline-aborted") if error else None,
            "source_sha256": self.fingerprint, "total_pages": self.total_pages,
            "tool": {"path": self.tool, "build": self.version}, "snapshot_error": self.snapshot_error,
            "verification": "byte-equality-to-independent-physical-page-commands",
            "limits": {"pages": MAX_PAGES, "timeout_seconds_per_command": TIMEOUT_SECONDS,
                       "stdout_bytes_per_command": STDOUT_LIMIT, "stderr_bytes_per_command": STDERR_LIMIT},
            "source_snapshot_bytes": self.stamp[2] if self.snapshot else 0,
            "setup_seconds": self.setup_seconds, "elapsed_seconds": time.monotonic() - self.started,
            "baseline_markdown_sha256": self.markdown_sha256 if error is None else None, "segments": self.segments,
        }
        self.report_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.report_path.with_suffix(".tmp")
        try:
            temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            temporary.replace(self.report_path)
        finally:
            temporary.unlink(missing_ok=True)
