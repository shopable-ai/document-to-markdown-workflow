#!/usr/bin/env python3
"""Convert one local PDF with MinerU and publish only referenced reading assets."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from zipfile import BadZipFile

from mineru_pdf_runtime import (
    DEFAULT_PROCESSING_WINDOW_SIZE,
    WINDOW_SIZE_ENV,
    conversion_stage_prefix,
    local_parse_command,
)
from publish_mineru_reader import publish


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def convert(args: argparse.Namespace) -> dict:
    source = args.source.resolve(strict=True)
    if not source.is_file() or source.suffix.lower() != ".pdf":
        raise ValueError("--source must be one local PDF file")
    output = args.run_root.absolute()
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"run root already exists: {output}")
    mineru = shutil.which(args.mineru_kit)
    if mineru is None:
        raise FileNotFoundError(f"MinerU CLI is not executable: {args.mineru_kit}")
    if shutil.which("pandoc") is None:
        raise FileNotFoundError("Pandoc is required to resolve the Markdown asset references")

    source_hash = sha256(source)
    prefix = conversion_stage_prefix(getattr(args, "managed_attempt", None))
    with tempfile.TemporaryDirectory(prefix=prefix, dir=output.parent) as temporary:
        stage = Path(temporary)
        work = stage / "parse"
        evidence = stage / "evidence"
        work.mkdir()
        evidence.mkdir()
        archive = work / "raw.zip"
        command = [
            *local_parse_command(mineru, source), "parse", str(source), "--pages", args.pages,
            "--tier", args.tier, "--ocr-mode", args.ocr_mode, "--format", "zip", "--output", str(archive),
            "--verbose",
        ]
        log = evidence / "converter.log"
        started = time.monotonic()
        env = {**os.environ, "MINERU_TELEMETRY_DISABLED": "1", "HF_DEACTIVATE_ASYNC_LOAD": "1"}
        env.setdefault("HF_HUB_OFFLINE", "1")
        env.setdefault(WINDOW_SIZE_ENV, str(DEFAULT_PROCESSING_WINDOW_SIZE))
        with log.open("xb") as stream:
            parsed = subprocess.run(
                command, cwd=work, env=env,
                stdout=stream, stderr=subprocess.STDOUT, check=False,
                timeout=getattr(args, "timeout_seconds", None),
            )
        elapsed = round(time.monotonic() - started, 3)
        if parsed.returncode:
            with log.open("rb") as stream:
                stream.seek(max(0, log.stat().st_size - 4096))
                detail = stream.read().decode(errors="replace").strip()
            raise ValueError(f"MinerU exited with code {parsed.returncode}\n{detail}")
        if not archive.is_file() or archive.is_symlink():
            raise ValueError("MinerU did not produce the expected local ZIP")
        if sha256(source) != source_hash:
            raise ValueError("PDF changed during conversion")

        reader = stage / "reader"
        name = args.name or f"{source.stem}.md"
        report = publish(argparse.Namespace(
            archive=archive, reader_dir=reader, name=name, markdown=None, reviewed_image=[],
        ))
        archive_hash = sha256(archive)
        archive.rename(evidence / archive.name)
        report.update(
            archive=str(output / "evidence" / archive.name), archive_sha256=archive_hash,
            markdown=str(output / "reader" / name), source_pdf=str(source), source_pdf_sha256=source_hash,
            pages=args.pages, tier=args.tier, ocr_mode=args.ocr_mode, mineru_cli=str(Path(mineru).absolute()),
            converter_exit_code=parsed.returncode, converter_seconds=elapsed,
            converter_log=str(output / "evidence" / log.name),
        )
        (evidence / "publication.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        # Claim the fresh destination so a concurrent run cannot replace it.
        # Move the completed reader last, after its original ZIP and receipt.
        output.mkdir()
        try:
            evidence.rename(output / evidence.name)
            reader.rename(output / reader.name)
        except BaseException:
            for staged in (reader, evidence):
                published = output / staged.name
                if not staged.exists() and published.exists():
                    published.rename(staged)
            output.rmdir()
            raise
    return report


def terminate(signum: int, _frame: object) -> None:
    raise SystemExit(128 + signum)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True, help="one local PDF")
    parser.add_argument("--run-root", type=Path, required=True, help="new run directory under an existing parent")
    parser.add_argument("--mineru-kit", default="mineru-kit", help="installed MinerU 4.x CLI name or path")
    parser.add_argument("--pages", default="all", help="page selection in the installed MinerU CLI syntax")
    parser.add_argument("--tier", default="flash")
    parser.add_argument("--ocr-mode", default="auto", choices=("auto", "txt", "ocr"))
    parser.add_argument("--name", help="published Markdown filename, defaults to the PDF name")
    parser.add_argument("--timeout-seconds", type=int, help="limit the local MinerU subprocess")
    parser.add_argument("--managed-attempt", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.timeout_seconds is not None and args.timeout_seconds < 1:
        parser.error("--timeout-seconds must be positive")
    if args.timeout_seconds is not None:
        signal.signal(signal.SIGTERM, terminate)
    try:
        report = convert(args)
    except (BadZipFile, OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"MinerU conversion failed: {error}", file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
