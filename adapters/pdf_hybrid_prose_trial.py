#!/usr/bin/env python3
"""Build or independently verify a package-external native prose reader trial."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import ExitStack, closing, contextmanager
import ctypes
import fcntl
import html
import json
from pathlib import Path
import re
import shutil
import sys
import unicodedata
from xml.etree import ElementTree as ET

import numpy as np
import pypdfium2 as pdfium
from pypdfium2 import raw

if __package__:
    from . import pdf_hybrid_visual_audit as audit, pdf_hybrid_output_validator as validator
    from . import pdf_hybrid_reader_export as reader, pdf_resource_slots as slots
else:
    import pdf_hybrid_visual_audit as audit
    import pdf_hybrid_output_validator as validator
    import pdf_hybrid_reader_export as reader
    import pdf_resource_slots as slots

SCHEMA = "page-hybrid-native-prose-trial"
VERSION = 1
INCREMENTAL_VERSION = 2
SUPPORTED_VERSIONS = (VERSION, INCREMENTAL_VERSION)
BASELINE_REASONS = {"unproven-text-or-reading-order-coverage", "ambiguous-visual-increment"}
SUPPLEMENT = re.compile(r"(?m)^#{1,6} +视觉补充 *$")
MARKDOWN_FORMAT = re.compile(
    r"(?m)^(?:[ \t]|#{1,6}(?:[ \t]|$)|>|(?:[-+*]|[0-9]+[.)])(?:[ \t]|$)|[=-]+[ \t]*$)"
    r"|[\x60*_|\[\]\\<&]|~~| {2}$"
)
# Narrow pilot scope: the observed regular book faces. The raw PDFium weight
# field for DroidSansFallback is not a CSS weight (it reports 6980 here).
REGULAR_FONTS = {b"DroidSansFallback": 6980, b"LiberationSerif": 340}


def _precheck(row: dict) -> bool:
    return _eligible_history(row) and row['visual'].get('non_text_ink_pixels') == 0


def _eligible_history(row: dict) -> bool:
    visual = row.get("visual") or {}
    return (row.get("asset") is not None and row.get("reader_action") == "retain"
            and row.get("reason_code") in BASELINE_REASONS
            and visual.get('structured') is False
            and all(visual.get(key) == 0 for key in (
                'non_text_rule_count', 'intersecting_rules', 'ignored_edge_rules')))


def _route_candidate(route: dict) -> bool:
    signals = route.get("signals") or {}
    vectors = signals.get("pdf_vector_objects") or {}
    annotations = signals.get(audit.PAGE_ANNOTATION_SIGNAL) or {}
    table = route.get("table_detection") or {}
    rendered = route.get("rendered_structure") or {}
    return (route.get("route") == "native-plus-visual" and route.get("native_body_sufficient") is True
            and (route.get("image_stats") or {}).get("image_count") == 0 and not signals.get("pdfimages_probe")
            and vectors.get("version") == "pdfplumber-vector-v1" and vectors.get("status") == "complete"
            and vectors.get("counts") == {"line": 0, "rect": 1, "curve": 0}
            and annotations == {"version": 1, "status": "complete", "candidate_count": 0}
            and table.get("status") == "complete" and table.get("present") is False
            and rendered.get("status") == "passed" and rendered.get("visual_structure_present") is False
            and signals.get("page_image_required") is True
            and (signals.get("native_text_visibility") or {}).get("status") in {"visible", "unknown"})


def _locked_route(package: Path, row: dict) -> dict:
    page = row["page"]
    path = reader._file(package, f"evidence/page-routes/p{page:03d}.json")
    payload = path.read_bytes()
    if audit.sha(payload) != row["route_sha256"]:
        raise ValueError(f"historical route hash mismatch: {path}")
    return json.loads(payload)


def _text(value: str) -> str:
    # Ignore CJK print wraps and indentation. Preserve spaces between ASCII
    # print characters, all punctuation, and the original Unicode characters.
    parts = re.split(r"\s+", unicodedata.normalize("NFC", value).strip())
    return "".join((" " if i and parts[i-1][-1].isascii() and part[0].isascii() else "") + part
                   for i, part in enumerate(parts) if part)


def _plain_paragraphs(body: str, asset: str) -> tuple[str, list[str]]:
    lines = body.splitlines()
    images = [i for i, line in enumerate(lines) if (m := reader.STANDALONE_PAGE_IMAGE.fullmatch(line))
              and m[1] == asset]
    if len(images) != 1:
        raise ValueError("expected exactly one standalone page image")
    del lines[images[0]]
    text = "\n".join(lines).strip("\n")
    paragraphs = re.split(r"\n[ \t]*\n+", text) if text else []
    return text, paragraphs


def _plain_layout(paragraphs: list[str], native: audit.TextEvidence, plain: str) -> bool:
    # Match paragraph boundaries, using the plain extraction's blank lines and
    # the coordinate extraction's actual lines. No table-like gaps or columns.
    if len(paragraphs) < 3 or any(MARKDOWN_FORMAT.search(para) for para in paragraphs):
        return False
    if [_text(p) for p in paragraphs] != [_text(p) for p in re.split(r"\n[ \t]*\n+", plain.strip())]:
        return False
    left = min(row[0].x0 for row in native.rows)
    previous = -1.0
    for row in native.rows:
        if (row[0].x0 - left > .085 or max(b.y1 for b in row) - min(b.y0 for b in row) > .034
                or row[0].y0 <= previous or any(b.x0 <= a.x0 or b.x0 - a.x1 > .038
                                              for a, b in zip(row, row[1:]))):
            return False
        previous = row[0].y0
    return True


def _color(obj) -> tuple[int, ...]:
    channels = [ctypes.c_uint() for _ in range(4)]
    if not raw.FPDFPageObj_GetFillColor(obj, *(ctypes.byref(c) for c in channels)):
        raise ValueError("cannot read PDF object fill")
    return tuple(c.value for c in channels)


def _render(page) -> np.ndarray:
    with closing(page.render(scale=220/72, may_draw_forms=False)) as bitmap:
        return np.asarray(bitmap.to_pil().convert("RGB")).copy()


def _visual_pdfium(page, text_page, full_text: str) -> dict:
    objects = list(page.get_objects(max_depth=1))
    if (page.get_rotation() != 0 or tuple(page.get_bbox()[:2]) != (0.0, 0.0)
            or raw.FPDFPage_GetAnnotCount(page) != 0 or not objects
            or objects[0].type != raw.FPDF_PAGEOBJ_PATH
            or any(obj.type != raw.FPDF_PAGEOBJ_TEXT for obj in objects[1:])
            or not objects[1:]):
        raise ValueError("page has annotations, forms, non-prose objects or unsupported geometry")
    background = objects[0]
    fill, stroke = ctypes.c_int(), ctypes.c_int()
    if (not raw.FPDFPath_GetDrawMode(background, ctypes.byref(fill), ctypes.byref(stroke))
            or fill.value not in (1, 2) or stroke.value or _color(background) != (255, 255, 255, 255)
            or raw.FPDFPageObj_HasTransparency(background)):
        raise ValueError("the leading path is not opaque white fill without stroke")
    styles = set()
    for obj in objects[1:]:
        a, b, c, d, _, _ = obj.get_matrix().get()
        size = ctypes.c_float()
        font = raw.FPDFTextObj_GetFont(obj)
        if (not font or not raw.FPDFTextObj_GetFontSize(obj, ctypes.byref(size))
                or not (0 < a == d and b == c == 0) or not 8 <= a * size.value <= 22
                or raw.FPDFTextObj_GetTextRenderMode(obj) != 0 or _color(obj) != (0, 0, 0, 255)
                or raw.FPDFPageObj_HasTransparency(obj)):
            raise ValueError("text paint, font or transform has not been proven to be ordinary prose")
        angle = ctypes.c_int()
        if not raw.FPDFFont_GetItalicAngle(font, ctypes.byref(angle)):
            raise ValueError("font angle is unavailable")
        name = ctypes.create_string_buffer(128)
        length = raw.FPDFFont_GetBaseFontName(font, name, len(name))
        weight = REGULAR_FONTS.get(name.value)
        if (not 0 < length <= len(name) or angle.value != 0 or weight is None
                or weight != raw.FPDFFont_GetWeight(font) or raw.FPDFFont_GetFlags(font) != 4):
            raise ValueError("font style may encode visual emphasis")
        styles.add(round(a * size.value, 2))
    if len(styles) != 1:
        raise ValueError("mixed font sizes may encode visual structure")

    width, height = page.get_size()
    if width * height * (220/72)**2 > 12_000_000:
        raise ValueError("live source render exceeds trial pixel limit")
    printed = _render(page)
    if not raw.FPDFPageObj_SetIsActive(background, False):
        raise ValueError("could not isolate the leading path")
    try:
        if not np.array_equal(printed, _render(page)):
            raise ValueError("leading path contributes visible pixels")
    finally:
        if not raw.FPDFPageObj_SetIsActive(background, True):
            raise ValueError("could not restore the in-memory path")
    h, w, _ = printed.shape
    ink = np.any(printed < 224, axis=2)
    count = 0
    for index in range(text_page.count_chars()):
        unicode_value = raw.FPDFText_GetUnicode(text_page, index)
        if not unicode_value or unicode_value > 0x10ffff:
            raise ValueError("PDFium source has undecodable characters")
        if chr(unicode_value).isspace():
            continue
        x0, y0, x1, y1 = text_page.get_charbox(index)
        if not (0 <= x0 < x1 <= width and 0 <= y0 < y1 <= height):
            raise ValueError("live glyph box is outside the visible page")
        if not ink[int((height-y1)/height*h):int((height-y0)/height*h)+1,
                   int(x0/width*w):int(x1/width*w)+1].any():
            raise ValueError("a live source glyph has no visible ink")
        count += 1
    if count != len(audit.strict_norm(full_text)):
        raise ValueError("live glyph count disagrees with extracted text")
    return {"visible_glyphs": count, "white_path_render_identical": True, "uniform_text_size_pt": styles.pop()}


def _assess(package: Path, pdf, page: int, row: dict, body: str, route: dict,
            source_sha: str, *, force: bool = False) -> dict:
    result = {"page": page, "historical_reason": row["reason_code"], "asset": row.get("asset"),
              "asset_sha256": row.get("asset_sha256"), "route_sha256": row["route_sha256"],
              "body_sha256": row["body_sha256"], "action": "retain", "review": False}
    if (page <= 1 or not _route_candidate(route)
            or not (_eligible_history(row) if force else _precheck(row))):
        return {**result, "reason": "outside-native-prose-trial-scope"}
    try:
        if audit.sha(body.encode()) != row["body_sha256"] or route["source_sha256"] != source_sha:
            raise ValueError("page body or source binding differs")
        image = reader._file(package, row["asset"])
        if audit.digest(image) != row["asset_sha256"] or route["visual_asset_sha256"] != row["asset_sha256"]:
            raise ValueError("source render SHA-256 differs")
        body_text, paragraphs = _plain_paragraphs(body, row["asset"])
        with closing(pdf[page-1]) as live_page, closing(live_page.get_textpage()) as live_text:
            extracted = live_text.get_text_range(errors="strict")
            live = _text(extracted)
            if not live or '�' in live:
                raise ValueError("no reliable live PDFium text")
            supplement = SUPPLEMENT.search(body_text)
            result.update(live_exact=_text(body_text) == live,
                          live_characters=len(audit.strict_norm(extracted)),
                          markdown_characters=len(audit.strict_norm(body_text)),
                          exact_before_visual_supplement=(
                              _text(body_text[:supplement.start()]) == live if supplement else None))
            try:
                native, hashes = audit.cached_native(package, route, page, source_sha, strict=True)
                result["native_evidence_sha256"] = hashes
            except (OSError, ValueError, KeyError, TypeError, ET.ParseError) as exc:
                native = None
                result["native_diagnostic"] = str(exc)
            if not result["live_exact"]:
                return {**result, "review": True, "reason": "live-pdf-and-full-markdown-differ"}
            if native is None:
                return {**result, "review": True, "reason": "native-text-or-geometry-unverified"}
            native_path = next(iter(hashes))
            native_payload = (package / native_path).read_bytes()
            if audit.sha(native_payload) != hashes[native_path]:
                raise ValueError("native payload changed during trial")
            if (not _plain_layout(paragraphs, native, json.loads(native_payload)["text"])
                    or _text(json.loads(native_payload)["text"]) != live):
                return {**result, "review": True, "reason": "native-prose-paragraphs-or-order-unverified"}
            result["live_visual"] = _visual_pdfium(live_page, live_text, extracted)
        metrics = audit.visual_metrics(image, native, scan_guard=True)
        result["locked_render_visual"] = metrics
        if (not metrics["clear"] or any(metrics[key] for key in ("non_text_ink_pixels", "non_text_rule_count",
                     "ignored_edge_rules", "intersecting_rules", "faint_residual_peak"))):
            return {**result, "review": True, "reason": "locked-render-extra-visual-content-not-excluded"}
        return {**result, "action": "omit", "reason": "live-pdf-native-prose-and-locked-render-proven"}
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, pdfium.PdfiumError) as exc:
        return {**result, "review": True, "reason": "trial-evidence-unavailable-or-visual-content-detected",
                "diagnostic": str(exc)}


def _scope_exclusions(page: int, row: dict, route: dict) -> list[str]:
    signals = route.get('signals') or {}
    visual = row.get('visual') or {}
    exclusions = []
    if page <= 1:
        exclusions.append('cover-page')
    if row.get('asset') is None or row.get('reader_action') != 'retain':
        exclusions.append('no-historical-retained-page-image')
    if (route.get('image_stats') or {}).get('image_count', 0) > 0:
        exclusions.append('embedded-images')
    if ((route.get('table_detection') or {}).get('present') is True
            or 'table-or-matrix-structure-present' in (route.get('reason_codes') or [])):
        exclusions.append('table-detected')
    if (signals.get(audit.PAGE_ANNOTATION_SIGNAL) or {}).get('candidate_count', 0) > 0:
        exclusions.append('page-annotations')
    if (visual.get('structured') or any(visual.get(k) for k in (
            'non_text_rule_count', 'intersecting_rules', 'ignored_edge_rules'))
            or (route.get('rendered_structure') or {}).get('visual_structure_present') is True):
        exclusions.append('visual-structure-or-rules')
    return exclusions or ['route-or-historical-evidence-outside-proven-prose-shape']


def _assess_incremental(package: Path, pdf, page: int, row: dict, body: str, route: dict,
                        source_sha: str) -> dict:
    # Historical OCR residue can select a page for replay, never authorize
    # omission. Use the same stricter proof as an explicit v1 selection.
    result = _assess(package, pdf, page, row, body, route, source_sha, force=True)
    if result['reason'] == 'outside-native-prose-trial-scope':
        return {**result, 'scope_exclusions': _scope_exclusions(page, row, route)}
    result['historical_ocr_residual_pixels'] = row['visual'].get('non_text_ink_pixels')
    if result.get('exact_before_visual_supplement') and not result['live_exact']:
        result['reason'] = 'visual-supplement-after-complete-native-text'
        rendered_text, _ = _plain_paragraphs(body, row['asset'])
        result['markdown_decoded_characters'] = len(audit.strict_norm(html.unescape(rendered_text)))
        # Prove the route trigger separately without accepting a partial body
        # or treating PDFium paint as a substitute for the locked-raster gate.
        try:
            with closing(pdf[page-1]) as live_page, closing(live_page.get_textpage()) as live_text:
                result['live_visual'] = _visual_pdfium(live_page, live_text, live_text.get_text_range(errors='strict'))
        except (OSError, ValueError, RuntimeError, pdfium.PdfiumError) as exc:
            result['live_visual_diagnostic'] = str(exc)
    return result


def _auto_screen(row: dict, version: int) -> bool:
    return _eligible_history(row) if version == INCREMENTAL_VERSION else _precheck(row)


@contextmanager
def _idle_lock(path: Path):
    with reader._file(path.parent, path.name).open('rb') as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError(f"active or unverifiable collection/package lock: {path}") from exc
        yield


def _no_writer(root: Path) -> None:
    owners = root / '.pdf-task-locks'
    if owners.is_symlink() or (owners.exists() and (not owners.is_dir() or any(owners.iterdir()))):
        raise ValueError(f"active or unverifiable package writer: {root}")


def _json(path: Path) -> tuple[dict, str]:
    data = reader._file(path.parent, path.name).read_bytes()
    value = json.loads(data)
    if not isinstance(value, dict):
        raise ValueError(f"expected a JSON object: {path}")
    return value, audit.sha(data)


class Collection:
    def __init__(self, root: Path):
        self.root = root.resolve(strict=True)
        self.conversions = self.root / 'conversions'
        self.delivery = self.root / 'Markdown成品'
        self.ledger_path = self.conversions / '_consolidated/source-consolidation.json'
        self.manifest_path = self.delivery / 'collection-manifest.json'

    def read(self) -> None:
        # Read inside the existing shared collection lock. Never create or
        # rewrite a lock, manifest, acceptance record, or package artifact.
        ledger, self.ledger_sha = _json(self.ledger_path)
        manifest, self.manifest_sha = _json(self.manifest_path)
        self.sources = ledger['sources']
        self.source_root = Path(manifest['source_root']).resolve(strict=True)
        items = manifest['items']
        self.items = {item['source_path']: item for item in items}
        registered = ledger['registered_run_roots']
        if registered != [str(self.conversions / 'hybrid')]:
            raise ValueError('trial supports the single registered hybrid batch shape only')
        listed = Path(ledger['source_list']).read_bytes()
        self.list_sha = audit.sha(listed)
        self.list_path = Path(ledger['source_list'])
        names = [line for line in listed.decode('utf-8').splitlines() if line]
        if (ledger['status'] != 'complete' or ledger['unaccepted_count'] != 0
                or manifest['status'] != 'passed' or manifest['mode'] != 'official'
                or manifest['delivery_root'] != str(self.delivery) or manifest['ledger_path'] != str(self.ledger_path)
                or manifest['source_list'] != ledger['source_list']
                or list(self.sources) != names or set(self.items) != self.sources.keys()
                or len(self.sources) != len(items) or len(items) != ledger['strict_accepted_count']
                or len(items) != ledger['expected_source_count'] or len(items) != manifest['published_count']
                or len(items) != manifest['expected_count']):
            raise ValueError('source list, strict ledger and official delivery manifest differ')
        books = set()
        packages = set()
        for name, row in self.sources.items():
            source, item = Path(name), self.items[name]
            relative = source.relative_to(self.source_root)
            book = relative.with_suffix('') / 'index.md'
            package = Path(row['selected_package_root'])
            if (not source.is_absolute() or '..' in relative.parts or source.suffix.lower() != '.pdf'
                    or row['status'] != 'strict-accepted' or row['selected_batch_root'] != registered[0]
                    or package.parent != Path(registered[0]) or package.name in {'.', '..'}
                    or item['status'] != 'passed' or item['run_root'] != str(package)
                    or item['source_sha256'] != row['source_sha256'] or item['relative_path'] != relative.as_posix()
                    or item['delivery_relative_path'] != book.as_posix()
                    or item['delivery_markdown'] != str(self.delivery / book)
                    or package in packages or book in books):
                raise ValueError(f'inconsistent one-to-one collection mapping: {source}')
            books.add(book)
            packages.add(package)

    def bindings(self) -> dict:
        return {'ledger_sha256': self.ledger_sha, 'official_manifest_sha256': self.manifest_sha,
                'source_list_sha256': self.list_sha, 'source_count': len(self.sources)}

    def unchanged(self) -> None:
        for path, digest in ((self.ledger_path, self.ledger_sha), (self.manifest_path, self.manifest_sha),
                             (self.list_path, self.list_sha)):
            if audit.digest(path) != digest:
                raise ValueError(f'collection input changed: {path}')

    def destination(self, path: Path) -> Path:
        if path.is_symlink():
            raise ValueError('trial destination is a symlink')
        path = path.resolve()
        for protected in (self.conversions, self.delivery, self.source_root):
            if (path.is_relative_to(protected) or protected.is_relative_to(path)
                    or any(p.exists() and p.samefile(protected) for p in (path, *path.parents))
                    or (path.exists() and any(path.samefile(p) for p in protected.parents))):
                raise ValueError(f'trial destination overlaps protected inputs: {path}')
        return path

    def historical(self, name: str) -> tuple[Path, dict, dict]:
        item = self.items[name]
        package = Path(item['run_root'])
        if package.resolve(strict=True) != package:
            raise ValueError(f'expected exact registered package path: {package}')
        _no_writer(package)
        _no_writer(package.parent)
        old, audit_sha = _json(package / validator.READER_AUDIT)
        accept, accepted_sha = _json(package / validator.READER_VALIDATION)
        engineering, engineering_sha = _json(package / 'reports/validation-result.json')
        sequence = old['selected_pages']
        if (old['version'] not in audit.SCAN_VERSIONS or old['schema'] != audit.SCHEMA
                or accept['audit_sha256'] != audit_sha or not accept['bytes_verified']
                or accept['projection_index_sha256'] != item['markdown_sha256']
                or old['source_sha256'] != item['source_sha256'] or engineering['source_sha256'] != item['source_sha256']
                or old['source'] != name or engineering['source'] != name
                or engineering['validator'] != 'pdf-hybrid-output-validator' or engineering['status'] != 'passed'
                or engineering['actual_full_pdf_coverage'] is not True or not engineering['checks']
                or not all(check is True for check in engineering['checks'].values())
                or engineering['index_sha256'] != old['index_sha256']
                or sequence != engineering['selected_pages'] or sequence != list(range(1, engineering['total_pages'] + 1))
                or sequence != [row['page'] for row in old['pages']]):
            raise ValueError(f'historical package does not match original accepted delivery: {package}')
        return package, old, {'historical_audit_sha256': audit_sha, 'historical_validation_sha256': accepted_sha,
                              'engineering_validation_sha256': engineering_sha}


def inventory(collection: Collection, version: int = VERSION) -> dict:
    books = []
    reasons: Counter = Counter()
    for name in collection.sources:
        package, old, _ = collection.historical(name)
        candidates, added = [], []
        for row in old['pages']:
            reasons[row['reason_code']] += 1
            if row['page'] > 1 and _auto_screen(row, version) and _route_candidate(_locked_route(package, row)):
                candidates.append(row['page'])
                if version == INCREMENTAL_VERSION and not _precheck(row):
                    added.append(row['page'])
        book = {'source': name, 'package': str(package), 'pages': len(old['pages']), 'candidate_pages': candidates}
        if version == INCREMENTAL_VERSION:
            book['additional_candidate_pages'] = added
        books.append(book)
    report = {'schema': SCHEMA, 'version': version, 'mode': 'inventory-only', **collection.bindings(),
              'pages': sum(row['pages'] for row in books), 'eligible_for_live_audit': sum(len(row['candidate_pages'])
              for row in books), 'sources_with_candidates': sum(bool(row['candidate_pages']) for row in books),
              'historical_reasons': dict(reasons), 'books': books}
    if version == INCREMENTAL_VERSION:
        report['additional_candidates'] = sum(len(row['additional_candidate_pages']) for row in books)
    return report


def _approved_lines(package: Path, original: reader.Projection, records: list[dict]) -> tuple[list[str], set[int]]:
    """Retain a candidate when the shipped image reference is shared or attached."""
    lines = re.split(r"(?<=\n)|(?<=\r)(?!\n)", original.index.decode('utf-8'))
    _, refs = reader._scan(lines)
    by_target = defaultdict(list)
    for ref in refs:
        by_target[ref.target].append(ref)
    identity_counts = Counter()
    identities = {}
    for asset in original.files:
        stat = reader._file(package, asset).stat()
        identities[asset] = (stat.st_dev, stat.st_ino)
        identity_counts[identities[asset]] += 1
    approved = set()
    for rec in records:
        if rec['action'] != 'omit':
            continue
        asset = rec['asset']
        try:
            line = reader._standalone_omission_line(lines, by_target[asset], rec['page'], asset)
            if asset not in identities or identity_counts[identities[asset]] != 1:
                raise ValueError('page image is missing from shipped assets or aliases another referenced asset')
        except ValueError as exc:
            rec.update(action='retain', review=True, reason='page-image-reference-not-exclusive', diagnostic=str(exc))
        else:
            approved.add(line)
    return lines, approved


@contextmanager
def evaluate(collection: Collection, source: Path, selection: list[int] | None, *, version: int = VERSION):
    name = str(source)
    package, old, hashes = collection.historical(name)
    item = collection.items[name]
    with ExitStack() as held:
        # Hold existing transaction gates in the package and its parent while
        # reading. Owner records are checked after obtaining the gates.
        for directory in (package.parent / '.pdf-task-lock-gates', package / '.pdf-task-lock-gates'):
            if directory.is_symlink():
                raise ValueError(f'package gate directory is a symlink: {directory}')
            for path in sorted(directory.glob('*.flock')):
                held.enter_context(_idle_lock(path))
        _no_writer(package)
        _no_writer(package.parent)
        held.enter_context(slots.acquire_local_pdf_slot(purpose='native-prose-reader-trial'))
        if audit.digest(source) != old['source_sha256']:
            raise ValueError('live PDF fingerprint differs from original accepted input')
        # Recheck the historical report with its recorded version, before
        # considering any trial decisions. Its semantic status is separate.
        baseline = validator.validate_reader_stage(package, source, old['selected_pages'])
        if baseline['status'] != 'passed' or baseline.get('bytes_verified') is not True:
            raise ValueError(f'original reader stage did not replay: {baseline}')
        shipped = collection.delivery / Path(item['delivery_relative_path']).parent
        if shipped.resolve(strict=True) != shipped:
            raise ValueError('official reader destination is not the manifest path')
        original = reader._project(package, old)
        if (audit.sha(original.index) != item['markdown_sha256'] or original.files != item['delivery_asset_sha256']
                or len(original.files) != item['delivery_asset_count']):
            raise ValueError('original projection differs from official manifest')
        reader._verify(shipped, original)
        complete = (package / 'index.md').read_bytes().decode('utf-8')
        markers = list(audit.MARKER.finditer(complete))
        if [int(marker[1]) for marker in markers] != old['selected_pages']:
            raise ValueError('unexpected original page sequence')
        chosen = set(selection or [])
        if selection is not None and not chosen <= set(old['selected_pages']):
            raise ValueError('trial page selection is outside this book')
        records = []
        with pdfium.PdfDocument(source) as pdf:
            if len(pdf) != len(markers):
                raise ValueError('live PDF page count differs from the accepted index')
            for i, row in enumerate(old['pages']):
                page = row['page']
                if ((selection is None and (page <= 1 or not _auto_screen(row, version)))
                        or (selection is not None and page not in chosen)):
                    continue
                route = _locked_route(package, row)
                if selection is None and not _route_candidate(route):
                    continue
                end = markers[i + 1].start() if i + 1 < len(markers) else len(complete)
                body = complete[markers[i].end():end]
                if version == INCREMENTAL_VERSION:
                    records.append(_assess_incremental(package, pdf, page, row, body, route, old['source_sha256']))
                else:
                    records.append(_assess(package, pdf, page, row, body, route, old['source_sha256'],
                                           force=selection is not None))

        if version == INCREMENTAL_VERSION:
            original_lines, approved = _approved_lines(package, original, records)
        removed = {rec['page'] for rec in records if rec['action'] == 'omit'}
        # Use the existing byte-only projection, after independent trial
        # assessment. This in-memory plan is not a historical audit report.
        projection_plan = {'index_sha256': old['index_sha256'], 'pages': [
            {**row, 'decision': 'candidate-remove', 'reader_action': 'omit', 'independent_text_evidence': True,
             'gates': dict.fromkeys(reader.REQUIRED_GATES, True)} if row['page'] in removed else row
            for row in old['pages']]}
        expected = reader._project(package, projection_plan)
        removed_targets = {rec['asset'] for rec in records if rec['action'] == 'omit'}
        if (set(expected.removed_pages) != removed | set(original.removed_pages)
                or {target: digest for target, digest in original.files.items() if target not in removed_targets}
                != expected.files):
            raise ValueError('trial projection includes changes beyond approved omissions')
        if version == INCREMENTAL_VERSION and (len(approved) != len(removed) or expected.index !=
                ''.join(line for i, line in enumerate(original_lines) if i not in approved).encode('utf-8')):
            raise ValueError('trial changes bytes beyond the approved image lines in the shipped index')
        _no_writer(package)
        _no_writer(package.parent)
        report = {'schema': SCHEMA, 'version': version, 'kind': 'package-external-trial',
                  'source': name, 'source_sha256': old['source_sha256'], 'package': str(package),
                  **collection.bindings(), **hashes, 'engineering_status': 'passed',
                  'historical_bytes_status': baseline['status'], 'historical_semantic_status': baseline['semantic_status'],
                  'pdfium_version': str(pdfium.PDFIUM_INFO), 'pdfium_python_version': str(pdfium.PYPDFIUM_INFO),
                  'selection': selection, 'index_sha256': audit.sha(expected.index), 'page_count': len(markers),
                  'audited': len(records), 'omitted': len(removed), 'audited_retained': len(records) - len(removed),
                  'audited_needs_review': sum(rec['review'] for rec in records),
                  'outside_trial': len(markers) - len(records), 'referenced_assets': len(expected.files),
                  'retained_page_images': sum(row['asset'] in expected.files for row in old['pages']),
                  'semantic_status': 'needs-review' if baseline['unresolved_pages'] and
                      (set(r['page'] for r in baseline['unresolved_pages']) - removed) else 'resolved',
                  'pages': records}
        if version == INCREMENTAL_VERSION:
            report.update(audited_out_of_scope=sum('scope_exclusions' in rec for rec in records),
                          not_audited=len(markers) - len(records),
                          baseline_index_sha256=item['markdown_sha256'])
        yield package, projection_plan, report
        _no_writer(package)
        _no_writer(package.parent)


def _execute(collection: Collection, args) -> dict:
    if args.mode == 'inventory':
        return inventory(collection, args.version)
    destination = collection.destination(args.destination)
    source = args.source.expanduser().resolve(strict=True)
    if args.mode == 'build':
        version = args.version
        old_trial = collection.root / '纯文字图清理-试验'
        if version == INCREMENTAL_VERSION and (
                old_trial in (destination, *destination.parents)
                or destination in old_trial.parents
                or (old_trial.exists() and any(p.exists() and p.samefile(old_trial) for p in destination.parents))):
            raise ValueError('trial destination overlaps the historical trial directory')
        if destination.exists():
            raise ValueError(f'trial destination already exists: {destination}')
        selection = None if args.pages == 'candidates' else sorted({int(p) for p in args.pages.split(',')})
        if destination.parent.resolve(strict=True) != destination.parent:
            raise ValueError('trial parent must be an existing ordinary directory')
    else:
        recorded, _ = _json(destination / 'trial-audit.json')
        version = recorded['version']
        if type(version) is not int or version not in SUPPORTED_VERSIONS:
            raise ValueError(f'unsupported trial report version: {version!r}')
        selection = recorded['selection']
    with evaluate(collection, source, selection, version=version) as (package, plan, report):
        if args.mode == 'build':
            destination.mkdir()
            try:
                projected = reader.export_reader(package, plan, destination / 'reader')
                if projected['status'] != 'passed' or projected['index_sha256'] != report['index_sha256']:
                    raise ValueError(f'trial export failed: {projected}')
                with (destination / 'trial-audit.json').open('x', encoding='utf-8') as handle:
                    json.dump(report, handle, ensure_ascii=False, indent=2)
                    handle.write('\n')
                collection.unchanged()
            except BaseException:
                shutil.rmtree(destination)
                raise
            verification = 'requires-independent-replay'
        else:
            if recorded != report:
                raise ValueError('trial audit differs from independent replay')
            projected = reader.validate_reader(package, plan, destination / 'reader')
            if projected['status'] != 'passed' or projected['index_sha256'] != report['index_sha256']:
                raise ValueError(f'trial reader differs from independent projection: {projected}')
            if {path.name for path in destination.iterdir()} != {'reader', 'trial-audit.json'}:
                raise ValueError('unexpected entries in trial directory')
            collection.unchanged()
            verification = 'passed'
        return {**{k: v for k, v in report.items() if k != 'pages'}, 'byte_verification': verification,
                'destination': str(destination), 'newly_omitted_pages': [rec['page'] for rec in report['pages']
                                                                       if rec['action'] == 'omit']}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--collection', type=Path, required=True)
    commands = parser.add_subparsers(dest='mode', required=True)
    discover = commands.add_parser('inventory', help='read only; list candidates without evaluating omission gates')
    discover.add_argument('--version', type=int, choices=SUPPORTED_VERSIONS, default=VERSION)
    for command in ('build', 'verify'):
        child = commands.add_parser(command)
        child.add_argument('--source', type=Path, required=True)
        child.add_argument('--destination', type=Path, required=True)
        if command == 'build':
            child.add_argument('--version', type=int, choices=SUPPORTED_VERSIONS, default=VERSION)
            child.add_argument('--pages', default='candidates', help='candidates or a comma-separated list')
    args = parser.parse_args()
    try:
        collection = Collection(args.collection)
        with _idle_lock(collection.conversions / '.pdf-collection-queue.lock'):
            collection.read()
            result = _execute(collection, args)
            collection.unchanged()
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, pdfium.PdfiumError) as exc:
        print(f'trial failed: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
