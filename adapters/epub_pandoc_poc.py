from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any


ADAPTER_ID = "epub-pandoc-poc"
ADAPTER_VERSION = "0.1.0-poc"


class ConversionError(RuntimeError):
    pass


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _inside(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def _pandoc_version(executable: str) -> str:
    result = subprocess.run(
        [executable, "--version"],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if result.returncode != 0:
        raise ConversionError("unable to read Pandoc version: " + result.stderr.strip())
    return (result.stdout.splitlines() or ["unknown"])[0].strip()


def convert_epub_with_pandoc(
    source_path: str | Path,
    staging_root: str | Path,
    *,
    pandoc_executable: str | None = None,
    timeout_seconds: int = 180,
) -> dict[str, Any]:
    """Isolated EPUB conversion POC using the existing external Pandoc CLI.

    This is a conversion experiment, not the production ebook-md task runner:
    source mapping, archive limits, DRM detection, and independent validation
    remain explicit follow-up work.
    """
    source = Path(source_path).expanduser().resolve(strict=True)
    staging = Path(staging_root).expanduser().resolve()

    if not source.is_file():
        raise ConversionError("source is not a regular file")
    if source.suffix.lower() != ".epub":
        raise ConversionError("source extension must be .epub")
    if staging == source or _inside(source, staging):
        raise ConversionError("staging root must not contain or overwrite the source")
    if staging.exists() and any(staging.iterdir()):
        raise ConversionError("staging root must be new or empty")

    executable = pandoc_executable or shutil.which("pandoc")
    if not executable:
        raise ConversionError("Pandoc is not installed or not on PATH")

    staging.mkdir(parents=True, exist_ok=True)
    output = staging / "index.md"
    assets = staging / "assets"
    source_hash = sha256_file(source)
    version = _pandoc_version(executable)

    command = [
        executable,
        "--sandbox",
        "--from=epub",
        "--to=gfm",
        "--wrap=none",
        "--extract-media=assets",
        str(source),
        "--output",
        str(output),
    ]
    result = subprocess.run(
        command,
        cwd=staging,
        capture_output=True,
        text=True,
        timeout=timeout_seconds,
        check=False,
    )
    if result.returncode != 0:
        raise ConversionError(
            "Pandoc EPUB conversion failed (exit "
            + str(result.returncode)
            + "): "
            + result.stderr[-4000:]
        )
    if not output.is_file() or output.stat().st_size == 0:
        raise ConversionError("Pandoc returned success but produced no Markdown")

    asset_inventory = []
    if assets.exists():
        for asset in sorted(path for path in assets.rglob("*") if path.is_file()):
            asset_inventory.append(
                {
                    "path": asset.relative_to(staging).as_posix(),
                    "sizeBytes": asset.stat().st_size,
                    "sha256": sha256_file(asset),
                }
            )

    result_hash = sha256_file(output)
    report = {
        "status": "converted-needs-validation",
        "productId": "ebook-md-repair",
        "adapterId": ADAPTER_ID,
        "adapterVersion": ADAPTER_VERSION,
        "tool": "Pandoc",
        "toolVersion": version,
        "sourceFormat": "epub",
        "sourceHash": source_hash,
        "resultHash": result_hash,
        "output": output.relative_to(staging).as_posix(),
        "assetCount": len(asset_inventory),
        "assetInventory": asset_inventory,
        "sourceMapStatus": "not-provided-by-this-poc",
        "reviewItems": [
            {
                "category": "source-map",
                "reason": "Pandoc POC does not yet map Markdown spans back to EPUB spine/XHTML locations.",
            },
            {
                "category": "independent-validation",
                "reason": "A separate content/image/table/code/formula validator must run before succeeded.",
            },
        ],
        "stderr": result.stderr.strip(),
    }
    (staging / "conversion-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return {
        "status": report["status"],
        "markdown_path": output,
        "assets_path": assets if assets.exists() else None,
        "conversion_report": report,
        "source_map": None,
    }
