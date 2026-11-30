from contextlib import closing
from pathlib import Path

import pytest

from adapters import pdf_hybrid_prose_trial as trial


def test_exact_comparison_preserves_symbols_word_boundaries_and_order():
    assert trial._text('甲方\r\n签字，乙方签字。') == trial._text('甲方签字，乙方签字。')
    assert trial._text('甲方先签，乙方后签。') != trial._text('乙方后签，甲方先签。')
    assert trial._text('× 9.8％') != trial._text('> 9.8％')
    assert trial._text('New York') != trial._text('NewYork')


def test_existing_visual_decisions_are_not_eligible_even_with_explicit_selection():
    visual = dict(structured=False, non_text_rule_count=0, intersecting_rules=0,
                  ignored_edge_rules=0, non_text_ink_pixels=0)
    row = dict(asset='assets/page-002.png', reader_action='retain',
               reason_code='localized-visual-structure', visual=visual)
    assert not trial._eligible_history(row)
    assert not trial._eligible_history({**row, 'reason_code': 'ambiguous-visual-increment',
                                       'visual': {**visual, 'intersecting_rules': 1}})


def test_matching_pdf_characters_do_not_establish_plain_markdown_if_they_render_as_format():
    for formatted in ('甲乙丙\n===', '---', '#\t段落', '甲~~乙~~丙', '+\t条目'):
        paragraphs = ['前文。', formatted, '后文。']
        # Report no layout proof even when the PDF and Markdown characters match.
        assert not trial._plain_layout(paragraphs, None, '\n\n'.join(paragraphs))


@pytest.fixture(scope='module')
def novel():
    root = Path.home() / 'Downloads/ebook-markdown/conversions/hybrid'
    package = root / '豆豆三部曲2《遥远的救世主》-7ee7499a2e629453'
    if not package.is_dir():
        pytest.skip('local production prose sample is not installed')
    old = trial.audit.read_json(package / trial.validator.READER_AUDIT)
    content = (package / 'index.md').read_bytes().decode('utf-8')
    markers = list(trial.audit.MARKER.finditer(content))
    source = Path(old['source'])
    if not source.is_file():
        pytest.skip('sample source PDF not installed')
    assert trial.audit.digest(source) == old['source_sha256']
    with trial.slots.acquire_local_pdf_slot(purpose='native-prose-regression'), trial.pdfium.PdfDocument(source) as pdf:
        yield package, old, content, markers, pdf


def assess(novel, page, *, transform=None, missing=False, incremental=False):
    package, old, content, markers, pdf = novel
    row = old['pages'][page-1]
    route = trial._locked_route(package, row)
    body = content[markers[page-1].end():markers[page].start()]
    if transform:
        body = transform(body)
        row = {**row, 'body_sha256': trial.audit.sha(body.encode())}
    if missing:
        route = {**route, 'native_evidence': 'missing-cached-poppler.json'}
    if incremental:
        return trial._assess_incremental(package, pdf, page, row, body, route, old['source_sha256'])
    return trial._assess(package, pdf, page, row, body, route, old['source_sha256'], force=True)


def test_live_plain_page_omits_while_p22_keeps_the_full_page(novel):
    prose = assess(novel, 10)
    assert prose['action'] == 'omit'
    assert prose['live_visual']['white_path_render_identical']
    assert prose['locked_render_visual']['faint_residual_peak'] == 0
    reported = assess(novel, 22)
    assert reported['action'] == 'retain' and reported['review']
    assert reported['reason'] == 'live-pdf-and-full-markdown-differ'
    assert reported['exact_before_visual_supplement'] and not reported['live_exact']
    assert 'content or order' in reported['native_diagnostic']


def test_reordered_paragraphs_and_missing_independent_evidence_retain(novel):
    def reorder(body):
        blocks = body.split('\n\n')
        indexes = [i for i, block in enumerate(blocks) if block and not block.startswith('![')]
        x, y = indexes[:2]
        blocks[x], blocks[y] = blocks[y], blocks[x]
        return '\n\n'.join(blocks)
    assert assess(novel, 10, transform=reorder)['reason'] == 'live-pdf-and-full-markdown-differ'
    missing = assess(novel, 10, missing=True)
    assert missing['live_exact'] and missing['action'] == 'retain'
    assert missing['reason'] == 'native-text-or-geometry-unverified'


def test_extra_paint_object_is_rejected_from_live_page(novel):
    _, _, _, _, pdf = novel
    # Add a line in memory. No PDF, package, or rendered evidence is written.
    r = trial.raw
    with closing(pdf[9]) as page, closing(page.get_textpage()) as text:
        line = r.FPDFPageObj_CreateNewPath(20, 20)
        assert r.FPDFPath_LineTo(line, 400, 20)
        assert r.FPDFPageObj_SetStrokeColor(line, 0, 0, 0, 255)
        assert r.FPDFPath_SetDrawMode(line, 0, True)
        r.FPDFPage_InsertObject(page, line)
        with pytest.raises(ValueError, match='non-prose objects'):
            trial._visual_pdfium(page, text, text.get_text_range())


def test_incremental_screen_replays_old_ocr_residue_but_keeps_all_omission_gates(novel):
    _, old, _, _, _ = novel
    row = old['pages'][30]
    assert row['visual']['non_text_ink_pixels'] == 232
    assert not trial._auto_screen(row, trial.VERSION)
    assert trial._auto_screen(row, trial.INCREMENTAL_VERSION)
    for number in (10, 11, 31):
        result = assess(novel, number, incremental=True)
        assert result['action'] == 'omit'
        assert result['native_evidence_sha256'] and result['live_exact']
        assert result['live_visual']['white_path_render_identical']
        assert result['locked_render_visual']['non_text_ink_pixels'] == 0


def test_incremental_p22_separates_no_paint_route_trigger_from_unproven_body(novel):
    result = assess(novel, 22, incremental=True)
    assert result['action'] == 'retain' and result['review']
    assert result['reason'] == 'visual-supplement-after-complete-native-text'
    assert result['live_characters'] == 437 and result['markdown_characters'] == 601
    assert result['exact_before_visual_supplement'] and not result['live_exact']
    assert result['live_visual']['white_path_render_identical']
    assert 'content or order' in result['native_diagnostic']
    assert 'locked_render_visual' not in result


def test_incremental_requires_independent_evidence_and_complete_character_order(novel):
    def reorder(body):
        blocks = body.split('\n\n')
        first, second, *_ = [i for i, block in enumerate(blocks) if block and not block.startswith('![')]
        blocks[first], blocks[second] = blocks[second], blocks[first]
        return '\n\n'.join(blocks)

    for result, reason in (
        (assess(novel, 31, incremental=True, missing=True), 'native-text-or-geometry-unverified'),
        (assess(novel, 31, incremental=True, transform=reorder), 'live-pdf-and-full-markdown-differ'),
    ):
        assert result['action'] == 'retain' and result['review'] and result['reason'] == reason


@pytest.mark.parametrize('extra', ['shared', 'hardlink', 'attached'])
def test_incremental_does_not_remove_an_attached_or_shared_image(tmp_path, extra):
    asset = 'assets/page-002.png'
    alias = 'assets/other.png'
    (tmp_path / 'assets').mkdir()
    (tmp_path / asset).write_bytes(b'page image')
    before = f'<!-- page:2 -->\r\n\r\n![page]({asset})\r\n'
    hashes = {asset: 'test-digest'}
    if extra == 'shared':
        before += f'\r\n<!-- page:3 -->\r\n\r\n[shared]({asset})\r\n'
    elif extra == 'hardlink':
        (tmp_path / alias).hardlink_to(tmp_path / asset)
        hashes[alias] = 'test-digest'
        before += f'\r\n[shared]({alias})\r\n'
    else:
        before += 'body text with no paragraph break\r\n'
    projection = trial.reader.Projection(before.encode(), hashes, [])
    records = [{'action': 'omit', 'page': 2, 'asset': asset}]
    lines, approved = trial._approved_lines(tmp_path, projection, records)
    assert ''.join(lines) == before and not approved
    assert records[0]['action'] == 'retain' and records[0]['review']
    assert records[0]['reason'] == 'page-image-reference-not-exclusive'
