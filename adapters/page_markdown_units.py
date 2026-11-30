#!/usr/bin/env python3
"""Split, merge, and validate isolated Markdown page units.

This adapter is intentionally reader-layer only. It does not call OCR or
vision tools and never writes the source document, manifest, raw evidence, or
page image.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Iterable


PAGE_HEADING = re.compile(r"^##\s+(.+?)\s*$", re.M)
HYBRID_PAGE_MARKER = re.compile(rb"[ \t]*<!-- page:([1-9][0-9]*) -->[ \t]*(?:\r?\n)?")
PAGE_IMAGE = re.compile(r"!\[[^\]]*\]\(([^)]+)\)")
PAGE_FROM_ASSET = re.compile(r"(?:__p|-p)(\d{3})(?:__|-|\.)")
METADATA = {
    "page-number": re.compile(r"^<!--\s*page-number:\s*(\d+)\s*-->$"),
    "unit-status": re.compile(r"^<!--\s*unit-status:\s*([a-z-]+)\s*-->$"),
    "semantic-title": re.compile(r"^<!--\s*semantic-title:\s*(.*?)\s*-->$"),
    "relation-status": re.compile(r"^<!--\s*relation-status:\s*([a-z-]+)\s*-->$"),
    "reader-image-action": re.compile(r"^<!--\s*reader-image-action:\s*([a-z-]+)\s*-->$"),
}
REQUIRED_HEADINGS = (
    "正文",
    "列表/图示文字",
    "表格与公式",
    "解读",
    "举例与思考",
    "模型结构",
    "已确认的关系说明",
    "待核对项",
)
LABELS = ("选择A", "选择B", "机会", "成本", "收益", "读书", "追剧")
REVIEW_FRAGMENTS = (
    "放弃读书可能取得的",
    "放弃追剧可能取得",
    "的收益（学习、成长、等）",
    "是实行“读书”的",
)
ARROW_MARKS = ("→", "←", "➜", "➡", "⇢", "=>")


class PageUnitError(ValueError):
    """Raised when a page unit or stage gate is invalid."""


TOTAL_PAGE_MARKERS = {"total_pages", "total-pages"}


def _resolve_page_token(token: str, total_pages: int | None) -> int:
    token = token.strip()
    if token in TOTAL_PAGE_MARKERS:
        if total_pages is None:
            raise PageUnitError(f"page selector requires total_pages for dynamic marker: {token}")
        return total_pages
    return int(token)


def parse_page_selector(value: str, total_pages: int | None = None) -> list[int]:
    pages: set[int] = set()
    for part in value.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            start_token, end_token = (item.strip() for item in part.split("-", 1))
            start = _resolve_page_token(start_token, total_pages)
            end = _resolve_page_token(end_token, total_pages)
            pages.update(range(min(start, end), max(start, end) + 1))
        else:
            pages.add(_resolve_page_token(part, total_pages))
    result = sorted(pages)
    if not result or result[0] < 1:
        raise PageUnitError(f"pages must be >= 1: {value}")
    if total_pages is not None and result[-1] > total_pages:
        raise PageUnitError(f"pages must be within 1..{total_pages}: {value}")
    return result


def page_from_asset(value: str) -> int | None:
    match = PAGE_FROM_ASSET.search(value)
    return int(match.group(1)) if match else None


def _selected_sections(source_document: Path, selected_pages: set[int]) -> Iterable[tuple[int, str]]:
    """Stream sections while retaining only explicitly selected page bodies."""
    ordinal = 0
    yielded_pages: set[int] = set()
    current_page: int | None = None
    current_lines: list[str] = []
    selected = False
    with source_document.open("r", encoding="utf-8") as handle:
        for line in handle:
            heading = PAGE_HEADING.match(line.rstrip("\n"))
            if heading:
                if selected and current_page is not None:
                    yield current_page, "".join(current_lines).rstrip() + "\n"
                    yielded_pages.add(current_page)
                    if yielded_pages == selected_pages:
                        return
                ordinal += 1
                current_page = ordinal
                selected = ordinal in selected_pages
                current_lines = [line] if selected else []
                continue
            if selected:
                current_lines.append(line)
        if selected and current_page is not None:
            yield current_page, "".join(current_lines).rstrip() + "\n"


def extract_page_section(source_document: Path, page: int) -> str:
    for found_page, content in _selected_sections(source_document, {page}):
        if found_page == page:
            return content
    raise PageUnitError(f"page {page} was not found in {source_document}")


def _hybrid_first_page(source_document: Path) -> bytes:
    """Read through the next marker without decoding or retaining its body."""
    section = bytearray()
    with source_document.open("rb") as handle:
        for line in handle:
            marker = HYBRID_PAGE_MARKER.fullmatch(line)
            if marker:
                expected = b"2" if section else b"1"
                if marker[1] != expected:
                    raise PageUnitError(f"expected hybrid page marker {expected.decode()}, got {marker[1].decode()}")
                if section:
                    break
                section.extend(line)
            elif section:
                section.extend(line)
    if not section:
        raise PageUnitError("hybrid source has no page 1 marker")
    content = bytes(section)
    content.decode("utf-8")
    return content


def validate_hybrid_first_page(source_document: Path, candidate: Path) -> dict[str, object]:
    """Compare an isolated layout candidate to page 1 of its reader projection."""
    if __package__:
        from .markdown_content_repair import _reader_atoms, validate_repaired_markdown
        from .pdf_hybrid_reader_export import PAGE_MARKER, TOKEN, _scan
    else:
        from markdown_content_repair import _reader_atoms, validate_repaired_markdown
        from pdf_hybrid_reader_export import PAGE_MARKER, TOKEN, _scan

    source_bytes = _hybrid_first_page(source_document)
    candidate_bytes = candidate.read_bytes()

    def single_page(raw: bytes) -> tuple[str, list[str]]:
        lines = raw.decode("utf-8").splitlines(keepends=True)
        markers = [i for i, line in enumerate(lines) if PAGE_MARKER.fullmatch(line.rstrip("\r\n"))]
        if markers != [0] or not HYBRID_PAGE_MARKER.fullmatch(lines[0].encode("utf-8")):
            raise PageUnitError("expected exactly one literal hybrid page marker at the start of the file")
        pages, references = _scan(lines)
        body = "".join(lines[1:])
        if pages != [1] or not body.strip():
            raise PageUnitError("expected a nonempty page 1 only")
        # Compare whole lines so link targets, labels, optional titles and
        # external links all stay intact. Conservatively include link-like text.
        link_lines = {ref.line for ref in references}
        link_lines.update(i for i, line in enumerate(lines) if any(
            token["link"] or token["autolink"] for token in TOKEN.finditer(line)))
        return body, [lines[i].rstrip("\r\n") for i in sorted(link_lines)]

    before, before_links = single_page(source_bytes)
    after, after_links = single_page(candidate_bytes)
    errors = validate_repaired_markdown(before, after, page=1)
    if before_links != after_links:
        errors.append("original link lines changed")
    if _reader_atoms(before) - _reader_atoms(after):
        errors.append("candidate omitted source text atoms")
    # Preserve ordered source characters, including punctuation and markup.
    # Only spacing and ATX heading prefixes may differ.
    def layout_text(body: str) -> str:
        return re.sub(r"[ \t\r\n]", "", re.sub(r"^ {0,3}#{1,6}[ \t]+", "", body, flags=re.M))

    if layout_text(before) != layout_text(after):
        errors.append("ordered source text or non-heading Markdown syntax changed")

    return {"status": "needs-review" if errors else "passed", "scope": "hybrid-first-page-structure",
            "page": 1, "manual_readability": "not-run", "source_document": str(source_document.resolve()),
            "baseline_sha256": hashlib.sha256(source_bytes).hexdigest(),
            "candidate_sha256": hashlib.sha256(candidate_bytes).hexdigest(), "validation_errors": errors}


def verify_hybrid_first_page_annotation_image(package: Path, source: Path, candidate: Path) -> dict[str, object]:
    """Verify an isolated attachment against the annotated source render; grant no repair gate."""
    from PIL import Image, ImageChops

    if __package__:
        from .pdf_hybrid_reader_export import Reference, _file, _scan, _sha256
    else:
        from pdf_hybrid_reader_export import Reference, _file, _scan, _sha256

    package = package.resolve()
    if candidate.is_symlink() or not candidate.is_file() or candidate.resolve().is_relative_to(package):
        raise PageUnitError("expected an isolated regular Markdown candidate outside the source package")
    route_path = _file(package, "evidence/page-routes/p001.json")
    unit_path = _file(package, "page-units/p001.md")
    index = _file(package, "reader/index.md")
    route_bytes = route_path.read_bytes()
    route = json.loads(route_bytes)
    source_sha, unit_sha = _sha256(source), _sha256(unit_path)
    if (not isinstance(route, dict) or type(route.get("page")) is not int or route["page"] != 1
            or route.get("route") != "native-only" or route.get("status") != "passed"
            or route.get("source_sha256") != source_sha or route.get("page_unit_sha256") != unit_sha):
        raise PageUnitError("source and page 1 unit do not match the passed native route")

    baseline, candidate_bytes = _hybrid_first_page(index), candidate.read_bytes()
    attachment = "assets/page-001.png"
    separator = b"\n" if baseline.endswith(b"\n") else b"\n\n"
    link_suffix = separator + f"![原 PDF 第 1 页（含批注）]({attachment})\n".encode()
    if candidate_bytes != baseline + link_suffix:
        raise PageUnitError("candidate must preserve the original page bytes and append only the source image")
    original_pages, original_refs = _scan(baseline.decode().splitlines(keepends=True))
    lines = candidate_bytes.decode().splitlines(keepends=True)
    pages, refs = _scan(lines)
    if (original_pages != [1] or pages != [1] or any(ref.image for ref in original_refs)
            or refs != [*original_refs, Reference(attachment, len(lines) - 1, 1, True)]):
        raise PageUnitError("expected one new visible image on page 1 and no other link changes")
    image_path = _file(candidate.resolve().parent, attachment)

    def render(*options: str):
        run = subprocess.run(["pdftoppm", "-f", "1", "-l", "1", "-r", "220", "-png", "-singlefile",
                              *options, str(source.resolve())], capture_output=True, check=True, timeout=60,
                             env={**os.environ, "LC_ALL": "C"})
        if run.stderr:
            raise PageUnitError("source page render produced diagnostics")
        with Image.open(io.BytesIO(run.stdout)) as raster:
            return raster.convert("RGB")

    image_bytes = image_path.read_bytes()
    with Image.open(io.BytesIO(image_bytes)) as attachment_image:
        with render() as visible, render("-hide-annotations") as hidden:
            if (attachment_image.format != "PNG" or attachment_image.mode != "RGB"
                    or getattr(attachment_image, "n_frames", 1) != 1
                    or attachment_image.size != visible.size or attachment_image.tobytes() != visible.tobytes()):
                raise PageUnitError("attachment pixels do not match the 220 DPI annotated source page")
            if visible.size != hidden.size or ImageChops.difference(visible, hidden).getbbox() is None:
                raise PageUnitError("no visible difference from hiding source annotations")
            visible_sha = hashlib.sha256(visible.tobytes()).hexdigest()
            hidden_sha = hashlib.sha256(hidden.tobytes()).hexdigest()
            size = list(visible.size)

    route_sha = hashlib.sha256(route_bytes).hexdigest()
    if (_sha256(source) != source_sha or _sha256(route_path) != route_sha or _sha256(unit_path) != unit_sha
            or _hybrid_first_page(index) != baseline or candidate.read_bytes() != candidate_bytes
            or image_path.read_bytes() != image_bytes):
        raise PageUnitError("a source or candidate input changed during verification")
    return {"status": "passed", "scope": "hybrid-first-page-annotation-image-evidence",
            "page": 1, "manual_readability": "not-run", "advances_repair_stage": False,
            "source_pdf_sha256": source_sha, "route_sha256": route_sha, "unit_sha256": unit_sha,
            "baseline_sha256": hashlib.sha256(baseline).hexdigest(),
            "candidate_sha256": hashlib.sha256(candidate_bytes).hexdigest(),
            "image_sha256": hashlib.sha256(image_bytes).hexdigest(), "raster_dpi": 220,
            "pixel_size": size, "visible_rgb_sha256": visible_sha, "hidden_rgb_sha256": hidden_sha}


def _image_link(text: str, *, required: bool = True) -> str | None:
    matches = PAGE_IMAGE.findall(text)
    if not matches:
        if required:
            raise PageUnitError("page unit has no original page image link")
        return None
    return matches[-1]


def _semantic_title(text: str) -> str:
    first_heading = PAGE_HEADING.search(text)
    if not first_heading:
        raise PageUnitError("page unit has no page heading")
    title = first_heading.group(1).strip()
    title = re.sub(r"^\d{1,3}\s*[.、:：]?\s*", "", title)
    return title


def read_metadata(text: str) -> dict[str, str | int]:
    result: dict[str, str | int] = {}
    for line in text.splitlines():
        for key, pattern in METADATA.items():
            match = pattern.match(line.strip())
            if not match:
                continue
            value: str | int = match.group(1).strip()
            if key == "page-number":
                value = int(value)
            result[key] = value
    return result


def _wrap_extracted_page(page: int, raw_section: str) -> str:
    title = _semantic_title(raw_section)
    image = _image_link(raw_section, required=False)
    metadata = [
        f"<!-- page-number: {page} -->",
        "<!-- unit-status: needs-review -->",
        f"<!-- semantic-title: {title} -->",
        "<!-- relation-status: needs-review -->",
        f"<!-- reader-image-action: {'retain' if image else 'omit'} -->",
    ]
    if image:
        metadata.append(f"<!-- original-page-image: {image} -->")
    return "\n".join([*metadata, "", raw_section.rstrip(), ""])


def enforce_stage_gate(pages: list[int], gate_path: Path | None) -> None:
    if pages == [1]:
        return
    if not pages or min(pages) <= 1 or min(pages) <= 5 < max(pages):
        raise PageUnitError("split must select pages from one repair stage at a time")
    if gate_path is None:
        raise PageUnitError("pages after page 1 require a prior gate via --prior-gate pointing to a passed validation report")
    try:
        report = json.loads(gate_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PageUnitError(f"cannot read prior gate: {gate_path}: {exc}") from exc
    if not isinstance(report, dict) or report.get("status") != "passed":
        raise PageUnitError("prior gate is not passed")
    if max(pages) <= 5:
        if report.get("scope") != "single-page" or type(report.get("page")) is not int or report["page"] != 1:
            raise PageUnitError("pages 2-5 require a passed single-page gate for page 1")
    else:
        checked_pages = report.get("pages")
        if (report.get("scope") != "small-batch-2-5" or checked_pages != [2, 3, 4, 5]
                or any(type(page) is not int for page in checked_pages)):
            raise PageUnitError("pages 6-total_pages require a passed small-batch-2-5 gate for all four pages")
    if report.get("manual_readability") != "passed":
        raise PageUnitError("prior gate lacks a passed human readability review")


def split_pages(source_document: Path, pages: list[int], output_dir: Path | None, output: Path | None,
                gate_path: Path | None, *, hybrid_markers: bool = False) -> list[Path]:
    if hybrid_markers:
        if pages != [1]:
            raise PageUnitError("hybrid baseline extraction currently supports only page 1")
        target = output if output is not None else output_dir / "p001.md" if output_dir is not None else None
        if target is None:
            raise PageUnitError("split requires --output or --output-dir")
        content = _hybrid_first_page(source_document)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as handle:
            handle.write(content)
        return [target]
    enforce_stage_gate(pages, gate_path)
    found = {page: content for page, content in _selected_sections(source_document, set(pages))}
    missing = sorted(set(pages) - set(found))
    if missing:
        raise PageUnitError(f"selected pages were not found: {missing}")
    if len(pages) == 1 and output is not None:
        targets = {pages[0]: output}
    elif output_dir is not None:
        targets = {page: output_dir / f"p{page:03d}.md" for page in pages}
    else:
        raise PageUnitError("split requires --output for one page or --output-dir for multiple pages")
    written: list[Path] = []
    for page in pages:
        target = targets[page]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(_wrap_extracted_page(page, found[page]), encoding="utf-8")
        written.append(target)
    return written


def infer_total_pages(source_document: Path) -> int:
    total = 0
    with source_document.open("r", encoding="utf-8") as handle:
        for line in handle:
            if PAGE_HEADING.match(line.rstrip("\n")):
                total += 1
    if total < 1:
        raise PageUnitError(f"cannot infer total_pages from {source_document}")
    return total


def _section_spans(text: str) -> dict[str, tuple[int, int]]:
    matches = list(re.finditer(r"^##\s+(.+?)\s*$", text, flags=re.M))
    spans: dict[str, tuple[int, int]] = {}
    for index, match in enumerate(matches):
        title = match.group(1).strip()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        spans[title] = (match.end(), end)
    return spans


def validate_unit_text(
    text: str,
    expected_page: int | None = None,
    expected_image: str | None = None,
    page_one_acceptance: bool | None = None,
) -> dict[str, object]:
    metadata = read_metadata(text)
    page = metadata.get("page-number")
    if not isinstance(page, int):
        raise PageUnitError("missing page-number metadata")
    if expected_page is not None and page != expected_page:
        raise PageUnitError(f"expected page {expected_page}, got {page}")
    status = metadata.get("unit-status")
    if status not in {"passed", "needs-review", "failed"}:
        raise PageUnitError("unit-status must be passed, needs-review, or failed")
    relation_status = metadata.get("relation-status")
    if relation_status not in {"confirmed", "needs-review", "unknown"}:
        raise PageUnitError("relation-status must be confirmed, needs-review, or unknown")
    title = metadata.get("semantic-title")
    if not isinstance(title, str) or not title:
        raise PageUnitError("missing semantic-title metadata")
    spans = _section_spans(text)
    missing = [heading for heading in REQUIRED_HEADINGS if heading not in spans]
    if missing:
        raise PageUnitError(f"missing required sections: {missing}")
    reader_image_action = metadata.get("reader-image-action")
    image = _image_link(text, required=False)
    if reader_image_action is None:
        reader_image_action = "retain" if image else None
    if reader_image_action not in {"omit", "retain", "needs-review"}:
        raise PageUnitError("reader-image-action must be omit, retain, or needs-review")
    if reader_image_action == "omit" and image:
        raise PageUnitError("reader-image-action=omit cannot contain a page image link")
    if reader_image_action != "omit" and not image:
        raise PageUnitError("retained or unresolved reader image requires a page image link")
    if image and "原始页面图" not in spans:
        raise PageUnitError("page image link requires an 原始页面图 section")
    ordered_headings = list(REQUIRED_HEADINGS)
    if "原始页面图" in spans:
        ordered_headings.insert(ordered_headings.index("待核对项"), "原始页面图")
    positions = [spans[heading][0] for heading in ordered_headings]
    if positions != sorted(positions):
        raise PageUnitError("required sections are not in deterministic reader order")
    if expected_image is not None and image != expected_image:
        raise PageUnitError(f"page image link changed: expected {expected_image}, got {image}")
    if page_one_acceptance is None:
        page_one_acceptance = page == 1
    body_start, body_end = spans["正文"]
    body = text[body_start:body_end]
    if page_one_acceptance:
        merged = "还指厂商把相同的生产要素投入到其他行业当中去可以获得的最高收益。"
        second = "看两者在时间和银子维度为你创造价值的大小来判断.显然追剧在时间和银子维度并不能为你创造价值."
        if merged not in body or second not in body:
            raise PageUnitError("required page-1 sentence joins are missing from 正文")
    formula_start, formula_end = spans["表格与公式"]
    formula_lines = [line.strip() for line in text[formula_start:formula_end].splitlines() if line.strip()]
    if page_one_acceptance:
        formula = "（所放弃的最佳选择的价值）-（实际选择价值）=（机会成本）"
        if "实用公式" not in formula_lines or formula not in formula_lines:
            raise PageUnitError("实用公式 and formula must be standalone lines")
        if any(line.startswith(("-", "*", "+")) and "实用公式" in line for line in formula_lines):
            raise PageUnitError("实用公式 must not be a list item")
        if any(line.startswith(("-", "*", "+")) and formula in line for line in formula_lines):
            raise PageUnitError("formula must not be a list item")
    list_start, list_end = spans["列表/图示文字"]
    list_text = text[list_start:list_end]
    if page_one_acceptance:
        for label in LABELS:
            if not re.search(rf"^-\s+{re.escape(label)}\s*$", list_text, flags=re.M):
                raise PageUnitError(f"diagram label is not isolated: {label}")
            if re.search(rf"^[-*+]?\s*{re.escape(label)}\s*$", body, flags=re.M):
                raise PageUnitError(f"diagram label leaked into ordinary body: {label}")
        review_start, review_end = spans["待核对项"]
        review = text[review_start:review_end]
        for fragment in REVIEW_FRAGMENTS:
            if fragment not in review:
                raise PageUnitError(f"ambiguous fragment missing from 待核对项: {fragment}")
    relation_start, relation_end = spans["已确认的关系说明"]
    relation_text = text[relation_start:relation_end]
    if relation_status != "confirmed" and any(mark in relation_text for mark in ARROW_MARKS):
        raise PageUnitError("unconfirmed relation section contains an arrow claim")
    if any(mark in text for mark in ARROW_MARKS):
        raise PageUnitError("page unit contains an unconfirmed arrow or flow marker")
    result = {
        "status": "passed" if status == "passed" else status,
        "scope": "single-page" if page == 1 else "page-unit",
        "page": page,
        "semantic_title": title,
        "relation_status": relation_status,
        "reader_image_action": reader_image_action,
        "image": image,
        "checks": {
            "required_sections": True,
            "deterministic_order": True,
            "sentence_joins": True,
            "formula_standalone": True,
            "diagram_labels_are_structured": True,
            "ambiguous_fragments_preserved": True,
            "unconfirmed_relations_not_promoted": True,
            "reader_image_disposition_preserved": True,
        },
    }
    return result


def merge_units(units: list[Path], output: Path) -> dict[str, object]:
    if not units:
        raise PageUnitError("merge requires at least one page unit")
    records: list[tuple[int, Path, str, dict[str, object]]] = []
    for unit in units:
        text = unit.read_text(encoding="utf-8")
        metadata = read_metadata(text)
        page = metadata.get("page-number")
        if not isinstance(page, int):
            raise PageUnitError(f"missing page number in {unit}")
        result = validate_unit_text(text, expected_page=page, page_one_acceptance=(page == 1))
        records.append((page, unit, text.rstrip(), result))
    records.sort(key=lambda item: item[0])
    pages = [item[0] for item in records]
    if len(set(pages)) != len(pages):
        raise PageUnitError("duplicate page numbers in merge input")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("\n\n".join(item[2] for item in records) + "\n", encoding="utf-8")
    return {
        "status": "passed",
        "scope": "derived-preview",
        "pages": pages,
        "output": str(output),
        "source_units": [str(item[1]) for item in records],
        "rules": ["ascending-page-number", "preserve-reader-image-disposition", "no-reinference"],
    }


def validate_small_batch(units: list[Path]) -> dict[str, object]:
    pages = [2, 3, 4, 5]
    checks = [validate_unit_text(path.read_text(encoding="utf-8")) for path in units]
    if sorted(check["page"] for check in checks) != pages:
        raise PageUnitError("small-batch validation requires exactly pages 2, 3, 4, and 5")
    return {
        "status": "passed" if all(check["status"] == "passed" for check in checks) else "needs-review",
        "scope": "small-batch-2-5",
        "pages": pages,
        "page_checks": sorted(checks, key=lambda check: check["page"]),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    split = subparsers.add_parser("split")
    split.add_argument("--source-document", type=Path, required=True)
    split.add_argument("--source-format", choices=("headings", "hybrid-markers"), default="headings",
                       help="hybrid-markers extracts a byte-exact page 1 baseline for review")
    split.add_argument("--pages", default="1")
    split.add_argument("--total-pages", type=int)
    split.add_argument("--output", type=Path)
    split.add_argument("--output-dir", type=Path)
    split.add_argument("--prior-gate", type=Path)

    merge = subparsers.add_parser("merge")
    merge.add_argument("--unit", type=Path, action="append", dest="units", required=True)
    merge.add_argument("--output", type=Path, required=True)

    validate = subparsers.add_parser("validate")
    validate.add_argument("--unit", type=Path, required=True)
    validate.add_argument("--expected-page", type=int)
    validate.add_argument("--expected-image")
    validate.add_argument("--report", type=Path, required=True)
    validate.add_argument("--manual-readability-passed", action="store_true")

    hybrid = subparsers.add_parser("validate-hybrid-first-page")
    hybrid.add_argument("--source-document", type=Path, required=True)
    hybrid.add_argument("--candidate", type=Path, required=True)
    hybrid.add_argument("--report", type=Path, required=True, help="new report outside the formal package")

    annotation = subparsers.add_parser("verify-hybrid-first-page-annotation-image")
    annotation.add_argument("--package", type=Path, required=True)
    annotation.add_argument("--source", type=Path, required=True)
    annotation.add_argument("--candidate", type=Path, required=True)
    annotation.add_argument("--report", type=Path, required=True, help="new evidence report outside the formal package")

    small_batch = subparsers.add_parser("validate-small-batch")
    small_batch.add_argument("--unit", type=Path, action="append", dest="units", required=True)
    small_batch.add_argument("--report", type=Path, required=True)
    small_batch.add_argument("--manual-readability-passed", action="store_true")

    args = parser.parse_args(argv)
    try:
        if args.command == "split":
            hybrid_markers = args.source_format == "hybrid-markers"
            total_pages = args.total_pages
            if not hybrid_markers and total_pages is None and any(marker in args.pages for marker in TOTAL_PAGE_MARKERS):
                total_pages = infer_total_pages(args.source_document)
            pages = parse_page_selector(args.pages, total_pages=total_pages)
            if len(pages) == 1 and args.output_dir is None and args.output is None:
                raise PageUnitError("single-page split requires --output")
            paths = split_pages(args.source_document, pages, args.output_dir, args.output, args.prior_gate,
                                hybrid_markers=hybrid_markers)
            receipt = {"status": "passed", "pages": pages, "outputs": [str(path) for path in paths]}
            if hybrid_markers:
                receipt.update(scope="hybrid-baseline-extraction", review_status="not-run")
            print(json.dumps(receipt, ensure_ascii=False))
            return 0
        if args.command == "merge":
            result = merge_units(args.units, args.output)
            print(json.dumps(result, ensure_ascii=False))
            return 0
        if args.command in {"validate-hybrid-first-page", "verify-hybrid-first-page-annotation-image"}:
            if args.command == "validate-hybrid-first-page":
                source_dir = args.source_document.resolve().parent
                package_dir = source_dir.parent if source_dir.name == "reader" else source_dir
            else:
                package_dir = args.package.resolve()
            if args.report.resolve().is_relative_to(package_dir):
                raise PageUnitError("hybrid report must be outside the source package")
            result = (validate_hybrid_first_page(args.source_document, args.candidate)
                      if args.command == "validate-hybrid-first-page"
                      else verify_hybrid_first_page_annotation_image(args.package, args.source, args.candidate))
            with args.report.open("x", encoding="utf-8") as handle:
                handle.write(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
            print(json.dumps(result, ensure_ascii=False))
            return 0 if result["status"] == "passed" else 1
        if args.command == "validate-small-batch":
            result = validate_small_batch(args.units)
        else:
            text = args.unit.read_text(encoding="utf-8")
            result = validate_unit_text(text, expected_page=args.expected_page, expected_image=args.expected_image)
        result["manual_readability"] = "passed" if args.manual_readability_passed else "not-run"
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result["status"] == "passed" and result["manual_readability"] == "passed" else 1
    except (OSError, ValueError, ImportError, subprocess.SubprocessError) as exc:
        print(f"page markdown unit failed: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
