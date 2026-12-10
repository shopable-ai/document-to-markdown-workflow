#!/usr/bin/env python3
"""Refresh the source-level strict acceptance ledger for a stopped PDF collection."""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Any, Callable
import unicodedata

if __package__:
    from . import lan_pdf_markdown_batch as batch
    from . import pdf_hybrid_reader_export as projection
    from . import pdf_task_guard as task_guard
    from .publish_mineru_reader import relative_asset_path
else:
    import lan_pdf_markdown_batch as batch
    import pdf_hybrid_reader_export as projection
    import pdf_task_guard as task_guard
    from publish_mineru_reader import relative_asset_path


REPLAY_JOB_COUNTS = range(1, 5)
MINERU_PUBLICATION = "evidence/publication.json"


def _unique_json(text: str) -> Any:
    def pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for name, value in items:
            if name in result:
                raise ValueError(f"duplicate JSON key: {name!r}")
            result[name] = value
        return result

    return json.loads(text, object_pairs_hook=pairs)


def _absolute(value: Any, label: str) -> Path:
    if not isinstance(value, str) or not Path(value).is_absolute():
        raise ValueError(f"{label} must be an absolute path: {value!r}")
    return Path(value)


def _path_key(path: Path) -> tuple[str, ...]:
    return tuple(unicodedata.normalize("NFC", part).casefold() for part in path.parts)


def _overlap(paths: list[Path]) -> bool:
    keys = sorted(_path_key(path) for path in paths)
    return any(right[:len(left)] == left for left, right in zip(keys, keys[1:]))


def _registry(text: str, conversions: Path) -> tuple[Path, list[Path]]:
    records = _unique_json(text)
    if not isinstance(records, list) or not records or not all(isinstance(row, dict) for row in records):
        raise ValueError("directory-registry.json must contain a nonempty array of run-root records")
    source_lists = {
        _absolute(row["source_list"], "source_list").resolve(strict=True)
        for row in records if "source_list" in row
    }
    if len(source_lists) != 1:
        raise ValueError("directory-registry.json must identify exactly one original source_list")
    roots: list[Path] = []
    for row in records:
        root = _absolute(row.get("run_root"), "run_root").resolve(strict=True)
        if (not root.is_dir() or conversions.is_relative_to(root)
                or any(root.is_relative_to(conversions / name) for name in ("_current", "_consolidated"))):
            raise ValueError(f"invalid registered batch root: {root}")
        roots.append(root)
    if _overlap(roots):
        raise ValueError("registered batch roots are duplicated or overlap")
    return next(iter(source_lists)), roots


def _sources(text: str) -> dict[str, str]:
    sources: dict[str, str] = {}
    keys: set[tuple[str, ...]] = set()
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        path = _absolute(line, "source list entry").resolve(strict=True)
        if path.suffix.lower() != ".pdf" or not path.is_file():
            raise ValueError(f"source list entry is not a PDF file: {path}")
        if (key := _path_key(path)) in keys:
            raise ValueError(f"duplicate source list entry: {path}")
        keys.add(key)
        sources[str(path)] = batch.sha256(path)
    if not sources:
        raise ValueError("original source list is empty")
    return sources


def _manifest_bindings(root: Path, sources: dict[str, str]) -> tuple[str, dict[str, tuple[Path, str | None]]]:
    path = root / "manifest.json"
    manifest = _unique_json(path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or manifest.get("mode") != "lan-pdf-route-aware-batch":
        raise ValueError(f"not a route-aware batch manifest: {path}")
    inputs, registered, config = (manifest.get(name) for name in ("inputs", "run_roots", "config"))
    pages = config.get("pages") if isinstance(config, dict) else None
    if not isinstance(inputs, list) or not isinstance(registered, dict) or not isinstance(pages, str) or not pages.strip():
        raise ValueError(f"manifest requires inputs, run_roots and a page selector: {path}")
    packages: dict[str, tuple[Path, str | None]] = {}
    for item in inputs:
        source = item.get("source_path") if isinstance(item, dict) else None
        if not isinstance(source, str) or source not in sources or source in packages:
            raise ValueError(f"unknown or duplicate manifest source {source!r}: {path}")
        fingerprint = sources[source]
        record = registered.get(source)
        if (not isinstance(record, dict) or record.get("source_sha256") != fingerprint
                or (item.get("source_sha256") is not None and item["source_sha256"] != fingerprint)):
            raise ValueError(f"missing manifest registration or source SHA-256 mismatch for {source}: {path}")
        package = batch._owned_package_root(root, record.get("path"))
        if package != Path(record["path"]):
            raise ValueError(f"manifest must register the exact package path: {record['path']}")
        route = item.get("route")
        if route is not None and not isinstance(route, str):
            raise ValueError(f"invalid route for {source}: {path}")
        packages[source] = (package, route)
    if set(packages) != set(registered):
        raise ValueError(f"manifest inputs and package registrations differ: {path}")
    if _overlap([package for package, _ in packages.values()]):
        raise ValueError(f"manifest package paths are duplicated or overlap: {path}")
    return pages, packages


def _finished_time(result: dict[str, Any], report: Path) -> datetime:
    finished_at = result.get("finished_at")
    if result.get("status") == "passed" and isinstance(finished_at, str):
        try:
            finished = datetime.fromisoformat(finished_at.replace("Z", "+00:00"))
            if finished.tzinfo is not None:
                return finished.astimezone(timezone.utc)
        except (ValueError, OverflowError):
            pass
    return datetime.fromtimestamp(report.stat().st_mtime, timezone.utc)


def _mineru_reader_snapshot(package: Path) -> tuple[str, str, dict[str, str]]:
    index = projection._file(package, "reader/index.md")
    publication = projection._file(package, MINERU_PUBLICATION).read_bytes()
    receipt = _unique_json(publication.decode("utf-8"))
    images = receipt.get("images") if isinstance(receipt, dict) else None
    if not isinstance(images, list) or any(not isinstance(name, str) for name in images):
        raise ValueError(f"invalid MinerU reader image inventory: {package}")
    assets = sorted(relative_asset_path(name) for name in images)
    if _overlap([Path("index.md"), *(Path(asset) for asset in assets)]):
        raise ValueError(f"colliding MinerU reader paths: {package}")
    return batch.sha256(index), hashlib.sha256(publication).hexdigest(), {
        asset.as_posix(): batch.sha256(projection._file(package, f"reader/{asset}")) for asset in assets
    }


def _candidate(root: Path, package: Path, route: str | None, pages: str, source: str, fingerprint: str,
               result: dict[str, Any], page_counts: dict[str, int], *, replay_jobs: int) -> dict[str, Any]:
    # A result row can describe a failure, but it cannot locate or accept a package.
    report = package / batch.FINAL_VALIDATION_REPORT
    recorded_status = result.get("status")
    validation_status = batch._read_status(report)
    summary_status = batch._read_status(package / "summary.json")
    completion: dict[str, Any] = {}
    reader_files: dict[str, Any] = {}
    problem = None
    completed_at = None
    try:
        if package.is_dir():
            if route == "mineru":
                # Replay checks the receipt inventory against the rendered references and ZIP.
                # Capture the copy hashes first so staging uses the same reader files.
                index = package / "reader/index.md"
                snapshot = _mineru_reader_snapshot(package) if index.is_file() else None
                completion = batch._inspect_mineru_completion(
                    package, source_path=source, source_sha256=fingerprint, requested_pages=pages,
                )
                if completion.get("accepted") is True and completion.get("full_pdf_coverage") is True:
                    index_path = completion.get("index_path") or completion.get("index_markdown")
                    if snapshot is None or not index_path or Path(index_path) != index:
                        raise ValueError(f"MinerU replay did not verify the registered reader index: {index}")
                    index_sha, publication_sha, assets = snapshot
                    projection._check_hash(completion.get("index_sha256"), index_sha, str(index))
                    publication = projection._file(package, MINERU_PUBLICATION)
                    projection._check_hash(publication_sha, batch.sha256(publication), str(publication))
                    reader_files = {"index_sha256": index_sha, "reader_asset_sha256": assets}
            else:
                completion = batch._inspect_final_completion(
                    package, source_path=source, source_sha256=fingerprint, requested_pages="all",
                    replay_native=True, replay_hybrid=True, replay_jobs=replay_jobs,
                )
        if completion.get("accepted") is True and completion.get("full_pdf_coverage") is True:
            if pages.strip().lower() != "all":
                problem = "manifest did not request all pages"
            else:
                if source not in page_counts:
                    page_counts[source] = batch._pdf_page_count(Path(source))
                if page_counts[source] != completion.get("total_pages"):
                    problem = "package page count differs from the original PDF"
                else:
                    completed_at = _finished_time(result, report)
    except (OSError, ValueError, TypeError, RuntimeError, subprocess.SubprocessError) as exc:
        problem = f"strict replay could not verify package: {exc}"
    evidence = (recorded_status, validation_status, summary_status, completion.get("status"))
    if completed_at is not None:
        status = "strict-accepted"
    elif "needs-review" in evidence:
        status = "needs-review"
    elif "failed" in evidence:
        status = "failed"
    elif problem or "passed" in evidence:
        status = "needs-review"
    else:
        status = "pending"
    candidate = {
        "batch_root": str(root), "package_root": str(package), "requested_pages": pages,
        "status": status, "recorded_status": recorded_status, "validation_status": validation_status,
        "summary_status": summary_status, "completion_kind": completion.get("completion_kind"),
        "index_markdown": completion.get("index_markdown"), "validation_report": completion.get("validation_report"),
        "completed_at": completed_at.isoformat() if completed_at is not None else None,
        "reason": problem or ("strict replay did not accept the package" if status != "strict-accepted" else None),
    }
    if route == "mineru":
        candidate["route"] = route
        if status == "strict-accepted":
            candidate.update(reader_files, index_markdown=str(index), validation_report=str(report))
    return candidate


def _write_ledger(path: Path, ledger: dict[str, Any]) -> None:
    if path.parent.is_symlink():
        raise ValueError(f"ledger directory must not be a symlink: {path.parent}")
    path.parent.mkdir(exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
            temporary = Path(handle.name)
            json.dump(ledger, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _publish_blank_proof(root: Path, source: Path, fingerprint: str, candidate: Path) -> None:
    validator = batch.hybrid_validator
    destination = root / validator.READER_BLANK_PROOF
    with task_guard.acquire_task_lock(source=source, source_sha256=fingerprint, output_root=root, pages="all",
                                      entrypoint="consolidate_pdf_collection_sources.py:blank-proof"):
        verdict = validator.validate_package(root, source, blank_proof_candidate=candidate)
        reader = verdict.get("reader_visual", {})
        payload = candidate.read_bytes()
        if (verdict.get("status") != "passed" or verdict.get("source_sha256") != fingerprint
                or not reader.get("verified_blank_pages")
                or hashlib.sha256(payload).hexdigest() != reader.get("blank_page_proof_sha256")):
            raise ValueError(f"candidate did not independently clear the package's blank page gate: {reader.get('error')}")
        if batch.disk_guard.free_bytes_at(destination.parent) < 2_147_483_648 + len(payload):
            raise OSError("insufficient disk headroom to publish blank page proof")
        with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".blank-proof-", delete=False) as handle:
            staging = Path(handle.name)
            try:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
                os.link(staging, destination)  # Atomic publication; never replace an existing path.
            finally:
                staging.unlink(missing_ok=True)


def consolidate(output_root: Path, *, publish_blank_proof: tuple[Path, Path, Path] | None = None,
                publish_retained_render: tuple[Path, Path, Path] | None = None,
                publish_retained_renders: tuple[tuple[Path, Path, Path], ...] = (),
                publish_native_literal: tuple[Path, Path, Path] | None = None,
                publish_native_literals: tuple[tuple[Path, Path, Path], ...] = (),
                publish_cleanup_restore: tuple[Path, Path, Path] | None = None,
                after_refresh: Callable[[dict[str, Any]], None] | None = None,
                replay_jobs: int = 1) -> dict[str, Any]:
    """Refresh the ledger and optionally use its fresh result under the same collection locks."""
    if type(replay_jobs) is not int or replay_jobs not in REPLAY_JOB_COUNTS:
        raise ValueError("replay jobs must be an integer from 1 to 4")
    conversions = output_root.expanduser().resolve(strict=True) / "conversions"
    if conversions.is_symlink() or not conversions.is_dir():
        raise ValueError(f"expected a collection conversions directory: {conversions}")
    registry = conversions / "_current" / "directory-registry.json"
    registry_text = registry.read_text(encoding="utf-8")
    source_list, roots = _registry(registry_text, conversions)
    ledger_path = conversions / "_consolidated" / "source-consolidation.json"
    # Some historical batches may live outside the fixed route directories.
    lock_roots = {conversions: roots[0]}
    for root in roots:
        lock_roots.setdefault(root.parent, root)
    with ExitStack() as locks:
        for parent in sorted(lock_roots):
            locks.enter_context(batch.acquire_collection_lock(lock_root=parent, batch_root=lock_roots[parent], entries=[]))
        list_text = source_list.read_text(encoding="utf-8")
        fingerprints = _sources(list_text)
        bindings = {root: _manifest_bindings(root, fingerprints) for root in roots}

        def repair_target(paths: tuple[Path, Path, Path]) -> tuple[Path, Path, Path]:
            source, package, candidate = paths
            source = source.resolve(strict=True)
            if package.resolve(strict=True) != package:
                raise ValueError("repair target must be the exact absolute registered package path")
            package = package.resolve(strict=True)
            if not any(pages.strip().lower() == "all" and packages.get(str(source), (None, None))[0] == package
                       for pages, packages in bindings.values()):
                raise ValueError("repair target lacks an exact all-pages collection registration")
            candidate = candidate.resolve(strict=True)
            if any(candidate.is_relative_to(root) or root.is_relative_to(candidate) for root in roots):
                raise ValueError("repair candidate must be isolated from the registered batch roots")
            return source, package, candidate

        renders = ([publish_retained_render] if publish_retained_render is not None else [])
        render_targets = [repair_target(paths) for paths in (*renders, *publish_retained_renders)]
        literals = ([publish_native_literal] if publish_native_literal is not None else [])
        literal_targets = [repair_target(paths) for paths in (*literals, *publish_native_literals)]
        cleanup_target = repair_target(publish_cleanup_restore) if publish_cleanup_restore is not None else None
        blank_target = repair_target(publish_blank_proof) if publish_blank_proof is not None else None
        packages_to_repair = [target[1] for target in (*render_targets, *literal_targets, cleanup_target, blank_target) if target]
        if len(packages_to_repair) != len(set(packages_to_repair)):
            raise ValueError("publish separate repairs when they target the same package")
        archives: dict[str, str] = {}
        if render_targets or literal_targets or cleanup_target is not None:
            if __package__:
                from . import pdf_hybrid_retained_render_recovery as recovery
            else:
                import pdf_hybrid_retained_render_recovery as recovery
            for target, publisher in (*((target, recovery.publish) for target in render_targets),
                                      *((target, recovery.publish_native_literal) for target in literal_targets),
                                      (cleanup_target, recovery.publish_cleanup_restore)):
                if target is not None:
                    source, package, candidate = target
                    archives[str(package)] = str(publisher(package, source, fingerprints[str(source)], candidate,
                                                            replay_jobs=replay_jobs))
        if blank_target is not None:
            source, package, candidate = blank_target
            _publish_blank_proof(package, source, fingerprints[str(source)], candidate)
        candidates: dict[str, list[dict[str, Any]]] = {source: [] for source in fingerprints}
        page_counts: dict[str, int] = {}
        for root, (pages, packages) in bindings.items():
            results: dict[str, dict[str, Any]] = {}
            for row in batch._load_results(root):
                source = row.get("source_path")
                if (isinstance(source, str) and source in packages and row.get("run_root") == str(packages[source][0])
                        and row.get("source_sha256") == fingerprints[source]):
                    results[source] = row
            for source, (package, route) in packages.items():
                candidates[source].append(_candidate(root, package, route, pages, source, fingerprints[source],
                                                      results.get(source, {}), page_counts, replay_jobs=replay_jobs))
        sources = {}
        selected_roots: set[str] = set()
        counts = dict.fromkeys(("strict-accepted", "needs-review", "failed", "pending"), 0)
        for source, choices in candidates.items():
            selected = max((item for item in choices if item["status"] == "strict-accepted"), default=None,
                           key=lambda item: (item["completed_at"], item["package_root"]))
            if selected:
                selected_roots.add(selected["batch_root"])
            status = next((status for status in counts if any(item["status"] == status for item in choices)), "pending")
            counts[status] += 1
            sources[source] = {"source_sha256": fingerprints[source], "status": status,
                               "selected_batch_root": selected["batch_root"] if selected else None,
                               "selected_package_root": selected["package_root"] if selected else None,
                               "candidates": choices}
        accepted = counts["strict-accepted"]
        ledger = {"format_version": "1", "status": "complete" if accepted == len(sources) else "incomplete",
                  "source_list": str(source_list), "directory_registry": str(registry),
                  "registered_run_roots": [str(root) for root in roots], "selected_run_roots": sorted(selected_roots),
                  "expected_source_count": len(sources), "strict_accepted_count": accepted,
                  "unaccepted_count": len(sources) - accepted, "counts": counts, "sources": sources}
        if registry.read_text(encoding="utf-8") != registry_text or source_list.read_text(encoding="utf-8") != list_text:
            raise ValueError("directory registry or original source list changed during refresh")
        _write_ledger(ledger_path, ledger)
        result = {"ledger_path": str(ledger_path), **ledger}
        if len(archives) == 1:
            result["preserved_original_package"] = next(iter(archives.values()))
        elif archives:
            result["preserved_original_packages"] = archives
        if after_refresh is not None:
            after_refresh(result)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--replay-jobs", type=int, choices=REPLAY_JOB_COUNTS, default=1,
                        help="read-only hybrid audit replay workers per package (default: 1)")
    parser.add_argument("--publish-blank-proof", nargs=3, type=Path, metavar=("SOURCE", "PACKAGE", "CANDIDATE"),
                        help="under collection and package locks, add a verified blank-page proof once")
    parser.add_argument("--publish-retained-render", nargs=3, action="append", default=[], type=Path,
                        metavar=("SOURCE", "PACKAGE", "CANDIDATE"),
                        help="on macOS, publish an isolated image-only repair; repeat for distinct packages")
    parser.add_argument("--publish-native-literal", nargs=3, action="append", default=[], type=Path,
                        metavar=("SOURCE", "PACKAGE", "CANDIDATE"),
                        help="on macOS, publish source-backed Markdown escapes; repeat for distinct packages")
    parser.add_argument("--publish-cleanup-restore", nargs=3, type=Path, metavar=("SOURCE", "PACKAGE", "CANDIDATE"),
                        help="on macOS, publish a receipt-bound restoration with retained source images")
    args = parser.parse_args(argv)
    try:
        result = consolidate(args.output_root, publish_blank_proof=(tuple(args.publish_blank_proof)
                                                                    if args.publish_blank_proof else None),
                             publish_retained_renders=tuple(tuple(paths) for paths in args.publish_retained_render),
                             publish_native_literals=tuple(tuple(paths) for paths in args.publish_native_literal),
                             publish_cleanup_restore=(tuple(args.publish_cleanup_restore)
                                                      if args.publish_cleanup_restore else None),
                             replay_jobs=args.replay_jobs)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Cannot refresh PDF collection consolidation: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({key: result[key] for key in (
        "status", "ledger_path", "expected_source_count", "strict_accepted_count", "unaccepted_count",
        "preserved_original_package", "preserved_original_packages",
    ) if key in result}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
