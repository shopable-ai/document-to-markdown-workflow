#!/usr/bin/env python3
"""Local PDF conversion preview backed by managed MinerU collections."""
from __future__ import annotations

import argparse
import ctypes
import errno
import fcntl
import hashlib
import io
import ipaddress
import json
import logging
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from adapters.lan_pdf_markdown_batch import (  # noqa: E402
    FLAT_LAYOUT, MINERU_STAGE_NAME, SourceEntry, _active_conversion_processes,
    _child_log_root, _registered_mineru_attempts, run_root_for_entry,
)
from adapters.mineru_pdf_runtime import MAX_BOOK_JOBS, conversion_stage_prefix  # noqa: E402
from adapters.mineru_reviewed_pages import InvalidPageReview, bound_reviews  # noqa: E402
from adapters.pdf_background_task import _process_group_members, status_task as manager_status_task  # noqa: E402
from preview import book_export, book_format, ebook_converter  # noqa: E402
from workbench.single_book_server import (  # noqa: E402
    APIError, file_identity, fixed_path, manager_command, matching_digest, native_pick, open_local, source_facts,
)

_ORIGINAL_MANAGER_COMMAND = manager_command

DEFAULT_STATE = Path.home() / ".codex" / "pdf-conversion-preview"
DEFAULT_OUTPUT = ROOT / "runs" / "preview"
API = "/api/preview/"
ACTIVE = {"queued", "running"}
RESUMABLE = {"paused", "cancelled", "failed", "budget-exhausted", "completed", "needs-review"}
HISTORY_BATCH_STATUSES = RESUMABLE - {"paused"}
OPENABLE = {"passed", "needs-review", "failed"}
REPORT = "reports/validation-result.json"
INDEX = "reader/index.md"
MAX_JSON = 512 * 1024
MAX_PDF = 2 * 1024**3
MAX_PATH_IMPORT = 500
MAX_PREFLIGHT_ITEMS = 1000
MAX_HISTORY_ITEMS = 2000
# Increment only when the relevant, independently validated recovery behavior changes.
EPUB_CONVERSION_REVISION = 2
PDF_PAGE_REPAIR_REVISION = 3
PDF_PAGE_REPAIR_FAILURE_LIMIT = 2
PDF_REPAIR_TOOLS = ("pdfinfo", "pdftotext", "pdftoppm", "pandoc")
PDF_PAGE_EVIDENCE_TOOLS = ("pdfinfo", "pdftotext", "pdftoppm")
PDF_REPAIR_STAGES = {"prepare": "准备异常页处理", "baseline": "核验原包", "probe": "探测异常页",
                     "checkpoint": "写入检查点", "candidate": "生成候选包", "validation": "独立验收整本",
                     "report": "保存验收报告"}
PDF_REPAIR_ERRORS = {"timeout": "工具执行超时", "storage": "磁盘空间不足", "missing": "缺少文件或工具",
                     "permission": "访问被拒绝", "tool-error": "工具执行失败", "evidence": "证据或校验条件不满足",
                     "io": "读写失败", "worker": "处理线程出错"}


def repair_tool_facts(tool: str) -> list | None:
    try:
        if executable := shutil.which(tool):
            path = Path(executable).resolve(strict=True)
            return [str(path), *file_identity(path)]
    except OSError:
        pass
    return None


def repair_free_space(path: Path) -> int:
    try:
        while not path.exists() and path != path.parent:
            path = path.parent
        return shutil.disk_usage(path).free
    except OSError:
        return 0


def repair_rules_fingerprint() -> str | None:
    try:
        from adapters.repair_mineru_pages import checkpoint_rules

        return checkpoint_rules()
    except (ImportError, OSError):
        return None


def repair_failure_signature(exc: Exception) -> dict:
    io_codes = {errno.ENOSPC: "storage", errno.EDQUOT: "storage", errno.ENOENT: "missing",
                errno.EACCES: "permission", errno.EPERM: "permission"}
    signature = {"stage": getattr(exc, "page_repair_stage", "prepare"), "page": getattr(exc, "page_repair_page", None)}
    command = getattr(exc, "cmd", None) or getattr(exc, "filename", None)
    if isinstance(command, (list, tuple)):
        command = command[0] if command else None
    tool = Path(command).name if isinstance(command, str) else None
    if tool in PDF_REPAIR_TOOLS:
        signature["tool"] = tool
    if isinstance(exc, subprocess.TimeoutExpired):
        signature["code"] = "timeout"
    elif isinstance(exc, subprocess.CalledProcessError):
        signature.update(code="tool-error", returncode=exc.returncode)
    elif isinstance(exc, OSError):
        signature.update(code=io_codes.get(exc.errno, "io"), errno=exc.errno)
    else:
        signature["code"] = "evidence" if isinstance(exc, ValueError) else "worker"
    return signature


def repair_failure_reason(failure: dict) -> str:
    signature = failure["signature"]
    stage = PDF_REPAIR_STAGES[signature["stage"]]
    page = f"（物理页 {signature['page']}）" if signature.get("page") is not None else ""
    tool = f"（{signature['tool']}）" if signature.get("tool") else ""
    return f"{stage}{page}失败。{PDF_REPAIR_ERRORS[signature['code']]}{tool}。"

TRANSIENT_IO_ERRORS = {errno.EAGAIN, errno.EBUSY, errno.EINTR, errno.ETIMEDOUT}
BLOCK = 1024**2
ID = re.compile(r"[a-f0-9]{32}\Z")
SHA256_HEX = re.compile(r"[a-f0-9]{64}\Z")
UPLOAD_DRAFT = re.compile(r"\.upload-[a-z0-9_]{8}\Z")
WRITE_DRAFT = re.compile(r"\.write-[a-z0-9_]{8}\Z")
PARTIAL_REGISTRATION = re.compile(r"\.partial-collection-[a-f0-9]{24}-[a-f0-9]{32}\Z")
REGISTRATION_DRAFT_FILE = re.compile(r"(?:\.state\.lock|source-list\.txt|\.progress-current\.json\.\d+\.tmp)\Z")
LAN_NETWORKS = tuple(map(ipaddress.ip_network, (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8", "fc00::/7", "::1/128",
)))
VISION_ORIGIN = re.compile(r"(https?)://(\[[0-9a-f:]+\]|[a-z0-9.-]+)(?::([0-9]{1,5}))?/?", re.I | re.ASCII)
DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", re.I | re.ASCII)
OLLAMA_MODEL = re.compile(r"[a-zA-Z0-9_][a-zA-Z0-9_.:/-]{0,199}")
MINERU_LOG_TIME = (
    rb"(?:(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?) ?"
    rb"(Z|[+-]\d{2}:?\d{2}) \| [A-Z]{1,8} {1,8}\| )?"
)
MINERU_WINDOW = re.compile(
    MINERU_LOG_TIME + rb"mineru\.backend\.analysis\.pdf\.window:_log_processing_window:\d+ - "
    rb"Hybrid processing window (\d{1,9})/(\d{1,9}): pages (\d{1,9})-(\d{1,9})/(\d{1,9}) \((\d{1,9}) pages\)\r?\n"
)
MINERU_INFERENCE_DONE = re.compile(
    MINERU_LOG_TIME + rb"mineru\.backend\.analyze:_log_infer_performance:\d+ - "
    rb"model_list infer finished, file_suffix=pdf, pages=(\d{1,9}),"
)
MINERU_TQDM_STAGE = re.compile(
    rb"(?:^|[\r\n])("
    rb"Loading weights|Layout Predict|Table orientation(?: det| rec)?|"
    rb"MFR Predict|Table-wireless Predict|OCR-det|OCR-rec Predict|OCR-rec|OCR-seal"
    rb"):\s*(\d{1,3})%\|[^|\r\n]*\|\s*(\d{1,9})/(\d{1,9})"
)
MINERU_FLASH_PP_LAYOUT = re.compile(
    MINERU_LOG_TIME + rb"mineru\.backend\.analysis\.pdf\.window:process_pdf_windows:\d+ - "
    rb"Flash TXT used PP layout on (\d{1,9})/(\d{1,9}) flagged pages"
)
MINERU_TQDM_SPECS: dict[bytes, tuple[str, str, tuple[float, float] | None]] = {
    b"Loading weights": ("loading-weights", "加载推理模型", None),
    b"Layout Predict": ("layout", "版面分析", (0.00, 0.12)),
    b"Table orientation": ("table-orientation", "表格方向检测", (0.12, 0.14)),
    b"Table orientation det": ("table-orientation", "表格方向检测", (0.12, 0.14)),
    b"Table orientation rec": ("table-orientation", "表格方向检测", (0.12, 0.14)),
    b"MFR Predict": ("mfr", "公式识别", (0.14, 0.24)),
    b"Table-wireless Predict": ("table-rec", "表格识别", (0.24, 0.34)),
    b"OCR-det": ("ocr-det", "文字区域检测", (0.14, 0.34)),
    b"OCR-rec Predict": ("ocr-rec", "文字识别", (0.34, 0.96)),
    b"OCR-rec": ("ocr-rec", "文字与公式识别", (0.34, 0.96)),
    b"OCR-seal": ("ocr-seal", "印章识别", (0.96, 0.98)),
}
MINERU_CHECKPOINT_OVERLAP = 512  # Longer than any bounded checkpoint or tqdm pattern.
_LOG_PROGRESS_LOCK = threading.Lock()
_LOG_PROGRESS_CACHE: dict[tuple[str, int, int, int], dict] = {}
_LOG_PROGRESS_CACHE_MAX = 64
IMAGE_TYPES = {
    ".apng": "image/apng", ".avif": "image/avif", ".bmp": "image/bmp", ".gif": "image/gif",
    ".ico": "image/x-icon", ".jpeg": "image/jpeg", ".jpg": "image/jpeg", ".png": "image/png",
    ".svg": "image/svg+xml", ".tif": "image/tiff", ".tiff": "image/tiff", ".webp": "image/webp",
}
STATIC = {"index.html", "conversion.js", "ebook-md-workbench.html",
          "pdf-to-markdown-workbench-r2.html", "single-pdf-to-markdown.html"}
UPLOAD_MIMES = {
    "application/pdf",
    "application/octet-stream",
    "application/epub+zip",
    "application/x-mobipocket-ebook",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "application/msword",
    "application/vnd.oasis.opendocument.text",
    "application/rtf",
    "text/rtf",
    "text/html",
    "application/xhtml+xml",
    "text/plain",
    "text/markdown",
}


def read_record(root: Path, relative: str) -> dict:
    if path := fixed_path(root, relative):
        try:
            value = json.loads(path.read_bytes())
            if isinstance(value, dict):
                return value
        except (OSError, ValueError, RecursionError):
            pass
    return {}


def concurrency_policy() -> dict:
    count_available = getattr(os, "process_cpu_count", os.cpu_count)
    cpu_cores = count_available() or os.cpu_count()
    memory = None
    try:
        if sys.platform == "darwin":
            result = subprocess.run(["/usr/sbin/sysctl", "-n", "hw.memsize"], capture_output=True,
                                    check=True, timeout=2)
            memory = int(result.stdout)
        else:
            pages, size = os.sysconf("SC_PHYS_PAGES"), os.sysconf("SC_PAGE_SIZE")
            if pages > 0 and size > 0:
                memory = pages * size
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    memory_gib = memory // (1024 ** 3) if memory and memory > 0 else None
    # Keep 4 GiB for the host and budget 8 GiB for each concurrent MinerU process.
    memory_limit = max(1, ((memory_gib or 0) - 4) // 8)
    max_jobs = min(MAX_BOOK_JOBS, max(1, (cpu_cores or 1) // 2), memory_limit)
    return {"cpu_cores": cpu_cores, "memory_gib": memory_gib,
            "recommended": min(max_jobs, max(1, (cpu_cores or 1) // 4)), "max": max_jobs}


def mineru_page_progress(
    root: Path, attempt: str, total: int, *, published: Path | None = None,
) -> tuple[int | None, dict | None]:
    processed, window, _ = mineru_page_checkpoint(root, attempt, total, published=published)
    return processed, window


def _empty_log_state() -> dict:
    return {
        "processed": None,
        "window": None,
        "checkpoint": None,
        "first_window_at": None,
        "window_fraction": 0.0,
        "substage": None,
        "done": False,
    }


def _scan_mineru_log_chunk(
    data: bytes, data_offset: int, min_end_offset: int, state: dict, total: int,
) -> None:
    if state["done"]:
        return
    events: list[tuple[int, int, str, re.Match]] = []
    for tag, pattern in (
        ("done", MINERU_INFERENCE_DONE),
        ("window", MINERU_WINDOW),
        ("tqdm", MINERU_TQDM_STAGE),
        ("flash_pp", MINERU_FLASH_PP_LAYOUT),
    ):
        for match in pattern.finditer(data):
            if data_offset + match.end() > min_end_offset:
                events.append((data_offset + match.start(), data_offset + match.end(), tag, match))
    events.sort(key=lambda item: (item[0], item[1]))
    for _, _, tag, match in events:
        if tag == "done":
            if int(match[3]) == total:
                state["processed"] = total
                state["window"] = None
                state["checkpoint"] = mineru_log_timestamp(match)
                state["window_fraction"] = 1.0
                state["substage"] = {"phase": "packaging", "label": "整理读者稿件与资产", "done": None, "total": None}
                state["done"] = True
                return
        elif tag == "window":
            index, windows, first, last, pages, size = map(int, match.groups()[2:])
            processed = state["processed"]
            if (pages == total and 1 <= index <= windows <= total and 1 <= first <= last <= total
                    and size == last - first + 1 and (index == 1) == (first == 1)
                    and (index == windows) == (last == total)
                    and (processed is None or first - 1 > processed)):
                ts = mineru_log_timestamp(match)
                state["processed"] = first - 1
                state["window"] = {"first": first, "last": last}
                state["checkpoint"] = ts
                if state["first_window_at"] is None and ts is not None:
                    state["first_window_at"] = ts
                state["window_fraction"] = 0.0
                state["substage"] = None
        elif tag == "tqdm":
            raw_label, _, done_raw, total_raw = match.groups()
            spec = MINERU_TQDM_SPECS.get(raw_label)
            if spec is None:
                continue
            phase, label, span_range = spec
            stage_done, stage_total = int(done_raw), int(total_raw)
            if stage_total > 0:
                ratio = min(1.0, max(0.0, stage_done / stage_total))
                if span_range is not None and state["window"] is not None:
                    lo, hi = span_range
                    state["window_fraction"] = max(state["window_fraction"], lo + (hi - lo) * ratio)
                state["substage"] = {"phase": phase, "label": label, "done": stage_done, "total": stage_total}
        elif tag == "flash_pp":
            flagged_done, flagged_total = int(match[3]), int(match[4])
            state["substage"] = {
                "phase": "flash-layout", "label": "疑难页版面分析",
                "done": flagged_done, "total": flagged_total,
            }


def _tail_digest(stream, end_offset: int) -> bytes:
    start = max(0, end_offset - MINERU_CHECKPOINT_OVERLAP)
    stream.seek(start)
    return hashlib.blake2b(stream.read(end_offset - start), digest_size=16).digest()


def mineru_log_details(
    root: Path, attempt: str, total: int, *, published: Path | None = None,
) -> dict:
    """Recover confirmed page checkpoints and current sub-stage progress from this attempt's log."""
    empty = _empty_log_state()
    try:
        if published is None:
            stages = list(root.glob(conversion_stage_prefix(attempt) + "*"))
            if len(stages) != 1:
                return empty
            log_root = stages[0]
        else:
            log_root = published
        path = fixed_path(log_root, "evidence/converter.log")
        if path is None:
            return empty
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                return empty
            file_size = info.st_size
            cache_key = (str(path), total, info.st_dev, info.st_ino)
            with _LOG_PROGRESS_LOCK:
                cached = _LOG_PROGRESS_CACHE.get(cache_key)
            state = _empty_log_state()
            start_pos = 0
            overlap = b""
            if cached is not None and file_size >= cached["size"]:
                if file_size == cached["size"] and info.st_mtime_ns == cached["mtime_ns"]:
                    return {**cached["state"]}
                if cached["size"] > 0 and _tail_digest(stream, cached["size"]) == cached["tail_digest"]:
                    state = {**cached["state"]}
                    if file_size == cached["size"]:
                        return state
                    overlap_start = max(0, cached["size"] - MINERU_CHECKPOINT_OVERLAP)
                    stream.seek(overlap_start)
                    overlap = stream.read(cached["size"] - overlap_start)
                    start_pos = cached["size"]
            if start_pos == 0:
                stream.seek(0)
            pos = start_pos
            remaining = file_size - start_pos
            while remaining and not state["done"] and (chunk := stream.read(min(BLOCK, remaining))):
                remaining -= len(chunk)
                data_offset = pos - len(overlap)
                data = overlap + chunk
                _scan_mineru_log_chunk(data, data_offset, pos, state, total)
                pos += len(chunk)
                overlap = data[-MINERU_CHECKPOINT_OVERLAP:]
            tail_digest = _tail_digest(stream, file_size)
            with _LOG_PROGRESS_LOCK:
                if len(_LOG_PROGRESS_CACHE) >= _LOG_PROGRESS_CACHE_MAX:
                    _LOG_PROGRESS_CACHE.pop(next(iter(_LOG_PROGRESS_CACHE)))
                _LOG_PROGRESS_CACHE[cache_key] = {
                    "size": file_size,
                    "mtime_ns": info.st_mtime_ns,
                    "tail_digest": tail_digest,
                    "state": {**state},
                }
            return state
    except OSError:
        return empty


def mineru_page_checkpoint(
    root: Path, attempt: str, total: int, *, published: Path | None = None,
) -> tuple[int | None, dict | None, datetime | None]:
    """Recover the highest confirmed page count from this attempt's growing log."""
    details = mineru_log_details(root, attempt, total, published=published)
    return details["processed"], details["window"], details["checkpoint"]


def mineru_log_timestamp(match: re.Match) -> datetime | None:
    if match[1] is not None:
        return timestamp((match[1] + match[2]).decode("ascii"))
    return None


def atomic_write(path: Path, data: bytes) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".write-", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def _darwin_clonefile(source: Path, destination: Path) -> bool:
    if sys.platform != "darwin":
        return False
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        clonefile = libc.clonefile
        clonefile.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint32]
        clonefile.restype = ctypes.c_int
        # CLONE_NOFOLLOW = 0x0001
        return clonefile(os.fsencode(source), os.fsencode(destination), 1) == 0
    except (AttributeError, OSError, ValueError):
        return False


def clone_or_copy_regular(source: Path, destination: Path) -> None:
    """Copy a regular file without modifying source metadata, using APFS CoW clone when available."""
    fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise APIError(409, "source_changed", "导入的源文件已更改，请核对原文件。")
        if _darwin_clonefile(source, destination):
            cloned = destination.lstat()
            if stat.S_ISREG(cloned.st_mode) and cloned.st_size == info.st_size:
                return
            destination.unlink(missing_ok=True)
        with os.fdopen(os.dup(fd), "rb") as original, destination.open("wb") as copy:
            shutil.copyfileobj(original, copy, BLOCK)
            copy.flush()
            os.fsync(copy.fileno())
    finally:
        os.close(fd)


def native_pick_sources(kind: str) -> list[str]:
    if sys.platform != "darwin":
        raise APIError(501, "picker_unavailable", "当前系统不支持原生选取窗口，请直接输入或拖入本机路径。")
    if kind == "files":
        script = (
            'set picked to choose file with prompt "选择要转换的电子书文件（直接引用路径，不复制原文件）" '
            'with multiple selections allowed\n'
            'set out to ""\n'
            'repeat with itemFile in picked\n'
            '  set out to out & (POSIX path of itemFile) & linefeed\n'
            'end repeat\n'
            'return out'
        )
    elif kind == "folder":
        script = 'POSIX path of (choose folder with prompt "选择包含电子书的文件夹（直接引用路径，不复制原文件）")'
    else:
        raise APIError(400, "invalid_picker_kind", "不支持的选取模式。")
    try:
        result = subprocess.run(["/usr/bin/osascript", "-e", "activate", "-e", script],
                                capture_output=True, text=True, timeout=180)
        if result.returncode == 0:
            return [line for line in result.stdout.splitlines() if line.strip()]
        if "(-128)" in result.stderr:
            return []
    except (OSError, subprocess.SubprocessError):
        pass
    raise APIError(503, "picker_unavailable", "无法打开本机选择窗口，请重试或直接拖拽文件。")


def draft_files(directory: Path, pattern: re.Pattern) -> list[Path]:
    if directory.is_symlink():
        raise ValueError("draft directory is a symlink")
    paths = list(directory.iterdir())
    if any(not pattern.fullmatch(path.name) or not stat.S_ISREG(path.lstat().st_mode) for path in paths):
        raise ValueError("unexpected files in draft directory")
    return paths


def discard_draft(directory: Path, pattern: re.Pattern) -> None:
    for path in draft_files(directory, pattern):
        path.unlink()
    directory.rmdir()


@contextmanager
def book_cleanup_lock(root: Path):
    # Use the manager's lock without changing its owner record or unlinking it.
    parent = root.parent
    if parent.resolve() != parent:
        raise ValueError("unverified collection path")
    parent.mkdir(parents=True, exist_ok=True)
    path = parent / ".pdf-collection-queue.lock"
    with os.fdopen(os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600), "r+") as lock:
        identity = os.fstat(lock.fileno())
        if not stat.S_ISREG(identity.st_mode) or not os.path.samestat(identity, path.lstat()):
            raise ValueError("unverified collection lock")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise APIError(409, "collection_busy", "该批次仍有写入者，请停止转换后再试。") from None
        yield


def directory_identity(info: os.stat_result) -> list[int]:
    return [info.st_dev, info.st_ino, int(getattr(info, "st_birthtime", 0))]


def cleanup_tree(path: Path) -> list[int] | None:
    if path.resolve() != path:
        raise ValueError("unverified cleanup directory")
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISDIR(info.st_mode) or not shutil.rmtree.avoids_symlink_attacks:
        raise ValueError("unsafe cleanup tree")
    if info.st_dev != path.parent.stat().st_dev:
        raise ValueError("cleanup tree is on a mounted volume")

    def raise_walk_error(error):
        raise error

    for _, dirs, files, fd in os.fwalk(path, onerror=raise_walk_error):
        for name in dirs + files:
            child = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if child.st_dev != info.st_dev or not (stat.S_ISDIR(child.st_mode) or stat.S_ISREG(child.st_mode)):
                raise ValueError("cleanup tree contains a link or non-regular file")
    if not os.path.samestat(info, path.lstat()):
        raise ValueError("cleanup directory moved during inspection")
    return directory_identity(info)


def remove_cleanup_tree(path: Path, identity: list[int]) -> None:
    if path.parent.resolve() != path.parent:
        raise ValueError("unverified cleanup parent")
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.stat(path.name, dir_fd=fd, follow_symlinks=False)
        if not stat.S_ISDIR(info.st_mode) or directory_identity(info) != identity:
            raise ValueError("cleanup directory identity changed")
        shutil.rmtree(path.name, dir_fd=fd)
    finally:
        os.close(fd)


def tree_size(path: Path) -> int:
    try:
        info = path.lstat()
    except OSError:
        return 0
    if stat.S_ISREG(info.st_mode):
        return info.st_size
    if not stat.S_ISDIR(info.st_mode):
        return 0
    total = 0
    try:
        for _, _, files, fd in os.fwalk(path):
            for name in files:
                try:
                    child = os.stat(name, dir_fd=fd, follow_symlinks=False)
                except OSError:
                    continue
                if stat.S_ISREG(child.st_mode):
                    total += child.st_size
    except OSError:
        pass
    return total


def timestamp(value) -> datetime | None:
    if isinstance(value, str):
        try:
            at = datetime.fromisoformat(value)
            return at if at.tzinfo is not None else None
        except ValueError:
            pass
    return None


def elapsed_seconds(start: datetime | None, end: datetime | None) -> int | None:
    if start is None or end is None or end < start:
        return None
    return int((end - start).total_seconds())


def message(*values) -> str | None:
    return next((value for value in values if isinstance(value, str) and value.strip()), None)


def batch_reason(snapshot: dict) -> str | None:
    if snapshot.get("halt_reason") == "insufficient-disk-headroom":
        return "可用磁盘空间低于开书阈值。释放空间后可续跑原批次。"
    if snapshot.get("current_phase") == "worker-unverified":
        return "批次中断，工作台已无法确认原转换进程仍在运行。"
    return message(snapshot.get("halt_reason"), snapshot.get("error"))


def suspicious_empty_page(failure: dict, page_count: int) -> bool:
    page = failure.get("page")
    return failure.get("code") == "suspicious-empty-page" and type(page) is int and 1 <= page <= page_count


def repairable_pages(report: dict, file: dict) -> list[int]:
    checks = report.get("checks")
    failures = report.get("failures")
    archive_digest = report.get("archive_sha256")
    if (report.get("status") != "needs-review" or report.get("source_sha256") != file["sha256"]
            or report.get("physical_page_count") != file["pages"]
            or report.get("selected_pages") != list(range(1, file["pages"] + 1))
            or not isinstance(archive_digest, str) or not SHA256_HEX.fullmatch(archive_digest)
            or not isinstance(checks, dict) or checks.get("source_sha256_still_matches") is not True
            or checks.get("middle_json_physical_sequence") is not True
            or checks.get("empty_middle_pages_checked_against_source") is not False
            or any(value is not True for key, value in checks.items() if key != "empty_middle_pages_checked_against_source")
            or not isinstance(failures, list) or not failures
            or not all(isinstance(item, dict) and suspicious_empty_page(item, file["pages"]) for item in failures)):
        return []
    return sorted({finding["page"] for finding in failures})


def validation_reason(report: dict, page_count: int) -> str | None:
    failures = report.get("failures")
    if not isinstance(failures, list):
        return None
    messages = []
    empty_pages = []
    for failure in failures:
        if not isinstance(failure, dict):
            continue
        if suspicious_empty_page(failure, page_count):
            empty_pages.append(failure["page"])
        elif detail := message(failure.get("message")):
            messages.append(detail)
    if empty_pages:
        shown = "、".join(str(page) for page in empty_pages[:8])
        suffix = f"等 {len(empty_pages)} 页" if len(empty_pages) > 8 else "页"
        messages.insert(0, f"原 PDF 第 {shown} {suffix}有文字或可见内容，MinerU 未生成内容块。请查看独立验收报告。")
    return " ".join(messages) or None


def ebook_name(encoded: str) -> str:
    try:
        name = unquote(encoded, errors="strict")
    except UnicodeError:
        name = ""
    ext = Path(name).suffix.lower()
    if (not name or ext not in ebook_converter.ALL_EXTENSIONS or len(name.encode("utf-8")) > 255
            or re.search(r"[/\\\x00-\x1f\x7f\x85\u2028\u2029]", name)):
        raise APIError(400, "invalid_name", "请提供支持的电子书文件名（如 PDF、EPUB、MOBI、FB2、DOCX、TXT、MD 等）。")
    return name


def pdf_name(encoded: str) -> str:
    try:
        name = unquote(encoded, errors="strict")
    except UnicodeError:
        name = ""
    if (Path(name).suffix.lower() != ".pdf" or len(name.encode("utf-8")) > 255
            or re.search(r"[/\\\x00-\x1f\x7f\x85\u2028\u2029]", name)):
        raise APIError(400, "invalid_name", "请提供有效的 PDF 文件名。")
    return name


def selected_ids(body: dict, key: str) -> list[str]:
    values = body.get(key)
    if key in {"id", "repaired_id"}:
        values = [values]
    if (not isinstance(values, list) or not values
            or any(not isinstance(value, str) or not ID.fullmatch(value) for value in values)
            or len(set(values)) != len(values)):
        raise APIError(400, "invalid_ids", "请选择有效且不重复的项目。")
    return values


def check_lan_ip(address):
    if not any(address in network for network in LAN_NETWORKS):
        raise APIError(400, "vision_non_lan", "请使用本机或局域网地址。")
    return address


def vision_settings(body: dict) -> dict | None:
    config = body.get("vision")
    if set(body) != {"vision"} or (config is not None and (
        not isinstance(config, dict) or set(config) != {"address", "model"}
        or any(not isinstance(value, str) for value in config.values())
    )):
        raise APIError(400, "invalid_vision_settings", "请提供服务地址和 Ollama 模型名。")
    if config is None:
        return None
    address, model = config["address"].strip(), config["model"].strip()
    origin = VISION_ORIGIN.fullmatch(address) if len(address) <= 300 else None
    if origin is None or (origin[3] is not None and not 1 <= int(origin[3]) <= 65535):
        raise APIError(400, "invalid_vision_address", "请输入 HTTP 或 HTTPS 服务根地址，例如 http://192.168.1.20:11434。")
    scheme, host, port = origin.groups()
    host = host.lower()
    try:
        literal = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        labels = host.split(".")
        if (len(host) > 253 or not all(DNS_LABEL.fullmatch(label) for label in labels)
                or re.fullmatch(r"[0-9]+|0x[0-9a-f]+", labels[-1])):
            raise APIError(400, "invalid_vision_address", "请输入有效的局域网主机名或 IP 地址。") from None
    else:
        check_lan_ip(literal)
        host = f"[{literal}]" if literal.version == 6 else str(literal)
    if not OLLAMA_MODEL.fullmatch(model):
        raise APIError(400, "invalid_vision_model", "请输入 Ollama 中的模型名和标签，例如 qwen3-vl:30b-a3b-instruct。")
    port_suffix = f":{int(port)}" if port else ""
    return {"address": f"{scheme.lower()}://{host}{port_suffix}", "model": model}


def probe_vision(config: dict) -> dict:
    origin = urlsplit(config["address"])
    host = origin.hostname
    port = origin.port or (443 if origin.scheme == "https" else 80)
    resolve = []
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        try:
            addresses = dict.fromkeys(check_lan_ip(ipaddress.ip_address(item[4][0]))
                                      for item in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM))
        except OSError:
            raise APIError(502, "vision_dns", "无法解析服务主机名，请检查地址或改用局域网 IP。") from None
        if not addresses:
            raise APIError(502, "vision_dns", "无法解析服务主机名，请检查地址或改用局域网 IP。")
        targets = ",".join(f"[{ip}]" if ip.version == 6 else str(ip) for ip in addresses)
        resolve = ["--resolve", f"{host}:{port}:{targets}"]
    else:
        check_lan_ip(literal)
    # Use the checked addresses for the connection and preserve the hostname for HTTP and TLS.
    args = ["curl", "--disable", "--silent", "--noproxy", "*", "--proto", "=http,https",
            "--connect-timeout", "3", "--max-time", "7", "--max-filesize", "1048576",
            "--write-out", "\n%{http_code}", *resolve, "--header", "Content-Type: application/json",
            "--data-binary", "@-", config["address"] + "/api/show"]
    try:
        result = subprocess.run(args, input=json.dumps({"model": config["model"]}).encode("utf-8"),
                                capture_output=True, timeout=8, check=False)
    except subprocess.TimeoutExpired:
        raise APIError(504, "vision_timeout", "连接 Ollama 超时，请检查服务是否可达。") from None
    except FileNotFoundError:
        raise APIError(503, "vision_probe_unavailable", "本机缺少 curl，无法检测 Ollama 服务。") from None
    raw, _, status = result.stdout.rpartition(b"\n")
    if result.returncode == 28:
        raise APIError(504, "vision_timeout", "连接 Ollama 超时，请检查服务是否可达。")
    if result.returncode != 0:
        raise APIError(502, "vision_unreachable", "无法读取 Ollama 服务响应，请检查地址、网络或 HTTPS 证书。")
    if status == b"404":
        raise APIError(422, "vision_model_missing", "找不到模型或 Ollama 模型接口，请核对模型名和服务地址。")
    try:
        response = json.loads(raw) if status == b"200" else None
    except (ValueError, RecursionError):
        response = None
    if not isinstance(response, dict) or "error" in response:
        raise APIError(502, "vision_invalid_response", "未收到有效的 Ollama 模型信息，请检查服务地址和访问权限。")
    capabilities = response.get("capabilities")
    if not isinstance(capabilities, list) or not all(isinstance(value, str) for value in capabilities):
        raise APIError(422, "vision_unknown", "服务已响应，但未提供模型能力信息，无法确认图片支持。")
    if "vision" not in capabilities:
        raise APIError(422, "vision_unsupported", "服务已响应，但模型未声明支持图片输入。")
    return {"vision": "supported"}


def import_time(file: dict) -> str | None:
    imported = timestamp(file.get("imported_at"))
    identity = file.get("identity")
    if "imported_at" not in file and isinstance(identity, list) and len(identity) in {4, 5} and type(identity[-1]) is int:
        # The copy was written afresh and its identity captured after moving it into place.
        try:
            seconds, nanos = divmod(identity[-1], 1_000_000_000)
            imported = datetime.fromtimestamp(seconds, timezone.utc).replace(microsecond=nanos // 1000)
        except (OSError, OverflowError, ValueError):
            pass
    return imported.isoformat() if imported is not None else None


def public_file(file: dict) -> dict:
    spec = ebook_converter.spec_for_name(file.get("name", ""))
    fmt = file.get("format") or (spec.format_id if spec else "pdf")
    unit_label = file.get("unit_label") or (spec.unit_label if spec else "页")
    source_mode = "reference" if file.get("source_mode") == "reference" else "copy"
    result = {
        **{key: file[key] for key in ("id", "name", "size", "pages", "sha256")},
        "format": fmt,
        "unit_label": unit_label,
        "imported_at": import_time(file),
        "source_mode": source_mode,
        "source_reclaimed": bool(file.get("source_reclaimed_at")),
    }
    if source_mode == "reference" and isinstance(file.get("source_path"), str):
        result["source_path"] = file["source_path"]
    return result


def valid_asset_name(name: str) -> bool:
    return (isinstance(name, str) and not re.search(r"[\\\x00-\x1f\x7f]", name)
            and all(part not in {"", ".", ".."} for part in name.split("/"))
            and Path(name).suffix.lower() in IMAGE_TYPES)


def verify_asset_paths(package: Path, images: list, asset_hashes: dict | None = None) -> dict[str, Path] | None:
    paths = {}
    for name in images:
        if not valid_asset_name(name) or name in paths:
            return None
        path = fixed_path(package, "reader/" + name)
        if path is None or path.stat().st_size == 0:
            return None
        if asset_hashes is not None:
            expected_hash = asset_hashes.get(name)
            if not isinstance(expected_hash, str):
                return None
            with path.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != expected_hash:
                    return None
        paths[name] = path
    return paths


def ebook_reader_assets(package: Path, source: Path, file: dict, report: dict) -> dict[str, Path] | None:
    index = fixed_path(package, INDEX)
    if index is None or report.get("validator") != "ebook-package-validator":
        return None
    if report.get("reader_markdown") != str(index) or report.get("source_sha256") != file["sha256"]:
        return None
    receipt = read_record(package, "evidence/publication.json")
    images = receipt.get("images")
    asset_hashes = receipt.get("asset_hashes")
    if (receipt.get("status") != "published"
            or receipt.get("source") != str(source)
            or receipt.get("source_sha256") != file["sha256"]
            or receipt.get("markdown") != str(index)
            or receipt.get("index_sha256") != report.get("index_sha256")
            or not isinstance(images, list)
            or receipt.get("image_count") != len(images)
            or not isinstance(asset_hashes, dict)):
        return None
    paths = verify_asset_paths(package, images, asset_hashes)
    if paths is None:
        return None
    with index.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != report.get("index_sha256"):
            return None
    return paths


def reader_assets(
    package: Path, source: Path, row: dict, report: dict, *, asset_hashes: dict | None = None,
) -> dict[str, Path] | None:
    index = fixed_path(package, INDEX)
    if index is None or report.get("reader_markdown") != str(index):
        return None
    receipt = read_record(package, "evidence/publication.json")
    archive = fixed_path(package, "evidence/raw.zip")
    archive_hash = message(report.get("archive_sha256"))
    images = receipt.get("images")
    if (archive is None or receipt.get("archive") != str(archive) or archive_hash is None
            or receipt.get("archive_sha256") != archive_hash
            or receipt.get("source_pdf_sha256") != row["source_sha256"] or receipt.get("source_pdf") != str(source)
            or receipt.get("markdown") != str(index) or receipt.get("pages") != "all"
            or receipt.get("status") != "published" or not isinstance(images, list)
            or receipt.get("image_count") != len(images)):
        return None
    if asset_hashes is not None and (len(asset_hashes) != len(images)
                                    or not matching_digest(package, "evidence/raw.zip", archive_hash)):
        return None
    paths = verify_asset_paths(package, images, asset_hashes)
    if paths is None:
        return None
    with index.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != row.get("index_sha256"):
            return None
    return paths


def reader_revision(state_dir: Path, task: dict, package: Path) -> tuple[dict | None, dict[str, bytes]]:
    """Serve only a locally pinned, source-reviewed ZIP belonging to this accepted repair."""
    registration = f"reader-revisions/{task['id']}.json"
    if task["status"] != "passed" or not os.path.lexists(state_dir / registration):
        return None, {}
    unavailable = {"status": "unavailable"}, {}
    record = read_record(state_dir, registration)
    name = message(record.get("archive"))
    summary = message(record.get("summary"))
    if not name or Path(name).name != name or not name.endswith(".zip") or not summary:
        return unavailable
    path = fixed_path(ROOT / "runs", name)
    if path is None:
        return unavailable
    try:
        # Preview, notes and download all come from the same immutable bytes.
        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if digest != record.get("sha256"):
            return unavailable
        with ZipFile(io.BytesIO(data)) as archive:
            prefix = path.stem + "/"
            evidence = json.loads(archive.read(prefix + "repair-evidence.json"))
            source = evidence["source_pdf"]
            origin = evidence["provenance"]
            report = read_record(package, REPORT)
            binding = report["page_repair"]
            if (evidence["archive_root"] != path.stem or source["sha256"] != task["sha256"]
                    or source["physical_pages"] != task["pages"] or origin["task_id"] != task["id"]
                    or origin["run_id"] != binding["run_id"] or origin["repair_id"] != binding["id"]
                    or origin["raw_zip_sha256"] != report["archive_sha256"]
                    or origin["baseline_index_sha256"] != report["index_sha256"]
                    or not matching_digest(package, REPORT, origin["report_sha256"])):
                return unavailable
            hashes = evidence["reader_files_sha256"]
            members = archive.namelist()
            reader = prefix + "reader/"
            if (not isinstance(hashes, dict) or "index.md" not in hashes or len(set(members)) != len(members)
                    or {key[len(reader):] for key in members if key.startswith(reader)} != set(hashes)):
                return unavailable
            files = {"zip": data, "report": archive.read(prefix + "REPORT.md")}
            if not files["report"].strip():
                return unavailable
            for key, expected in hashes.items():
                if key != "index.md" and not valid_asset_name(key):
                    return unavailable
                content = archive.read(reader + key)
                if not content or hashlib.sha256(content).hexdigest() != expected:
                    return unavailable
                files["markdown" if key == "index.md" else "asset/" + key] = content
            return {"status": "available", "sha256": digest, "summary": summary}, files
    except (OSError, ValueError, BadZipFile, KeyError, TypeError, RuntimeError):
        return unavailable


class CollectionEvidence:
    """Read one committed checkpoint in the current manager activation."""

    def __init__(self, root: Path, manager: dict):
        self.root = root
        self.activation = timestamp(manager.get("resumed_at") or manager.get("started_at"))
        self.cancelled_at = timestamp(manager.get("cancelled_at")) if manager.get("status") == "cancelled" else None
        self.manifest = read_record(root, "manifest.json")
        results = read_record(root, "results.json")
        progress = read_record(root, "progress-current.json")
        generation = results.get("updated_at")
        self.generation = timestamp(generation)
        progress_at = timestamp(progress.get("updated_at"))
        self.rows = {}
        self.scheduled = {}
        self.replay = {}
        self.timing = None
        self.outcomes: dict[str, dict[str, tuple[str, str]]] = {}
        rows = results.get("items")
        if (self.activation is not None and self.generation is not None and self.generation >= self.activation
                and (self.cancelled_at is None or all(
                    at <= self.cancelled_at for at in (self.generation, progress_at) if at is not None
                ))
                and self.manifest.get("mode") == "lan-pdf-route-aware-batch"
                and self.manifest.get("updated_at") == generation
                and self.manifest.get("batch_id") == results.get("batch_id")
                and progress.get("registry_updated_at", progress.get("updated_at")) == generation
                and isinstance(rows, list)):
            for row in rows:
                if isinstance(row, dict) and isinstance(row.get("source_path"), str):
                    self.rows[row["source_path"]] = row
            scheduled = progress.get("scheduled_sources")
            if progress.get("status") == "running" and isinstance(scheduled, list):
                self.scheduled = {row["source_path"]: row for row in scheduled
                                  if isinstance(row, dict) and isinstance(row.get("source_path"), str)}
            replay = progress.get("startup_revalidation")
            if isinstance(replay, dict) and progress.get("status") == "running" and replay.get("finished_at") is None:
                started = timestamp(replay.get("active_started_at"))
                if (started is not None and progress_at is not None and self.generation <= progress_at
                        and self.activation <= started <= progress_at):
                    self.replay = replay

    def current_dispatch(self, source: Path, file: dict, package: Path | None) -> tuple[str, datetime] | None:
        dispatch = self.scheduled.get(str(source), {})
        row = self.rows.get(str(source), {})
        attempt = dispatch.get("attempt")
        started = timestamp(dispatch.get("started_at"))
        if (package is not None and row.get("status") == "running" and row.get("route") == "mineru"
                and row.get("source_sha256") == file["sha256"] and row.get("run_root") == str(package)
                and dispatch.get("run_root") == str(package)
                and isinstance(attempt, str) and ID.fullmatch(attempt) and row.get("attempt") == attempt
                and started is not None and timestamp(row.get("started_at")) == started
                and self.activation <= started <= self.generation):
            return attempt, started
        return None

    def registered_package(self, source: Path, file: dict) -> Path | None:
        registrations = self.manifest.get("run_roots")
        registration = registrations.get(str(source)) if isinstance(registrations, dict) else None
        if (not isinstance(registration, dict) or registration.get("source_sha256") != file["sha256"]
                or not isinstance(registration.get("path"), str)):
            return None
        package = Path(registration["path"])
        if package != self.root and package.is_relative_to(self.root) and ".." not in package.parts:
            return package
        return None

    def current_row(self, source: Path, file: dict, package: Path | None) -> dict:
        row = self.rows.get(str(source), {})
        if (row.get("route") != "mineru" or row.get("source_sha256") != file["sha256"]
                or (package is not None and row.get("run_root") != str(package))):
            return {}
        if row.get("execution") == "skipped-existing" and row.get("status") == "passed":
            return row if self.timing_record(source, "startup-revalidation") else {}
        finished = timestamp(row.get("finished_at"))
        return row if finished is not None and self.activation <= finished <= self.generation else {}

    def published_this_attempt(self, source: Path, file: dict, package: Path, started: datetime) -> bool:
        receipt_path = fixed_path(package, "evidence/publication.json")
        if receipt_path is None:
            return False
        try:
            if receipt_path.stat().st_mtime < started.timestamp():
                return False
        except FileNotFoundError:
            return False
        receipt = read_record(package, "evidence/publication.json")
        return (receipt.get("status") == "published" and receipt.get("pages") == "all"
                and receipt.get("source_pdf") == str(source) and receipt.get("source_pdf_sha256") == file["sha256"]
                and fixed_path(package, INDEX) is not None and fixed_path(package, "evidence/raw.zip") is not None)

    def timing_record(self, source: Path, phase: str, attempt: str | None = None) -> tuple[datetime, datetime] | None:
        if self.timing is None:
            self.timing = self.read_timing()
        return self.timing.get((str(source), phase, attempt))

    def attempt_counts(self, source: Path) -> dict | None:
        if self.timing is None:
            self.timing = self.read_timing()
        outcomes = self.outcomes.get(str(source))
        if not outcomes:
            return None
        conversions = [status for execution, status in outcomes.values() if execution == "converted"]
        return {"converted": len(conversions), "failed": conversions.count("failed"),
                "revalidated": len(outcomes) - len(conversions)}

    def read_timing(self) -> dict[tuple[str, str, str | None], tuple[datetime, datetime]]:
        # Resume can copy unchanged result rows until a startup recheck finishes.
        journal = fixed_path(self.root, ".collection-attempts/timing.jsonl")
        if journal is None:
            return {}
        records = {}
        try:
            with journal.open("rb") as stream:
                size = stream.seek(0, os.SEEK_END)
                first = max(0, size - 2 * BLOCK)
                stream.seek(first)
                if first:
                    stream.readline(size - first)
                for line in stream.read(size - stream.tell()).splitlines(keepends=True):
                    if not line.endswith(b"\n"):
                        continue
                    try:
                        event = json.loads(line)
                    except (ValueError, RecursionError):
                        continue
                    if not isinstance(event, dict):
                        continue
                    phase, source = event.get("phase"), event.get("source_path")
                    details = event.get("details")
                    if not isinstance(source, str) or not isinstance(details, dict):
                        continue
                    attempt = event.get("attempt")
                    if phase == "startup-revalidation" and details.get("reused") is True:
                        attempt = None
                    elif (phase not in ("book-dispatched", "book-finished") or not isinstance(attempt, str)
                          or not ID.fullmatch(attempt)):
                        continue
                    started = timestamp(details.get("started_at"))
                    recorded = timestamp(event.get("timestamp"))
                    # A worker can finish before the supervisor commits a new row.
                    limit = self.cancelled_at if phase == "book-finished" and self.cancelled_at else self.generation
                    if started is None or recorded is None or not started <= recorded <= limit:
                        continue
                    # Earlier activations inform the attempt summary only, never current progress or acceptance.
                    execution, status = details.get("execution"), details.get("status")
                    if (phase == "book-finished" and execution in ("converted", "revalidated-existing")
                            and status in ("passed", "failed", "needs-review")):
                        self.outcomes.setdefault(source, {})[attempt] = execution, status
                    if self.activation <= started:
                        records[(source, phase, attempt)] = started, recorded
        except OSError:
            pass
        return records


class Preview:
    def __init__(self, state_dir: Path, output_root: Path, mineru_kit: str | None = None):
        self.state_dir = state_dir.resolve()
        self.output_root = output_root.resolve()
        self.mineru_kit = mineru_kit
        self.concurrency_policy = concurrency_policy()
        self.capabilities = {
            **ebook_converter.capabilities(),
            "preflight_dedup": True,
            "path_import": True,
            "native_picker": sys.platform == "darwin",
            "storage_management": True,
            "recovery_queue": True,
            "pdf_page_recovery_only": True,
            "large_pdf_metadata_recovery": True,
        }
        self.sources = self.state_dir / "sources"
        self.manager_state = self.state_dir / "manager"
        self.ebook_batches_dir = self.state_dir / "ebook-batches"
        self.state_path = self.state_dir / "state.json"
        self.lock = threading.RLock()
        self.vision_probe_lock = threading.Lock()
        self.exports = {}
        self.formatting_active = False
        self.active_ebook_batches: set[str] = set()
        self.ebook_cancel_events: dict[str, threading.Event] = {}
        self.page_repair_events: dict[str, threading.Event] = {}
        self.sources.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.ebook_batches_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        if fixed_path(self.state_dir, "sources", directory=True) is None:
            raise ValueError("invalid preview sources directory")
        if os.path.lexists(self.state_path):
            self.data = read_record(self.state_dir, self.state_path.name)
            cleared_history = self.data.get("cleared_history", [])
            book_deletions = self.data.get("book_deletions", {})
            conversion_history = self.data.get("conversion_history", [])
            recovery_requests = self.data.get("recovery_requests", [])
            auto_reclaim = self.data.get("auto_reclaim_sources", True)
            if (self.data.get("version") != 1 or not isinstance(self.data.get("batches"), list)
                    or not isinstance(self.data.get("pending"), list)
                    or not isinstance(self.data.get("source_cleanup", []), list)
                    or not isinstance(self.data.get("page_repairs", {}), dict)
                    or not isinstance(self.data.get("recoveries", {}), dict)
                    or any(not ID.fullmatch(key) or not isinstance(record, dict)
                           for key, record in self.data.get("recoveries", {}).items())
                    or not isinstance(recovery_requests, list)
                    or any(not isinstance(value, str) or not ID.fullmatch(value) for value in recovery_requests)
                    or not isinstance(cleared_history, list)
                    or any(not isinstance(value, str) or not ID.fullmatch(value) for value in cleared_history)
                    or not isinstance(book_deletions, dict)
                    or any(not ID.fullmatch(key) or (record is not None and not isinstance(record, dict))
                           for key, record in book_deletions.items())
                    or not isinstance(conversion_history, list)
                    or any(not isinstance(item, dict) or not isinstance(item.get("sha256"), str)
                           for item in conversion_history)
                    or not isinstance(auto_reclaim, bool)):
                raise ValueError(f"invalid preview state: {self.state_path}")
            self._refresh_copy_devices()
        else:
            self.data = {"version": 1, "batches": [], "pending": []}

    def save(self, **updates) -> None:
        data = {**self.data, **updates}
        atomic_write(self.state_path, json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8"))
        self.data = data

    def get_vision(self) -> dict:
        with self.lock:
            return {"vision": self.data.get("vision")}

    def save_vision(self, body: dict) -> dict:
        config = vision_settings(body)
        with self.lock:
            self.save(vision=config)
        return {"vision": config}

    def test_vision(self, body: dict) -> dict:
        config = vision_settings(body)
        if config is None:
            raise APIError(400, "invalid_vision_settings", "请先填写服务地址和模型名。")
        if not self.vision_probe_lock.acquire(blocking=False):
            raise APIError(409, "vision_probe_busy", "已有一次检测正在进行，请稍后重试。")
        try:
            return probe_vision(config)
        finally:
            self.vision_probe_lock.release()

    @staticmethod
    def is_reference_source(file: dict) -> bool:
        return file.get("source_mode") == "reference" and isinstance(file.get("source_path"), str)

    def auto_reclaim_sources_enabled(self) -> bool:
        return bool(self.data.get("auto_reclaim_sources", True))

    def source(self, file: dict) -> Path:
        if self.is_reference_source(file):
            return Path(file["source_path"])
        return self.sources / file["id"] / file["name"]

    def _checked_copy_path(self, file: dict) -> Path:
        file_id, name, identity = file["id"], file["name"], file["identity"]
        if (not ID.fullmatch(file_id) or ebook_name(quote(name, safe="")) != name
                or not isinstance(identity, list) or len(identity) not in {4, 5}
                or any(type(value) is not int for value in identity)):
            raise ValueError("invalid source copy record")
        source = self.source(file)
        if source.parent != self.sources / file_id:
            raise ValueError("unverified source directory")
        return source

    def _refresh_copy_devices(self) -> None:
        # macOS can renumber a mounted volume across boots. Verify each affected
        # copy once at load time. The next normal save persists the new device.
        device = self.sources.stat().st_dev
        deletions = self.book_deletions()
        for file in self.inputs() + self.data.get("source_cleanup", []):
            if not isinstance(file, dict) or file.get("source_reclaimed_at") or self.is_reference_source(file):
                continue
            try:
                source = self._checked_copy_path(file)
                recorded = file["identity"]
                if recorded[0] == device or deletions.get(file["id"], False) is None:
                    continue
                relative = str(source.relative_to(self.sources))
                if fixed_path(self.sources, relative) is None:
                    continue
                current = list(file_identity(source))
                if current[0] != device or current[1:len(recorded)] != recorded[1:]:
                    continue
                if (matching_digest(self.sources, relative, file.get("sha256"))
                        and list(file_identity(source)) == current):
                    file["identity"] = current
            except (APIError, KeyError, OSError, TypeError, ValueError):
                continue

    def source_intact(self, file: dict) -> bool:
        source = self.source(file)
        if self.is_reference_source(file):
            try:
                if not source.is_absolute() or source.resolve(strict=True) != source:
                    return False
                info = source.lstat()
                if not stat.S_ISREG(info.st_mode):
                    return False
                return list(file_identity(source)) == file["identity"]
            except OSError:
                return False
        return (fixed_path(self.sources, str(source.relative_to(self.sources))) is not None
                and list(file_identity(source)) == file["identity"])

    def source_valid_for_passed(self, file: dict) -> bool:
        # Accepted reader packages remain valid after managed source-copy reclamation or
        # when a user later moves an externally referenced source file.
        if self.is_reference_source(file) or file.get("source_reclaimed_at"):
            return True
        return self.source_intact(file)

    def inputs(self) -> list[dict]:
        return self.data["pending"] + [file for batch in self.data["batches"] for file in batch.get("files", [])]

    def batch_import_times(self) -> dict[str, str | None]:
        times = {}
        # Retrying an older upload used to register a fresh copy without preserving its import time.
        for batch in self.data["batches"]:
            for file in batch["files"]:
                previous = file.get("retry_of") or batch.get("retry_of")
                times[file["id"]] = times[previous] if previous in times else import_time(file)
        return times

    def book_deletions(self) -> dict:
        # A file ID maps to the in-progress deletion plan, then to null on success.
        return self.data.get("book_deletions", {})

    def discard_unregistered_source(self, file: dict) -> None:
        if self.is_reference_source(file):
            return
        source = self._checked_copy_path(file)
        identity = file["identity"]
        try:
            mode = source.parent.lstat().st_mode
        except FileNotFoundError:
            return
        if not stat.S_ISDIR(mode) or fixed_path(self.sources, file["id"], directory=True) is None:
            raise ValueError("unverified source directory")
        try:
            mode = source.lstat().st_mode
        except FileNotFoundError:
            pass
        else:
            if not stat.S_ISREG(mode) or list(file_identity(source)[:len(identity)]) != identity:
                raise ValueError("source identity changed")
            source.unlink()
        try:
            source.parent.rmdir()
        except OSError as exc:
            if exc.errno not in {errno.ENOTEMPTY, errno.EEXIST}:
                raise

    def reclaim_sources(self) -> None:
        # Called under the preview lock or on startup before serving requests.
        previous = self.data.get("source_cleanup", [])
        if not previous:
            return
        referenced = {file["id"] for file in self.inputs()}
        remaining = []
        for file in previous:
            try:
                if file["id"] in referenced:
                    raise ValueError("source is still registered")
                self.discard_unregistered_source(file)
            except (APIError, KeyError, OSError, TypeError, ValueError):
                remaining.append(file)
        if len(remaining) != len(previous):
            try:
                self.save(source_cleanup=remaining)
            except OSError:
                logging.warning("Could not commit preview source cleanup. It will be retried.")
        if remaining:
            logging.warning("Preview source cleanup needs review for %d file(s).", len(remaining))

    def reclaim_startup_drafts(self) -> None:
        # The CLI holds the exclusive service lock and has not opened the server yet.
        for root, names, files in (
            (self.sources, UPLOAD_DRAFT, re.compile(r"source(?:\.[a-z0-9]+)?")),
            (self.state_dir, WRITE_DRAFT, None),
            (self.manager_state, PARTIAL_REGISTRATION, REGISTRATION_DRAFT_FILE),
        ):
            if not root.is_dir() or root.is_symlink():
                continue
            for path in root.iterdir():
                if not names.fullmatch(path.name):
                    continue
                try:
                    if files is not None:
                        discard_draft(path, files)
                    elif stat.S_ISREG(path.lstat().st_mode):
                        path.unlink()
                except (OSError, ValueError):
                    logging.warning("Could not reclaim preview draft %s.", path.name)
        self.reclaim_sources()

    def _history_match_locked(self, digest: str) -> dict | None:
        history = self.data.get("conversion_history", [])
        for entry in reversed(history):
            if isinstance(entry, dict) and entry.get("sha256") == digest:
                return dict(entry)
        return None

    def _record_conversion_history_locked(self, file: dict, *, completed_at: str | None = None,
                                          deleted_at: str | None = None) -> list[dict]:
        history = [
            entry for entry in self.data.get("conversion_history", [])
            if isinstance(entry, dict) and entry.get("sha256") != file["sha256"]
        ]
        spec = ebook_converter.spec_for_name(file.get("name", ""))
        history.append({
            "sha256": file["sha256"],
            "name": file["name"],
            "format": file.get("format") or (spec.format_id if spec else "pdf"),
            "size": file["size"],
            "pages": file["pages"],
            "unit_label": file.get("unit_label") or (spec.unit_label if spec else "页"),
            "completed_at": completed_at,
            "deleted_at": deleted_at,
        })
        if len(history) > MAX_HISTORY_ITEMS:
            history = history[-MAX_HISTORY_ITEMS:]
        return history

    def _classify_duplicate_locked(
        self, digest: str, *, batch_cache: dict | None = None,
    ) -> dict | None:
        for file in self.data["pending"]:
            if file["sha256"] == digest:
                return {
                    "file": public_file(file),
                    "duplicate": True,
                    "duplicate_kind": "pending",
                    "existing_status": "pending",
                    "existing_batch_id": None,
                    "history_cleared": False,
                    "can_retry": False,
                    "can_resume": False,
                    "can_force_reimport": False,
                }
        deletions = self.book_deletions()
        retries = self.retries()
        cleared = set(self.data.get("cleared_history", []))
        candidates = []
        for batch_index, batch in enumerate(self.data["batches"]):
            matches = [
                file for file in batch["files"]
                if file["sha256"] == digest
                and deletions.get(file["id"], False) is not None
                and file["id"] not in retries
            ]
            if not matches:
                continue
            cache_key = batch["id"]
            if batch_cache is not None and cache_key in batch_cache:
                snapshot, registered, evidence, ebook_records, can_resume = batch_cache[cache_key]
            else:
                snapshot, registered = self.batch_snapshot(batch)
                pdf_snapshot = snapshot.get("_pdf_snapshot", snapshot)
                evidence = CollectionEvidence(self.root(batch), pdf_snapshot)
                ebook_records = self.read_ebook_state(batch) if self.ebook_files(batch) else {}
                _, can_resume = self.controls(batch, snapshot, registered)
                if batch_cache is not None:
                    batch_cache[cache_key] = (snapshot, registered, evidence, ebook_records, can_resume)
            pdf_snapshot = snapshot.get("_pdf_snapshot", snapshot)
            history_clearable = bool(registered) and snapshot["status"] in HISTORY_BATCH_STATUSES
            for file in matches:
                if file["id"] in deletions:
                    candidates.append((4, -batch_index, {
                        "file": public_file(file),
                        "duplicate": True,
                        "duplicate_kind": "cleanup-pending",
                        "existing_status": "cleanup-pending",
                        "existing_batch_id": batch["id"],
                        "history_cleared": False,
                        "can_retry": False,
                        "can_resume": False,
                        "can_force_reimport": False,
                    }))
                    continue
                task_info = self.task(file, pdf_snapshot, evidence, batch=batch, ebook_records=ebook_records)[0]
                status = task_info["status"]
                is_hidden = history_clearable and status == "passed" and file["id"] in cleared
                can_retry = file["id"] not in retries and self.can_retry(task_info, batch, snapshot, registered)
                if status in ACTIVE or status == "awaiting-validation":
                    rank, kind = 1, "processing"
                elif status == "passed":
                    rank, kind = 2, ("passed-hidden" if is_hidden else "passed")
                else:
                    rank, kind = 3, "review"
                candidates.append((rank, -batch_index, {
                    "file": public_file(file),
                    "duplicate": True,
                    "duplicate_kind": kind,
                    "existing_status": status,
                    "existing_batch_id": batch["id"],
                    "history_cleared": is_hidden,
                    "can_retry": can_retry,
                    "can_resume": bool(can_resume and kind == "review"),
                    "can_force_reimport": kind in {"passed", "passed-hidden", "review"},
                }))
        if not candidates:
            return None
        candidates.sort(key=lambda item: (item[0], item[1]))
        return candidates[0][2]

    def preflight_import(self, body: dict) -> dict:
        raw = body.get("files")
        if not isinstance(raw, list) or len(raw) > MAX_PREFLIGHT_ITEMS:
            raise APIError(400, "invalid_preflight", "请提供有效的文件指纹清单。")
        results = []
        with self.lock:
            batch_cache: dict = {}
            for index, item in enumerate(raw):
                if not isinstance(item, dict):
                    raise APIError(400, "invalid_preflight", "文件预检项格式无效。")
                sha = item.get("sha256")
                name = item.get("name", "")
                if not isinstance(sha, str) or not SHA256_HEX.fullmatch(sha) or not isinstance(name, str):
                    raise APIError(400, "invalid_preflight", "文件预检缺少有效的 SHA-256 指纹。")
                dup = self._classify_duplicate_locked(sha, batch_cache=batch_cache)
                if dup is not None:
                    results.append({"index": index, "name": name, "sha256": sha, **dup, "previously_converted": None})
                else:
                    hist = self._history_match_locked(sha)
                    results.append({
                        "index": index,
                        "name": name,
                        "sha256": sha,
                        "duplicate": False,
                        "previously_converted": hist,
                    })
        return {"results": results}

    def import_file(
        self, name: str, stream, size: int, *, force: bool = False, detailed: bool = False,
    ) -> dict:
        spec = ebook_converter.spec_for_name(name)
        if spec is None:
            raise APIError(400, "unsupported_format", "暂不支持这个文件格式。")
        suffix = Path(name).suffix.lower()
        with tempfile.TemporaryDirectory(dir=self.sources, prefix=".upload-") as temporary:
            incoming = Path(temporary) / f"source{suffix}"
            remaining = size
            hasher = hashlib.sha256()
            with incoming.open("wb") as destination:
                while remaining:
                    chunk = stream.read(min(BLOCK, remaining))
                    if not chunk:
                        raise APIError(400, "incomplete_upload", "文件上传中断，请重新选择文件。")
                    hasher.update(chunk)
                    destination.write(chunk)
                    remaining -= len(chunk)
                destination.flush()
                os.fsync(destination.fileno())
            stream_digest = hasher.hexdigest()
            with self.lock:
                dup = self._classify_duplicate_locked(stream_digest)
                if dup is not None and (not force or not dup["can_force_reimport"]):
                    return dup if detailed else {"file": dup["file"], "duplicate": True}
            if spec.format_id == "pdf":
                digest, pages, _ = source_facts(incoming)
                fmt, unit_label = "pdf", "页"
            else:
                facts = ebook_converter.inspect_ebook(incoming, name)
                digest, pages = facts["sha256"], facts["pages"]
                fmt, unit_label = facts["format"], facts["unit_label"]
            with self.lock:
                dup = self._classify_duplicate_locked(digest)
                if dup is not None and (not force or not dup["can_force_reimport"]):
                    return dup if detailed else {"file": dup["file"], "duplicate": True}
                hist = self._history_match_locked(digest)
                file = {
                    "id": uuid.uuid4().hex, "name": name, "size": size, "pages": pages,
                    "format": fmt, "unit_label": unit_label, "sha256": digest,
                    "imported_at": datetime.now(timezone.utc).isoformat(),
                    "source_mode": "copy",
                }
                self.register_source(incoming, file, pending=[*self.data["pending"], file])
                response: dict = {"file": public_file(file), "duplicate": False}
                if detailed and hist is not None:
                    response["previously_converted"] = hist
                return response

    @staticmethod
    def _collect_local_paths(raw_paths: list[str]) -> tuple[list[Path], int, list[dict]]:
        files: list[Path] = []
        seen: set[Path] = set()
        skipped_unsupported = 0
        errors: list[dict] = []
        for raw in raw_paths:
            if not isinstance(raw, str) or not raw.strip() or "\x00" in raw or len(raw.splitlines()) != 1:
                errors.append({"path": str(raw), "message": "路径格式无效。"})
                continue
            candidate = Path(raw.strip()).expanduser()
            if not candidate.is_absolute():
                errors.append({"path": raw, "message": "请提供本机绝对路径。"})
                continue
            try:
                resolved = candidate.resolve(strict=True)
            except OSError:
                errors.append({"path": raw, "message": "找不到该文件或文件夹。"})
                continue
            if len(str(resolved).splitlines()) != 1:
                errors.append({"path": str(resolved), "message": "路径包含不支持的换行符。"})
                continue
            if resolved.is_dir():
                for dirpath, dirnames, filenames in os.walk(resolved, followlinks=False):
                    dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
                    for fname in sorted(filenames):
                        if fname.startswith("."):
                            continue
                        fpath = Path(dirpath) / fname
                        try:
                            if fpath.is_symlink():
                                continue
                            real = fpath.resolve(strict=True)
                        except OSError:
                            continue
                        if real.suffix.lower() not in ebook_converter.ALL_EXTENSIONS:
                            skipped_unsupported += 1
                            continue
                        if real not in seen:
                            seen.add(real)
                            files.append(real)
                            if len(files) > MAX_PATH_IMPORT:
                                raise APIError(400, "too_many_files", f"单次路径导入最多支持 {MAX_PATH_IMPORT} 个文件。")
            elif resolved.is_file():
                if resolved.suffix.lower() not in ebook_converter.ALL_EXTENSIONS:
                    errors.append({"path": str(resolved), "name": resolved.name, "message": "暂不支持此文件格式。"})
                    continue
                if resolved not in seen:
                    seen.add(resolved)
                    files.append(resolved)
                    if len(files) > MAX_PATH_IMPORT:
                        raise APIError(400, "too_many_files", f"单次路径导入最多支持 {MAX_PATH_IMPORT} 个文件。")
            else:
                errors.append({"path": str(resolved), "message": "不是有效的常规文件或文件夹。"})
        return files, skipped_unsupported, errors

    def import_paths(self, body: dict) -> dict:
        raw_paths = body.get("paths")
        if not isinstance(raw_paths, list) or not raw_paths:
            raise APIError(400, "invalid_paths", "请提供至少一个本机文件或文件夹路径。")
        force = bool(body.get("force", False))
        candidates, skipped_unsupported, errors = self._collect_local_paths(raw_paths)
        imported: list[dict] = []
        duplicates: list[dict] = []
        for path in candidates:
            name = path.name
            try:
                ebook_name(quote(name, safe=""))
                info = path.lstat()
                if not stat.S_ISREG(info.st_mode) or info.st_size <= 0:
                    raise APIError(400, "invalid_file", "文件为空或不是常规文件。")
                if info.st_size > MAX_PDF:
                    raise APIError(413, "too_large", "文件超过大小上限。")
                spec = ebook_converter.spec_for_name(name)
                if spec is None:
                    raise APIError(400, "unsupported_format", "暂不支持这个文件格式。")
                if spec.format_id == "pdf":
                    digest, pages, identity = source_facts(path)
                    fmt, unit_label = "pdf", "页"
                else:
                    facts = ebook_converter.inspect_ebook(path, name)
                    digest, pages, identity = facts["sha256"], facts["pages"], tuple(facts["identity"])
                    fmt, unit_label = facts["format"], facts["unit_label"]
            except APIError as exc:
                errors.append({"path": str(path), "name": name, "message": exc.payload["error"]["message"]})
                continue
            except OSError:
                errors.append({"path": str(path), "name": name, "message": "无法读取该本机文件，请检查权限。"})
                continue
            with self.lock:
                dup = self._classify_duplicate_locked(digest)
                if dup is not None and (not force or not dup["can_force_reimport"]):
                    duplicates.append({"name": name, "path": str(path), **dup})
                    continue
                hist = self._history_match_locked(digest)
                file = {
                    "id": uuid.uuid4().hex,
                    "name": name,
                    "size": info.st_size,
                    "pages": pages,
                    "format": fmt,
                    "unit_label": unit_label,
                    "sha256": digest,
                    "imported_at": datetime.now(timezone.utc).isoformat(),
                    "source_mode": "reference",
                    "source_path": str(path),
                    "identity": list(identity),
                }
                self.save(pending=[*self.data["pending"], file])
                entry: dict = {"file": public_file(file), "duplicate": False}
                if hist is not None:
                    entry["previously_converted"] = hist
                imported.append(entry)
        return {
            "imported": imported,
            "duplicates": duplicates,
            "errors": errors,
            "skipped_unsupported": skipped_unsupported,
            "state": self.state(),
        }

    def pick_sources(self, body: dict) -> dict:
        kind = body.get("kind", "files")
        paths = native_pick_sources(kind)
        if not paths:
            return {"cancelled": True, "imported": [], "duplicates": [], "errors": [], "skipped_unsupported": 0}
        result = self.import_paths({"paths": paths, "force": bool(body.get("force", False))})
        return {"cancelled": False, **result}

    def stage_source(self, incoming: Path, file: dict) -> None:
        source = self.source(file)
        previous = self.data.get("source_cleanup", [])
        # Record cleanup eligibility before moving the draft into its registered path.
        draft = {**file, "identity": list(file_identity(incoming)[:4])}
        self.save(source_cleanup=[*previous, draft])
        source.parent.mkdir(mode=0o700)
        incoming.rename(source)
        file["identity"] = list(file_identity(source))

    def register_source(self, incoming: Path, file: dict, **updates) -> None:
        previous = self.data.get("source_cleanup", [])
        try:
            self.stage_source(incoming, file)
            self.save(**updates, source_cleanup=previous)
        except (OSError, ValueError):
            self.reclaim_sources()
            raise

    def pending_files(self, ids: list[str]) -> list[dict]:
        pending = {file["id"]: file for file in self.data["pending"]}
        if any(file_id not in pending for file_id in ids):
            raise APIError(409, "not_pending", "只能操作当前待转换的文件。请刷新后重试。")
        return [pending[file_id] for file_id in ids]

    def remove(self, body: dict) -> dict:
        ids = selected_ids(body, "ids")
        with self.lock:
            files = self.pending_files(ids)
            copy_files = [file for file in files if not self.is_reference_source(file) and not file.get("source_reclaimed_at")]
            self.save(pending=[file for file in self.data["pending"] if file["id"] not in ids],
                      source_cleanup=[*self.data.get("source_cleanup", []), *copy_files])
            self.reclaim_sources()
            deferred = sum(isinstance(file, dict) and file.get("id") in ids
                           for file in self.data.get("source_cleanup", []))
            return {**self.state(), "cleanup_deferred": deferred}

    def book_jobs(self, body: dict) -> int:
        jobs = body.get("book_jobs", 1)
        if jobs is None:
            jobs = self.concurrency_policy["recommended"]
        limit = self.concurrency_policy["max"]
        if type(jobs) is not int or not 1 <= jobs <= limit:
            raise APIError(400, "invalid_book_jobs", f"并发数必须在 1 到 {limit} 本之间。")
        return jobs

    def start(self, body: dict) -> dict:
        ids = selected_ids(body, "ids")
        jobs = self.book_jobs(body)
        with self.lock:
            if any(set(ids) == {file["id"] for file in batch["files"]} for batch in self.data["batches"]):
                return self.state()
            files = self.pending_files(ids)
            order = self.data.get("queue_order", 0) + 1
            batch = {**self.new_batch(files, jobs), "waiting_for_dispatch": True, "queue_order": order}
            if body.get("auto_recover") is True:
                batch["auto_recover"] = True
            self.save(batches=[*self.data["batches"], batch], queue_order=order,
                      pending=[file for file in self.data["pending"] if file["id"] not in ids])
            self.dispatch_next_batch()
            return self.state()

    def pending_recoveries(self) -> dict[str, dict]:
        return {key: entry for key, entry in self.data.get("recoveries", {}).items()
                if entry["phase"] in {"waiting", "repairing", "retry"}}

    def enqueue_recoveries(self, tasks: list[dict], request_id: str, jobs: int, **updates) -> None:
        if not tasks:
            if updates:
                self.save(**updates)
            return
        order = self.data.get("queue_order", 0) + 1
        recoveries = self.data.get("recoveries", {}).copy()
        requests = set(self.data.get("recovery_requests", []))
        requests.update(item["request_id"] for item in recoveries.values())
        for task in tasks:
            recoveries[task["id"]] = {
                "request_id": request_id, "order": order, "book_jobs": jobs,
                "action": task["recovery_action"], "phase": "waiting",
                "retry_after_repair": False,
                "pages": task.get("page_repair", {}).get("pages"), "tier": task.get("retry_tier"),
                "review_receipt_sha256": task.get("page_repair", {}).get("review_receipt_sha256"),
            }
        self.save(queue_order=order, recoveries=recoveries, recovery_requests=sorted(requests | {request_id}), **updates)

    def recover_books(self, body: dict) -> dict:
        ids = selected_ids(body, "ids")
        request_id = body.get("request_id")
        if not isinstance(request_id, str) or not ID.fullmatch(request_id):
            raise APIError(400, "invalid_request_id", "请重新打开异常处理确认框。")
        # Older clients may send retry_after_repair. It never authorizes a PDF conversion.
        jobs = self.book_jobs(body)
        with self.lock:
            state = self.state()
            if (request_id in self.data.get("recovery_requests", [])
                    or any(item["request_id"] == request_id for item in self.data.get("recoveries", {}).values())
                    or any(request_id in item.get("request_ids", []) for item in self.data.get("page_repairs", {}).values()
                           if isinstance(item, dict))):
                return state
            keys = set(ids)
            selected = {task["id"]: task for batch in state["batches"] for task in batch["tasks"] if task["id"] in keys}
            tasks = [selected[key] for key in ids if selected.get(key, {}).get("recovery_action")]
            if not tasks:
                held = next((task["recovery_hold"] for task in selected.values() if task.get("recovery_hold")), None)
                if held:
                    raise APIError(409, "recovery_on_hold", held["reason"] + held["next_step"])
                reason = next((task["page_recovery_block_reason"] for task in selected.values()
                               if task.get("page_recovery_block_reason")), None)
                if reason:
                    raise APIError(409, "page_repair_unavailable", reason)
                raise APIError(409, "no_recovery", "所选书目已处理、已排队或当前无法恢复，请刷新查看。")
            self.enqueue_recoveries(tasks, request_id, jobs)
            return self.state()

    def cancel_recovery(self, body: dict) -> dict:
        ids = selected_ids(body, "ids")
        with self.lock:
            pending = self.pending_recoveries()
            updates = {key: {**pending[key], "phase": "cancelled"} for key in ids
                       if key in pending and pending[key]["request_id"] == body.get("request_id")
                       and key not in self.page_repair_events}
            if not updates:
                raise APIError(409, "already_dispatched", "处理已开始或已结束，请查看当前进度。")
            self.save(recoveries={**self.data["recoveries"], **updates})
            return self.state()

    def schedule_automatic_recovery(self, batch: dict) -> None:
        # Consume the opt-in in the same write as the recovery plan. Successors never inherit it.
        current = next((item for item in self.state()["batches"] if item["id"] == batch["id"]), None)
        if current and current["status"] in ACTIVE:
            return
        tasks = ([task for task in current["tasks"] if task.get("recovery_action") and task.get("recovery_automatic")
                  and not task.get("recovery")]
                 if current and current["status"] in {"needs-review", "failed", "completed"} else [])
        request_id = uuid.uuid4().hex if tasks else None
        batches = [{**item, "auto_recover": False, "auto_recovery_request_id": request_id} if item is batch else item
                   for item in self.data["batches"]]
        if tasks:
            self.enqueue_recoveries(tasks, request_id, batch["book_jobs"], batches=batches)
        else:
            self.save(batches=batches)

    def prepare_queued_retry(self, owner: dict, file: dict, task: dict, entry: dict) -> dict:
        if ebook_converter.is_pdf_file(file):
            # Disarm whole-book retries that were queued by a previous service version.
            raise APIError(409, "pdf_retry_requires_confirmation", "旧队列的整本重转未执行。请查看异常页或在详情中单独确认整本重转。")
        if hold := task.get("recovery_hold"):
            raise APIError(409, "recovery_on_hold", hold["reason"] + hold["next_step"])
        snapshot, registered = self.batch_snapshot(owner)
        if (task["status"] not in {"needs-review", "failed"} or task["retry_tier"] != entry["tier"]
                or not self.can_retry(task, owner, snapshot, registered)):
            raise APIError(409, "changed_task", "原批次状态或重转方式已变更，请重新确认。")
        return self.stage_retry(file)

    def dispatch_recoveries(self, pending: dict[str, dict]) -> None:
        # Page checks share a lock within each original collection. Other collections can run together.
        jobs = min(next(iter(pending.values()))["book_jobs"], self.concurrency_policy["max"])
        sources = {file["id"]: (batch, file) for batch in self.data["batches"] for file in batch["files"]}
        superseded = self.retries()
        repairs = [key for key, item in pending.items() if item["action"] == "repair" and item["phase"] != "retry"]
        owners = set()
        prepared = []
        paths = set()
        blocked = {}
        group = None
        try:
            for key in repairs or pending:
                entry = pending[key]
                try:
                    owner, file = sources[key]
                    if repairs and owner["id"] in owners:
                        continue
                    if key in superseded or key in self.book_deletions():
                        raise APIError(409, "stale_task", "原记录已删除或已有后续尝试。")
                    task, base, _ = self.result(key)
                    if repairs:
                        repair = task.get("page_repair", {})
                        if repair.get("pages") != entry["pages"]:
                            raise APIError(409, "changed_pages", "需核查的页码已变更，请重新确认。")
                        if "review_receipt_sha256" in entry and repair.get("review_receipt_sha256") != entry["review_receipt_sha256"]:
                            raise APIError(409, "changed_page_review", "排队期间复核记录已更改，请重新确认处理范围。")
                        self.launch_page_repair(task, base)
                        owners.add(owner["id"])
                    else:
                        # A managed queue has one tier. Keep the ebook worker pool separate from its PDF budget.
                        profile = (ebook_converter.is_pdf_file(file), entry["tier"])
                        if (group is not None and profile != group) or self.source(file) in paths:
                            continue
                        prepared.append(self.prepare_queued_retry(owner, file, task, entry))
                        paths.add(self.source(file))
                        group = profile
                except (APIError, KeyError, OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
                    reason = str(exc) if isinstance(exc, APIError) else "核对来源或准备重转失败，请检查原文件和可用空间。"
                    blocked[key] = {**entry, "phase": "blocked", "reason": reason}
                if len(owners) + len(prepared) >= jobs:
                    break
            recoveries = {**self.data["recoveries"], **blocked}
            if prepared:
                for file in prepared:
                    key = file["retry_of"]
                    recoveries[key] = {**pending[key], "phase": "done", "successor": file["id"]}
                self.launch_retries(prepared, jobs, group[1], recoveries=recoveries)
            elif blocked:
                self.save(recoveries=recoveries)
        finally:
            self.reclaim_sources()

    def dispatch_next_batch(self) -> None:
        with self.lock:
            batches = self.data["batches"]
            waiting = next((index for index, batch in enumerate(batches) if batch.get("waiting_for_dispatch")), None)
            pending = self.pending_recoveries()
            automatic = next((batch for batch in batches if batch.get("auto_recover")
                              and not batch.get("waiting_for_dispatch")), None)
            if waiting is None and not pending and not automatic:
                return
            try:
                self.require_idle(allow_waiting=True)
            except APIError as exc:
                if exc.payload["error"]["code"] not in {"batch_active", "page_repair_active"}:
                    raise
                return
            if automatic:
                self.schedule_automatic_recovery(automatic)
                return
            if pending:
                order = min(item["order"] for item in pending.values())
                if waiting is None or order < batches[waiting].get("queue_order", 0):
                    self.dispatch_recoveries({key: item for key, item in pending.items() if item["order"] == order})
                    return
            if waiting is None:
                return
            batch = dict(batches[waiting])
            del batch["waiting_for_dispatch"]
            self.save(batches=[*batches[:waiting], batch, *batches[waiting + 1:]])
            self.launch(batch)

    @staticmethod
    def pdf_files(batch: dict) -> list[dict]:
        return [file for file in batch["files"] if ebook_converter.is_pdf_file(file)]

    @staticmethod
    def ebook_files(batch: dict) -> list[dict]:
        return [file for file in batch["files"] if not ebook_converter.is_pdf_file(file)]

    def ebook_root(self, batch: dict) -> Path:
        return Path(batch["output"]) / "conversions" / "ebook"

    def ebook_state_path(self, batch: dict) -> Path:
        return self.ebook_batches_dir / f"{batch['id']}.json"

    def ebook_package_dir(self, batch: dict, file: dict) -> Path:
        stem = re.sub(r"[^0-9A-Za-z._\-\u4e00-\u9fff]+", "-", Path(file["name"]).stem).strip("-.")[:60] or "book"
        return self.ebook_root(batch) / f"{stem}-{file['id'][:8]}"

    def read_ebook_state(self, batch: dict) -> dict[str, dict]:
        path = self.ebook_state_path(batch)
        if not os.path.lexists(path):
            return {}
        record = read_record(self.ebook_batches_dir, path.name)
        items = record.get("items")
        return items if isinstance(items, dict) else {}

    def write_ebook_state(self, batch: dict, items: dict[str, dict]) -> None:
        with self.lock:
            self.ebook_batches_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            atomic_write(
                self.ebook_state_path(batch),
                json.dumps({"batch_id": batch["id"], "items": items}, ensure_ascii=False, indent=2).encode("utf-8"),
            )

    def new_batch(self, files: list[dict], jobs: int) -> dict:
        batch_id = uuid.uuid4().hex
        output = self.output_root / batch_id
        if any(ebook_converter.is_pdf_file(file) for file in files):
            root = output / "conversions" / "mineru"
            run_id = "collection-" + hashlib.sha256(os.fsencode(root)).hexdigest()[:24]
        else:
            run_id = "ebook-" + batch_id[:24]
        return {"id": batch_id, "run_id": run_id, "output": str(output), "files": files, "book_jobs": jobs}

    def retries(self) -> dict[str, str]:
        deletions = self.book_deletions()
        successors = {}
        for batch in reversed(self.data["batches"]):
            for file in batch["files"]:
                original = file.get("replaces_source_of") or file.get("retry_of") or batch.get("retry_of")
                if not original:
                    continue
                successor = file["id"]
                if deletions.get(successor, False) is None:
                    successor = successors.get(successor)
                if successor:
                    successors.setdefault(original, successor)
        return successors

    def attempts(self, batch: dict, file: dict, owners: dict[str, tuple[dict, dict]]):
        """Follow only recorded retries for the same content."""
        seen = set()
        origin = file["sha256"]
        while file["id"] not in seen and file["sha256"] == origin:
            seen.add(file["id"])
            yield batch, file
            previous = owners.get(file.get("retry_of") or batch.get("retry_of"))
            if previous is None:
                break
            batch, file = previous

    def apply_recovery_policy(self, task: dict, batch: dict, file: dict, owners: dict[str, tuple[dict, dict]]) -> None:
        attempts = list(self.attempts(batch, file, owners))
        task["conversion_attempt_count"] = len(attempts)
        if task["status"] not in {"failed", "needs-review"}:
            return
        repair = task.get("page_repair", {})
        already_basic = batch.get("mineru_tier") == "basic"
        reason = task.get("reason") or ""
        epub_image_failure = task.get("format") == "epub" and any(marker in reason for marker in (
            "正文包含无法解析的图片引用", "EPUB 源文件缺少清单声明的图片", "unreferenced asset files in reader/assets",
        ))
        exhausted_pdf = False
        if already_basic and repair.get("pages"):
            for owner, member in attempts:
                record = self.page_repair_record(member["id"])
                if (owner.get("mineru_tier") == "basic" and record.get("status") == "needs-review"
                        and self.page_review_change(record) is None
                        and not (repair.get("can_start") and repair.get("review_receipt_sha256")
                                 and repair["review_receipt_sha256"] != record.get("review_receipt_sha256"))
                        and record.get("pages") == record.get("checked_pages") == repair["pages"]
                        and self.page_repair_report(owner, member["id"], record)[0] is not None):
                    exhausted_pdf = True
                    if member["id"] != file["id"]:
                        task["previous_page_repair_id"] = member["id"]
                    break
        elif already_basic and "Missing materialized HTML image:" in reason:
            exhausted_pdf = True
        if exhausted_pdf:
            task["recovery_hold"] = {
                "reason": "MinerU Basic 已尝试，当前异常需要人工复核。",
                "next_step": repair.get("reason") or "请打开验收报告（如有），核对原 PDF 的异常页和读者稿后再处理。",
            }
        elif epub_image_failure and task.get("ebook_conversion_revision") == EPUB_CONVERSION_REVISION:
            task["recovery_hold"] = {
                "reason": "当前转换程序仍无法核验 EPUB 的图片和引用，已停止重复处理。",
                "next_step": "请查看失败原因和验收报告（如有），修复图片引用或更换 EPUB 后重新导入。",
            }
        task["recovery_automatic"] = bool((repair.get("can_start") and repair.get("status") in {"ready", "failed", "interrupted"})
                                         if ebook_converter.is_pdf_file(file)
                                         else task.get("transient_failure")) and "recovery_hold" not in task
        if task.get("recovery_hold") and repair:
            repair["can_start"] = False

    def can_retry(self, task: dict, batch: dict, snapshot: dict, registered: dict) -> bool:
        if not registered or snapshot["status"] not in RESUMABLE or snapshot.get("active") is not False:
            return False
        status = task["status"]
        if status in {"needs-review", "failed"}:
            return True
        if task.get("package_path") or status not in {"paused", "cancelled", "budget-exhausted"}:
            return False
        # Only a one-source registration can resume in place from a book-level control.
        return len(batch["files"]) > 1 or not self.controls(batch, snapshot, registered)[1]

    def page_repair_record(self, task_id: str) -> dict:
        record = self.data.get("page_repairs", {}).get(task_id)
        return record if isinstance(record, dict) and isinstance(record.get("id"), str) and ID.fullmatch(record["id"]) else {}

    def page_repair_root(self, batch: dict, task_id: str) -> Path:
        return self.output_root / batch["id"] / "page-repairs" / task_id

    def page_review_bytes(self, task_id: str) -> bytes | None:
        path = fixed_path(self.state_dir, f"page-reviews/{task_id}.json")
        if path is None:
            return None
        with path.open("rb") as stream:
            return stream.read(65_537)

    def page_review(self, task_id: str, base: Path, original: dict, pages: list[int]) -> tuple[dict | None, str | None]:
        try:
            raw = self.page_review_bytes(task_id)
            if raw is None:
                return None, None
            index = fixed_path(base, INDEX)
            if len(raw) > 65_536 or index is None:
                raise ValueError("missing base reader or oversized review")
            receipt = json.loads(raw)
            if not isinstance(receipt, dict):
                raise ValueError("review must be an object")
            original_reader = index.read_bytes()
            bound_reviews(receipt, {**original, "target_pages": pages,
                                     "index_sha256": hashlib.sha256(original_reader).hexdigest()},
                          original_reader)
        except (OSError, ValueError, RecursionError) as exc:
            raise APIError(409, "invalid_page_review", "无法核验本机复核记录。请检查文件权限、原转换包指纹和异常页登记。") from exc
        return receipt, hashlib.sha256(raw).hexdigest()

    def page_repair_report(self, batch: dict, task_id: str, record: dict) -> tuple[Path | None, dict]:
        report_id = record.get("id", "")
        candidate_id = record.get("candidate_id", report_id)
        if (not record.get("report_sha256") or not isinstance(report_id, str) or not ID.fullmatch(report_id)
                or not isinstance(candidate_id, str) or not ID.fullmatch(candidate_id)):
            return None, {}
        candidate = self.page_repair_root(batch, task_id) / candidate_id
        relative = REPORT if "candidate_id" not in record else f"reports/validation-result-{report_id}.json"
        path = fixed_path(candidate, relative)
        if path is not None and matching_digest(candidate, relative, record["report_sha256"]):
            return path, read_record(candidate, relative)
        return None, {}

    def archive_page_repair_report(self, batch: dict, task_id: str, record: dict) -> dict:
        """Keep the completed report before a resumed worker can replace it."""
        path, _ = self.page_repair_report(batch, task_id, record)
        try:
            if path is None:
                raise ValueError("missing previous repair report")
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() != record["report_sha256"]:
                raise ValueError("previous repair report changed")
            report_id = uuid.uuid4().hex
            atomic_write(path.with_name(f"validation-result-{report_id}.json"), data)
        except (OSError, ValueError) as exc:
            raise APIError(409, "page_repair_unavailable", "无法保全上次异常页报告。请核对报告和磁盘空间后继续。") from exc
        return {"id": report_id, "candidate_id": record["id"], "report_sha256": record["report_sha256"]}

    def page_repair_history(self, batch: dict, task_id: str, record: dict) -> list[dict]:
        return [{"id": prior["id"]} for prior in record.get("report_history", [])
                if self.page_repair_report(batch, task_id, prior)[0] is not None]

    def page_repair_base_identity(self, base: Path) -> list | None:
        paths = [fixed_path(base, relative) for relative in ("evidence/raw.zip", INDEX)]
        try:
            return [list(file_identity(path)) for path in paths] if all(paths) else None
        except OSError:
            return None

    def page_review_change(self, record: dict) -> str | None:
        if record.get("recovery_revision", 1) != PDF_PAGE_REPAIR_REVISION:
            return "页核查策略已更新"
        prior = record.get("evidence_tools", {})
        for name in PDF_PAGE_EVIDENCE_TOOLS:
            if name in prior and (current := repair_tool_facts(name)) is not None and current != prior[name]:
                return f"本机 {name} 已恢复或更新"
        return None

    def page_repair_checkpoints(
        self, batch: dict, file: dict, base: Path, record: dict, *, review_receipt: dict | None = None,
    ):
        candidate = self.page_repair_root(batch, file["id"]) / record["id"]
        try:
            from adapters.repair_mineru_pages import inspect_page_checkpoints

            if candidate.resolve() != candidate:
                return [], [], "identity"
        except ImportError:
            return [], [], "unavailable"
        except (OSError, RuntimeError):
            return [], [], "identity"
        return inspect_page_checkpoints(candidate, base, {
            "id": record["id"], "task_id": file["id"], "run_id": batch["run_id"],
            "source_sha256": file["sha256"], "archive_sha256": record["base_archive_sha256"],
            "target_pages": record["pages"],
        }, review_receipt=review_receipt)

    def page_repair_recovery_change(self, failure: dict, candidate: Path, checked: list[int]) -> str | None:
        if set(checked) - set(failure["checked_pages"]):
            return "已核验新增的页面检查点"
        if rules := repair_rules_fingerprint():
            if failure.get("rules") and rules != failure["rules"]:
                return "页核查规则已更新"
        if failure["signature"]["code"] == "storage":
            free = repair_free_space(candidate)
            if free >= 2 * 1024**3 and free > failure.get("free", 0):
                return "可用磁盘空间已恢复到至少 2 GiB"
        for tool, prior in failure.get("tools", {}).items():
            current = repair_tool_facts(tool)
            if current is not None and current != prior:
                return f"已检测到 {tool} 依赖恢复或更新"
        return None

    def block_page_repair(self, batch: dict, task: dict, record: dict, reason: str) -> None:
        if not record:
            return
        info = {"id": record["id"], "pages": record.get("pages", []), "status": "blocked", "can_start": False,
                "checked_pages": [], "resolved_pages": [], "reason": reason,
                "report": self.page_repair_report(batch, task["id"], record)[0] is not None}
        if history := self.page_repair_history(batch, task["id"], record):
            info["history"] = history
        task.update(page_repair=info, page_recovery_block_reason=reason)

    def page_repair_projection(
        self, batch: dict, file: dict, task: dict, base: Path, original: dict,
    ) -> tuple[Path, dict | None]:
        pages = repairable_pages(original, file)
        task_id = file["id"]
        record = self.page_repair_record(task_id)
        if not pages or (record and (record.get("base_archive_sha256") != original["archive_sha256"]
                                    or record.get("base_package") != str(base) or record.get("pages") != pages)):
            self.block_page_repair(batch, task, record, "原转换包或目标物理页已变更。已保留处理报告，请人工复核。")
            return base, None
        status = record.get("status", "ready")
        reason = record.get("reason")
        active = task_id in self.page_repair_events
        if status in {"running", "validating"} and not active:
            status = "interrupted"
            reason = ("已停止。继续时会核对已保存的页面证据。" if record.get("stop_requested")
                      else "服务已停止本次处理。继续时会核对已保存的页面证据。")
        report_path, report = self.page_repair_report(batch, task_id, record)
        candidate = self.page_repair_root(batch, task_id) / record["id"] if record else None
        assets = None
        checked, resolved = record.get("checked_pages", []), record.get("resolved_pages", [])
        checkpoint = None
        failure = record.get("last_failure")
        if status == "passed":
            checks = report.get("checks")
            binding = report.get("page_repair")
            asset_hashes = report.get("asset_hashes")
            if (candidate is not None and report.get("validator") == "mineru-pdf-package-validator"
                    and report.get("source_sha256") == file["sha256"]
                    and report.get("archive_sha256") == original["archive_sha256"]
                    and report.get("selected_pages") == original["selected_pages"]
                    and report.get("status") == "passed" and report.get("failures") == []
                    and isinstance(binding, dict) and binding.get("id") == record["id"]
                    and binding.get("task_id") == task_id and binding.get("run_id") == batch["run_id"]
                    and binding.get("target_pages") == binding.get("resolved_pages") == pages
                    and isinstance(checks, dict) and checks and all(value is True for value in checks.values())
                    and isinstance(asset_hashes, dict)
                    and self.source_valid_for_passed(file)):
                assets = reader_assets(candidate, self.source(file), report, report, asset_hashes=asset_hashes)
            if assets is None:
                status, reason = "failed", "异常页验收报告或读者文件已更改，请重新核查。"
            else:
                task.update(status="passed", reason=None, completed_at=record.get("finished_at"),
                            progress_fraction=1.0, estimated_pages=file["pages"], markdown=True,
                            asset_count=len(assets), package_path=str(candidate))
        previous_review_digest = record.get("review_receipt_sha256")
        review_receipt, review_digest, review_error = None, previous_review_digest, None
        if not active and status != "passed":
            try:
                review_receipt, review_digest = self.page_review(task_id, base, original, pages)
            except APIError as exc:
                review_error = str(exc)
        if not active and not review_error and status in {"interrupted", "failed", "paused"}:
            if (record.get("base_identity") is not None
                    and self.page_repair_base_identity(base) != record["base_identity"]):
                self.block_page_repair(batch, task, record, "原转换包文件身份已变更。已保留处理报告，请人工复核。")
                return base, None
            if file.get("source_reclaimed_at") or not self.source_intact(file):
                self.block_page_repair(batch, task, record, "无法核验原 PDF。已保留处理报告，请检查本机文件。")
                return base, None
            if review_digest != previous_review_digest:
                checked, resolved, disposition = [], [], "new-review"
            else:
                checked, resolved, disposition = self.page_repair_checkpoints(
                    batch, file, base, record, review_receipt=review_receipt,
                )
            if disposition in {"identity", "unavailable"}:
                self.block_page_repair(batch, task, record, "页核查依赖不可用，请检查服务环境。" if disposition == "unavailable"
                                       else "检查点与原件、原包或处理记录不匹配。已保留证据，请人工复核。")
                return base, None
            checkpoint = {"reused_pages": checked, "recheck_pages": sorted(set(pages) - set(checked)),
                          "reason": {"saved": "继续时复用已核验的检查点。", "missing": "尚无已提交的有效检查点。",
                                     "invalid": "部分或全部检查点已失效。",
                                     "new-review": "本机复核记录已变更，将创建新候选。"}[disposition]}
            if status == "paused" and failure:
                if change := self.page_repair_recovery_change(failure, candidate, checked):
                    status, reason = "failed", f"{repair_failure_reason(failure)}{change}，可按剩余目标页重试一次。"
        review_changed = review_digest is not None and review_digest != previous_review_digest
        change = self.page_review_change(record) if status == "needs-review" else None
        if review_changed and status == "needs-review":
            change = "已核验新的本机复核记录"
        if status == "needs-review":
            outstanding = "、".join(map(str, sorted(set(pages) - set(resolved)) or pages))
            if change:
                reason = f"{change}，可重新核查 PDF 物理页 {outstanding}。原包和上次报告会保留。"
            elif report_path is not None or not reason:
                reason = (f"PDF 物理页 {outstanding} 尚无可独立验收的恢复结果。"
                          "请对照原 PDF 与原独立验收、异常页核查报告，登记本机复核记录。"
                          "策略或相关本机工具更新后，也可再次按页核查。相同条件下不会重复排队。")
        can_start = not active and (status in {"ready", "failed", "interrupted"} or change is not None)
        if review_error:
            reason, can_start = review_error, False
        if can_start and record.get("report_sha256") and report_path is None:
            reason = "上次异常页报告缺失或摘要不符。请从备份恢复报告；无法恢复时，保留原件和候选包供人工复核。"
            can_start = False
        if can_start and (
            file.get("source_reclaimed_at") or not self.source_intact(file)
        ):
            reason = "无法核验原 PDF，请检查本机文件。"
            can_start = False
        task["page_repair"] = {
            "id": record.get("id"), "pages": pages, "reused_pages": file["pages"] - len(pages),
            "status": status, "can_start": can_start, "checked_pages": checked,
            "resolved_pages": resolved, "reason": reason, "report": report_path is not None,
            "review_receipt_sha256": review_digest,
        }
        if checkpoint is not None:
            task["page_repair"]["checkpoint"] = checkpoint
        if history := self.page_repair_history(batch, task_id, record):
            task["page_repair"]["history"] = history
        if failure and status in {"failed", "paused"}:
            task["page_repair"]["failure"] = {**failure["signature"], "count": failure["count"],
                                               "limit": PDF_PAGE_REPAIR_FAILURE_LIMIT}
        if status == "needs-review" or review_error:
            task["page_repair"]["review_path"] = str(self.state_dir / "page-reviews" / f"{task_id}.json")
        if binding := report.get("page_repair"):
            for key in ("blank_pages", "restored_pages", "unresolved_pages"):
                if key in binding:
                    task["page_repair"][key] = binding[key]
        return (candidate, assets) if assets is not None else (base, None)

    def save_page_repair(self, task_id: str, record: dict) -> None:
        updates = {"page_repairs": {**self.data.get("page_repairs", {}), task_id: record}}
        entry = self.data.get("recoveries", {}).get(task_id)
        if entry and entry["phase"] in {"waiting", "repairing"} and entry["action"] == "repair":
            status = record["status"]
            phase = "done"
            if status == "interrupted" or record.get("stop_requested"):
                phase = "cancelled"
            elif status in {"running", "validating"}:
                phase = "repairing"
            updates["recoveries"] = {**self.data["recoveries"], task_id: {**entry, "phase": phase, "retry_after_repair": False}}
        self.save(**updates)

    def start_page_repair(self, body: dict) -> dict:
        task_id, = selected_ids(body, "id")
        with self.lock:
            if task_id in self.page_repair_events:
                return self.state()
            task, base, _ = self.result(task_id)
            if task.get("page_repair", {}).get("status") != "passed":
                self.require_idle()
                self.launch_page_repair(task, base)
            return self.state()

    def launch_page_repair(self, task: dict, base: Path | None) -> None:
        task_id = task["id"]
        info = task.get("page_repair", {})
        if hold := task.get("recovery_hold"):
            raise APIError(409, "recovery_on_hold", hold["reason"] + hold["next_step"])
        if (not info.get("can_start") or base is None or task_id in self.retries()):
            raise APIError(409, "page_repair_unavailable", task.get("page_recovery_block_reason")
                           or info.get("reason") or "这条记录暂时无法处理异常页，请查看当前状态。")
        batch, file = next((batch, file) for batch in self.data["batches"] for file in batch["files"]
                           if file["id"] == task_id)
        if not self.source_intact(file):
            raise APIError(409, "source_changed", "原 PDF 已移动或更改，请核对来源后重试。")
        snapshot, registered = self.batch_snapshot(batch)
        root = self.page_repair_root(batch, task_id)
        if (base.resolve() != base or root.resolve() != root or Path(batch["output"]) != self.output_root / batch["id"]
                or not self.can_retry(task, batch, snapshot, registered)
                or _process_group_members(int(snapshot.get("_pdf_snapshot", snapshot).get("process_group_id") or 0))):
            raise APIError(409, "page_repair_unavailable", "原批次仍有写入者或无法核验，请检查批次状态。")
        report = read_record(base, REPORT)
        record = self.page_repair_record(task_id) if info.get("id") else {}
        review_receipt, review_digest = self.page_review(task_id, base, report, info["pages"])
        if review_digest != info.get("review_receipt_sha256"):
            raise APIError(409, "changed_page_review", "本机复核记录已更改，请刷新后重新确认。")
        request_ids = record.get("request_ids", [])
        base_identity = self.page_repair_base_identity(base)
        if base_identity is None or (record.get("base_identity") is not None and base_identity != record["base_identity"]):
            raise APIError(409, "page_repair_unavailable", "无法核验原转换包文件身份，请人工复核。")
        if (review_digest != record.get("review_receipt_sha256")
                or (record.get("status") == "needs-review" and self.page_review_change(record))):
            history = record.get("report_history", [])
            if record.get("report_sha256"):
                history = [{"id": record["id"], "report_sha256": record["report_sha256"]}, *history]
            record = {"report_history": history}  # Start a separate candidate and keep earlier reports intact.
        elif record.get("report_sha256"):
            archived = self.archive_page_repair_report(batch, task_id, record)
            record = {**record, "report_history": [archived, *record.get("report_history", [])]}
            record.pop("report_sha256")
            record.pop("finished_at", None)
        entry = self.pending_recoveries().get(task_id)
        if entry and entry["action"] == "repair" and entry["request_id"] not in request_ids:
            request_ids = [*request_ids, entry["request_id"]]
        record = {**record, "id": record.get("id") or uuid.uuid4().hex,
                  "review_receipt_sha256": review_digest,
                  "base_archive_sha256": report["archive_sha256"], "base_package": str(base),
                  "base_identity": base_identity, "pages": info["pages"], "recovery_revision": PDF_PAGE_REPAIR_REVISION,
                  "evidence_tools": {name: repair_tool_facts(name) for name in PDF_PAGE_EVIDENCE_TOOLS},
                  "retry_after_pause": record.get("status") == "paused", "request_ids": request_ids,
                  "status": "running", "reason": None, "stop_requested": False}
        destination = root / record["id"]
        if destination.resolve() != destination:
            raise APIError(409, "page_repair_unavailable", "无法核验异常页的输出目录。")
        event = threading.Event()
        self.save_page_repair(task_id, record.copy())
        self.page_repair_events[task_id] = event
        try:
            threading.Thread(target=self.run_page_repair,
                             args=(batch, file, base, destination, record, event, review_receipt),
                             daemon=True, name=f"page-repair-{task_id[:8]}").start()
        except RuntimeError:
            del self.page_repair_events[task_id]
            result = self.page_repair_failure(destination, record, {"stage": "prepare", "code": "worker"},
                                              info["checked_pages"])
            self.save_page_repair(task_id, {**record, **result})

    def cancel_page_repair(self, body: dict) -> dict:
        task_id, = selected_ids(body, "id")
        with self.lock:
            if event := self.page_repair_events.get(task_id):
                record = self.page_repair_record(task_id)
                self.save_page_repair(task_id, {**record, "stop_requested": True})
                event.set()
            elif not self.page_repair_record(task_id):
                raise APIError(404, "page_repair_unavailable", "找不到这本书的异常页处理记录。")
            return self.state()

    def page_repair_failure(self, destination: Path, record: dict, signature: dict, checked: list[int]) -> dict:
        history = record.get("failures", [])
        rules = repair_rules_fingerprint()
        tool_names = (signature["tool"],) if signature.get("tool") else (
            PDF_REPAIR_TOOLS if signature["stage"] in {"baseline", "validation"} else ())
        tools = {name: repair_tool_facts(name) for name in tool_names}
        matches = [item for item in history if item["signature"] == signature and item["checked_pages"] == checked
                   and item["rules"] == rules and item["tools"] == tools]
        previous = record.get("last_failure") or {}
        same_after_pause = (record.get("retry_after_pause") and previous.get("signature") == signature
                            and record.get("initial_checked_pages", checked) == checked)
        count = max(len(matches) + 1, PDF_PAGE_REPAIR_FAILURE_LIMIT if same_after_pause else 0)
        failure = {"at": datetime.now(timezone.utc).isoformat(), "signature": signature, "checked_pages": checked,
                   "rules": rules, "tools": tools, "count": count}
        if signature["code"] == "storage":
            failure["free"] = repair_free_space(destination)
        paused = count >= PDF_PAGE_REPAIR_FAILURE_LIMIT
        reason = repair_failure_reason(failure)
        if paused:
            reason += "相同条件下重复失败且无新增有效检查点，已暂停，请人工复核。依赖恢复或取得新证据后可再核查。"
        else:
            reason += "未提交的页面仍待核查，可按原范围重试。"
        return {"status": "paused" if paused else "failed", "reason": reason, "last_failure": failure,
                "failures": [*history, failure]}

    def run_page_repair(
        self, batch: dict, file: dict, base: Path, destination: Path, record: dict, event: threading.Event,
        review_receipt: dict | None = None,
    ) -> None:
        task_id = file["id"]

        def progress(status: str, checked: list[int], resolved: list[int]) -> None:
            with self.lock:
                record.setdefault("initial_checked_pages", list(checked))
                record.update(status=status, checked_pages=list(checked), resolved_pages=list(resolved),
                              stop_requested=event.is_set())
                self.save_page_repair(task_id, record.copy())

        record.pop("initial_checked_pages", None)
        result = {"status": "failed", "reason": "异常页处理失败，请查看日志后重试。"}
        failure = None
        try:
            from adapters.repair_mineru_pages import run_page_repair

            with book_cleanup_lock(self.root(batch)):
                report = run_page_repair(
                    source=self.source(file), base=base, candidate=destination, pages=record["pages"],
                    source_sha256=file["sha256"], repair_id=record["id"], task_id=task_id, run_id=batch["run_id"],
                    cancelled=event.is_set, progress=progress, base_archive_sha256=record["base_archive_sha256"],
                    review_receipt=review_receipt,
                )
                if report is None:
                    result = {"status": "interrupted", "reason": "已停止。继续时会核对已保存的页面证据。"}
                else:
                    report_path = fixed_path(destination, REPORT)
                    if report_path is None or report != read_record(destination, REPORT):
                        raise ValueError("missing matching independent page repair report")
                    result = {"status": report["status"], "reason": validation_reason(report, file["pages"]),
                              "report_sha256": hashlib.sha256(report_path.read_bytes()).hexdigest(),
                              "finished_at": datetime.now(timezone.utc).isoformat()}
                    if report["status"] == "failed":
                        codes = [item.get("code") for item in report.get("failures", [])]
                        failure = {"stage": "baseline" if "page_repair_base" in codes else "validation",
                                   "code": "evidence", "checks": codes}
        except InvalidPageReview as exc:
            result = {"status": "needs-review", "reason": f"复核记录与原页不符。请更正登记后继续。{exc}"}
        except Exception as exc:
            if event.is_set():
                result = {"status": "interrupted", "reason": "已停止。继续时会核对已保存的页面证据。"}
            else:
                failure = repair_failure_signature(exc)
                logging.exception("Page repair failed for %s", task_id)
        finally:
            with self.lock:
                self.page_repair_events.pop(task_id, None)
                if failure:
                    checked, resolved, _ = self.page_repair_checkpoints(
                        batch, file, base, record, review_receipt=review_receipt,
                    )
                    result.update(self.page_repair_failure(destination, record, failure, checked),
                                  checked_pages=checked, resolved_pages=resolved)
                self.save_page_repair(task_id, {**record, **result, "stop_requested": event.is_set()})

    def stage_retry(self, file: dict) -> dict:
        if file.get("source_reclaimed_at") or not self.source_intact(file):
            msg = ("本机原文件已移动或更改，请核对原文件或重新导入。"
                   if self.is_reference_source(file) else "导入的源文件已释放或更改，请从原文件重新导入。")
            raise APIError(409, "source_changed", msg)
        source = self.source(file)
        retry = {**file, "id": uuid.uuid4().hex, "retry_of": file["id"],
                 "imported_at": self.batch_import_times()[file["id"]]}
        retry.pop("source_reclaimed_at", None)
        with tempfile.TemporaryDirectory(dir=self.sources, prefix=".upload-") as temporary:
            incoming = source
            if not self.is_reference_source(file):
                incoming = Path(temporary) / ("source" + (source.suffix.lower() or ".pdf"))
                clone_or_copy_regular(source, incoming)
            if ebook_converter.is_pdf_file(file):
                digest, pages, identity = source_facts(incoming)
            else:
                facts = ebook_converter.inspect_ebook(incoming, file["name"])
                digest, pages, identity = facts["sha256"], facts["pages"], facts["identity"]
            if digest != file["sha256"] or pages != file["pages"]:
                raise APIError(409, "source_changed", "原文件已更改，请核对来源后重新导入。")
            if self.is_reference_source(file):
                retry["identity"] = list(identity)
            else:
                self.stage_source(incoming, retry)
        return retry

    def launch_retries(self, files: list[dict], jobs: int, tier: str | None, **updates) -> None:
        batch = self.new_batch(files, min(jobs, len(files)))
        if len(files) == 1:
            batch["retry_of"] = files[0]["retry_of"]
        if tier:
            batch["mineru_tier"] = tier
        committed = {file["id"] for file in files}
        cleanup = [file for file in self.data.get("source_cleanup", []) if file["id"] not in committed]
        self.save(batches=[*self.data["batches"], batch], source_cleanup=cleanup, **updates)
        self.launch(batch)

    def retry_book(self, body: dict) -> dict:
        task_id, = selected_ids(body, "id")
        with self.lock:
            if task_id in self.book_deletions():
                raise APIError(409, "retry_unavailable", "这本书的转换记录已删除或正在清理。")
            if task_id in self.retries():
                return self.state()
            found = next(((batch, file) for batch in self.data["batches"] for file in batch["files"]
                          if file["id"] == task_id), None)
            if found is None:
                raise APIError(404, "unknown_task", "找不到此书的转换记录。")
            owner, file = found
            self.require_idle()
            snapshot, registered = self.batch_snapshot(owner)
            task, _, _ = self.result(task_id)
            if hold := task.get("recovery_hold"):
                raise APIError(409, "recovery_on_hold", hold["reason"] + hold["next_step"])
            if owner.get("mineru_tier") == "basic" and task.get("page_repair", {}).get("pages"):
                raise APIError(409, "same_strategy", "已用 MinerU Basic 重转，请查看异常页和验收报告。")
            if not self.can_retry(task, owner, snapshot, registered):
                raise APIError(409, "retry_unavailable", "此记录暂时无法重转，请查看当前状态。")
            try:
                self.launch_retries([self.stage_retry(file)], 1, task["retry_tier"])
            finally:
                self.reclaim_sources()
            return self.state()

    def link_epub_repair(self, body: dict) -> dict:
        original_id, = selected_ids(body, "id")
        repaired_id, = selected_ids(body, "repaired_id")
        with self.lock:
            old, _, _ = self.result(original_id)
            new, _, assets = self.result(repaired_id)
            retries = self.retries()
            if retries.get(original_id) == repaired_id:
                return self.state()
            owners = {file["id"]: file for batch in self.data["batches"] for file in batch["files"]}
            original, repaired = owners[original_id], owners[repaired_id]
            if (old["status"] != "needs-review" or old.get("format") != "epub"
                    or "EPUB 源文件缺少清单声明的图片" not in (old.get("reason") or "")
                    or new["status"] != "passed" or new.get("format") != "epub" or assets is None
                    or original_id in retries or repaired_id in retries or repaired.get("replaces_source_of")
                    or original_id in self.pending_recoveries()):
                raise APIError(409, "epub_repair_unavailable", "只有通过验收的补图 EPUB 才能替换当前缺图记录。")
            try:
                intact = self.source_intact(original) and self.source_intact(repaired)
                restored = intact and ebook_converter.restores_missing_epub_images(
                    self.source(original), self.source(repaired),
                ) and self.source_intact(original) and self.source_intact(repaired)
            except (APIError, BadZipFile, OSError, RuntimeError, ValueError):
                restored = False
            if not restored:
                raise APIError(409, "epub_repair_mismatch", "修复版必须保留原 EPUB 内容，且仅补齐清单中缺失的图片。")
            self.save(batches=[
                {**batch, "files": [({**file, "replaces_source_of": original_id} if file["id"] == repaired_id else file)
                                    for file in batch["files"]]}
                if any(file["id"] == repaired_id for file in batch["files"]) else batch
                for batch in self.data["batches"]
            ])
            return self.state()

    def source_list(self, batch: dict) -> Path:
        return self.state_dir / f"sources-{batch['id']}.txt"

    def root(self, batch: dict) -> Path:
        return Path(batch["output"]) / "conversions" / "mineru"

    def registration(self, batch: dict) -> dict:
        pdfs = self.pdf_files(batch)
        if not pdfs:
            return {}
        run_id = batch["run_id"]
        directory = self.manager_state / run_id
        path = directory / "progress-current.json"
        if not os.path.lexists(path):
            return {}
        record = read_record(directory, path.name)
        frozen = fixed_path(directory, "source-list.txt")
        if (record.get("run_id") != run_id or record.get("task_type") != "pdf-collection"
                or record.get("route") != "mineru" or record.get("pages") != "all"
                or record.get("output_root") != batch["output"] or record.get("run_root") != str(self.root(batch))
                or record.get("source") != str(self.source_list(batch)) or frozen is None
                or record.get("source_list_snapshot") != str(frozen)
                or frozen.read_text(encoding="utf-8").splitlines() != [str(self.source(file)) for file in pdfs]):
            raise APIError(409, "registration_mismatch", "转换登记与此批次不匹配。")
        return record

    def command(self, action: str, *args: str) -> dict:
        if action == "status" and len(args) == 1 and manager_command is _ORIGINAL_MANAGER_COMMAND:
            try:
                return manager_status_task(self.manager_state, args[0])
            except (KeyError, OSError, TypeError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
                return {"status": "failed", "error": str(exc)}
        return manager_command(self.manager_state, action, *args)

    def _update_ebook_record(self, batch: dict, file_id: str, **updates) -> None:
        with self.lock:
            items = self.read_ebook_state(batch)
            current = dict(items.get(file_id, {}))
            current.update(updates)
            items[file_id] = current
            self.write_ebook_state(batch, items)

    def _launch_ebooks(self, batch: dict, *, resume: bool = False) -> None:
        ebooks = self.ebook_files(batch)
        if not ebooks:
            return
        with self.lock:
            if batch["id"] in self.active_ebook_batches:
                return
            items = self.read_ebook_state(batch) if resume else {}
            superseded = self.retries() if resume else {}
            pending_books: list[dict] = []
            for file in ebooks:
                fid = file["id"]
                if fid in superseded:
                    continue
                existing = items.get(fid, {})
                if resume and existing.get("status") == "passed":
                    pkg_path = self.ebook_package_dir(batch, file)
                    pkg = fixed_path(self.ebook_root(batch), pkg_path.name, directory=True)
                    report = read_record(pkg, REPORT) if pkg else {}
                    if pkg and report.get("status") == "passed" and ebook_reader_assets(pkg, self.source(file), file, report) is not None:
                        continue
                items[fid] = {
                    "status": "queued",
                    "stage": None,
                    "substage": None,
                    "progress_fraction": None,
                    "dispatched_at": None,
                    "finished_at": None,
                    "package_path": None,
                    "reason": None,
                    "adapter": None,
                }
                pending_books.append(file)
            self.write_ebook_state(batch, items)
            if not pending_books:
                return
            cancel_event = threading.Event()
            self.ebook_cancel_events[batch["id"]] = cancel_event
            self.active_ebook_batches.add(batch["id"])
            try:
                thread = threading.Thread(
                    target=self._run_ebook_batch,
                    args=(batch, pending_books, cancel_event),
                    daemon=True,
                )
                thread.start()
            except RuntimeError:
                self.active_ebook_batches.discard(batch["id"])
                self.ebook_cancel_events.pop(batch["id"], None)
                raise

    def _run_ebook_batch(self, batch: dict, files: list[dict], cancel_event: threading.Event) -> None:
        jobs = min(max(1, int(batch.get("book_jobs", 1))), len(files))

        def process_one(file: dict) -> None:
            fid = file["id"]
            if cancel_event.is_set():
                self._update_ebook_record(batch, fid, status="cancelled", stage=None, finished_at=datetime.now(timezone.utc).isoformat())
                return
            dispatched = datetime.now(timezone.utc).isoformat()
            self._update_ebook_record(batch, fid, status="running", stage="parsing", dispatched_at=dispatched, finished_at=None, reason=None)
            package = self.ebook_package_dir(batch, file)
            try:
                source = self.source(file)
                if not self.source_intact(file):
                    raise APIError(409, "source_changed", f"上传的文件已移动或更改：{file['name']}")
                ebook_root = self.ebook_root(batch)
                ebook_root.mkdir(parents=True, exist_ok=True)
                if os.path.lexists(package):
                    if identity := cleanup_tree(package):
                        remove_cleanup_tree(package, identity)
                    else:
                        raise ValueError("unable to clean previous partial package")
                if cancel_event.is_set():
                    self._update_ebook_record(batch, fid, status="cancelled", stage=None, finished_at=datetime.now(timezone.utc).isoformat())
                    return
                spec = ebook_converter.spec_for_name(file["name"])
                fmt = file.get("format") or (spec.format_id if spec else None)
                unit_label = file.get("unit_label") or (spec.unit_label if spec else "册")
                if not fmt:
                    raise APIError(400, "unsupported_format", "暂不支持这个文件格式。")
                def on_progress(stage_name: str, fraction: float, label: str) -> None:
                    self._update_ebook_record(
                        batch,
                        fid,
                        stage=stage_name,
                        progress_fraction=round(min(0.99, max(0.0, fraction)), 4),
                        substage={"phase": stage_name, "label": label, "done": None, "total": None},
                    )

                report = ebook_converter.convert_ebook_to_package(
                    source,
                    package,
                    format_id=fmt,
                    source_sha256=file["sha256"],
                    original_name=file["name"],
                    unit_count=file["pages"],
                    unit_label=unit_label,
                    progress_callback=on_progress,
                )
                finished = datetime.now(timezone.utc).isoformat()
                reasons = [*report.get("failures", []), *report.get("review", [])]
                self._update_ebook_record(
                    batch,
                    fid,
                    status=report["status"],
                    stage=None,
                    substage=None,
                    progress_fraction=1.0 if report["status"] == "passed" else None,
                    finished_at=finished,
                    package_path=str(package),
                    reason="；".join(reasons) if reasons and report["status"] != "passed" else None,
                    adapter=report.get("adapter"),
                    ebook_conversion_revision=EPUB_CONVERSION_REVISION if fmt == "epub" else None,
                )
            except (APIError, OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
                logging.warning("Preview ebook conversion failed for %s: %s", fid, exc)
                self._update_ebook_record(
                    batch,
                    fid,
                    status="failed",
                    stage=None,
                    finished_at=datetime.now(timezone.utc).isoformat(),
                    package_path=str(package) if package.is_dir() else None,
                    reason=str(exc) or "电子书转换失败，请检查原文件后重试。",
                    ebook_conversion_revision=EPUB_CONVERSION_REVISION if file.get("format") == "epub" else None,
                    transient_failure=(isinstance(exc, subprocess.TimeoutExpired)
                                       or (isinstance(exc, OSError) and exc.errno in TRANSIENT_IO_ERRORS)),
                )

        try:
            with ThreadPoolExecutor(max_workers=jobs) as pool:
                list(pool.map(process_one, files))
        finally:
            with self.lock:
                self.active_ebook_batches.discard(batch["id"])
                self.ebook_cancel_events.pop(batch["id"], None)
                if self.auto_reclaim_sources_enabled():
                    current = next((item for item in self.data["batches"] if item["id"] == batch["id"]), None)
                    if current is not None:
                        try:
                            self._reclaim_passed_batch_sources_locked(current, only_completed_batch=True, ebooks_only=True)
                        except (APIError, OSError, ValueError):
                            pass

    def launch(self, batch: dict, *, pdf_only: bool = False) -> None:
        pdfs = self.pdf_files(batch)
        ebooks = self.ebook_files(batch)
        if ebooks and not pdf_only:
            try:
                for file in ebooks:
                    if not self.source_intact(file):
                        raise APIError(409, "source_changed", f"上传的文件已移动或更改：{file['name']}")
                self._launch_ebooks(batch)
            except (APIError, OSError, RuntimeError) as exc:
                updated = {**batch, "launch_error": str(exc)}
                self.save(batches=[updated if item["id"] == batch["id"] else item for item in self.data["batches"]])
                if not pdfs:
                    return
        if not pdfs:
            return
        error = None
        try:
            if self.registration(batch):
                return
            root = self.root(batch)
            if root.resolve() != root:
                raise APIError(409, "invalid_output", "输出目录包含不可用的路径。")
            for file in pdfs:
                if not self.source_intact(file):
                    raise APIError(409, "source_changed", f"上传的 PDF 已移动或更改：{file['name']}")
            listing = self.source_list(batch)
            atomic_write(listing, "".join(f"{self.source(file)}\n" for file in pdfs).encode("utf-8"))
            self.recover_partial_registration(batch)
            args = ["--task-type", "pdf-collection", "--route", "mineru", "--pages", "all",
                    "--source-list", str(listing), "--output-root", batch["output"]]
            if batch.get("book_jobs", 1) > 1:
                args.extend(("--mineru-book-jobs", str(batch["book_jobs"])))
            if batch.get("mineru_tier") is not None:
                args.extend(("--mineru-tier", batch["mineru_tier"]))
            if self.mineru_kit is not None:
                args.extend(("--mineru-kit", self.mineru_kit))
            result = self.command("start", *args)
            error = message(result.get("error"), result.get("halt_reason"), result.get("status"))
        except APIError as exc:
            error = str(exc)
        except OSError:
            error = "无法读取上传文件或写入批次登记。"
        if self.registration(batch):
            return
        updated = {**batch, "launch_error": error or "转换管理器未登记此批次。"}
        self.save(batches=[updated if item["id"] == batch["id"] else item for item in self.data["batches"]])

    def recover_partial_registration(self, batch: dict) -> None:
        # The manager creates its directory before writing its registration and
        # spawns a worker only after that registration is published.
        run_id = batch["run_id"]
        directory = self.manager_state / run_id
        if not directory.is_dir():
            return
        lock = fixed_path(self.manager_state, f".launch-locks/{run_id}/.state.lock")
        if lock is None:
            raise APIError(409, "partial_registration", "无法核验不完整的转换登记。")
        with lock.open("a") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise APIError(409, "launch_in_progress", "转换管理器正在登记此批次。") from None
            if self.registration(batch):
                return
            try:
                if directory.resolve() != directory:
                    raise ValueError("unverified registration directory")
                draft_files(directory, REGISTRATION_DRAFT_FILE)
            except (OSError, ValueError):
                raise APIError(409, "partial_registration", "无法核验不完整的转换登记。") from None
            draft = directory.with_name(f".partial-{run_id}-{uuid.uuid4().hex}")
            directory.rename(draft)
            try:
                discard_draft(draft, REGISTRATION_DRAFT_FILE)
            except (OSError, ValueError):
                logging.warning("Could not reclaim preview draft %s.", draft.name)

    def _ebook_snapshot(self, batch: dict) -> tuple[dict, dict]:
        ebooks = self.ebook_files(batch)
        if not ebooks:
            return {}, {}
        active = batch["id"] in self.active_ebook_batches
        if not os.path.lexists(self.ebook_state_path(batch)) and not active:
            error = batch.get("launch_error")
            return ({"status": "failed" if error else "unknown", "current_phase": "dispatch",
                     "error": error or "此批次尚未登记，可继续启动。"}, {})
        items = self.read_ebook_state(batch)
        statuses = []
        active_count = 0
        for file in ebooks:
            rec = items.get(file["id"], {})
            st = rec.get("status") or "unknown"
            if not active and st in ACTIVE:
                st = "paused"
            if st == "running":
                active_count += 1
            statuses.append(st)
        if active:
            status = "running"
        elif any(st == "paused" for st in statuses):
            status = "paused"
        elif any(st == "cancelled" for st in statuses):
            status = "cancelled"
        elif statuses and all(st == "failed" for st in statuses):
            status = "failed"
        elif any(st in {"needs-review", "failed"} for st in statuses):
            status = "needs-review"
        elif statuses and all(st == "passed" for st in statuses):
            status = "completed"
        else:
            status = "unknown"
        snapshot = {
            "run_id": batch["run_id"],
            "status": status,
            "active": active,
            "current_phase": "ebook-conversion" if active else "finished",
            "concurrency": {
                "active_file_count": active_count if active else 0,
                "file_limit": min(batch.get("book_jobs", 1), len(batch["files"])),
            },
        }
        registered = {"run_id": batch["run_id"], "resume_command": ["resume"]}
        return snapshot, registered

    def batch_snapshot(self, batch: dict) -> tuple[dict, dict]:
        if batch.get("waiting_for_dispatch"):
            return {"status": "queued", "active": False, "current_phase": "waiting-for-dispatch",
                    "concurrency": {"active_file_count": 0}}, {}
        pdfs = self.pdf_files(batch)
        ebooks = self.ebook_files(batch)
        if not pdfs and ebooks:
            return self._ebook_snapshot(batch)
        registered = {}
        try:
            registered = self.registration(batch)
            if not registered:
                error = batch.get("launch_error")
                pdf_snapshot = {"status": "failed" if error else "unknown", "current_phase": "dispatch",
                                "error": error or "此批次尚未登记，可继续启动。"}
            else:
                pdf_snapshot = self.command("status", batch["run_id"])
                if (pdf_snapshot.get("run_id") != batch["run_id"] or pdf_snapshot.get("run_root") != str(self.root(batch))
                        or pdf_snapshot.get("route") != "mineru" or pdf_snapshot.get("task_type") != "pdf-collection"
                        or pdf_snapshot.get("status") not in ACTIVE | RESUMABLE):
                    raise APIError(503, "invalid_snapshot", message(pdf_snapshot.get("error")) or "无法读取此批次的状态。")
        except APIError as exc:
            pdf_snapshot = {"status": "unknown", "error": str(exc)}
        if not ebooks:
            return pdf_snapshot, registered

        eb_snapshot, eb_registered = self._ebook_snapshot(batch)
        combined_reg = registered or eb_registered
        pdf_st, eb_st = pdf_snapshot["status"], eb_snapshot["status"]
        pdf_active = bool(pdf_snapshot.get("active"))
        eb_active = bool(eb_snapshot.get("active"))
        active = pdf_active or eb_active
        if pdf_st in ACTIVE or eb_st in ACTIVE:
            status = "running"
        elif pdf_st == "paused" or eb_st == "paused":
            status = "paused"
        elif pdf_st == "cancelled" or eb_st == "cancelled":
            status = "cancelled"
        elif pdf_st == "unknown" or eb_st == "unknown":
            status = "unknown"
        elif pdf_st == "failed" and eb_st == "failed":
            status = "failed"
        elif pdf_st in {"failed", "needs-review"} or eb_st in {"failed", "needs-review"}:
            status = "needs-review"
        elif pdf_st == "completed" and eb_st == "completed":
            status = "completed"
        else:
            status = pdf_st
        pdf_conc = pdf_snapshot.get("concurrency") or {}
        eb_conc = eb_snapshot.get("concurrency") or {}
        pdf_act_count = pdf_conc.get("active_file_count")
        eb_act_count = eb_conc.get("active_file_count") or 0
        merged = {
            **pdf_snapshot,
            "status": status,
            "active": active,
            "current_phase": "ebook-conversion" if (eb_active and not pdf_active) else pdf_snapshot.get("current_phase"),
            "concurrency": {
                **pdf_conc,
                "active_file_count": (pdf_act_count + eb_act_count) if isinstance(pdf_act_count, int) else (eb_act_count if eb_active and not pdf_active else pdf_act_count),
                "file_limit": pdf_conc.get("file_limit", min(batch.get("book_jobs", 1), len(batch["files"]))),
            },
            "_pdf_snapshot": pdf_snapshot,
            "_pdf_registered": registered,
            "_eb_snapshot": eb_snapshot,
            "_eb_registered": eb_registered,
        }
        return merged, combined_reg

    def require_idle(self, *, except_id: str | None = None, allow_waiting: bool = False) -> None:
        # Call with the state lock held through acceptance and dispatch.
        if not allow_waiting and self.pending_recoveries():
            raise APIError(409, "recovery_active", "异常处理已排队，可用「处理异常」追加其他书目。")
        if self.page_repair_events:
            raise APIError(409, "page_repair_active", "正在处理异常页，请等待完成或停止后再提交。")
        for batch in self.data["batches"]:
            if batch["id"] == except_id or (allow_waiting and batch.get("waiting_for_dispatch")):
                continue
            if batch["id"] in self.active_ebook_batches:
                raise APIError(409, "batch_active", "已有批次正在转换或排队，请等待结束后再提交。")
            snapshot, registered = self.batch_snapshot(batch)
            if (snapshot["status"] in ACTIVE
                    or (snapshot["status"] == "unknown" and registered.get("status") in ACTIVE)):
                raise APIError(409, "batch_active", "已有批次正在转换或排队，请等待结束后再提交。")

    def controls(self, batch: dict, snapshot: dict, registered: dict) -> tuple[bool, bool]:
        if any(file["id"] in self.book_deletions() for file in batch["files"]):
            return False, False
        if batch.get("waiting_for_dispatch"):
            return True, False
        pdfs = self.pdf_files(batch)
        ebooks = self.ebook_files(batch)
        if not pdfs and ebooks:
            if not registered:
                return False, snapshot.get("current_phase") == "dispatch"
            status = snapshot["status"]
            active = bool(snapshot.get("active"))
            can_cancel = active or status == "paused"
            can_resume = not active and status in {"paused", "cancelled", "failed", "needs-review"}
            return can_cancel, can_resume
        if ebooks and "_pdf_snapshot" in snapshot:
            pdf_snap = snapshot["_pdf_snapshot"]
            pdf_reg = snapshot["_pdf_registered"]
            eb_snap = snapshot["_eb_snapshot"]
            eb_reg = snapshot["_eb_registered"]
            if not pdf_reg:
                pdf_cancel, pdf_resume = False, pdf_snap.get("current_phase") == "dispatch"
            else:
                p_status = pdf_snap["status"]
                pdf_cancel = p_status == "paused" or (p_status in ACTIVE and pdf_snap.get("active") is True)
                pdf_reclaimed = any(file.get("source_reclaimed_at") for file in pdfs)
                pdf_resume = not pdf_reclaimed and p_status in RESUMABLE and bool(pdf_reg.get("resume_command"))
                root = self.root(batch)
                if pdf_resume and fixed_path(root, "manifest.json") is None:
                    requires_manifest = (pdf_reg.get("batch_manifest_seen") is True
                                         or p_status in {"completed", "paused", "needs-review"}
                                         or (root.is_dir() and any(path.name != ".DS_Store" for path in root.iterdir())))
                    pdf_resume = not requires_manifest
            eb_cancel = bool(eb_snap.get("active")) or eb_snap.get("status") == "paused"
            eb_resume = not eb_snap.get("active") and (
                (not eb_reg and eb_snap.get("current_phase") == "dispatch")
                or eb_snap.get("status") in {"paused", "cancelled", "failed", "needs-review"}
            )
            return (pdf_cancel or eb_cancel), (not snapshot.get("active") and (pdf_resume or eb_resume))
        if not registered:
            return False, snapshot.get("current_phase") == "dispatch"
        status = snapshot["status"]
        can_cancel = status == "paused" or (status in ACTIVE and snapshot.get("active") is True)
        pdf_reclaimed = any(file.get("source_reclaimed_at") for file in pdfs)
        can_resume = not pdf_reclaimed and status in RESUMABLE and bool(registered.get("resume_command"))
        root = self.root(batch)
        if can_resume and fixed_path(root, "manifest.json") is None:
            requires_manifest = (registered.get("batch_manifest_seen") is True
                                 or status in {"completed", "paused", "needs-review"}
                                 or (root.is_dir() and any(path.name != ".DS_Store" for path in root.iterdir())))
            can_resume = not requires_manifest
        return can_cancel, can_resume

    def control(self, action: str, body: dict) -> dict:
        batch_id, = selected_ids(body, "id")
        with self.lock:
            batch = next((item for item in self.data["batches"] if item["id"] == batch_id), None)
            if batch is None:
                raise APIError(404, "unknown_batch", "找不到此批次。")
            if action == "cancel":
                if batch.get("waiting_for_dispatch"):
                    self.save(batches=[item for item in self.data["batches"] if item["id"] != batch_id],
                              pending=[*self.data["pending"], *batch["files"]])
                    return self.state()
                if body.get("queued_only") is True:
                    raise APIError(409, "already_dispatched", "此批次已开始派发，请刷新后查看当前状态。")
            before, registered = self.batch_snapshot(batch)
            can_cancel, can_resume = self.controls(batch, before, registered)
            if action == "resume" and can_resume:
                projected = next(item for item in self.state()["batches"] if item["id"] == batch_id)
                if any(task.get("recovery_hold") and not task.get("superseded_by") for task in projected["tasks"]):
                    raise APIError(409, "recovery_on_hold", "本批次有书需要人工复核，请打开异常详情查看下一步。")
                if len(batch["files"]) > 1 and body.get("confirmed_ids") != [file["id"] for file in batch["files"]]:
                    raise APIError(409, "confirm_batch", "这会续跑整个批次。请刷新页面核对书单，单本操作请使用书目行内按钮。")
                self.require_idle(except_id=batch_id)
            pdfs = self.pdf_files(batch)
            ebooks = self.ebook_files(batch)
            if not pdfs and ebooks:
                if action == "cancel" and (can_cancel or before["status"] == "cancelled"):
                    if event := self.ebook_cancel_events.get(batch_id):
                        event.set()
                    items = self.read_ebook_state(batch)
                    now_iso = datetime.now(timezone.utc).isoformat()
                    changed = False
                    for file in ebooks:
                        rec = items.get(file["id"], {})
                        if rec.get("status") in {"queued", "paused"}:
                            rec["status"] = "cancelled"
                            rec["stage"] = None
                            rec["finished_at"] = now_iso
                            changed = True
                    if changed:
                        self.write_ebook_state(batch, items)
                    return self.state()
                if action == "resume" and can_resume:
                    self._launch_ebooks(batch, resume=True)
                    return self.state()
                raise APIError(409, "invalid_batch_status", "当前批次状态不允许此操作。")

            if ebooks and action == "cancel" and (can_cancel or before["status"] == "cancelled"):
                if event := self.ebook_cancel_events.get(batch_id):
                    event.set()
                items = self.read_ebook_state(batch)
                now_iso = datetime.now(timezone.utc).isoformat()
                changed = False
                for file in ebooks:
                    rec = items.get(file["id"], {})
                    if rec.get("status") in {"queued", "paused"}:
                        rec["status"] = "cancelled"
                        rec["stage"] = None
                        rec["finished_at"] = now_iso
                        changed = True
                if changed:
                    self.write_ebook_state(batch, items)

            pdf_snap = before.get("_pdf_snapshot", before)
            pdf_reg = before.get("_pdf_registered", registered)
            if action == "resume" and can_resume:
                if ebooks:
                    self._launch_ebooks(batch, resume=True)
                if not pdf_reg:
                    self.launch(batch, pdf_only=True)
                elif pdf_snap.get("status") in RESUMABLE and pdf_reg.get("resume_command"):
                    try:
                        result = self.command("resume", batch["run_id"])
                        error = message(result.get("error"))
                    except APIError as exc:
                        error = str(exc)
                    if error:
                        after, _ = self.batch_snapshot(batch)
                        after_pdf = after.get("_pdf_snapshot", after)
                        if (after_pdf.get("status") == "unknown" or (after_pdf.get("status") == pdf_snap.get("status")
                                and after_pdf.get("resumed_at") == pdf_snap.get("resumed_at"))):
                            raise APIError(409, "control_failed", error)
            elif action == "cancel" and can_cancel:
                if pdf_reg and (pdf_snap.get("status") == "paused" or (pdf_snap.get("status") in ACTIVE and pdf_snap.get("active") is True)):
                    try:
                        result = self.command("cancel", batch["run_id"])
                        error = message(result.get("error"))
                    except APIError as exc:
                        error = str(exc)
                    if error:
                        after, _ = self.batch_snapshot(batch)
                        after_pdf = after.get("_pdf_snapshot", after)
                        if after_pdf.get("status") == "unknown" or after_pdf.get("status") == pdf_snap.get("status"):
                            raise APIError(409, "control_failed", error)
            elif not (action == "cancel" and before["status"] == "cancelled"):
                raise APIError(409, "invalid_batch_status", "当前批次状态不允许此操作。")
            return self.state()

    @staticmethod
    def book_cleanup_available(snapshot: dict, registered: dict) -> bool:
        if registered:
            return snapshot["status"] in RESUMABLE and snapshot.get("active") is False
        return snapshot["status"] == "failed" and snapshot.get("current_phase") == "dispatch"

    def _verify_cleanup_source(self, file: dict) -> None:
        if self.is_reference_source(file):
            return
        source = self.source(file)
        if not os.path.lexists(source.parent):
            return
        if (fixed_path(self.sources, file["id"], directory=True) is None
                or any(path != source for path in source.parent.iterdir())):
            raise APIError(409, "cleanup_unverified", "无法核验导入副本的目录，请检查目录中是否有其他文件或链接。")
        if os.path.lexists(source) and not self.source_intact(file):
            raise APIError(409, "cleanup_unverified", "导入副本与登记信息不一致，请检查副本是否被修改或替换。")

    def ebook_cleanup_targets(self, batch: dict, file: dict) -> list[Path]:
        ebook_root = self.ebook_root(batch)
        if ebook_root.resolve() != ebook_root or (ebook_root.exists() and not ebook_root.is_dir()):
            raise ValueError("unverified ebook directory")
        package = self.ebook_package_dir(batch, file)
        self._verify_cleanup_source(file)
        return [package] if os.path.lexists(package) else []

    def _formatted_cleanup_target(self, task_id: str) -> Path | None:
        record = self.data.get("formatting", {}).get(task_id)
        if not isinstance(record, dict):
            return None
        if self.formatting_active and record.get("status") in {"queued", "running"}:
            raise APIError(409, "formatting_active", "这本书正在本机格式化，请等格式化结束后再删除。")
        run = record.get("run", "")
        if isinstance(run, str) and ID.fullmatch(run):
            return fixed_path(self.state_dir, "formatted/" + run, directory=True)
        return None

    def book_cleanup_targets(self, batch: dict, file: dict, registered: dict) -> list[Path]:
        formatted = self._formatted_cleanup_target(file["id"])
        if not ebook_converter.is_pdf_file(file):
            targets = self.ebook_cleanup_targets(batch, file)
            return [*targets, formatted] if formatted is not None else targets
        root, source = self.root(batch), self.source(file)
        if root.resolve() != root or (root.exists() and not root.is_dir()):
            raise ValueError("unverified batch directory")
        package = run_root_for_entry(root, SourceEntry(str(source), file["name"], source_sha256=file["sha256"]))
        manifest = read_record(root, "manifest.json")
        results = read_record(root, "results.json")
        if not manifest:
            if root.exists() and any(root.iterdir()):
                raise ValueError("batch files exist without a verifiable manifest")
            attempt = None
            targets = []
        else:
            expected = {}
            for member in self.pdf_files(batch):
                entry = SourceEntry(str(self.source(member)), member["name"], source_sha256=member["sha256"])
                expected[entry.source_path] = {"path": str(run_root_for_entry(root, entry)),
                                               "source_sha256": member["sha256"]}
            if (not registered or manifest.get("mode") != "lan-pdf-route-aware-batch"
                    or manifest.get("package_layout") != FLAT_LAYOUT or manifest.get("batch_id") != root.name
                    or manifest.get("paths", {}).get("batch_root") != str(root)
                    or manifest.get("config", {}).get("pages") != "all" or manifest.get("run_roots") != expected):
                raise ValueError("unverified package ownership")
            attempt = _registered_mineru_attempts(root, manifest, results, expected).get(str(source))
            targets = [package, _child_log_root(package)]
            if attempt:
                targets.extend(stage for stage in root.glob(conversion_stage_prefix(attempt) + "*")
                               if MINERU_STAGE_NAME.fullmatch(stage.name))
        if registered and _active_conversion_processes(
            SourceEntry(str(source), file["name"], source_sha256=file["sha256"]), package, mineru_attempt=attempt,
        ):
            raise APIError(409, "collection_busy", "该书仍有转换进程，请停止转换后再试。")
        self._verify_cleanup_source(file)
        repair = self.page_repair_root(batch, file["id"])
        if self.page_repair_record(file["id"]) and os.path.lexists(repair):
            targets.append(repair)
        if formatted is not None:
            targets.append(formatted)
        return targets

    def _reclaim_empty_batch_locked(self, batch: dict) -> int:
        reclaimed = 0
        try:
            deletions = self.book_deletions()
            if not all(deletions.get(item["id"], False) is None for item in batch["files"]):
                return 0
            if source_list := fixed_path(self.state_dir, f"sources-{batch['id']}.txt"):
                reclaimed += tree_size(source_list)
                source_list.unlink(missing_ok=True)
            if ebook_state := fixed_path(self.ebook_batches_dir, f"{batch['id']}.json"):
                reclaimed += tree_size(ebook_state)
                ebook_state.unlink(missing_ok=True)
            run_id = batch.get("run_id")
            if (isinstance(run_id, str) and run_id and "/" not in run_id and "\\" not in run_id
                    and not any(
                        other is not batch and other.get("run_id") == run_id
                        and any(deletions.get(item["id"], False) is not None for item in other["files"])
                        for other in self.data["batches"]
                    )):
                if manager_dir := fixed_path(self.manager_state, run_id, directory=True):
                    if identity := cleanup_tree(manager_dir):
                        size = tree_size(manager_dir)
                        remove_cleanup_tree(manager_dir, identity)
                        reclaimed += size
            output_dir = Path(batch["output"])
            if ID.fullmatch(batch["id"]) and output_dir == self.output_root / batch["id"] and output_dir.resolve() == output_dir:
                root = self.root(batch)
                if root.exists() and root.resolve() == root and root.is_dir():
                    for name in ("manifest.json", "results.json", "progress-current.json",
                                 "progress.jsonl", "batch-progress.json", "run.log",
                                 "selected-sources.txt", "source-output-map.csv", ".DS_Store"):
                        if meta := fixed_path(root, name):
                            reclaimed += tree_size(meta)
                            meta.unlink(missing_ok=True)
                    for subdir_name in (".collection-attempts", "logs", ".batch-child-logs"):
                        if subdir := fixed_path(root, subdir_name, directory=True):
                            if identity := cleanup_tree(subdir):
                                size = tree_size(subdir)
                                remove_cleanup_tree(subdir, identity)
                                reclaimed += size
                ebook_dir = self.ebook_root(batch)
                if ebook_dir.exists() and ebook_dir.resolve() == ebook_dir and ebook_dir.is_dir():
                    if ds := fixed_path(ebook_dir, ".DS_Store"):
                        reclaimed += tree_size(ds)
                        ds.unlink(missing_ok=True)
                conv = output_dir / "conversions"
                if conv.exists() and conv.resolve() == conv and conv.is_dir():
                    for name in ("_current", "_consolidated"):
                        if subdir := fixed_path(conv, name, directory=True):
                            if identity := cleanup_tree(subdir):
                                size = tree_size(subdir)
                                remove_cleanup_tree(subdir, identity)
                                reclaimed += size
                    for name in (".pdf-collection-queue.lock", ".DS_Store"):
                        if lock_file := fixed_path(conv, name):
                            reclaimed += tree_size(lock_file)
                            lock_file.unlink(missing_ok=True)
                if output_dir.exists() and output_dir.resolve() == output_dir and output_dir.is_dir():
                    if ds := fixed_path(output_dir, ".DS_Store"):
                        reclaimed += tree_size(ds)
                        ds.unlink(missing_ok=True)
                for directory in (root, ebook_dir, conv, output_dir / "page-repairs", output_dir):
                    try:
                        directory.rmdir()
                    except OSError:
                        pass
        except (OSError, ValueError):
            logging.warning("Could not reclaim empty preview batch directory for %s.", batch.get("id"))
        return reclaimed

    def _delete_book_locked(self, task_id: str) -> tuple[bool, int, bool]:
        if task_id in self.pending_recoveries():
            raise APIError(409, "recovery_active", "请先撤回这本书的异常处理。")
        if task_id in self.page_repair_events:
            raise APIError(409, "page_repair_active", "请先停止这本书的异常页处理，再删除转换文件。")
        deletions = self.book_deletions()
        if task_id in deletions and deletions[task_id] is None:
            return False, 0, True
        found = next(((batch, file) for batch in self.data["batches"] for file in batch["files"]
                      if file["id"] == task_id), None)
        if found is None:
            raise APIError(404, "unknown_task", "找不到此书的转换记录。")
        batch, file = found
        root = self.root(batch)
        if not ID.fullmatch(batch["id"]) or Path(batch["output"]) != self.output_root / batch["id"]:
            raise APIError(409, "cleanup_unverified", "无法核验此批次的输出目录。")
        reclaimed = 0
        batch_emptied = False
        try:
            with book_cleanup_lock(root):
                snapshot, registered = self.batch_snapshot(batch)
                if not self.book_cleanup_available(snapshot, registered):
                    raise APIError(409, "cleanup_unavailable", "批次正在运行或状态无法核验，暂时无法删除。")
                if batch["id"] in self.active_ebook_batches:
                    raise APIError(409, "collection_busy", "该批次仍有转换进程，请停止转换后再试。")
                pdf_reg = snapshot.get("_pdf_registered", registered)
                if pdf_reg and _process_group_members(int(snapshot.get("process_group_id") or 0)):
                    raise APIError(409, "collection_busy", "该批次仍有转换进程，请停止转换后再试。")
                previous = deletions.get(task_id)
                was_passed = False
                passed_completed_at = None
                if previous is None:
                    pdf_snapshot = snapshot.get("_pdf_snapshot", snapshot)
                    task_before = self.task(
                        file, pdf_snapshot, CollectionEvidence(self.root(batch), pdf_snapshot), batch=batch,
                    )[0]
                    if task_before.get("status") == "passed":
                        was_passed = True
                        passed_completed_at = task_before.get("completed_at") or task_before.get("finished_at")
                paths = self.book_cleanup_targets(batch, file, pdf_reg)
                targets = {str(path): identity for path in paths if (identity := cleanup_tree(path)) is not None}
                if previous is not None and (
                    any(previous.get(path) != identity for path, identity in targets.items())
                    or any(path not in targets and os.path.lexists(path) for path in previous)
                ):
                    raise ValueError("cleanup plan changed after confirmation")
                if previous is None:
                    self.save(book_deletions={**deletions, task_id: targets})
                try:
                    for path, identity in targets.items():
                        size = tree_size(Path(path))
                        remove_cleanup_tree(Path(path), identity)
                        reclaimed += size
                    if not self.is_reference_source(file) and not file.get("source_reclaimed_at"):
                        source_size = tree_size(self.source(file))
                        self.discard_unregistered_source(file)
                        reclaimed += source_size
                    new_deletions = {**self.book_deletions(), task_id: None}
                    updates: dict = {"book_deletions": new_deletions}
                    if task_id in self.data.get("page_repairs", {}):
                        updates["page_repairs"] = {key: value for key, value in self.data["page_repairs"].items()
                                                   if key != task_id}
                    if was_passed:
                        updates["conversion_history"] = self._record_conversion_history_locked(
                            file,
                            completed_at=passed_completed_at,
                            deleted_at=datetime.now(timezone.utc).isoformat(),
                        )
                    cleared = self.data.get("cleared_history", [])
                    if task_id in cleared:
                        updates["cleared_history"] = [item for item in cleared if item != task_id]
                    formatting = self.data.get("formatting", {})
                    if task_id in formatting:
                        updates["formatting"] = {key: value for key, value in formatting.items() if key != task_id}
                    self.save(**updates)
                    batch_emptied = all(new_deletions.get(item["id"], False) is None for item in batch["files"])
                except (OSError, ValueError, APIError):
                    logging.warning("Could not finish preview book cleanup for %s.", task_id)
        except (AttributeError, OSError, RuntimeError, ValueError, subprocess.SubprocessError):
            raise APIError(409, "cleanup_unverified", "无法核验批次、文件归属或访问权限，请检查后重试。") from None
        if batch_emptied:
            reclaimed += self._reclaim_empty_batch_locked(batch)
        return self.book_deletions()[task_id] is not None, reclaimed, False

    def delete_book(self, body: dict) -> dict:
        task_id, = selected_ids(body, "id")
        with self.lock:
            cleanup_pending, _, _ = self._delete_book_locked(task_id)
            return {**self.state(), "cleanup_pending": cleanup_pending}

    def _estimate_book_bytes_locked(self, task_id: str) -> int:
        pending = next((file for file in self.data["pending"] if file["id"] == task_id), None)
        if pending is not None:
            return 0 if (self.is_reference_source(pending) or pending.get("source_reclaimed_at")) else tree_size(self.source(pending))
        if self.book_deletions().get(task_id, False) is None:
            return 0
        found = next(((batch, file) for batch in self.data["batches"] for file in batch["files"]
                      if file["id"] == task_id), None)
        if found is None:
            return 0
        batch, file = found
        total = 0 if (self.is_reference_source(file) or file.get("source_reclaimed_at")) else tree_size(self.source(file))
        seen: set[Path] = set()
        try:
            if not ebook_converter.is_pdf_file(file):
                seen.add(self.ebook_package_dir(batch, file))
            else:
                root = self.root(batch)
                source = self.source(file)
                entry = SourceEntry(str(source), file["name"], source_sha256=file["sha256"])
                package = run_root_for_entry(root, entry)
                seen.add(package)
                seen.add(_child_log_root(package))
                manifest = read_record(root, "manifest.json")
                results = read_record(root, "results.json")
                if manifest:
                    expected = {}
                    for member in self.pdf_files(batch):
                        member_entry = SourceEntry(str(self.source(member)), member["name"], source_sha256=member["sha256"])
                        expected[member_entry.source_path] = {
                            "path": str(run_root_for_entry(root, member_entry)),
                            "source_sha256": member["sha256"],
                        }
                    attempt = _registered_mineru_attempts(root, manifest, results, expected).get(str(source))
                    if attempt:
                        for stage in root.glob(conversion_stage_prefix(attempt) + "*"):
                            if MINERU_STAGE_NAME.fullmatch(stage.name):
                                seen.add(stage)
            record = self.data.get("formatting", {}).get(task_id)
            if isinstance(record, dict):
                run = record.get("run", "")
                if isinstance(run, str) and ID.fullmatch(run):
                    if formatted := fixed_path(self.state_dir, "formatted/" + run, directory=True):
                        seen.add(formatted)
        except (OSError, ValueError):
            pass
        for path in seen:
            total += tree_size(path)
        return total

    def cleanup_estimate(self, body: dict) -> dict:
        raw = body.get("ids")
        if not isinstance(raw, list) or any(not isinstance(item, str) or not ID.fullmatch(item) for item in raw):
            raise APIError(400, "invalid_ids", "需要提供有效的文件标识。")
        ids = list(dict.fromkeys(raw))
        with self.lock:
            by_id = {task_id: self._estimate_book_bytes_locked(task_id) for task_id in ids}
        return {"bytes": sum(by_id.values()), "by_id": by_id}

    def delete_books(self, body: dict) -> dict:
        ids = selected_ids(body, "ids")
        with self.lock:
            pending_map = {file["id"]: file for file in self.data["pending"]}
            pending_ids = [task_id for task_id in ids if task_id in pending_map]
            batch_ids = [task_id for task_id in ids if task_id not in pending_map]
            deleted_count = 0
            pending_count = 0
            reclaimed_bytes = 0
            failed = []
            if pending_ids:
                files = [pending_map[task_id] for task_id in pending_ids]
                pending_sizes = {
                    file["id"]: 0 if (self.is_reference_source(file) or file.get("source_reclaimed_at")) else tree_size(self.source(file))
                    for file in files
                }
                copy_files = [file for file in files if not self.is_reference_source(file) and not file.get("source_reclaimed_at")]
                remaining = [file for file in self.data["pending"] if file["id"] not in set(pending_ids)]
                self.save(pending=remaining,
                          source_cleanup=[*self.data.get("source_cleanup", []), *copy_files])
                self.reclaim_sources()
                deferred_ids = {file["id"] for file in self.data.get("source_cleanup", [])}
                for file in files:
                    if file["id"] not in deferred_ids:
                        reclaimed_bytes += pending_sizes[file["id"]]
                        deleted_count += 1
                    else:
                        pending_count += 1
            name_by_id = {file["id"]: file["name"] for batch in self.data["batches"] for file in batch["files"]}
            for task_id in batch_ids:
                try:
                    cleanup_pending, freed, already_deleted = self._delete_book_locked(task_id)
                except APIError as exc:
                    failed.append({"id": task_id, "name": name_by_id.get(task_id, task_id), "message": str(exc)})
                else:
                    reclaimed_bytes += freed
                    if cleanup_pending:
                        pending_count += 1
                    elif not already_deleted:
                        deleted_count += 1
            return {
                **self.state(),
                "deleted_count": deleted_count,
                "pending_count": pending_count,
                "failed_count": len(failed),
                "failed": failed,
                "reclaimed_bytes": reclaimed_bytes,
            }

    def _ebook_task(self, file: dict, batch: dict, ebook_records: dict[str, dict]) -> tuple[dict, Path | None, dict | None]:
        source = self.source(file)
        rec = ebook_records.get(file["id"], {})
        active = batch["id"] in self.active_ebook_batches
        status = rec.get("status") or "unknown"
        if not active and status in ACTIVE:
            status = "paused"
        reason = rec.get("reason")
        if status == "paused" and not reason:
            reason = "本机服务中断时该书尚未完成转换，可续跑或重试。"
        dispatched = timestamp(rec.get("dispatched_at"))
        finished = timestamp(rec.get("finished_at"))
        completed = None
        elapsed = None
        stage = rec.get("stage") if status in ACTIVE else None
        if status == "running" and dispatched is not None:
            elapsed = elapsed_seconds(dispatched, datetime.now(timezone.utc))
        elif status in {"passed", "needs-review", "failed", "cancelled"}:
            elapsed = elapsed_seconds(dispatched, finished)

        ebook_root = self.ebook_root(batch)
        pkg_candidate = self.ebook_package_dir(batch, file)
        package = (
            fixed_path(ebook_root, pkg_candidate.name, directory=True)
            if rec.get("package_path") == str(pkg_candidate)
            else None
        )
        report = {}
        assets = None
        processed = None
        if package is not None:
            cand_report = read_record(package, REPORT)
            if (cand_report.get("validator") == "ebook-package-validator"
                    and cand_report.get("source_sha256") == file["sha256"]):
                report = cand_report
        if status == "passed":
            if (package is not None and report.get("status") == "passed"
                    and report.get("failures") == [] and self.source_valid_for_passed(file)):
                assets = ebook_reader_assets(package, source, file, report)
            if assets is not None:
                processed = file["pages"]
                completed = finished
            else:
                status = "needs-review"
                reason = "验收证据或读者文件与当前来源不一致。"
        elif status in {"needs-review", "failed"} and report:
            details = [*report.get("failures", []), *report.get("review", [])]
            if details:
                reason = "；".join(details)

        return ({
            **public_file(file),
            "status": status,
            "ebook_conversion_revision": rec.get("ebook_conversion_revision"),
            "transient_failure": rec.get("transient_failure") is True,
            "stage": stage,
            "substage": rec.get("substage") if status in ACTIVE else None,
            "processed_pages": processed,
            "progress_fraction": 1.0 if status == "passed" else (rec.get("progress_fraction") if status in ACTIVE else None),
            "estimated_pages": processed,
            "eta_seconds": None,
            "processing_window": None,
            "elapsed_seconds": elapsed,
            "dispatched_at": dispatched.isoformat() if dispatched is not None else None,
            "finished_at": finished.isoformat() if finished is not None else None,
            "completed_at": completed.isoformat() if completed is not None else None,
            "revalidation_started_at": None,
            "revalidated_at": None,
            "checkpoint_at": None,
            "package_path": str(package) if package else None,
            "markdown": assets is not None,
            "report": bool(report),
            "asset_count": len(assets) if assets is not None else None,
            "retry_tier": None,
            "adapter": report.get("adapter") or rec.get("adapter"),
            "reason": reason,
        }, package, assets)

    def task(
        self,
        file: dict,
        snapshot: dict,
        evidence: CollectionEvidence,
        *,
        batch: dict | None = None,
        ebook_records: dict[str, dict] | None = None,
    ) -> tuple[dict, Path | None, dict | None]:
        if snapshot.get("current_phase") == "waiting-for-dispatch":
            return ({**public_file(file), "status": "queued", "stage": "waiting-for-dispatch"}, None, None)
        if not ebook_converter.is_pdf_file(file):
            owner = batch or next(
                (item for item in self.data["batches"] if any(f["id"] == file["id"] for f in item["files"])),
                None,
            )
            if owner is None:
                return ({**public_file(file), "status": "unknown", "stage": None, "substage": None,
                         "processed_pages": None, "progress_fraction": None, "estimated_pages": None,
                         "eta_seconds": None,
                         "processing_window": None, "elapsed_seconds": None, "dispatched_at": None,
                         "finished_at": None, "completed_at": None, "revalidation_started_at": None,
                         "revalidated_at": None, "checkpoint_at": None, "package_path": None,
                         "markdown": False, "report": False, "asset_count": None, "retry_tier": None,
                         "reason": "找不到所属批次记录。"}, None, None)
            records = ebook_records if ebook_records is not None else self.read_ebook_state(owner)
            return self._ebook_task(file, owner, records)
        source = self.source(file)
        registered = evidence.registered_package(source, file)
        package = (fixed_path(evidence.root, str(registered.relative_to(evidence.root)), directory=True)
                   if registered is not None else None)
        row = evidence.current_row(source, file, package)
        dispatch = evidence.current_dispatch(source, file, registered)
        status = "unknown"
        reason = message(row.get("error"), row.get("halt_reason"))
        report = {}
        assets = None
        processed = window = elapsed = stage = substage = progress_fraction = estimated_pages = eta_seconds = None
        dispatched = finished = completed = revalidation_started = revalidated = checkpoint = None
        if row.get("status") in {"passed", "needs-review", "failed"}:
            if registered is not None and row.get("run_root") == str(registered):
                if row.get("execution") == "skipped-existing":
                    revalidation_started, revalidated = evidence.timing_record(source, "startup-revalidation")
                    elapsed = elapsed_seconds(revalidation_started, revalidated)
                else:
                    started = timestamp(row.get("started_at"))
                    finished = timestamp(row.get("finished_at"))
                    attempt = row.get("attempt")
                    if isinstance(attempt, str) and ID.fullmatch(attempt):
                        logged = evidence.timing_record(source, "book-dispatched", attempt)
                        if logged and logged[0] <= (started or finished) <= finished and logged[1] <= finished:
                            dispatched = logged[0]
                    elapsed = elapsed_seconds(dispatched or started, finished)
            if package is not None and row.get("validation_report") == str(package / REPORT):
                report = read_record(package, REPORT)
                if (report.get("validator") != "mineru-pdf-package-validator" or report.get("status") != row["status"]
                        or (report.get("source_sha256") != file["sha256"]
                            and not (row["status"] == "failed" and report.get("source_sha256") is None))):
                    report = {}
            checks = report.get("checks")
            checks = checks if isinstance(checks, dict) else {}
            whole_book = (report.get("physical_page_count") == file["pages"]
                          and report.get("selected_pages") == list(range(1, file["pages"] + 1)))
            if whole_book and checks.get("middle_json_physical_sequence") is True:
                processed = file["pages"]
            if row["status"] == "passed":
                if (package is not None and whole_book and row.get("accepted") is True and row.get("full_pdf_coverage") is True
                        and row.get("total_pages") == file["pages"] and row.get("selected_page_count") == file["pages"]
                        and checks and all(value is True for value in checks.values()) and report.get("failures") == []
                        and self.source_valid_for_passed(file)):
                    assets = reader_assets(package, source, row, report)
                if assets is not None:
                    status, processed = "passed", file["pages"]
                    progress_fraction, estimated_pages = 1.0, file["pages"]
                    completed = finished
                    if revalidation_started is not None:
                        original_finish = timestamp(row.get("finished_at"))
                        if original_finish is not None and original_finish < evidence.activation:
                            completed = original_finish
                else:
                    status, processed = "needs-review", None
                    reason = "验收证据或读者文件与当前来源不一致。"
            elif row["status"] == "failed" or report:
                status = row["status"]
                reason = validation_reason(report, file["pages"]) or reason
            if (processed is not None and dispatched is not None and row.get("execution") == "converted"
                    and package is not None and evidence.published_this_attempt(source, file, package, dispatched)):
                logged_pages, _, logged_at = mineru_page_checkpoint(evidence.root, attempt, file["pages"], published=package)
                if logged_pages == processed and logged_at is not None and dispatched <= logged_at <= finished:
                    checkpoint = logged_at
        if status == "unknown":
            activity = snapshot.get("concurrency") or {}
            if snapshot["status"] in ACTIVE:
                active = str(source) in activity.get("active_sources", [])
                status = "running" if active else "queued"
                if dispatch is not None:
                    attempt, dispatched = dispatch
                    observed_at = datetime.now(timezone.utc)
                    elapsed = elapsed_seconds(dispatched, observed_at)
                    published = package if package and evidence.published_this_attempt(source, file, package, dispatched) else None
                    log_info = mineru_log_details(evidence.root, attempt, file["pages"], published=published)
                    processed, window, logged_at = log_info["processed"], log_info["window"], log_info["checkpoint"]
                    if logged_at is not None and dispatched <= logged_at <= observed_at:
                        checkpoint = logged_at
                    source_activity = snapshot.get("source_activity")
                    matched_activity = source_activity is None or (
                        isinstance(source_activity, list) and any(
                            item.get("source_path") == str(source) and timestamp(item.get("started_at")) == dispatched
                            for item in source_activity if isinstance(item, dict)
                        )
                    )
                    stage = "dispatched"
                    if published is not None:
                        status = stage = "awaiting-validation"
                        window = None
                        progress_fraction = 1.0
                        estimated_pages = file["pages"]
                        substage = {"phase": "validating", "label": "独立验收与门限核验", "done": None, "total": None}
                    elif processed is not None:
                        status = "running"
                        stage = "parsing" if window is not None else "inference-finished"
                        substage = log_info["substage"]
                        total_pages = file["pages"]
                        if total_pages > 0:
                            if window is not None:
                                window_pages = window["last"] - window["first"] + 1
                                effective = min(float(total_pages), processed + window_pages * log_info["window_fraction"])
                                progress_fraction = round(effective / total_pages, 4)
                                estimated_pages = (
                                    processed if log_info["window_fraction"] <= 0.0
                                    else min(max(processed, window["last"] - 1), int(effective))
                                )
                                anchor = log_info["first_window_at"]
                                if anchor is None or not (dispatched <= anchor <= observed_at):
                                    anchor = dispatched
                                work_elapsed = (observed_at - anchor).total_seconds()
                                if effective >= 3.0 and work_elapsed >= 6.0 and effective < total_pages:
                                    eta_seconds = max(1, int(round((total_pages - effective) * work_elapsed / effective)))
                            else:
                                progress_fraction = 1.0
                                estimated_pages = total_pages
                    elif matched_activity and active:
                        stage = "parsing"
                        substage = log_info["substage"]
                        if substage and substage.get("phase") == "loading-weights" and substage.get("total"):
                            progress_fraction = round(0.02 * min(1.0, substage["done"] / substage["total"]), 4)
                    elif matched_activity and str(source) in activity.get("waiting_sources", []):
                        stage = "waiting-resource"
                elif registered is not None and evidence.replay.get("active_source") == str(source):
                    stage = "revalidating"
                    revalidation_started = timestamp(evidence.replay.get("active_started_at"))
                elif snapshot.get("resumed_at") and package is not None and not active:
                    stage = "pending-revalidation"
            elif (snapshot["status"] == "failed" and snapshot.get("current_phase") == "worker-unverified"
                  and dispatch is not None and package is None):
                status = "failed"
                _, dispatched = dispatch
            elif snapshot["status"] in {"paused", "cancelled"}:
                status = snapshot["status"]
                if dispatch is not None:
                    attempt, dispatched = dispatch
                    if status == "cancelled" and evidence.cancelled_at is not None:
                        finalize = evidence.timing_record(source, "book-finished", attempt)
                        if finalize is None or finalize[0] != dispatched:
                            finished = evidence.cancelled_at
                            elapsed = elapsed_seconds(dispatched, finished)
        failures = report.get("failures")
        retry_tier = "basic" if isinstance(failures, list) and any(
            isinstance(failure, dict) and suspicious_empty_page(failure, file["pages"]) for failure in failures
        ) else None
        if (batch and batch.get("mineru_tier") == "basic") or "Missing materialized HTML image:" in (reason or ""):
            retry_tier = "basic"
        task = {**public_file(file), "status": status, "stage": stage, "substage": substage,
                 "processed_pages": processed, "progress_fraction": progress_fraction,
                 "estimated_pages": estimated_pages, "eta_seconds": eta_seconds,
                 "processing_window": window, "elapsed_seconds": elapsed,
                 "dispatched_at": dispatched.isoformat() if dispatched is not None else None,
                 "finished_at": finished.isoformat() if finished is not None else None,
                 "completed_at": completed.isoformat() if completed is not None else None,
                 "revalidation_started_at": revalidation_started.isoformat() if revalidation_started is not None else None,
                 "revalidated_at": revalidated.isoformat() if revalidated is not None else None,
                 "checkpoint_at": checkpoint.isoformat() if checkpoint is not None else None,
                 "package_path": str(package) if package else None, "markdown": assets is not None,
                 "report": bool(report), "asset_count": len(assets) if assets is not None else None,
                 "retry_tier": retry_tier,
                 "reason": reason or (batch_reason(snapshot) if status != "passed" else None)}
        if registered is not None and row and status in {"failed", "needs-review"}:
            task["attempt_counts"] = evidence.attempt_counts(source)
        if batch is not None and status == "needs-review" and package is not None and task["report"]:
            package, assets = self.page_repair_projection(batch, file, task, package, report)
        elif batch is not None and status in {"needs-review", "failed", "unknown"}:
            self.block_page_repair(batch, task, self.page_repair_record(file["id"]),
                                   "无法核验原转换包或验收报告。已保留处理证据，请人工复核。")
        repair = task.get("page_repair", {})
        missing_stopped_evidence = (task["status"] == "unknown" and registered is not None
                                    and snapshot.get("active") is False)
        if (task["status"] in {"needs-review", "failed"} or missing_stopped_evidence) and not repair.get("can_start"):
            if repair.get("reason") and repair.get("status") != "blocked":
                blocker = repair["reason"]
            elif file.get("source_reclaimed_at") or not self.source_intact(file):
                blocker = "无法核验原 PDF。请在原路径恢复登记的文件，或核对原件后重新导入。"
            elif package is None:
                blocker = "未找到可核验的原转换包。请查看失败原因并找回原包；若解析未生成包，请先排除所示原因。"
            elif not task["report"]:
                blocker = "原转换包缺少可核验的独立验收报告。请找回与本任务匹配的报告，或保留原包供人工复核。"
            else:
                blocker = repair.get("reason") or "验收报告没有可单独核查的物理页范围。请按报告所列失败项人工复核。"
            task["page_recovery_block_reason"] = blocker
        return task, package, assets

    def state(self) -> dict:
        with self.lock:
            batches = []
            recoveries = self.data.get("recoveries", {})
            pending_recoveries = self.pending_recoveries()
            cleared = set(self.data.get("cleared_history", []))
            deletions = self.book_deletions()
            retries = self.retries()
            formatting = self.data.get("formatting", {})
            imported = self.batch_import_times()
            owners = {file["id"]: (batch, file) for batch in self.data["batches"] for file in batch["files"]}
            for batch in self.data["batches"]:
                remaining = [file for file in batch["files"] if deletions.get(file["id"], False) is not None]
                if not remaining:
                    continue
                snapshot, registered = self.batch_snapshot(batch)
                pdf_snapshot = snapshot.get("_pdf_snapshot", snapshot)
                evidence = CollectionEvidence(self.root(batch), pdf_snapshot)
                ebook_records = self.read_ebook_state(batch) if self.ebook_files(batch) else {}
                cancel, resume = self.controls(batch, snapshot, registered)
                history_clearable = bool(registered) and snapshot["status"] in HISTORY_BATCH_STATUSES
                can_delete = self.book_cleanup_available(snapshot, registered)
                tasks = []
                for file in remaining:
                    if file["id"] in deletions:
                        task = {**public_file(file), "status": "cleanup-pending",
                                "superseded_by": retries.get(file["id"]),
                                "reason": "部分文件可能已删除。检查本机目录权限后可重试。"}
                    else:
                        task, package, _ = self.task(file, pdf_snapshot, evidence, batch=batch, ebook_records=ebook_records)
                        task["superseded_by"] = retries.get(file["id"])
                        if task["superseded_by"]:
                            task.update(markdown=False, asset_count=None)
                        elif package is not None:
                            revision, _ = reader_revision(self.state_dir, task, package)
                            if revision:
                                task["reader_revision"] = revision
                        self.apply_recovery_policy(task, batch, file, owners)
                        task["can_retry"] = (file["id"] not in retries and "recovery_hold" not in task
                                             and self.can_retry(task, batch, snapshot, registered))
                        previous = file.get("retry_of") or batch.get("retry_of")
                        if previous:
                            task["retry_of"] = previous
                        if file.get("replaces_source_of"):
                            task["replaces_source_of"] = file["replaces_source_of"]
                        recovery = recoveries.get(file["id"])
                        if recovery is None and previous and recoveries.get(previous, {}).get("successor") == file["id"]:
                            recovery = recoveries[previous]
                        if recovery and not task["superseded_by"]:
                            task["recovery"] = recovery
                        repair = task.get("page_repair", {})
                        if (task["status"] in {"needs-review", "failed"} and not task["superseded_by"]
                                and "recovery_hold" not in task
                                and file["id"] not in pending_recoveries and file["id"] not in self.page_repair_events
                                and (task["can_retry"] or (registered and snapshot["status"] in ACTIVE))):
                            if not ebook_converter.is_pdf_file(file):
                                task["recovery_action"] = "retry"
                            elif repair.get("can_start"):
                                task["recovery_action"] = "repair"
                        if repair:
                            repair["can_start"] &= task["can_retry"] and not self.page_repair_events
                            if task["superseded_by"] and repair["status"] == "ready":
                                repair["reason"] = "已有后续尝试，请从该书的最新记录操作。"
                    task["can_delete"] = can_delete and file["id"] not in pending_recoveries
                    task["imported_at"] = imported[file["id"]]
                    tasks.append(task)
                for task in tasks:
                    if task["status"] == "passed" and (record := formatting.get(task["id"])):
                        if not self.formatting_active and record["status"] in {"queued", "running"}:
                            record = {"status": "failed", "message": "本机服务结束时格式化未完成，可以重试。"}
                        task["formatting"] = record
                    task["history_cleared"] = history_clearable and task["status"] == "passed" and task["id"] in cleared
                resume &= not any(task.get("recovery_hold") and not task.get("superseded_by") for task in tasks)
                phase = snapshot.get("current_phase")
                if any(task["status"] == "awaiting-validation" for task in tasks):
                    phase = "mineru-independent-validation"
                activity = snapshot.get("concurrency") or {}
                jobs = batch.get("book_jobs", 1)
                active = snapshot["status"] in ACTIVE
                active_count = queue_count = None
                if active:
                    active_count = activity.get("active_file_count")
                    queue_count = sum(task["status"] == "queued" and task["stage"] not in {"pending-revalidation", "revalidating"}
                                      for task in tasks)
                elif snapshot["status"] != "unknown":
                    active_count = queue_count = 0
                concurrency = {
                    "requested_limit": jobs,
                    "file_limit": activity.get("file_limit", min(jobs, len(tasks))),
                    "active": active_count,
                    "queued": queue_count,
                }
                batches.append({"id": batch["id"], "run_id": batch["run_id"] if registered else None,
                                "retry_of": batch.get("retry_of"),
                                "auto_recover": bool(batch.get("auto_recover")),
                                **({"auto_recovery_request_id": batch["auto_recovery_request_id"]}
                                   if "auto_recovery_request_id" in batch else {}),
                                "status": snapshot["status"], "phase": phase,
                                "reason": batch_reason(snapshot),
                                "can_cancel": cancel, "can_resume": resume,
                                "resume_blocked_by_deletion": any(file["id"] in deletions for file in batch["files"]),
                                "history_clearable": history_clearable,
                                "concurrency": concurrency,
                                "tasks": tasks})
            return {"output_root": str(self.output_root), "source_root": str(self.sources), "batches": batches,
                    "export_directory": str(book_export.DEFAULT_DIRECTORY),
                    "formatting_available": book_format.executor() is not None, "formatting_active": self.formatting_active,
                    "concurrency_policy": self.concurrency_policy,
                    "page_repair_active": bool(self.page_repair_events),
                    "capabilities": self.capabilities,
                    "pending": [public_file(file) for file in self.data["pending"]]}

    def clear_completed(self, _body: dict) -> dict:
        with self.lock:
            snapshot = self.state()
            completed = []
            for batch in snapshot["batches"]:
                if batch["history_clearable"]:
                    completed.extend(task for task in batch["tasks"]
                                     if task["status"] == "passed" and not task["history_cleared"])
            if completed:
                ids = [task["id"] for task in completed]
                self.save(cleared_history=[*self.data.get("cleared_history", []), *ids])
                for task in completed:
                    task["history_cleared"] = True
            return {**snapshot, "cleared_count": len(completed)}

    def result(self, task_id: str) -> tuple[dict, Path | None, dict | None]:
        with self.lock:
            if task_id in self.book_deletions():
                raise APIError(404, "result_unavailable", "这本书的转换文件已删除或正在清理。")
            owners = {file["id"]: (batch, file) for batch in self.data["batches"] for file in batch["files"]}
            if pair := owners.get(task_id):
                batch, file = pair
                snapshot, _ = self.batch_snapshot(batch)
                pdf_snapshot = snapshot.get("_pdf_snapshot", snapshot)
                task, package, assets = self.task(file, pdf_snapshot, CollectionEvidence(self.root(batch), pdf_snapshot), batch=batch)
                self.apply_recovery_policy(task, batch, file, owners)
                if successor := self.retries().get(task_id):
                    task.update(superseded_by=successor, markdown=False, asset_count=None)
                    assets = None
                return task, package, assets
        raise APIError(404, "unknown_task", "找不到此转换项目。")

    def repair_report_file(self, task_id: str, *, original: bool = False, historical_id: str | None = None) -> Path | None:
        with self.lock:
            task, package, _ = self.result(task_id)
            info = task.get("page_repair", {})
            if not info.get("report") and historical_id is None:
                return None
            record = self.page_repair_record(task_id)
            batch = next(batch for batch in self.data["batches"] if any(f["id"] == task_id for f in batch["files"]))
            if historical_id is not None:
                past = next((prior for prior in record.get("report_history", []) if prior.get("id") == historical_id), None)
                return self.page_repair_report(batch, task_id, past)[0] if past else None
            if original:
                base = Path(record["base_package"])
                if not base.is_relative_to(self.root(batch)):
                    return None
                return fixed_path(base, REPORT)
            return self.page_repair_report(batch, task_id, record)[0]

    def open_result(self, body: dict) -> dict:
        task_id, = selected_ids(body, "id")
        with self.lock:
            task, package, _ = self.result(task_id)
            if task["status"] not in OPENABLE or package is None or package.resolve() != package or not package.is_dir():
                raise APIError(404, "result_unavailable", "此项目暂时没有可打开的结果目录。")
            reader = fixed_path(package, "reader", directory=True) if task["markdown"] else None
            open_local(reader or package)
        return self.state()

    def export_readers(self, ids: list[str]) -> list[book_export.Reader]:
        wanted = set(ids)
        found = {}
        with self.lock:
            deletions = self.book_deletions()
            if wanted.intersection(self.retries()):
                raise APIError(409, "export_unavailable", "所选书目已有后续尝试。请刷新列表，选择独立验收通过的最新结果。")
            for batch in self.data["batches"]:
                files = [file for file in batch["files"] if file["id"] in wanted]
                if not files:
                    continue
                snapshot, _ = self.batch_snapshot(batch)
                pdf_snapshot = snapshot.get("_pdf_snapshot", snapshot)
                evidence = CollectionEvidence(self.root(batch), pdf_snapshot)
                ebook_records = self.read_ebook_state(batch) if self.ebook_files(batch) else {}
                for file in files:
                    task_id = file["id"]
                    if task_id in deletions:
                        raise APIError(409, "export_unavailable", f"{file['name']}：转换文件已删除或正在清理。")
                    task, package, assets = self.task(file, pdf_snapshot, evidence, batch=batch, ebook_records=ebook_records)
                    index = fixed_path(package, INDEX) if package is not None else None
                    if task["status"] != "passed" or not task["report"] or assets is None or index is None:
                        raise APIError(409, "export_unavailable", f"{file['name']}：验收状态或读者文件已变化，请刷新后重试。")
                    if task.get("page_repair", {}).get("status") == "passed":
                        digest = read_record(package, REPORT).get("index_sha256")
                    elif ebook_converter.is_pdf_file(file):
                        digest = evidence.current_row(self.source(file), file, package).get("index_sha256")
                    else:
                        digest = read_record(package, REPORT).get("index_sha256")
                    found[task_id] = book_export.Reader(task_id, file["name"], index, digest, assets)
                wanted.difference_update(found)
                if not wanted:
                    return [found[task_id] for task_id in ids]
        raise APIError(404, "unknown_task", "部分所选书目已不在转换记录中，请刷新后重试。")

    def export_books(self, body: dict) -> dict:
        ids = selected_ids(body, "ids")
        mode = body.get("mode", "folder")
        group_size = body.get("group_size", 3)
        if mode not in ("folder", "zip", "attachments"):
            raise APIError(400, "invalid_export_mode", "请选择有效的导出方式。")
        if type(group_size) is not int or not 1 <= group_size <= 10:
            raise APIError(400, "invalid_group_size", "每组可选择 1 至 10 本书。")
        readers = self.export_readers(ids)
        try:
            root = book_export.export_directory(body.get("directory"))
            receipt = book_export.publish_export(root, readers, mode, group_size)
        except OSError as exc:
            raise APIError(409, "export_destination_failed", "无法写入导出目录，请检查磁盘和权限后重试。") from exc
        with self.lock:
            self.exports[receipt["id"]] = receipt
            if len(self.exports) > 32:
                del self.exports[next(iter(self.exports))]
        return receipt

    def start_formatting(self, body: dict) -> dict:
        ids = selected_ids(body, "ids")
        with self.lock:
            if self.formatting_active:
                raise APIError(409, "formatting_active", "本机正在格式化一批书，请等当前批次结束。")
            pandoc = book_format.executor()
            if not pandoc:
                raise APIError(409, "formatting_unavailable", "本机找不到用于校验的 Pandoc。")
            readers = self.export_readers(ids)
            (self.state_dir / "formatted").mkdir(mode=0o700, exist_ok=True)
            root = fixed_path(self.state_dir, "formatted", directory=True)
            if root is None:
                raise APIError(409, "formatting_directory", "无法使用本机格式化输出目录。")
            existing = self.data.get("formatting", {})
            queued = {}
            for item_id in ids:
                prev = existing.get(item_id)
                queued[item_id] = ({"status": "queued", "run": prev["run"]}
                                   if isinstance(prev, dict) and isinstance(prev.get("run"), str) else {"status": "queued"})
            self.save(formatting={**existing, **queued})
            self.formatting_active = True
            try:
                threading.Thread(target=self.format_books, args=(readers, root, pandoc), daemon=True).start()
            except RuntimeError:
                self.formatting_active = False
                raise
        return {"queued": len(readers)}

    def save_formatting(self, task_id: str, record: dict) -> None:
        with self.lock:
            self.save(formatting={**self.data.get("formatting", {}), task_id: record})

    def format_books(self, readers: list[book_export.Reader], root: Path, pandoc: str) -> None:
        try:
            for reader in readers:
                with self.lock:
                    prev = self.data.get("formatting", {}).get(reader.id)
                    previous_run = prev.get("run") if isinstance(prev, dict) and isinstance(prev.get("run"), str) else None
                running_record = {"status": "running", "run": previous_run} if previous_run else {"status": "running"}
                self.save_formatting(reader.id, running_record)
                try:
                    with tempfile.TemporaryDirectory(prefix=".format-", dir=root) as temporary:
                        staging = Path(temporary)
                        result = book_format.prepare(reader, staging, pandoc)
                        with self.lock:
                            current, = self.export_readers([reader.id])
                            if current != reader:
                                raise OSError("The accepted reader registration changed")
                            run = uuid.uuid4().hex
                            (staging / "result").rename(root / run)
                            record = {"status": result["status"], "run": run}
                            if result["blockers"]:
                                record["message"] = "校验发现需要复核的内容，原因见格式化报告。"
                            self.save_formatting(reader.id, record)
                            if previous_run and ID.fullmatch(previous_run) and previous_run != run:
                                if old := fixed_path(self.state_dir, "formatted/" + previous_run, directory=True):
                                    try:
                                        if identity := cleanup_tree(old):
                                            remove_cleanup_tree(old, identity)
                                    except (OSError, ValueError):
                                        pass
                except (APIError, OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
                    logging.warning("Preview formatting failed for %s (%s)", reader.id, type(exc).__name__)
                    message = ("本机格式化或结构校验未能运行完成，可以重试。" if isinstance(exc, subprocess.SubprocessError)
                               else "无法读取已验收书稿、执行格式化或写入副本。请检查本机文件后重试。")
                    failed_record = {"status": "failed", "message": message}
                    if previous_run:
                        failed_record["run"] = previous_run
                    self.save_formatting(reader.id, failed_record)
        finally:
            with self.lock:
                self.formatting_active = False

    def open_formatted(self, body: dict) -> dict:
        task_id, = selected_ids(body, "id")
        with self.lock:
            task, _, _ = self.result(task_id)
            record = self.data.get("formatting", {}).get(task_id, {})
            run = record.get("run", "")
            if task["status"] == "passed" and not task.get("superseded_by") and ID.fullmatch(run):
                if directory := fixed_path(self.state_dir, "formatted/" + run, directory=True):
                    open_local(directory)
                    return {"opened": True}
        raise APIError(404, "formatting_unavailable", "找不到此书的格式化结果。")

    def export_location(self, body: dict, *, prompt: bool = False) -> Path:
        export_id, = selected_ids(body, "id")
        receipt = self.exports.get(export_id)
        if receipt is None:
            raise APIError(404, "unknown_export", "找不到本次导出，请使用已显示的路径在 Finder 中打开。")
        root = Path(receipt["path"])
        group = body.get("group")
        target = None
        if root.resolve() == root and root.is_dir():
            if group is None and not prompt:
                target = root
            elif any(row["name"] == group for row in receipt["groups"]):
                relative = "提示词/" + group + ".txt" if prompt else "排版附件/" + group
                target = fixed_path(root, relative, directory=not prompt)
        if target is None:
            raise APIError(404, "export_unavailable", "找不到该导出文件夹或提示词。")
        return target

    def open_export(self, body: dict) -> dict:
        open_local(self.export_location(body))
        return {"opened": True}

    def export_prompt(self, body: dict) -> dict:
        path = self.export_location(body, prompt=True)
        return {"prompt": path.read_text(encoding="utf-8")}

    def restore_hidden(self, body: dict) -> dict:
        ids = selected_ids(body, "ids")
        target = set(ids)
        with self.lock:
            cleared = self.data.get("cleared_history", [])
            updated = [item for item in cleared if item not in target]
            if len(updated) != len(cleared):
                self.save(cleared_history=updated)
            return {**self.state(), "restored_count": len(cleared) - len(updated)}

    def save_storage_settings(self, body: dict) -> dict:
        value = body.get("auto_reclaim_sources")
        if set(body) != {"auto_reclaim_sources"} or not isinstance(value, bool):
            raise APIError(400, "invalid_storage_settings", "请提供有效的自动释放源副本设置。")
        with self.lock:
            self.save(auto_reclaim_sources=value)
            return {"auto_reclaim_sources": value, "storage": self.storage_summary()}

    def _reclaim_passed_batch_sources_locked(
        self, batch: dict, *, only_completed_batch: bool = False, ebooks_only: bool = False,
    ) -> tuple[int, int]:
        """Reclaim managed source copies for verified passed books in a stopped batch."""
        deletions = self.book_deletions()
        remaining = [file for file in batch["files"] if deletions.get(file["id"], False) is not None]
        if not remaining or batch["id"] in self.active_ebook_batches:
            return 0, 0
        candidates = [
            file for file in remaining
            if (not ebooks_only or not ebook_converter.is_pdf_file(file))
            and not self.is_reference_source(file)
            and not file.get("source_reclaimed_at")
            and file["id"] not in deletions
            and not self.page_repair_record(file["id"])
        ]
        if not candidates:
            return 0, 0
        snapshot, registered = self.batch_snapshot(batch)
        if not registered or snapshot["status"] in ACTIVE or snapshot.get("active") is not False:
            return 0, 0
        pdf_snapshot = snapshot.get("_pdf_snapshot", snapshot)
        pdf_reg = snapshot.get("_pdf_registered", registered)
        need_pdf_lock = any(ebook_converter.is_pdf_file(file) for file in candidates)
        if need_pdf_lock:
            root = self.root(batch)
            if not ID.fullmatch(batch["id"]) or Path(batch["output"]) != self.output_root / batch["id"]:
                return 0, 0
            if pdf_reg and _process_group_members(int(pdf_snapshot.get("process_group_id") or 0)):
                return 0, 0
        evidence = CollectionEvidence(self.root(batch), pdf_snapshot)
        ebook_records = self.read_ebook_state(batch) if self.ebook_files(batch) else {}
        if only_completed_batch:
            checked_scope = [f for f in remaining if (not ebooks_only or not ebook_converter.is_pdf_file(f))]
            for file in checked_scope:
                if file["id"] in deletions:
                    return 0, 0
                task_info, _, assets = self.task(file, pdf_snapshot, evidence, batch=batch, ebook_records=ebook_records)
                if task_info["status"] != "passed" or assets is None:
                    return 0, 0
        eligible: list[dict] = []
        for file in candidates:
            task_info, _, assets = self.task(file, pdf_snapshot, evidence, batch=batch, ebook_records=ebook_records)
            if task_info["status"] == "passed" and assets is not None:
                eligible.append(file)
        if not eligible:
            return 0, 0

        reclaimed_count = 0
        reclaimed_bytes = 0
        now_iso = datetime.now(timezone.utc).isoformat()
        reclaimed_ids: set[str] = set()

        def do_reclaim() -> None:
            nonlocal reclaimed_count, reclaimed_bytes
            for file in eligible:
                try:
                    source = self.source(file)
                    if not os.path.lexists(source):
                        reclaimed_ids.add(file["id"])
                        continue
                    size = tree_size(source)
                    self.discard_unregistered_source(file)
                    reclaimed_ids.add(file["id"])
                    reclaimed_count += 1
                    reclaimed_bytes += size
                except (APIError, KeyError, OSError, TypeError, ValueError):
                    logging.warning("Could not reclaim passed source copy for %s.", file.get("id"))

        if need_pdf_lock:
            try:
                with book_cleanup_lock(self.root(batch)):
                    do_reclaim()
            except (APIError, OSError, ValueError):
                return 0, 0
        else:
            do_reclaim()

        if reclaimed_ids:
            updated_batches = []
            for item in self.data["batches"]:
                if item["id"] == batch["id"]:
                    updated_files = [
                        {**f, "source_reclaimed_at": now_iso} if f["id"] in reclaimed_ids else f
                        for f in item["files"]
                    ]
                    updated_batches.append({**item, "files": updated_files})
                else:
                    updated_batches.append(item)
            self.save(batches=updated_batches)
        return reclaimed_count, reclaimed_bytes

    def auto_reclaim_completed_batches(self) -> tuple[int, int]:
        total_count = 0
        total_bytes = 0
        with self.lock:
            if not self.auto_reclaim_sources_enabled():
                return 0, 0
            for batch in list(self.data["batches"]):
                pdfs = self.pdf_files(batch)
                if pdfs:
                    # Only auto-reclaim PDF batches that have an actual manager registration on disk.
                    try:
                        if not self.registration(batch):
                            continue
                    except APIError:
                        continue
                count, freed = self._reclaim_passed_batch_sources_locked(batch, only_completed_batch=True)
                total_count += count
                total_bytes += freed
        return total_count, total_bytes

    def storage_summary(self) -> dict:
        with self.lock:
            deletions = self.book_deletions()
            source_copies_bytes = tree_size(self.sources)
            reclaimable_source_bytes = 0
            reclaimable_source_count = 0
            reference_count = 0
            copy_active_count = 0
            copy_reclaimed_count = 0
            empty_batches_count = 0
            empty_batches_bytes = 0
            outputs_bytes = 0
            reader_bytes = 0
            evidence_bytes = 0

            for file in self.data["pending"]:
                if self.is_reference_source(file):
                    reference_count += 1
                else:
                    copy_active_count += 1

            for batch in self.data["batches"]:
                remaining = [file for file in batch["files"] if deletions.get(file["id"], False) is not None]
                output_dir = Path(batch["output"])
                if not remaining:
                    empty_batches_count += 1
                    if output_dir.exists():
                        empty_batches_bytes += tree_size(output_dir)
                    if src_list := fixed_path(self.state_dir, f"sources-{batch['id']}.txt"):
                        empty_batches_bytes += tree_size(src_list)
                    if eb_state := fixed_path(self.ebook_batches_dir, f"{batch['id']}.json"):
                        empty_batches_bytes += tree_size(eb_state)
                    continue
                if output_dir.exists():
                    outputs_bytes += tree_size(output_dir)
                snapshot, registered = self.batch_snapshot(batch)
                pdf_snapshot = snapshot.get("_pdf_snapshot", snapshot)
                evidence = CollectionEvidence(self.root(batch), pdf_snapshot)
                ebook_records = self.read_ebook_state(batch) if self.ebook_files(batch) else {}
                batch_stopped = bool(registered) and snapshot["status"] not in ACTIVE and snapshot.get("active") is False
                for file in remaining:
                    if file["id"] in deletions:
                        continue
                    task_info, package, assets = self.task(
                        file, pdf_snapshot, evidence, batch=batch, ebook_records=ebook_records,
                    )
                    if package is not None:
                        reader_bytes += tree_size(package / "reader")
                        evidence_bytes += tree_size(package / "evidence")
                    if self.is_reference_source(file):
                        reference_count += 1
                    elif file.get("source_reclaimed_at"):
                        copy_reclaimed_count += 1
                    else:
                        if batch_stopped and task_info["status"] == "passed" and assets is not None:
                            reclaimable_source_count += 1
                            reclaimable_source_bytes += tree_size(self.source(file))
                        else:
                            copy_active_count += 1

            formatted_dir = self.state_dir / "formatted"
            formatted_bytes = tree_size(formatted_dir) if formatted_dir.is_dir() else 0
            drafts_bytes = 0
            if self.sources.is_dir():
                for path in self.sources.iterdir():
                    if UPLOAD_DRAFT.fullmatch(path.name):
                        drafts_bytes += tree_size(path)
            return {
                "auto_reclaim_sources": self.auto_reclaim_sources_enabled(),
                "source_mode_counts": {
                    "reference": reference_count,
                    "copy_active": copy_active_count,
                    "copy_reclaimable": reclaimable_source_count,
                    "copy_reclaimed": copy_reclaimed_count,
                },
                "source_copies_bytes": source_copies_bytes,
                "reclaimable_source_bytes": reclaimable_source_bytes,
                "reclaimable_source_count": reclaimable_source_count,
                "empty_batches_count": empty_batches_count,
                "empty_batches_bytes": empty_batches_bytes,
                "outputs_bytes": outputs_bytes,
                "reader_bytes": reader_bytes,
                "evidence_bytes": evidence_bytes,
                "formatted_bytes": formatted_bytes,
                "drafts_bytes": drafts_bytes,
                "history_count": len(self.data.get("conversion_history", [])),
                "total_reclaimable_bytes": reclaimable_source_bytes + empty_batches_bytes + drafts_bytes,
            }

    def reclaim_cache(self, body: dict) -> dict:
        reclaim_passed = bool(body.get("reclaim_passed_sources", True))
        reclaim_empty = bool(body.get("reclaim_empty_batches", True))
        reclaimed_sources = 0
        reclaimed_empty_batches = 0
        reclaimed_bytes = 0
        with self.lock:
            if reclaim_passed:
                for batch in list(self.data["batches"]):
                    count, freed = self._reclaim_passed_batch_sources_locked(batch, only_completed_batch=False)
                    reclaimed_sources += count
                    reclaimed_bytes += freed
            if reclaim_empty:
                deletions = self.book_deletions()
                kept_batches = []
                removed_file_ids: set[str] = set()
                for batch in self.data["batches"]:
                    if all(deletions.get(item["id"], False) is None for item in batch["files"]):
                        reclaimed_bytes += self._reclaim_empty_batch_locked(batch)
                        reclaimed_empty_batches += 1
                        removed_file_ids.update(item["id"] for item in batch["files"])
                    else:
                        kept_batches.append(batch)
                if removed_file_ids:
                    new_deletions = {k: v for k, v in deletions.items() if k not in removed_file_ids}
                    new_cleared = [item for item in self.data.get("cleared_history", []) if item not in removed_file_ids]
                    new_formatting = {k: v for k, v in self.data.get("formatting", {}).items() if k not in removed_file_ids}
                    updates: dict = {"batches": kept_batches, "book_deletions": new_deletions}
                    if "cleared_history" in self.data:
                        updates["cleared_history"] = new_cleared
                    if "formatting" in self.data:
                        updates["formatting"] = new_formatting
                    self.save(**updates)
            self.reclaim_sources()
            return {
                **self.state(),
                "reclaimed_bytes": reclaimed_bytes,
                "reclaimed_sources": reclaimed_sources,
                "reclaimed_empty_batches": reclaimed_empty_batches,
                "storage": self.storage_summary(),
            }


class Server(ThreadingHTTPServer):
    def __init__(self, port: int, app: Preview, *, janitor_interval: float = 30.0):
        super().__init__(("127.0.0.1", port), Handler)
        self.app = app
        self._janitor_stop = threading.Event()
        self._dispatch_thread = threading.Thread(target=self._dispatch_loop, daemon=True)
        self._dispatch_thread.start()
        self._janitor_thread: threading.Thread | None = None
        if janitor_interval > 0:
            self._janitor_thread = threading.Thread(
                target=self._janitor_loop, args=(janitor_interval,), daemon=True,
            )
            self._janitor_thread.start()

    def _dispatch_loop(self) -> None:
        while not self._janitor_stop.wait(1.0):
            try:
                self.app.dispatch_next_batch()
            except Exception:
                logging.exception("Could not dispatch the next preview batch.")

    def _janitor_loop(self, interval: float) -> None:
        while not self._janitor_stop.wait(interval):
            try:
                self.app.auto_reclaim_completed_batches()
            except Exception:
                logging.debug("Background source-cache janitor skipped an iteration.")

    def server_close(self) -> None:
        self._janitor_stop.set()
        self._dispatch_thread.join()
        if self._janitor_thread is not None and self._janitor_thread.is_alive():
            self._janitor_thread.join(timeout=1.0)
        super().server_close()


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(20)

    def local_request(self, path: str, post: bool) -> None:
        host = self.headers.get("Host")
        hosts = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
        site = self.headers.get("Sec-Fetch-Site")
        origin = self.headers.get("Origin")
        site_allowed = site in (None, "same-origin") or (not post and site == "none")
        if not post and site in ("cross-site", "same-site"):
            # A link from another page can open the workbench as a top-level document.
            site_allowed = (
                path in ("/", "/index.html", "/preview/index.html")
                and self.headers.get("Sec-Fetch-Mode") == "navigate"
                and self.headers.get("Sec-Fetch-Dest") == "document"
            )
        if (host not in hosts or len(self.headers.get_all("Host", [])) != 1
                or origin not in (None, f"http://{host}") or len(self.headers.get_all("Origin", [])) > 1
                or not site_allowed):
            raise APIError(403, "local_only", "请从本机应用页面访问。")

    def body_length(self, mime: str | set[str], maximum: int) -> int:
        allowed = {mime} if isinstance(mime, str) else set(mime)
        if (self.headers.get_content_type() not in allowed or "Transfer-Encoding" in self.headers
                or self.headers.get("Content-Encoding", "identity").lower() != "identity"):
            expected = " 或 ".join(sorted(allowed))
            raise APIError(415, "invalid_content_type", f"此操作需要 {expected} 请求。")
        lengths = self.headers.get_all("Content-Length", [])
        if len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,19}", lengths[0]) or int(lengths[0]) == 0:
            raise APIError(400, "invalid_length", "请求缺少有效的文件或数据长度。")
        if int(lengths[0]) > maximum:
            raise APIError(413, "too_large", "请求超过大小上限。")
        return int(lengths[0])

    def json_body(self) -> dict:
        size = self.body_length("application/json", MAX_JSON)
        raw = self.rfile.read(size)
        if len(raw) == size:
            try:
                value = json.loads(raw)
                if isinstance(value, dict):
                    return value
            except (ValueError, RecursionError):
                pass
        raise APIError(400, "invalid_json", "无法读取操作请求。")

    def headers_for(self, status: int, size: int, mime: str, download: str | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        if mime == "image/svg+xml":
            self.send_header("Content-Security-Policy", "sandbox; default-src 'none'")
        if download is not None:
            self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(download, safe=""))
        self.end_headers()

    def json_response(self, status: int, body: dict) -> None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.headers_for(status, len(data), "application/json; charset=utf-8")
        self.wfile.write(data)

    def send_file(self, path: Path, mime: str) -> None:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode):
                raise APIError(404, "not_found", "找不到此文件。")
            self.headers_for(200, info.st_size, mime)
            shutil.copyfileobj(stream, self.wfile, BLOCK)

    def task_file(self, raw: str) -> None:
        task_id, _, action = raw.removeprefix(API + "task/").partition("/")
        if not ID.fullmatch(task_id):
            raise APIError(404, "unknown_task", "找不到此转换项目。")
        task, package, assets = self.server.app.result(task_id)
        if action == "page-repair-report":
            report = self.server.app.repair_report_file(task_id)
            if report is not None:
                self.send_file(report, "application/json; charset=utf-8")
                return
        if action.startswith("page-repair-report/") and ID.fullmatch(historical_id := action.split("/", 1)[1]):
            report = self.server.app.repair_report_file(task_id, historical_id=historical_id)
            if report is not None:
                self.send_file(report, "application/json; charset=utf-8")
                return
        if package is None:
            raise APIError(404, "result_unavailable", "此项目暂时没有可用的结果文件。")
        report = fixed_path(package, REPORT) if task["report"] else None
        if action.startswith("revision/") and assets is not None:
            digest, _, resource = action.removeprefix("revision/").partition("/")
            revision, files = reader_revision(self.server.app.state_dir, task, package)
            key = unquote(resource, errors="replace")
            if not revision or revision.get("sha256") != digest or key not in files:
                raise APIError(404, "revision_unavailable", "修订稿暂不可用，请打开通过版。")
            data = files[key]
            mime = "text/plain; charset=utf-8"
            download = None
            if key == "zip":
                mime = "application/zip"
                download = Path(task["name"]).stem + "-修订稿.zip"
            elif key.startswith("asset/"):
                mime = IMAGE_TYPES[Path(key).suffix.lower()]
            self.headers_for(200, len(data), mime, download)
            self.wfile.write(data)
            return
        if action == "report" and task.get("page_repair", {}).get("status") == "passed":
            report = self.server.app.repair_report_file(task_id, original=True)
        if action == "report" and report is not None:
            self.send_file(report, "application/json; charset=utf-8")
            return
        if assets is not None and (index := fixed_path(package, INDEX)):
            if action == "markdown":
                self.send_file(index, "text/plain; charset=utf-8")
                return
            if action.startswith("asset/"):
                key = unquote(action.removeprefix("asset/"), errors="replace")
                if key in assets:
                    path = assets[key]
                    self.send_file(path, IMAGE_TYPES[path.suffix.lower()])
                    return
            if action == "zip" and report is not None:
                with tempfile.TemporaryFile(dir=self.server.app.state_dir) as stream:
                    with ZipFile(stream, "w", compression=ZIP_DEFLATED) as archive:
                        archive.write(index, "index.md")
                        for name, path in assets.items():
                            archive.write(path, name)
                        archive.write(report, REPORT)
                    size = stream.tell()
                    stream.seek(0)
                    self.headers_for(200, size, "application/zip", Path(task["name"]).stem + ".zip")
                    shutil.copyfileobj(stream, self.wfile, BLOCK)
                return
        raise APIError(404, "result_unavailable", "此项目暂时没有可用的结果文件。")

    def get(self, path: str) -> None:
        if path == API + "state":
            self.json_response(200, self.server.app.state())
        elif path == API + "vision-settings":
            self.json_response(200, self.server.app.get_vision())
        elif path == API + "storage":
            self.json_response(200, self.server.app.storage_summary())
        elif path.startswith(API + "task/"):
            try:
                self.task_file(path)
            except FileNotFoundError:
                raise APIError(404, "result_unavailable", "此项目暂时没有可用的结果文件。") from None
        else:
            if path == "/":
                path = "/index.html"
            name = path.removeprefix("/preview").removeprefix("/") if path.startswith("/preview/") else path.removeprefix("/")
            if name in STATIC and (target := fixed_path(HERE, name)):
                mime = "text/javascript" if target.suffix == ".js" else "text/html"
                self.send_file(target, mime + "; charset=utf-8")
            else:
                raise APIError(404, "not_found", "找不到此页面或文件。")

    def post(self, path: str) -> dict:
        app = self.server.app
        action = path.removeprefix(API)
        if action == "import":
            size = self.body_length(UPLOAD_MIMES, MAX_PDF)
            header = self.headers.get("X-File-Name") or self.headers.get("X-PDF-Name") or ""
            force = (self.headers.get("X-Force-Import") or "").strip().lower() in {"1", "true", "yes"}
            return app.import_file(ebook_name(header), self.rfile, size, force=force, detailed=True)
        handlers = {"start": app.start, "remove": app.remove, "open": app.open_result,
                    "import/preflight": app.preflight_import,
                    "import-paths": app.import_paths,
                    "pick-sources": app.pick_sources,
                    "export": app.export_books, "export/open": app.open_export, "export/prompt": app.export_prompt,
                    "format": app.start_formatting, "format/open": app.open_formatted,
                    "export/pick": lambda _: {"directory": native_pick("output")},
                    "clear-completed": app.clear_completed,
                    "restore-hidden": app.restore_hidden,
                    "cleanup-estimate": app.cleanup_estimate,
                    "delete-book": app.delete_book, "delete-books": app.delete_books, "retry-book": app.retry_book,
                    "link-epub-repair": app.link_epub_repair,
                    "recover-books": app.recover_books, "cancel-recovery": app.cancel_recovery,
                    "page-repair": app.start_page_repair, "cancel-page-repair": app.cancel_page_repair,
                    "reclaim-cache": app.reclaim_cache,
                    "storage-settings": app.save_storage_settings,
                    "vision-settings": app.save_vision, "vision-settings/test": app.test_vision}
        if action in handlers:
            return handlers[action](self.json_body())
        if action in {"cancel", "resume"}:
            return app.control(action, self.json_body())
        raise APIError(404, "not_found", "找不到此应用操作。")

    def dispatch(self, *, post: bool) -> None:
        try:
            path = urlsplit(self.path).path
            self.local_request(path, post)
            if post:
                self.json_response(200, self.post(path))
            else:
                self.get(path)
        except APIError as exc:
            self.json_response(exc.status, exc.payload)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True
        except (OSError, ValueError, RuntimeError) as exc:
            self.log_error("Preview request failed (%s)", type(exc).__name__)
            self.json_response(500, {"error": {"code": "local_error", "message": "无法读取本机文件或状态，请重试。"}})

    def do_GET(self):
        self.dispatch(post=False)

    def do_POST(self):
        self.dispatch(post=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8768)
    parser.add_argument("--state-dir", type=Path, default=DEFAULT_STATE)
    parser.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--mineru-kit")
    parser.add_argument("--reclaim-cache", action="store_true",
                        help="Reclaim passed source copies and empty batch residues, then exit.")
    args = parser.parse_args()
    state = args.state_dir.expanduser().resolve()
    if len(str(state).splitlines()) != 1:
        parser.error("--state-dir must fit on one PDF source-list line")
    try:
        state.mkdir(mode=0o700, parents=True, exist_ok=True)
        with (state / "service.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                parser.exit(1, "同一个状态目录已有一个预览服务在运行。\n")
            app = Preview(state, args.output_root.expanduser(), args.mineru_kit)
            app.reclaim_startup_drafts()
            if args.reclaim_cache:
                result = app.reclaim_cache({})
                summary = {
                    "reclaimed_bytes": result["reclaimed_bytes"],
                    "reclaimed_sources": result["reclaimed_sources"],
                    "reclaimed_empty_batches": result["reclaimed_empty_batches"],
                    "storage": result["storage"],
                }
                print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
                return
            with Server(args.port, app) as server:
                print(f"http://127.0.0.1:{server.server_port}/preview/index.html", flush=True)
                server.serve_forever()
    except KeyboardInterrupt:
        pass
    except (OSError, ValueError, OverflowError) as exc:
        parser.exit(1, f"无法启动本地预览服务（{exc}）。\n")


if __name__ == "__main__":
    main()
