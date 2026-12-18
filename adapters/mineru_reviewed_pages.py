"""Replay a local visual review against the exact source page and base reader."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

if __package__:
    from .mineru_front_matter import FrontMatterRecovery, _pdf_tool
else:
    from mineru_front_matter import FrontMatterRecovery, _pdf_tool


REVIEWED_PAGE_PROOF = "reviewed-source-page"


class InvalidPageReview(ValueError):
    """A receipt must be corrected before this review can continue."""


def render_review_page(source: Path, page: int) -> bytes:
    return _pdf_tool("pdftoppm", "-f", str(page), "-l", str(page), "-singlefile",
                     "-scale-to", "1600", "-png", str(source))


def _review_action(page: int, original: bytes, review: object) -> str:
    if not isinstance(review, dict) or not isinstance(review.get("note"), str) or not review["note"].strip():
        raise InvalidPageReview(f"invalid visual review for physical page {page}")
    keys = {"action", "note", "png_sha256"}
    action = review.get("action")
    if ((action == "omit-noncontent" and review.keys() != keys)
            or (action == "keep-page-image" and review.keys() != keys | {"offset"})
            or action not in ("omit-noncontent", "keep-page-image")
            or not isinstance(review.get("png_sha256"), str)
            or not re.fullmatch(r"[0-9a-f]{64}", review["png_sha256"])):
        raise InvalidPageReview(f"invalid visual disposition for physical page {page}")
    if action == "keep-page-image":
        offset = review["offset"]
        asset = f"repairs/page-{page:06d}.png"
        if (type(offset) is not int or not 0 <= offset <= len(original) or asset.encode("ascii") in original
                or (offset not in (0, len(original)) and not re.search(rb"(?:\r?\n){2}$", original[:offset]))):
            raise InvalidPageReview(f"visual review requires a Markdown block boundary for physical page {page}")
    return action


def reviewed_page(
    source: Path, page: int, original: bytes, review: dict,
) -> tuple[dict, FrontMatterRecovery | None]:
    action = _review_action(page, original, review)
    png = render_review_page(source, page)
    proof = {"kind": REVIEWED_PAGE_PROOF, "page": page, **review}
    if action == "keep-page-image":
        return proof, reviewed_image_recovery(original, proof, png)
    _check_review_raster(page, png, review["png_sha256"])
    return proof, None


def _check_review_raster(page: int, png: bytes, digest: str) -> None:
    if (not png.startswith(b"\x89PNG\r\n\x1a\n")
            or hashlib.sha256(png).hexdigest() != digest):
        raise InvalidPageReview(f"visual review raster differs from physical page {page}")


def reviewed_image_recovery(original: bytes, proof: dict, png: bytes) -> FrontMatterRecovery:
    """Project a bound keep-page-image proof using a live or checkpoint raster."""
    page, offset = proof["page"], proof["offset"]
    _check_review_raster(page, png, proof["png_sha256"])
    asset = f"repairs/page-{page:06d}.png"
    eol = b"\r\n" if original.partition(b"\n")[0].endswith(b"\r") else b"\n"
    separator = eol * 2
    prefix = separator if offset == len(original) and not original.endswith(separator) else b""
    fragment = prefix + f"![原 PDF 第 {page} 页]({asset})".encode() + separator
    return FrontMatterRecovery(proof, asset, png, offset, fragment)


def bound_reviews(receipt: dict | None, binding: dict, original: bytes | None = None) -> dict:
    if receipt is None:
        return {}
    fingerprints = {key: binding[key] for key in ("source_sha256", "archive_sha256", "index_sha256")}
    if (not isinstance(receipt, dict) or set(receipt) != fingerprints.keys() | {"method", "pages"}
            or receipt.get("method") != "visual-inspection"
            or any(receipt.get(key) != digest for key, digest in fingerprints.items())
            or not isinstance(receipt.get("pages"), dict) or not receipt["pages"]
            or not receipt["pages"].keys() <= {str(page) for page in binding["target_pages"]}):
        raise InvalidPageReview("visual review does not match the source, base reader, or suspicious pages")
    pages = receipt["pages"]
    if original is not None:
        previous_offset = 0
        for page in sorted(pages, key=int):
            review = pages[page]
            if _review_action(int(page), original, review) == "keep-page-image":
                offset = review["offset"]
                if offset < previous_offset:
                    raise InvalidPageReview("page recovery insertion positions disagree with physical page order")
                previous_offset = offset
    return pages
