"""Publish independently accepted, narrowly verified repairs of stopped hybrid packages."""
from __future__ import annotations

import ctypes
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
from collections import Counter
from collections.abc import Callable

if __package__:
    from . import lan_pdf_markdown_batch as batch, pdf_hybrid_visual_audit as audit
    from .markdown_post_merge_formatter import format_markdown_text
    from .pdf_render_clone import try_clone_render
    from . import pdf_task_guard as guard, run_pdf_batches as routing
else:
    import lan_pdf_markdown_batch as batch
    from markdown_post_merge_formatter import format_markdown_text
    import pdf_hybrid_visual_audit as audit
    from pdf_render_clone import try_clone_render
    import pdf_task_guard as guard
    import run_pdf_batches as routing


ROUTE_REFS = ("page_unit", "native_evidence", "visual_page_unit", "visual_run_root",
              "visual_asset", "failed_visual_run_root")
DERIVED = {Path(rel) for rel in (
    "acceptance.json", "summary.json", "progress.json", "plan.json", "evidence.json",
    "index.md", "reader/index.md", "document-temp.md", "document-temp.raw.md",
    "document-temp.pre-heading.md", "reports/heading-repair.json", "reports/page-completion.json",
    "reports/reader-visual-audit.json", "reports/reader-visual-validation.json",
    "reports/validation-result.json", "reports/markdown-post-merge-formatting.json",
    "reports/page-markdown-noise-cleanup.apply.json", "reports/page-markdown-noise-cleanup.scan.json",
)}
SOURCE_RENDER_RECOVERY = "source_render_recovery_retained"
RETAIN_SIGNALS = ("native_image_objects_retained", "sparse_native_image_retained", SOURCE_RENDER_RECOVERY)
PAGE_RENDER_PATH = re.compile(r"(?:(?:reader|visual|visual-attempt-[0-9]{3,})/)?assets/page-[0-9]{3,}\.png")


def _regular_files(root: Path) -> set[Path]:
    files = set()
    for path in root.rglob("*"):
        mode = path.lstat().st_mode
        if stat.S_ISREG(mode):
            files.add(path.relative_to(root))
        elif not stat.S_ISDIR(mode):
            raise ValueError(f"non-regular package entry: {path}")
    return files


def _route(root: Path, relative: Path) -> dict:
    row = audit.read_json(root / relative)
    for key in ROUTE_REFS:
        if row.get(key):
            row[key] = audit.package_path(root, row[key]).relative_to(root).as_posix()
    for key in ("resume_reused", "model_previously_called", "native_resume_reused"):
        row.pop(key, None)
    return row


def _check_markdown(old: Path, new: Path, pages: set[int], prefix: str = "") -> None:
    previous, repaired = old.read_bytes(), new.read_bytes()
    document = repaired.decode("utf-8")
    markers = list(audit.MARKER.finditer(document))
    bodies = {int(marker[1]): document[marker.end():markers[i + 1].start() if i + 1 < len(markers) else None]
              for i, marker in enumerate(markers)}
    for page in sorted(pages):
        image = f"![第{page}页原始页面图]({prefix}assets/page-{page:03d}.png)\n\n"
        link = image.encode()
        if link in previous or repaired.count(link) != 1 or image not in bodies.get(page, ""):
            raise ValueError(f"page {page}: expected one new source image link in {new}")
        repaired = repaired.replace(link, b"", 1)
    if repaired != previous:
        raise ValueError(f"repair changes Markdown beyond adding source image links: {new}")


def _check_image_only(root: Path, stage: Path, source: Path, lock: Path, scratch: Path) -> None:
    validator = batch.hybrid_validator
    old, old_sha = validator.read_reader_audit(root / validator.READER_AUDIT)
    old_receipt = audit.read_json(root / validator.READER_VALIDATION)
    selected, unverified = old.get("selected_pages"), old.get("unverified_no_page_image")
    if any(not isinstance(seq, list) or not seq or any(type(page) is not int or page < 1 for page in seq)
           or seq != sorted(set(seq)) for seq in (selected, unverified)):
        raise ValueError("original reader audit has invalid page scope or no unprotected pages")
    pages = set(unverified)
    if (old_receipt.get("status") != "needs-review" or old_receipt.get("audit_sha256") != old_sha
            or not pages or not pages.issubset(selected)):
        raise ValueError("original reader audit must have bound, unprotected native pages")
    old_plan, new_plan = (audit.read_json(p / "plan.json") for p in (root, stage))
    dpi = old_plan.get("visual_dpi")
    if type(dpi) is not int or not 200 <= dpi <= 250 or new_plan.get("visual_dpi") != dpi:
        raise ValueError("repair must retain the original render DPI")

    routes = {page: Path(f"evidence/page-routes/p{page:03d}.json") for page in selected}
    units = {page: Path(f"page-units/p{page:03d}.md") for page in pages}
    assets = {page: Path(f"assets/page-{page:03d}.png") for page in pages}
    title = Path(routing.book_markdown_filename(source))
    # Finder may rewrite its view preferences while a package is being staged.
    # They are not reader or conversion evidence; the original tree is archived.
    old_files = {rel for rel in _regular_files(root) if rel.name != ".DS_Store"} - {lock.relative_to(root)}
    new_files = {rel for rel in _regular_files(stage) if rel.name != ".DS_Store"}
    added = set(assets.values()) | {"reader" / path for path in assets.values()}
    if (old_files - new_files or added & old_files
            or new_files - old_files != added | ({title} - old_files)):
        raise ValueError("candidate adds or removes files outside the retained image and title paths")
    changed = DERIVED | set(routes.values()) | set(units.values()) | {title}
    for rel in sorted(old_files - changed):
        if audit.digest(root / rel) != audit.digest(stage / rel):
            raise ValueError(f"candidate changes original evidence: {rel}")
    for rel in (Path("index.md"), Path("reader/index.md"), Path("document-temp.md"),
                Path("document-temp.raw.md"), Path("document-temp.pre-heading.md")):
        if rel not in old_files:
            continue
        _check_markdown(root / rel, stage / rel, pages)
    if ((stage / title).read_bytes() != (stage / "reader/index.md").read_bytes()
            or (title in old_files and (root / title).read_bytes() != (root / "reader/index.md").read_bytes())):
        raise ValueError("book title delivery must match the independently verified reader index")

    for page, route_path in routes.items():
        before, after = _route(root, route_path), _route(stage, route_path)
        if page in pages:
            if (before.get("route") != "native-only" or before.get("status") != "passed"
                    or before.get("visual_asset")):
                raise ValueError(f"page {page} is not an unprotected passed native page")
            _check_markdown(root / units[page], stage / units[page], {page}, "../")
            fresh = routing._render_native_source_asset(source, page, dpi, scratch)
            digest = audit.digest(fresh)
            if any(audit.digest(stage / rel) != digest for rel in (assets[page], "reader" / assets[page])):
                raise ValueError(f"page {page} repair does not match a fresh render of the source PDF")
            if (after.pop("visual_asset", None) != assets[page].as_posix()
                    or after.pop("visual_asset_sha256", None) != digest):
                raise ValueError(f"page {page} repair has an invalid route image binding")
            for key in ("visual_asset", "visual_asset_sha256", "page_unit_sha256"):
                before.pop(key, None)
            after.pop("page_unit_sha256", None)
            signals = after.get("signals", {})
            # The recovery signal does not claim sparse text or embedded image
            # objects. The bound old audit and fresh render above are its proof.
            if not any(signals.get(key) is True for key in RETAIN_SIGNALS):
                raise ValueError(f"page {page} lacks a native image retention signal")
            for key in RETAIN_SIGNALS:
                if key not in before.get("signals", {}) and signals.get(key) is True:
                    del signals[key]
        if before != after:
            raise ValueError(f"page {page}: candidate changes an existing routing decision or evidence binding")


def _literal_lines(text: str) -> Counter[str]:
    return Counter(match[0] for match in routing.NATIVE_LIST_LITERAL_LINE.finditer(text))


def _literal_page(page: int, original: str, lines: Counter[str], *, formatted: bool) -> tuple[str, ...]:
    if not lines or _literal_lines(original) != lines:
        raise ValueError(f"page {page}: Markdown list lines do not match the source literals")
    replacement = routing._encode_native_list_literals(original)
    if formatted:
        joined, report = format_markdown_text(replacement)
        joined = joined.rstrip("\n") + replacement[len(replacement.rstrip("\n")):]
        if (report["duplicate_plain_lines_removed"] == 0
                and re.sub(r"\s+", "", replacement) == re.sub(r"\s+", "", joined)):
            return replacement, joined
    return (replacement,)


def _literal_projection(previous: str, repaired: str, *, targets: dict[int, Counter[str]],
                        formatted: bool) -> dict[int, str]:
    def split(text: str) -> tuple[str, list[tuple[int, str, str]]]:
        markers = list(audit.MARKER.finditer(text))
        sections = [(int(marker[1]), marker[0], text[marker.end():end])
                    for marker, end in zip(markers, [m.start() for m in markers[1:]] + [len(text)])]
        return text[:markers[0].start()] if markers else text, sections

    prefix, before = split(previous)
    repaired_prefix, after = split(repaired)
    ids = [page for page, _, _ in before]
    if (prefix != repaired_prefix or len(set(ids)) != len(ids) or not targets.keys() <= set(ids)
            or [(page, marker) for page, marker, _ in before] != [(page, marker) for page, marker, _ in after]):
        raise ValueError("candidate changes Markdown beyond the source literal encoding: page scope differs")
    bound = {}
    for (page, marker, body), (_, _, new_body) in zip(before, after, strict=True):
        if page in targets:
            allowed = _literal_page(page, marker + body, targets[page], formatted=formatted)
            bound[page] = body
        else:
            allowed = (marker + body,)
        if marker + new_body not in allowed:
            raise ValueError(f"page {page}: candidate changes Markdown beyond the source literal encoding")
    return bound


def _check_native_literal(root: Path, stage: Path, source: Path, fingerprint: str, lock: Path) -> None:
    validator = batch.hybrid_validator
    old, old_sha = validator.read_reader_audit(root / validator.READER_AUDIT)
    receipt = audit.read_json(root / validator.READER_VALIDATION)
    pages, unresolved = old.get("selected_pages"), old.get("unverified_no_page_image")
    if (not isinstance(pages, list) or not pages or any(type(page) is not int for page in pages)
            or pages != list(range(1, len(pages) + 1))
            or not isinstance(unresolved, list) or not unresolved
            or any(type(page) is not int for page in unresolved) or unresolved != sorted(set(unresolved))
            or not set(unresolved) <= set(pages)
            or receipt.get("status") != "needs-review" or receipt.get("audit_sha256") != old_sha
            or old.get("source_sha256") != fingerprint or old.get("index_sha256") != audit.digest(root / "index.md")):
        raise ValueError("original audit must bind the unprotected native pages")
    routes = {n: Path(f"evidence/page-routes/p{n:03d}.json") for n in pages}
    units = {page: Path(f"page-units/p{page:03d}.md") for page in unresolved}
    title = Path(routing.book_markdown_filename(source))
    old_files, new_files = _regular_files(root) - {lock.relative_to(root)}, _regular_files(stage)
    if old_files - new_files or new_files - old_files != {title} - old_files:
        raise ValueError("candidate adds or removes files outside the book title path")
    for rel in sorted(old_files - DERIVED - set(routes.values()) - set(units.values()) - {title}):
        if audit.digest(root / rel) != audit.digest(stage / rel):
            raise ValueError(f"candidate changes original evidence: {rel}")
    if ((stage / title).read_bytes() != (stage / "reader/index.md").read_bytes()
            or title in old_files and (root / title).read_bytes() != (root / "reader/index.md").read_bytes()):
        raise ValueError("book title delivery must match the independently verified reader index")

    targets, bindings = {}, {}
    for page, rel_unit in units.items():
        before = _route(root, routes[page])
        if (before.get("route") != "native-only" or before.get("status") != "passed"
                or before.get("visual_asset") or before.get("source_sha256") != fingerprint):
            raise ValueError(f"page {page} is not an unprotected passed native page")
        _, bindings[page] = audit.cached_native(root, before, page, fingerprint, strict=True)
        native = audit.read_json(root / before["native_evidence"])
        # A prior package can already contain some escaped markers. Only
        # unescaped lines still in the original unit are candidates here.
        evidence_lines = _literal_lines(native["text"])
        targets[page] = _literal_lines((root / rel_unit).read_bytes().decode("utf-8"))
        if not targets[page] or not targets[page] <= evidence_lines:
            raise ValueError(f"page {page}: original unit has no matching source literal lines")
        _literal_projection((root / rel_unit).read_bytes().decode("utf-8"),
                            (stage / rel_unit).read_bytes().decode("utf-8"),
                            targets={page: targets[page]}, formatted=False)
    for rel in sorted(({Path("index.md"), Path("reader/index.md"), Path("document-temp.md"),
                        Path("document-temp.raw.md"), Path("document-temp.pre-heading.md")}) & old_files):
        bodies = _literal_projection((root / rel).read_bytes().decode("utf-8"),
                                     (stage / rel).read_bytes().decode("utf-8"), targets=targets,
                                     formatted=rel.name == "index.md")
        if rel == Path("index.md"):
            for page, body in bodies.items():
                records = [row for row in old.get("pages", []) if row.get("page") == page]
                expected = {"reason_code": "unproven-native-final-text-or-reading-order",
                            "route_sha256": audit.digest(root / routes[page]), "body_sha256": audit.sha(body.encode()),
                            "evidence_sha256": bindings[page], "reader_action": "no-reference-unverified"}
                if len(records) != 1 or any(records[0].get(key) != value for key, value in expected.items()):
                    raise ValueError(f"page {page}: original audit does not bind the evidence, route and body")
    for n, rel in routes.items():
        prior, repaired = _route(root, rel), _route(stage, rel)
        if n in units:
            rel_unit = units[n]
            for path, row in ((root, prior), (stage, repaired)):
                if (row.get("page_unit") != rel_unit.as_posix()
                        or row.pop("page_unit_sha256", None) != audit.digest(path / rel_unit)):
                    raise ValueError(f"page {n}: page unit hash mismatch")
        if prior != repaired:
            raise ValueError(f"page {n}: candidate changes an existing routing decision or evidence binding")


def _bind_registered_metadata(root: Path, stage: Path, *, native_literal: bool = False) -> None:
    """Keep original run identity in regenerated metadata, excluding archived raw receipts."""
    old_plan, new_plan = (audit.read_json(p / "plan.json") for p in (root, stage))
    old_layout = old_plan.get("output_layout", {})
    new_layout = new_plan.get("output_layout", {})
    candidate_root = new_layout.get("run_root")
    if (not isinstance(candidate_root, str) or not Path(candidate_root).is_absolute()
            or old_layout.get("run_root") != str(root)
            or not isinstance(old_plan.get("run_id"), str) or not old_plan["run_id"]):
        raise ValueError("repair plan does not identify both original and isolated package roots")

    prefix = str(Path(candidate_root)).rstrip("/")
    if not prefix or prefix == str(root):
        raise ValueError("isolated plan must record a distinct candidate root")

    def rebase(value):
        if isinstance(value, dict):
            return {key: rebase(item) for key, item in value.items()}
        if isinstance(value, list):
            return [rebase(item) for item in value]
        if isinstance(value, str) and (value == prefix or value.startswith(prefix + "/")):
            return str(root) + value[len(prefix):]
        return value

    repaired_plan = {**rebase(new_plan), "run_id": old_plan["run_id"]}
    if native_literal and "local_ocr_jobs" not in old_plan:
        jobs = repaired_plan.get("local_ocr_jobs")
        if type(jobs) is int and 1 <= jobs <= 4:
            del repaired_plan["local_ocr_jobs"]
    if repaired_plan != old_plan:
        raise ValueError("candidate changes the original conversion plan")
    (stage / "plan.json").write_bytes((root / "plan.json").read_bytes())
    for name in ("summary.json", "progress.json", "acceptance.json", "evidence.json"):
        previous = audit.read_json(root / name)
        repaired = rebase(audit.read_json(stage / name))
        if "run_id" in previous:
            repaired["run_id"] = previous["run_id"]
        if "run_root" in previous and (previous["run_root"] != str(root) or repaired.get("run_root") != str(root)):
            raise ValueError(f"cannot bind {name} to its registered package root")
        routing._write_json_atomic(stage / name, repaired)


def _atomic_exchange():
    if sys.platform != "darwin":
        raise OSError("hybrid package repair requires macOS atomic directory exchange")
    exchange = ctypes.CDLL(None, use_errno=True).renamex_np
    exchange.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint)
    exchange.restype = ctypes.c_int

    def swap(left: Path, right: Path) -> None:
        if exchange(os.fsencode(left), os.fsencode(right), 0x02) != 0:  # RENAME_SWAP
            code = ctypes.get_errno()
            raise OSError(code, os.strerror(code), str(left))

    return swap


def publish(root: Path, source: Path, fingerprint: str, candidate: Path, *, replay_jobs: int) -> Path:
    """Called only with the collection locks held; return the preserved original package path."""
    return _publish(root, source, fingerprint, candidate, replay_jobs=replay_jobs, native_literal=False)


def publish_native_literal(root: Path, source: Path, fingerprint: str, candidate: Path, *, replay_jobs: int) -> Path:
    """Publish source-backed Markdown literal escapes under the collection locks."""
    return _publish(root, source, fingerprint, candidate, replay_jobs=replay_jobs, native_literal=True)


def publish_cleanup_restore(root: Path, source: Path, fingerprint: str, candidate: Path, *, replay_jobs: int) -> Path:
    """Publish a receipt-bound reversal of source text cleanup with retained source images."""
    if __package__:
        from . import pdf_hybrid_cleanup_recovery as cleanup
    else:
        import pdf_hybrid_cleanup_recovery as cleanup
    return _publish(root, source, fingerprint, candidate, replay_jobs=replay_jobs, native_literal=False,
                    checked_repair=("cleanup-restore", cleanup.check_staged))


def _publish(root: Path, source: Path, fingerprint: str, candidate: Path, *, replay_jobs: int,
             native_literal: bool,
             checked_repair: tuple[str, Callable[[Path, Path, Path, str, Path, Path], None]] | None = None) -> Path:
    kind = checked_repair[0] if checked_repair else ("native-literal" if native_literal else "retained-render")
    swap = _atomic_exchange()
    if not candidate.is_dir() or candidate.is_relative_to(root) or root.is_relative_to(candidate):
        raise ValueError("candidate must be an isolated package directory")
    if (root / ".pdf-task-locks").is_symlink():
        raise ValueError("the registered package lock directory must not be a symlink")
    total_pages = batch._pdf_page_count(source)

    def strict_check(p: Path) -> None:
        verdict = batch._inspect_final_completion(p, source_path=str(source), source_sha256=fingerprint,
                                                  requested_pages="all", replay_hybrid=True,
                                                  replay_jobs=replay_jobs)
        if (verdict.get("accepted") is not True or verdict.get("full_pdf_coverage") is not True
                or verdict.get("total_pages") != total_pages
                or audit.digest(source) != fingerprint):
            raise ValueError(f"{kind} repair failed independent strict replay: {p}")

    with guard.acquire_task_lock(source=source, source_sha256=fingerprint, output_root=root, pages="all",
                                 entrypoint=f"consolidate_pdf_collection_sources.py:{kind}") as lock:
        files = _regular_files(candidate)
        if any(rel.parts[0] == ".pdf-task-locks" for rel in files):
            raise ValueError("candidate must not contain package task lock records")
        # Reserve enough space even if every page render falls back to copying.
        disk_needed = sum((candidate / rel).stat().st_size for rel in files)
        if batch.disk_guard.free_bytes_at(root.parent) < 2_147_483_648 + disk_needed:
            raise OSError(f"insufficient disk headroom to stage {kind} repair")
        recovery = Path(tempfile.mkdtemp(prefix=f".{kind}-", dir=root.parent))
        staged = recovery / root.name
        carried_lock = staged / lock.relative_to(root)
        swapped = False

        def copy_staged_file(src: str, dst: str) -> None:
            original, target = Path(src), Path(dst)
            relative = original.relative_to(candidate)
            if PAGE_RENDER_PATH.fullmatch(relative.as_posix()) and try_clone_render(original, target):
                shutil.copystat(original, target)
            else:
                shutil.copy2(original, target)

        try:
            shutil.copytree(candidate, staged, symlinks=True, copy_function=copy_staged_file)
            if checked_repair:
                with tempfile.TemporaryDirectory(dir=recovery) as scratch:
                    checked_repair[1](root, staged, source, fingerprint, lock, Path(scratch))
            elif native_literal:
                finder = root / ".DS_Store"
                if finder.is_file() and not finder.is_symlink() and not os.path.lexists(staged / finder.name):
                    shutil.copy2(finder, staged / finder.name)
                _check_native_literal(root, staged, source, fingerprint, lock)
            else:
                with tempfile.TemporaryDirectory(dir=recovery) as scratch:
                    _check_image_only(root, staged, source, lock, Path(scratch))
            _bind_registered_metadata(root, staged, native_literal=native_literal)
            strict_check(staged)
            carried_lock.parent.mkdir(exist_ok=True)
            os.link(lock, carried_lock)  # Both names hold the same live lock during exchange.
            swap(root, staged)
            swapped = True
            try:
                strict_check(root)
            except BaseException:
                swap(root, staged)
                swapped = False
                raise
        finally:
            if swapped:
                carried_lock.unlink(missing_ok=True)
            else:
                shutil.rmtree(recovery)
        return staged
