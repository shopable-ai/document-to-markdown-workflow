#!/usr/bin/env python3
"""Index first-pass illustrations and render selected MinerU PDF evidence."""

import argparse
from io import BytesIO
import json
import math
from pathlib import Path
import re
import subprocess
import sys

from PIL import Image, ImageFilter, ImageOps, ImageStat

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'adapters'))
from scan_illustrations import digest_file, make_inventory


FIGURE_NUMBER = re.compile(r'[图表]\s*\d+(?:[.．-]\d+)+')


def raster_info(path, sha=None):
    with Image.open(path) as image:
        grey = ImageOps.exif_transpose(image).convert('L')
    size = list(grey.size)
    grey.thumbnail((768, 768))
    edge_rms = None
    if min(grey.size) > 2:
        edges = grey.filter(ImageFilter.FIND_EDGES).crop((1, 1, grey.width - 1, grey.height - 1))
        edge_rms = round(ImageStat.Stat(edges).rms[0], 2)
    return {'path': str(path), 'sha256': sha or digest_file(path), 'pixels': size,
            'bytes': path.stat().st_size, 'grey_stddev': round(ImageStat.Stat(grey).stddev[0], 2),
            'edge_rms': edge_rms}


def source_context(page, block):
    captions = [cap['content'] for cap in block.get('captions', [])]
    labels = {label.replace(' ', '').replace('．', '.')
              for caption in captions for label in FIGURE_NUMBER.findall(caption)}
    references = []
    for candidate in page['blocks']:
        content = candidate.get('content')
        if candidate['type'] != 'text' or not isinstance(content, str):
            continue
        for match in FIGURE_NUMBER.finditer(content):
            label = re.sub(r'\s+', '', match.group()).replace('．', '.')
            if label in labels:
                start, end = max(0, match.start() - 110), min(len(content), match.end() + 170)
                references.append({'bbox': candidate['bbox'], 'label': label,
                                   'excerpt': content[start:end], 'truncated': start > 0 or end < len(content)})
                break
        if len(references) == 2:
            break
    return {'pdf_page': page['page_idx'] + 1, 'bbox_normalized': block['bbox'],
            'type': block['type'], 'captions': captions, 'direct_same_page_references': references}


def render_crop(pdf, context, target, dpi, padding):
    page = str(context['pdf_page'])
    command = ['pdftoppm', '-cropbox', '-f', page, '-l', page, '-r', str(dpi), '-singlefile', '-png', str(pdf)]
    with Image.open(BytesIO(subprocess.run(command, check=True, capture_output=True).stdout)) as full:
        width, height = full.size
        x0, y0, x1, y1 = context['bbox_normalized']
        if not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
            raise ValueError(f'out-of-bounds source box on PDF page {page}')
        box = [math.floor(max(0, x0 - padding) * width), math.floor(max(0, y0 - padding) * height),
               math.ceil(min(1, x1 + padding) * width), math.ceil(min(1, y1 + padding) * height)]
        full.crop(box).save(target)
    return {'pdf_page': int(page), 'page_pixels': [width, height], 'crop_pixels': box,
            'dpi': dpi, 'padding_normalized': padding, 'renderer': 'pdftoppm -cropbox',
            'path': str(target), 'sha256': digest_file(target)}


def review(args):
    source, first, run = args.source.resolve(), args.first.resolve(), args.run.resolve()
    if any(run.is_relative_to(root) or root.is_relative_to(run) for root in (source, first)):
        raise ValueError('review directory must be disjoint from the original and first-pass directories')
    inventory = make_inventory(source, None)
    matched = {}
    for page in json.loads(args.structured.read_text(encoding='utf-8'))['pages']:
        for block in page['blocks']:
            if block.get('image_source'):
                name = Path(block['image_source']).name
                if name in matched:
                    raise ValueError(f'ambiguous MinerU asset: {name}')
                matched[name] = (page, block)
    selected = set(args.render)
    if selected - {item['id'] for item in inventory['items']}:
        raise ValueError('render selection contains an unknown stable ID')
    if selected and not args.pdf:
        raise ValueError('--render requires --pdf')
    pdf = args.pdf.resolve(strict=True) if args.pdf else None
    run.mkdir(parents=True)
    crops = run / 'crops'
    if selected:
        crops.mkdir()
    items = []
    for item in inventory['items']:
        name = Path(item['source'])
        jpg = first / 'images' / name.with_suffix('.jpg')
        md = first / name.with_suffix('.md')
        context = source_context(*matched[name.name]) if name.name in matched else None
        entry = {'id': item['id'], 'name': name.as_posix(),
                 'original': raster_info(source / name, item['sha256']),
                 'first_raster': raster_info(jpg) if jpg.is_file() else None,
                 'first_markdown': {'path': str(md), 'sha256': digest_file(md)} if md.is_file() else None,
                 'source_context': context}
        if item['id'] in selected:
            if not context:
                raise ValueError(f"no MinerU box for {item['id']}")
            target = crops / name.with_suffix('.png')
            target.parent.mkdir(parents=True, exist_ok=True)
            entry['crop'] = render_crop(pdf, context, target, args.dpi, args.padding)
        items.append(entry)
    report = {'structured': {'path': str(args.structured.resolve()), 'sha256': digest_file(args.structured)},
              'source_pdf': {'path': str(pdf), 'sha256': digest_file(pdf)} if pdf else None, 'items': items}
    output = run / 'screening.json'
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'path': str(output), 'items': len(items), 'rendered': len(selected),
                      'mapped': sum(item['source_context'] is not None for item in items)}, ensure_ascii=False))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ('source', 'first', 'structured', 'run'):
        cli.add_argument('--' + name, type=Path, required=True)
    cli.add_argument('--pdf', type=Path)
    cli.add_argument('--render', action='append', default=[], metavar='STABLE_ID')
    cli.add_argument('--dpi', type=int, default=450, choices=range(150, 601), metavar='150..600')
    cli.add_argument('--padding', type=float, default=0.008, metavar='NORMALIZED_MARGIN')
    args = cli.parse_args()
    if not 0 <= args.padding <= 0.05:
        cli.error('--padding must be between 0 and 0.05')
    review(args)


if __name__ == '__main__':
    main()
