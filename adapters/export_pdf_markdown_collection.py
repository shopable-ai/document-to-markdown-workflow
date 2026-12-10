#!/usr/bin/env python3
"""Publish validated PDF Markdown packages as a source-shaped reader collection."""
from __future__ import annotations

import argparse
import csv
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
from typing import Any
from urllib.parse import unquote, urlparse

if __package__:
    from . import consolidate_pdf_collection_sources as consolidation
    from . import pdf_hybrid_output_validator as hybrid
    from . import pdf_hybrid_reader_export as projection
    from .lan_pdf_markdown_batch import _inspect_final_completion
    from .pdf_render_clone import try_clone_render
else:
    import consolidate_pdf_collection_sources as consolidation
    import pdf_hybrid_output_validator as hybrid
    import pdf_hybrid_reader_export as projection
    from lan_pdf_markdown_batch import _inspect_final_completion
    from pdf_render_clone import try_clone_render


FORMAT_VERSION = "0.2.0"
IMAGE_REFERENCE_PATTERN = re.compile(
    r"(!\[[^\]]*\]\(\s*<?)([^\s)>]+)(>?(?:\s+[^)]*)?\))"
)


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"invalid JSON: {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"JSON root must be an object: {path}")
    return value


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_json_atomic(path: Path, value: Any) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def _write_csv_atomic(path: Path, rows: list[dict[str, Any]]) -> None:
    fieldnames = list(rows[0]) if rows else []
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)
    os.replace(temporary, path)


def _publish_asset_atomic(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".pdf-asset-", dir=destination.parent) as staging:
        temporary = Path(staging) / destination.name
        if not try_clone_render(source, temporary):
            shutil.copy2(source, temporary)
        if temporary.stat().st_nlink != 1 or _sha256(source) != _sha256(temporary):
            raise RuntimeError(f"published asset hash or independence check failed: {destination}")
        temporary.replace(destination)


def _publish_markdown_assets(
    *, source_markdown: Path, run_root: Path, destination: Path, delivery_root: Path
) -> tuple[str, list[str]]:
    source_text = source_markdown.read_text(encoding="utf-8")
    book_scope = destination.relative_to(delivery_root).with_suffix("")
    published: dict[str, Path] = {}

    def replace(match: re.Match[str]) -> str:
        raw_reference = match.group(2)
        parsed = urlparse(raw_reference)
        if parsed.scheme or raw_reference.startswith(("#", "data:")):
            return match.group(0)
        source_asset = (run_root / unquote(parsed.path)).resolve()
        try:
            source_asset.relative_to(run_root)
        except ValueError as exc:
            raise ValueError(f"image reference escapes run root: {raw_reference}") from exc
        if not source_asset.is_file() or source_asset.stat().st_size <= 0:
            raise ValueError(f"missing source image reference: {source_asset}")
        asset_relative = Path("assets") / book_scope / source_asset.name
        asset_key = os.path.normcase(asset_relative.as_posix())
        previous = published.get(asset_key)
        if previous is not None and previous != source_asset:
            raise ValueError(
                f"multiple source assets map to one delivery path: {asset_relative}"
            )
        if previous is None:
            _publish_asset_atomic(source_asset, delivery_root / asset_relative)
            published[asset_key] = source_asset
        rewritten = Path(
            os.path.relpath(delivery_root / asset_relative, start=destination.parent)
        ).as_posix()
        if parsed.query:
            rewritten += f"?{parsed.query}"
        if parsed.fragment:
            rewritten += f"#{parsed.fragment}"
        return f"{match.group(1)}{rewritten}{match.group(3)}"

    rewritten_text = IMAGE_REFERENCE_PATTERN.sub(replace, source_text)
    return rewritten_text, sorted(
        str((delivery_root / Path(key)).resolve()) for key in published
    )


def _relative_pdf_path(source: Path, source_root: Path) -> Path:
    try:
        relative = source.resolve().relative_to(source_root.resolve())
    except ValueError as exc:
        raise ValueError(f"source is outside --source-root: {source}") from exc
    if source.suffix.lower() != ".pdf":
        raise ValueError(f"expected PDF source: {source}")
    return relative


def expected_sources(route_report: Path, source_root: Path) -> list[dict[str, str]]:
    report = _read_json(route_report.resolve())
    records = report.get("records")
    if not isinstance(records, list):
        raise ValueError(f"route report has no records list: {route_report}")
    expected: list[dict[str, str]] = []
    seen: set[str] = set()
    for record in records:
        if not isinstance(record, dict) or record.get("status") != "complete":
            continue
        raw_source = record.get("source_path")
        raw_hash = record.get("source_sha256")
        if not raw_source or not raw_hash:
            raise ValueError("every complete route record must contain source_path and source_sha256")
        source = Path(str(raw_source)).expanduser().resolve()
        relative = _relative_pdf_path(source, source_root)
        key = str(source)
        if key in seen:
            raise ValueError(f"duplicate source in route report: {source}")
        seen.add(key)
        expected.append(
            {
                "source_path": key,
                "source_sha256": str(raw_hash),
                "relative_path": str(relative),
                "delivery_relative_path": str(relative.with_suffix(".md")),
            }
        )
    if not expected:
        raise ValueError(f"route report contains no complete PDF records: {route_report}")
    return expected


def _result_candidates(result_paths: list[Path]) -> dict[str, list[dict[str, Any]]]:
    candidates: dict[str, list[dict[str, Any]]] = {}
    for result_path in result_paths:
        payload = _read_json(result_path.resolve())
        items = payload.get("items")
        if not isinstance(items, list):
            raise ValueError(f"batch results has no items list: {result_path}")
        for item in items:
            if not isinstance(item, dict) or not item.get("source_path"):
                continue
            source = str(Path(str(item["source_path"])).expanduser().resolve())
            candidates.setdefault(source, []).append({**item, "batch_results": str(result_path.resolve())})
    return candidates


def _accepted_candidate(
    candidates: list[dict[str, Any]], *, source_path: str, source_sha256: str
) -> tuple[dict[str, Any] | None, list[str]]:
    failures: list[str] = []
    accepted: list[dict[str, Any]] = []
    for item in candidates:
        run_root_raw = item.get("run_root")
        if item.get("status") != "passed" or not run_root_raw:
            failures.append(str(item.get("status") or "missing-status"))
            continue
        completion = _inspect_final_completion(
            Path(str(run_root_raw)),
            source_path=source_path,
            source_sha256=source_sha256,
            requested_pages="all",
        )
        if completion["accepted"]:
            accepted.append({**item, **completion})
        else:
            failures.append(
                f"rejected:{completion['completion_kind']}:{completion['final_stage']}"
            )
    if not accepted:
        return None, failures
    accepted.sort(key=lambda item: str(item.get("finished_at") or item.get("started_at") or ""))
    return accepted[-1], failures


def build_collection(
    *,
    route_report: Path,
    result_paths: list[Path],
    source_root: Path,
    delivery_root: Path,
) -> dict[str, Any]:
    source_root = source_root.expanduser().resolve()
    delivery_root = delivery_root.expanduser().resolve()
    expected = expected_sources(route_report, source_root)
    candidates = _result_candidates(result_paths)
    rows: list[dict[str, Any]] = []
    unresolved: list[dict[str, Any]] = []
    destinations: set[str] = set()
    selected: list[tuple[dict[str, str], dict[str, Any], Path]] = []
    for entry in expected:
        destination = delivery_root / entry["delivery_relative_path"]
        destination_key = os.path.normcase(str(destination))
        if destination_key in destinations:
            raise ValueError(f"multiple PDFs map to the same Markdown destination: {destination}")
        destinations.add(destination_key)
        candidate, failures = _accepted_candidate(
            candidates.get(entry["source_path"], []),
            source_path=entry["source_path"],
            source_sha256=entry["source_sha256"],
        )
        if candidate is None:
            unresolved.append(
                {
                    "source_path": entry["source_path"],
                    "relative_path": entry["relative_path"],
                    "observed": failures or ["missing-result"],
                }
            )
            continue
        selected.append((entry, candidate, destination))

    if unresolved:
        raise ValueError(
            f"collection not published: {len(unresolved)}/{len(expected)} sources lack a validated passed result; "
            f"first={json.dumps(unresolved[0], ensure_ascii=False)}"
        )

    existing_markdown = {
        str(path.resolve()) for path in delivery_root.rglob("*.md")
    } if delivery_root.is_dir() else set()
    expected_markdown = {str(destination.resolve()) for _, _, destination in selected}
    unexpected = sorted(existing_markdown - expected_markdown)
    if unexpected:
        raise ValueError(f"delivery root contains unexpected Markdown files; first={unexpected[0]}")

    delivery_root.mkdir(parents=True, exist_ok=True)
    for index, (entry, candidate, destination) in enumerate(selected, 1):
        source_markdown = Path(str(candidate["index_markdown"])).resolve()
        run_root = Path(str(candidate["run_root"])).resolve()
        destination.parent.mkdir(parents=True, exist_ok=True)
        delivery_text, delivery_assets = _publish_markdown_assets(
            source_markdown=source_markdown,
            run_root=run_root,
            destination=destination,
            delivery_root=delivery_root,
        )
        temporary = destination.with_suffix(destination.suffix + ".tmp")
        temporary.write_text(delivery_text, encoding="utf-8")
        os.replace(temporary, destination)
        delivery_md_sha256 = _sha256(destination)
        missing_delivery_assets = [
            path for path in delivery_assets if not Path(path).is_file()
        ]
        if missing_delivery_assets:
            raise RuntimeError(
                f"published Markdown has missing assets: {missing_delivery_assets[0]}"
            )
        rows.append(
            {
                "index": index,
                "source_path": entry["source_path"],
                "relative_path": entry["relative_path"],
                "source_sha256": entry["source_sha256"],
                "run_root": candidate["run_root"],
                "source_markdown": str(source_markdown),
                "delivery_markdown": str(destination),
                "delivery_relative_path": entry["delivery_relative_path"],
                "markdown_sha256": delivery_md_sha256,
                "source_markdown_sha256": _sha256(source_markdown),
                "source_index_bytes": candidate["index_bytes"],
                "index_bytes": destination.stat().st_size,
                "index_characters": len(delivery_text),
                "meaningful_text_characters": candidate["meaningful_text_characters"],
                "page_marker_count": candidate["page_marker_count"],
                "page_marker_sequence": candidate["page_marker_sequence"],
                "image_reference_count": candidate["image_reference_count"],
                "valid_image_reference_count": candidate["valid_image_reference_count"],
                "missing_image_references": candidate["missing_image_references"],
                "delivery_asset_count": len(delivery_assets),
                "delivery_assets": delivery_assets,
                "incomplete_placeholder_present": candidate["incomplete_placeholder_present"],
                "total_pages": candidate["total_pages"],
                "package_file_count": candidate["package_file_count"],
                "package_total_bytes": candidate["package_total_bytes"],
                "validation_report": candidate["validation_report"],
                "batch_results": candidate["batch_results"],
                "status": "passed",
            }
        )

    mapping_path = delivery_root / "source-output-map.csv"
    manifest_path = delivery_root / "collection-manifest.json"
    _write_csv_atomic(mapping_path, rows)
    total_bytes = sum(int(row["index_bytes"]) for row in rows)
    total_assets = sum(int(row["delivery_asset_count"]) for row in rows)
    manifest = {
        "format_version": FORMAT_VERSION,
        "status": "passed",
        "created_at": datetime.now().astimezone().isoformat(),
        "source_root": str(source_root),
        "route_report": str(route_report.resolve()),
        "batch_results": [str(path.resolve()) for path in result_paths],
        "delivery_root": str(delivery_root),
        "expected_count": len(expected),
        "published_count": len(rows),
        "markdown_total_bytes": total_bytes,
        "asset_count": total_assets,
        "mapping_csv": str(mapping_path),
        "items": rows,
    }
    _write_json_atomic(manifest_path, manifest)
    return manifest


def _official_book(package: Path, candidate: dict[str, Any]) -> tuple[Path, str, dict[str, str]]:
    if candidate.get("route") == "mineru":
        return package / "reader", candidate["index_sha256"], candidate["reader_asset_sha256"]

    if hybrid.reader_stage_expected(package):
        if _read_json(package / "reports/validation-result.json").get("validator") != hybrid.VALIDATOR:
            raise ValueError(f"reader projection was not covered by hybrid replay: {package}")
        # Consolidation already replayed the audit. Reconstruct the expected
        # retained files and hashes so the subsequent copy can be checked.
        audit, audit_sha = hybrid.read_reader_audit(package / hybrid.READER_AUDIT)
        record = _read_json(package / hybrid.READER_VALIDATION)
        expected = projection._project(package, audit)
        index_sha = hashlib.sha256(expected.index).hexdigest()
        if (record.get("bytes_verified") is not True or record.get("audit_sha256") != audit_sha
                or record.get("projection_index_sha256") != index_sha):
            raise ValueError(f"reader projection differs from replayed evidence: {package}")
        return package / hybrid.READER_PROJECTION, index_sha, expected.files

    index = projection._file(package, "index.md").read_bytes()
    index_sha = hashlib.sha256(index).hexdigest()
    if _read_json(package / "reports/heading-repair.json").get("index_sha256") != index_sha:
        raise ValueError(f"index differs from replayed heading evidence: {package}")
    _, refs = projection._scan(re.split(r"(?<=\n)|(?<=\r)(?!\n)", index.decode("utf-8")))
    paths = {ref.target for ref in refs if ref.target != "index.md"}
    return package, index_sha, {name: _sha256(projection._file(package, name)) for name in sorted(paths)}


def _stage_official_collection(ledger: dict[str, Any], source_root: Path | None,
                               delivery: Path) -> dict[str, Any]:
    sources = ledger["sources"]
    if not sources or ledger["status"] != "complete" or ledger["strict_accepted_count"] != len(sources):
        raise ValueError(f"collection not published: {ledger['strict_accepted_count']}/{len(sources)} sources strictly accepted")
    source_root = source_root or Path(os.path.commonpath([str(Path(p).parent) for p in sources]))
    protected = [Path(p) for p in (*ledger["registered_run_roots"], ledger["source_list"],
                                   ledger["directory_registry"], ledger["ledger_path"], *sources)]
    conversions = Path(ledger["directory_registry"]).parent.parent
    protected.extend((conversions / "_current", conversions / "_consolidated"))
    if any(consolidation._overlap([delivery, path]) for path in protected):
        raise ValueError(f"delivery root overlaps collection evidence: {delivery}")
    if delivery.exists() or delivery.is_symlink():
        raise FileExistsError(f"official delivery root must be new: {delivery}")

    entries = []
    for source, row in sources.items():
        if row["status"] != "strict-accepted" or not row["selected_package_root"]:
            raise ValueError(f"no strictly accepted registered package: {source}")
        relative = _relative_pdf_path(Path(source), source_root)
        entries.append((source, row, relative, relative.with_suffix("")))
    reserved = [Path("collection-manifest.json"), Path("source-output-map.csv")]
    if consolidation._overlap([book for _, _, _, book in entries] + reserved):
        raise ValueError("source paths collide in official delivery layout")

    rows = []
    with tempfile.TemporaryDirectory(prefix=".pdf-collection-", dir=delivery.parent) as temporary:
        staging = Path(temporary) / "collection"
        staging.mkdir()
        for number, (source, row, relative, book) in enumerate(entries, 1):
            package = Path(row["selected_package_root"])
            candidate = next((item for item in row["candidates"] if item["status"] == "strict-accepted"
                              and item["batch_root"] == row["selected_batch_root"]
                              and item["package_root"] == str(package)), None)
            if candidate is None:
                raise ValueError(f"selected package lacks a fresh strict replay: {source}")
            origin, index_sha, files = _official_book(package, candidate)
            origin_relative = origin.relative_to(package)
            for name, digest in {"index.md": index_sha, **files}.items():
                original = projection._file(package, (origin_relative / name).as_posix())
                target = staging / book / name
                target.parent.mkdir(parents=True, exist_ok=True)
                if name == "index.md" or not try_clone_render(original, target):
                    with original.open("rb") as reader, target.open("xb") as writer:
                        shutil.copyfileobj(reader, writer)
                metadata = target.stat()
                if metadata.st_size == 0 or metadata.st_nlink != 1 or _sha256(target) != digest:
                    raise ValueError(f"invalid or changed export file: {original}")
            rows.append({
                "index": number, "source_path": source, "relative_path": relative.as_posix(),
                "source_sha256": row["source_sha256"], "run_root": str(package),
                "source_markdown": str(origin / "index.md"), "markdown_sha256": index_sha,
                "delivery_markdown": str(delivery / book / "index.md"),
                "delivery_relative_path": (book / "index.md").as_posix(),
                "delivery_asset_count": len(files), "delivery_asset_sha256": files,
                "index_bytes": (staging / book / "index.md").stat().st_size, "status": "passed",
            })
        manifest = {
            "format_version": FORMAT_VERSION, "status": "passed", "mode": "official",
            "created_at": datetime.now().astimezone().isoformat(), "source_root": str(source_root),
            "source_list": ledger["source_list"], "directory_registry": ledger["directory_registry"],
            "registered_run_roots": ledger["registered_run_roots"], "ledger_path": ledger["ledger_path"],
            "delivery_root": str(delivery), "expected_count": len(sources), "published_count": len(rows),
            "markdown_total_bytes": sum(row["index_bytes"] for row in rows),
            "asset_count": sum(row["delivery_asset_count"] for row in rows),
            "mapping_csv": str(delivery / "source-output-map.csv"), "items": rows,
        }
        _write_csv_atomic(staging / "source-output-map.csv", rows)
        _write_json_atomic(staging / "collection-manifest.json", manifest)
        if delivery.exists() or delivery.is_symlink():
            raise FileExistsError(f"official delivery root must be new: {delivery}")
        staging.rename(delivery)
    return manifest


def build_official_collection(*, output_root: Path, source_root: Path | None = None,
                              delivery_root: Path | None = None, replay_jobs: int = 1) -> dict[str, Any]:
    output_root = output_root.expanduser().resolve(strict=True)
    source_root = source_root.expanduser().resolve(strict=True) if source_root is not None else None
    destination = (delivery_root or output_root / "Markdown成品").expanduser().absolute()
    delivery = destination.parent.resolve(strict=True) / destination.name
    manifest: dict[str, Any] = {}

    def publish(ledger: dict[str, Any]) -> None:
        manifest.update(_stage_official_collection(ledger, source_root, delivery))

    consolidation.consolidate(output_root, after_refresh=publish, replay_jobs=replay_jobs)
    return manifest


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--output-root", type=Path, help="replay the official collection registry before publishing")
    mode.add_argument("--route-report", type=Path, help="legacy route report (requires --results)")
    parser.add_argument("--results", type=Path, action="append")
    parser.add_argument("--source-root", type=Path)
    parser.add_argument("--delivery-root", type=Path, help="official default: OUTPUT_ROOT/Markdown成品")
    parser.add_argument("--replay-jobs", type=int, choices=consolidation.REPLAY_JOB_COUNTS,
                        help="official read-only hybrid audit replay workers per package (default: 1)")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.output_root and args.results:
        parser.error("--output-root cannot be combined with --results")
    if args.route_report and args.replay_jobs is not None:
        parser.error("--replay-jobs requires --output-root")
    if args.route_report and not (args.results and args.source_root and args.delivery_root):
        parser.error("legacy mode requires --results, --source-root and --delivery-root")
    try:
        if args.output_root:
            manifest = build_official_collection(output_root=args.output_root, source_root=args.source_root,
                                                 delivery_root=args.delivery_root, replay_jobs=args.replay_jobs or 1)
        else:
            manifest = build_collection(route_report=args.route_report, result_paths=args.results,
                                        source_root=args.source_root, delivery_root=args.delivery_root)
    except Exception as exc:
        print(f"ERROR handled=true {exc}", file=sys.stderr)
        return 1
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
