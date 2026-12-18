#!/usr/bin/env python3
"""Read-only package validation for the pinned MinerU PDF route."""

from __future__ import annotations

import hashlib
import json
import lzma
import os
import re
import stat
import subprocess
import xml.etree.ElementTree as ET
import zlib
from collections import deque
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from zipfile import BadZipFile, ZipFile, ZipInfo

if __package__:
    from .mineru_front_matter import (
        ILLUSTRATION_SEQUENCE_KIND, ILLUSTRATION_SEQUENCE_PAGES, TAIL_PAGE_PROOF, FrontMatterRecovery,
        front_matter_recovery, illustration_sequence_recovery, tail_page_recovery, verify_tail_projection,
    )
    from .mineru_press_blank import press_blank_proof
    from .mineru_reviewed_pages import bound_reviews, reviewed_page
    from .publish_mineru_reader import IMAGE_EXTENSIONS, RAW_MARKDOWN, ImageReferences, middle_json_image_paths
else:
    from mineru_front_matter import (
        ILLUSTRATION_SEQUENCE_KIND, ILLUSTRATION_SEQUENCE_PAGES, TAIL_PAGE_PROOF, FrontMatterRecovery,
        front_matter_recovery, illustration_sequence_recovery, tail_page_recovery, verify_tail_projection,
    )
    from mineru_press_blank import press_blank_proof
    from mineru_reviewed_pages import bound_reviews, reviewed_page
    from publish_mineru_reader import IMAGE_EXTENSIONS, RAW_MARKDOWN, ImageReferences, middle_json_image_paths


MINERU_VERSION = "4.3.0"
PAGE_RANGE = re.compile(r"(r?[1-9][0-9]*)(?:\s*-\s*(r?[1-9][0-9]*))?")
PGM_HEADER = re.compile(rb"\AP5\n([1-9][0-9]*) ([1-9][0-9]*)\n255\n")
CHUNK_SIZE = 1024 * 1024
PAGE_REPAIR_EVIDENCE = "page-repair.json"
PAGE_REPAIR_LEGACY_VERSION = "wiley-side-watermark-v1"
PAGE_REPAIR_VERSION = "mineru-page-repair-v3"
PAGE_REPAIR_VERSIONS = (PAGE_REPAIR_LEGACY_VERSION, "mineru-page-repair-v2", PAGE_REPAIR_VERSION)
# One reviewed whole-page fingerprint, specific to Poppler's UTF-8 text, word
# layout, and 1200px RGB render. Other Wiley watermarks require separate review.
# Retain hashes only because the text identifies its downloader.
WILEY_WATERMARK_PROOF = {
    "text_sha256": "77bae412fc21a3ff8af7f7391b97f839cb84546f07069e26cae6b00b0b92e8b0",
    "layout_sha256": "0bf0b9302922430472feeb33005e034cbe8c7f812a672204d25baacd46fb67a0",
    "rgb_sha256": "47a84fdd00e9e012bb0b47d885c8830b79b032659b34c322f11c8e094784c911",
}
XHTML = "{http://www.w3.org/1999/xhtml}"


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _require_kind(path: Path, kind: Callable[[int], bool], description: str) -> None:
    if not kind(path.lstat().st_mode):
        raise ValueError(f"{description} has an unsafe file type: {path}")


def _recorded_path(value: object) -> Path:
    if not isinstance(value, str) or any(char in value for char in "\\\x00"):
        raise ValueError(f"invalid publication path: {value!r}")
    path = Path(value)
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError(f"publication path must be absolute and canonical: {value!r}")
    return path


def _json_object(raw: bytes) -> dict:
    def unique_fields(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate JSON field: {key}")
            result[key] = value
        return result

    data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_fields)
    if not isinstance(data, dict):
        raise ValueError("expected a JSON object")
    return data


def _pdf_tool(command: list[str], *, timeout: int = 30, strict: bool = False) -> bytes:
    result = subprocess.run(command, capture_output=True, timeout=timeout, env={**os.environ, "LC_ALL": "C"})
    if strict and (result.returncode or result.stderr):
        raise ValueError(f"{command[0]} could not inspect the source without diagnostics")
    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise ValueError(f"{command[0]} exited with code {result.returncode}: {detail}")
    return result.stdout


def _physical_page_count(source: Path) -> int:
    info = _pdf_tool(["pdfinfo", str(source)])
    count = re.search(rb"^Pages:[ \t]+([1-9][0-9]*)[ \t]*$", info, flags=re.MULTILINE)
    if count is None:
        raise ValueError("pdfinfo did not return a physical page count")
    return int(count[1])


def _selected_pages(selector: str, count: int) -> list[int]:
    """Resolve MinerU 4.3.0's inclusive, 1-based selection against pdfinfo."""
    def physical_page(token: str) -> int:
        return count + 1 - int(token[1:]) if token.startswith("r") else int(token)

    if not isinstance(selector, str):
        raise ValueError("page selector must be a string")
    if selector.strip() in {"", "all"}:
        return list(range(1, count + 1))
    selected = set()
    for part in selector.split(","):
        match = PAGE_RANGE.fullmatch(part.strip())
        if match is None:
            raise ValueError(f"invalid MinerU page selector: {selector!r}")
        first, last = physical_page(match[1]), physical_page(match[2] or match[1])
        if first > last:
            raise ValueError(f"reversed MinerU page range: {part!r}")
        selected.update(range(max(first, 1), min(last, count) + 1))
    if not selected:
        raise ValueError(f"MinerU selector contains no physical pages: {selector!r}")
    return sorted(selected)


def _archive_files(archive: ZipFile) -> dict[str, ZipInfo]:
    files = {}
    names = set()
    for member in archive.infolist():
        name = member.filename.removesuffix("/")
        path = PurePosixPath(name)
        kind = stat.S_IFMT(member.external_attr >> 16) if member.create_system == 3 else 0
        if (not path.parts or path.is_absolute() or ".." in path.parts or path.as_posix() != name
                or member.orig_filename != member.filename or any(char in name for char in "\\:\x00")
                or kind not in {0, stat.S_IFDIR if member.is_dir() else stat.S_IFREG}):
            raise ValueError(f"unsafe archive member: {member.orig_filename!r}")
        if name in names:
            raise ValueError(f"duplicate archive member: {name!r}")
        names.add(name)
        if not member.is_dir():
            files[name] = member
    for name in names:
        if any(parent.as_posix() in files for parent in PurePosixPath(name).parents):
            raise ValueError(f"archive member has a file as a parent: {name!r}")
    if damaged := archive.testzip():
        raise ValueError(f"ZIP CRC failed for {damaged!r}")
    if missing := {RAW_MARKDOWN, "middle_json.json"} - files.keys():
        raise ValueError(f"missing archive members: {', '.join(sorted(missing))}")
    return files


def _middle_pages(document: dict, count: int, selected: list[int]) -> list[int]:
    if (document.get("schema"), document.get("schema_version")) != ("docvortex.middle", "2.0"):
        raise ValueError("expected docvortex.middle schema 2.0")
    metadata = document.get("metadata")
    if not isinstance(metadata, dict) or metadata.get("file_suffix") != "pdf":
        raise ValueError("Middle JSON must describe a PDF")
    producer = metadata.get("producer")
    if not isinstance(producer, dict) or (producer.get("name"), producer.get("version")) != ("mineru", MINERU_VERSION):
        raise ValueError(f"expected Middle JSON produced by MinerU {MINERU_VERSION}")
    properties = metadata.get("document")
    if (not isinstance(properties, dict) or properties.get("page_count_kind") != "physical"
            or type(properties.get("page_count")) is not int or properties["page_count"] != count):
        raise ValueError("Middle JSON physical page count does not match pdfinfo")
    full_document = len(selected) == count
    if document.get("is_full_document") is not full_document:
        raise ValueError("Middle JSON full-document flag does not match the selection")
    rows = document.get("pages")
    if not isinstance(rows, list):
        raise ValueError("Middle JSON pages must be a list")
    sequence, empty = [], []
    for row in rows:
        if not isinstance(row, dict) or type(row.get("page_idx")) is not int:
            raise ValueError("Middle JSON page_idx must be an integer")
        page = row["page_idx"] + 1
        # The DocVortex serializer omits the default empty block list.
        blocks = row.get("blocks", [])
        if not isinstance(blocks, list):
            raise ValueError(f"invalid Middle JSON blocks on physical page {page}")
        previous_index = -1
        for block in blocks:
            if (not isinstance(block, dict) or not isinstance(block.get("type"), str) or not block["type"]
                    or type(block.get("index")) is not int or block["index"] <= previous_index
                    or not isinstance(block.get("content"), (list, str))):
                raise ValueError(f"invalid Middle JSON block on physical page {page}")
            bbox = block.get("bbox")
            if (not isinstance(bbox, list) or len(bbox) != 4
                    or any(type(value) not in {int, float} or not 0 <= value <= 1 for value in bbox)
                    or bbox[0] >= bbox[2] or bbox[1] >= bbox[3]):
                raise ValueError(f"invalid Middle JSON block bounds on physical page {page}")
            previous_index = block["index"]
        sequence.append(page)
        if not blocks:
            empty.append(page)
    if sequence != selected:
        raise ValueError(f"Middle JSON page sequence differs from the selection: got {sequence}, expected {selected}")
    return empty


class _ReaderImages(ImageReferences):
    def __init__(
        self,
        *,
        archive_members: set[str] | None = None,
        middle_images: set[str] | None = None,
    ) -> None:
        super().__init__(archive_members=archive_members, middle_images=middle_images)
        self.has_text = False

    def handle_data(self, data: str) -> None:
        self.has_text |= bool(data.strip())

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        super().handle_starttag(tag, attrs)
        if tag not in {"img", "source"} or not (srcset := dict(attrs).get("srcset")):
            return
        # A candidate URL ends at whitespace and can contain internal commas.
        # A trailing comma or the comma after a descriptor starts the next URL.
        while srcset := srcset.lstrip(" \t\n\r\f,"):
            fields = srcset.split(None, 1)
            target = fields[0]
            super().handle_starttag("img", [("src", target.rstrip(","))])
            srcset = fields[1] if len(fields) > 1 else ""
            if not target.endswith(","):
                _, _, srcset = srcset.partition(",")


def _markdown_images(
    markdown: bytes,
    *,
    archive_members: set[str] | None = None,
    middle_images: set[str] | None = None,
) -> _ReaderImages:
    markdown.decode("utf-8")
    rendered = subprocess.run(
        ["pandoc", "--sandbox", "--from=gfm", "--to=html"],
        input=markdown, capture_output=True, check=True, timeout=60,
    )
    result = _ReaderImages(archive_members=archive_members, middle_images=middle_images)
    result.feed(rendered.stdout.decode("utf-8"))
    result.close()
    return result


def _reader_files(reader: Path) -> set[str]:
    def raise_walk_error(error: OSError) -> None:
        raise error

    inventory = set()
    for parent_name, directories, files in os.walk(reader, onerror=raise_walk_error):
        parent = Path(parent_name)
        for name in directories:
            _require_kind(parent / name, stat.S_ISDIR, "reader directory")
        for name in files:
            path = parent / name
            _require_kind(path, stat.S_ISREG, "reader file")
            inventory.add(path.relative_to(reader).as_posix())
    return inventory


def _check_image_bytes(
    reader: Path, archive: ZipFile, files: dict[str, ZipInfo], images: set[str],
    *, asset_hashes: dict[str, str] | None = None,
) -> None:
    for name in sorted(images):
        if name not in files or not files[name].file_size:
            raise ValueError(f"reader reference requires a nonempty archived asset: {name!r}")
        path = reader / name
        if path.stat().st_size != files[name].file_size:
            raise ValueError(f"reader image size differs from the archive: {name!r}")
        digest = hashlib.sha256() if asset_hashes is not None else None
        with path.open("rb") as published, archive.open(files[name]) as original:
            while chunk := original.read(CHUNK_SIZE):
                if published.read(len(chunk)) != chunk:
                    raise ValueError(f"reader image bytes differ from the archive: {name!r}")
                if digest is not None:
                    digest.update(chunk)
            if asset_hashes is not None and digest is not None:
                if published.read(1):
                    raise ValueError(f"reader image grew during validation: {name!r}")
                asset_hashes[name] = digest.hexdigest()


def _has_nontrivial_raster_marks(pixels: memoryview, width: int, height: int) -> bool:
    """Distinguish real page marks from 1D hairline rules or tiny dust specks."""
    if not pixels or min(pixels) >= 250:
        return False
    dark_coords: set[tuple[int, int]] = set()
    for y in range(height):
        row = pixels[y * width : (y + 1) * width]
        if min(row) >= 250:
            continue
        for x, value in enumerate(row):
            if value < 250:
                dark_coords.add((x, y))
                if len(dark_coords) > 30_000:
                    return True

    content_pixels = 0
    seen: set[tuple[int, int]] = set()
    for start in dark_coords:
        if start in seen:
            continue
        queue = deque([start])
        seen.add(start)
        min_x = max_x = start[0]
        min_y = max_y = start[1]
        count = 0
        while queue:
            x, y = queue.popleft()
            count += 1
            if x < min_x:
                min_x = x
            elif x > max_x:
                max_x = x
            if y < min_y:
                min_y = y
            elif y > max_y:
                max_y = y
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    neighbor = (x + dx, y + dy)
                    if neighbor in dark_coords and neighbor not in seen:
                        seen.add(neighbor)
                        queue.append(neighbor)
        comp_w = max_x - min_x + 1
        comp_h = max_y - min_y + 1
        # Ignore 1D header/footer/margin rules, tiny isolated specks, and outer-margin running headers/footers/watermarks.
        if comp_h <= 4 or comp_w <= 2 or (comp_w <= 4 and comp_h >= 40) or max(comp_w, comp_h) < 8 or count < 12:
            continue
        if max_y < height * 0.06 or min_y > height * 0.94:
            continue
        content_pixels += count
        if content_pixels >= 24:
            return True
    return False


def _has_body_pdf_text(source: Path, page: int) -> bool:
    selected = ["-f", str(page), "-l", str(page)]
    bbox_xml = _pdf_tool(["pdftotext", *selected, "-bbox", str(source), "-"]).decode("utf-8", errors="replace")
    try:
        root = ET.fromstring(bbox_xml)
    except ET.ParseError:
        return bool(_pdf_tool(["pdftotext", *selected, "-enc", "UTF-8", str(source), "-"]).decode("utf-8").strip())
    for page_el in root.iter():
        if page_el.tag.rsplit("}", 1)[-1] != "page":
            continue
        try:
            page_h = float(page_el.attrib["height"])
        except (KeyError, ValueError):
            page_h = 0.0
        for child in page_el.iter():
            if child.tag.rsplit("}", 1)[-1] != "word" or not (child.text and child.text.strip()):
                continue
            if page_h <= 0:
                return True
            try:
                y_min = float(child.attrib["yMin"])
                y_max = float(child.attrib["yMax"])
            except (KeyError, ValueError):
                return True
            if y_max > page_h * 0.06 and y_min < page_h * 0.94:
                return True
    return False


def _empty_page_evidence(source: Path, page: int) -> str | None:
    selected = ["-f", str(page), "-l", str(page)]
    if _has_body_pdf_text(source, page):
        return "extractable PDF text"
    raster = _pdf_tool(["pdftoppm", *selected, "-scale-to", "1200", "-gray", "-singlefile", str(source)], timeout=60)
    header = PGM_HEADER.match(raster)
    if header is None or len(raster) - header.end() != int(header[1]) * int(header[2]):
        raise ValueError(f"could not inspect the source raster for empty physical page {page}")
    width, height = int(header[1]), int(header[2])
    if _has_nontrivial_raster_marks(memoryview(raster)[header.end():], width, height):
        return "visible marks in the source PDF render"
    return None


def wiley_watermark_proof(source: Path, page: int) -> dict[str, str] | None:
    """Recognize the exact known text and marks on an otherwise white page."""
    selection = ["-f", str(page), "-l", str(page)]
    text_args = ["pdftotext", *selection, "-enc", "UTF-8"]
    text = _pdf_tool([*text_args, str(source), "-"], strict=True).strip()
    text_hash = hashlib.sha256(text).hexdigest()
    if len(text) != 337 or text_hash != WILEY_WATERMARK_PROOF["text_sha256"]:
        return None

    xml = _pdf_tool([*text_args, "-bbox", str(source), "-"], strict=True)
    try:
        page_elements = list(ET.fromstring(xml).iter(XHTML + "page"))
        if len(page_elements) != 1:
            return None
        page_element = page_elements[0]
        words = list(page_element)
        if len(words) != 42 or any(word.tag != XHTML + "word" or len(word) for word in words):
            return None
        layout = [page_element.attrib["width"], page_element.attrib["height"], [
            [word.text, *(word.attrib[key] for key in ("xMin", "yMin", "xMax", "yMax"))] for word in words
        ]]
    except (ET.ParseError, KeyError):
        return None
    layout_bytes = json.dumps(layout, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    layout_hash = hashlib.sha256(layout_bytes).hexdigest()
    if layout_hash != WILEY_WATERMARK_PROOF["layout_sha256"]:
        return None

    raster = _pdf_tool(["pdftoppm", *selection, "-scale-to", "1200", "-singlefile", str(source)],
                       timeout=60, strict=True)
    header = b"P6\n800 1200\n255\n"
    pixels = memoryview(raster)[len(header):]
    if not raster.startswith(header) or len(pixels) != 800 * 1200 * 3:
        return None
    # Only the 12-column rectangle enclosing the recorded glyphs may contain marks.
    stride = 800 * 3
    first, last = 24 * stride, 1178 * stride
    left, right = 769 * 3, 781 * 3
    if pixels[:first] != b"\xff" * first or pixels[last:] != b"\xff" * (len(pixels) - last):
        return None
    white_left, white_right = b"\xff" * left, b"\xff" * (stride - right)
    for row in range(first, last, stride):
        if pixels[row:row + left] != white_left or pixels[row + right:row + stride] != white_right:
            return None
    rgb_hash = hashlib.sha256(pixels).hexdigest()
    if rgb_hash != WILEY_WATERMARK_PROOF["rgb_sha256"]:
        return None
    return {"text_sha256": text_hash, "layout_sha256": layout_hash, "rgb_sha256": rgb_hash}


def valid_repair_pages(pages: object) -> bool:
    return (isinstance(pages, list) and bool(pages) and all(type(page) is int and page > 0 for page in pages)
            and pages == sorted(set(pages)))


def repair_summary(binding: dict, resolved: list[int]) -> dict:
    return {key: binding[key] for key in ("id", "task_id", "run_id", "target_pages")} | {
        "resolved_pages": resolved,
        "unresolved_pages": [page for page in binding["target_pages"] if page not in resolved],
    }


def compose_repaired_reader(original: bytes, restored: list[FrontMatterRecovery]) -> bytes:
    ordered = sorted(restored, key=lambda item: item.proof["page"])
    sequence = [item for item in ordered if item.proof.get("kind") == ILLUSTRATION_SEQUENCE_KIND]
    if sequence:
        if (tuple(item.proof["page"] for item in sequence) != ILLUSTRATION_SEQUENCE_PAGES
                or len({item.offset for item in sequence}) != 1):
            raise ValueError("page illustration sequence must share one insertion boundary and include both pages")
    chunks = []
    previous = 0
    for recovery in ordered:
        if not previous <= recovery.offset <= len(original):
            raise ValueError("page recovery insertion positions disagree with physical page order or fall outside the original Markdown")
        chunks.extend((original[previous:recovery.offset], recovery.fragment))
        previous = recovery.offset
    return b"".join((*chunks, original[previous:]))


def _verified_repair_pages(
    evidence: Path, source: Path, report: dict, suspicious: set[int], original: bytes, middle_document: dict,
    review_receipt: dict | None = None,
) -> tuple[dict, list[FrontMatterRecovery]]:
    path = evidence / PAGE_REPAIR_EVIDENCE
    _require_kind(path, stat.S_ISREG, "page repair evidence")
    manifest = _json_object(path.read_bytes())
    binding = manifest.get("binding")
    proofs = manifest.get("page_proofs")
    if (set(manifest) != {"version", "binding", "page_proofs"} or manifest["version"] not in PAGE_REPAIR_VERSIONS
            or not isinstance(binding, dict) or not isinstance(proofs, dict)
            or set(binding) != {"id", "task_id", "run_id", "target_pages", "source_sha256", "archive_sha256", "index_sha256"}
            or any(not isinstance(binding[key], str) or not binding[key].strip() for key in ("id", "task_id", "run_id"))
            or not valid_repair_pages(binding["target_pages"])):
        raise ValueError("invalid page repair evidence or binding")
    if (any(binding[key] != report[key] for key in ("source_sha256", "archive_sha256"))
            or binding["index_sha256"] != hashlib.sha256(original).hexdigest()):
        raise ValueError("page repair evidence does not match the source, raw archive, or reader fingerprint")
    targets = binding["target_pages"]
    report["page_repair"] = repair_summary(binding, [])
    if suspicious != set(targets) or set(proofs) != {str(page) for page in targets}:
        raise ValueError("page repair evidence must cover exactly the suspicious empty pages")
    reviews = bound_reviews(review_receipt, binding, original)
    version = manifest["version"]
    sequence_pages = tuple(page for page in targets if isinstance(proofs[str(page)], dict)
                           and proofs[str(page)].get("kind") == ILLUSTRATION_SEQUENCE_KIND)
    sequence = {}
    if sequence_pages:
        if (version == PAGE_REPAIR_LEGACY_VERSION or sequence_pages != ILLUSTRATION_SEQUENCE_PAGES
                or any(str(page) in reviews for page in sequence_pages)):
            raise ValueError("stored page illustration proof must include exactly physical pages 3 and 4")
        replay = illustration_sequence_recovery(source, original, middle_document, source_sha256=report["source_sha256"])
        # Use a type-sensitive comparison so numbers, booleans, and list order must agree.
        if (tuple(item.proof["page"] for item in replay) != sequence_pages
                or any(json.dumps(proofs[str(item.proof["page"])], sort_keys=True)
                       != json.dumps(item.proof, sort_keys=True) for item in replay)):
            raise ValueError("page illustration sequence proof does not match the physical pages and insertion boundary")
        sequence = {item.proof["page"]: item for item in replay}
    resolved, blank_pages, restored, visual_reviews = [], [], [], []
    for page in targets:
        key = str(page)
        stored = proofs[key]
        if key in reviews:
            proof, recovery = reviewed_page(source, page, original, reviews[key])
            if (version == PAGE_REPAIR_LEGACY_VERSION
                    or json.dumps(proof, sort_keys=True) != json.dumps(stored, sort_keys=True)):
                raise ValueError(f"visual review proof does not match physical page {page}")
            visual_reviews.append(proof)
            if recovery is None:
                blank_pages.append(page)
            else:
                restored.append(recovery)
        elif stored is None:
            continue
        elif page in sequence:
            restored.append(sequence[page])
        elif stored == WILEY_WATERMARK_PROOF and wiley_watermark_proof(source, page) == stored:
            pass
        elif version != PAGE_REPAIR_LEGACY_VERSION and isinstance(stored, dict):
            kind = stored.get("kind")
            if kind == "press-trim-blank":
                if json.dumps(press_blank_proof(source, page), sort_keys=True) != json.dumps(stored, sort_keys=True):
                    raise ValueError(f"page repair proof does not match physical page {page}")
                blank_pages.append(page)
            else:
                recovery = None
                if kind == "front-matter-source-page":
                    recovery = front_matter_recovery(source, page, original, middle_document)
                elif kind == TAIL_PAGE_PROOF and version == PAGE_REPAIR_VERSION:
                    recovery = tail_page_recovery(source, page, original, middle_document, reviews)
                if recovery is None or json.dumps(recovery.proof, sort_keys=True) != json.dumps(stored, sort_keys=True):
                    raise ValueError(f"page repair proof does not match physical page {page}")
                restored.append(recovery)
        else:
            raise ValueError(f"page repair proof does not match physical page {page}")
        resolved.append(page)
    summary = repair_summary(binding, resolved)
    if blank_pages:
        summary["blank_pages"] = blank_pages
    if restored:
        summary["restored_pages"] = [item.proof["page"] for item in restored]
    if visual_reviews:
        summary["visual_reviews"] = visual_reviews
    return summary, restored


def validate_package(
    run_root: Path, source: Path, pages: str, *, page_repair: bool = False, review_receipt: dict | None = None,
) -> dict:
    """Check package evidence read-only. Explicit repair mode replays candidate proofs."""
    checks: dict[str, bool] = {}
    failures: list[dict] = []
    report = {
        "validator": "mineru-pdf-package-validator",
        "scope": "Source and package integrity, physical page records, and reader projection. "
                 "OCR accuracy, reading order, table fidelity, and Workflow A A7 are outside this validation.",
        "status": "failed",
        "source_sha256": None,
        "physical_page_count": None,
        "selected_pages": [],
        "reader_markdown": None,
        "checks": checks,
        "failures": failures,
    }
    check = "source_pdf_and_selection"
    try:
        source = source.resolve(strict=True)
        if source.suffix.lower() != ".pdf":
            raise ValueError("source must be a local PDF")
        _require_kind(source, stat.S_ISREG, "source PDF")
        report["source_sha256"] = _digest(source)
        count = report["physical_page_count"] = _physical_page_count(source)
        selected = report["selected_pages"] = _selected_pages(pages, count)
        checks[check] = True
        if page_repair:
            check = "page_repair_full_book"
            if len(selected) != count:
                raise ValueError("page repair requires a full physical page sequence")
            checks[check] = True

        check = "publication_and_package_paths"
        _require_kind(run_root, stat.S_ISDIR, "package root")
        root = run_root.resolve(strict=True)
        reader = root / "reader"
        evidence = root / "evidence"
        for directory in (reader, evidence):
            _require_kind(directory, stat.S_ISDIR, "package directory")
        publication = evidence / "publication.json"
        archive_path = evidence / "raw.zip"
        for path in (publication, archive_path):
            _require_kind(path, stat.S_ISREG, "evidence file")
        receipt = _json_object(publication.read_bytes())
        # The receipt may use the caller's absolute path through a parent alias.
        root_paths = {root, run_root.absolute()}
        if _recorded_path(receipt.get("archive")) not in {p / "evidence/raw.zip" for p in root_paths}:
            raise ValueError("publication archive path does not name this package's evidence/raw.zip")
        recorded_markdown = _recorded_path(receipt.get("markdown"))
        if (recorded_markdown.parent not in {p / "reader" for p in root_paths}
                or not recorded_markdown.name.endswith(".md")):
            raise ValueError("publication Markdown path must name a Markdown file directly under this package's reader")
        markdown = reader / recorded_markdown.name
        _require_kind(markdown, stat.S_ISREG, "reader Markdown")
        report["reader_markdown"] = str(markdown)
        checks[check] = True

        check = "publication_source_and_selection"
        if (receipt.get("status") != "published" or type(receipt.get("converter_exit_code")) is not int
                or receipt["converter_exit_code"] != 0):
            raise ValueError("publication receipt does not record a successful conversion")
        if (_recorded_path(receipt.get("source_pdf")) != source
                or receipt.get("source_pdf_sha256") != report["source_sha256"]):
            raise ValueError("publication source path or SHA-256 does not match the live PDF")
        if _selected_pages(receipt.get("pages"), count) != selected:
            raise ValueError("publication page selector differs from the requested physical selection")
        checks[check] = True

        check = "archive_sha256_crc_and_members"
        findings = None
        repair_result = None
        with archive_path.open("rb") as stream:
            report["archive_sha256"] = hashlib.file_digest(stream, "sha256").hexdigest()
            if report["archive_sha256"] != receipt.get("archive_sha256"):
                raise ValueError("archive SHA-256 does not match the publication receipt")
            stream.seek(0)
            with ZipFile(stream) as archive:
                files = _archive_files(archive)
                checks[check] = True

                check = "middle_json_physical_sequence"
                middle_document = _json_object(archive.read("middle_json.json"))
                empty = _middle_pages(middle_document, count, selected)
                middle_images = middle_json_image_paths(middle_document)
                report["empty_middle_pages"] = empty
                checks[check] = True

                check = "reader_markdown_matches_archive"
                original = archive.read(RAW_MARKDOWN)
                final = markdown.read_bytes()
                expected_markdown, supplements = original, {}
                if page_repair:
                    if markdown.name != "index.md":
                        raise ValueError("page repair requires reader/index.md")
                    check = "empty_middle_pages_checked_against_source"
                    findings = {page: finding for page in empty if (finding := _empty_page_evidence(source, page))}
                    check = "page_repair_evidence"
                    repair_result, restored = _verified_repair_pages(
                        evidence, source, report, set(findings), original, middle_document, review_receipt,
                    )
                    expected_markdown = compose_repaired_reader(original, restored)
                    if any(item.proof["kind"] == TAIL_PAGE_PROOF for item in restored):
                        verify_tail_projection(expected_markdown, [item.asset for item in restored
                                                                   if item.offset == len(original)])
                    supplements = {item.asset: item.png for item in restored}
                    if len(supplements) != len(restored) or supplements.keys() & files.keys():
                        raise ValueError("page repair assets conflict with the original archive")
                    checks[check] = True
                    report["index_sha256"] = hashlib.sha256(final).hexdigest()
                check = "reader_markdown_matches_repaired_projection" if supplements else "reader_markdown_matches_archive"
                if final != expected_markdown:
                    raise ValueError("reader Markdown differs from the verified projection")
                checks[check] = True

                check = "pandoc_image_references_and_publication"
                parsed = _markdown_images(
                    final, archive_members=set(files) | supplements.keys(), middle_images=middle_images | supplements.keys(),
                )
                images = {path.as_posix() for path in parsed.paths}
                if markdown.name in images or RAW_MARKDOWN in images:
                    raise ValueError("a reader image reference conflicts with the Markdown filename")
                archive_images = {name for name in files if PurePosixPath(name).suffix.lower() in IMAGE_EXTENSIONS}
                if (receipt.get("reviewed_supplements") != [] or not supplements.keys() <= images
                        or receipt.get("page_repair_assets", []) != sorted(supplements)
                        or not isinstance(receipt.get("images"), list)
                        or any(not isinstance(name, str) for name in receipt["images"])
                        or len(receipt["images"]) != len(images) or set(receipt["images"]) != images
                        or type(receipt.get("image_count")) is not int or receipt["image_count"] != len(images)
                        or type(receipt.get("archive_only_image_count")) is not int
                        or receipt["archive_only_image_count"] != len(archive_images - images)):
                    raise ValueError("publication image inventory does not match Pandoc references and the ZIP")
                checks[check] = True

                check = "reader_file_inventory_and_image_bytes"
                expected = images | {markdown.name}
                inventory = _reader_files(reader)
                if inventory != expected:
                    raise ValueError(f"reader file inventory differs: missing {sorted(expected - inventory)}, "
                                     f"unexpected {sorted(inventory - expected)}")
                asset_hashes = {} if page_repair else None
                _check_image_bytes(reader, archive, files, images - supplements.keys(), asset_hashes=asset_hashes)
                if asset_hashes is not None:
                    for name, image in supplements.items():
                        path = reader / name
                        if path.stat().st_size != len(image) or path.read_bytes() != image:
                            raise ValueError(f"recovered asset differs from the source render: {name}")
                        asset_hashes[name] = hashlib.sha256(image).hexdigest()
                    report["asset_hashes"] = asset_hashes
                checks[check] = True

        check = "empty_middle_pages_checked_against_source"
        if findings is None:
            findings = {page: finding for page in empty if (finding := _empty_page_evidence(source, page))}
        resolved = set(repair_result["resolved_pages"]) if repair_result is not None else set()
        for page, finding in findings.items():
            if page not in resolved:
                failures.append({"code": "suspicious-empty-page", "page": page,
                                 "message": f"Middle JSON has no blocks on a page with {finding}"})
        checks[check] = not failures
        checks["reader_markdown_has_renderable_content"] = parsed.has_text or bool(images)
        if not checks["reader_markdown_has_renderable_content"]:
            failures.append({"code": "empty-markdown", "message": "Pandoc found no reader text or image references"})

        check = "source_sha256_still_matches"
        if _digest(source) != report["source_sha256"]:
            raise ValueError("source SHA-256 changed during validation")
        checks[check] = True
    except (OSError, ValueError, BadZipFile, RuntimeError, EOFError, zlib.error, lzma.LZMAError,
            subprocess.SubprocessError) as exc:
        checks[check] = False
        failures.append({"code": check, "message": str(exc)})
        return report

    if repair_result is not None:
        report["page_repair"] = repair_result
    report["status"] = "needs-review" if failures else "passed"
    return report
