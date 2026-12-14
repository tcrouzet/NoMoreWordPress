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
from datetime import datetime
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from db import Db
import tools


ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = Path(__file__).with_suffix('.tex')
FONTS = Path(__file__).with_name('pdf_fonts')


def pdf_settings(config=None):
    if config is not None and not isinstance(config, dict):
        raise ValueError('pdf doit être une section YAML')
    config = config or {}
    settings = {'page_width': 209.55, 'page_height': 279.4, 'top-magin': 6.35,
                'bottom-magin': 6.35, 'outside-margin': 6.35, 'inside-margin': 19.1}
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
    settings['max-pages'] = config.get('max-pages', 550)
    if not isinstance(settings['limit'], bool):
        raise ValueError('pdf.limit doit être true ou false')
    if type(settings['max-pages']) is not int or settings['max-pages'] < 1:
        raise ValueError('pdf.max-pages doit être un entier positif')
    return settings


def load_posts(config, database=ROOT / '_temp/posts.db'):
    database = Path(database).resolve()
    db = Db.__new__(Db)
    db.site = config['site']
    db.conn = sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)
    db.conn.row_factory = sqlite3.Row
    try:
        posts = [dict(post) for post in db.get_blog_posts(exclude_tags=['private', 'invisible'])]
    finally:
        db.conn.close()
    domain = config['canonical_domain'].rstrip('/') + '/'
    for post in posts:
        for field in ('title', 'url', 'pub_date_str'):
            if not post.get(field):
                raise ValueError(f"{post['path_md']} : champ {field} manquant")
        post['canonical'] = post['url'] if post['url'].startswith(('https://', 'http://')) else domain + post['url'].lstrip('/')
        parsed = urlsplit(post['canonical'])
        if parsed.scheme not in ('http', 'https') or not parsed.netloc:
            raise ValueError(f"URL invalide : {post['canonical']}")
    return sorted(posts, key=lambda post: (post['pub_date'], post['id']))


def article_html(post):
    content = post.get('content') or ''
    content, controls = re.subn(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', '', content)
    if controls:
        print(f"{post['path_md']} : {controls} caractères de contrôle non imprimables retirés.", flush=True)
    soup = BeautifulSoup(content, 'html.parser')
    for element in soup(['img', 'svg', 'iframe', 'video', 'audio', 'script', 'style', 'form', 'button', 'hr']):
        element.decompose()
    for link in soup.find_all('a'):
        if link.get('href'):
            link.name = 'u'
            link.attrs.clear()
        else:
            link.unwrap()
    date = datetime.fromisoformat(post['pub_date_str']).strftime('%d.%m.%Y')
    title = html.escape(post['title'])
    return f'<div id="archive-{post["id"]}"><h1>{title} - {date}</h1>{soup}</div>'


def run(command, **kwargs):
    result = subprocess.run(command, capture_output=True, text=True, **kwargs)
    if result.returncode:
        raise RuntimeError(f"Échec de {command[0]} :\n{result.stdout[-3000:]}\n{result.stderr[-3000:]}")
    return result.stdout


def latex_url(url):
    escaped = {'\\': r'\\', '%': r'\%', '#': r'\#', '&': r'\&', '_': r'\_', '$': r'\$', '{': r'\{', '}': r'\}', '^': r'\^', '~': r'\~'}
    # Le paquet qrcode attend des octets, LuaTeX lit des points de code Unicode.
    return ''.join(escaped.get(char, char) for char in url.encode('utf-8').decode('latin-1'))


def prepare_document(posts):
    source = ''.join(article_html(post) for post in posts)
    document = json.loads(run(['pandoc', '--from=html', '--to=json'], input=source))

    def compact(node):
        if isinstance(node, list):
            return [compact(item) for item in node]
        if isinstance(node, dict):
            if node.get('t') == 'Header':
                return {'t': 'Para', 'c': [{'t': 'Strong', 'c': compact(node['c'][2])}]}
            return {key: compact(value) for key, value in node.items()}
        return node

    articles = []
    for post, block in zip(posts, document['blocks'], strict=True):
        if block['t'] != 'Div' or block['c'][0][0] != f'archive-{post["id"]}':
            raise ValueError(f"Structure Pandoc inattendue : {post['path_md']}")
        qr = (
            f'\\ArchiveArticle{{{post["id"]}}}\n'
            '\\begin{wrapfigure}[7]{r}{15mm}\n'
            '\\resizebox{15mm}{!}{\\qrcode[height=15mm,padding,level=M,nolink]{'
            + latex_url(post['canonical']) + '}}\n\\end{wrapfigure}'
        )
        content = compact(block['c'][1])
        content.insert(0, {'t': 'RawBlock', 'c': ['latex', qr]})
        content.insert(2, {'t': 'RawBlock', 'c': ['latex', r'\vspace{0.8bp}']})
        content.append({'t': 'RawBlock', 'c': ['latex', f'\\ArchiveEnd{{{post["id"]}}}']})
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
            articles.setdefault(int(row[0]), {})[row[1]] = int(row[2])
    if pages is None:
        raise ValueError('Pagination LaTeX manquante')
    return pages, articles


def count_characters(node):
    def text(value):
        if isinstance(value, list):
            return ''.join(text(item) for item in value)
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
            return '“' + text(content[1]) + '”'
        return text(content)

    return len(unicodedata.normalize('NFC', text(node)).replace('\r', '').replace('\n', ''))


def end_of_year_count(posts, count):
    while count and count < len(posts):
        if posts[count - 1]['pub_date_str'][:4] != posts[count]['pub_date_str'][:4]:
            break
        count -= 1
    return count


def qr_cache(path):
    if not path.is_file():
        return set()
    return {line for line in path.read_text(encoding='utf-8').splitlines()
            if line.startswith(r'\qr@savematrix{') and line.endswith('}')}


def export_pdf(posts, destination, pdf_config=None, *, build_dir=None):
    settings = pdf_settings(pdf_config)
    if not posts:
        raise ValueError('Aucun article à exporter')
    for command in ('pandoc', 'lualatex'):
        if not shutil.which(command):
            raise RuntimeError(f'{command} doit être installé')
    document, articles = prepare_document(posts)
    pdf_config = pdf_config or {}
    for key, default in (('title', 'Archives du blog'), ('author', ''),
                         ('copyright', f"© {pdf_config.get('author', '')} {datetime.now().year}")):
        value = pdf_config.get(key, default)
        if not isinstance(value, str):
            raise ValueError(f'pdf.{key} doit être du texte')
        document['meta'][f'front_{key}'] = {'t': 'MetaInlines', 'c': [{'t': 'Str', 'c': value}]}
    article_counts = [count_characters(article) for article in articles]
    destination = Path(destination).resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    cache = ROOT / '_temp/pdf-tex-cache'
    cache.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, TEXMFVAR=str(cache), TEXMFCACHE=str(cache))
    directory = Path(build_dir) if build_dir is not None else ROOT / '_temp' / f'pdf-{destination.stem}'
    directory.mkdir(parents=True, exist_ok=True)
    aux = directory / 'archive.aux'
    cached_qr = qr_cache(aux)
    tex = directory / 'archive.tex'
    variables = ['-V', f'fontpath={FONTS.as_posix()}/']
    variables.extend(['-V', f'export_date={datetime.now().astimezone():%d/%m/%Y}'])
    for key, value in settings.items():
        if key not in ('limit', 'max-pages'):
            variables.extend(['-V', f'{key}={value}'])
    count = len(posts)
    while True:
        document['blocks'] = [block for article in articles[:count] for block in article]
        run([
            'pandoc', '--from=json', '--to=latex', '--standalone',
            '--syntax-highlighting=none', '--template', str(TEMPLATE),
            *variables, '-V', f'sign_count={sum(article_counts[:count]) / 1_000_000:.1f}'.replace('.', ','),
            '-V', f'front_start={posts[0]["pub_date_str"][:4]}',
            '-V', f'front_end={posts[count - 1]["pub_date_str"][:4]}',
            '-o', str(tex),
        ], input=json.dumps(document, ensure_ascii=False))
        print(f'Composition de {count} articles…', flush=True)
        run(['lualatex', '--no-shell-escape', '-interaction=nonstopmode', '-halt-on-error', tex.name], cwd=directory, env=env)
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
        year_count = end_of_year_count(posts, count)
        if year_count:
            count = year_count
            print(f"Fin d’année retenue : {posts[count - 1]['pub_date_str'][:4]}", flush=True)
        else:
            print('Aucune année complète ne tient : arrêt au dernier article complet.', flush=True)
    log = (directory / 'archive.log').read_text(errors='replace')
    missing = sorted(set(re.findall(r'Missing character:.*', log)))
    if missing:
        raise ValueError('Caractères absents des polices :\n' + '\n'.join(missing))
    shutil.copyfile(directory / 'archive.pdf', destination)
    return pages, pagination


def export_volumes(posts, destination, pdf_config=None):
    settings = pdf_settings(pdf_config)
    destination = Path(destination)
    build_dir = ROOT / '_temp' / f'pdf-{destination.stem}'
    remaining = posts
    outputs = []
    while remaining:
        number = len(outputs) + 1
        output = destination.with_name(f'{destination.stem}-volume-{number}.pdf') if settings['limit'] else destination
        pages, pagination = export_pdf(remaining, output, pdf_config, build_dir=build_dir)
        included = [post for post in remaining if post['id'] in pagination]
        with output.with_suffix('.csv').open('w', encoding='utf-8', newline='') as file:
            writer = csv.writer(file)
            writer.writerow(['id', 'title', 'date', 'url', 'start_page', 'end_page'])
            for post in included:
                location = pagination[post['id']]
                writer.writerow([post['id'], post['title'], post['pub_date_str'], post['canonical'], location['start'], location['end']])
        last = included[-1]
        print(f'{output} : {pages} pages, {len(included)} articles')
        print(f"Dernier inclus : {last['pub_date_str'][:10]} — {last['title']}\n{last['canonical']}")
        if pages < 75:
            print('Épreuve de moins de 75 pages : minimum du profil relié non atteint.')
        outputs.append(output)
        remaining = remaining[len(included):]
    print(f'{len(outputs)} volume(s), {len(posts)} articles exportés.')
    return outputs


def main():
    parser = argparse.ArgumentParser(description='Archive papier du blog, configurée dans le YAML du site.')
    parser.add_argument('site', nargs='?', default='tcrouzet')
    args = parser.parse_args()
    os.chdir(ROOT)
    config = tools.site_yml(args.site)
    posts = load_posts(config)
    pdf_settings(config.get('pdf'))
    pdf_config = {'title': config['title'], 'author': config['author'], **(config.get('pdf') or {})}
    export_volumes(posts, ROOT / '_output' / f'{args.site}.pdf', pdf_config)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as error:
        raise SystemExit(str(error))
