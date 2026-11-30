"""Verify exact reversal of a historical page-unit cleanup against the live PDF."""
from __future__ import annotations

import hashlib
from pathlib import Path
import re
import subprocess

if __package__:
    from . import lan_markdown_heading_repair as heading
    from . import pdf_hybrid_visual_audit as audit, run_pdf_batches as routing
else:
    import lan_markdown_heading_repair as heading
    import pdf_hybrid_visual_audit as audit
    import run_pdf_batches as routing


RECEIPT = Path("reports/page-markdown-noise-cleanup.apply.json")


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def verify_restored_unit(source: Path, page: int, original: bytes, restored: bytes, receipt: dict) -> None:
    """Accept only byte-for-byte restoration of a contiguous discovered template in the source."""
    filename = f"p{page:03d}.md"
    if (receipt.get("contract") != "page-markdown-noise-cleanup" or receipt.get("mode") != "apply"
            or receipt.get("status") != "passed" or page not in receipt.get("selected_pages", [])):
        raise ValueError(f"page {page}: missing original successful cleanup receipt")
    rows = [row for row in receipt.get("files", []) if row.get("page") == page]
    if (len(rows) != 1 or rows[0].get("file") != filename or rows[0].get("changed") is not True
            or rows[0].get("input_sha256") != _digest(restored) or rows[0].get("output_sha256") != _digest(original)):
        raise ValueError(f"page {page}: restoration does not bind the original cleanup hashes")

    deletions = rows[0].get("deletions", [])
    positions = [deletion.get("line") for deletion in deletions]
    if (not positions or any(type(i) is not int for i in positions) or positions[0] < 1
            or positions != list(range(positions[0], positions[0] + len(positions)))):
        raise ValueError(f"page {page}: invalid original cleanup line positions")
    lines = restored.splitlines(keepends=True)
    if positions[-1] > len(lines):
        raise ValueError(f"page {page}: original cleanup line positions exceed the page")
    literal = []
    for deletion, position in zip(deletions, positions, strict=True):
        line = lines[position - 1]
        raw = line.rstrip(b"\r\n").decode("utf-8")
        if (deletion.get("kind") != "header-template" or deletion.get("file") != filename
                or not re.fullmatch(r"auto-[0-9a-f]{12}", deletion.get("rule_id", ""))
                or deletion.get("line_sha256") != _digest(line) or deletion.get("raw") != raw or not raw.strip()):
            raise ValueError(f"page {page}: restored bytes do not match the discovered template receipt")
        literal.append(raw.strip())
    if b"".join(lines[:positions[0] - 1] + lines[positions[-1]:]) != original:
        raise ValueError(f"page {page}: restoration changes bytes other than the recorded deletions")

    result = subprocess.run(["pdftotext", "-layout", "-f", str(page), "-l", str(page), str(source), "-"],
                            capture_output=True, timeout=30, check=True)
    layout = [line.strip() for line in result.stdout.decode("utf-8").splitlines() if line.strip()]
    matches = sum(layout[i:i + len(literal)] == literal for i in range(len(layout) - len(literal) + 1))
    if result.stderr or matches != 1:
        raise ValueError(f"page {page}: restored lines do not have a unique ordered match in the live source page")


def check_staged(root: Path, stage: Path, source: Path, fingerprint: str, lock: Path, scratch: Path) -> None:
    """Bind a staged repair to the original package before a strict atomic exchange."""
    if __package__:
        from . import pdf_hybrid_retained_render_recovery as recovery
    else:
        import pdf_hybrid_retained_render_recovery as recovery

    validator = routing.hybrid_validator
    old_audit, old_sha = validator.read_reader_audit(root / validator.READER_AUDIT)
    old_reader = audit.read_json(root / validator.READER_VALIDATION)
    pages = old_audit.get("selected_pages")
    if (not isinstance(pages, list) or not pages or pages != list(range(1, len(pages) + 1))
            or old_reader.get("status") != "needs-review" or old_reader.get("audit_sha256") != old_sha
            or old_audit.get("source_sha256") != fingerprint
            or old_audit.get("index_sha256") != audit.digest(root / "index.md")):
        raise ValueError("original audit does not bind a complete all-page review package")

    present = recovery._regular_files(root) - {lock.relative_to(root)}
    candidate = recovery._regular_files(stage)
    add = candidate - present
    image_pages = {int(match[1]) for path in add if (match := re.fullmatch(r"assets/page-(\d+)\.png", path.as_posix()))}
    proof = validator.READER_BLANK_PROOF
    new_images = {Path(f"assets/page-{n:03d}.png") for n in image_pages}
    expected_add = new_images | {"reader" / rel for rel in new_images} | ({proof} - present)
    if (present - candidate or proof in present or add != expected_add or not image_pages
            or not image_pages <= set(old_audit.get("unverified_no_page_image", []))):
        raise ValueError("candidate changes files outside source images and new blank-page evidence")

    units = {n: Path(f"page-units/p{n:03d}.md") for n in pages}
    routes = {n: Path(f"evidence/page-routes/p{n:03d}.json") for n in pages}
    touched = {n for n, rel in units.items() if audit.digest(root / rel) != audit.digest(stage / rel)}
    restored = touched - image_pages
    if not image_pages < touched or len(touched) > 16:
        raise ValueError("repair requires a bounded set of source image additions and cleanup reversals")

    new_audit, _ = validator.read_reader_audit(stage / validator.READER_AUDIT)
    pending_blank = set(new_audit.get("unverified_no_page_image", []))
    original_unprotected = set(old_audit["unverified_no_page_image"])
    if (new_audit.get("version") != old_audit.get("version")
            or not original_unprotected - touched <= pending_blank <= original_unprotected - image_pages):
        raise ValueError("new blank proof must cover exactly the remaining unprotected pages in the original audit")
    next_reader = audit.read_json(stage / validator.READER_VALIDATION)
    old_review = {row["page"]: row["decision"] for row in old_reader["unresolved_pages"]}
    new_review = {row["page"]: row["decision"] for row in next_reader["unresolved_pages"]}
    if (next_reader.get("public_delivery") is not False or not new_review
            or any(old_review.get(page) != decision for page, decision in new_review.items())
            or not old_review.keys() - new_review.keys() <= restored):
        raise ValueError("candidate changes semantic review outside the restored text pages")

    # Retain every original non-derived file as well as the pre-cleanup Markdown.
    derived = recovery.DERIVED - {Path("document-temp.raw.md"), Path("reports/page-completion.json")}
    for rel in sorted(present - derived - set(routes.values()) - {units[n] for n in touched}):
        if audit.digest(root / rel) != audit.digest(stage / rel):
            raise ValueError(f"candidate changes original evidence: {rel}")

    dpi = audit.read_json(root / "plan.json").get("visual_dpi")
    if type(dpi) is not int or not 200 <= dpi <= 250 or audit.read_json(stage / "plan.json").get("visual_dpi") != dpi:
        raise ValueError("repair must retain the original render DPI")
    receipt = audit.read_json(root / RECEIPT)
    for n, rel in routes.items():
        before, after = recovery._route(root, rel), recovery._route(stage, rel)
        unit = units[n]
        if n in touched:
            for pkg, row in ((root, before), (stage, after)):
                if (row.get("page") != n or row.get("status") != "passed" or row.get("source_sha256") != fingerprint
                        or row.get("page_unit") != unit.as_posix()
                        or row.pop("page_unit_sha256", None) != audit.digest(pkg / unit)):
                    raise ValueError(f"page {n}: page unit evidence is not bound to the same source")
            if n in restored:
                verify_restored_unit(source, n, (root / unit).read_bytes(), (stage / unit).read_bytes(), receipt)
            else:
                image = Path(f"assets/page-{n:03d}.png")
                if before.get("route") != "native-only" or before.get("visual_asset"):
                    raise ValueError(f"page {n}: existing primary route cannot be changed")
                recovery._check_markdown(root / unit, stage / unit, {n}, "../")
                digest = audit.digest(routing._render_native_source_asset(source, n, dpi, scratch))
                if (after.pop("visual_asset", None) != image.as_posix()
                        or after.pop("visual_asset_sha256", None) != digest
                        or any(audit.digest(stage / rel) != digest for rel in (image, "reader" / image))):
                    raise ValueError(f"page {n}: retained image is not a fresh render of the source")
                before.pop("visual_asset", None)
                before.pop("visual_asset_sha256", None)
                signals = after.get("signals", {})
                new_signals = [key for key in recovery.RETAIN_SIGNALS if key not in before.get("signals", {})
                               and signals.get(key) is True]
                if len(new_signals) != 1:
                    raise ValueError(f"page {n}: expected one native image retention signal")
                del signals[new_signals[0]]
        if before != after:
            raise ValueError(f"page {n}: candidate changes route or another evidence binding")

    merged = routing._merge_page_units(stage / "page-units", pages)
    for name in ("document-temp.md", "document-temp.pre-heading.md"):
        if (stage / name).read_text(encoding="utf-8") != merged:
            raise ValueError(f"{name}: candidate differs from the deterministic page-unit merge")
    candidate_index = (stage / "index.md").read_bytes()
    # Regenerate in the isolated staging package, bypassing the stored heading receipt.
    (stage / "reports/heading-repair.json").unlink()
    result = heading.run_heading_repair(run_root=stage, use_model=False)
    if result["status"] != "passed" or (stage / "index.md").read_bytes() != candidate_index:
        raise ValueError("candidate index differs from the deterministic no-model projection")
    engineering = validator.validate_engineering_package(stage, source)
    if engineering["status"] != "passed":
        raise ValueError("repaired engineering package failed its independent validator")
    routing._write_json_atomic(stage / "reports/validation-result.json", engineering)
    title = stage / routing.book_markdown_filename(source)
    if not title.exists():
        title.write_bytes((stage / "reader/index.md").read_bytes())
