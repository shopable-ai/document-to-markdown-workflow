#!/usr/bin/env python3
"""Local UI and lifecycle API for one managed hybrid-PDF conversion."""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import BinaryIO
from urllib.parse import unquote, urlsplit

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
STATIC = HERE / "single-book"
CANDIDATE_STATIC = HERE / "single-book-candidate"
MANAGER = ROOT / "adapters" / "pdf_background_task.py"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from adapters.output_naming import resolve_package_target
from adapters import pdf_single_book_progress as single_progress

DEFAULT_STATE = Path.home() / ".codex" / "single-book-workbench"
DEFAULT_OUTPUT = Path.home() / "Documents" / "Markdown成品"
TASK_TYPE = "hybrid-pdf"
RUN_ID = re.compile(r"book-[0-9a-f]{32}\Z")
ACTIVE = {"queued", "running"}
RESUMABLE = {"paused", "cancelled", "failed", "budget-exhausted"}
KNOWN_STATUSES = ACTIVE | RESUMABLE | {"completed", "needs-review"}
ENGINEERING = "reports/validation-result.json"
READER_RECEIPT = "reports/reader-visual-validation.json"
READER_AUDIT = "reports/reader-visual-audit.json"
BLANK_PROOF = "reports/reader-blank-page-proof.v1.json"
IMPORTED_SOURCES = "imported-sources"
MAX_REQUEST = 16 * 1024
MAX_FILE = 8 * 1024 * 1024
STATIC_TYPES = {
    ".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8", ".svg": "image/svg+xml",
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".webp": "image/webp", ".ico": "image/x-icon", ".woff2": "font/woff2",
}


class APIError(Exception):
    def __init__(self, status, code, message, *, task=None):
        super().__init__(message)
        self.status = status
        self.payload = {"error": {"code": code, "message": message}}
        if task is not None:
            self.payload["task"] = task


def fixed_path(root: Path, relative: str, *, directory=False) -> Path | None:
    path = root / relative
    try:
        if not path.is_relative_to(root) or path.resolve(strict=True) != path:
            return None
        mode = path.stat().st_mode
        if (stat.S_ISDIR if directory else stat.S_ISREG)(mode):
            return path
    except (OSError, RuntimeError, ValueError):
        pass
    return None


def read_bytes(path: Path) -> tuple[bytes, float]:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FILE:
            raise ValueError("invalid local file")
        data = handle.read(MAX_FILE + 1)
        if len(data) > MAX_FILE:
            raise ValueError("local file grew beyond limit")
        return data, info.st_mtime


def read_record(root: Path, relative: str) -> tuple[dict, float]:
    path = fixed_path(root, relative)
    if path is not None:
        try:
            data, mtime = read_bytes(path)
            value = json.loads(data)
            if isinstance(value, dict):
                return value, mtime
        except (OSError, ValueError, RecursionError):
            pass
    return {}, 0


def count(value, *, page=False):
    if type(value) is int and value >= int(page):
        return value
    if not page and isinstance(value, list) and all(type(i) is int and i > 0 for i in value):
        return len(set(value))
    return None


def path_value(value, label: str, error_code: str) -> Path:
    try:
        if not isinstance(value, str) or not value or "\0" in value:
            raise ValueError
        path = Path(value).expanduser()
        if not path.is_absolute():
            raise ValueError
        return path.resolve()
    except (OSError, RuntimeError, ValueError):
        raise APIError(400, error_code, f"请输入{label}的完整路径。") from None


def file_identity(path: Path) -> tuple[int, ...]:
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise OSError("not a regular file")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def matching_digest(root: Path, relative: str, expected) -> bool:
    path = fixed_path(root, relative)
    if path is None or not isinstance(expected, str):
        return False
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            return stat.S_ISREG(info.st_mode) and info.st_size > 0 and hashlib.file_digest(handle, "sha256").hexdigest() == expected
    except OSError:
        return False


def source_facts(source: Path) -> tuple[str, int, tuple[int, ...]]:
    pdfinfo = shutil.which("pdfinfo")
    if pdfinfo is None:
        raise APIError(503, "pdfinfo_unavailable", "转换环境缺少 pdfinfo。请使用已配置转换依赖的环境启动应用。")
    try:
        identity = file_identity(source)
        fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode) or b"%PDF-" not in handle.read(1024):
                raise ValueError
            handle.seek(0)
            digest = hashlib.file_digest(handle, "sha256").hexdigest()
        result = subprocess.run([pdfinfo, str(source)], capture_output=True, timeout=20, check=True,
                                env={**os.environ, "LC_ALL": "C"})
        pages = re.search(rb"^Pages:\s+(\d+)\s*$", result.stdout, re.MULTILINE)
        if pages is None or int(pages[1]) < 1 or identity != file_identity(source):
            raise ValueError
    except (OSError, ValueError, subprocess.SubprocessError):
        raise APIError(400, "unreadable_pdf", "无法读取这个 PDF。请确认文件可直接打开，再重新选择。") from None
    return digest, int(pages[1]), identity


def manager_command(state_root: Path, action: str, *args: str) -> dict:
    try:
        result = subprocess.run(
            [sys.executable, str(MANAGER), action, *args, "--state-root", str(state_root)],
            cwd=ROOT, capture_output=True, timeout=30,
        )
        value = json.loads(result.stdout)
        if isinstance(value, dict):
            return value
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    raise APIError(503, "backend_unavailable", "暂时无法读取转换服务。请刷新状态，确认结果后再操作。")


def native_pick(kind: str) -> str | None:
    scripts = {
        "source": 'POSIX path of (choose file with prompt "选择要转换的 PDF" of type {"com.adobe.pdf"})',
        "output": 'POSIX path of (choose folder with prompt "选择 Markdown 的保存位置")',
    }
    if sys.platform != "darwin":
        raise APIError(501, "picker_unavailable", "当前系统无法打开选择窗口。请直接输入路径。")
    try:
        result = subprocess.run(["/usr/bin/osascript", "-e", "activate", "-e", scripts[kind]],
                                capture_output=True, text=True, timeout=180)
        if result.returncode == 0:
            return result.stdout.removesuffix("\n") or None
        if "(-128)" in result.stderr:
            return None
    except (OSError, subprocess.SubprocessError):
        pass
    raise APIError(503, "picker_unavailable", "无法打开本机选择窗口。请直接输入路径。")


def open_local(path: Path) -> None:
    opener = "/usr/bin/open" if sys.platform == "darwin" else shutil.which("xdg-open")
    try:
        if opener is None:
            raise OSError
        subprocess.run([opener, str(path)], capture_output=True, timeout=10, check=True)
    except (OSError, subprocess.SubprocessError):
        raise APIError(503, "open_failed", "无法打开此结果。请复制界面上的路径，在文件管理器中打开。") from None


def acceptance(record: dict, status: str, progress: dict) -> tuple[str, Path | None, list[int]]:
    if status not in {"completed", "needs-review", "failed"}:
        return "not-run", None, []
    root = Path(record["run_root"])
    engineering, mtime = read_record(root, ENGINEERING)
    if (engineering.get("validator") != "pdf-hybrid-output-validator"
            or engineering.get("source") != record["source"]):
        return "not-run", None, []
    verdict = engineering.get("status")
    report_path = root / ENGINEERING
    fresh = mtime >= record["activated_at"]
    fingerprint = engineering.get("source_sha256")
    if fingerprint != record["source_sha256"]:
        if fingerprint is None and verdict == "failed" and fresh:
            return "failed", report_path, []
        return "not-run", None, []
    if verdict in ("failed", "needs-review") and fresh:
        return verdict, report_path, []
    if verdict != "passed":
        return "not-run", None, []
    reader = progress.get("reader_visual")
    reader = reader if isinstance(reader, dict) else {}
    if progress.get("status") == "failed" and reader.get("status") == "failed":
        return "failed", report_path, []
    receipt, _ = read_record(root, READER_RECEIPT)
    unknown = ("not-run", report_path if fresh else None, [])
    identity = ("schema", "bytes_verified", "audit_sha256", "projection_index_sha256")
    if (receipt.get("schema") != "pdf-hybrid-reader-visual-validation"
            or receipt.get("bytes_verified") is not True
            or any(reader.get(key) != receipt.get(key) for key in identity)
            or engineering.get("actual_full_pdf_coverage") is not True
            or not matching_digest(root, "index.md", engineering.get("index_sha256"))
            or not matching_digest(root, "reader/index.md", receipt.get("projection_index_sha256"))
            or not matching_digest(root, READER_AUDIT, receipt.get("audit_sha256"))):
        return unknown

    # A managed resume can add an independently verified blank-page proof while preserving the receipt.
    decision = ("status", "semantic_status", "unresolved_pages")
    if reader.get("blank_page_proof_sha256") is not None:
        if (receipt.get("status") != "needs-review"
                or not matching_digest(root, BLANK_PROOF, reader["blank_page_proof_sha256"])):
            return unknown
    elif any(reader.get(key) != receipt.get(key) for key in decision):
        return unknown

    items = reader.get("unresolved_pages")
    if reader.get("status") not in ("passed", "needs-review") or not isinstance(items, list):
        return unknown
    if reader.get("semantic_status") == "needs-review" and items:
        if all(isinstance(item, dict) and type(item.get("page")) is int
               and 0 < item["page"] <= record["total_pages"] for item in items):
            return "needs-review", root / READER_RECEIPT, sorted({item["page"] for item in items})
    if (status == "completed" and reader["status"] == "passed"
            and reader.get("semantic_status") == "resolved" and items == []):
        return "passed", report_path, []
    return unknown


def attempt_timing(backend: dict, attempt: str | None) -> tuple[str | None, int | None]:
    started = single_progress.timestamp(attempt)
    ended_at = None
    status = backend.get("status")
    if status in ACTIVE:
        ended = time.time() if backend.get("active") is True else None
    else:
        end_field = "cancelled_at" if status == "cancelled" else "completed_at"
        ended_at = backend.get(end_field)
        ended = single_progress.timestamp(ended_at)
    if started is None or ended is None or ended < started:
        return None, None
    return ended_at, int(ended - started)


def page_recognition_counts(root: Path, record: dict) -> dict[str, int]:
    summary, mtime = read_record(root, "summary.json")
    if (mtime < record["activated_at"] or summary.get("status") != "passed"
            or any(summary.get(key) != record[key] for key in ("source", "source_sha256", "run_root"))):
        return {}
    rows = summary.get("page_routes")
    total = record["total_pages"]
    if not isinstance(rows, list) or len(rows) != total:
        return {}
    counts = {}
    seen = set()
    for row in rows:
        page = row.get("page") if isinstance(row, dict) else None
        if type(page) is not int or not 1 <= page <= total or page in seen:
            return {}
        seen.add(page)
        route = "native-text" if row.get("route") == "native-only" else row.get("recognition_route")
        if route not in ("native-text", "apple-vision-ocr", "apple-vision-ocr-fallback", "lan-visual-model"):
            route = "unknown"
        counts[route] = counts.get(route, 0) + 1
    return counts


def project(record: dict, backend: dict, registered: bool) -> dict:
    root = Path(record["run_root"])
    backend_status = backend.get("status", "failed")
    active = backend_status in ACTIVE
    checkpoint, checkpoint_mtime = read_record(root, "progress.json")
    if checkpoint.get("source_sha256") != record["source_sha256"] or checkpoint.get("source") != record["source"]:
        checkpoint = {}
    progress = checkpoint if checkpoint_mtime >= record["activated_at"] else {}
    reader = progress.get("reader_visual")
    reader = reader if isinstance(reader, dict) else {}
    if isinstance(progress.get("page_completion"), dict):
        coverage = progress["page_completion"]
    else:
        coverage, coverage_mtime = read_record(root, "reports/page-completion.json") if progress else ({}, 0)
        if coverage_mtime < record["activated_at"]:
            coverage = {}
    # The manager exposes zero defaults even when no page count has been recorded.
    completed = count(coverage.get("completed_pages", progress.get(
        "completed_pages", progress.get("processed_pages", progress.get("passed_count")),
    )))
    if completed is None and progress.get("status") in ("passed", "completed"):
        completed = count(progress.get("selected_pages"))
    failed = count(coverage.get("failed_pages", progress.get("failed_pages")))
    phase = reader.get("stage") or progress.get("stage")
    if not phase and isinstance(progress.get("stages"), list) and progress["stages"]:
        last = progress["stages"][-1]
        phase = last.get("stage") if isinstance(last, dict) else None
    total = record["total_pages"]
    attempt = backend.get("resumed_at") or backend.get("started_at")
    observed = backend.get("hybrid_progress")
    live = observed if isinstance(observed, dict) else {}
    observation_time = single_progress.timestamp(live.get("updated_at"))
    bound = (live.get("attempt") == attempt and observation_time is not None
             and observation_time >= record["activated_at"] and live.get("total_pages") == total
             and all(live.get(key) == record[key] for key in ("run_id", "source", "source_sha256", "run_root")))
    progress_updated_at = None
    freshness = "not-running"
    active_pages = []
    if bound:
        completed, failed = count(live.get("completed_pages")), count(live.get("failed_pages"))
        progress_updated_at = live.get("updated_at")
        if active:
            freshness = live["freshness"] if live.get("freshness") in ("recent", "stale") else "awaiting-checkpoint"
            phase = live.get("phase")
            reported_pages = live.get("active_pages")
            if (freshness == "recent" and phase == "page-processing" and isinstance(reported_pages, list)
                    and all(type(page) is int and 0 < page <= total for page in reported_pages)):
                active_pages = sorted(set(reported_pages))
    elif active and isinstance(observed, dict):
        # Official observations with a missing or mismatching checkpoint cannot inherit package counts.
        completed, failed, phase = None, None, None
        freshness = "stale" if live.get("freshness") == "stale" else "awaiting-checkpoint"
    elif active:
        # Compatibility with an older manager. Its package checkpoint has no live page set.
        freshness = "awaiting-checkpoint"
        if progress:
            progress_updated_at = datetime.fromtimestamp(checkpoint_mtime, timezone.utc).isoformat()
            freshness = "stale" if time.time() - checkpoint_mtime >= single_progress.STALE_AFTER_SECONDS else "recent"
    elif progress:
        progress_updated_at = datetime.fromtimestamp(checkpoint_mtime, timezone.utc).isoformat()
    verdict, report_path, review_pages = acceptance(
        record, backend_status, checkpoint if backend_status == "completed" else progress,
    )
    index = fixed_path(root, "index.md") if not active else None
    status = backend_status
    if backend_status == "completed" and verdict != "passed":
        status = "failed" if verdict == "failed" else "needs-review"
    elif backend_status == "completed" and index is None:
        status = "failed"
    elif backend_status == "failed" and verdict == "needs-review":
        status = "needs-review"
    elif backend_status == "needs-review" and verdict == "failed":
        status = "failed"
    messages = {
        "queued": "任务正在等待启动。", "running": "正在转换 PDF。",
        "paused": "转换已暂停。排除暂停原因后可以继续。",
        "cancelled": "转换已取消。可以从已保存的进度继续。",
        "budget-exhausted": "本次转换已达到运行限制。可以尝试继续转换。",
        "completed": "转换已完成，并通过独立验收。可以打开 Markdown。",
        "needs-review": "当前结果需要复核。请查看可用的验收报告和结果文件。",
        "failed": "转换未能完成。请查看可用的报告或结果目录，再决定是否继续。",
    }
    if backend_status == "completed" and verdict == "not-run":
        messages["needs-review"] = "转换已停止，但无法核对验收报告与 Markdown。请查看结果目录。"
    if review_pages:
        messages["needs-review"] = "文件校验已通过。请打开读者层验收报告，核对待复核页面。"
    if backend_status == "completed" and verdict == "passed" and index is None:
        messages["failed"] = "找不到验收对应的 Markdown 文件。请检查结果目录。"
    recovery_hint = None
    if status == "failed" and progress.get("status") == "failed":
        runtime, runtime_mtime = read_record(root, "acceptance.json")
        checks = runtime.get("checks")
        if (runtime_mtime >= record["activated_at"] and runtime.get("status") == "failed"
                and all(runtime.get(key) == record[key] for key in ("source", "source_sha256"))
                and isinstance(checks, dict) and checks.get("no_background_processes") is False):
            recovery_hint = "运行检查发现仍有处理同一 PDF 的进程。请查看转换日志，确认该来源已停止转换，再继续原任务。"
    if not registered:
        messages["failed"] = "本次转换未完成后台登记。请重新开始转换。"
    if status != "completed":
        index = None
    if status == "completed" and completed is None:
        # An independent full-coverage pass also covers an unchanged, reused checkpoint.
        completed, failed = total, 0
    ended_at, elapsed = attempt_timing(backend, attempt)
    return {
        "run_id": record["run_id"], "source": record["source"], "source_type": "pdf",
        "task_type": backend.get("task_type"),
        "page_recognition_counts": page_recognition_counts(root, record) if backend_status == "completed" else {},
        "source_sha256": record["source_sha256"], "output_root": record["output_root"], "run_root": str(root),
        "status": status, "backend_status": backend_status, "updated_at": backend.get("updated_at"),
        "phase": phase if active and isinstance(phase, str) else None,
        "phase_label": "正在核对 Markdown 的页面内容" if active and phase == "reader_visual_projection" else None,
        "attempt": attempt, "attempt_ended_at": ended_at, "elapsed_seconds": elapsed,
        "progress_updated_at": progress_updated_at, "progress_freshness": freshness,
        "active_pages": active_pages, "current_page": active_pages[0] if len(active_pages) == 1 else None,
        "completed_pages": completed if completed is not None and completed <= total else None,
        "failed_pages": failed if failed is not None and failed <= total else None, "total_pages": total,
        "validation_status": verdict, "validation_report_path": str(report_path) if report_path else None,
        "review_pages": review_pages,
        "markdown_path": str(index) if index else None, "message": messages[status], "recovery_hint": recovery_hint,
        "can_cancel": active and backend.get("active") is True,
        "can_resume": registered and backend_status in RESUMABLE and status != "needs-review",
        "can_open_markdown": index is not None, "can_open_directory": not active and fixed_path(root, ".", directory=True) is not None,
        "can_open_report": report_path is not None,
    }


class SingleBook:
    def __init__(self, state_dir: Path, default_output: Path):
        self.state_dir = state_dir
        self.manager_state = state_dir / "tasks"
        self.default_output = default_output
        self.lock = threading.Lock()
        self.picker_lock = threading.Lock()
        self.pending = None

    def info(self):
        return {"default_output_root": str(self.default_output), "native_picker": sys.platform == "darwin", "pdf_import": True}

    def registration(self) -> dict | None:
        path = self.state_dir / "current.json"
        if not os.path.lexists(path):
            return None
        record, _ = read_record(self.state_dir, path.name)
        run_id = record.get("run_id")
        try:
            output = Path(record["output_root"])
            root = Path(record["run_root"])
            if (isinstance(run_id, str) and RUN_ID.fullmatch(run_id) and Path(record["source"]).is_absolute()
                    and output.is_absolute() and root.parent == output and root != output
                    and root.resolve() == root and output.resolve() == output
                    and isinstance(record.get("source_sha256"), str)
                    and count(record.get("total_pages"), page=True) is not None
                    and type(record.get("activated_at")) in (int, float)):
                return record
        except (KeyError, OSError, RuntimeError, ValueError, TypeError):
            pass
        raise APIError(503, "invalid_registration", "无法核对当前任务的本地记录。请保留结果目录并检查应用状态目录。")

    def save(self, record: dict) -> None:
        self.state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=self.state_dir, delete=False, mode="w", encoding="utf-8") as handle:
            temporary = Path(handle.name)
            try:
                json.dump(record, handle, ensure_ascii=False)
                handle.flush()
                os.replace(temporary, self.state_dir / "current.json")
            finally:
                temporary.unlink(missing_ok=True)

    def command(self, action, *arguments):
        return manager_command(self.manager_state, action, *arguments)

    def snapshot(self, record: dict, backend: dict | None = None) -> dict:
        run_id = record["run_id"]
        relative = f"{run_id}/progress-current.json"
        registered = fixed_path(self.manager_state, relative) is not None
        if backend is None:
            backend = self.command("status", run_id) if registered else {}
        if registered or backend:
            status = backend.get("status")
            if (backend.get("run_id") != run_id or backend.get("task_type") != TASK_TYPE
                    or any(backend.get(key) != record[key] for key in ("source", "output_root", "run_root"))
                    or not isinstance(status, str) or status not in KNOWN_STATUSES):
                raise APIError(503, "backend_state_unavailable", "暂时无法核对当前任务状态。请刷新后重试。")
        # A detached resume may succeed while the HTTP process is shutting down.
        state, _ = read_record(self.manager_state, relative) if registered else ({}, 0)
        resumed_at = state.get("resumed_at")
        if isinstance(resumed_at, str):
            try:
                instant = datetime.fromisoformat(resumed_at)
                if instant.tzinfo is not None:
                    record = {**record, "activated_at": max(record["activated_at"], instant.timestamp())}
            except (OSError, OverflowError, ValueError):
                pass
        task = project(record, backend, registered)
        log = fixed_path(self.manager_state, f"{run_id}/run.log") if task["status"] == "failed" else None
        task.update(log_path=str(log) if log else None, can_open_log=log is not None)
        task["imported_source"] = Path(record["source"]).is_relative_to(self.state_dir / IMPORTED_SOURCES)
        return task

    def current(self):
        with self.lock:
            record = self.registration()
            return {"task": self.snapshot(record) if record else None}

    def import_source(self, name: str, content: BinaryIO, length: int) -> dict:
        with self.lock:
            record = self.registration()
            task = self.snapshot(record) if record else None
            if task and task["backend_status"] in ACTIVE:
                raise APIError(409, "task_active", "已有一本 PDF 正在转换。请等待完成后再添加文件。", task=task)

        first = content.read(min(length, 1024))
        if b"%PDF-" not in first:
            raise APIError(400, "unreadable_pdf", "无法读取这个 PDF。请确认文件可直接打开，再重新选择。")
        imports = self.state_dir / IMPORTED_SOURCES
        imports.mkdir(mode=0o700, parents=True, exist_ok=True)
        if imports.resolve() != imports:
            raise APIError(409, "import_unavailable", "无法使用本机副本目录。请通过文件路径选择 PDF。")
        digest = hashlib.sha256(first)
        with tempfile.NamedTemporaryFile(dir=imports) as draft:
            draft.write(first)
            remaining = length - len(first)
            while remaining:
                block = content.read(min(remaining, 1024 * 1024))
                if not block:
                    raise APIError(400, "incomplete_import", "文件传输中断。请重新拖入 PDF。")
                draft.write(block)
                digest.update(block)
                remaining -= len(block)
            draft.flush()
            sha256 = digest.hexdigest()
            directory = imports / sha256
            directory.mkdir(mode=0o700, exist_ok=True)
            if directory.resolve() != directory:
                raise APIError(409, "import_unavailable", "无法使用本机副本目录。请通过文件路径选择 PDF。")
            target = directory / name
            try:
                os.link(draft.name, target)
            except FileExistsError:
                if not matching_digest(directory, name, sha256):
                    raise APIError(409, "import_changed", "同名本机副本已变动。请通过文件路径选择原 PDF。") from None
        return {"path": str(target)}

    def paths(self, body: dict) -> tuple[Path, Path]:
        source = path_value(body.get("source"), "PDF 文件", "invalid_source")
        if source.suffix.lower() != ".pdf" or not source.is_file():
            raise APIError(400, "invalid_source", "请选择电脑上已有的 PDF 文件。")
        if "output_root" in body and "output" in body and body["output_root"] != body["output"]:
            raise APIError(400, "invalid_output", "请输入一个保存位置。")
        output = path_value(body.get("output_root", body.get("output")), "保存目录", "invalid_output")
        if (output == output.parent or output.is_relative_to(self.state_dir)
                or any(output.is_relative_to(static) for static in (STATIC, CANDIDATE_STATIC))):
            raise APIError(400, "invalid_output", "请选择可以保存结果的个人文件夹。")
        ancestor = output
        while not ancestor.exists() and ancestor != ancestor.parent:
            ancestor = ancestor.parent
        if not ancestor.is_dir() or not os.access(ancestor, os.W_OK | os.X_OK):
            raise APIError(400, "invalid_output", "无法写入此保存位置。请选择一个可写的文件夹。")
        return source, output

    def prepare(self, source: Path, output: Path, task: dict | None, facts) -> dict:
        digest, total, _ = facts
        _, root = resolve_package_target(output, source, include_timestamp=True)
        resume_id = None
        if (task and task["can_resume"]
                and (task["source"], task["output_root"], task["source_sha256"]) == (str(source), str(output), digest)):
            root, resume_id = Path(task["run_root"]), task["run_id"]
        return {
            "source": str(source), "output_root": str(output), "run_root": str(root), "source_type": "pdf",
            "source_sha256": digest, "total_pages": total, "token": uuid.uuid4().hex, "resume_run_id": resume_id,
        }

    def preflight(self, body):
        source, output = self.paths(body)
        facts = source_facts(source)
        with self.lock:
            record = self.registration()
            result = self.prepare(source, output, self.snapshot(record) if record else None, facts)
            self.pending = result, facts[2], time.monotonic() + 900
            return {"preflight": result, "run_root": result["run_root"],
                    "sha256": result["source_sha256"], "total": result["total_pages"]}

    def start_plan(self, body, source, output):
        token = body.get("preflight_token")
        plan, identity, deadline = self.pending or ({}, (), 0)
        expected = {"preflight_token": plan.get("token"), "run_root": plan.get("run_root"), "sha256": plan.get("source_sha256")}
        binding = {key: value for key, value in expected.items() if key in body}
        if token is None and binding.keys() != {"run_root", "sha256"}:
            raise APIError(409, "preflight_changed", "请重新确认文件和保存位置后开始。")
        try:
            matches = (time.monotonic() < deadline and all(body[key] == value for key, value in binding.items())
                       and (str(source), str(output)) == (plan.get("source"), plan.get("output_root"))
                       and identity == file_identity(source))
        except OSError:
            matches = False
        if not matches:
            raise APIError(409, "preflight_changed", "文件、保存位置或预检已变化。请重新确认后开始。")
        return plan

    def start(self, body):
        source, output = self.paths(body)
        with self.lock:
            previous = self.registration()
            task = self.snapshot(previous) if previous else None
            if task and task["backend_status"] in ACTIVE:
                raise APIError(409, "task_active", "已有一本 PDF 正在转换。请等待完成或取消当前任务。", task=task)
            plan = self.start_plan(body, source, output)
            if task and task["can_resume"] and all(task[key] == plan[key] for key in ("source", "output_root", "source_sha256")):
                raise APIError(409, "resume_existing", "这本书已有可继续的任务。请选择继续转换。", task=task)
            root = Path(plan["run_root"])
            try:
                output.mkdir(parents=True, exist_ok=True)
                root.mkdir()
            except FileExistsError:
                raise APIError(409, "package_exists", "预检显示的结果目录已被使用。请重新确认保存位置。") from None
            except OSError:
                raise APIError(400, "invalid_output", "无法创建结果目录。请选择另一个可写的文件夹。") from None
            record = {key: plan[key] for key in ("source", "output_root", "run_root", "source_sha256", "total_pages")}
            record.update(run_id=f"book-{uuid.uuid4().hex}", activated_at=time.time())
            self.save(record)
            self.pending = None
            result = self.command(
                "start", "--task-type", TASK_TYPE, "--source", str(source), "--output-root", str(output),
                "--run-root", str(root), "--pages", "all", "--run-id", record["run_id"],
            )
            return self.after_launch(record, result)

    def after_launch(self, record, result):
        task = self.snapshot(record)
        if result.get("status") != "started":
            raise APIError(502, "launch_failed", "转换服务未能启动本次任务。请查看当前状态后重试。", task=task)
        return {"task": task}

    def current_record(self, body):
        record = self.registration()
        if not record or body.get("run_id") != record["run_id"]:
            raise APIError(404, "unknown_task", "此任务已不在当前界面中。请刷新状态。")
        return record

    def control(self, action, body):
        with self.lock:
            record = self.current_record(body)
            task = self.snapshot(record)
            run_id = record["run_id"]
            if action == "cancel" and "attempt" in body and body["attempt"] != task["attempt"]:
                raise APIError(409, "attempt_changed", "任务已进入另一次运行。请查看当前状态后再停止。", task=task)
            if action == "cancel" and (task["can_cancel"] or task["backend_status"] == "cancelled"):
                return {"task": self.snapshot(record, self.command("cancel", run_id))}
            if action == "resume" and task["can_resume"]:
                digest, _, _ = source_facts(Path(record["source"]))
                if digest != record["source_sha256"]:
                    raise APIError(409, "source_changed", "原 PDF 已改变。请放回原文件，或用当前文件开始新的转换。", task=task)
                result = self.command("resume", run_id)
                return self.after_launch(record, result)
            raise APIError(409, "action_unavailable", "当前状态无法执行此操作。请查看任务状态。", task=task)

    def pick(self, body):
        kind = body.get("kind")
        if kind not in ("source", "output"):
            raise APIError(400, "invalid_picker", "请选择 PDF 或保存目录。")
        if not self.picker_lock.acquire(blocking=False):
            raise APIError(409, "picker_busy", "已有一个选择窗口打开。")
        try:
            return {"path": native_pick(kind)}
        finally:
            self.picker_lock.release()

    def open_result(self, body):
        kinds = {"markdown": "markdown_path", "directory": "run_root", "report": "validation_report_path", "log": "log_path"}
        kind = body.get("kind")
        if not isinstance(kind, str) or kind not in kinds:
            raise APIError(400, "invalid_result", "请选择要打开的结果。")
        with self.lock:
            record = self.current_record(body)
            task = self.snapshot(record)
            if not task[f"can_open_{kind}"]:
                raise APIError(409, "result_unavailable", "这个结果暂时无法打开。请刷新任务状态。", task=task)
            root = self.manager_state if kind == "log" else Path(record["run_root"])
            relative = Path(task[kinds[kind]]).relative_to(root).as_posix()
            path = fixed_path(root, relative, directory=kind == "directory")
            if path is None:
                raise APIError(404, "result_unavailable", "找不到这个结果文件。请刷新任务状态。")
        open_local(path)
        return {"ok": True}


class Server(ThreadingHTTPServer):
    def __init__(self, port, app, static=STATIC):
        super().__init__(("127.0.0.1", port), Handler)
        self.app = app
        self.static = static


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def local_request(self):
        hosts = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
        host, origin = self.headers.get("Host"), self.headers.get("Origin")
        if (host not in hosts or origin not in (None, f"http://{host}")
                or self.headers.get("Sec-Fetch-Site") not in (None, "none", "same-origin")):
            raise APIError(403, "local_only", "请从本机应用地址访问。")

    def json_body(self):
        if self.headers.get_content_type() != "application/json" or self.headers.get("Transfer-Encoding"):
            raise APIError(415, "invalid_content_type", "操作请求必须使用 JSON。")
        length = self.headers.get("Content-Length", "")
        if not re.fullmatch(r"[0-9]{1,5}", length) or not 0 < int(length) <= MAX_REQUEST:
            raise APIError(400, "invalid_request", "操作请求为空或太长。")
        try:
            raw = self.rfile.read(int(length))
            body = json.loads(raw)
            if len(raw) == int(length) and isinstance(body, dict):
                return body
        except (ValueError, RecursionError):
            pass
        raise APIError(400, "invalid_json", "无法读取操作请求。")

    def import_pdf(self, app):
        if self.headers.get_content_type() != "application/pdf" or self.headers.get("Transfer-Encoding"):
            raise APIError(415, "invalid_content_type", "请拖入一本 PDF 文件。")
        length = self.headers.get("Content-Length", "")
        if not re.fullmatch(r"[0-9]{1,19}", length) or not int(length):
            raise APIError(400, "invalid_request", "无法读取拖入的文件大小。请重新拖入 PDF。")
        try:
            name = unquote(self.headers.get("X-PDF-Name", ""), errors="strict")
        except UnicodeError:
            name = ""
        if (Path(name).suffix.lower() != ".pdf" or len(name.encode("utf-8")) > 255
                or re.search(r"[/\\\x00-\x1f\x7f]", name)):
            raise APIError(400, "invalid_source", "请拖入一本文件名以 .pdf 结尾的文件。")
        return app.import_source(name, self.rfile, int(length))

    def respond(self, status, data, mime="application/json; charset=utf-8"):
        if isinstance(data, dict):
            data = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(data)

    def static_file(self, raw):
        path = unquote(raw)
        relative = "index.html" if path == "/" else path.removeprefix("/")
        mime = STATIC_TYPES.get(Path(relative).suffix.lower())
        if mime and not any(part.startswith(".") for part in relative.split("/")):
            target = fixed_path(self.server.static, relative)
            if target:
                data, _ = read_bytes(target)
                self.respond(200, data, mime)
                return
        raise APIError(404, "not_found", "找不到应用页面或文件。")

    def dispatch(self, *, post):
        try:
            self.local_request()
            path = urlsplit(self.path).path
            app = self.server.app
            if post and path == "/api/source/import":
                self.respond(200, self.import_pdf(app))
            elif post:
                actions = {"/api/preflight": app.preflight, "/api/start": app.start, "/api/pick": app.pick,
                           "/api/open": app.open_result, "/api/cancel": lambda body: app.control("cancel", body),
                           "/api/resume": lambda body: app.control("resume", body),
                           "/api/pick/source": lambda body: app.pick({"kind": "source"}),
                           "/api/pick/output": lambda body: app.pick({"kind": "output"})}
                if path not in actions:
                    raise APIError(404, "not_found", "找不到此应用操作。")
                self.respond(200, actions[path](self.json_body()))
            elif path in ("/api/task", "/api/status"):
                self.respond(200, app.current())
            elif path == "/api/info":
                self.respond(200, app.info())
            else:
                self.static_file(path)
        except APIError as exc:
            self.respond(exc.status, exc.payload)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        except (OSError, ValueError) as exc:
            self.log_error("Local workbench request failed (%s)", type(exc).__name__)
            self.respond(500, {"error": {"code": "local_error", "message": "应用暂时无法完成请求。请检查文件和目录后重试。"}})

    def do_GET(self):
        self.dispatch(post=False)

    def do_POST(self):
        self.dispatch(post=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--state-dir", type=Path, default=DEFAULT_STATE)
    parser.add_argument("--default-output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--ui", choices=("current", "candidate"), default="current")
    args = parser.parse_args()
    state = args.state_dir.expanduser().resolve()
    try:
        state.mkdir(mode=0o700, parents=True, exist_ok=True)
        with (state / "service.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                parser.exit(1, "同一个状态目录已有一个应用服务在运行。\n")
            app = SingleBook(state, args.default_output.expanduser().resolve())
            with Server(args.port, app, CANDIDATE_STATIC if args.ui == "candidate" else STATIC) as server:
                print(f"http://127.0.0.1:{server.server_port}/", flush=True)
                server.serve_forever()
    except KeyboardInterrupt:
        pass
    except (OSError, OverflowError) as exc:
        parser.exit(1, f"无法启动本地应用（{exc}）。\n")


if __name__ == "__main__":
    main()
