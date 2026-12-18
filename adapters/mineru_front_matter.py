"""Recover source pages at proven Markdown boundaries near the ends of a book."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import unicodedata
from dataclasses import dataclass
from pathlib import Path

_DPI = 144
TAIL_PAGE_PROOF = "trailing-source-page"
_PNG_HEADER = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
_PNG_END = b"\x00\x00\x00\x00IEND\xae\x42\x60\x82"
_PGM_HEADER = re.compile(rb"P5\n([1-9][0-9]*) ([1-9][0-9]*)\n255\n")
_COVER_PATH = re.compile(r"images/[A-Za-z0-9][A-Za-z0-9._-]*\.(?:png|jpe?g|webp)")
_PLAIN_SPAN = re.compile(r"[^\x00-\x1f\\*_\[\]<>`~|$]+")
_MARKDOWN_PUNCTUATION = re.compile(r"[\\\x60*_{}\[\]()!#>+\-.|~$^:=<&@]")


@dataclass(frozen=True)
class FrontMatterRecovery:
    proof: dict
    asset: str
    png: bytes
    offset: int
    fragment: bytes


def _pdf_tool(*args: str) -> bytes:
    return subprocess.run(
        args, capture_output=True, check=True, timeout=30, env={**os.environ, "LC_ALL": "C"},
    ).stdout


def _page_blocks(document: dict) -> list[list[dict]]:
    if (not isinstance(document, dict) or document.get("schema") != "docvortex.middle"
            or document.get("schema_version") != "2.0" or document.get("is_full_document") is not True):
        raise ValueError("expected a full DocVortex Middle document")
    rows = document.get("pages")
    metadata = document.get("metadata")
    if not isinstance(metadata, dict) or metadata.get("file_suffix") != "pdf":
        raise ValueError("expected PDF metadata")
    properties = metadata.get("document")
    if (not isinstance(rows, list) or not isinstance(properties, dict)
            or properties.get("page_count_kind") != "physical" or type(properties.get("page_count")) is not int
            or properties["page_count"] != len(rows)):
        raise ValueError("invalid physical page count")
    pages = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict) or type(row.get("page_idx")) is not int or row["page_idx"] != index:
            raise ValueError("invalid physical page sequence")
        # DocVortex omits the empty block list during serialization.
        blocks = row.get("blocks", [])
        if not isinstance(blocks, list):
            raise ValueError("invalid physical page blocks")
        previous_index = -1
        for block in blocks:
            if (not isinstance(block, dict) or not isinstance(block.get("type"), str) or not block["type"]
                    or type(block.get("index")) is not int or block["index"] <= previous_index
                    or not isinstance(block.get("content"), (list, str))):
                raise ValueError("invalid physical page block order or content")
            previous_index = block["index"]
        pages.append(blocks)
    return pages


def _full_page_box(box: object) -> bool:
    return (isinstance(box, list) and len(box) == 4 and all(type(value) in {int, float} for value in box)
            and box == [0, 0, 1, 1])


def _cover_path(blocks: list[dict]) -> str:
    if len(blocks) != 1 or blocks[0].get("type") != "image" or not _full_page_box(blocks[0].get("bbox")):
        raise ValueError("page one is not a sole full-page image")
    content = blocks[0].get("content")
    if not isinstance(content, list) or len(content) != 1 or not isinstance(content[0], dict):
        raise ValueError("page one does not have a sole image body")
    body = content[0]
    path = body.get("image_path")
    if (body.get("type") != "image_body" or not _full_page_box(body.get("bbox"))
            or body.get("content", "") != "" or not isinstance(path, str) or not _COVER_PATH.fullmatch(path)):
        raise ValueError("page one image body is not a full-page archive asset")
    return path


def _leading_text(blocks: list[dict]) -> tuple[str, str]:
    if not blocks or blocks[0].get("type") not in ("text", "paragraph_title"):
        raise ValueError("next physical page has no leading text block")
    block = blocks[0]
    content = block.get("content")
    if not isinstance(content, list) or not content:
        raise ValueError("next physical page has no leading text spans")
    plain, markdown = [], []
    for span in content:
        if not isinstance(span, dict) or span.get("type") != "text" or "href" in span:
            raise ValueError("next-page anchor has unsupported inline markup")
        value, styles = span.get("content"), span.get("styles", [])
        if (not isinstance(value, str) or not _PLAIN_SPAN.fullmatch(value) or not isinstance(styles, list)
                or any(style not in ("bold", "italic") for style in styles) or len(styles) != len(set(styles))):
            raise ValueError("next-page anchor has unsupported text or styling")
        marks = "*" * ((2 if "bold" in styles else 0) + (1 if "italic" in styles else 0))
        if marks and value != value.strip():
            raise ValueError("styled anchor text has surrounding whitespace")
        plain.append(value)
        markdown.append(f"{marks}{value}{marks}")
    text = "".join(plain)
    if text != text.strip() or not text or not text[0].isalnum():
        raise ValueError("next-page anchor does not begin with readable text")
    prefix = ""
    if block["type"] == "paragraph_title":
        level = block.get("level")
        if type(level) is not int or not 1 <= level <= 6:
            raise ValueError("invalid next-page heading level")
        prefix = "#" * level + " "
    return text, prefix + "".join(markdown)


def _normalized_line(line: str) -> str:
    # Count standalone occurrences, including headings and styled repetitions.
    line = re.sub(r"^#{1,6}[ \t]+", "", line.strip())
    return " ".join(line.replace("*", "").replace("_", "").split())


def _pdf_text(source: Path, page: int) -> bytes:
    return _pdf_tool("pdftotext", "-f", str(page), "-l", str(page), "-cropbox", "-enc", "UTF-8",
                     "-eol", "unix", "-nopgbrk", str(source), "-")


def _source_png(source: Path, page: int) -> bytes:
    selection = ("pdftoppm", "-f", str(page), "-l", str(page), "-cropbox", "-singlefile")
    # Screen for visible content even when the PDF has an invisible text layer.
    pgm = _pdf_tool(*selection, "-scale-to", "256", "-gray", str(source))
    header = _PGM_HEADER.match(pgm)
    if header is None or len(pgm) - header.end() != int(header[1]) * int(header[2]):
        raise ValueError("invalid source raster")
    if sum(pixel < 240 for pixel in memoryview(pgm)[header.end():]) < 16:
        raise ValueError("physical page has insufficient visible content")
    png = _pdf_tool(*selection, "-r", str(_DPI), "-png", str(source))
    if not png.startswith(_PNG_HEADER) or not png.endswith(_PNG_END):
        raise ValueError("invalid source PNG")
    return png


def _text_markdown(text: bytes, eol: str) -> str:
    lines = []
    for raw_line in text.decode("utf-8").split("\n"):
        line = "".join(char for char in raw_line if char.isspace()
                       or (unicodedata.category(char) not in {"Cc", "Cf"} or char in "\u200c\u200d"))
        line = " ".join(line.split())
        lines.append(_MARKDOWN_PUNCTUATION.sub(lambda match: "\\" + match[0], line))
    paragraphs = re.split(r"\n{2,}", "\n".join(lines).strip("\n"))
    return (eol * 2).join(paragraph.replace("\n", "  " + eol) for paragraph in paragraphs)


def _sha256(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def front_matter_recovery(
    source: Path, page: int, markdown: bytes, middle_document: dict,
) -> FrontMatterRecovery | None:
    """Return a reproducible insertion into the original archived Markdown, if proven."""
    if type(page) is not int or page not in (1, 2) or not isinstance(markdown, bytes):
        return None
    asset = f"repairs/page-{page:06d}.png"
    if asset.encode("utf-8") in markdown or b"\x00" in markdown:
        return None
    try:
        pages = _page_blocks(middle_document)
        if len(pages) <= page or pages[page - 1]:
            return None
        plain_anchor, rendered_anchor = _leading_text(pages[page])
        eol = "\r\n" if markdown.partition(b"\n")[0].endswith(b"\r") else "\n"
        separator = eol * 2
        cover = ""
        if page == 2:
            cover_path = _cover_path(pages[0])
            if markdown.count(cover_path.encode("ascii")) != 1:
                return None
            cover = f"![]({cover_path}){separator}"
        anchor_prefix = (cover + rendered_anchor + separator).encode("utf-8")
        if not markdown.startswith(anchor_prefix):
            return None
        plain_anchor = " ".join(plain_anchor.split())
        lines = markdown.decode("utf-8").splitlines()
        if sum(_normalized_line(line) == plain_anchor for line in lines) != 1:
            return None

        source = source.absolute()
        if not source.is_file():
            return None
        info = _pdf_tool("pdfinfo", str(source))
        count = re.search(rb"^Pages:[ \t]+([1-9][0-9]*)$", info, flags=re.MULTILINE)
        if count is None or int(count[1]) != len(pages):
            return None
        next_text = _pdf_text(source, page + 1)
        native_anchor = " ".join(next_text.decode("utf-8").split())
        if native_anchor != plain_anchor and not native_anchor.startswith(plain_anchor + " "):
            return None
        native = _pdf_text(source, page)
        png = _source_png(source, page)
        offset = len(cover.encode("utf-8"))
        blocks = [f"![Source PDF page {page}]({asset})"]
        if native_markdown := _text_markdown(native, eol):
            blocks.append(native_markdown)
        fragment = (separator.join(blocks) + separator).encode("utf-8")
        proof = {
            "kind": "front-matter-source-page",
            "page": page,
            "asset": asset,
            "dpi": _DPI,
            "source_text_sha256": _sha256(native),
            "source_png_sha256": _sha256(png),
            "fragment_sha256": _sha256(fragment),
            "anchor": {
                "offset": offset,
                "next_page": page + 1,
                "next_source_text_sha256": _sha256(next_text),
                "markdown_prefix_sha256": _sha256(anchor_prefix),
                "markdown_sha256": _sha256(markdown),
            },
        }
        return FrontMatterRecovery(proof=proof, asset=asset, png=png, offset=offset, fragment=fragment)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _gfm_blocks(markdown: bytes) -> list[dict]:
    def without_raw_markup(node: dict) -> dict:
        if node.get("t") in ("RawBlock", "RawInline"):
            raise ValueError("raw markup prevents proving an independent Markdown tail")
        return node

    markdown.decode("utf-8")
    parsed = subprocess.run(
        ["pandoc", "--sandbox", "--from=gfm", "--to=json"],
        input=markdown, capture_output=True, check=True, timeout=60,
    )
    return json.loads(parsed.stdout, object_hook=without_raw_markup)["blocks"]


def _standalone_image(block: dict) -> str | None:
    if block["t"] == "Para" and len(block["c"]) == 1:
        inline, = block["c"]
        if inline["t"] == "Image":
            return inline["c"][2][0]
    return None


def verify_tail_projection(markdown: bytes, assets: list[str]) -> None:
    blocks = _gfm_blocks(markdown)
    if [_standalone_image(block) for block in blocks[-len(assets):]] != assets:
        raise ValueError("the repaired Markdown does not end with the ordered standalone source images")


def tail_page_recovery(
    source: Path, page: int, markdown: bytes, middle_document: dict, reviews: dict,
) -> FrontMatterRecovery | None:
    """Preserve a visible source page after all archived blocks, if appending is safe.

    The caller must independently match Middle JSON's full physical sequence to
    the source PDF and confirm that this is a suspicious empty page.
    """
    pages = _page_blocks(middle_document)
    if not 1 <= page <= len(pages) or pages[page - 1]:
        return None
    last_block_page = next((index for index in range(len(pages), 0, -1) if pages[index - 1]), 0)
    if not 0 < last_block_page < page:
        return None
    offset = len(markdown)
    if any(int(key) > page and review["action"] == "keep-page-image" and review["offset"] < offset
           for key, review in reviews.items()):
        return None
    asset = f"repairs/page-{page:06d}.png"
    if asset.encode("ascii") in markdown or b"\x00" in markdown:
        return None
    eol = b"\r\n" if markdown.partition(b"\n")[0].endswith(b"\r") else b"\n"
    separator = eol * 2
    prefix = b"" if markdown.endswith(separator) else separator
    fragment = prefix + f"![原 PDF 第 {page} 页]({asset})".encode() + separator
    try:
        original_blocks = _gfm_blocks(markdown)
        appended = _gfm_blocks(markdown + fragment)
        if (not original_blocks or not appended or appended[:-1] != original_blocks
                or _standalone_image(appended[-1]) != asset):
            return None
        png = _source_png(source, page)
    except ValueError:
        return None

    proof = {
        "kind": TAIL_PAGE_PROOF,
        "page": page,
        "asset": asset,
        "dpi": _DPI,
        "source_png_sha256": _sha256(png),
        "fragment_sha256": _sha256(fragment),
        "anchor": {"offset": offset, "last_block_page": last_block_page, "markdown_sha256": _sha256(markdown)},
    }
    return FrontMatterRecovery(proof, asset, png, offset, fragment)
