"""Resolve the pinned local MinerU for managed ebook conversions."""

import json
import os
import re
import runpy
import shutil
import subprocess
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

VERSION = "4.3.0"
KIT_ENV = "WORKFLOW_MINERU_KIT"
MAX_BOOK_JOBS = 4
WINDOW_SIZE_ENV = "MINERU_PROCESSING_WINDOW_SIZE"
DEFAULT_PROCESSING_WINDOW_SIZE = 16
PDF_METADATA_INPUT_LIMIT = 512 * 1024 * 1024


def local_parse_command(kit: str, source: Path) -> list[str]:
    executable = Path(kit).absolute()
    if source.stat().st_size > PDF_METADATA_INPUT_LIMIT:
        # Only wrap a Python entry point owned by this kit's environment.
        try:
            with executable.open("rb") as stream:
                shebang = stream.readline(4096)
        except OSError:
            return [str(executable)]
        if shebang.startswith(b"#!"):
            python = Path(os.fsdecode(shebang[2:].strip()))
            if (
                python.parent == executable.parent
                and re.fullmatch(r"python(?:\d+(?:\.\d+)?)?", python.name)
                and shutil.which(python)
            ):
                return [str(python), str(Path(__file__).resolve()), str(executable)]
    return [str(executable)]


def _run_large_pdf_cli() -> None:
    sys.argv.pop(0)
    try:
        installed = version("mineru")
    except PackageNotFoundError:
        installed = None
    if installed != VERSION:
        os.execv(sys.argv[0], sys.argv)

    sys.path[0] = str(Path(sys.argv[0]).resolve().parent)
    # In the pinned CLI, _prepare_input reads properties before selecting PDF pages.
    # Keep this fallback inside the converter process and preserve the original bytes.
    from docvortex.document.pdf import PDFDocument
    from docvortex.document.pdf.metadata import read_pdf_properties
    from loguru import logger
    from mineru.errors import InvalidRequestError
    from mineru.parser import mineru_parser

    read_source_properties = mineru_parser.read_source_properties

    def read_large_pdf_properties(data, suffix, source_context=None):
        try:
            return read_source_properties(data, suffix, source_context)
        except InvalidRequestError as error:
            if (suffix != "pdf" or error.code != "resource_limit"
                    or error.message != "Metadata input exceeds 512 MiB"
                    or len(data) <= PDF_METADATA_INPUT_LIMIT):
                raise
        logger.info("Reading large PDF metadata directly with PDFium")
        with PDFDocument(data) as document:
            properties, messages = read_pdf_properties(document)
        for message in messages:
            logger.warning("metadata_diagnostic: {}", message)
        return properties

    mineru_parser.read_source_properties = read_large_pdf_properties
    runpy.run_path(sys.argv[0], run_name="__main__")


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


if __name__ == "__main__":
    _run_large_pdf_cli()
