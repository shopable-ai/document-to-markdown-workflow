#!/usr/bin/env python3
"""Derive supplemental evidence for genuinely blank, unrendered PDF pages."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import subprocess
import tempfile

try:
    from . import pdf_hybrid_visual_audit as audit
except ImportError:  # direct script
    import pdf_hybrid_visual_audit as audit


SCHEMA = "pdf-hybrid-reader-blank-page-proof"
DPI = 220
WHITESPACE = b" \t\r\n\f"


def _raster(source: Path, page: int) -> dict:
    from PIL import Image

    selection = ["-f", str(page), "-l", str(page)]
    text = subprocess.run(["pdftotext", *selection, str(source), "-"],
                          capture_output=True, check=True, timeout=30)
    if text.stderr or text.stdout.strip(WHITESPACE):
        raise ValueError(f"page {page}: live PDF text layer is not verifiably blank")
    with tempfile.TemporaryDirectory(prefix="pdf-blank-proof-") as temporary:
        prefix = Path(temporary) / "render"
        render = subprocess.run(["pdftoppm", *selection, "-r", str(DPI), "-png", "-singlefile",
                                 str(source), str(prefix)], capture_output=True, check=True, timeout=60)
        with Image.open(prefix.with_suffix(".png")) as raster:
            if (render.stderr or raster.mode != "RGB" or min(raster.size) < 1
                    or raster.getextrema() != ((255, 255),) * 3):
                raise ValueError(f"page {page}: live PDF raster is not completely white")
            return {"dpi": DPI, "pixel_size": list(raster.size), "rgb_sha256": audit.sha(raster.tobytes())}


def build(root: Path, source: Path, original: dict, original_sha: str, pages: list[int]) -> dict:
    """Derive a proof after the caller has independently replayed the original audit."""
    import pdfplumber

    if (not pages or any(type(page) is not int for page in pages) or pages != sorted(set(pages))
            or not set(pages).issubset(original.get("unverified_no_page_image", []))):
        raise ValueError("blank proof pages must be a nonempty ordered subset of the original unverified pages")
    source_sha = audit.digest(source)
    index = audit.package_path(root, "index.md").read_bytes()
    index_sha = audit.sha(index)
    if original.get("source_sha256") != source_sha or original.get("index_sha256") != index_sha:
        raise ValueError("original reader audit does not bind the live source and engineering index")
    markdown = index.decode("utf-8")
    markers = list(audit.MARKER.finditer(markdown))
    rows = {row["page"]: row for row in original["pages"]}
    bodies = {}
    for i, marker in enumerate(markers):
        if int(marker[1]) in pages:
            end = markers[i + 1].start() if i + 1 < len(markers) else len(markdown)
            bodies[int(marker[1])] = markdown[marker.end():end].encode()
    proofs = []
    with pdfplumber.open(source, pages=pages) as pdf:
        if [page.page_number for page in pdf.pages] != pages:
            raise ValueError("live PDF pages do not match the requested proof pages")
        for pdf_page in pdf.pages:
            page = pdf_page.page_number
            row, body = rows[page], bodies[page]
            raw_route = audit.package_path(root, f"evidence/page-routes/p{page:03d}.json").read_bytes()
            route, route_sha = json.loads(raw_route), audit.sha(raw_route)
            unit = audit.package_path(root, f"page-units/p{page:03d}.md").read_bytes()
            unit_sha, body_sha = audit.sha(unit), audit.sha(body)
            unit_marker = rb"<!-- page:" + str(page).encode() + rb" -->[ \t]*\r?\n[ \t\r\n\f]*"
            if (route.get("route") != "native-only" or route.get("status") != "passed"
                    or route.get("page") != page or route.get("source_sha256") != source_sha
                    or route.get("page_unit_sha256") != unit_sha or row.get("route_sha256") != route_sha
                    or row.get("body_sha256") != body_sha or row.get("asset") is not None
                    or row.get("reader_action") != "no-reference-unverified"
                    or body.strip(WHITESPACE) or re.fullmatch(unit_marker, unit) is None):
                raise ValueError(f"page {page}: original blank page, unit or route binding failed")
            if any(pdf_page.objects.values()) or pdf_page.annots:
                raise ValueError(f"page {page}: live PDF has objects or annotations")
            proofs.append({"page": page, "route_sha256": route_sha, "unit_sha256": unit_sha,
                           "body_sha256": body_sha, "raster": _raster(source, page)})
    if audit.digest(source) != source_sha:
        raise ValueError("source PDF changed during blank page verification")
    return {"schema": SCHEMA, "version": 1, "source_sha256": source_sha, "index_sha256": index_sha,
            "original_audit_sha256": original_sha, "pages": proofs}


def main() -> int:
    try:
        from . import pdf_hybrid_output_validator as validator
    except ImportError:
        import pdf_hybrid_output_validator as validator
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--pages", nargs="+", type=int, required=True)
    parser.add_argument("--output", type=Path, required=True, help="a new candidate file outside the package")
    args = parser.parse_args()
    try:
        root, source, output = args.package.resolve(), args.source.resolve(), args.output.resolve()
        if output.is_relative_to(root) or any(p.samefile(root) for p in output.parents if p.exists()):
            raise ValueError("build the candidate outside the original package")
        original, original_sha = validator.read_reader_audit(root / validator.READER_AUDIT)
        result = build(root, source, original, original_sha, args.pages)
        independent = validator.validate_package(root, source)
        if (independent.get("status") != "needs-review" or independent.get("engineering_status") != "passed"
                or independent["reader_visual"]["audit_sha256"] != original_sha):
            raise ValueError("original package must reach independently verified reader needs-review")
        with output.open("x", encoding="utf-8") as handle:
            json.dump(result, handle, indent=2)
            handle.write("\n")
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"blank proof refused: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
