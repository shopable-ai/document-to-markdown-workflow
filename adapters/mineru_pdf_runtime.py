"""Resolve the pinned local MinerU for managed ebook conversions."""

from pathlib import Path
import json
import os
import re
import shutil
import subprocess


VERSION = "4.3.0"
KIT_ENV = "WORKFLOW_MINERU_KIT"
MAX_BOOK_JOBS = 4
WINDOW_SIZE_ENV = "MINERU_PROCESSING_WINDOW_SIZE"
DEFAULT_PROCESSING_WINDOW_SIZE = 16


def conversion_stage_prefix(attempt: str | None) -> str:
    if attempt is None:
        return ".mineru-conversion-"
    if not re.fullmatch(r"[0-9a-f]{32}", attempt):
        raise ValueError("invalid MinerU conversion attempt")
    return f".mineru-conversion-{attempt}-"


def resolve_mineru_kit(explicit: str | None = None) -> str:
    configured = explicit or os.environ.get(KIT_ENV)
    executable = shutil.which(configured or "mineru-kit")
    if executable is None and not configured:
        workspace = Path(__file__).resolve().parents[3]
        candidates = sorted(
            str(path) for path in (workspace / "env").glob(f"mineru-{VERSION}.*/venv/bin/mineru-kit")
            if shutil.which(str(path))
        )
        if len(candidates) == 1:
            executable = candidates[0]
    if executable is None:
        raise ValueError(f"cannot locate local MinerU {VERSION}; set {KIT_ENV} or pass --mineru-kit")
    kit = Path(executable).absolute()
    try:
        version = subprocess.run(
            [str(kit.with_name("mineru")), "version", "--json"],
            capture_output=True, text=True, check=True, timeout=30,
        )
        installed = json.loads(version.stdout)["mineru_version"]
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        raise ValueError(f"cannot verify the MinerU version for {kit}: {exc}") from exc
    if installed != VERSION:
        raise ValueError(f"{kit} has MinerU {installed}; this route requires {VERSION}")
    for program in ("pandoc", "pdfinfo", "pdftotext", "pdftoppm"):
        if shutil.which(program) is None:
            raise ValueError(f"{program} is required for managed MinerU conversion")
    return str(kit)
