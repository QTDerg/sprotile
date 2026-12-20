"""Render Guide.md and versioned notes as one offline HTML file (Python 3.11+).

The source uses headings, paragraphs, simple lists, images, links, bold and
two-column tables. Fail on unfamiliar blocks to avoid silently losing steps.
"""
import argparse
import base64
from html import escape
from pathlib import Path
import re
import tomllib

DOCS = Path(__file__).resolve().parent
PACKAGE = DOCS.parent / 'sprotile'
TARGET = PACKAGE / 'assets' / 'guide.html'
VERSION = tomllib.loads((PACKAGE / 'blender_manifest.toml').read_text(encoding='utf-8'))['version']
GROUPS = {
    'Start here': ['put-brick-and-a-leaf-on-a-cube', 'install-or-update-sprotile', 'choose-a-tool-for-the-job'],
    'Tiles and mapping': ['map-or-paint-a-tile', 'picker-and-viewport-shortcuts', 'fit-one-tile-across-a-patch'],
    'Blending and paint': ['blend-two-tiles', 'paint-b-by-hand', 'paint-paths-and-blend-seams', 'duplicate-a-path',
                           'change-one-path', 'make-a-straight-path', 'blend-a-seam', 'grow-grass-or-snow-along-a-wall'],
    'Overlays': ['layer-an-overlay', 'make-a-soft-moss-stain'],
    'Library and export': ['reuse-a-blend-with-presets', 'find-and-edit-a-placed-blend', 'export-blends-to-unreal'],
    'Troubleshooting': ['why-is-the-old-tile-still-showing', 'fix-a-grey-mesh-or-misaligned-tile',
                        'fix-an-empty-overlay-scan'],
}
TITLES = {
    'put-brick-and-a-leaf-on-a-cube': 'Your first cube',
    'install-or-update-sprotile': 'Install or update',
    'paint-paths-and-blend-seams': 'Draw a path on a floor',
    'grow-grass-or-snow-along-a-wall': 'Grass and snow edges',
    'find-and-edit-a-placed-blend': 'Edit a placed blend',
    'why-is-the-old-tile-still-showing': 'The old tile still shows',
    'fix-a-grey-mesh-or-misaligned-tile': 'Grey mesh or wrong tile',
    'fix-an-empty-overlay-scan': 'Empty overlay scan',
}


def data_url(path, mime):
    return 'data:' + mime + ';base64,' + base64.b64encode(path.read_bytes()).decode('ascii')


def inline(line):
    def link(match):
        label, path = match.groups()
        if path == 'unreal/SprotileBlend.hlsl':
            url = data_url(DOCS / path, 'text/plain')
            return f'<a href="{url}" download="SprotileBlend.hlsl">{label} ↓</a>'
        if not (path.startswith('#') or path.startswith('https://')):
            raise ValueError(f'Unexpected link in guide: {path}')
        return f'<a href="{path}">{label}</a>'
    text = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', escape(line))
    return re.sub(r'\[([^\]]+)\]\(([^)]+)\)', link, text)


def render_section(body):
    out = []
    for block in re.split(r'\n\s*\n', body.strip()):
        lines = block.splitlines()
        if block.startswith('### '):
            out.append(f'<h2>{inline(block[4:])}</h2>')
        elif block.startswith('!['):
            alt, image = re.fullmatch(r'!\[(.*?)\]\(([^)]+)\)', block).groups()
            url = data_url(DOCS / image, 'image/png')
            kind = Path(image).stem
            out.append(f'<figure class="{kind}"><img src="{url}" alt="{escape(alt)}"></figure>')
        elif block.startswith('|'):
            rows = [[inline(v.strip()) for v in row.strip('|').split('|')] for row in lines]
            if rows[1] != ['---', '---'] or any(len(row) != 2 for row in rows):
                raise ValueError(f'Expected two columns: {block}')
            out.append('<table><thead><tr>' + ''.join(f'<th scope="col">{v}</th>' for v in rows[0]) +
                       '</tr></thead><tbody>')
            out.extend(f'<tr><td>{a}</td><td>{b}</td></tr>' for a, b in rows[2:])
            out.append('</tbody></table>')
        elif block.startswith(('1. ', '- ')):
            tag = 'ol' if block.startswith('1.') else 'ul'
            out.append(f'<{tag}>')
            for i, line in enumerate(lines, 1):
                prefix = f'{i}. ' if tag == 'ol' else '- '
                if not line.startswith(prefix):
                    raise ValueError(f'Unexpected list item: {line}')
                out.append(f'<li>{inline(line[len(prefix):])}</li>')
            out.append(f'</{tag}>')
        elif len(lines) == 1 and not block.startswith('#'):
            style = ' class="check"' if block.startswith('**Check your result.') else ''
            out.append(f'<p{style}>{inline(block)}</p>')
        else:
            raise ValueError(f'Unrecognised Markdown block: {block}')
    return '\n'.join(out)


def build():
    source = (DOCS / 'Guide.md').read_text(encoding='utf-8')
    pages = {}
    for section in re.split(r'^## ', source, flags=re.M)[1:]:
        title, meta, body = section.split('\n', 2)
        kind, words = re.fullmatch(r'<!-- (.+?) \| (.+?) -->', meta).groups()
        slug = re.sub(r'[^a-z0-9 -]', '', title.lower()).replace(' ', '-')
        if slug in pages:
            raise ValueError(f'Duplicate section: {slug}')
        pages[slug] = (title, kind, words, render_section(body))
    groups = dict(GROUPS)
    groups['Release notes'] = []
    notes = sorted(DOCS.glob('Sprotile-6.*-Notes.txt'),
                   key=lambda p: tuple(map(int, p.stem.split('-')[1].split('.'))), reverse=True)
    for path in notes:
        version = path.stem.split('-')[1]
        slug = 'release-' + version.replace('.', '-')
        groups['Release notes'].append(slug)
        body = path.read_text(encoding='utf-8').strip().split('\n\n', 1)[1]
        pages[slug] = ('Sprotile ' + version, 'Release', 'update release notes changelog changes ' + version,
                       f'<pre>{escape(body)}</pre>')
    order = [slug for group in groups.values() for slug in group]
    if set(order) != set(pages) or len(order) != len(pages) or f'release-{VERSION.replace(".", "-")}' not in order:
        raise ValueError('Check the guide contents and current release notes')
    if missing := set(re.findall(r'\]\(#([^)]+)\)', source)) - set(order):
        raise ValueError(f'Broken guide links: {missing}')
    nav, articles = [], []
    for group, slugs in groups.items():
        nav.append(f'<h2>{group}</h2>')
        for slug in slugs:
            title, kind, words, body = pages[slug]
            short = TITLES.get(slug, title)
            nav.append(f'<a href="#{slug}">{escape(short)}</a>')
            articles.append(f'<article id="{slug}" data-kind="{kind}" data-keywords="{escape(words)}">'
                            f'<div class="eyebrow">{group} <span>/</span> {kind}</div>'
                            f'<h1>{escape(title)}</h1>\n{body}\n</article>')
    template = (DOCS / 'guide-template.html').read_text(encoding='utf-8')
    return template.replace('@VERSION@', VERSION).replace('@CONTENTS@', '\n'.join(nav)).replace(
        '@ARTICLES@', '\n'.join(articles)).encode('utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='fail if the bundled copy needs regeneration')
    args = parser.parse_args()
    html = build()
    if args.check:
        if not TARGET.exists() or TARGET.read_bytes() != html:
            raise SystemExit('Run python -B docs/build_guide.py to refresh the bundled guide')
    else:
        TARGET.write_bytes(html)
    print(f'{TARGET.name} ({len(html):,} bytes)')
