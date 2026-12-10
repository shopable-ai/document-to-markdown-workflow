#!/usr/bin/env python3
"""Exercise the local workflow with synthetic images and browser-shaped receipts."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

from PIL import Image, ImageDraw
import zxingcpp


ROOT = Path(__file__).resolve().parents[3]
ADAPTER = ROOT / 'adapters/scan_illustrations.py'
EXAMPLE = Path(__file__).with_name('receipt.json')


def run_cli(*args, failure=None):
    cmd = subprocess.run([sys.executable, str(ADAPTER), *map(str, args)],
                         capture_output=True, text=True, check=False)
    summary = json.loads(cmd.stdout)
    expected = 1 if failure else 0
    if cmd.returncode != expected or failure and not summary['reason'].startswith(failure):
        raise AssertionError(summary)
    return summary


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')


def make_qr(path, data):
    barcode = zxingcpp.create_barcode(data, zxingcpp.BarcodeFormat.QRCode)
    pixels = memoryview(zxingcpp.write_barcode_to_image(barcode, scale=4))
    Image.frombytes('L', tuple(reversed(pixels.shape)), pixels.tobytes()).save(path)


def make_inputs(source):
    source.mkdir()
    diagram = Image.new('RGB', (400, 180), 'white')
    draw = ImageDraw.Draw(diagram)
    draw.text((20, 60), 'Start            Stop', fill='black', font_size=24)
    draw.line((86, 95, 148, 95), fill='black', width=3)
    draw.polygon([(148, 95), (137, 89), (137, 101)], fill='black')
    diagram.save(source / 'page_2.png')
    make_qr(source / 'page_10.png', b'local-synthetic-qr')
    Image.new('RGB', (100, 100), 'white').save(source / 'page_11.png')
    diagram.save(source / 'page_12.png')


def observe(prepared, base, run, modules):
    plan = json.loads(Path(prepared['plan']).read_text(encoding='utf-8'))
    ids = [item['id'] for item in plan['items']]
    record = {'batch_id': plan['batch_id'], 'observed_uploads': [f'{file_id}.webp' for file_id in ids],
              'sent_count': len(ids)}
    attachments = base / f"{plan['batch_id']}-attachments.json"
    write_json(attachments, record)
    options = ('--run', run, '--batch', plan['batch_id'], '--mermaid-modules', modules,
               '--attachments', attachments)
    return ids, attachments, record, options


def test_zip(base, run, modules, prepared):
    [file_id], attachments, observed, options = observe(prepared, base, run, modules)
    example = json.loads(EXAMPLE.read_text(encoding='utf-8'))
    row = example['items'][0]
    name = f'files/{file_id}.md'
    row.update(id=file_id, files=[{'type': 'markdown', 'path': name}])
    receipt = {'batch_id': prepared['batch'], 'seen_ids': [file_id], 'items': [row]}
    package = base / 'delivery.zip'
    fence = chr(96) * 3
    valid = f'{fence}mermaid\nflowchart LR\n  A[Start] --> B[Stop]\n{fence}\n'

    def bundle(markdown, extra=None):
        with zipfile.ZipFile(package, 'w') as archive:
            archive.writestr('receipt.json', json.dumps(receipt))
            archive.writestr(name, markdown)
            if extra:
                archive.writestr(extra, 'unlisted')

    bundle(valid)
    write_json(attachments, observed | {'sent_count': 0})
    run_cli('accept', *options, '--input', package, failure='attachment_observation_mismatch')
    write_json(attachments, observed)
    bundle(valid + '\n![missing][img]\n\n[img]: absent.png\n')
    run_cli('accept', *options, '--input', package, failure='broken_markdown_resource')
    bundle(f'{fence}mermaid\nflowchart LR\n  A -->\n{fence}\n')
    run_cli('accept', *options, '--input', package, failure='mermaid_parse_failed')
    bundle(valid, '../escape.md')
    run_cli('accept', *options, '--input', package, failure='invalid_zip_members')
    bundle(valid)
    result = run_cli('accept', *options, '--input', package)
    assert result['mermaid_blocks'] == 1 and result['fidelity'] == 'not-checked'
    assert run_cli('accept', *options, '--input', package) == result
    bundle(valid + '\nnew content\n')
    run_cli('accept', *options, '--input', package, failure='batch_already_published')


def test_fallback(base, run, modules, prepared):
    ids, _, _, options = observe(prepared, base, run, modules)
    report = {'batch_id': prepared['batch'], 'seen_ids': ids, 'items': [
        {'id': ids[0], 'kind': 'code', 'status': 'ready', 'evidence': '', 'format': 'source', 'body': ''},
        {'id': ids[1], 'kind': 'text', 'status': 'needs-review', 'evidence': '合成留空。',
         'format': 'none', 'body': ''},
        {'id': ids[2], 'kind': 'diagram', 'status': 'ready', 'evidence': '',
         'format': 'mermaid', 'body': 'flowchart LR\n  A[Start] --> B[Stop]'},
    ]}
    fallback = base / 'answer.json'
    write_json(fallback, report)
    mismatched = base / 'mismatched.png'
    make_qr(mismatched, b'changed-data')
    package = base / 'barcode-mismatch.zip'
    name = f'files/{ids[0]}.png'
    diagram_name = f'files/{ids[2]}.md'
    artifacts = {'code': [{'type': 'raster', 'path': name}],
                 'diagram': [{'type': 'markdown', 'path': diagram_name}]}
    receipt = report | {'items': [
        {'id': row['id'], 'kind': row['kind'], 'status': row['status'], 'evidence': row['evidence'],
         'files': artifacts.get(row['kind'], [])}
        for row in report['items']
    ]}
    with zipfile.ZipFile(package, 'w') as archive:
        archive.writestr('receipt.json', json.dumps(receipt))
        archive.write(mismatched, name)
        fence = chr(96) * 3
        archive.writestr(diagram_name, f"{fence}mermaid\n{report['items'][2]['body']}\n{fence}\n")
    run_cli('accept', *options, '--input', package, failure='barcode_mismatch_or_unreadable')
    result = run_cli('render', *options, '--input', fallback)
    assert (result['file_covered'], result['code_matched'], result['needs_review']) == (2, 1, 1)
    assert result['mermaid_blocks'] == 1
    assert Path(result['report']).parent.joinpath(name).read_bytes() == (base / 'source/page_10.png').read_bytes()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mermaid-modules', type=Path, required=True)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temporary:
        base = Path(temporary)
        source, run = base / 'source', base / 'run'
        make_inputs(source)
        original = {path.name: path.read_bytes() for path in source.iterdir()}
        prepare = ('prepare', '--source', source, '--run', run)
        first = run_cli(*prepare, '--batch-size', 1)
        assert run_cli(*prepare, '--batch-size', 1) == first
        assert json.loads(Path(first['plan']).read_text())['items'][0]['source'] == 'page_2.png'
        test_zip(base, run, args.mermaid_modules, first)
        test_fallback(base, run, args.mermaid_modules, run_cli(*prepare, '--batch-size', 3))
        assert run_cli(*prepare)['status'] == 'all_batches_published'
        assert original == {path.name: path.read_bytes() for path in source.iterdir()}
        (source / 'page_11.png').write_bytes(b'changed')
        run_cli(*prepare, failure='inventory_changed_use_new_run')
    print('scan illustrations smoke passed: ZIP, structured fallback, attachment/Markdown/Mermaid/QR checks, retry and source preservation')


if __name__ == '__main__':
    main()
