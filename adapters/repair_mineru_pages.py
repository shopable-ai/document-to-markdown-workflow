"""Build a separate, independently validated MinerU page-repair candidate."""

from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path
from zipfile import ZipFile

from .mineru_front_matter import FrontMatterRecovery, front_matter_recovery
from .mineru_press_blank import press_blank_proof
from .validate_mineru_pdf import (
    PAGE_REPAIR_EVIDENCE,
    PAGE_REPAIR_VERSION,
    PAGE_REPAIR_VERSIONS,
    WILEY_WATERMARK_PROOF,
    _digest,
    _json_object,
    _require_kind,
    compose_repaired_reader,
    repair_summary,
    valid_repair_pages,
    validate_package,
    wiley_watermark_proof,
)


def _write_json_atomic(path: Path, record: dict) -> None:
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(record, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def _copy_candidate(base: Path, candidate: Path, original: bytes, restored: list[FrontMatterRecovery]) -> None:
    evidence = candidate / "evidence"
    archive = evidence / "raw.zip"
    reader = candidate / "reader"
    receipt = _json_object((base / "evidence/publication.json").read_bytes())
    # Rebuild the private reader from the base when a retry follows an interruption.
    with tempfile.TemporaryDirectory(prefix=".page-repair-copy-", dir=candidate) as directory:
        stage = Path(directory)
        fresh = stage / reader.name
        shutil.copyfile(base / "evidence/raw.zip", stage / archive.name)
        shutil.copytree(base / "reader", fresh, symlinks=True)
        if restored:
            images = sorted(item.asset for item in restored)
            for item in restored:
                asset = fresh / item.asset
                if not asset.is_relative_to(fresh) or asset.resolve() != asset:
                    raise ValueError("unsafe restored page asset path")
                asset.parent.mkdir(exist_ok=True)
                with asset.open("xb") as stream:
                    stream.write(item.png)
            (fresh / "index.md").write_bytes(compose_repaired_reader(original, restored))
            receipt.update(page_repair_assets=images, images=[*receipt["images"], *images],
                           image_count=receipt["image_count"] + len(images))
        (stage / archive.name).replace(archive)
        if os.path.lexists(reader):
            _require_kind(reader, stat.S_ISDIR, "previous candidate reader")
            reader.rename(stage / "previous-reader")
        fresh.rename(reader)
    receipt.update(archive=str(archive), markdown=str(reader / "index.md"))
    _write_json_atomic(evidence / "publication.json", receipt)


def _probe_disposition(source: Path, page: int) -> dict | None:
    for probe in (wiley_watermark_proof, press_blank_proof):
        try:
            if proof := probe(source, page):
                return proof
        except (OSError, ValueError, subprocess.SubprocessError):
            continue
    return None


def run_page_repair(
    *, source: Path, base: Path, candidate: Path, pages: list[int], source_sha256: str,
    repair_id: str, task_id: str, run_id: str, cancelled: Callable[[], bool],
    progress: Callable[[str, list[int], list[int]], None],
) -> dict | None:
    """Checkpoint each target and report progress as (status, checked pages, resolved pages)."""
    if not valid_repair_pages(pages):
        raise ValueError("repair requires a sorted, unique list of physical pages")
    if (not re.fullmatch(r"[0-9a-f]{64}", source_sha256)
            or any(not isinstance(value, str) or not value.strip() for value in (repair_id, task_id, run_id))):
        raise ValueError("repair requires a source fingerprint and attempt identity")
    if cancelled():
        return None
    registered = {"id": repair_id, "task_id": task_id, "run_id": run_id, "target_pages": list(pages),
                  "source_sha256": source_sha256}
    root = candidate.resolve()
    base_path = base.resolve()
    if (candidate.is_symlink() or root.is_relative_to(base_path) or base_path.is_relative_to(root)
            or source.resolve().is_relative_to(root)
            or (root.exists() and any(parent.exists() and root.samefile(parent)
                                     for parent in (base_path, *base_path.parents)))):
        raise ValueError("repair candidate must have a separate output directory")
    # A case-insensitive filesystem can resolve two spellings to the same
    # directory even when Path's lexical ancestor checks disagree.
    if base_path.exists() and any(parent.exists() and base_path.samefile(parent) for parent in root.parents):
        raise ValueError("repair candidate is inside the base package")
    root.mkdir(parents=True, mode=0o700, exist_ok=True)
    fd = os.open(root / ".page-repair.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd, "r+b") as lock:
        if not stat.S_ISREG(os.fstat(lock.fileno()).st_mode):
            raise ValueError("unsafe page repair lock")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if cancelled():
            return None
        return _repair_locked(source, base, root, registered, cancelled, progress)


def _repair_locked(
    source: Path, base: Path, candidate: Path, registered: dict, cancelled: Callable[[], bool],
    progress: Callable[[str, list[int], list[int]], None],
) -> dict | None:
    evidence, reports = candidate / "evidence", candidate / "reports"
    for directory in (evidence, reports):
        directory.mkdir(exist_ok=True)
        _require_kind(directory, stat.S_ISDIR, "page repair directory")
    checkpoint = evidence / PAGE_REPAIR_EVIDENCE
    manifest = None
    if os.path.lexists(checkpoint):
        _require_kind(checkpoint, stat.S_ISREG, "page repair checkpoint")
        manifest = _json_object(checkpoint.read_bytes())
        old_binding = manifest.get("binding")
        if not isinstance(old_binding, dict) or any(old_binding.get(k) != v for k, v in registered.items()):
            raise ValueError("page repair output belongs to another attempt")

    report_path = reports / "validation-result.json"
    report_path.unlink(missing_ok=True)
    progress("running", [], [])
    if cancelled():
        return None
    baseline = validate_package(base, source, "all")
    if cancelled():
        return None
    pages = registered["target_pages"]
    findings = baseline["failures"]
    if (baseline["status"] != "needs-review" or baseline["source_sha256"] != registered["source_sha256"]
            or any(finding["code"] != "suspicious-empty-page" for finding in findings)
            or set(pages) != {finding.get("page") for finding in findings}
            or baseline["reader_markdown"] != str(base.resolve() / "reader/index.md")):
        report = {**baseline, "status": "failed", "reader_markdown": None, "index_sha256": None,
                  "page_repair": repair_summary(registered, []), "failures": [*findings, {
                      "code": "page_repair_base",
                      "message": "The registered full-book source and base package must verify, and the target list "
                                 "must match all suspicious empty-page findings exactly.",
                  }]}
        _write_json_atomic(report_path, report)
        return report

    binding = {**registered, "archive_sha256": baseline["archive_sha256"],
               "index_sha256": _digest(Path(baseline["reader_markdown"]))}
    if manifest is not None and manifest["binding"] != binding:
        raise ValueError("page repair checkpoint does not match the current base archive and reader")
    previous = manifest.get("page_proofs") if manifest and manifest.get("version") in PAGE_REPAIR_VERSIONS else None
    proofs = {}
    manifest = {"version": PAGE_REPAIR_VERSION, "binding": binding, "page_proofs": proofs}
    if isinstance(previous, dict):
        proofs.update((str(page), WILEY_WATERMARK_PROOF.copy()) for page in pages
                      if previous.get(str(page)) == WILEY_WATERMARK_PROOF)
    _write_json_atomic(checkpoint, manifest)
    with ZipFile(base / "evidence/raw.zip") as archive:
        original = archive.read("markdown.md")
        middle_document = _json_object(archive.read("middle_json.json"))

    checked: list[int] = []
    resolved: list[int] = []
    restored: list[FrontMatterRecovery] = []
    for page in pages:
        if cancelled():
            return None
        key = str(page)
        if key not in proofs:
            proofs[key] = _probe_disposition(source, page)
            try:
                if proofs[key] is None and (recovery := front_matter_recovery(source, page, original, middle_document)):
                    proofs[key] = recovery.proof
                    restored.append(recovery)
            except (OSError, ValueError, subprocess.SubprocessError):
                proofs[key] = None
            _write_json_atomic(checkpoint, manifest)
        checked.append(page)
        if proofs[key] is not None:
            resolved.append(page)
        progress("running", checked.copy(), resolved.copy())

    if cancelled():
        return None
    _copy_candidate(base, candidate, original, restored)
    progress("validating", checked.copy(), resolved.copy())
    if cancelled():
        return None
    report = validate_package(candidate, source, "all", page_repair=True)
    if cancelled():
        return None
    report.setdefault("index_sha256", None)
    report.setdefault("page_repair", repair_summary(binding, []))
    _write_json_atomic(report_path, report)
    return report
