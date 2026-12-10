#!/usr/bin/env python3
"""Prepare labeled scan attachments and publish locally checked batch artifacts."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from collections import Counter
import fcntl
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tempfile
from urllib.parse import unquote, urlsplit
import zipfile

from PIL import Image, ImageDraw, ImageOps

from markdown_image_semantic_guard import parse_markdown


RASTERS = {'.png': 'PNG', '.jpg': 'JPEG', '.jpeg': 'JPEG', '.webp': 'WEBP'}
ARTIFACTS = dict.fromkeys(RASTERS, 'raster') | {'.md': 'markdown', '.tex': 'latex'}
KINDS = {'diagram', 'text', 'photo', 'code', 'unknown'}
ID = r'img-[0-9a-f]{16}'
FILE = re.compile(rf'files/{ID}\.(?:png|jpg|jpeg|webp|md|tex)')
MAX_ZIP_BYTES = 128 * 1024 * 1024
MAX_TEXT_BYTES = 1024 * 1024
MAX_BODY = 8192


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest_bytes(value):
    return hashlib.sha256(value).hexdigest()


def digest_file(path):
    with path.open('rb') as file:
        return hashlib.file_digest(file, 'sha256').hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def read_json(path, limit=None):
    if limit is not None:
        require(path.stat().st_size <= limit, 'json_too_large')
    return json.loads(path.read_text(encoding='utf-8'))


@contextmanager
def locked(root):
    root.mkdir(parents=True, exist_ok=True)
    with (root / '.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def relative_path(value):
    path = PurePosixPath(value)
    require(not path.is_absolute() and '..' not in path.parts and '\\' not in value
            and value == path.as_posix() and not any(ord(c) < 32 for c in value),
            'invalid_relative_path')
    return path


def natural_key(value):
    return [int(part) if part.isascii() and part.isdecimal() else part.casefold()
            for part in re.split(r'([0-9]+)', value)]


def make_inventory(source, order_file):
    require(source.is_dir(), 'source_directory_missing')
    if order_file:
        names = order_file.read_text(encoding='utf-8').splitlines()
    else:
        names = [path.relative_to(source).as_posix() for path in source.rglob('*')
                 if path.suffix.lower() in RASTERS and path.is_file()]
        names.sort(key=lambda name: (natural_key(name), name))
    require(names and len(set(names)) == len(names), 'empty_or_duplicate_source_paths')
    items = []
    for name in names:
        path = source / relative_path(name)
        require(path.suffix.lower() in RASTERS and path.is_file()
                and path.resolve() == path, 'invalid_source_file_or_symlink')
        sha = digest_file(path)
        file_id = 'img-' + digest_bytes(f'{name}\0{sha}'.encode())[:16]
        items.append({'id': file_id, 'source': name, 'sha256': sha})
    require(len({item['id'] for item in items}) == len(items), 'source_id_collision')
    return {'source_root': str(source), 'items': items}


def checked_original(inventory, item):
    original = Path(inventory['source_root']) / item['source']
    require(original.resolve() == original and digest_file(original) == item['sha256'],
            f"source_changed:{item['id']}")
    return original


def make_upload(original, destination, label):
    with Image.open(original) as image:
        require(image.format == RASTERS[original.suffix.lower()] and getattr(image, 'n_frames', 1) == 1,
                'unsupported_source_raster')
        upright = ImageOps.exif_transpose(image).convert('RGBA')
        canvas = Image.new('RGB', (max(580, upright.width), upright.height + 72), 'white')
        canvas.paste(upright, (0, 72), upright)
        ImageDraw.Draw(canvas).text((12, 14), label, fill='black',
                                    font_size=max(26, min(48, canvas.width // 18)))
        canvas.save(destination)


def check_upload(batch, item):
    name = f"{item['id']}.png"
    path = batch / 'upload' / name
    require(item['upload'] == name and path.resolve() == path and digest_file(path) == item['upload_sha256'],
            'staged_upload_changed')


def existing_publications(run):
    published = set()
    for root in sorted(run.glob('batches/*/deliverable')):
        report = read_json(root / 'validation.json')
        plan = read_json(root.parent / 'batch.json')
        ids = {item['id'] for item in plan['items']}
        require(len(ids) == len(plan['items']) and not (published & ids), 'overlapping_publications')
        hashes = report['sha256']
        observed = {path.relative_to(root).as_posix() for path in root.rglob('*') if path.is_file()}
        require({'receipt.json', 'attachments.json'} <= set(hashes)
                and set(hashes) | {'validation.json'} == observed
                and all((root / relative_path(name)).resolve() == root / name
                        and digest_file(root / name) == sha for name, sha in hashes.items()),
                f"published_batch_changed:{plan['batch_id']}")
        published.update(ids)
    return published


def prepare(args):
    source, run = args.source.resolve(), args.run
    require(not (run.is_relative_to(source) or source.is_relative_to(run)), 'source_and_run_must_be_disjoint')
    inventory = make_inventory(source, args.order_file)
    with locked(run):
        path = run / 'inventory.json'
        if path.exists():
            require(read_json(path) == inventory, 'inventory_changed_use_new_run')
        else:
            with tempfile.TemporaryDirectory(dir=run) as tmp:
                staged = Path(tmp) / path.name
                write_json(staged, inventory)
                staged.rename(path)
        published = existing_publications(run)
        items = [item for item in inventory['items'] if item['id'] not in published][:args.batch_size]
        if not items:
            return {'status': 'all_batches_published', 'items': len(published)}
        batch_id = 'b-' + digest_bytes('\0'.join(item['id'] for item in items).encode())[:16]
        batch = run / 'batches' / batch_id
        batch.parent.mkdir(exist_ok=True)
        if not batch.exists():
            with tempfile.TemporaryDirectory(dir=batch.parent) as tmp:
                staged = Path(tmp) / batch_id
                (staged / 'upload').mkdir(parents=True)
                lines = [f'batch_id={batch_id}']
                for slot, item in enumerate(items, 1):
                    name = f"{item['id']}.png"
                    target = staged / 'upload' / name
                    label = f"SLOT {slot:02d}  {item['id']}"
                    make_upload(checked_original(inventory, item), target, label)
                    item.update(slot=slot, upload=name, upload_sha256=digest_file(target))
                    lines.append(label)
                write_json(staged / 'batch.json', {'batch_id': batch_id, 'items': items})
                (staged / 'web-input.txt').write_text('\n'.join(lines) + '\n', encoding='utf-8')
                staged.rename(batch)
        else:
            plan = read_json(batch / 'batch.json')
            require(plan['batch_id'] == batch_id
                    and [{key: saved[key] for key in ('id', 'source', 'sha256')}
                         for saved in plan['items']] == items, 'batch_inventory_mismatch')
            for item in plan['items']:
                check_upload(batch, item)
        return {'status': 'ready', 'batch': batch_id, 'items': len(items), 'published': len(published),
                'remaining': len(inventory['items']) - len(published), 'plan': str(batch / 'batch.json')}


def load_zip(carrier, root):
    with zipfile.ZipFile(carrier) as archive:
        entries = archive.infolist()
        require(len({entry.filename for entry in entries}) == len(entries), 'invalid_zip_members')
        members = [entry for entry in entries if entry.filename != 'files/' or not entry.is_dir()]
        names = {entry.filename for entry in members}
        require(len(members) == len(names) <= 61 and 'receipt.json' in names
                and all(name == 'receipt.json' or FILE.fullmatch(name) for name in names)
                and sum(entry.file_size for entry in members) <= MAX_ZIP_BYTES, 'invalid_zip_members')
        for entry in members:
            with archive.open(entry) as source, (root / entry.filename).open('xb') as target:
                shutil.copyfileobj(source, target)
    return read_json(root / 'receipt.json', 65536)


def render_json(carrier, root, inventory, plan):
    result = read_json(carrier, 2 * MAX_TEXT_BYTES)
    rows = result['items']
    items = {item['id']: item for item in plan['items']}
    require(isinstance(rows, list) and len(rows) == len(items), 'structured_item_count')
    receipts = []
    for row in rows:
        file_id, fmt, body = row['id'], row['format'], row['body']
        kind = row['kind']
        require(file_id in items and isinstance(body, str) and len(body.encode()) <= MAX_BODY,
                'structured_id_or_body_limit')
        allowed = {'diagram': {'mermaid'}, 'text': {'markdown', 'latex'}, 'photo': {'source'},
                   'code': {'source'}, 'unknown': set()}
        require(kind in allowed and (fmt in allowed[kind] or fmt == 'none'), 'structured_format')
        files = []
        if fmt == 'source':
            original = checked_original(inventory, items[file_id])
            path = f'files/{file_id}{original.suffix.lower()}'
            require(not body and not (root / path).exists(), 'invalid_source_format_body_or_duplicate')
            shutil.copyfile(original, root / path)
            files.append({'type': 'raster', 'path': path})
        elif fmt == 'none':
            require(not body and row['status'] == 'needs-review', 'invalid_empty_artifact')
        else:
            require(body.strip(), 'empty_structured_body')
            path = f'files/{file_id}.md'
            wrapped = {'mermaid': f'\x60\x60\x60mermaid\n{body.strip()}\n\x60\x60\x60',
                       'latex': f'$$\n{body.strip()}\n$$', 'markdown': body.strip()}[fmt]
            if fmt == 'mermaid':
                require(not re.search(r'^\s*(?:\x60{3,}|~{3,})', body, re.MULTILINE), 'nested_mermaid_fence')
            with (root / path).open('x', encoding='utf-8') as output:
                output.write(wrapped + '\n')
            files.append({'type': 'markdown', 'path': path})
        receipts.append({key: row[key] for key in ('id', 'kind', 'status', 'evidence')} | {'files': files})
    receipt = {key: result[key] for key in ('batch_id', 'seen_ids')} | {'items': receipts}
    write_json(root / 'receipt.json', receipt)
    return receipt


def ast_nodes(value):
    if isinstance(value, list):
        for node in value:
            yield from ast_nodes(node)
    elif isinstance(value, dict):
        if 't' in value:
            yield value
        yield from ast_nodes(value.get('c'))


def markdown_diagrams(path, root):
    require(path.stat().st_size <= MAX_TEXT_BYTES, 'markdown_too_large')
    content = path.read_text(encoding='utf-8')
    require(content.strip() and '\0' not in content, 'empty_or_invalid_markdown')
    diagrams = []
    for node in ast_nodes(parse_markdown(content)['blocks']):
        kind = node['t']
        require(kind not in {'RawInline', 'RawBlock'}, 'raw_html_or_raw_markup')
        if kind in {'Link', 'Image'}:
            url = urlsplit(str(node['c'][2][0]))
            if url.scheme or url.netloc:
                require(kind == 'Link' and url.scheme in {'http', 'https', 'mailto'}, 'external_markdown_resource')
            elif url.path:
                decoded = unquote(url.path)
                target = (path.parent / decoded).resolve()
                require(not decoded.startswith('/') and '\\' not in decoded
                        and target.is_relative_to(root / 'files') and target.is_file()
                        and (kind != 'Image' or target.suffix in RASTERS), 'broken_markdown_resource')
            else:
                require(kind == 'Link' and url.fragment and not url.query, 'empty_markdown_resource')
        if kind == 'CodeBlock' and 'mermaid' in node['c'][0][1]:
            diagrams.append(node['c'][1])
    return diagrams


def read_barcodes(path):
    import zxingcpp

    with Image.open(path) as image:
        return Counter((str(code.format), code.bytes) for code in zxingcpp.read_barcodes(image.convert('RGB')))


def validate_artifacts(receipt, plan, inventory, root, mermaid_modules):
    expected = [item['id'] for item in plan['items']]
    rows = receipt['items']
    require(receipt['batch_id'] == plan['batch_id'] and receipt['seen_ids'] == expected,
            'visible_ids_or_batch_mismatch')
    require(isinstance(rows, list) and [row['id'] for row in rows] == expected, 'receipt_coverage_or_order')
    files, diagrams, review, covered = set(), [], [], 0
    code_checks = {}
    for item, row in zip(plan['items'], rows):
        file_id, kind, status = row['id'], row['kind'], row['status']
        evidence = row['evidence']
        original = checked_original(inventory, item)
        require(kind in KINDS and status in {'ready', 'needs-review'} and isinstance(evidence, str)
                and len(evidence.encode()) <= 360 and (status == 'ready' or evidence.strip())
                and (kind != 'unknown' or status == 'needs-review'), f'invalid_item:{file_id}')
        require(isinstance(row['files'], list) and len(row['files']) <= 3, f'invalid_file_list:{file_id}')
        if status == 'needs-review':
            review.append(file_id)
        item_files, item_diagrams = [], []
        for entry in row['files']:
            name = entry['path']
            require(isinstance(name, str) and FILE.fullmatch(name) and Path(name).stem == file_id
                    and name not in files, f'invalid_or_duplicate_artifact:{file_id}')
            files.add(name)
            path = root / name
            artifact = ARTIFACTS[path.suffix]
            require(entry['type'] == artifact and path.is_file() and path.stat().st_size > 0,
                    f'missing_or_mistyped_artifact:{file_id}')
            require(artifact not in item_files, f'duplicate_artifact_type:{file_id}')
            item_files.append(artifact)
            if artifact == 'raster':
                with Image.open(path) as image:
                    require(image.format == RASTERS[path.suffix] and getattr(image, 'n_frames', 1) == 1,
                            f'invalid_raster:{file_id}')
                    image.load()
                if kind == 'code':
                    before, after = read_barcodes(original), read_barcodes(path)
                    code_checks[file_id] = 'matched' if before and before == after else 'unverified'
                    require(bool(before) and before == after or not before and not after
                            and status == 'needs-review' and digest_file(path) == item['sha256'],
                            f'barcode_mismatch_or_unreadable:{file_id}')
            elif artifact == 'markdown':
                item_diagrams.extend(markdown_diagrams(path, root))
            else:
                require(path.stat().st_size <= MAX_TEXT_BYTES and path.read_text(encoding='utf-8').strip(),
                        f'invalid_latex:{file_id}')
        require(kind != 'code' or not item_files or item_files == ['raster'], f'barcode_artifact_kind:{file_id}')
        if status == 'ready':
            required = {'diagram': bool(item_diagrams), 'text': bool({'markdown', 'latex'} & set(item_files)),
                        'photo': 'raster' in item_files, 'code': code_checks.get(file_id) == 'matched'}
            require(required[kind], f'missing_required_artifact:{file_id}')
        covered += bool(item_files)
        diagrams.extend((file_id, diagram) for diagram in item_diagrams)
    require(files == {path.relative_to(root).as_posix() for path in (root / 'files').iterdir()},
            'unlisted_artifacts')
    if diagrams:
        validate_mermaid(diagrams, mermaid_modules)
    return {'items': len(expected), 'file_covered': covered, 'artifacts': len(files),
            'mermaid_blocks': len(diagrams), 'code_checks': code_checks, 'review_ids': review,
            'fidelity': 'not-checked'}


def validate_mermaid(diagrams, modules):
    require(modules, 'mermaid_modules_required')
    helper = Path(__file__).resolve().parents[1] / 'skills/scan-illustrations/scripts/mermaid.mjs'
    result = subprocess.run(['node', str(helper), str(modules.resolve())],
                            input=json.dumps([diagram for _, diagram in diagrams]),
                            text=True, capture_output=True, timeout=60)
    require(result.returncode == 0, 'mermaid_parser_unavailable')
    parsed = json.loads(result.stdout)
    require(len(parsed) == len(diagrams), 'mermaid_parser_count')
    for (file_id, _), valid in zip(diagrams, parsed):
        require(valid is True, f'mermaid_parse_failed:{file_id}')


def accept(args):
    run = args.run
    require(re.fullmatch(r'b-[0-9a-f]{16}', args.batch) and (run / 'inventory.json').is_file(), 'invalid_batch_or_run')
    with locked(run):
        inventory = read_json(run / 'inventory.json')
        batch = run / 'batches' / args.batch
        plan = read_json(batch / 'batch.json')
        items = plan['items']
        source_items = {item['id']: item for item in inventory['items']}
        require(plan['batch_id'] == args.batch and all(source_items.get(item['id']) ==
                {key: item[key] for key in ('id', 'source', 'sha256')} for item in items), 'batch_inventory_mismatch')
        observed = read_json(args.attachments, 16384)
        upload_names = observed['observed_uploads']
        require(observed['batch_id'] == args.batch and type(observed['sent_count']) is int
                and observed['sent_count'] == len(items) and isinstance(upload_names, list)
                and len(upload_names) == len(items)
                and all(Path(name).name == name and Path(name).stem == item['id']
                        and Path(name).suffix.lower() in RASTERS
                        for name, item in zip(upload_names, items)), 'attachment_observation_mismatch')
        for item in items:
            checked_original(inventory, item)
            check_upload(batch, item)
        published = existing_publications(run)
        destination = batch / 'deliverable'
        carrier_hash = digest_file(args.input)
        if destination.exists():
            report = read_json(destination / 'validation.json')
            require(report['carrier_sha256'] == carrier_hash, 'batch_already_published')
        else:
            require(not (published & {item['id'] for item in items}), 'batch_overlaps_publication')
            with tempfile.TemporaryDirectory(dir=batch) as tmp:
                root = Path(tmp) / 'deliverable'
                (root / 'files').mkdir(parents=True)
                if args.command == 'render':
                    receipt = render_json(args.input, root, inventory, plan)
                else:
                    receipt = load_zip(args.input, root)
                report = validate_artifacts(receipt, plan, inventory, root, args.mermaid_modules)
                require(digest_file(args.input) == carrier_hash, 'carrier_changed')
                write_json(root / 'attachments.json', observed)
                report['sha256'] = {path.relative_to(root).as_posix(): digest_file(path)
                                    for path in sorted(root.rglob('*')) if path.is_file()}
                report['carrier_sha256'] = carrier_hash
                write_json(root / 'validation.json', report)
                root.rename(destination)
        return {'batch': args.batch, 'machine': 'passed', 'items': report['items'],
                'file_covered': report['file_covered'], 'artifacts': report['artifacts'],
                'mermaid_blocks': report['mermaid_blocks'], 'code_matched': list(report['code_checks'].values()).count('matched'),
                'needs_review': len(report['review_ids']), 'fidelity': report['fidelity'],
                'report': str(destination / 'validation.json')}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    stage = commands.add_parser('prepare')
    stage.add_argument('--run', type=Path, required=True)
    stage.add_argument('--source', type=Path, required=True)
    stage.add_argument('--order-file', type=Path)
    stage.add_argument('--batch-size', type=int, choices=range(1, 21), default=20)
    for name in ('accept', 'render'):
        command = commands.add_parser(name)
        command.add_argument('--run', type=Path, required=True)
        command.add_argument('--batch', required=True)
        command.add_argument('--attachments', type=Path, required=True)
        command.add_argument('--input', type=Path, required=True)
        command.add_argument('--mermaid-modules', type=Path)
    args = parser.parse_args()
    args.run = args.run.resolve()
    try:
        summary = prepare(args) if args.command == 'prepare' else accept(args)
        print(json.dumps(summary, ensure_ascii=False, separators=(',', ':')))
        return 0
    except (OSError, ValueError, TypeError, KeyError, ImportError, zipfile.BadZipFile,
            subprocess.SubprocessError, AttributeError, RuntimeError, Image.DecompressionBombError) as exc:
        message = str(exc) if type(exc) is ValueError else ''
        reason = message if re.fullmatch(r'[a-z][a-z_]+(?::(?:img|b)-[0-9a-f]{16})?', message) else type(exc).__name__
        print(json.dumps({'status': 'failed', 'reason': reason}, separators=(',', ':')))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
