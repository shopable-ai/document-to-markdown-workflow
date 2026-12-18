"""Read-only proof for a blank trim area on an InDesign press page."""
from __future__ import annotations

import hashlib
import json
import os
from decimal import Decimal
from fractions import Fraction
from math import ceil, floor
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
Box = tuple[int, int, int, int] | tuple[Decimal, Decimal, Decimal, Decimal]

# The eight-word Chinese printer footers observed on the two reviewed pages.
# Pin their complete normalized text without retaining the original strings.
_DECIMAL_FOOTER_SHA256 = frozenset({
    "79117ac7ceafa206eaa25f453d66e3e8e46c839f0207830d53739066974ade91",
    "c8048840a490b4573365b77e8e1366cdcf89a1e3849c9833ed5a64ac431b3d10",
})


def _probe(command: list[str], *, pdf: bytes | None = None) -> bytes:
    result = subprocess.run(command, input=pdf, capture_output=True, check=True,
                            timeout=30, env={**os.environ, "LC_ALL": "C"})
    if result.stderr or not result.stdout:
        raise ValueError("inconclusive Poppler probe")
    return result.stdout


def _reported_box(box: Box) -> Box:
    return tuple(Decimal(value).quantize(Decimal("0.01")) for value in box)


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
        if len(fields) != 4 or any(not re.fullmatch(rb"[0-9]{1,4}\.[0-9]{2}", field) for field in fields):
            raise ValueError("unsupported page coordinates")
        boxes[key] = tuple(Decimal(field.decode("ascii")) for field in fields)
    return boxes


def _box_pattern(name: bytes) -> bytes:
    coords = (_PDF_SPACE + rb"+").join([_PDF_NUMBER] * 4)
    return rb"/" + name + rb"(?=" + _PDF_SPACE + rb"*\[" + _PDF_SPACE + rb"*(" + coords + rb")" + _PDF_SPACE + rb"*\])"


def _box_values(numbers: bytes) -> Box:
    return tuple(Decimal(value.decode("ascii")) for value in re.split(_PDF_SPACE + rb"+", numbers))


def _exact_decimal_box(pdf: bytes, name: bytes, reported: Box) -> Box:
    # Candidate discovery only. The mask probes prove the selected page uses
    # this declaration, even if another page contains the same array.
    candidates = set()
    for match in re.finditer(_box_pattern(name), pdf):
        numbers = match[1]
        # Leave enough Decimal precision for exact subtraction and DPI scaling.
        if any(len(value) > 22 for value in re.split(_PDF_SPACE + rb"+", numbers)):
            continue
        values = _box_values(numbers)
        if all(0 <= value < 10000 for value in values) and _reported_box(values) == reported:
            candidates.add(values)
            if len(candidates) > 1:
                raise ValueError("ambiguous exact decimal box coordinates")
    if not candidates:
        raise ValueError("no exact decimal box declaration found")
    return candidates.pop()


def _hide_box(pdf: bytes, name: bytes, box: Box) -> bytes:
    hidden = name.upper()
    if b"/" + hidden in pdf:
        raise ValueError("ambiguous PDF box probe")

    def rename(match: re.Match[bytes]) -> bytes:
        values = _box_values(match[1])
        return b"/" + hidden if values == box else match[0]

    return re.sub(_box_pattern(name), rename, pdf)


def _verify_declared_boxes(
    pdf: bytes, command: list[str], page: int, media: Box, trim: Box, *, decimal_profile: bool,
) -> None:
    # Poppler defaults an absent TrimBox to CropBox, and pdfinfo rounds its coordinates.
    # Mask exact-valued keys in copies of the original bytes, preserving xref offsets.
    # The first probe establishes an independent TrimBox and the second its exact value.
    reported_media, reported_trim = _reported_box(media), _reported_box(trim)
    masked = _hide_box(pdf, b"CropBox", trim)
    after_crop = _page_boxes(_probe(command, pdf=masked), page)
    if after_crop != {"MediaBox": reported_media, "CropBox": reported_media, "TrimBox": reported_trim}:
        raise ValueError("trim box is not independent of crop box")
    masked = _hide_box(masked, b"TrimBox", trim)
    if _page_boxes(_probe(command, pdf=masked), page) != dict.fromkeys(after_crop, reported_media):
        raise ValueError("could not verify exact trim box coordinates")
    if decimal_profile:
        # With all three exact-valued keys removed, Poppler must use its default
        # media size. A near match hidden by pdfinfo's rounding cannot pass.
        masked = _hide_box(masked, b"MediaBox", media)
        if _page_boxes(_probe(command, pdf=masked), page) != dict.fromkeys(after_crop, (0, 0, 612, 792)):
            raise ValueError("could not verify exact decimal media box coordinates")


def _normalized_text(raw: bytes) -> str:
    return " ".join(raw.decode("utf-8").replace("\x08", "\x7f").split())


def _is_decimal_footer(slug: str) -> bool:
    return _sha(slug.encode("utf-8")) in _DECIMAL_FOOTER_SHA256


def _text_proof(source: Path, selection: list[str], media: Box, trim: Box, *, raw: bytes | None = None) -> dict:
    args = ["pdftotext", *selection, "-enc", "UTF-8"]
    bbox = _probe([*args, "-bbox", str(source), "-"])
    # One known InDesign slug emits a literal backspace after the page label.
    # Preserve it as a legal XML character which the grammar permits only there.
    root = ET.fromstring(bbox.replace(b"\x08", b"&#127;"))
    pages = list(root.iter(_XHTML + "page"))
    decimal_profile = raw is not None
    if len(pages) != 1 or len(pages[0]) != (8 if decimal_profile else 13):
        raise ValueError("unexpected press text layout")
    page = pages[0]
    width, height = map(float, media[2:])
    if decimal_profile:
        # pdftotext reports MediaBox dimensions to six places. The raw PDF
        # declaration is independently verified before checking the raster.
        width, height = (round(value, 6) for value in (width, height))
    if (float(page.attrib["width"]), float(page.attrib["height"])) != (width, height):
        raise ValueError("text and media dimensions disagree")

    left, bottom, right, top = trim
    trim_bottom = float(media[3] - bottom)
    previous_x = left
    layout = []
    for word in page:
        if word.tag != _XHTML + "word" or len(word) or not word.text:
            raise ValueError("unrecognized word evidence")
        x1, y1, x2, y2 = (float(word.attrib[key]) for key in ("xMin", "yMin", "xMax", "yMax"))
        if not (previous_x <= x1 < x2 <= right and trim_bottom < y1 < y2 < height):
            raise ValueError("text is outside the expected slug line")
        previous_x = x2
        layout.append([word.text.strip(), x1, y1, x2, y2])
    if max(word[2] for word in layout) >= min(word[4] for word in layout):
        raise ValueError("text spans multiple lines")
    slug = " ".join(word[0] for word in layout)
    if decimal_profile:
        if not _is_decimal_footer(slug):
            raise ValueError("unrecognized decimal-profile press footer")
    else:
        match = _SLUG.fullmatch(slug)
        if (match is None or Fraction(match["width"]) * 72 != right - left
                or Fraction(match["height"]) * 72 != top - bottom):
            raise ValueError("text does not identify the declared trim size")

    if raw is None:
        raw = _raw_text(source, selection)
    if _normalized_text(raw) != slug:
        raise ValueError("raw text and positioned text disagree")
    return {"text_sha256": _sha(raw), "layout_sha256": _json_sha(layout), "word_count": len(layout)}


def _raster_proof(source: Path, selection: list[str], media: Box, trim: Box) -> dict:
    width, height = (ceil(points * _PIXELS_PER_POINT) for points in media[2:])
    # Cover every pixel touched by the trim area, rounding outwards from the
    # exact PDF coordinates. Measure Y from the media edge in points first.
    left = floor(trim[0] * _PIXELS_PER_POINT)
    right = ceil(trim[2] * _PIXELS_PER_POINT)
    row_start = floor((media[3] - trim[3]) * _PIXELS_PER_POINT)
    row_end = ceil((media[3] - trim[1]) * _PIXELS_PER_POINT)
    if not (0 < left < right < width and 1 < row_start < row_end < height):
        raise ValueError("trim has no room for the raster boundary checks")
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


def _eligible_geometry(boxes: dict[str, Box]) -> bool:
    x, y, width, height = boxes["MediaBox"]
    left, bottom, right, top = boxes["TrimBox"]
    return (x == 0 and y == 0 and boxes["CropBox"] == boxes["TrimBox"] and 0 < left < right < width
            and 0 < bottom < top < height
            and ceil(width * _PIXELS_PER_POINT) * ceil(height * _PIXELS_PER_POINT) <= _MAX_PIXELS)


def _has_fractions(boxes: dict[str, Box]) -> bool:
    return any(value != int(value) for box in boxes.values() for value in box)


def _raw_text(source: Path, selection: list[str]) -> bytes:
    return _probe(["pdftotext", *selection, "-enc", "UTF-8", "-raw", str(source), "-"])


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
        if not _eligible_geometry(boxes):
            return None
        decimal_profile = _has_fractions(boxes)
        if decimal_profile:
            raw = _raw_text(source, selection)
            if not _is_decimal_footer(_normalized_text(raw)):
                return None
        else:
            media, trim = (tuple(map(int, boxes[key])) for key in ("MediaBox", "TrimBox"))
            text = _text_proof(source, selection, media, trim)
        with source.open("rb") as stream:
            pdf = stream.read(_MAX_PDF_BYTES + 1)
        if len(pdf) != before[2]:
            return None
        if decimal_profile:
            exact = {key: _exact_decimal_box(pdf, key.encode("ascii"), box) for key, box in boxes.items()}
            if not _eligible_geometry(exact):
                return None
            media, trim = exact["MediaBox"], exact["TrimBox"]
            text = _text_proof(source, selection, media, trim, raw=raw)
        _verify_declared_boxes(pdf, [*info_command, "-"], page, media, trim, decimal_profile=decimal_profile)
        raster = _raster_proof(source, selection, media, trim)
        if _source_stamp(source) != before:
            return None
    except (OSError, ValueError, KeyError, RuntimeError, ET.ParseError, subprocess.SubprocessError):
        return None

    media_coords = list(map(str, media)) if decimal_profile else list(media)
    trim_coords = list(map(str, trim)) if decimal_profile else list(trim)
    geometry = {"media_box": media_coords, "crop_box": trim_coords, "trim_box": trim_coords.copy(), "rotation": 0}
    return {"kind": "press-trim-blank", "version": 2 if decimal_profile else 1, "page": page, "source_sha256": _sha(pdf),
            "geometry": geometry, "geometry_sha256": _json_sha(geometry), "raster": raster, "text": text}
