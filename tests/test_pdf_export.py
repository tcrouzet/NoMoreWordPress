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
    import export_pdf as pdf_export
finally:
    sys.path.remove(TOOLS_DIR)


class PdfExportTests(unittest.TestCase):
    def test_first_volume_command_stops_and_reuses_existing_boundary(self):
        posts = [self.post(i) for i in (1, 2, 3)]
        config = {'title': 'Test', 'author': 'Auteur', 'pdf_color': self.cover_config(limit=True)}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / '_output'
            output.mkdir()
            second = output / 'tcrouzet-pdf_color-volume-2.pdf'
            second.write_bytes(b'volume intact')
            for expected in (posts, posts[:2]):
                with patch.object(pdf_export, 'ROOT', root), patch.object(pdf_export.os, 'chdir'), \
                     patch.object(pdf_export, 'tools', **{'site_yml.return_value': config}), \
                     patch.object(pdf_export, 'load_posts', return_value=posts), \
                     patch.object(pdf_export, 'export_pdf', return_value=(80, {i: {'start': i, 'end': i} for i in (1, 2)})) as render, \
                     patch.object(pdf_export, 'export_cover') as cover:
                    pdf_export.main(['pdf_color', '1'])
                    render.assert_called_once()
                    self.assertEqual(render.call_args.args[:2], (expected, output / 'tcrouzet-pdf_color-volume-1.pdf'))
                    cover.assert_called_once()
                    self.assertEqual(second.read_bytes(), b'volume intact')

    def cover_config(self, **overrides):
        return {'type': 'paperback', 'page_width': 210, 'page_height': 297,
                'title': 'Le blog & ses récits_100%', 'author': 'Thierry Crouzet',
                'cover': {'spine-per-page': 0.05969, 'spine-extra': 0,
                          'bleed-horizontal': 3.175, 'bleed-vertical': 3.175,
                          'safe-margin': 3.175, 'spine-safe-margin': 1.5875}, **overrides}

    def post(self, identifier=1, content='<p>Un texte avec des accents et des apostrophes.</p>'):
        return {
            'id': identifier, 'title': f'Article {identifier}',
            'path_md': f'2026/12/article-{identifier}.md',
            'pub_date': identifier, 'pub_date_str': '2026-12-14T12:00:00+01:00',
            'url': f'/2026/12/14/article-{identifier}/',
            'canonical': f'https://example.test/2026/12/14/article-{identifier}/',
            'content': content,
        }

    def test_pdf_selection_uses_only_profile_tags_and_preserves_stored_urls(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / 'posts.db'
            with sqlite3.connect(database) as conn:
                conn.executescript('''
                    CREATE TABLE posts (id INTEGER, site TEXT, type INTEGER, pub_date INTEGER,
                        title TEXT, path_md TEXT, pub_date_str TEXT, url TEXT, content TEXT);
                    CREATE TABLE tags (tag_id INTEGER, tag_slug TEXT);
                    CREATE TABLE connectors (con_post_id INTEGER, con_tag_id INTEGER);
                    INSERT INTO tags VALUES (1, 'private'), (2, 'invisible'), (3, 'public'), (4, 'digest');
                    INSERT INTO connectors VALUES (3,1), (4,2), (2,3), (2,4);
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
            self.assertEqual([post['id'] for post in posts], [1, 2, 3, 4])
            self.assertEqual(posts[0]['canonical'], 'https://example.test/URL-Existante/')
            posts = pdf_export.load_posts({'site': 'test', 'canonical_domain': 'https://example.test/',
                                           'pdf': {'exclude': ['digest']}}, database)
            self.assertEqual([post['id'] for post in posts], [1, 3, 4])
            posts = pdf_export.load_posts({'site': 'test', 'canonical_domain': 'https://example.test/',
                                           'pdf': {'exclude': []}}, database)
            self.assertEqual([post['id'] for post in posts], [1, 2, 3, 4])
            for profile, expected in (
                ({'include': []}, [1, 2, 3, 4]),
                ({'include': ['digest']}, [2]),
                ({'include': ['digest', 'inconnu']}, [2]),
                ({'include': ['inconnu']}, []),
                ({'include': ['private', 'invisible', 'digest']}, [2, 3, 4]),
                ({'include': ['private']}, [3]),
                ({'include': ['private'], 'exclude': ['private']}, []),
                ({'exclude': ['private', 'invisible']}, [1, 2]),
                ({'include': ['digest'], 'exclude': ['digest']}, []),
            ):
                with self.subTest(profile=profile):
                    posts = pdf_export.load_posts({'site': 'test', 'canonical_domain': 'https://example.test/',
                                                   'pdf': profile}, database)
                    self.assertEqual([post['id'] for post in posts], expected)
            self.assertEqual(database.read_bytes(), before)

    def test_pdf_filters_require_lists_of_tags(self):
        for field in ('include', 'exclude'):
            for invalid in ('digest', {'digest': True}, [None], False, None):
                with self.subTest(field=field, value=invalid), tempfile.TemporaryDirectory() as directory:
                    with self.assertRaisesRegex(ValueError, rf'pdf\.{field}'):
                        pdf_export.load_posts({'site': 'test', 'canonical_domain': 'https://example.test/',
                                               'pdf': {field: invalid}}, Path(directory) / 'absent.db')
        for invalid in ([], 'digest', True):
            with self.subTest(profile=invalid), tempfile.TemporaryDirectory() as directory:
                with self.assertRaisesRegex(ValueError, 'pdf doit être une section YAML'):
                    pdf_export.load_posts({'site': 'test', 'pdf': invalid}, Path(directory) / 'absent.db')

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
        self.assertFalse(settings['justification'])
        self.assertTrue(pdf_export.pdf_settings({'justification': True})['justification'])
        for invalid in ({'page_width': 0}, {'page_height': float('nan')}, {'top-magin': -1},
                        {'inside-margin': 300}, {'bottom-magin': 300},
                        {'limit': 'False'}, {'max-pages': 0}, {'max-pages': 1.5},
                        {'justification': 'True'}, {'justification': 1}):
            with self.subTest(settings=invalid), self.assertRaises(ValueError):
                pdf_export.pdf_settings(invalid)

    def test_paperback_cover_geometry_uses_pdf_pages_and_both_bleeds(self):
        geometry = pdf_export.cover_geometry(100, self.cover_config())
        self.assertAlmostEqual(geometry['spine'], 5.969)
        self.assertAlmostEqual(geometry['width'], 432.319)
        self.assertAlmostEqual(geometry['height'], 303.35)
        self.assertAlmostEqual(geometry['spine_safe_width'], 2.794)
        self.assertAlmostEqual(geometry['front_x'], 222.319)
        self.assertAlmostEqual(geometry['front_width'], 203.65)
        self.assertAlmostEqual(geometry['front_height'], 290.65)
        self.assertTrue(geometry['spine_title'])
        thin = pdf_export.cover_geometry(4, self.cover_config())
        self.assertFalse(thin['spine_title'])

    def test_cover_colors_overlay_and_spine_type_keep_the_physical_spine(self):
        config = self.cover_config()
        config['cover'].update({'color': 'F7F4B1', 'spine-color': '0', 'spine-overlay': 10})
        cover = pdf_export.pdf_settings(config)['cover']
        self.assertEqual(cover['color'], 'F7F4B1')
        self.assertEqual(cover['spine-color'], '000000')
        geometry = pdf_export.cover_geometry(100, config)
        self.assertAlmostEqual(geometry['width'], 432.319)
        self.assertAlmostEqual(geometry['spine'], 5.969)
        self.assertAlmostEqual(geometry['band_left'], 203.175)
        self.assertAlmostEqual(geometry['band_width'], 25.969)
        self.assertAlmostEqual(geometry['band_left'] + geometry['band_width'] / 2,
                               geometry['spine_center'])
        self.assertAlmostEqual(geometry['front_x'], 232.319)
        self.assertAlmostEqual(geometry['front_width'], 193.65)
        self.assertAlmostEqual(geometry['spine_text_width'], 2.2352)
        self.assertAlmostEqual(geometry['spine_text_length'], 232.52)

    def test_cover_geometry_uses_the_same_formula_for_both_bindings(self):
        for binding in ('paperback', 'hardcover'):
            config = self.cover_config(type=binding, page_width=209.55, page_height=279.4)
            config['cover'].update({'spine-per-page': .0635, 'spine-extra': 4.8,
                                    'bleed-horizontal': 20, 'bleed-vertical': 18,
                                    'spine-overlay': 10, 'margin': 10})
            with self.subTest(binding=binding):
                geometry = pdf_export.cover_geometry(550, config)
                self.assertAlmostEqual(geometry['spine'], 39.725)
                self.assertAlmostEqual(geometry['width'], 498.825)
                self.assertAlmostEqual(geometry['height'], 315.4)
                self.assertAlmostEqual(geometry['spine_left'], 229.55)
                self.assertAlmostEqual(geometry['spine_center'], 249.4125)
                self.assertAlmostEqual(geometry['front_x'], 292.45)
                self.assertAlmostEqual(geometry['front_y'], 31.175)
                self.assertAlmostEqual(geometry['front_center'] - (20 + 209.55 + 39.725), 109.775)
                self.assertAlmostEqual(geometry['front_dates_y'],
                                       (geometry['front_title_y'] + geometry['front_author_y']) / 2)
                for axis, delta in (('horizontal', 5), ('vertical', 7)):
                    shifted_config = {**config, 'cover': {**config['cover']}}
                    shifted_config['cover'][f'bleed-{axis}'] += delta
                    shifted = pdf_export.cover_geometry(550, shifted_config)
                    self.assertAlmostEqual(shifted['width'] - geometry['width'], 2 * delta if axis == 'horizontal' else 0)
                    self.assertAlmostEqual(shifted['height'] - geometry['height'], 2 * delta if axis == 'vertical' else 0)
                    self.assertAlmostEqual(shifted['front_center'] - geometry['front_center'], delta if axis == 'horizontal' else 0)
                    self.assertAlmostEqual(shifted['front_title_y'] - geometry['front_title_y'], delta if axis == 'vertical' else 0)

    def test_cover_rejects_bad_colors_and_excessive_overlay(self):
        for key, value in (('color', 'red'), ('color', 0), ('color', 'FFFFFF}'),
                           ('spine-color', '#000000'), ('spine-overlay', -1),
                           ('spine-overlay', float('nan')), ('spine-overlay', True),
                           ('spine-overlay', 204), ('margin', -1), ('margin', True),
                           ('margin', float('nan')), ('margin', 105), ('spine-extra', -1),
                           ('spine-extra', True), ('bleed-horizontal', -1),
                           ('bleed-vertical', float('nan'))):
            config = self.cover_config()
            config['cover'][key] = value
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                pdf_export.pdf_settings(config)

    def test_cover_margin_and_centering_exclude_the_bleed_and_spine_overlay(self):
        config = self.cover_config()
        config['cover']['spine-overlay'] = 10
        before = pdf_export.cover_geometry(100, config)
        config['cover']['margin'] = 10
        geometry = pdf_export.cover_geometry(100, config)
        self.assertAlmostEqual(geometry['front_x'], 242.319)
        self.assertAlmostEqual(geometry['front_y'], 16.35)
        self.assertAlmostEqual(geometry['front_width'], 173.65)
        self.assertAlmostEqual(geometry['front_height'], 270.65)
        self.assertAlmostEqual(geometry['front_center'], geometry['front_x'] + geometry['front_width'] / 2)
        self.assertAlmostEqual(geometry['front_center'] - (3.175 + 210 + 5.969), 110)
        self.assertAlmostEqual(geometry['front_title_y'], before['front_title_y'])
        self.assertGreater(geometry['front_author_y'], before['front_author_y'])
        self.assertAlmostEqual(geometry['front_dates_y'],
                               (geometry['front_title_y'] + geometry['front_author_y']) / 2)
        self.assertEqual(geometry['spine_text_width'], before['spine_text_width'])
        self.assertEqual(geometry['spine_text_length'], before['spine_text_length'])
        config['cover'].update({'bleed-horizontal': 12, 'bleed-vertical': 12})
        shifted = pdf_export.cover_geometry(100, config)
        self.assertAlmostEqual(shifted['front_center'] - 12, geometry['front_center'] - 3.175)

    def test_cover_only_requires_existing_interior_and_index(self):
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / 'absent.pdf'
            with self.assertRaisesRegex(ValueError, 'PDF intérieur'):
                pdf_export.export_covers(destination, self.cover_config())
            destination.write_bytes(b'PDF absent de son index')
            with self.assertRaises(FileNotFoundError):
                pdf_export.export_covers(destination, self.cover_config())
            destination.with_suffix('.csv').write_text('date\n', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'CSV'):
                pdf_export.export_covers(destination, self.cover_config())

    def test_cover_settings_reject_unsupported_binding_and_invalid_dimensions(self):
        for invalid in (self.cover_config(type='spiral'), self.cover_config(cover=[]),
                        self.cover_config(cover={'spine-per-page': 0.05969}),
                        self.cover_config(cover={**self.cover_config()['cover'], 'spine-per-page': 0}),
                        self.cover_config(cover={**self.cover_config()['cover'], 'bleed-vertical': -1}),
                        self.cover_config(cover={**self.cover_config()['cover'], 'safe-margin': 105}),
                        self.cover_config(cover={**self.cover_config()['cover'], 'spine-safe-margin': True})):
            with self.subTest(settings=invalid), self.assertRaises(ValueError):
                pdf_export.pdf_settings(invalid)
        for pages in (0, -1, True, 1.5):
            with self.subTest(pages=pages), self.assertRaises(ValueError):
                pdf_export.cover_geometry(pages, self.cover_config())

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_spine_title_grows_to_fill_the_safe_area(self):
        try:
            import pypdfium2
        except ImportError:
            self.skipTest('pypdfium2 requis pour mesurer les caractères du PDF')
        config = self.cover_config(title='tcrouzet.com')
        geometry = pdf_export.cover_geometry(730, config)
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / 'readable-spine.pdf'
            pdf_export.export_cover(730, destination, config, '1996', '2025')
            with pypdfium2.PdfDocument(destination) as pdf:
                page = pdf[0]
                text = page.get_textpage()
                boxes = []
                for index in range(text.count_chars()):
                    if not text.get_text_range(index, 1).strip():
                        continue
                    box = tuple(value * 25.4 / 72 for value in text.get_charbox(index))
                    if geometry['spine_left'] <= box[0] < geometry['spine_left'] + geometry['spine']:
                        boxes.append(box)
                self.assertTrue(boxes)
                left, bottom = min(box[0] for box in boxes), min(box[1] for box in boxes)
                right, top = max(box[2] for box in boxes), max(box[3] for box in boxes)
                self.assertAlmostEqual((left + right) / 2, geometry['spine_center'], delta=.25)
                self.assertAlmostEqual((bottom + top) / 2, geometry['mid_y'], delta=.25)
                self.assertGreater(max((right - left) / geometry['spine_text_width'],
                                       (top - bottom) / geometry['spine_text_length']), .9)
                self.assertGreaterEqual(left, geometry['spine_center'] - geometry['spine_text_width'] / 2 - .02)
                self.assertLessEqual(right, geometry['spine_center'] + geometry['spine_text_width'] / 2 + .02)
                self.assertGreaterEqual(bottom, geometry['mid_y'] - geometry['spine_text_length'] / 2 - .02)
                self.assertLessEqual(top, geometry['mid_y'] + geometry['spine_text_length'] / 2 + .02)
                text.close()
                page.close()

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_front_cover_text_is_centered_in_the_printed_area(self):
        try:
            import pypdfium2
        except ImportError:
            self.skipTest('pypdfium2 requis pour mesurer les caractères du PDF')
        config = self.cover_config(title='tcrouzet.com', type='hardcover', page_width=209.55, page_height=279.4)
        config['cover'].update({'margin': 10, 'spine-overlay': 10, 'spine-per-page': .0635,
                                'spine-extra': 4.8, 'bleed-horizontal': 20, 'bleed-vertical': 18})
        geometry = pdf_export.cover_geometry(550, config)
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / 'front-alignment.pdf'
            pdf_export.export_cover(550, destination, config, '1996', '2025')
            with pypdfium2.PdfDocument(destination) as pdf:
                self.assertEqual(len(pdf), 1)
                page = pdf[0]
                self.assertAlmostEqual(page.get_width() * 25.4 / 72, 498.825, delta=.01)
                self.assertAlmostEqual(page.get_height() * 25.4 / 72, 315.4, delta=.01)
                text = page.get_textpage()
                centers = {}
                for label in ('tcrouzet.com', '1996–2025', 'Thierry Crouzet'):
                    match = text.search(label).get_next()
                    self.assertIsNotNone(match)
                    start, count = match
                    boxes = [tuple(value * 25.4 / 72 for value in text.get_charbox(index))
                             for index in range(start, start + count)
                             if text.get_text_range(index, 1).strip()]
                    left, bottom = min(box[0] for box in boxes), min(box[1] for box in boxes)
                    right, top = max(box[2] for box in boxes), max(box[3] for box in boxes)
                    self.assertAlmostEqual((left + right) / 2, geometry['front_center'], delta=.5)
                    self.assertGreaterEqual(left, geometry['front_x'] - .02)
                    self.assertLessEqual(right, geometry['front_x'] + geometry['front_width'] + .02)
                    self.assertGreaterEqual(bottom, geometry['front_y'] - .02)
                    self.assertLessEqual(top, geometry['front_y'] + geometry['front_height'] + .02)
                    centers[label] = (bottom + top) / 2
                    if label == 'Thierry Crouzet':
                        self.assertGreater(top - bottom, 8)
                self.assertAlmostEqual(centers['1996–2025'],
                                       (centers['tcrouzet.com'] + centers['Thierry Crouzet']) / 2, delta=.5)
                text.close()
                page.close()

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_cover_is_rendered_separately_with_escaped_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / 'book-cover.pdf'
            pdf_export.export_cover(100, destination, self.cover_config(), '1996', '2025')
            self.assertTrue(destination.read_bytes().startswith(b'%PDF'))
            tex = (pdf_export.ROOT / '_temp/pdf-book-cover/archive.tex').read_text()
            self.assertIn('paperwidth=432.319mm', tex)
            self.assertIn('paperheight=303.35mm', tex)
            self.assertIn(r'Le blog \& ses récits\_100\%', tex)
            self.assertIn('1996', tex)
            self.assertIn('2025', tex)
            self.assertIn(r'\rotatebox[origin=c]{90}', tex)
            pdf_export.export_cover(4, destination, self.cover_config(), '2026', '2026')
            tex = (pdf_export.ROOT / '_temp/pdf-book-cover/archive.tex').read_text()
            self.assertNotIn(r'\rotatebox[origin=c]{90}', tex)

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_hyphenation_switch_for_both_layouts(self):
        try:
            import pypdfium2 as pdfium
        except ImportError:
            self.skipTest('pypdfium2 requis pour inspecter les césures du PDF')

        content = '<p>' + 'Une photographie anticonstitutionnellement incompréhensiblement expérimentation environnemental. ' * 25 + '</p>'
        for layout in ('compact', 'carnet'):
            for justified in (True, False):
                for enabled in (True, False):
                    with self.subTest(layout=layout, justification=justified, hyphenation=enabled), tempfile.TemporaryDirectory() as directory:
                        path = Path(directory) / 'hyphenation.pdf'
                        pdf_export.export_pdf([self.post(content=content)], path,
                                              {'layout': layout, 'justification': justified, 'hyphenation': enabled},
                                              build_dir=Path(directory) / 'tex')
                        hyphens = 0
                        with pdfium.PdfDocument(path) as pdf:
                            for index in range(2, len(pdf)):
                                page = pdf[index]
                                textpage = page.get_textpage()
                                hyphens += sum(pdfium.raw.FPDFText_IsHyphen(textpage, char) == 1
                                               for char in range(textpage.count_chars()))
                                textpage.close()
                                page.close()
                        if enabled:
                            self.assertGreater(hyphens, 0)
                        else:
                            self.assertEqual(hyphens, 0)

    def test_hyphenation_requires_a_boolean_and_defaults_to_false(self):
        self.assertFalse(pdf_export.pdf_settings()['hyphenation'])
        self.assertTrue(pdf_export.pdf_settings({'hyphenation': True})['hyphenation'])
        for value in ('true', 1, None):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'hyphenation'):
                pdf_export.pdf_settings({'hyphenation': value})

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_justification_switch_and_numbered_list_layout(self):
        content = '<p>' + 'Un paragraphe assez long pour être réparti sur plusieurs lignes. ' * 20 + '</p>'
        content += '<ol start="98"><li>Premier élément.</li><li>Deuxième élément.</li><li>Troisième élément.</li></ol>'
        for justification in (True, False):
            with self.subTest(justification=justification), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / 'alignment.pdf'
                build_dir = Path(directory) / 'tex'
                pdf_export.export_pdf([self.post(content=content)], path,
                                      {'justification': justification}, build_dir=build_dir)
                tex = (build_dir / 'archive.tex').read_text()
                self.assertIn(r'\setlist[enumerate]{wide=0pt,leftmargin=1em,labelsep=0.5em}', tex)
                self.assertIn(r'\setcounter{enumi}{97}', tex)
                self.assertIn(r'\hyphenpenalty=10000\exhyphenpenalty=10000', tex)
                self.assertNotIn(r'\usepackage[french]{babel}', tex)
                if justification:
                    self.assertIn(r'\sloppy', tex)
                    self.assertNotIn(r'\raggedright', tex)
                else:
                    self.assertIn(r'\raggedright', tex)
                    self.assertNotIn(r'\sloppy', tex)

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
                 self.post(2, '<p><em>Italique</em> et <a href="https://example.test/adresse-invisible">libellé du lien</a>. H<sub>2</sub>O et 10<sup>3</sup>.</p>')]
        document, articles = pdf_export.prepare_document(posts)
        self.assertEqual(document['blocks'], [])
        self.assertEqual(len(articles), 2)
        self.assertIn(r'\ArchiveArticle{1}', articles[0][0]['c'][1])
        self.assertIn(r'\ArchiveArticle{2}', articles[1][0]['c'][1])
        self.assertNotIn('"t": "Header"', json.dumps(articles))
        self.assertIn('Un', json.dumps(articles))
        self.assertIn('"t": "Emph"', json.dumps(articles))
        self.assertIn('"t": "Underline"', json.dumps(articles))
        self.assertIn('"t": "Superscript"', json.dumps(articles))
        self.assertIn('"t": "Subscript"', json.dumps(articles))
        self.assertNotIn('adresse-invisible', json.dumps(articles))

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_paragraph_starting_with_underlined_link_does_not_overlap_its_qr(self):
        try:
            import pypdfium2
        except ImportError:
            self.skipTest('pypdfium2 requis pour mesurer les caractères du PDF')
        content = ('<p><a href="https://example.test/texte">Un lien placé au début du paragraphe</a>, '
                   + 'puis un texte assez long pour contourner le QR sans le recouvrir. ' * 14
                   + '</p><p>Un second paragraphe pour poursuivre le texte.</p>')
        for justified in (False, True):
            with self.subTest(justification=justified), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / 'qr-link.pdf'
                pdf_export.export_pdf([self.post(content=content)], path, {'justification': justified})
                with pypdfium2.PdfDocument(path) as pdf:
                    page = pdf[2]
                    modules = [obj.get_bounds() for obj in page.get_objects(filter=[pypdfium2.raw.FPDF_PAGEOBJ_PATH])
                               if .2 < obj.get_bounds()[2] - obj.get_bounds()[0] < 3
                               and abs((obj.get_bounds()[2] - obj.get_bounds()[0])
                                       - (obj.get_bounds()[3] - obj.get_bounds()[1])) < .01]
                    self.assertTrue(modules)
                    cx = (min(box[0] for box in modules) + max(box[2] for box in modules)) / 2
                    cy = (min(box[1] for box in modules) + max(box[3] for box in modules)) / 2
                    half = 7.5 * 72 / 25.4
                    text = page.get_textpage()
                    overlaps = []
                    for index in range(text.count_chars()):
                        character = text.get_text_range(index, 1)
                        if not character.strip():
                            continue
                        left, bottom, right, top = text.get_charbox(index)
                        if left < cx + half and right > cx - half and bottom < cy + half and top > cy - half:
                            overlaps.append(character)
                    self.assertFalse(overlaps, f'Texte superposé au QR : {"".join(overlaps)}')
                    text.close()
                    page.close()

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_lists_resume_full_width_below_the_qr(self):
        try:
            import pypdfium2
        except ImportError:
            self.skipTest('pypdfium2 requis pour mesurer les caractères du PDF')
        words = 'Texte suffisamment long pour remplir plusieurs lignes de la liste. ' * 14
        lists = {
            kind: (f'<p>Introduction courte.</p><{kind}><li>{words}</li>'
                   f'<li>DernierElement {words}</li></{kind}><p>ApresListe</p>')
            for kind in ('ol', 'ul')
        }
        lists['nested'] = ('<p>Introduction courte.</p><ol><li>Premier niveau.<ul>'
                           f'<li>{words}</li><li>{words}</li></ul></li>'
                           f'<li>DernierElement {words}</li></ol><p>ApresListe</p>')
        lists['list_first'] = f'<ol><li>{words}</li><li>DernierElement {words}</li></ol><p>ApresListe</p>'
        for kind, content in lists.items():
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / 'qr-list.pdf'
                pdf_export.export_pdf([self.post(content=content)], path,
                                      {'justification': True, 'inside-margin': 20, 'outside-margin': 7})
                with pypdfium2.PdfDocument(path) as pdf:
                    page = pdf[2]
                    text = page.get_textpage()
                    start = text.search('DernierElement').get_next()
                    end = text.search('ApresListe').get_next()
                    self.assertIsNotNone(start)
                    self.assertIsNotNone(end)
                    right = max(text.get_charbox(index)[2] * 25.4 / 72
                                for index in range(start[0], end[0])
                                if text.get_text_range(index, 1).strip())
                    column_right = 20 + (209.55 - 20 - 7 - 4) / 2
                    self.assertGreater(right, column_right - 2)
                    self.assertLessEqual(right, column_right + .1)
                    text.close()
                    page.close()

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_long_articles_continue_across_pages_without_truncation(self):
        posts = [self.post(1), self.post(2, '<p>' + 'Long texte à conserver intégralement. ' * 3500 + '</p><pre>code\u202f→\nligne 2</pre><p><em>italique</em>, <strong><em>gras italique</em></strong>, <a href="https://example.test/adresse-invisible">lien</a> et <a href="https://example.test/unicode"><em>œuvre… 35 €</em></a>. H<sub>2</sub>O et 10<sup>3</sup>.</p>')]
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / 'archive.pdf'
            settings = {'page_width': 203.2, 'page_height': 254, 'inside-margin': 22.3,
                        'max-pages': 1, 'limit': False}
            pages, pagination = pdf_export.export_pdf(posts, destination, settings)
            self.assertGreater(pages, 2)
            self.assertEqual(pagination[1]['start'], 3)
            self.assertEqual(pagination[1]['end'], 3)
            self.assertEqual(pagination[2]['end'], pages - 2)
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
            self.assertIn(r'H\textsubscript{2}O', tex)
            self.assertIn(r'10\textsuperscript{3}', tex)
            self.assertIn('Achevé d’imprimer', tex)
            self.assertIn('millions de signes.', tex)
            self.assertNotIn('espaces compris', tex)
            self.assertRegex(tex, r'Le \d{2}/\d{2}/\d{4}\.\\par')
            self.assertNotRegex(tex, r'Le \d{2}/\d{2}/\d{4} à ')
            self.assertIn(r'\AtTextLowerLeft', tex)
            self.assertNotIn(r'\AtTextCenter', tex)
            self.assertIn(r'\ClearShipoutPictureFG', tex)
            self.assertIn(r'\put(.5\paperwidth', tex)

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
        posts = [self.post(identifier, '<p>' + 'Ligne témoin.<br>' * 198 + '</p>') for identifier in (1, 2)]
        posts[0]['pub_date_str'] = '2019-12-10'
        posts[1]['pub_date_str'] = '2020-01-01'
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / 'collection.pdf'
            config = self.cover_config(limit=True, **{'max-pages': 4})
            outputs = pdf_export.export_volumes(posts, destination, config)
            self.assertEqual([path.name for path in outputs], ['collection-volume-1.pdf', 'collection-volume-2.pdf'])
            identifiers = []
            for path, year in zip(outputs, ('2019', '2020')):
                self.assertTrue(path.is_file())
                cover = path.with_name(f'{path.stem}-cover.pdf')
                self.assertTrue(cover.read_bytes().startswith(b'%PDF'))
                tex = (pdf_export.ROOT / '_temp' / f'pdf-{cover.stem}' / 'archive.tex').read_text()
                self.assertIn('paperwidth=426.58876mm', tex)
                self.assertIn('paperheight=303.35mm', tex)
                self.assertIn(f'{year}\\textendash{{}}{year}', tex)
                self.assertNotIn(r'\rotatebox[origin=c]{90}', tex)
                with path.with_suffix('.csv').open(encoding='utf-8', newline='') as file:
                    rows = list(csv.DictReader(file))
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]['start_page'], '3')
                self.assertEqual(rows[0]['end_page'], '3')
                identifiers.extend(int(row['id']) for row in rows)
            self.assertEqual(identifiers, [1, 2])
            cache = (pdf_export.ROOT / '_temp/pdf-collection/archive.aux').read_text()
            for post in posts:
                self.assertIn(post['canonical'], cache)
            log = (pdf_export.ROOT / '_temp/pdf-collection/archive.log').read_text()
            self.assertIn('as previously calculated', log)
            tex = (pdf_export.ROOT / '_temp/pdf-collection/archive.tex').read_text()
            self.assertNotIn('Volume', tex)
            snapshots = {path: (path.read_bytes(), path.stat().st_mtime_ns)
                         for output in outputs for path in (output, output.with_suffix('.csv'))}
            config['type'] = 'hardcover'
            config['cover'].update({'color': 'F7F4B1', 'spine-color': '0', 'spine-overlay': 10,
                                    'spine-extra': 4.8, 'bleed-horizontal': 20, 'bleed-vertical': 18})
            pdf_export.export_covers(destination, config)
            for path, snapshot in snapshots.items():
                self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), snapshot)
            for path in outputs:
                tex = (pdf_export.ROOT / '_temp' / f'pdf-{path.stem}-cover' / 'archive.tex').read_text()
                self.assertIn(r'\definecolor{covercolor}{HTML}{F7F4B1}', tex)
                self.assertIn(r'\definecolor{spinecolor}{HTML}{000000}', tex)
                self.assertIn('paperwidth=465.03876mm', tex)
                self.assertIn('paperheight=333mm', tex)
                self.assertIn(r'\rule{25.03876mm}{\paperheight}', tex)
            outputs = pdf_export.export_volumes(posts, destination, {'limit': False, 'max-pages': 1})
            self.assertEqual(outputs, [destination])
            self.assertFalse(destination.with_name('collection-cover.pdf').exists())
            snapshot = (destination.read_bytes(), destination.stat().st_mtime_ns)
            pdf_export.export_covers(destination, {**config, 'limit': False})
            self.assertTrue(destination.with_name('collection-cover.pdf').is_file())
            self.assertEqual((destination.read_bytes(), destination.stat().st_mtime_ns), snapshot)

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_even_colophon_page_counts_towards_the_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / 'even-limit.pdf'
            destination.write_bytes(b'PDF precedent')
            with self.assertRaisesRegex(ValueError, 'premier article'):
                pdf_export.export_pdf([self.post()], destination, {'limit': True, 'max-pages': 3})
            self.assertEqual(destination.read_bytes(), b'PDF precedent')

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_folios_stay_inside_text_bounds_with_mirrored_margins(self):
        try:
            import pypdfium2
        except ImportError:
            self.skipTest('pypdfium2 requis pour mesurer les caractères du PDF')
        content = '<p>' + 'Texte témoin assez long pour remplir les deux colonnes et plusieurs pages. ' * 2000 + '</p>'
        for bottom in (6.35, 7):
            config = {'page_width': 209.55, 'page_height': 279.4, 'inside-margin': 20,
                      'outside-margin': 7, 'top-magin': 7, 'bottom-magin': bottom}
            with self.subTest(bottom_margin=bottom), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / 'folios.pdf'
                pdf_export.export_pdf([self.post(content=content)], path, config)
                with pypdfium2.PdfDocument(path) as pdf:
                    self.assertGreater(len(pdf), 5)
                    for number in (3, 4):
                        left_margin = config['inside-margin'] if number % 2 else config['outside-margin']
                        gutter = left_margin + (config['page_width'] - config['inside-margin'] - config['outside-margin']) / 2
                        page = pdf[number - 1]
                        text = page.get_textpage()
                        folio = []
                        for index in range(text.count_chars()):
                            character = text.get_text_range(index, 1)
                            if not character.strip():
                                continue
                            left, low, right, high = (value * 25.4 / 72 for value in text.get_charbox(index))
                            if high < bottom + 4 and abs((left + right) / 2 - gutter) < 2:
                                folio.append(character)
                                self.assertGreaterEqual(low, bottom)
                                self.assertGreaterEqual(left, gutter - 2)
                                self.assertLessEqual(right, gutter + 2)
                        self.assertEqual(''.join(folio), str(number))
                        text.close()
                        page.close()

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_colophon_does_not_add_blank_pages_when_an_odd_page_is_full(self):
        for lines in (198, 199, 200):
            with self.subTest(lines=lines), tempfile.TemporaryDirectory() as directory:
                post = self.post(content='<p>' + 'Ligne témoin.<br>' * lines + '</p>')
                pages, _ = pdf_export.export_pdf([post], Path(directory) / 'full-page.pdf')
                self.assertEqual(pages, 4)


if __name__ == '__main__':
    unittest.main()
