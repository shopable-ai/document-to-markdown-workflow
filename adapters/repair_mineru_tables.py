#!/usr/bin/env python3
"""Audit MinerU table assets and apply source-reviewed GFM table replacements."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.parse import unquote
from zipfile import BadZipFile, ZipFile

from publish_mineru_reader import (
    RAW_MARKDOWN, archive_middle_images, image_references, middle_json_image_paths, publish, relative_asset_path,
)


TABLE_FILENAME = re.compile(r"page_(\d+)_table_(\d+)\.(?:jpe?g|png|webp)", re.I)
FENCE = "```"
MARKDOWN_LINE = re.compile(r"[^\r\n]*(?:\r\n|\n|\r)|[^\r\n]+$")


@dataclass(frozen=True)
class Block:
    index: int
    start: int
    stop: int
    kind: str
    source: str
    image: str | None = None
    code: str | None = None

    @property
    def lines(self) -> list[int]:
        return [self.start + 1, self.stop]


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def pdf_sha256(path: Path) -> str:
    with path.open("rb") as stream:
        if not re.search(rb"%PDF-\d\.\d", stream.read(1024)):
            raise ValueError("source file has no PDF header")
        stream.seek(0)
        return hashlib.file_digest(stream, "sha256").hexdigest()


def pandoc_blocks(markdown: str, *, positions: bool = False) -> list[dict]:
    reader = "gfm+sourcepos" if positions else "gfm"
    result = subprocess.run(
        ["pandoc", f"--from={reader}", "--to=json"],
        input=markdown.encode(), capture_output=True, check=True, timeout=60,
    )
    return json.loads(result.stdout)["blocks"]


def standalone_image(node: dict, source: str) -> str | None:
    if node["t"] != "Para" or len(node["c"]) != 1 or not source.startswith("![]("):
        return None
    image = node["c"][0]
    if image["t"] == "Image" and not image["c"][1]:
        target, title = image["c"][2]
        if not title and source.endswith(")") and "\n" not in source and "\r" not in source:
            return unquote(target)
    return None


def locate_blocks(markdown: str) -> list[Block]:
    lines = MARKDOWN_LINE.findall(markdown)
    located = []
    for index, node in enumerate(pandoc_blocks(markdown, positions=True)):
        # gfm+sourcepos stores some block positions on a synthetic Div, and
        # a table can carry a second range for its delimiter row.
        kind = node["t"]
        if kind not in {"CodeBlock", "Table", "Div"}:
            continue
        data = node["c"]
        pos = dict(data[0][2]).get("data-pos", "")
        ranges = re.findall(r"(\d+):\d+-(\d+):(\d+)", pos)
        if not ranges:
            continue
        start = min(int(lo) - 1 for lo, _, _ in ranges)
        stop = max(int(hi) - (col == "1") for _, hi, col in ranges)
        if not 0 <= start < stop <= len(lines):
            continue
        source = "".join(lines[start:stop]).rstrip("\r\n")
        if kind == "Div" and len(data[1]) == 1:
            if image := standalone_image(data[1][0], source):
                located.append(Block(index, start, stop, "image", source, image=image))
        elif kind == "Table":
            located.append(Block(index, start, stop, "gfm", source))
        elif kind == "CodeBlock":
            fence_lines = source.splitlines()
            if len(fence_lines) >= 3 and fence_lines[0] == fence_lines[-1] == FENCE:
                located.append(Block(index, start, stop, "fenced", source, code=data[1]))
    return located


def table_records(document: dict, *, middle: bool) -> list[dict]:
    records = []
    page_indexes = set()
    for page in document["pages"]:
        page_index = page["page_idx"]
        if type(page_index) is not int or page_index < 0 or page_index in page_indexes:
            raise ValueError("page_idx must be a unique zero-based PDF page index")
        page_indexes.add(page_index)
        for table in page["blocks"]:
            if table["type"] != "table":
                continue
            payload = table
            image_key = "image_source"
            if middle:
                bodies = [item for item in table["content"] if item["type"] == "table_body"]
                payload = bodies[0] if len(bodies) == 1 else {}
                image_key = "image_path"
            image = payload.get(image_key)
            if image:
                image = relative_asset_path(image).as_posix()
            records.append({
                "asset": image,
                "physical_page": page_index + 1,
                "block_index": table.get("index"),
                "bbox": table["bbox"],
                "content": payload.get("content", ""),
            })
    return records


def normalized_lines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def audit(archive: ZipFile, archive_hash: str) -> tuple[dict, str, dict[str, Block]]:
    names = [entry.filename for entry in archive.infolist() if not entry.is_dir()]
    members = set(names)
    if len(members) != len(names):
        raise ValueError("archive contains duplicate member names")
    markdown = archive.read(RAW_MARKDOWN).decode("utf-8")
    structured = json.loads(archive.read("structured_content.json"))
    middle_json = json.loads(archive.read("middle_json.json"))
    structured_tables = table_records(structured, middle=False)
    middle_tables = table_records(middle_json, middle=True)
    middle_by_image = defaultdict(list)
    for record in middle_tables:
        middle_by_image[record["asset"]].append(record)
    asset_counts = Counter(table["asset"] for table in structured_tables)
    content_counts = Counter(normalized_lines(table["content"] or "") for table in structured_tables)
    named = {name for name in members if TABLE_FILENAME.fullmatch(PurePosixPath(name).name)}
    references = {
        p.as_posix() for p in image_references(
            markdown.encode(), archive_members=members, middle_images=middle_json_image_paths(middle_json),
        )
    }
    by_source = defaultdict(list)
    by_image = defaultdict(list)
    for block in locate_blocks(markdown):
        by_source[normalized_lines(block.source)].append(block)
        if block.image:
            by_image[block.image].append(block)

    candidates = []
    editable = {}
    for table in structured_tables:
        asset = table["asset"]
        paired = middle_by_image.get(asset, [])
        entry = {key: table[key] for key in ("asset", "physical_page", "bbox")}
        entry.update(named_candidate=asset in named, referenced_in_markdown=asset in references)
        candidates.append(entry)
        content = normalized_lines(table["content"] or "")
        match = TABLE_FILENAME.fullmatch(PurePosixPath(asset).name) if asset else None
        if not asset or asset not in members:
            entry.update(status="needs-review", reason="missing_or_unidentified_table_asset")
            continue
        if (asset_counts[asset] != 1 or len(paired) != 1 or
            any(paired[0][key] != table[key] for key in ("physical_page", "bbox")) or
            (match and int(match[1]) + 1 != table["physical_page"])):
            entry.update(status="needs-review", reason="ambiguous_or_conflicting_table_metadata")
            continue
        if (block_index := paired[0]["block_index"]) is not None:
            entry["block_index"] = block_index
            if match and int(match[2]) != block_index:
                entry.update(status="needs-review", reason="filename_block_index_conflicts_with_middle_json")
                continue
        body = normalized_lines(paired[0]["content"] or "")
        matches = by_source.get(content, []) if content else by_image.get(asset, [])
        if len(matches) != 1 or (content and content_counts[content] != 1):
            entry.update(status="needs-review", reason="no_unique_supported_markdown_block")
            continue
        block = matches[0]
        entry.update(format=block.kind, raw_lines=block.lines)
        if block.kind == "gfm" and asset not in references:
            entry["status"] = "existing_gfm"
        elif block.kind == "fenced" and body and body == block.code and asset not in references:
            entry["status"] = "review_required"
            editable[asset] = block
        elif block.image == asset and asset in references and len(by_image[asset]) == 1 and not body:
            entry["status"] = "review_required"
            editable[asset] = block
        else:
            entry.update(status="needs-review", reason="source_content_or_image_provenance_mismatch")
    for asset in sorted((named | set(middle_by_image)) - set(asset_counts) - {None}):
        candidates.append({
            "asset": asset, "named_candidate": asset in named, "referenced_in_markdown": asset in references,
            "status": "needs-review", "reason": "missing_structured_table_record",
        })
    report = {
        "archive_sha256": archive_hash,
        "raw_markdown_sha256": hashlib.sha256(markdown.encode()).hexdigest(),
        "producer": structured.get("metadata", {}).get("producer"),
        "filename_candidates": sorted(named),
        "markdown_image_paths": sorted(references),
        "tables": candidates,
    }
    return report, markdown, editable


def render_rows(rows: list[list[str]]) -> str:
    if not isinstance(rows, list) or len(rows) < 2 or not isinstance(rows[0], list) or not rows[0]:
        raise ValueError("a reviewed table needs a header and at least one body row")
    width = len(rows[0])
    if any(not isinstance(row, list) or len(row) != width for row in rows):
        raise ValueError("reviewed cells must form a rectangular table")
    if any(
        not isinstance(cell, str) or cell.strip() != cell or any(ord(c) < 32 or c in "\x7f\u2028\u2029" for c in cell)
        for row in rows for cell in row
    ):
        raise ValueError("reviewed cells must contain single-line plain text")
    if not all(any(row) for row in rows):
        raise ValueError("each reviewed row must contain text")

    def line(row: list[str]) -> str:
        punctuation = r"[\\|&<>\x60*_~\[\]!@]|:(?=//)|(?<=\bwww)\."
        escaped = [re.sub(punctuation, lambda m: f"&#{ord(m[0])};", cell) for cell in row]
        return "| " + " | ".join(escaped) + " |"

    separator = "| " + " | ".join(["---"] * width) + " |"
    return "\n".join([line(rows[0]), separator, *(line(row) for row in rows[1:])])


def rendered_rows(node: dict) -> list[list[str]]:
    if node["t"] != "Table":
        raise ValueError("replacement did not render as a GFM table")
    _, _, _, head, bodies, foot = node["c"]
    body, = bodies
    if body[1] or body[2] or foot[1]:
        raise ValueError("replacement has unexpected table sections")
    result = []
    for _, cells in head[1] + body[3]:
        row = []
        for _, _, rowspan, colspan, blocks in cells:
            if (rowspan, colspan) != (1, 1) or len(blocks) > 1:
                raise ValueError("replacement has an unexpected cell span or block")
            if not blocks:
                row.append("")
                continue
            inlines = blocks[0]["c"]
            if blocks[0]["t"] != "Plain" or any(token["t"] not in {"Str", "Space"} for token in inlines):
                raise ValueError("replacement cell must render as plain text")
            row.append("".join(token["c"] if token["t"] == "Str" else " " for token in inlines))
        result.append(row)
    return result


def write_new(path: Path, markdown: bytes) -> None:
    # A sibling temporary file and hard link publish a complete, fresh draft.
    with tempfile.TemporaryDirectory(prefix=".mineru-tables-", dir=path.parent) as folder:
        staged = Path(folder) / "draft.md"
        staged.write_bytes(markdown)
        path.hardlink_to(staged)


def apply(report: dict, raw: str, editable: dict[str, Block], args: argparse.Namespace) -> bool:
    review = json.loads(args.review.read_bytes())
    source_hash = pdf_sha256(args.source_pdf)
    if review["archive_sha256"] != report["archive_sha256"] or review["source_pdf_sha256"] != source_hash:
        raise ValueError("review fingerprints do not match the ZIP and source PDF")
    if not isinstance(review["reviewer"], str) or not review["reviewer"].strip() or not review["tables"]:
        raise ValueError("apply requires a named reviewer and at least one reviewed table")
    inventory = {row["asset"]: row for row in report["tables"]}
    edits = {}
    removed_images = set()
    for row in review["tables"]:
        asset = row["asset"]
        block = editable.get(asset)
        if block is None or block.index in edits:
            raise ValueError(f"review must identify a unique eligible block: {asset}")
        if row["physical_page"] != inventory[asset]["physical_page"] or row["raw_lines"] != block.lines:
            raise ValueError(f"reviewed source page or Markdown lines do not match: {asset}")
        if row["verified_from"] not in {"pdf-text-layout", "same-page-visual"}:
            raise ValueError(f"review needs the method used to verify the source cells: {asset}")
        edits[block.index] = (block, row["rows"], render_rows(row["rows"]))
        if block.image:
            removed_images.add(block.image)
        inventory[asset]["status"] = "replaced"
        inventory[asset]["verified_from"] = row["verified_from"]
        inventory[asset]["rows"] = len(row["rows"])
        inventory[asset]["columns"] = len(row["rows"][0])

    draft_lines = MARKDOWN_LINE.findall(raw)
    for block, _, table in sorted(edits.values(), key=lambda edit: edit[0].start, reverse=True):
        ends_with = re.search(r"(?:\r\n|\n|\r)$", draft_lines[block.stop - 1])
        newline = ends_with[0] if ends_with else "\n"
        draft_lines[block.start:block.stop] = [table.replace("\n", newline) + (newline if ends_with else "")]
    draft = "".join(draft_lines)
    original_blocks = pandoc_blocks(raw)
    final_blocks = pandoc_blocks(draft)
    if len(original_blocks) != len(final_blocks) or max(edits) >= len(original_blocks):
        raise ValueError("replacement changed the surrounding Markdown block structure")
    for i, (original, final) in enumerate(zip(original_blocks, final_blocks)):
        if i in edits:
            block, rows, _ = edits[i]
            expected_kind = "CodeBlock" if block.kind == "fenced" else "Para"
            if original["t"] != expected_kind or rendered_rows(final) != rows:
                raise ValueError(f"rendered rows differ from reviewed cells at lines {block.lines}")
        elif original != final:
            raise ValueError("replacement changed surrounding Markdown content")
    result = draft.encode()
    with ZipFile(args.archive) as archive:
        archive_members = {entry.filename for entry in archive.infolist() if not entry.is_dir()}
        middle_images = archive_middle_images(archive, archive_members)
    final_images = {
        path.as_posix()
        for path in image_references(result, archive_members=archive_members, middle_images=middle_images)
    }
    if final_images != set(report["markdown_image_paths"]) - removed_images:
        raise ValueError("replacement changed unrelated images or left another reference to the replaced image")
    write_new(args.output, result)
    report.update(
        source_pdf_sha256=source_hash,
        reviewer=review["reviewer"],
        draft=str(args.output.resolve()),
        draft_sha256=hashlib.sha256(result).hexdigest(),
        draft_image_paths=sorted(final_images),
    )
    return all(item["status"] in {"replaced", "existing_gfm"} for item in report["tables"])


def publish_verified(args: argparse.Namespace) -> dict:
    verification = json.loads(args.verification.read_bytes())
    if verification["status"] != "passed":
        raise ValueError("table publication requires an independent passed verification")
    fingerprints = verification["sha256"]
    if fingerprints["source_pdf"] != pdf_sha256(args.source_pdf) or fingerprints["raw_zip"] != sha256(args.archive):
        raise ValueError("verification fingerprints do not match the source PDF and original ZIP")

    # Pass the exact Markdown that was fingerprinted to the reader publisher.
    markdown = args.markdown.read_bytes()
    if fingerprints["reader_markdown"] != hashlib.sha256(markdown).hexdigest():
        raise ValueError("verification fingerprint does not match the Markdown draft")
    with tempfile.TemporaryDirectory(prefix=".verified-mineru-", dir=args.reader_dir.parent) as stage:
        staged = Path(stage) / RAW_MARKDOWN
        staged.write_bytes(markdown)
        report = publish(argparse.Namespace(
            archive=args.archive, reader_dir=args.reader_dir, name=args.name, markdown=staged,
            reviewed_image=[],
        ))
    report.update(verification=str(args.verification.resolve()), sha256=fingerprints)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True, help="MinerU 4.x local ZIP with both structural JSON files")
    command = parser.add_subparsers(dest="command", required=True)
    command.add_parser("scan", help="inventory table names, metadata and actual rendered Markdown blocks")
    repair = command.add_parser("apply", help="write a fresh Markdown draft from source-reviewed rows")
    repair.add_argument("--source-pdf", type=Path, required=True)
    repair.add_argument("--review", type=Path, required=True, help="JSON containing the reviewed cells and input fingerprints")
    repair.add_argument("--output", type=Path, required=True, help="new Markdown draft path under an existing directory")
    publication = command.add_parser("publish", help="publish a table draft with matching independent verification")
    publication.add_argument("--source-pdf", type=Path, required=True)
    publication.add_argument("--markdown", type=Path, required=True)
    publication.add_argument("--verification", type=Path, required=True, help="independent PDF-to-draft verification JSON")
    publication.add_argument("--reader-dir", type=Path, required=True)
    publication.add_argument("--name", default=RAW_MARKDOWN)
    args = parser.parse_args()
    try:
        if args.command == "publish":
            print(json.dumps(publish_verified(args), ensure_ascii=False, indent=2))
            return 0
        archive_hash = sha256(args.archive)
        with ZipFile(args.archive) as archive:
            report, raw, editable = audit(archive, archive_hash)
            if args.command == "apply":
                if bad := archive.testzip():
                    raise ValueError(f"bad archive member: {bad}")
                if sha256(args.archive) != archive_hash:
                    raise ValueError("archive changed during the audit")
                applied_all = apply(report, raw, editable, args)
                report["status"] = "draft-ready" if applied_all else "needs-review"
            else:
                report["status"] = "inventory"
        report["counts"] = dict(Counter(item["status"] for item in report["tables"]))
    except (BadZipFile, OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError) as error:
        print(f"MinerU table repair failed: {error}", file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if report["status"] == "needs-review" else 0


if __name__ == "__main__":
    sys.exit(main())
