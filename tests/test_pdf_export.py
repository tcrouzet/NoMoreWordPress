import csv
import json
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

import tools

TOOLS_DIR = str(Path(__file__).resolve().parents[1] / 'tools')
sys.path.insert(0, TOOLS_DIR)
try:
    import pdf_export
finally:
    sys.path.remove(TOOLS_DIR)


class PdfExportTests(unittest.TestCase):
    def post(self, identifier=1, content='<p>Un texte avec des accents et des apostrophes.</p>'):
        return {
            'id': identifier, 'title': f'Article {identifier}',
            'path_md': f'2026/12/article-{identifier}.md',
            'pub_date': identifier, 'pub_date_str': '2026-12-14T12:00:00+01:00',
            'url': f'/2026/12/14/article-{identifier}/',
            'canonical': f'https://example.test/2026/12/14/article-{identifier}/',
            'content': content,
        }

    def test_reuses_public_blog_selection_and_preserves_stored_urls(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / 'posts.db'
            with sqlite3.connect(database) as conn:
                conn.executescript('''
                    CREATE TABLE posts (id INTEGER, site TEXT, type INTEGER, pub_date INTEGER,
                        title TEXT, path_md TEXT, pub_date_str TEXT, url TEXT, content TEXT);
                    CREATE TABLE tags (tag_id INTEGER, tag_slug TEXT);
                    CREATE TABLE connectors (con_post_id INTEGER, con_tag_id INTEGER);
                    INSERT INTO tags VALUES (1, 'private'), (2, 'invisible');
                    INSERT INTO connectors VALUES (3,1), (4,2);
                ''')
                for identifier, site, kind, timestamp in ((2, 'test', 0, 1), (1, 'test', 0, 1),
                                                        (3, 'test', 0, 2), (4, 'test', 0, 3),
                                                        (5, 'other', 0, 1), (6, 'test', 2, 1)):
                    conn.execute('INSERT INTO posts VALUES (?,?,?,?,?,?,?,?,?)', (
                        identifier, site, kind, timestamp, 'Titre', 'article.md',
                        '2026-12-14', '/URL-Existante/', '<p>Texte</p>',
                    ))
            before = database.read_bytes()
            posts = pdf_export.load_posts({'site': 'test', 'canonical_domain': 'https://example.test/'}, database)
            self.assertEqual([post['id'] for post in posts], [1, 2])
            self.assertEqual(posts[0]['canonical'], 'https://example.test/URL-Existante/')
            self.assertEqual(database.read_bytes(), before)

    def test_removes_media_and_keeps_captions_links_and_preformatted_text(self):
        post = self.post(content='<h2>Sous-titre</h2><p>Un <em>mot</em> et <a href="https://example.test/">un lien</a>.</p><figure><img src="image.png"><figcaption>Légende</figcaption></figure><pre>a  b\nc</pre><iframe src="https://example.test/"></iframe>')
        content = post['content']
        html = pdf_export.article_html(post)
        self.assertNotIn('<img', html)
        self.assertNotIn('<iframe', html)
        self.assertNotIn('href=', html)
        self.assertIn('<u>un lien</u>', html)
        self.assertIn('<em>mot</em>', html)
        self.assertIn('Légende', html)
        self.assertIn('un lien', html)
        self.assertIn('<pre>a  b\nc</pre>', html)
        self.assertEqual(post['content'], content)

    def test_url_escaping_keeps_tex_special_characters(self):
        self.assertEqual(pdf_export.latex_url('https://x.test/a_b/?q=1&x=2%20#s'),
                         r'https://x.test/a\_b/?q=1\&x=2\%20\#s')
        self.assertEqual(pdf_export.latex_url('https://x.test/é'), 'https://x.test/Ã©')

    def test_terminal_controls_are_reported_without_changing_the_post(self):
        post = self.post(content='<pre>a  b\ntexte\x1b</pre>')
        self.assertIn('<pre>a  b\ntexte</pre>', pdf_export.article_html(post))
        self.assertIn('\x1b', post['content'])

    def test_character_count_includes_text_spaces_and_quotes_but_not_layout(self):
        blocks = [
            {'t': 'Div', 'c': [['identifiant-exclu', [], []], [
                {'t': 'Para', 'c': [
                    {'t': 'Strong', 'c': [{'t': 'Str', 'c': 'E\u0301te\u0301'}]},
                    {'t': 'Space'}, {'t': 'Str', 'c': '14.12.2026'},
                ]},
                {'t': 'Para', 'c': [{'t': 'Quoted', 'c': [
                    {'t': 'DoubleQuote'}, [{'t': 'Str', 'c': 'texte'}],
                ]}]},
                {'t': 'CodeBlock', 'c': [['', ['python'], []], 'a  b\nc']},
                {'t': 'RawBlock', 'c': ['latex', r'\ArchiveArticle{1} QR exclu']},
            ]]},
        ]
        self.assertEqual(pdf_export.count_characters(blocks), len('Été 14.12.2026“texte”a  bc'))

    def test_pdf_settings_accept_millimetres_and_validate_the_layout(self):
        settings = pdf_export.pdf_settings({'page_width': 203.2, 'page_height': 254,
                                           'inside-margin': 22.3, 'max-pages': 828, 'limit': False})
        self.assertEqual(settings['page_width'], 203.2)
        self.assertEqual(settings['inside-margin'], 22.3)
        self.assertFalse(settings['limit'])
        for invalid in ({'page_width': 0}, {'page_height': float('nan')}, {'top-magin': -1},
                        {'inside-margin': 300}, {'bottom-magin': 300},
                        {'limit': 'False'}, {'max-pages': 0}, {'max-pages': 1.5}):
            with self.subTest(settings=invalid), self.assertRaises(ValueError):
                pdf_export.pdf_settings(invalid)

    def test_year_boundary_keeps_the_last_fully_included_year(self):
        posts = [{'pub_date_str': date} for date in (
            '2019-12-10', '2020-01-01', '2020-12-31', '2021-01-01', '2021-06-01',
        )]
        for count, expected in ((1, 1), (2, 1), (3, 3), (4, 3), (5, 5), (0, 0)):
            with self.subTest(count=count):
                self.assertEqual(pdf_export.end_of_year_count(posts, count), expected)
        self.assertEqual(pdf_export.end_of_year_count(posts[1:3], 1), 0)

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_pandoc_preserves_article_order_and_compacts_headings(self):
        posts = [self.post(1, '<h2>Un intertitre</h2><p>Corps</p>'),
                 self.post(2, '<p><em>Italique</em> et <a href="https://example.test/adresse-invisible">libellé du lien</a>.</p>')]
        document, articles = pdf_export.prepare_document(posts)
        self.assertEqual(document['blocks'], [])
        self.assertEqual(len(articles), 2)
        self.assertIn(r'\ArchiveArticle{1}', articles[0][0]['c'][1])
        self.assertIn(r'\ArchiveArticle{2}', articles[1][0]['c'][1])
        self.assertNotIn('"t": "Header"', json.dumps(articles))
        self.assertIn('Un', json.dumps(articles))
        self.assertIn('"t": "Emph"', json.dumps(articles))
        self.assertIn('"t": "Underline"', json.dumps(articles))
        self.assertNotIn('adresse-invisible', json.dumps(articles))

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_long_articles_continue_across_pages_without_truncation(self):
        posts = [self.post(1), self.post(2, '<p>' + 'Long texte à conserver intégralement. ' * 3500 + '</p><pre>code\u202f→\nligne 2</pre><p><em>italique</em>, <strong><em>gras italique</em></strong>, <a href="https://example.test/adresse-invisible">lien</a> et <a href="https://example.test/unicode"><em>œuvre… 35 €</em></a>.</p>')]
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / 'archive.pdf'
            settings = {'page_width': 203.2, 'page_height': 254, 'inside-margin': 22.3,
                        'max-pages': 1, 'limit': False}
            pages, pagination = pdf_export.export_pdf(posts, destination, settings)
            self.assertGreater(pages, 2)
            self.assertEqual(pagination[1]['start'], 3)
            self.assertEqual(pagination[1]['end'], 3)
            self.assertEqual(pagination[2]['end'], pages)
            self.assertEqual(pages % 2, 0)
            self.assertTrue(destination.read_bytes().startswith(b'%PDF'))
            tex = (pdf_export.ROOT / '_temp/pdf-archive/archive.tex').read_text()
            self.assertIn('paperwidth=203.2mm', tex)
            self.assertIn('paperheight=254.0mm', tex)
            self.assertIn('inner=22.3mm', tex)
            self.assertIn('ItalicFont=BarlowCondensed-Italic.ttf', tex)
            self.assertIn('BoldItalicFont=BarlowCondensed-BoldItalic.ttf', tex)
            self.assertIn(r'\emph{italique}', tex)
            self.assertIn(r'\ul{lien}', tex)
            self.assertIn('Achevé d’imprimer', tex)
            self.assertIn('millions de signes.', tex)
            self.assertNotIn('espaces compris', tex)
            self.assertRegex(tex, r'Le \d{2}/\d{2}/\d{4}\.\\par')
            self.assertNotRegex(tex, r'Le \d{2}/\d{2}/\d{4} à ')
            self.assertIn(r'\AtTextLowerLeft', tex)
            self.assertNotIn(r'\AtTextCenter', tex)

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_enabled_limit_keeps_whole_articles_and_reuses_cached_qr(self):
        posts = [self.post(1), self.post(2, '<p>' + 'Long texte. ' * 10000 + '</p>')]
        with tempfile.TemporaryDirectory() as directory, patch.object(pdf_export, 'count_characters', return_value=8_536_681):
            destination = Path(directory) / 'limited.pdf'
            pdf_export.export_pdf(posts, destination)
            pages, pagination = pdf_export.export_pdf(posts, destination, {'limit': True, 'max-pages': 4})
            self.assertEqual(pages, 4)
            self.assertEqual(pagination[1]['end'], 3)
            self.assertEqual(set(pagination), {1})
            log = (pdf_export.ROOT / '_temp/pdf-limited/archive.log').read_text()
            self.assertIn('as previously calculated', log)
            tex = (pdf_export.ROOT / '_temp/pdf-limited/archive.tex').read_text()
            self.assertIn('8,5 millions de signes.', tex)

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_article_exceeding_the_limit_does_not_replace_an_existing_pdf(self):
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / 'oversized.pdf'
            destination.write_bytes(b'PDF precedent')
            post = self.post(1, '<p>' + 'Long texte. ' * 10000 + '</p>')
            with self.assertRaisesRegex(ValueError, 'premier article'):
                pdf_export.export_pdf([post], destination, {'limit': True, 'max-pages': 1})
            self.assertEqual(destination.read_bytes(), b'PDF precedent')

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_limited_export_drops_the_partially_included_year(self):
        posts = [self.post(1), self.post(2), self.post(3, '<p>' + 'Long texte. ' * 10000 + '</p>')]
        posts[0]['pub_date_str'] = '2019-12-10'
        posts[1]['pub_date_str'] = '2020-01-01'
        posts[2]['pub_date_str'] = '2020-02-01'
        with tempfile.TemporaryDirectory() as directory, patch.object(pdf_export, 'count_characters', return_value=5_377_785):
            destination = Path(directory) / 'year-boundary.pdf'
            settings = {'limit': True, 'max-pages': 4, 'title': 'Le blog & ses récits_100%',
                        'author': 'Marie & Paul', 'copyright': '(cc) Marie & Paul 2027'}
            pages, pagination = pdf_export.export_pdf(posts, destination, settings)
            self.assertEqual(pages, 4)
            self.assertEqual(set(pagination), {1})
            tex = (pdf_export.ROOT / '_temp/pdf-year-boundary/archive.tex').read_text()
            self.assertIn('5,4 millions de signes.', tex)
            self.assertIn(r'\textbf{Le blog \& ses récits\_100\%}', tex)
            self.assertIn(r'Marie \& Paul', tex)
            self.assertIn(r'(cc) Marie \& Paul 2027', tex)
            self.assertIn(r'2019\textendash{}2019', tex)
            self.assertNotIn(r'2019\textendash{}2020', tex)
            self.assertNotIn('Volume', tex)
            self.assertNotIn('archiveyellow', tex)
            self.assertNotIn('colorbox', tex)

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_all_articles_are_exported_once_across_volumes_with_shared_qr_cache(self):
        posts = [self.post(identifier, '<p>' + 'Un texte à lire. ' * 1700 + '</p>') for identifier in (1, 2)]
        posts[0]['pub_date_str'] = '2019-12-10'
        posts[1]['pub_date_str'] = '2020-01-01'
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / 'collection.pdf'
            outputs = pdf_export.export_volumes(posts, destination, {'limit': True, 'max-pages': 4})
            self.assertEqual([path.name for path in outputs], ['collection-volume-1.pdf', 'collection-volume-2.pdf'])
            identifiers = []
            for path in outputs:
                self.assertTrue(path.is_file())
                with path.with_suffix('.csv').open(encoding='utf-8', newline='') as file:
                    rows = list(csv.DictReader(file))
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]['start_page'], '3')
                self.assertEqual(rows[0]['end_page'], '4')
                identifiers.extend(int(row['id']) for row in rows)
            self.assertEqual(identifiers, [1, 2])
            cache = (pdf_export.ROOT / '_temp/pdf-collection/archive.aux').read_text()
            for post in posts:
                self.assertIn(post['canonical'], cache)
            log = (pdf_export.ROOT / '_temp/pdf-collection/archive.log').read_text()
            self.assertIn('as previously calculated', log)
            tex = (pdf_export.ROOT / '_temp/pdf-collection/archive.tex').read_text()
            self.assertNotIn('Volume', tex)
            outputs = pdf_export.export_volumes(posts, destination, {'limit': False, 'max-pages': 1})
            self.assertEqual(outputs, [destination])

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_even_colophon_page_counts_towards_the_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / 'even-limit.pdf'
            destination.write_bytes(b'PDF precedent')
            with self.assertRaisesRegex(ValueError, 'premier article'):
                pdf_export.export_pdf([self.post()], destination, {'limit': True, 'max-pages': 3})
            self.assertEqual(destination.read_bytes(), b'PDF precedent')

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_colophon_does_not_add_blank_pages_when_an_odd_page_is_full(self):
        for lines in (198, 199, 200):
            with self.subTest(lines=lines), tempfile.TemporaryDirectory() as directory:
                post = self.post(content='<p>' + 'Ligne témoin.<br>' * lines + '</p>')
                pages, _ = pdf_export.export_pdf([post], Path(directory) / 'full-page.pdf')
                self.assertEqual(pages, 4)


if __name__ == '__main__':
    unittest.main()
