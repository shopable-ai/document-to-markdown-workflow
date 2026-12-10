from pathlib import Path
import shutil
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'adapters'))
import restore_ebook_image_text as restore


pytestmark = pytest.mark.skipif(not shutil.which('pandoc'), reason='Pandoc is required')


@pytest.fixture
def book(tmp_path):
    md = tmp_path / 'book.md'
    baseline = '# 书名\r\n\r\n## 1 开篇副标题\r\n\r\n![图](assets/a.jpg)\r\n\r\n继续。\r\n'
    md.write_bytes(baseline.encode())
    asset = tmp_path / 'assets' / 'a.jpg'
    asset.parent.mkdir()
    asset.write_bytes(b'fixture')
    fingerprint = restore.digest(md.read_bytes())
    image_sha = restore.digest(asset.read_bytes())
    scan = {'version': 1, 'markdown': str(md.resolve()), 'markdown_sha256': fingerprint, 'images': {
        'assets/a.jpg': {'sha256': image_sha, 'occurrences': [
            {'line': 5, 'target': 'assets/a.jpg', 'standalone': True},
        ]},
    }}
    edit = {'asset': 'assets/a.jpg', 'line': 5, 'sha256': image_sha, 'visual_review': 'all-text-verified',
            'reviewer': 'fixture', 'kind': 'heading', 'level': 3, 'title': '新節', 'paragraphs': ['文字一。', '文字二。']}
    return md.resolve(), asset, scan, {'markdown_sha256': fingerprint, 'edits': [edit]}


def test_writes_heading_and_two_paragraphs_then_quarantines(book):
    md, asset, scan, review = book
    original, updated, assets, _ = restore.prepare(md, scan, review)
    assert md.read_bytes() == original
    assert updated.decode() == original.decode().replace('![图](assets/a.jpg)', '### 新節\r\n\r\n文字一。\r\n\r\n文字二。')
    result = {'before_sha256': restore.digest(original)}
    restore.write(md, original, updated, assets, result, quarantine=True)
    assert md.read_bytes() == updated
    assert not asset.exists()
    receipt = Path(result['receipt'])
    assert (receipt.parent / md.name).read_bytes() == original
    assert Path(result['assets']['assets/a.jpg']).read_bytes() == b'fixture'
    with pytest.raises(ValueError, match='stale'):
        restore.prepare(md, scan, review)


@pytest.mark.parametrize('shared', [True, False])
def test_shared_or_failed_quarantine_retains_image(book, monkeypatch, shared):
    md, asset, scan, review = book
    original, updated, assets, _ = restore.prepare(md, scan, review)
    if shared:
        (md.parent / 'other.html').write_text('<img src="assets/%61.jpg">')
    else:
        def blocked_rename(self, other):
            raise OSError('simulated move failure')
        monkeypatch.setattr(Path, 'rename', blocked_rename)
    result = {'before_sha256': restore.digest(original)}
    restore.write(md, original, updated, assets, result, quarantine=True)
    assert md.read_bytes() == updated
    assert asset.read_bytes() == b'fixture'
    assert result['assets']['assets/a.jpg'].startswith('retained-')


def test_duplicate_must_preserve_full_heading_and_chapter_number(book):
    md, _, scan, review = book
    edit = review['edits'][0]
    edit.update(kind='duplicate-heading', paragraphs=[], title='第2章 開篇副標題',
                existing_heading_line=3, existing_heading_source='## 1 开篇副标题', title_equivalent='1 开篇副标题')
    with pytest.raises(ValueError, match='chapter number'):
        restore.prepare(md, scan, review)
    edit.update(title='第1章 開篇副標題', title_equivalent='1 开篇')
    with pytest.raises(ValueError, match='full matching heading'):
        restore.prepare(md, scan, review)
    edit.update(title_equivalent='1 开篇副标题')
    original, updated, _, _ = restore.prepare(md, scan, review)
    assert updated.decode() == original.decode().replace('![图](assets/a.jpg)\r\n', '')


def test_image_drift_and_unverified_transcription_are_rejected(book):
    md, asset, scan, review = book
    review['edits'][0]['visual_review'] = 'needs-review'
    with pytest.raises(ValueError, match='verify|confirm'):
        restore.prepare(md, scan, review)
    review['edits'][0]['visual_review'] = 'all-text-verified'
    asset.write_bytes(b'changed')
    with pytest.raises(ValueError, match='image or occurrence changed'):
        restore.prepare(md, scan, review)


def test_multi_column_numbered_diagram_is_not_prioritized_as_a_heading():
    entry = {'ocr_status': 'complete', 'rows': ['1. 界定问题 2. 寻找原因', 'What Why', '图注'],
             'row_spans': [2, 2, 1], 'image_size': [1200, 600], 'occurrences': [{'line': 3}],
             'ocr': {'candidates': [{'bbox': {'x': 0.1, 'width': 0.2}}, {'bbox': {'x': 0.8, 'width': 0.1}}]}}
    assert restore.priority(entry, [], {}, []) == 'visual-or-sparse-review'


def test_short_title_can_be_prioritized_without_existing_heading():
    entry = {'ocr_status': 'complete', 'rows': ['界定問題'], 'row_spans': [1], 'image_size': [1490, 2048],
             'occurrences': [{'line': 3}], 'ocr': {'candidates': [{'bbox': {'x': 0.73, 'y': 0.13, 'height': 0.03}}]}}
    assert restore.priority(entry, [], {}, []) == 'heading-candidate'


def test_centered_text_uses_midpoints_instead_of_left_margin():
    entry = {'ocr_status': 'complete', 'rows': ['獻給父親，', '謝謝你督促我在解決問題的路上精益求精。', '我每天都很想你。'],
             'row_spans': [1, 1, 1], 'image_size': [1490, 2048], 'occurrences': [{'line': 3}],
             'ocr': {'candidates': [{'bbox': {'x': x, 'width': width, 'y': y, 'height': 0.03}}
                                    for x, width, y in [(0.44, 0.12, 0.63), (0.3, 0.4, 0.60), (0.40, 0.2, 0.57)]]}}
    assert restore.priority(entry, [], {}, []) == 'text-candidate'


def test_inventory_orders_referenced_paths_by_size_without_ocr(book, monkeypatch):
    md, _, _, _ = book
    (md.parent / 'assets/b.jpg').write_bytes(b'b')
    (md.parent / 'assets/c.jpg').write_bytes(b'c')
    (md.parent / 'assets/unused.jpg').write_bytes(b'')
    with md.open('a') as handle:
        handle.write('\n![C](assets/c.jpg)\n\n![B](assets/b.jpg)\n\n![Repeat](assets/c.jpg)\n')

    def unexpected_ocr(*args):
        pytest.fail('size inventory attempted OCR')

    monkeypatch.setattr(restore, 'ocr', unexpected_ocr)
    report = restore.size_inventory(md, [])
    assert report['size_order'] == ['assets/b.jpg', 'assets/c.jpg', 'assets/a.jpg']
    assert [item['size_bytes'] for item in report['images'].values()] == [1, 1, 7]
    assert len(report['images']['assets/c.jpg']['occurrences']) == 2


def test_scan_uses_size_within_each_ocr_priority(book, monkeypatch):
    md, _, _, _ = book
    for name, payload in {'b.jpg': b'b', 'c.jpg': b'cc', 'd.jpg': b'ddd'}.items():
        (md.parent / 'assets' / name).write_bytes(payload)
        with md.open('a') as handle:
            handle.write(f'\n![图](assets/{name})\n')
    categories = dict(zip('abcd', ['heading-candidate', 'visual-or-sparse-review', 'heading-candidate', 'unresolved']))
    run = restore.subprocess.run
    monkeypatch.setattr(restore.subprocess, 'run', lambda command, **kwargs: run(command, **kwargs) if command[0] != 'swiftc' else None)
    monkeypatch.setattr(restore, 'ocr', lambda executable, path: {'priority_from_ocr': categories[path.stem]})
    monkeypatch.setattr(restore, 'priority', lambda entry, *args: entry['priority_from_ocr'])
    report = restore.scan(md, [], 2, [])
    assert report['size_order'] == [f'assets/{name}.jpg' for name in 'bcda']
    assert report['review_order'] == [f'assets/{name}.jpg' for name in 'cadb']


def test_draft_reflows_saved_ocr_without_authorizing_an_edit(book, monkeypatch):
    md, _, scan, _ = book
    rows = ['上一行在中文跨', '行處接續，用 Linus', 'Pauling 為例。']
    entry = scan['images']['assets/a.jpg']
    entry.update(priority='text-candidate', rows=rows, ocr={'status': 'complete', 'candidates': [
        {'text': text, 'confidence': 0.99, 'bbox': {'x': 0.1, 'y': y, 'width': 0.8, 'height': 0.02}}
        for text, y in zip(rows, [0.8, 0.77, 0.74])
    ]})

    def unexpected_ocr(*args):
        pytest.fail('draft attempted to run OCR')

    monkeypatch.setattr(restore, 'recognize', unexpected_ocr)
    original = md.read_bytes()
    draft = restore.draft_review(md, scan, [])
    [edit] = draft['edits']
    assert edit['paragraphs'] == ['上一行在中文跨行處接續，用 Linus Pauling 為例。']
    assert edit['ocr_blocks'][0]['candidate_indices'] == [0, 1, 2]
    assert draft['status'] == edit['visual_review'] == 'needs-review'
    assert [(heading['line'], heading['level']) for heading in edit['nearby_headings']] == [(1, 1), (3, 2)]
    with pytest.raises(ValueError, match='confirm'):
        restore.prepare(md, scan, draft)
    assert md.read_bytes() == original


def test_heading_draft_keeps_level_open_and_exposes_unsupported_candidates(book):
    md, _, scan, _ = book
    rows = ['第 2 章', '界定問題']
    entry = scan['images']['assets/a.jpg']
    entry.update(priority='heading-candidate', rows=rows, ocr={'status': 'complete', 'candidates': [
        {'text': text, 'confidence': 0.95, 'bbox': {'x': 0.15, 'y': y, 'width': 0.25, 'height': 0.04}}
        for text, y in zip(rows, [0.8, 0.6])
    ]})
    scan['images']['assets/diagram.jpg'] = {'priority': 'visual-or-sparse-review'}
    draft = restore.draft_review(md, scan, [])
    [edit] = draft['edits']
    assert edit['title'] == '第 2 章 界定問題'
    assert edit['kind'] == 'heading' and edit['level'] is None
    assert draft['held'] == [{'asset': 'assets/diagram.jpg', 'reason': 'visual-or-sparse-review'}]


def test_image_inside_text_never_becomes_replaceable(book):
    md, _, scan, review = book
    source = md.read_text().replace('![图]', '说明 ![图]')
    md.write_text(source)
    scan['markdown_sha256'] = review['markdown_sha256'] = restore.digest(md.read_bytes())
    with pytest.raises(ValueError, match='not a standalone'):
        restore.prepare(md, scan, review)
