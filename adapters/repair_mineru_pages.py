"""Build a separate, independently validated MinerU page-repair candidate."""

from __future__ import annotations

import base64
import fcntl
import hashlib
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

from . import mineru_front_matter, mineru_press_blank, validate_mineru_pdf
from .mineru_front_matter import (
    TAIL_PAGE_PROOF,
    FrontMatterRecovery,
    front_matter_recovery,
    tail_page_recovery,
)
from .mineru_press_blank import press_blank_proof
from .mineru_reviewed_pages import bound_reviews, reviewed_page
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


_CHECKPOINT_VERSION = 1
_CHECKPOINT_DIRECTORY = "page-repair-checkpoints"
_PROBE_ERRORS = (OSError, ValueError, subprocess.SubprocessError)


def _sync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write_json_atomic(path: Path, record: dict) -> None:
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(record, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(temporary, path)
            _sync_directory(path.parent)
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


def _probe_disposition(source: Path, page: int) -> tuple[dict | None, bool]:
    retry = False
    for probe in (wiley_watermark_proof, press_blank_proof):
        try:
            if proof := probe(source, page):
                return proof, False
        except _PROBE_ERRORS:
            retry = True
    return None, retry


def _json_digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _replay_terminal_report(report_path: Path, candidate: Path, source: Path, review_receipt: dict | None) -> dict | None:
    try:
        _require_kind(report_path, stat.S_ISREG, "page repair validation report")
        saved = _json_object(report_path.read_bytes())
    except (OSError, ValueError):
        return None
    if saved.get("status") not in ("passed", "needs-review"):
        return None

    replayed = validate_package(candidate, source, "all", page_repair=True, review_receipt=review_receipt)
    if _json_digest(replayed) == _json_digest(saved):
        return saved
    return None


def _checkpoint_context(binding: dict, reviews: dict) -> dict:
    # Detector changes can make a previously unresolved page eligible or change the
    # proof format. The worker checkpoint version covers this module's own policy.
    return {"version": _CHECKPOINT_VERSION, "binding_sha256": _json_digest(binding),
            "reviews_sha256": _json_digest(reviews),
            "rules_sha256": _json_digest([_digest(Path(module.__file__)) for module in
                                          (mineru_front_matter, mineru_press_blank, validate_mineru_pdf)])}


def _save_page_checkpoint(
    path: Path, context: dict, page: int, proof: dict | None, recovery: FrontMatterRecovery | None, retry: bool,
) -> None:
    record = {**context, "page": page, "proof_sha256": _json_digest(proof), "retry": retry}
    if recovery is not None:
        record.update(png=base64.b64encode(recovery.png).decode("ascii"),
                      fragment=base64.b64encode(recovery.fragment).decode("ascii"))
    _write_json_atomic(path, record)


def _load_page_checkpoint(
    path: Path, context: dict, page: int, proof: object, binding: dict, original: bytes,
) -> tuple[bool, FrontMatterRecovery | None]:
    try:
        _require_kind(path, stat.S_ISREG, "repair page checkpoint")
        record = _json_object(path.read_bytes())
        expected = {**context, "page": page, "proof_sha256": _json_digest(proof), "retry": False}
        if _json_digest({key: record.get(key) for key in expected}) != _json_digest(expected):
            return False, None
        if proof is None or proof == WILEY_WATERMARK_PROOF:
            return True, None
        if not isinstance(proof, dict) or type(proof.get("page")) is not int or proof["page"] != page:
            return False, None
        kind = proof.get("kind")
        if kind == "press-trim-blank":
            return proof.get("source_sha256") == binding["source_sha256"], None
        if kind != TAIL_PAGE_PROOF and (kind != "front-matter-source-page" or page not in (1, 2)):
            return False, None
        asset = f"repairs/page-{page:06d}.png"
        anchor = proof.get("anchor")
        if proof.get("asset") != asset or not isinstance(anchor, dict):
            return False, None
        offset = anchor.get("offset")
        if (type(offset) is not int or not 0 <= offset <= len(original)
                or (kind == TAIL_PAGE_PROOF and offset != len(original))
                or anchor.get("markdown_sha256") != binding["index_sha256"]):
            return False, None
        png = base64.b64decode(record["png"], validate=True)
        fragment = base64.b64decode(record["fragment"], validate=True)
        if (not png or not fragment or hashlib.sha256(png).hexdigest() != proof.get("source_png_sha256")
                or hashlib.sha256(fragment).hexdigest() != proof.get("fragment_sha256")):
            return False, None
        return True, FrontMatterRecovery(proof, asset, png, offset, fragment)
    except (OSError, ValueError, KeyError, TypeError):
        return False, None


def run_page_repair(
    *, source: Path, base: Path, candidate: Path, pages: list[int], source_sha256: str,
    repair_id: str, task_id: str, run_id: str, cancelled: Callable[[], bool],
    progress: Callable[[str, list[int], list[int]], None], review_receipt: dict | None = None,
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
        return _repair_locked(source, base, root, registered, cancelled, progress, review_receipt)


def _repair_locked(
    source: Path, base: Path, candidate: Path, registered: dict, cancelled: Callable[[], bool],
    progress: Callable[[str, list[int], list[int]], None],
    review_receipt: dict | None,
) -> dict | None:
    evidence, reports = candidate / "evidence", candidate / "reports"
    for directory in (evidence, reports):
        directory.mkdir(exist_ok=True)
        _require_kind(directory, stat.S_ISDIR, "page repair directory")
    _sync_directory(candidate)
    checkpoint = evidence / PAGE_REPAIR_EVIDENCE
    manifest = None
    if os.path.lexists(checkpoint):
        _require_kind(checkpoint, stat.S_ISREG, "page repair checkpoint")
        manifest = _json_object(checkpoint.read_bytes())
        old_binding = manifest.get("binding")
        if (not isinstance(old_binding, dict)
                or _json_digest({key: old_binding.get(key) for key in registered}) != _json_digest(registered)):
            raise ValueError("page repair output belongs to another attempt")

    report_path = reports / "validation-result.json"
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
    if cancelled():
        return None
    if manifest is not None:
        # The worker may have committed the report before its caller recorded the digest.
        # Replay against the current source, base binding, and review before reusing it.
        saved = _replay_terminal_report(report_path, candidate, source, review_receipt)
        if cancelled():
            return None
        if saved is not None and (saved["status"] == "passed" or manifest["version"] == PAGE_REPAIR_VERSION):
            progress("validating", pages.copy(), saved["page_repair"]["resolved_pages"].copy())
            return None if cancelled() else saved

    report_path.unlink(missing_ok=True)
    with ZipFile(base / "evidence/raw.zip") as archive:
        original = archive.read("markdown.md")
        middle_document = _json_object(archive.read("middle_json.json"))
    if hashlib.sha256(original).hexdigest() != binding["index_sha256"]:
        raise ValueError("page repair base archive Markdown does not match the reader fingerprint")
    reviews = bound_reviews(review_receipt, binding, original)

    receipts = evidence / _CHECKPOINT_DIRECTORY
    receipts.mkdir(mode=0o700, exist_ok=True)
    _require_kind(receipts, stat.S_ISDIR, "repair checkpoint directory")
    _sync_directory(evidence)
    context = _checkpoint_context(binding, reviews)
    proofs: dict[str, dict | None] = {}
    restored: dict[int, FrontMatterRecovery] = {}
    previous = manifest.get("page_proofs") if manifest and manifest.get("version") in PAGE_REPAIR_VERSIONS else None
    if isinstance(previous, dict):
        for page in pages:
            if cancelled():
                return None
            key = str(page)
            if key in reviews:
                continue
            if key not in previous:
                continue
            proof = previous[key]
            if manifest["version"] == PAGE_REPAIR_VERSION:
                reuse, recovery = _load_page_checkpoint(
                    receipts / f"{page}.json", context, page, proof, binding, original,
                )
                if reuse:
                    proofs[key] = proof
                    if recovery is not None:
                        restored[page] = recovery
                    continue
            # The legacy watermark proof is a fixed positive disposition. A
            # legacy null provides no distinction between no match and failure.
            if proof == WILEY_WATERMARK_PROOF:
                proofs[key] = WILEY_WATERMARK_PROOF.copy()

    updated = {"version": PAGE_REPAIR_VERSION, "binding": binding, "page_proofs": proofs}
    if manifest != updated:
        _write_json_atomic(checkpoint, updated)

    def publish_progress(status: str) -> None:
        progress(status, sorted(map(int, proofs)), sorted(int(key) for key, proof in proofs.items() if proof is not None))

    def commit(results: list[tuple[int, dict | None, FrontMatterRecovery | None, bool]]) -> None:
        # The evidence manifest commits the checkpoint.
        # Receipts written before an interruption are ignored without that commit.
        for page, proof, recovery, retry in results:
            _save_page_checkpoint(receipts / f"{page}.json", context, page, proof, recovery, retry)
            if recovery is not None:
                restored[page] = recovery
            proofs[str(page)] = proof
        _write_json_atomic(checkpoint, updated)
        publish_progress("running")

    publish_progress("running")

    for page in pages:
        if cancelled():
            return None
        key = str(page)
        if key in proofs:
            continue
        if key in reviews:
            proof, recovery = reviewed_page(source, page, original, reviews[key])
            commit([(page, proof, recovery, False)])
            continue
        proof, retry = _probe_disposition(source, page)
        recovery = None
        if proof is None:
            try:
                recovery = (front_matter_recovery(source, page, original, middle_document)
                            or tail_page_recovery(source, page, original, middle_document, reviews))
                if recovery is not None:
                    proof, retry = recovery.proof, False
            except _PROBE_ERRORS:
                retry = True
        # A null means no supported proof was obtained. It remains unresolved
        # in independent validation. Explicit probe errors are retried if work was interrupted.
        commit([(page, proof, recovery, retry)])

    if cancelled():
        return None
    _copy_candidate(base, candidate, original, list(restored.values()))
    publish_progress("validating")
    if cancelled():
        return None
    report = validate_package(candidate, source, "all", page_repair=True, review_receipt=review_receipt)
    if cancelled():
        return None
    report.setdefault("index_sha256", None)
    report.setdefault("page_repair", repair_summary(binding, []))
    _write_json_atomic(report_path, report)
    return report
