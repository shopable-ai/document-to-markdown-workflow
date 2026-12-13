"""Read-only proof for a blank trim area on an InDesign press page."""
from __future__ import annotations

import hashlib
import json
import os
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
import re
import stat
import subprocess
from xml.etree import ElementTree as ET


_DPI = 288
_PIXELS_PER_POINT = _DPI // 72
_MAX_PDF_BYTES = 128 * 1024 * 1024
_MAX_PIXELS = 10_000_000
_XHTML = "{http://www.w3.org/1999/xhtml}"
_PDF_SPACE = rb"[\x00\t\n\f\r ]"
_PDF_NUMBER = rb"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)"
_SLUG = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}\.indd [0-9]{1,7}\x7f? Trim Size: "
    r"(?P<width>[0-9]{1,2}(?:\.[0-9]{1,4})?) [×x] (?P<height>[0-9]{1,2}(?:\.[0-9]{1,4})?) in\. "
    r"(?:0?[1-9]|[12][0-9]|3[01]) (?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) "
    r"[0-9]{4} (?:0?[1-9]|1[0-2]):[0-5][0-9]:[0-5][0-9] (?:AM|PM)"
)
Box = tuple[int, int, int, int]


def _probe(command: list[str], *, pdf: bytes | None = None) -> bytes:
    result = subprocess.run(command, input=pdf, capture_output=True, check=True,
                            timeout=30, env={**os.environ, "LC_ALL": "C"})
    if result.stderr or not result.stdout:
        raise ValueError("inconclusive Poppler probe")
    return result.stdout


def _page_boxes(info: bytes, page: int) -> dict[str, Box]:
    prefix = rb"(?m)^Page +" + str(page).encode("ascii") + rb" +"
    if re.findall(prefix + rb"rot: *([^\r\n]+)", info) != [b"0"]:
        raise ValueError("unsupported page rotation")
    boxes = {}
    for key in ("MediaBox", "CropBox", "TrimBox"):
        matches = re.findall(prefix + key.encode("ascii") + rb": *([^\r\n]+)", info)
        if len(matches) != 1:
            raise ValueError("missing or ambiguous page geometry")
        fields = matches[0].split()
        if len(fields) != 4 or any(not re.fullmatch(rb"[0-9]{1,4}\.00", field) for field in fields):
            raise ValueError("unsupported page coordinates")
        boxes[key] = tuple(int(field[:-3]) for field in fields)
    return boxes


def _hide_box(pdf: bytes, name: bytes, box: Box) -> bytes:
    hidden = name.upper()
    if b"/" + hidden in pdf:
        raise ValueError("ambiguous PDF box probe")
    coords = (_PDF_SPACE + rb"+").join([_PDF_NUMBER] * 4)
    pattern = rb"/" + name + rb"(?=" + _PDF_SPACE + rb"*\[" + _PDF_SPACE + rb"*(" + coords + rb")" + _PDF_SPACE + rb"*\])"

    def rename(match: re.Match[bytes]) -> bytes:
        values = tuple(Decimal(value.decode("ascii")) for value in re.split(_PDF_SPACE + rb"+", match[1]))
        return b"/" + hidden if values == box else match[0]

    return re.sub(pattern, rename, pdf)


def _verify_declared_boxes(pdf: bytes, command: list[str], page: int, media: Box, trim: Box) -> None:
    # Poppler defaults an absent TrimBox to CropBox, and pdfinfo rounds its coordinates.
    # Mask exact-valued keys in copies of the original bytes, preserving xref offsets.
    # The first probe establishes an independent TrimBox and the second its exact value.
    no_crop = _hide_box(pdf, b"CropBox", trim)
    after_crop = _page_boxes(_probe(command, pdf=no_crop), page)
    if after_crop != {"MediaBox": media, "CropBox": media, "TrimBox": trim}:
        raise ValueError("trim box is not independent of crop box")
    no_trim = _hide_box(no_crop, b"TrimBox", trim)
    if _page_boxes(_probe(command, pdf=no_trim), page) != dict.fromkeys(after_crop, media):
        raise ValueError("could not verify exact trim box coordinates")


def _text_proof(source: Path, selection: list[str], media: Box, trim: Box) -> dict:
    args = ["pdftotext", *selection, "-enc", "UTF-8"]
    bbox = _probe([*args, "-bbox", str(source), "-"])
    # One known InDesign slug emits a literal backspace after the page label.
    # Preserve it as a legal XML character which the grammar permits only there.
    root = ET.fromstring(bbox.replace(b"\x08", b"&#127;"))
    pages = list(root.iter(_XHTML + "page"))
    if len(pages) != 1 or len(pages[0]) != 13:
        raise ValueError("unexpected press text layout")
    page = pages[0]
    width, height = media[2:]
    if (float(page.attrib["width"]), float(page.attrib["height"])) != (width, height):
        raise ValueError("text and media dimensions disagree")

    left, bottom, right, top = trim
    previous_x = left
    layout = []
    for word in page:
        if word.tag != _XHTML + "word" or len(word) or not word.text:
            raise ValueError("unrecognized word evidence")
        x1, y1, x2, y2 = (float(word.attrib[key]) for key in ("xMin", "yMin", "xMax", "yMax"))
        if not (previous_x <= x1 < x2 <= right and height - bottom < y1 < y2 < height):
            raise ValueError("text is outside the expected slug line")
        previous_x = x2
        layout.append([word.text.strip(), x1, y1, x2, y2])
    if max(word[2] for word in layout) >= min(word[4] for word in layout):
        raise ValueError("text spans multiple lines")
    slug = " ".join(word[0] for word in layout)
    match = _SLUG.fullmatch(slug)
    if (match is None or Fraction(match["width"]) * 72 != right - left
            or Fraction(match["height"]) * 72 != top - bottom):
        raise ValueError("text does not identify the declared trim size")

    raw = _probe([*args, "-raw", str(source), "-"])
    if " ".join(raw.decode("utf-8").replace("\x08", "\x7f").split()) != slug:
        raise ValueError("raw text and positioned text disagree")
    return {"text_sha256": _sha(raw), "layout_sha256": _json_sha(layout), "word_count": len(layout)}


def _raster_proof(source: Path, selection: list[str], media: Box, trim: Box) -> dict:
    width, height = (points * _PIXELS_PER_POINT for points in media[2:])
    left, bottom, right, top = (points * _PIXELS_PER_POINT for points in trim)
    row_start, row_end = height - top, height - bottom
    ppm = _probe(["pdftoppm", *selection, "-r", str(_DPI), "-singlefile", str(source)])
    header = f"P6\n{width} {height}\n255\n".encode("ascii")
    stride = width * 3
    if not ppm.startswith(header) or len(ppm) - len(header) != stride * height:
        raise ValueError("unexpected media raster")
    rgb = memoryview(ppm)[len(header):]
    # Require visible press material above the trim as well as the verified footer slug.
    top_margin = ppm[len(header):len(header) + (row_start - 1) * stride]
    if top_margin.count(b"\xff") == len(top_margin):
        raise ValueError("no visible marks above trim")
    white_row = b"\xff" * ((right - left + 2) * 3)
    trim_hash = hashlib.sha256()
    # Check the uncropped RGB raster, including one pixel outside each trim edge.
    for y in range(row_start - 1, row_end + 1):
        offset = y * stride
        row = rgb[offset + (left - 1) * 3:offset + (right + 1) * 3]
        if row != white_row:
            raise ValueError("nonwhite pixel at or within the trim boundary")
        if row_start <= y < row_end:
            trim_hash.update(row[3:-3])
    return {"dpi": _DPI, "pixel_size": [right - left, row_end - row_start],
            "rgb_sha256": trim_hash.hexdigest(), "media_rgb_sha256": _sha(rgb)}


def _sha(data: bytes | memoryview) -> str:
    return hashlib.sha256(data).hexdigest()


def _json_sha(data: object) -> str:
    return _sha(json.dumps(data, sort_keys=True, separators=(",", ":")).encode("ascii"))


def _source_stamp(path: Path) -> tuple[int, int, int, int, int]:
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= _MAX_PDF_BYTES:
        raise ValueError("unsupported source file")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def press_blank_proof(source: Path, page: int) -> dict | None:
    """Prove a 1-based physical page belongs to the supported press-blank profile."""
    if type(page) is not int or not 0 < page < 2**31:
        return None
    try:
        source = source.resolve(strict=True)
        before = _source_stamp(source)
        selection = ["-f", str(page), "-l", str(page)]
        info_command = ["pdfinfo", *selection, "-box"]
        boxes = _page_boxes(_probe([*info_command, str(source)]), page)
        media, trim = boxes["MediaBox"], boxes["TrimBox"]
        x, y, width, height = media
        left, bottom, right, top = trim
        if (x != 0 or y != 0 or boxes["CropBox"] != trim or not 0 < left < right < width
                or not 0 < bottom < top < height or width * height * _PIXELS_PER_POINT**2 > _MAX_PIXELS):
            return None
        text = _text_proof(source, selection, media, trim)
        with source.open("rb") as stream:
            pdf = stream.read(_MAX_PDF_BYTES + 1)
        if len(pdf) != before[2]:
            return None
        _verify_declared_boxes(pdf, [*info_command, "-"], page, media, trim)
        raster = _raster_proof(source, selection, media, trim)
        if _source_stamp(source) != before:
            return None
    except (OSError, ValueError, KeyError, RuntimeError, ET.ParseError, subprocess.SubprocessError):
        return None

    geometry = {"media_box": list(media), "crop_box": list(trim), "trim_box": list(trim), "rotation": 0}
    return {"kind": "press-trim-blank", "version": 1, "page": page, "source_sha256": _sha(pdf),
            "geometry": geometry, "geometry_sha256": _json_sha(geometry), "raster": raster, "text": text}
