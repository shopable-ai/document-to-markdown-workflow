"""Screen ebook images and restore reviewed text to an existing reader Markdown."""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher, unified_diff
import fcntl
from hashlib import sha256
from html import unescape
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from time import monotonic
from unicodedata import normalize
from urllib.parse import unquote, urlsplit

from PIL import Image, ImageOps

from markdown_image_link_cleanup import check_reader_copy
from markdown_image_semantic_guard import SOURCE_POS, image_targets, parse_markdown, semantic_document
from ocr_markdown_structure import StructureError, group_rows, parse_candidates, reconstruct

BACKUPS = '.ebook-image-text-backup'
RASTER = {'.jpg', '.jpeg', '.png', '.webp', '.bmp', '.tiff', '.tif', '.gif'}
REVIEW_PRIORITY = ('heading-candidate', 'text-candidate', 'unresolved', 'visual-or-sparse-review')
CHAPTER = re.compile(r'^(?:第[0-9零〇一二三四五六七八九十百千兩两]+[章节節篇部卷回]|(?:chapter|section|part)\d+)', re.I)
NUMBERED = re.compile(r'^\s*(?:\d+(?:\.\d+)*(?:[.．、)）](?!\d)|\s)|[一二三四五六七八九十]+[、.．])\s*[^\W\d]')
CHAPTER_NUMBER = re.compile(r'^(?:第\s*(\d+)\s*章|chapter\s+(\d+)\b|(\d+)(?=\s))', re.I)


def digest(data: bytes) -> str:
    return sha256(data).hexdigest()


def write_json(path: Path, value: dict) -> None:
    with path.open('x', encoding='utf-8') as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write('\n')
        handle.flush()
        os.fsync(handle.fileno())


def top_blocks(document: dict):
    for index, block in enumerate(document['blocks']):
        if block['t'] == 'Div' and dict(block['c'][0][2]).get('wrapper') == '1' and len(block['c'][1]) == 1:
            block = block['c'][1][0]
        yield index, block


def inventory(document: dict) -> tuple[dict, dict]:
    standalone, headings = {}, {}
    for index, block in top_blocks(document):
        if block['t'] in {'Para', 'Plain'} and len(block['c']) == 1 and block['c'][0]['t'] == 'Image':
            standalone.update((position, index) for position in image_targets({'blocks': [block]}))
        if block['t'] == 'Header':
            pos = SOURCE_POS.fullmatch(dict(block['c'][1][2]).get('data-pos', ''))
            if pos:
                headings[int(pos[1])] = block['c'][0]
    return standalone, headings


def asset_path(root: Path, target: str) -> Path | None:
    try:
        url = urlsplit(target)
        path = Path(unquote(url.path, errors='strict'))
        if url.scheme or url.netloc or path.is_absolute() or path.suffix.lower() not in RASTER:
            return None
        resolved = (root / path).resolve(strict=True)
        if resolved.is_relative_to(root) and not resolved.is_relative_to(root / BACKUPS) and resolved.is_file():
            return resolved
    except (OSError, ValueError, RuntimeError):
        pass
    return None


def source_lines(source: str) -> list[str]:
    return re.findall(r'[^\r\n]*(?:\r\n|\n|\r)|[^\r\n]+$', source)


def normalized(text: str) -> str:
    return ''.join(char for char in normalize('NFKC', text).casefold() if char.isalnum())


def heading_match(display: str, text: str) -> float:
    title = CHAPTER.sub('', normalized(text))
    heading = CHAPTER.sub('', normalized(display.lstrip(' #0123456789.')))
    if len(title) < 5 or len(heading) < 5:
        return 0.0
    return SequenceMatcher(None, title, heading, autojunk=False).ratio()


def chapter_number(text: str) -> int | None:
    title = normalize('NFKC', text).lstrip(' #')
    match = CHAPTER_NUMBER.match(title)
    return int(next(part for part in match.groups() if part is not None)) if match else None


def recognize(executable: Path, path: Path) -> dict:
    result = subprocess.run([str(executable), str(path)], capture_output=True, check=True, timeout=45)
    return json.loads(result.stdout)


def retry_sparse_title(executable: Path, image: Image.Image) -> dict:
    # A zoomed inset can expose small, low-contrast vertical lettering missed at page scale.
    width, height = image.size
    left, top = width // 2, height // 3
    crop = ImageOps.autocontrast(ImageOps.grayscale(image.crop((left, top, width, height))))
    with tempfile.NamedTemporaryFile(suffix='.png') as temporary:
        crop.save(temporary.name)
        payload = recognize(executable, Path(temporary.name))
    for candidate in payload['candidates']:
        box = candidate['bbox']
        box['x'] = (left + crop.width * box['x']) / width
        box['y'] *= crop.height / height
        box['width'] *= crop.width / width
        box['height'] *= crop.height / height
    return payload


def ocr(executable: Path, path: Path) -> dict:
    try:
        payload = recognize(executable, path)
        primary = payload
        with Image.open(path) as image:
            width, height = image.size
            if height >= width * 1.2 and not payload.get('candidates'):
                payload = retry_sparse_title(executable, image)
        candidates = parse_candidates(payload) if payload.get('candidates') else []
        rows = group_rows(candidates) if candidates else []
        return {'ocr_status': payload['status'], 'rows': [' '.join(item.text for item in row) for row in rows],
                'row_spans': [len(row) for row in rows], 'image_size': [width, height], 'ocr': payload,
                'ocr_region': 'full' if payload is primary else 'lower-right-inset-autocontrast',
                **({'primary_ocr': primary} if payload is not primary else {})}
    except (ValueError, KeyError, OSError, subprocess.SubprocessError, StructureError) as exc:
        return {'ocr_status': 'failed', 'rows': [], 'error': str(exc)}


def priority(entry: dict, lines: list[str], headings: dict, expected: list[str]) -> str:
    if entry['ocr_status'] != 'complete' or not entry['rows']:
        return 'unresolved'
    rows = entry['rows']
    nearby = {near for image in entry['occurrences'] for near in headings if abs(near - image['line']) <= 12}
    compact = normalized(''.join(rows[:5]))
    single_numbered_row = (
        entry['row_spans'][0] == 1 and NUMBERED.match(rows[0])
        and not any(NUMBERED.match(row) for row in rows[1:3])
        and not any(NUMBERED.match(part) for part in rows[0].split(maxsplit=1)[1:])
    )
    titles = [lines[near - 1] for near in nearby] + expected
    candidates = entry['ocr']['candidates']
    width, height = entry['image_size']
    sparse_title_layout = (
        height >= width * 1.2 and len(candidates) <= 5 and 2 <= len(compact) <= 42
        and all(item['bbox']['x'] >= 0.40 and item['bbox']['y'] + item['bbox']['height'] <= 0.62 for item in candidates)
        and max(item['bbox']['height'] for item in candidates) >= 0.018
    )
    if CHAPTER.match(compact) or single_numbered_row or sparse_title_layout or any(
        heading_match(title, ''.join(rows)) >= 0.65 for title in titles
    ):
        return 'heading-candidate'
    left = [item['bbox']['x'] for item in candidates]
    centers = [item['bbox']['x'] + item['bbox']['width'] / 2 for item in candidates]
    aligned = max(left) - min(left) <= 0.12 or max(centers) - min(centers) <= 0.09
    if len(rows) >= 3 and aligned and all(spans == 1 for spans in entry['row_spans']) and sum(map(len, rows)) >= 20:
        return 'text-candidate'
    return 'visual-or-sparse-review'


def referenced_images(root: Path, document: dict, standalone: dict, only: list[str]) -> tuple[dict, list]:
    entries, unsupported = {}, []
    for position, target in sorted(image_targets(document).items()):
        asset = asset_path(root, target)
        if asset is None:
            unsupported.append({'line': position[0], 'target': target})
            continue
        relative = asset.relative_to(root).as_posix()
        if only and relative not in only:
            continue
        if relative not in entries:
            entries[relative] = {'size_bytes': asset.stat().st_size, 'occurrences': []}
        entry = entries[relative]
        entry['occurrences'].append({'line': position[0], 'target': target, 'standalone': position in standalone})
    if set(only) - entries.keys():
        raise ValueError(f'no supported Markdown image reference for {sorted(set(only) - entries.keys())}')
    return dict(sorted(entries.items(), key=lambda item: (item[1]['size_bytes'], item[0]))), unsupported


def size_inventory(md: Path, only: list[str]) -> dict:
    original = md.read_bytes()
    document = parse_markdown(original.decode('utf-8'))
    standalone, _ = inventory(document)
    entries, unsupported = referenced_images(md.parent, document, standalone, only)
    if md.read_bytes() != original:
        raise ValueError('Markdown changed during inventory')
    return {'markdown': str(md), 'markdown_sha256': digest(original), 'only': only,
            'unscanned_references': unsupported, 'size_order': list(entries), 'images': entries}


def scan(md: Path, only: list[str], jobs: int, expected: list[str]) -> dict:
    started = monotonic()
    original = md.read_bytes()
    source = original.decode('utf-8')
    document = parse_markdown(source)
    standalone, headings = inventory(document)
    lines = source_lines(source)
    entries, unsupported = referenced_images(md.parent, document, standalone, only)

    grouped = {}
    for relative, entry in entries.items():
        data = (md.parent / relative).read_bytes()
        if entry['size_bytes'] != len(data):
            raise ValueError(f'asset changed during inventory: {relative}')
        file_sha = digest(data)
        grouped.setdefault(file_sha, relative)
        entry['sha256'] = file_sha
    recognized = {}
    if grouped:
        with tempfile.TemporaryDirectory(prefix='ebook-image-text-') as temporary, ThreadPoolExecutor(jobs) as pool:
            executable = Path(temporary) / 'ocr'
            subprocess.run(['swiftc', '-O', str(Path(__file__).with_name('apple_vision_ocr.swift')), '-o', str(executable)],
                           check=True, timeout=120)
            paths = [md.parent / relative for relative in grouped.values()]
            recognized = dict(zip(grouped, pool.map(lambda path: ocr(executable, path), paths)))
    for relative, entry in entries.items():
        if digest((md.parent / relative).read_bytes()) != entry['sha256']:
            raise ValueError(f'asset changed during OCR: {relative}')
        entry.update(recognized[entry['sha256']])
        entry['priority'] = priority(entry, lines, headings, expected)
    if md.read_bytes() != original:
        raise ValueError('Markdown changed during scan')
    existing = {normalized(lines[number - 1]) for number in headings}
    chapters = [(number, chapter_number(lines[number - 1])) for number, level in headings.items() if level == 2]
    numbered = [(line, number) for line, number in chapters if number is not None]
    gaps = [{'before': left, 'after': right, 'lines': [start, end]}
            for (start, left), (end, right) in zip(numbered, numbered[1:]) if right > left + 1]
    return {'version': 1, 'markdown': str(md), 'markdown_sha256': digest(original), 'only': only,
            'scan_seconds': round(monotonic() - started, 2), 'unique_images_processed': len(grouped),
            'markdown_heading_count': len(headings), 'possible_chapter_gaps': gaps,
            'expected_headings_missing_exact_match': [title for title in expected if normalized(title) not in existing],
            'counts': dict(Counter(item['priority'] for item in entries.values())), 'unscanned_references': unsupported,
            'size_order': list(entries), 'review_order': sorted(entries, key=lambda k: REVIEW_PRIORITY.index(entries[k]['priority'])),
            'images': entries}


def join_ocr_rows(rows: list[str]) -> str:
    parts = [rows[0]] if rows else []
    for previous, current in zip(rows, rows[1:]):
        ascii_boundary = re.search(r'[A-Za-z0-9]$', previous) and re.match(r'[A-Za-z0-9]', current)
        if ascii_boundary or CHAPTER.fullmatch(normalized(previous)):
            parts.append(' ')
        parts.append(current)
    return ''.join(parts)


def check_scan_binding(md: Path, report: dict, source_sha: str) -> None:
    if report['version'] != 1 or report['markdown'] != str(md) or report['markdown_sha256'] != source_sha:
        raise ValueError('scan is stale or for a different Markdown file')


def draft_review(md: Path, report: dict, only: list[str]) -> dict:
    original = md.read_bytes()
    source_sha = digest(original)
    check_scan_binding(md, report, source_sha)
    entries = report['images']
    order = report.get('review_order', list(entries))
    if set(only) - entries.keys():
        raise ValueError(f'no scanned asset for {sorted(set(only) - entries.keys())}')
    source = original.decode('utf-8')
    lines = source_lines(source)
    _, headings = inventory(parse_markdown(source))
    edits, held = [], []
    for relative in order:
        if only and relative not in only:
            continue
        entry = entries[relative]
        category = entry['priority']
        if category not in {'text-candidate', 'heading-candidate'}:
            held.append({'asset': relative, 'reason': category})
            continue
        asset = md.parent / relative
        if (not asset.is_relative_to(md.parent) or asset.resolve(strict=True) != asset
                or digest(asset.read_bytes()) != entry['sha256']):
            raise ValueError(f'asset changed since scan: {relative}')
        layout = reconstruct(entry['ocr'], page=None)
        if layout['status'] == 'failed':
            held.append({'asset': relative, 'reason': 'ocr-structure-failed', 'diagnostics': layout['diagnostics']})
            continue
        blocks = [{'kind': block['kind'], 'text': join_ocr_rows(block['source_text']),
                   'candidate_indices': block['source_candidate_indices'],
                   **({'proposed_level': block['level']} if 'level' in block else {})}
                  for block in layout['blocks']]
        for occurrence in entry['occurrences']:
            number = occurrence['line']
            if not occurrence['standalone']:
                held.append({'asset': relative, 'line': number, 'reason': 'not-a-standalone-image'})
                continue
            draft = {'asset': relative, 'line': number, 'sha256': entry['sha256'],
                     'visual_review': 'needs-review', 'reviewer': '', 'ocr_blocks': blocks,
                     'warnings': list(layout['diagnostics']),
                     'nearby_headings': [{'line': anchor, 'level': level, 'source': lines[anchor - 1].rstrip('\r\n')}
                                         for anchor, level in headings.items() if abs(anchor - number) <= 12]}
            if category == 'heading-candidate':
                draft.update(kind='heading', title=join_ocr_rows(entry['rows']), level=None)
            else:
                paragraphs = [block['text'] for block in blocks if block['kind'] == 'paragraph']
                if len(paragraphs) != len(blocks):
                    draft['warnings'].append('mixed OCR blocks: confirm paragraph and list boundaries before writing')
                    paragraphs = []
                draft.update(kind='text', paragraphs=paragraphs)
            edits.append(draft)
    if md.read_bytes() != original:
        raise ValueError('Markdown changed while drafting')
    return {'version': 1, 'markdown_sha256': source_sha, 'status': 'needs-review', 'edits': edits, 'held': held}


def plain_text(value: str) -> str:
    if not isinstance(value, str) or not value or value != value.strip() or not value.isprintable():
        raise ValueError('reviewed text must be one nonempty printable line per title or paragraph')
    syntax = '\\*_[]<>&#' + chr(96)
    escaped = ''.join('\\' + char if char in syntax else char for char in value)
    return re.sub(r'^([0-9]*)([-+=.)~])', r'\1\\\2', escaped, count=1)


def replacement(edit: dict, headings: dict, lines: list[str]) -> str:
    kind = edit['kind']
    paragraphs = edit.get('paragraphs', [])
    if not isinstance(paragraphs, list):
        raise ValueError('paragraphs must be a list')
    if kind == 'duplicate-heading':
        anchor = edit['existing_heading_line']
        if type(anchor) is not int or anchor not in headings or abs(anchor - edit['line']) > 12 or paragraphs:
            raise ValueError('duplicate heading requires an existing heading within 12 lines and no new paragraphs')
        if edit['existing_heading_source'] != lines[anchor - 1].rstrip('\r\n'):
            raise ValueError('existing duplicate heading changed')
        if any(min(anchor, edit['line']) < line < max(anchor, edit['line']) for line in headings):
            raise ValueError('another heading separates the image and the proposed duplicate heading')
        plain_text(edit['title'])
        image_number = chapter_number(edit['title'])
        if image_number is not None and image_number != chapter_number(edit['existing_heading_source']):
            raise ValueError('chapter number differs from the proposed duplicate heading')
        if normalized(edit['title_equivalent']) != normalized(edit['existing_heading_source']):
            raise ValueError('review must supply a full matching heading, including chapter number and subtitle')
        return ''
    if kind == 'heading' and type(edit.get('level')) is int and 2 <= edit['level'] <= 6:
        heading = '#' * edit['level'] + ' ' + plain_text(edit['title'])
        return '\n\n'.join([heading, *(plain_text(text) for text in paragraphs)])
    if kind == 'text' and paragraphs:
        return '\n\n'.join(plain_text(text) for text in paragraphs)
    raise ValueError('review must specify heading, text or duplicate-heading and its required fields')


def semantic_blocks(document: dict) -> list[tuple]:
    return [semantic_document({'meta': {}, 'blocks': [block]}, set()) for block in document['blocks']]


def prepare(md: Path, scan_report: dict, review: dict) -> tuple[bytes, bytes, dict, dict]:
    original = md.read_bytes()
    source_sha = digest(original)
    check_scan_binding(md, scan_report, source_sha)
    if review['markdown_sha256'] != source_sha or not isinstance(review.get('edits'), list) or not review['edits']:
        raise ValueError('review is stale or contains no reviewed edits')
    source = original.decode('utf-8')
    document = parse_markdown(source)
    standalone, headings = inventory(document)
    targets = image_targets(document)
    lines = source_lines(source)
    block_replacements, rewrites, assets = {}, {}, {}
    for edit in review['edits']:
        relative, number = edit['asset'], edit['line']
        if type(number) is not int or number in rewrites or not 1 <= number <= len(lines):
            raise ValueError('invalid or repeated image line')
        if edit.get('visual_review') != 'all-text-verified' or not isinstance(edit.get('reviewer'), str) or not edit['reviewer'].strip():
            raise ValueError('review must confirm every character and absence of meaningful graphics against the original')
        entry = scan_report['images'][relative]
        if edit['sha256'] != entry['sha256']:
            raise ValueError(f'reviewed image fingerprint mismatch: {relative}')
        line = lines[number - 1].rstrip('\r\n')
        match = [pos for pos in standalone if pos[0] == number == pos[2] and pos[1] == 1 and pos[3] == len(line.rstrip()) + 1]
        if not line.startswith('![') or len(match) != 1:
            raise ValueError(f'line {number} is not a standalone top-level image')
        position = match[0]
        target = targets[position]
        asset = asset_path(md.parent, target)
        if (asset is None or asset.relative_to(md.parent).as_posix() != relative or digest(asset.read_bytes()) != edit['sha256']
                or {'line': number, 'target': target, 'standalone': True} not in entry['occurrences']):
            raise ValueError(f'image or occurrence changed: {relative} at line {number}')
        content = replacement(edit, headings, lines)
        eol = lines[number - 1][len(line):]
        newline = eol or ('\r\n' if '\r\n' in source else '\n')
        rewrites[number] = content.replace('\n', newline) + eol if content else ''
        new_blocks = parse_markdown(content)
        if any(block['t'] not in {'Header', 'Para'} for _, block in top_blocks(new_blocks)):
            raise ValueError('replacement introduces unexpected Markdown block types')
        block_replacements[standalone[position]] = semantic_blocks(new_blocks)
        assets[relative] = edit['sha256']
    updated = ''.join(rewrites.get(number, line) for number, line in enumerate(lines, 1)).encode('utf-8')
    expected = [part for index, block in enumerate(semantic_blocks(document))
                for part in block_replacements.get(index, [block])]
    if semantic_blocks(parse_markdown(updated.decode('utf-8'))) != expected:
        raise ValueError('patched Markdown changes structure outside the approved image blocks')
    return original, updated, assets, rewrites


def asset_in_use(root: Path, asset: Path) -> bool:
    # A possible reference or an opaque file within the reader package keeps the image.
    name = normalize('NFC', asset.name).casefold()
    for path in root.rglob('*'):
        relative = path.relative_to(root)
        if relative.parts[0] == BACKUPS or path.name == '.DS_Store':
            continue
        if path.is_symlink():
            return True
        if path.is_dir() or path.suffix.lower() in RASTER:
            continue
        try:
            text = path.read_text(encoding='utf-8')
        except (OSError, UnicodeError):
            return True
        if name in normalize('NFC', unquote(unescape(text))).casefold():
            return True
    return False


def write(md: Path, original: bytes, updated: bytes, assets: dict, report: dict, quarantine: bool) -> None:
    check_reader_copy(md)
    backup_root = md.parent / BACKUPS
    backup_root.mkdir(exist_ok=True)
    if backup_root.is_symlink():
        raise ValueError('unsafe backup directory')
    with (backup_root / '.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for relative, expected in assets.items():
            path = md.parent / relative
            if path.resolve(strict=True) != path or digest(path.read_bytes()) != expected:
                raise ValueError(f'asset changed before write: {relative}')
        if md.resolve(strict=True) != md or md.read_bytes() != original:
            raise ValueError('Markdown changed before write')
        backup = Path(tempfile.mkdtemp(prefix=report['before_sha256'][:12] + '-', dir=backup_root))
        report['receipt'] = str(backup / 'applied.json')
        write_json(backup / 'intent.json', {**report, 'assets_sha256': assets, 'quarantine_requested': quarantine})
        with (backup / md.name).open('xb') as handle:
            handle.write(original)
            handle.flush()
            os.fsync(handle.fileno())
        with tempfile.NamedTemporaryFile(dir=md.parent, prefix='.ebook-image-text-', delete=False) as handle:
            temporary = Path(handle.name)
            try:
                handle.write(updated)
                handle.flush()
                os.fchmod(handle.fileno(), md.stat().st_mode & 0o777)
                os.fsync(handle.fileno())
                if md.resolve(strict=True) != md or md.read_bytes() != original:
                    raise ValueError('Markdown changed before replacement')
                temporary.replace(md)
            finally:
                temporary.unlink(missing_ok=True)
        report['assets'] = {}
        for relative, expected in assets.items():
            path = md.parent / relative
            if not quarantine:
                report['assets'][relative] = 'file-retained'
                continue
            try:
                if (not path.is_relative_to(md.parent / 'assets') or path.resolve(strict=True) != path
                        or digest(path.read_bytes()) != expected or md.read_bytes() != updated or asset_in_use(md.parent, path)):
                    report['assets'][relative] = 'retained-in-use-or-unverified'
                    continue
                destination = backup / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                path.rename(destination)
                report['assets'][relative] = str(destination)
            except OSError as exc:
                report['assets'][relative] = f'retained-cleanup-incomplete: {exc}'
        write_json(backup / 'applied.json', report)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    list_sizes = commands.add_parser('inventory', help='list local Markdown image references by file size, without OCR')
    detect = commands.add_parser('scan')
    for command in (list_sizes, detect):
        command.add_argument('markdown', type=Path)
        command.add_argument('--only', action='append', default=[], metavar='ASSET_RELATIVE_PATH')
        command.add_argument('--report', required=True, type=Path)
    detect.add_argument('--jobs', type=int, choices=range(1, 5), default=2)
    detect.add_argument('--expected-headings', type=Path, help='UTF-8 source TOC, one full heading per line')
    draft = commands.add_parser('draft', help='generate a review draft from saved OCR without running a model')
    draft.add_argument('markdown', type=Path)
    draft.add_argument('--report', required=True, type=Path)
    draft.add_argument('--output', required=True, type=Path)
    draft.add_argument('--only', action='append', default=[], metavar='ASSET_RELATIVE_PATH')
    apply = commands.add_parser('apply')
    apply.add_argument('markdown', type=Path)
    apply.add_argument('--report', required=True, type=Path)
    apply.add_argument('--review', required=True, type=Path)
    apply.add_argument('--write', action='store_true')
    apply.add_argument('--quarantine', action='store_true', help='move detached assets into the reader backup after write')
    args = parser.parse_args()
    try:
        md = args.markdown.resolve(strict=True)
        if not md.is_file() or md.suffix.lower() != '.md':
            raise ValueError('provide an existing Markdown file')
        if args.command == 'inventory':
            report = size_inventory(md, args.only)
            write_json(args.report, report)
            for image in report['size_order']:
                print(f"{report['images'][image]['size_bytes']:>10}  {image}")
        elif args.command == 'scan':
            expected = []
            if args.expected_headings:
                expected = [line.strip() for line in args.expected_headings.read_text(encoding='utf-8').splitlines() if line.strip()]
            report = scan(md, args.only, args.jobs, expected)
            write_json(args.report, report)
            print(json.dumps({key: report[key] for key in ('counts', 'scan_seconds', 'unique_images_processed')}, ensure_ascii=False))
        elif args.command == 'draft':
            report = json.loads(args.report.read_text(encoding='utf-8'))
            candidate = draft_review(md, report, args.only)
            write_json(args.output, candidate)
            print(json.dumps({'status': candidate['status'], 'draft_edits': len(candidate['edits']),
                              'held': len(candidate['held']), 'output': str(args.output)}, ensure_ascii=False))
        else:
            report_data = json.loads(args.report.read_text(encoding='utf-8'))
            review_bytes = args.review.read_bytes()
            original, updated, assets, rewrites = prepare(md, report_data, json.loads(review_bytes))
            if args.write:
                report = {'markdown': str(md), 'before_sha256': digest(original), 'after_sha256': digest(updated),
                          'lines': list(rewrites), 'review_sha256': digest(review_bytes)}
                write(md, original, updated, assets, report, args.quarantine)
                print(json.dumps(report, ensure_ascii=False, indent=2))
            else:
                print(''.join(unified_diff(original.decode().splitlines(True), updated.decode().splitlines(True),
                                           fromfile=str(md), tofile='reviewed Markdown')), end='')
    except (OSError, ValueError, KeyError, TypeError, StructureError, subprocess.SubprocessError) as exc:
        parser.exit(2, f'{parser.prog}: {exc}\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
