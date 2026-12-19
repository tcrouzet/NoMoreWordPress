#!/usr/bin/env python3

import argparse
import csv
import html
import json
import math
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import unicodedata
from itertools import cycle
from datetime import datetime
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from db import Db
import pdf_carnet
import pdf_compact
import tools


ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = Path(__file__).with_name('pdf_export.tex')
FONTS = Path(__file__).with_name('pdf_fonts')


def pdf_settings(config=None):
    if config is not None and not isinstance(config, dict):
        raise ValueError('pdf doit être une section YAML')
    config = config or {}
    layout = config.get('layout', 'compact')
    if layout not in ('compact', 'carnet'):
        raise ValueError('pdf.layout doit être compact ou carnet')
    settings = {'page_width': 209.55, 'page_height': 279.4, 'top-magin': 6.35,
                'bottom-magin': 6.35, 'outside-margin': 6.35, 'inside-margin': 19.1}
    if layout == 'carnet':
        settings.update({'top-magin': 22, 'bottom-magin': 16, 'outside-margin': 16, 'inside-margin': 22})
    for key, default in settings.items():
        value = config.get(key, default)
        try:
            number = float(value)
        except (ValueError, TypeError):
            raise ValueError(f'pdf.{key} doit être une dimension en millimètres') from None
        if isinstance(value, bool) or not math.isfinite(number) or number < 0:
            raise ValueError(f'pdf.{key} : dimension invalide')
        settings[key] = number
    if settings['page_width'] <= settings['inside-margin'] + settings['outside-margin'] + 38:
        raise ValueError('pdf : largeur insuffisante pour deux colonnes et les QR')
    if settings['page_height'] <= settings['top-magin'] + settings['bottom-magin'] + 22:
        raise ValueError('pdf : hauteur insuffisante pour les marges et les QR')
    settings['limit'] = config.get('limit', False)
    settings['justification'] = config.get('justification', False)
    settings['hyphenation'] = config.get('hyphenation', False)
    settings['max-pages'] = config.get('max-pages', 550)
    for key in ('limit', 'justification', 'hyphenation'):
        if not isinstance(settings[key], bool):
            raise ValueError(f'pdf.{key} doit être true ou false')
    if type(settings['max-pages']) is not int or settings['max-pages'] < 1:
        raise ValueError('pdf.max-pages doit être un entier positif')
    settings['layout'] = layout
    settings['cover'] = None
    if config.get('cover') is not None:
        if config.get('type') not in ('paperback', 'hardcover'):
            raise ValueError('pdf.cover nécessite pdf.type: paperback ou hardcover')
        if not isinstance(config['cover'], dict):
            raise ValueError('pdf.cover doit être une section YAML')
        cover = {}
        for key in ('spine-per-page', 'spine-extra', 'bleed-horizontal', 'bleed-vertical',
                    'safe-margin', 'spine-safe-margin', 'spine-overlay', 'margin'):
            value = config['cover'].get(key, 0 if key in ('spine-overlay', 'margin') else None)
            try:
                number = float(value)
            except (TypeError, ValueError):
                raise ValueError(f'pdf.cover.{key} doit être une dimension en millimètres') from None
            if isinstance(value, bool) or not math.isfinite(number) or number < 0 or (key == 'spine-per-page' and number == 0):
                raise ValueError(f'pdf.cover.{key} : dimension invalide')
            cover[key] = number
        for key, default in (('color', 'FFD500'), ('spine-color', '000000')):
            value = config['cover'].get(key, default)
            if value == '0':
                value = '000000'
            if not isinstance(value, str) or not re.fullmatch(r'[0-9A-Fa-f]{6}', value):
                raise ValueError(f'pdf.cover.{key} doit contenir 6 chiffres hexadécimaux, ou "0" pour noir')
            cover[key] = value.upper()
        inset = cover['safe-margin'] + cover['margin']
        if (2 * inset >= settings['page_height']
                or 2 * inset + cover['spine-overlay'] >= settings['page_width']):
            raise ValueError('pdf.cover : espace insuffisant pour les marges et le texte')
        settings['cover'] = cover
    return settings


def cover_geometry(pages, config):
    if type(pages) is not int or pages < 1:
        raise ValueError('Le nombre de pages doit être un entier positif')
    settings = pdf_settings(config)
    cover = settings['cover']
    if cover is None:
        raise ValueError('pdf.cover doit être défini')
    width, height = settings['page_width'], settings['page_height']
    bleed_x, bleed_y = cover['bleed-horizontal'], cover['bleed-vertical']
    safe = cover['safe-margin']
    overlay = cover['spine-overlay']
    spine = pages * cover['spine-per-page'] + cover['spine-extra']
    usable = max(0, spine - 2 * cover['spine-safe-margin'])
    inset = safe + cover['margin']
    front_height = height - 2 * inset
    title_y = bleed_y + safe + .65 * (height - 2 * safe)
    author_y = bleed_y + inset + .1 * front_height
    title_room = 2 * min(title_y - bleed_y - inset, bleed_y + height - inset - title_y)
    if title_room <= 0:
        raise ValueError('pdf.cover.margin : marge incompatible avec la position du titre')
    return {'spine': spine, 'width': 2 * width + spine + 2 * bleed_x,
            'height': height + 2 * bleed_y, 'spine_left': bleed_x + width,
            'band_left': bleed_x + width - overlay, 'band_width': spine + 2 * overlay,
            'spine_center': bleed_x + width + spine / 2, 'mid_y': bleed_y + height / 2,
            'spine_safe_width': usable, 'spine_title': usable > 0,
            'spine_text_width': .8 * usable, 'spine_text_length': .8 * (height - 2 * safe),
            'front_x': bleed_x + width + spine + overlay + inset, 'front_y': bleed_y + inset,
            'front_center': bleed_x + width + spine + (width + overlay) / 2,
            'front_width': width - overlay - 2 * inset, 'front_height': front_height,
            'front_title_y': title_y, 'front_title_height': min(.6 * front_height, title_room),
            'front_author_y': author_y, 'front_dates_y': (title_y + author_y) / 2}


def load_posts(config, database=ROOT / '_temp/posts.db', profile_name='pdf'):
    profile = config.get(profile_name)
    if profile is None:
        profile = {}
    if not isinstance(profile, dict):
        raise ValueError('pdf doit être une section YAML')
    excluded = profile.get('exclude', [])
    included = profile.get('include', [])
    for field, tags in (('exclude', excluded), ('include', included)):
        if not isinstance(tags, list) or any(not isinstance(tag, str) for tag in tags):
            raise ValueError(f'pdf.{field} doit être une liste de tags')
    from_date = profile.get('from_date')
    if from_date is not None and (type(from_date) is not int or not 1 <= from_date <= 9999):
        raise ValueError('pdf.from_date doit être une année entière entre 1 et 9999')
    database = Path(database).resolve()
    db = Db.__new__(Db)
    db.site = config['site']
    db.conn = sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)
    db.conn.row_factory = sqlite3.Row
    try:
        posts = [dict(post) for post in db.get_blog_posts(
            exclude_tags=excluded, include_tags=included)]
    finally:
        db.conn.close()
    domain = config['canonical_domain'].rstrip('/') + '/'
    for post in posts:
        if config.get('vault'):
            post['source_path'] = str(Path(config['vault']) / post['path_md'])
        for field in ('title', 'url', 'pub_date_str'):
            if not post.get(field):
                raise ValueError(f"{post['path_md']} : champ {field} manquant")
        post['canonical'] = post['url'] if post['url'].startswith(('https://', 'http://')) else domain + post['url'].lstrip('/')
        parsed = urlsplit(post['canonical'])
        if parsed.scheme not in ('http', 'https') or not parsed.netloc:
            raise ValueError(f"URL invalide : {post['canonical']}")
    if from_date is not None:
        posts = [post for post in posts if int(archive_year(post, profile.get('layout', 'compact'))) >= from_date]
    if profile.get('layout') == 'carnet':
        return sorted(posts, key=lambda post: (*pdf_carnet.period(post), post['pub_date'], post['id']))
    return sorted(posts, key=lambda post: (post['pub_date'], post['id']))


def article_html(post, layout='compact', images_dir=None):
    content = post.get('content') or ''
    content, controls = re.subn(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', '', content)
    if controls:
        print(f"{post['path_md']} : {controls} caractères de contrôle non imprimables retirés.", flush=True)
    soup = BeautifulSoup(content, 'html.parser')
    discarded = ['svg', 'iframe', 'video', 'audio', 'script', 'style', 'form', 'button']
    if layout == 'compact':
        discarded.append('img')
    for element in soup(discarded):
        element.decompose()
    if layout == 'carnet':
        pdf_carnet.prepare_images(soup, post, images_dir)
    for link in soup.find_all('a'):
        if link.get('href'):
            link.name = 'u'
            link.attrs.clear()
        else:
            link.unwrap()
    date = datetime.fromisoformat(post['pub_date_str']).strftime('%d.%m.%Y')
    title = html.escape(post['title'])
    heading = f'<h1>{title} - {date}</h1>' if layout == 'compact' else ''
    return f'<div id="archive-{post["id"]}">{heading}{soup}</div>'


def run(command, **kwargs):
    result = subprocess.run(command, capture_output=True, text=True, **kwargs)
    if result.returncode:
        raise RuntimeError(f"Échec de {command[0]} :\n{result.stdout[-3000:]}\n{result.stderr[-3000:]}")
    return result.stdout


def latex_text(text):
    escaped = {'\\': r'\\', '%': r'\%', '#': r'\#', '&': r'\&', '_': r'\_', '$': r'\$', '{': r'\{', '}': r'\}', '^': r'\^', '~': r'\~'}
    return ''.join(escaped.get(char, char) for char in text)


def latex_url(url):
    # Le paquet qrcode attend des octets, LuaTeX lit des points de code Unicode.
    return latex_text(url.encode('utf-8').decode('latin-1'))


def prepare_document(posts, layout='compact', images_dir=None, *, photo_groups=None):
    source = ''.join(article_html(post, layout, images_dir) for post in posts)
    document = json.loads(run(['pandoc', '--from=html', '--to=json'], input=source))
    articles = []
    previous_year = None
    five_styles = cycle(pdf_carnet.FIVE_PHOTO_STYLES)
    for post, block in zip(posts, document['blocks'], strict=True):
        if block['t'] != 'Div' or block['c'][0][0] != f'archive-{post["id"]}':
            raise ValueError(f"Structure Pandoc inattendue : {post['path_md']}")
        if layout == 'carnet':
            year = archive_year(post, layout)
            content = pdf_carnet.article_blocks(block['c'][1], post, new_year=year != previous_year,
                                                photo_groups=photo_groups, five_styles=five_styles)
            previous_year = year
        else:
            content = pdf_compact.article_blocks(block['c'][1], post)
        articles.append(content)
    document['blocks'] = []
    return document, articles


def read_pagination(path):
    pages = None
    articles = {}
    for row in csv.reader(path.read_text().splitlines()):
        if row[0] == 'pages':
            pages = int(row[1])
        else:
            article = articles.setdefault(int(row[0]), {})
            page = int(row[2])
            article[row[1]] = max(article.get(row[1], page), page) if row[1] == 'end' else page
    if pages is None:
        raise ValueError('Pagination LaTeX manquante')
    return pages, articles


def plain_text(value):
    if isinstance(value, list):
        return ''.join(plain_text(item) for item in value)
    if not isinstance(value, dict):
        return ''
    kind, content = value.get('t'), value.get('c', [])
    if kind == 'Str':
        return content
    if kind in ('Space', 'SoftBreak'):
        return ' '
    if kind in ('Code', 'CodeBlock', 'Math'):
        return content[-1]
    if kind in ('RawInline', 'RawBlock'):
        return ''
    if kind == 'Quoted':
        return '“' + plain_text(content[1]) + '”'
    return plain_text(content)


def count_characters(node):
    return len(unicodedata.normalize('NFC', plain_text(node)).replace('\r', '').replace('\n', ''))


def archive_year(post, layout='compact'):
    if layout == 'carnet':
        return str(pdf_carnet.period(post)[0])
    return post['pub_date_str'][:4]


def end_of_year_count(posts, count, layout='compact'):
    while count and count < len(posts):
        if archive_year(posts[count - 1], layout) != archive_year(posts[count], layout):
            break
        count -= 1
    return count


def qr_cache(path):
    if not path.is_file():
        return set()
    return {line for line in path.read_text(encoding='utf-8').splitlines()
            if line.startswith(r'\qr@savematrix{') and line.endswith('}')}


def book_metadata(config):
    metadata = {}
    for key, default in (('title', 'Archives du blog'), ('author', ''),
                         ('copyright', f"© {config.get('author', '')} {datetime.now().year}")):
        value = config.get(key, default)
        if not isinstance(value, str):
            raise ValueError(f'pdf.{key} doit être du texte')
        metadata[f'front_{key}'] = {'t': 'MetaInlines', 'c': [{'t': 'Str', 'c': value}]}
    return metadata


def render_document(document, template, variables, directory, *, refine=None):
    cache = ROOT / '_temp/pdf-tex-cache'
    cache.mkdir(parents=True, exist_ok=True)
    directory.mkdir(parents=True, exist_ok=True)
    tex = directory / 'archive.tex'

    def write_tex(content):
        run(['pandoc', '--from=json', '--to=latex', '--standalone',
             '--syntax-highlighting=none', '--template', str(template),
             '-V', f'fontpath={FONTS.as_posix()}/', *variables, '-o', str(tex)],
            input=json.dumps(content, ensure_ascii=False))

    def compile_tex():
        run(['lualatex', '--no-shell-escape', '-interaction=nonstopmode', '-halt-on-error', tex.name],
            cwd=directory, env=dict(os.environ, TEXMFVAR=str(cache), TEXMFCACHE=str(cache)))

    write_tex(document)
    compile_tex()
    if refine:
        aux = tex.with_suffix('.aux')
        for adjust in (refine, lambda path: pdf_carnet.move_final_photos(document, path)):
            revised = adjust(aux)
            if revised is not None:
                document = revised
                write_tex(document)
                compile_tex()
        tried = set()
        while True:
            _, before = read_pagination(tex.with_suffix('.archive'))
            trials = pdf_carnet.sheet_trials(document['blocks'], aux, before, tried)
            if not trials:
                break
            tried.update(index for index, _ in trials.values())
            best = document['blocks'].copy()
            labels = aux.read_text()
            heights = pdf_carnet.printed_heights(labels)
            photo_pages = pdf_carnet.printed_pages(labels)
            neighbors = pdf_carnet.sheet_neighbors(best, trials, photo_pages)
            ids = {m: s.ids + ([neighbors[m][2]] if m in neighbors else []) for m, (_, s) in trials.items()}

            def score(page_range, ids, measured, sheet_priority=0):
                return page_range['end'] - page_range['start'], -sheet_priority, -sum(measured[i]**2 for i in ids)

            scores = {m: score(before[m], members, heights) for m, members in ids.items()}
            blocks = best
            for variant in ('shared', 'full', 'pair', 'stack', 'natural', 'diagonal', 'nine'):
                active = {m: (idx, s) for m, (idx, s) in trials.items()
                          if (len(s.ids) != 6 or variant in ('pair', 'stack')) and (
                          variant in ('shared', 'natural') or (variant == 'nine' and m in neighbors) or
                          (variant == 'diagonal' and len(s.ids) == 8) or
                          (variant == 'full' and (best[idx] is s or photo_pages[s.ids[0]] >= before[m]['end'] - 1)) or
                          (variant in ('pair', 'stack') and len(s.ids) == 6))}
                if not active:
                    continue
                blocks = best.copy()
                for month, (index, sheet) in active.items():
                    if variant in ('pair', 'stack'):
                        offset = min(photo_pages[sheet.ids[0]] + 1, before[month]['end']) - before[month]['start']
                        blocks[index] = sheet.split_four_two(offset, (2,) if variant == 'pair' else (1, 1))
                    elif variant == 'diagonal':
                        blocks[index] = sheet.diagonal_page()
                    elif variant == 'natural':
                        blocks[index] = pdf_carnet.PhotoSheet(document['blocks'][index].records, full_height=True)
                    elif variant == 'nine':
                        _, loose, _ = neighbors[month]
                        blocks[index] = pdf_carnet.PhotoSheet((*sheet.records, blocks[loose].record), sizes=(2, 2, 3, 2), full_height=True)
                        blocks[loose] = pdf_carnet.raw('')
                    else:
                        blocks[index] = (pdf_carnet.PhotoSheet(sheet.records, sizes=sheet.sizes, full_height=True)
                                         if variant == 'full' else sheet)
                write_tex(dict(document, blocks=blocks))
                compile_tex()
                _, after = read_pagination(tex.with_suffix('.archive'))
                labels = aux.read_text()
                measured = pdf_carnet.printed_heights(labels)
                placed = pdf_carnet.printed_pages(labels)
                for month, (index, sheet) in active.items():
                    if variant in ('pair', 'stack'):
                        first = placed.get(sheet.ids[0])
                        if first is None:
                            continue
                        if any(placed.get(i) != first + (n >= 4) for n, i in enumerate(sheet.ids)):
                            continue
                    if all(i in measured for i in ids[month]):
                        page = placed[sheet.ids[0]]
                        priority = int(variant == 'full' and f'\\newlabel{{archive-filled-sheet-{page}}}' in labels)
                        if variant == 'diagonal':
                            if f'\\newlabel{{archive-filled-sheet-{page}}}' not in labels:
                                continue
                            priority = 2
                        if variant in ('pair', 'stack'):
                            priority = 1
                        if variant == 'nine':
                            shift = after[month]['start'] - before[month]['start']
                            if any(placed[i] != page or abs(page - shift - photo_pages[i]) > 1 for i in ids[month]):
                                continue
                            if f'\\newlabel{{archive-sheet-{page}}}' in labels:
                                priority = 2
                        candidate = score(after[month], ids[month], measured, priority)
                        if candidate < scores[month]:
                            scores[month], best[index] = candidate, blocks[index]
                            if variant == 'nine':
                                loose = neighbors[month][1]
                                best[loose] = blocks[loose]
            if best != blocks:
                write_tex(dict(document, blocks=best))
                compile_tex()
            document = dict(document, blocks=best)
    if 'Rerun to get cross-references right' in tex.with_suffix('.log').read_text(errors='replace'):
        compile_tex()


def save_pdf(directory, destination):
    log = (directory / 'archive.log').read_text(errors='replace')
    missing = sorted(set(re.findall(r'Missing character:.*', log)))
    if missing:
        raise ValueError('Caractères absents des polices :\n' + '\n'.join(missing))
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(directory / 'archive.pdf', destination)


def export_cover(pages, destination, pdf_config, start_year, end_year):
    geometry = cover_geometry(pages, pdf_config)
    cover = pdf_settings(pdf_config)['cover']
    document = json.loads(run(['pandoc', '--from=html', '--to=json'], input=''))
    document['meta'] = book_metadata(pdf_config)
    document['meta']['spine_title'] = {'t': 'MetaBool', 'c': geometry['spine_title']}
    variables = ['-V', f'front_start={start_year}', '-V', f'front_end={end_year}',
                 '-V', f'color={cover["color"]}', '-V', f'spine_color={cover["spine-color"]}']
    for key, value in geometry.items():
        if key != 'spine_title':
            variables.extend(['-V', f'{key}={value:.6f}'.rstrip('0').rstrip('.')])
    destination = Path(destination).resolve()
    directory = ROOT / '_temp' / f'pdf-{destination.stem}'
    render_document(document, Path(__file__).with_name('pdf_cover.tex'), variables, directory)
    save_pdf(directory, destination)
    print(f'{destination} : {geometry["width"]:.3f} × {geometry["height"]:.3f} mm, dos {geometry["spine"]:.3f} mm')
    if not geometry['spine_title']:
        print('Dos trop fin pour les marges de sécurité : titre de tranche omis.')


def export_covers(destination, pdf_config):
    settings = pdf_settings(pdf_config)
    if settings['cover'] is None:
        raise ValueError('pdf.cover doit être défini')
    destination = Path(destination)
    if settings['limit']:
        pattern = re.compile(re.escape(destination.stem) + r'-volume-([1-9]\d*)\.pdf')
        interiors = sorted((path for path in destination.parent.glob(f'{destination.stem}-volume-*.pdf')
                            if pattern.fullmatch(path.name)),
                           key=lambda path: int(pattern.fullmatch(path.name)[1]))
    else:
        interiors = [destination] if destination.is_file() else []
    if not interiors:
        raise ValueError(f'Aucun PDF intérieur existant pour {destination.stem} ; générer les intérieurs avant les couvertures.')
    for interior in interiors:
        index = interior.with_suffix('.csv')
        with index.open(encoding='utf-8', newline='') as file:
            rows = list(csv.DictReader(file))
        try:
            start = archive_year({'title': rows[0]['title'], 'pub_date_str': datetime.fromisoformat(rows[0]['date']).isoformat()}, settings['layout'])
            end = archive_year({'title': rows[-1]['title'], 'pub_date_str': datetime.fromisoformat(rows[-1]['date']).isoformat()}, settings['layout'])
        except (IndexError, KeyError, TypeError, ValueError):
            raise ValueError(f'{index} : index CSV vide ou dates invalides') from None
        pages = int(run(['texlua', str(Path(__file__).with_name('pdf_pages.lua')),
                         str(interior.resolve())]).strip())
        export_cover(pages, interior.with_name(f'{interior.stem}-cover.pdf'), pdf_config, start, end)


def export_pdf(posts, destination, pdf_config=None, *, build_dir=None):
    settings = pdf_settings(pdf_config)
    if not posts:
        raise ValueError('Aucun article à exporter')
    for command in ('pandoc', 'lualatex'):
        if not shutil.which(command):
            raise RuntimeError(f'{command} doit être installé')
    destination = Path(destination).resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    directory = Path(build_dir) if build_dir is not None else ROOT / '_temp' / f'pdf-{destination.stem}'
    directory.mkdir(parents=True, exist_ok=True)
    document, articles = prepare_document(posts, settings['layout'], directory / 'images')
    for key in ('justification', 'hyphenation'):
        document['meta'][key] = {'t': 'MetaBool', 'c': settings[key]}
    document['meta'].update(book_metadata(pdf_config or {}))
    article_counts = [count_characters(article) for article in articles]
    aux = directory / 'archive.aux'
    cached_qr = qr_cache(aux)
    variables = ['-V', f'export_date={datetime.now().astimezone():%d/%m/%Y}']
    if settings['layout'] == 'carnet':
        variables.extend(['-V', f'carnet_lua={Path(__file__).with_name("pdf_carnet.lua").as_posix()}'])
    for key, value in settings.items():
        if key not in ('limit', 'max-pages', 'justification', 'hyphenation', 'cover', 'layout'):
            variables.extend(['-V', f'{key}={value}'])
    count = len(posts)
    while True:
        document['blocks'] = [block for article in articles[:count] for block in article]
        print(f'Composition de {count} articles…', flush=True)
        template = TEMPLATE if settings['layout'] == 'compact' else TEMPLATE.with_name('pdf_carnet.tex')
        render_document(document, template, [
            *variables, '-V', f'sign_count={sum(article_counts[:count]) / 1_000_000:.1f}'.replace('.', ','),
            '-V', f'front_start={archive_year(posts[0], settings["layout"])}',
            '-V', f'front_end={archive_year(posts[count - 1], settings["layout"])}',
        ], directory, refine=(lambda aux: pdf_carnet.regroup(
            posts[:count], articles[:count], directory / 'images', document['meta'], aux)
        ) if settings['layout'] == 'carnet' else None)
        used_qr = qr_cache(aux)
        # LaTeX ne réécrit que les QR utilisés : garder ceux des autres volumes.
        if missing_qr := cached_qr - used_qr:
            with aux.open('a', encoding='utf-8') as file:
                file.write('\n' + '\n'.join(sorted(missing_qr)) + '\n')
        cached_qr |= used_qr
        pages, pagination = read_pagination(directory / 'archive.archive')
        for post in posts[:count]:
            if not {'start', 'end'}.issubset(pagination.get(post['id'], {})):
                raise ValueError(f"Article incomplet : {post['path_md']}")
        if not settings['limit'] or pages <= settings['max-pages']:
            break
        included = 0
        for post in posts[:count]:
            if pagination[post['id']]['end'] > settings['max-pages']:
                break
            included += 1
        count = min(included, count - 1)
        if not count:
            raise ValueError(f"Le premier article dépasse {settings['max-pages']} pages")
        year_count = end_of_year_count(posts, count, settings['layout'])
        if year_count:
            count = year_count
            print(f"Fin d’année retenue : {archive_year(posts[count - 1], settings['layout'])}", flush=True)
        else:
            print('Aucune année complète ne tient : arrêt au dernier article complet.', flush=True)
    if settings['layout'] == 'carnet':
        titles = {post['id']: post['title'] for post in posts[:count]}
        for month, page, side, lines in re.findall(r'archive-gap:(\d+):(\d+):(gauche|droite):(\d+)', (directory / 'archive.log').read_text(errors='replace')):
            month, page = int(month), int(page)
            if month in titles and pagination[month]['start'] <= page < pagination[month]['end']:
                print(f"À vérifier : {titles[month]}, p. {page}, colonne {side} : {lines} lignes libres en pied.")
    save_pdf(directory, destination)
    return pages, pagination


def export_volumes(posts, destination, pdf_config=None, *, first_only=False):
    settings = pdf_settings(pdf_config)
    destination = Path(destination)
    build_dir = ROOT / '_temp' / f'pdf-{destination.stem}'
    remaining = posts
    outputs = []
    while remaining:
        number = len(outputs) + 1
        output = destination.with_name(f'{destination.stem}-volume-{number}.pdf') if settings['limit'] else destination
        if first_only and settings['limit'] and output.with_suffix('.csv').is_file():
            with output.with_suffix('.csv').open(encoding='utf-8', newline='') as file:
                last_id = None
                for row in csv.DictReader(file):
                    last_id = row.get('id')
            cutoff = next((i for i, post in enumerate(remaining, 1) if str(post['id']) == last_id), len(remaining))
            remaining = remaining[:cutoff]
        pages, pagination = export_pdf(remaining, output, pdf_config, build_dir=build_dir)
        included = [post for post in remaining if post['id'] in pagination]
        with output.with_suffix('.csv').open('w', encoding='utf-8', newline='') as file:
            writer = csv.writer(file)
            writer.writerow(['id', 'title', 'date', 'url', 'start_page', 'end_page'])
            for post in included:
                location = pagination[post['id']]
                writer.writerow([post['id'], post['title'], post['pub_date_str'], post['canonical'], location['start'], location['end']])
        last = included[-1]
        if settings['cover'] is not None:
            export_cover(pages, output.with_name(f'{output.stem}-cover.pdf'), pdf_config,
                         archive_year(included[0], settings['layout']), archive_year(last, settings['layout']))
        print(f'{output} : {pages} pages, {len(included)} articles')
        print(f"Dernier inclus : {last['pub_date_str'][:10]} — {last['title']}\n{last['canonical']}")
        if pages < 75 and (pdf_config or {}).get('type') != 'paperback':
            print('Épreuve de moins de 75 pages : minimum du profil relié non atteint.')
        outputs.append(output)
        if first_only:
            print(f'1 volume, {len(included)} articles exportés.')
            return outputs
        remaining = remaining[len(included):]
    print(f'{len(outputs)} volume(s), {len(posts)} articles exportés.')
    return outputs


def main(argv=None):
    parser = argparse.ArgumentParser(description='Archive papier du blog, configurée dans le YAML du site.')
    parser.add_argument('profile', nargs='?', default='pdf', help='clé du profil dans le YAML du site')
    parser.add_argument('mode', nargs='?', choices=['cover', '1'], help='cover : couvertures seules ; 1 : premier volume seulement')
    parser.add_argument('--site', default='tcrouzet')
    args = parser.parse_args(argv)
    if args.profile == 'cover':
        args.profile, args.mode = 'pdf', 'cover'
    if not re.fullmatch(r'[\w-]+', args.profile):
        raise ValueError('Nom de profil PDF invalide')
    os.chdir(ROOT)
    config = tools.site_yml(args.site)
    if args.profile not in config:
        raise ValueError(f'Profil PDF absent du YAML : {args.profile}')
    pdf_settings(config[args.profile])
    pdf_config = {'title': config['title'], 'author': config['author'], **(config[args.profile] or {})}
    name = args.site if args.profile == 'pdf' else f'{args.site}-{args.profile}'
    destination = ROOT / '_output' / f'{name}.pdf'
    if args.mode == 'cover':
        export_covers(destination, pdf_config)
    else:
        export_volumes(load_posts(config, ROOT / '_temp/posts.db', args.profile), destination, pdf_config,
                       first_only=args.mode == '1')
