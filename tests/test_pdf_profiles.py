import csv
import ctypes
from contextlib import closing
from datetime import datetime
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
import yaml
from tools import tools as helpers

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
try:
    import export_pdf as pdf_export
finally:
    sys.path.pop(0)


class PdfProfilesTests(unittest.TestCase):
    def visible_image_bounds(self, image):
        import pypdfium2 as pdfium

        left, bottom, right, top = image.get_bounds()
        clip = pdfium.raw.FPDFPageObj_GetClipPath(image)
        for path in range(pdfium.raw.FPDFClipPath_CountPaths(clip)):
            points = []
            for index in range(pdfium.raw.FPDFClipPath_CountPathSegments(clip, path)):
                segment = pdfium.raw.FPDFClipPath_GetPathSegment(clip, path, index)
                x, y = ctypes.c_float(), ctypes.c_float()
                if pdfium.raw.FPDFPathSegment_GetPoint(segment, ctypes.byref(x), ctypes.byref(y)):
                    points.append((x.value, y.value))
            if points:
                left, bottom = max(left, min(x for x, _ in points)), max(bottom, min(y for _, y in points))
                right, top = min(right, max(x for x, _ in points)), min(top, max(y for _, y in points))
        if image.container:
            self.assertEqual(image.level, 1)
            parent = pdfium.PdfObject(image.container, page=image.page, pdf=image.pdf)
            return parent.get_matrix().on_rect(left, bottom, right, top)
        return left, bottom, right, top

    def horizontal_rules(self, page):
        import pypdfium2 as pdfium

        rules = []
        for obj in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_PATH]):
            matrix = obj.get_matrix()
            points = []
            for segment in range(pdfium.raw.FPDFPath_CountSegments(obj)):
                point = pdfium.raw.FPDFPath_GetPathSegment(obj, segment)
                x, y = ctypes.c_float(), ctypes.c_float()
                pdfium.raw.FPDFPathSegment_GetPoint(point, ctypes.byref(x), ctypes.byref(y))
                points.append((matrix.a * x.value + matrix.c * y.value + matrix.e,
                               matrix.b * x.value + matrix.d * y.value + matrix.f))
            if points:
                bounds = (min(p[0] for p in points), min(p[1] for p in points),
                          max(p[0] for p in points), max(p[1] for p in points))
                if bounds[2] - bounds[0] > 1 and bounds[3] - bounds[1] < 1:
                    rules.append(bounds)
        return rules

    def render_standalone_montages(self, posts, root):
        document, articles = pdf_export.prepare_document(posts, 'carnet', root / 'images')
        for article in articles:
            for block in article:
                if block['t'] == 'RawBlock' and block['c'][1].startswith('\\ArchivePhotoLayout{'):
                    document['blocks'].append(pdf_export.pdf_carnet.raw(r'\ArchiveCloseColumns\clearpage'))
                    montage = block['c'][1].split('\n}{\n', 1)[0] + '\n}'
                    block = pdf_export.pdf_carnet.raw(montage.replace('\\ArchivePhotoLayout{', '\\ArchivePhotoSheet{', 1))
                document['blocks'].append(block)
        return self.render_carnet_document(document, root)

    def render_carnet_document(self, document, root):
        document['meta'].update(pdf_export.book_metadata({}))
        variables = ['-V', f'carnet_lua={Path(pdf_export.pdf_carnet.__file__).with_suffix(".lua")}']
        for key, value in pdf_export.pdf_settings({'layout': 'carnet'}).items():
            if key not in ('layout', 'cover', 'limit', 'max-pages', 'justification', 'hyphenation'):
                variables.extend(['-V', f'{key}={value}'])
        pdf_export.render_document(document, Path(pdf_export.pdf_carnet.__file__).with_suffix('.tex'), variables, root / 'tex')
        return root / 'tex/archive.pdf'

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_diagonal_middle_pair_on_a_full_eight_photo_page(self):
        import pypdfium2 as pdfium

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            photo = root / 'square.png'
            Image.new('RGB', (160, 160), 'blue').save(photo)
            records = [({'c': [[f'1-{8-n}', [], []], [{'t': 'Str', 'c': f'Photo {n}'}], [str(photo), '']]}, f'{n+1} janvier 2017')
                       for n in (4, 7, 0, 5, 1, 6, 3, 2)]
            doc, _ = pdf_export.prepare_document([], 'carnet', root / 'images')
            sheet = pdf_export.pdf_carnet.PhotoSheet(records).diagonal_page()
            doc['blocks'].append(pdf_export.pdf_carnet.raw(sheet['c'][1].replace(r'\ArchivePhotoSheet', r'\ArchiveShipSheet', 1)))
            with pdfium.PdfDocument(self.render_carnet_document(doc, root)) as pdf:
                for page in pdf:
                    boxes = [self.visible_image_bounds(im) for im in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])]
                    if not boxes:
                        continue
                    self.assertEqual(len(boxes), 8)
                    for x, _, X, _ in boxes[:3] + boxes[5:]:
                        self.assertAlmostEqual((X-x)*25.4/72, (209.55-22-16-2*6)/3, delta=.2)
                    left, right = boxes[3:5]
                    self.assertGreater(left[2] - left[0], (209.55 - 22 - 16) * 72 / 25.4 / 2)
                    self.assertLess(left[0], right[0])
                    self.assertLess(right[0], left[2])
                    self.assertLess(right[1], left[1])
                    self.assertLess(left[1], right[3])
                    tp = page.get_textpage()
                    positions = [tp.search(f'Photo {n}').get_next()[0] for n in range(8)]
                    self.assertEqual(positions, sorted(positions))
                    for n in range(8):
                        pos, size = tp.search(f'Photo {n}').get_next()
                        for i in range(pos, pos + size):
                            x, y, X, Y = tp.get_charbox(i)
                            self.assertFalse(any(x < b[2] and X > b[0] and y < b[3] and Y > b[1] for b in boxes))
                    break
                else:
                    self.fail('Planche absente')

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_dedicated_photo_sheets_fill_printable_height(self):
        import pypdfium2 as pdfium

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            photo = root / 'photo.png'
            Image.new('RGB', (480, 360), 'blue').save(photo)
            doc, _ = pdf_export.prepare_document([], 'carnet', root / 'images')
            for count in (7, 8):
                records = [({'c': [[f'{count}-{n}', [], []], [], [str(photo), '']]}, f'Photo {n}') for n in range(count)]
                sheet = pdf_export.pdf_carnet.PhotoSheet(records)
                doc['blocks'].append(pdf_export.pdf_carnet.raw(sheet['c'][1].replace(r'\ArchivePhotoSheet', r'\ArchiveShipSheet', 1)))
            with pdfium.PdfDocument(self.render_carnet_document(doc, root)) as pdf:
                counts = []
                for page in pdf:
                    boxes = [self.visible_image_bounds(obj) for obj in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])]
                    if boxes:
                        counts.append(len(boxes))
                        usable = ((page.get_height() - (22 + 26) * 72 / 25.4) // 13.5) * 13.5
                        tp = page.get_textpage()
                        last = min(tp.get_charbox(hit[0])[1] for n in range(len(boxes))
                                   for hit in [tp.search(f'Photo {n}').get_next()])
                        self.assertGreater(max(b[3] for b in boxes) - last, usable - 20)
                self.assertEqual(counts, [7, 8])

    def test_carnet_selection_uses_archive_year_for_sorting_and_from_date(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / 'posts.db'
            with closing(sqlite3.connect(database)) as db:
                db.executescript('''
                    CREATE TABLE posts (id INTEGER, site TEXT, type INTEGER, pub_date INTEGER,
                        title TEXT, path_md TEXT, pub_date_str TEXT, url TEXT, content TEXT);
                    CREATE TABLE tags (tag_id INTEGER, tag_slug TEXT);
                    CREATE TABLE connectors (con_post_id INTEGER, con_tag_id INTEGER);
                    INSERT INTO tags VALUES (1, 'carnets');
                ''')
                for identifier, title, date in ((1, 'Janvier 1999', '1999-01-31'),
                                                (2, 'Décembre 1998', '2026-12-01'),
                                                (3, 'Février 1996', '2026-11-01'),
                                                (4, 'Janvier 1996', '2026-10-01'),
                                                (5, 'Mardi 28 mai, Agrigente, Sicile', '1996-05-28')):
                    db.execute('INSERT INTO posts VALUES (?,?,?,?,?,?,?,?,?)', (
                        identifier, 'test', 0, int(datetime.fromisoformat(date + 'T12:00:00+00:00').timestamp()),
                        title, f'{identifier}.md', date, f'/{identifier}/', '<p>Texte</p>'))
                    db.execute('INSERT INTO connectors VALUES (?,1)', (identifier,))
                db.commit()
            before = database.read_bytes()
            config = {'site': 'test', 'canonical_domain': 'https://example.test/',
                      'pdf_color': {'layout': 'carnet', 'include': ['carnets']}}
            posts = pdf_export.load_posts(config, database, 'pdf_color')
            self.assertEqual([post['id'] for post in posts], [4, 3, 5, 2, 1])
            self.assertEqual([pdf_export.archive_year(post, 'carnet') for post in posts],
                             ['1996', '1996', '1996', '1998', '1999'])
            self.assertEqual(pdf_export.end_of_year_count(posts, 4, 'carnet'), 4)
            for year, expected in ((1998, [2, 1]), (1999, [1]), (2000, []), (None, [4, 3, 5, 2, 1])):
                with self.subTest(layout='carnet', from_date=year):
                    config['pdf_color']['from_date'] = year
                    posts = pdf_export.load_posts(config, database, 'pdf_color')
                    self.assertEqual([post['id'] for post in posts], expected)
            config['pdf_color']['layout'] = 'compact'
            posts = pdf_export.load_posts(config, database, 'pdf_color')
            self.assertEqual([post['id'] for post in posts], [5, 1, 4, 3, 2])
            config['pdf_color']['from_date'] = 1999
            posts = pdf_export.load_posts(config, database, 'pdf_color')
            self.assertEqual([post['id'] for post in posts], [1, 4, 3, 2])
            self.assertEqual(database.read_bytes(), before)

    def test_from_date_requires_a_valid_year(self):
        for value in (True, False, 0, 10000, 2015.5, '2015', [], {}):
            with self.subTest(value=value), tempfile.TemporaryDirectory() as directory:
                with self.assertRaisesRegex(ValueError, 'from_date'):
                    pdf_export.load_posts({'site': 'test', 'pdf': {'from_date': value}},
                                          Path(directory) / 'absent.db')

    def test_layout_defaults_to_compact_and_unknown_layouts_are_rejected(self):
        self.assertEqual(pdf_export.pdf_settings()['layout'], 'compact')
        self.assertEqual(pdf_export.pdf_settings({'layout': 'carnet'})['layout'], 'carnet')
        for layout in ('other', None, False):
            with self.subTest(layout=layout), self.assertRaisesRegex(ValueError, 'layout'):
                pdf_export.pdf_settings({'layout': layout})

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_carnet_preserves_text_and_local_photos_without_changing_originals(self):
        try:
            import pypdfium2 as pdfium
        except ImportError:
            self.skipTest('pypdfium2 requis pour inspecter les images du PDF')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            images = root / '_i'
            images.mkdir()
            for name, color in (('ciel un.webp', 'blue'), ('maison.webp', 'orange'), ('matin.webp', 'red')):
                Image.new('RGB', (480, 320), color).save(images / name)
            before = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in images.iterdir()}
            post = {
                'id': 1, 'title': 'Novembre & carnets', 'pub_date': 1,
                'pub_date_str': '2026-11-20T12:00:00+01:00', 'path_md': '2026/11/carnet.md',
                'source_path': str(root / 'carnet.md'), 'canonical': 'https://example.test/carnet/',
                'content': '<h2>Vendredi 20, Balaruc</h2>'
                           '<p><em>Italique</em> <strong>Gras</strong> <strong><em>GrasItalique</em></strong></p>'
                           '<p>' + 'Un texte à lire en deux colonnes. ' * 35
                           + '</p><p>Avant <img src="_i/ciel%20un.webp" alt="Matin 70%"> après.</p>'
                           + '<p><img src="_i/maison.webp" alt="Maison"></p>'
                           + '<p><img src="_i/matin.webp" alt="Ciel"></p>'
                           + '<h2>Samedi 21</h2><p>Une journée de texte.</p>'
                           + '<h2>Dimanche 22</h2><p>Une autre journée de texte.</p>'
                           + '<h2>Lundi 23, Balaruc</h2><p><img src="_i/ciel%20un.webp" alt=""></p>',
            }
            destination = root / 'carnet.pdf'
            page_height = 279.4 + 13.5 * 25.4 / 72
            with patch.object(pdf_export, 'tools', helpers):
                pages, pagination = pdf_export.export_pdf([post], destination,
                    {'layout': 'carnet', 'page_height': page_height,
                     'title': 'Carnets', 'author': 'Thierry Crouzet', 'justification': True},
                    build_dir=root / 'tex')
            self.assertEqual(pages % 2, 0)
            self.assertEqual(pagination[1]['start'], 5)
            with pdfium.PdfDocument(destination) as pdf:
                text = ''.join(pdf[index].get_textpage().get_text_range() for index in range(len(pdf)))
                self.assertIn(post['title'], text)
                self.assertNotIn('NOVEMBRE & CARNETS', text)
                for label in ('Vendredi 20, Balaruc', 'Avant', 'après.', 'Maison', 'Ciel'):
                    self.assertIn(label, text)
                self.assertIn('20 novembre 2026', text)
                self.assertIn('23 novembre 2026', text)
                self.assertNotIn('Lundi 23, Balaruc', text)
                fonts = [obj.get_font() for index in range(len(pdf))
                         for obj in pdf[index].get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_TEXT])]
                self.assertIn('Lora', {font.get_family_name() for font in fonts})
                self.assertEqual(len({font.get_base_name() for font in fonts if font.get_family_name() == 'Lora'}), 4)
                self.assertTrue(all(font.is_embedded for font in fonts))
                pictures = [(index, self.visible_image_bounds(obj)) for index in range(len(pdf))
                            for obj in pdf[index].get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])]
                self.assertEqual(len(pictures), 4)
                for page_index, bounds in pictures:
                    left, low, right, high = (value * 25.4 / 72 for value in bounds)
                    margin = 22 if (page_index + 1) % 2 else 16
                    self.assertGreaterEqual(left, margin - .2)
                    self.assertLessEqual(right, margin + 209.55 - 22 - 16 + .2)
                    self.assertGreaterEqual(low, 16)
                    self.assertLessEqual(high, page_height - 22 + .2)
                widths = [(bounds[2] - bounds[0]) * 25.4 / 72 for _, bounds in pictures]
                self.assertLessEqual(max(widths), (209.55 - 22 - 16 - 6) / 2 + .2)
                self.assertAlmostEqual(widths[0], .7 * (209.55 - 22 - 16 - 6) / 2, delta=.2)
                pair = pictures[1:3]
                self.assertEqual(len(pair), 2)
                self.assertEqual(pair[0][0], pair[1][0])
                if abs(pair[0][1][0] - pair[1][1][0]) < 1:
                    self.assertGreater(pair[0][1][1], pair[1][1][3])
                else:
                    self.assertLess(pair[0][1][0], pair[1][1][0])
                index, bounds = pictures[0]
                center = (bounds[0] + bounds[2]) / 2 * 25.4 / 72
                left = 22 if (index + 1) % 2 else 16
                column = 1 if bounds[0] * 25.4 / 72 > 100 else 0
                self.assertAlmostEqual(center, left + column * ((209.55 - 22 - 16 + 6) / 2) + (209.55 - 22 - 16 - 6) / 4, delta=.2)
                page = pdf[index]
                textpage = page.get_textpage()
                caption = textpage.search('20 novembre 2026 — Matin').get_next()
                self.assertIsNotNone(caption)
                boxes = [textpage.get_charbox(char) for char in range(caption[0], sum(caption))]
                caption_center = (min(box[0] for box in boxes) + max(box[2] for box in boxes)) / 2 * 25.4 / 72
                self.assertAlmostEqual(caption_center, center, delta=.5)
                textpage.close()
                page.close()
                opening = pdf[pagination[1]['start'] - 1]
                opening_text = opening.get_textpage()
                intro = opening_text.search('Un texte à lire').get_next()
                self.assertIsNotNone(intro)
                intro_box = opening_text.get_charbox(intro[0])
                for page_index, image_bounds in pictures:
                    self.assertGreaterEqual(page_index, pagination[1]['start'] - 1)
                    if page_index == pagination[1]['start'] - 1:
                        if image_bounds[0] * 25.4 / 72 < 100:
                            self.assertLess(image_bounds[3], intro_box[1])
                        else:
                            self.assertLess(intro_box[0] * 25.4 / 72, 100)
                opening_text.close()
                opening.close()
                dates = {}
                for index in range(2, len(pdf)):
                    page = pdf[index]
                    textpage = page.get_textpage()
                    for label in ('Samedi 21', 'Dimanche 22'):
                        if position := textpage.search(label).get_next():
                            dates[label] = (index, textpage.get_charbox(position[0])[0])
                    textpage.close()
                    page.close()
                self.assertEqual(set(dates), {'Samedi 21', 'Dimanche 22'})
            self.assertEqual({path: (path.read_bytes(), path.stat().st_mtime_ns) for path in images.iterdir()}, before)
            tex = (root / 'tex/archive.tex').read_text()
            self.assertNotIn('qrcode', tex)
            self.assertIn(r'{0.700\linewidth}', tex)
            self.assertNotIn('BarlowCondensed-Regular.ttf}', tex.split(r'\setmainfont', 1)[1].splitlines()[0])

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_year_opens_recto_without_a_rule_and_keeps_the_photo_after_its_date(self):
        import pypdfium2 as pdfium

        for size in ((480, 320), (320, 480)):
            with self.subTest(size=size), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                Image.new('RGB', size, 'green').save(root / 'photo.webp')
                posts = []
                for identifier, year in ((1, 1999), (2, 2000)):
                    posts.append({'id': identifier, 'title': f'Janvier {year}',
                                  'pub_date_str': f'{year}-02-01', 'path_md': f'{year}.md',
                                  'source_path': str(root / f'{year}.md'),
                                  'canonical': f'https://example.test/{year}/',
                                  'content': '<h2>Samedi 5</h2><p>' + 'Le récit continue dans les colonnes. ' * 18
                                             + f'</p><p><img src="photo.webp" alt="Ouverture {year}"></p>'})
                _, pagination = pdf_export.export_pdf(posts, root / 'years.pdf', {'layout': 'carnet'}, build_dir=root / 'tex')
                self.assertEqual(pagination[1]['start'], 5)
                with pdfium.PdfDocument(root / 'years.pdf') as pdf:
                    self.assertEqual(sum(1 for index in range(len(pdf))
                                         for _ in pdf[index].get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])), 2)
                    for post in posts:
                        index = pagination[post['id']]['start'] - 1
                        self.assertEqual((index + 1) % 2, 1)
                        year_page = pdf[index - 2]
                        year_textpage = year_page.get_textpage()
                        year = post['title'].split()[-1]
                        heading = year_textpage.search(year).get_next()
                        self.assertIsNotNone(heading)
                        boxes = [year_textpage.get_charbox(char) for char in range(heading[0], sum(heading))]
                        center = (min(box[0] for box in boxes) + max(box[2] for box in boxes)) / 2 * 25.4 / 72
                        self.assertAlmostEqual(center, 22 + (209.55 - 22 - 16) / 2, delta=.5)
                        self.assertLessEqual(max(box[3] for box in boxes) * 25.4 / 72, 279.4 - 22 + .2)
                        self.assertNotIn('Janvier', year_textpage.get_text_range())
                        self.assertNotIn('Samedi', year_textpage.get_text_range())
                        self.assertEqual(list(year_page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])), [])
                        self.assertEqual(self.horizontal_rules(year_page), [])
                        year_textpage.close()
                        year_page.close()
                        blank = pdf[index - 1]
                        blank_text = blank.get_textpage()
                        self.assertEqual(blank_text.get_text_range().strip(), '')
                        blank_text.close()
                        blank.close()
                        page = pdf[index]
                        textpage = page.get_textpage()
                        date = textpage.search('Samedi 5').get_next()
                        self.assertIsNotNone(date)
                        date_top = max(textpage.get_charbox(char)[3] for char in range(date[0], sum(date)))
                        pictures = list(page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE]))
                        self.assertEqual(len(pictures), 1)
                        bounds = pictures[0].get_bounds()
                        if bounds[0] * 25.4 / 72 < 100:
                            self.assertLess(bounds[3], date_top)
                        else:
                            self.assertLess(textpage.get_charbox(date[0])[0] * 25.4 / 72, 100)
                        self.assertLessEqual((bounds[2] - bounds[0]) * 25.4 / 72, (209.55 - 22 - 16 - 6) / 2 + .2)
                        rules = [obj.get_bounds() for obj in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_PATH])
                                 if (obj.get_bounds()[2] - obj.get_bounds()[0]) * 25.4 / 72 > 170
                                 and (obj.get_bounds()[3] - obj.get_bounds()[1]) * 25.4 / 72 < 1]
                        self.assertEqual(len(rules), 0)
                        month = textpage.search(post['title'].rsplit(' ', 1)[0], match_case=True).get_next()
                        self.assertIsNotNone(month)
                        self.assertNotIn(post['title'], textpage.get_text_range())
                        month_top = max(textpage.get_charbox(char)[3] for char in range(month[0], sum(month)))
                        self.assertGreaterEqual(page.get_height() - 22 * 72 / 25.4 - month_top, -.2)
                        self.assertLess(page.get_height() - 22 * 72 / 25.4 - month_top, 13.5)
                        search = textpage.search('Le récit continue')
                        positions = []
                        while found := search.get_next():
                            positions.append(textpage.get_charbox(found[0]))
                        self.assertGreater(len(positions), 1)
                        self.assertGreater(max([bounds[2], *(box[0] for box in positions)])
                                           - min([bounds[0], *(box[0] for box in positions)]), 200)
                        self.assertTrue(all(box[3] < month_top for box in positions))
                        self.assertIn(f'5 janvier {year} — Ouverture {year}', textpage.get_text_range())
                        textpage.close()
                        page.close()

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_carnet_year_pages_and_month_page_breaks_keep_days_continuous(self):
        import pypdfium2 as pdfium

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            Image.new('RGB', (480, 320), 'green').save(root / 'photo.webp')
            posts = []
            for identifier, title, date in ((1, 'Décembre 2025', '2026-01-01'),
                                            (2, 'Janvier 2026', '2026-02-01'),
                                            (3, 'Février 2026', '2026-03-01')):
                posts.append({'id': identifier, 'title': title, 'pub_date': identifier,
                              'pub_date_str': date, 'path_md': f'{identifier}.md',
                              'source_path': str(root / f'{identifier}.md'),
                              'canonical': f'https://example.test/{identifier}/',
                              'content': f'<h2>Première journée {identifier}</h2><p>Texte bref.</p>'
                                         f'<h2>Deuxième journée {identifier}</h2><p>Texte suivant.</p>'
                                         f'<p><img src="photo.webp" alt="Photo {identifier}"></p>'})
            with patch.object(pdf_export, 'tools', helpers):
                pages, pagination = pdf_export.export_pdf(posts, root / 'months.pdf',
                    {'layout': 'carnet', 'title': 'Carnets'}, build_dir=root / 'tex')
            with pdfium.PdfDocument(root / 'months.pdf') as pdf:
                texts = [pdf[index].get_textpage().get_text_range().strip() for index in range(len(pdf))]
                for post in posts[:2]:
                    start = pagination[post['id']]['start']
                    self.assertEqual(start % 2, 1)
                    self.assertEqual(texts[start - 3].split(), [post['title'].split()[-1]])
                    self.assertEqual(texts[start - 2], '')
                self.assertEqual(pagination[3]['start'], pagination[2]['end'] + 1)
                for post in posts:
                    start, end = (pagination[post['id']][key] for key in ('start', 'end'))
                    self.assertIn(post['title'].rsplit(' ', 1)[0], texts[start - 1])
                    self.assertNotIn(post['title'], texts[start - 1])
                    page = pdf[start - 1]
                    textpage = page.get_textpage()
                    positions = [textpage.search(f'{label} {post["id"]}').get_next() for label in ('Première journée', 'Deuxième journée')]
                    self.assertTrue(all(positions))
                    boxes = [textpage.get_charbox(position[0]) for position in positions]
                    if abs(boxes[0][0] - boxes[1][0]) < 1:
                        self.assertGreater(boxes[0][1], boxes[1][1])
                    else:
                        self.assertLess(boxes[0][0], boxes[1][0])
                    image_pages = [index + 1 for index, text in enumerate(texts) if f'Photo {post["id"]}' in text]
                    self.assertEqual(len(image_pages), 1)
                    self.assertGreaterEqual(image_pages[0], start)
                    self.assertLessEqual(image_pages[0], end)
                    textpage.close()
                    page.close()
                pictures = [self.visible_image_bounds(image) for index in range(len(pdf))
                            for image in pdf[index].get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])]
                self.assertEqual(len(pictures), 3)
                for left, low, right, high in pictures:
                    self.assertLessEqual((right - left) * 25.4 / 72, (209.55 - 22 - 16 - 6) / 2 + .2)
            self.assertEqual(pages % 2, 0)

    def test_pagination_includes_delayed_photos_without_losing_later_end_marks(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'archive.archive'
            path.write_text('1,start,5\n1,end,8\n1,end,6\npages,10\n')
            self.assertEqual(pdf_export.read_pagination(path), (10, {1: {'start': 5, 'end': 8}}))

    def test_carnet_year_is_the_month_year_not_its_later_publication(self):
        post = {'title': 'Décembre 2025', 'pub_date_str': '2026-01-01'}
        self.assertEqual(pdf_export.archive_year(post, 'carnet'), '2025')
        self.assertEqual(pdf_export.archive_year(post, 'compact'), '2026')
        self.assertEqual(pdf_export.end_of_year_count([post,
            {'title': 'Janvier 2026', 'pub_date_str': '2026-02-01'}], 1, 'carnet'), 1)

    def test_carnet_month_headings_omit_the_year_without_changing_the_source_title(self):
        for title, displayed in (('Janvier 2019', 'Janvier'), ('FÉVRIER 2020', 'FÉVRIER'),
                                 ('Novembre & carnets', 'Novembre & carnets'), ('Voyage en 2025', 'Voyage en 2025')):
            with self.subTest(title=title):
                post = {'id': 1, 'title': title, 'pub_date_str': '2026-01-01'}
                before = post.copy()
                blocks = pdf_export.pdf_carnet.article_blocks([], post, new_year=True)
                latex = '\n'.join(block['c'][1] for block in blocks)
                self.assertIn(f'\\ArchiveArticle{{1}}{{{pdf_export.latex_text(displayed)}}}', latex)
                self.assertIn(f'\\ArchiveYear{{{pdf_export.archive_year(post, "carnet")}}}', latex)
                self.assertEqual(post, before)

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_photo_only_dates_are_omitted_when_images_leave_whitespace(self):
        import pypdfium2 as pdfium

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            Image.new('RGB', (480, 320), 'green').save(root / 'photo.webp')
            photo_days = (('Dimanche 6', ' '), ('Lundi 7', '<br>'), ('Mardi 8', '&nbsp;'))
            content = '<h2>Samedi 5</h2><p>Le récit commence ici.</p>'
            for heading, separator in photo_days:
                content += (f'<h2>{heading}</h2><p><img src="photo.webp" alt="Matin">'
                            f'{separator}<img src="photo.webp" alt="Soir"></p>')
            content += '<h2>Mercredi 9</h2><p>Le récit reprend ici.</p>'
            post = {'id': 1, 'title': 'Janvier 2019', 'pub_date_str': '2019-02-01',
                    'path_md': 'journal.md', 'source_path': str(root / 'journal.md'),
                    'canonical': 'https://example.test/journal/', 'content': content}
            pdf_export.export_pdf([post], root / 'dates.pdf', {'layout': 'carnet'}, build_dir=root / 'tex')
            with pdfium.PdfDocument(root / 'dates.pdf') as pdf:
                text = ''.join(pdf[index].get_textpage().get_text_range() for index in range(len(pdf)))
                for heading, _ in photo_days:
                    self.assertNotIn(heading, text)
                for day in (6, 7, 8):
                    for caption in ('Matin', 'Soir'):
                        self.assertIn(f'{day} janvier 2019 — {caption}', text)
                for label in ('Samedi 5', 'Le récit commence ici.', 'Mercredi 9', 'Le récit reprend ici.'):
                    self.assertIn(label, text)
                self.assertEqual(sum(1 for index in range(len(pdf))
                                     for _ in pdf[index].get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])), 6)

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_column_photos_stay_together_before_the_following_date(self):
        import pypdfium2 as pdfium

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            Image.new('RGB', (480, 320), 'orange').save(root / 'photo.webp')
            Image.new('RGB', (480, 300), 'blue').save(root / 'second.webp')
            post = {'id': 1, 'title': 'Janvier 2019', 'pub_date_str': '2019-02-01',
                    'path_md': 'journal.md', 'source_path': str(root / 'journal.md'),
                    'canonical': 'https://example.test/journal/',
                    'content': '<h2>Samedi 5, Weston</h2><p>Le texte commence ici.</p>'
                               '<p><img src="photo.webp" alt="Soir"></p>'
                               '<h2>Dimanche 6, Weston</h2><p><img src="second.webp" alt="Matin"></p>'
                               '<h2>Vendredi 11, Weston</h2><p>La date suivante vient après les images.</p>'}
            pdf_export.export_pdf([post], root / 'order.pdf', {'layout': 'carnet'}, build_dir=root / 'tex')
            with pdfium.PdfDocument(root / 'order.pdf') as pdf:
                pictures = [(index, self.visible_image_bounds(image)) for index in range(len(pdf))
                            for image in pdf[index].get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])]
                self.assertEqual(len(pictures), 2)
                self.assertEqual(pictures[0][0], pictures[1][0])
                first, second = [bounds for _, bounds in pictures]
                self.assertLess(first[0] * 25.4 / 72, 100)
                self.assertGreater(second[0] * 25.4 / 72, 100)
                page = pdf[pictures[0][0]]
                textpage = page.get_textpage()
                next_date = textpage.search('Vendredi 11, Weston').get_next()
                self.assertIsNotNone(next_date)
                next_box = textpage.get_charbox(next_date[0])
                self.assertLess(next_box[3], second[1])
                textpage.close()
                page.close()
                introductions = []
                for index in range(len(pdf)):
                    page = pdf[index]
                    textpage = page.get_textpage()
                    if intro := textpage.search('Le texte commence ici.').get_next():
                        introductions.append((index, textpage.get_charbox(intro[0])))
                    textpage.close()
                    page.close()
                self.assertEqual(len(introductions), 1)
                intro_page, intro_box = introductions[0]
                self.assertLessEqual(intro_page, pictures[0][0])
                if intro_page == pictures[0][0]:
                    if first[0] * 25.4 / 72 < 100:
                        self.assertGreater(intro_box[1], first[3])
                    else:
                        self.assertLess(intro_box[0] * 25.4 / 72, 100)

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_month_headings_span_both_columns_at_the_top_of_a_new_page(self):
        import pypdfium2 as pdfium

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            posts = []
            for identifier, month in ((1, 'Janvier'), (2, 'Février')):
                posts.append({'id': identifier, 'title': f'{month} 2020', 'pub_date_str': '2020-03-01',
                              'path_md': f'{identifier}.md', 'canonical': f'https://example.test/{identifier}/',
                              'content': f'<h2>Journée 1</h2><p>DEBUT{identifier} '
                                         + 'Le récit continue dans les colonnes. ' * 3
                                         + f'</p><h2>Journée 2</h2><p>FIN{identifier} '
                                         + 'La journée suivante reste dans le flux. ' * 3 + '</p>'})
            _, pagination = pdf_export.export_pdf(posts, root / 'months.pdf', {'layout': 'carnet'}, build_dir=root / 'tex')
            self.assertEqual(pagination[1]['start'] % 2, 1)
            self.assertEqual(pagination[2]['start'], pagination[1]['end'] + 1)
            with pdfium.PdfDocument(root / 'months.pdf') as pdf:
                for post in posts:
                    number = pagination[post['id']]['start']
                    self.assertEqual(number, pagination[post['id']]['end'])
                    page = pdf[number - 1]
                    textpage = page.get_textpage()
                    title = textpage.search(post['title'].split()[0], match_case=True).get_next()
                    self.assertIsNotNone(title)
                    glyphs = [textpage.get_charbox(char) for char in range(title[0], sum(title))]
                    center = (min(box[0] for box in glyphs) + max(box[2] for box in glyphs)) / 2 * 25.4 / 72
                    left = 22 if number % 2 else 16
                    self.assertAlmostEqual(center, left + (209.55 - 22 - 16) / 2, delta=.5)
                    gap = page.get_height() - 22 * 72 / 25.4 - max(box[3] for box in glyphs)
                    self.assertGreaterEqual(gap, -.2)
                    self.assertLess(gap, 13.5)
                    start = textpage.search(f'DEBUT{post["id"]}').get_next()
                    self.assertIsNotNone(start)
                    self.assertLess(textpage.get_charbox(start[0])[3], min(box[1] for box in glyphs))
                    self.assertLess(textpage.get_charbox(start[0])[0] * 25.4 / 72, 100)
                    end = textpage.search(f'FIN{post["id"]}').get_next()
                    self.assertIsNotNone(end)
                    first, last = textpage.get_charbox(start[0]), textpage.get_charbox(end[0])
                    if abs(first[0] - last[0]) < 1:
                        self.assertGreater(first[1], last[1])
                    else:
                        self.assertLess(first[0], last[0])
                    self.assertNotIn(f'DEBUT{3 - post["id"]}', textpage.get_text_range())
                    textpage.close()
                    page.close()

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_month_end_balancing_keeps_daily_headings_in_reading_order(self):
        import pypdfium2 as pdfium

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            post = {'id': 1, 'title': 'Janvier 2020', 'pub_date_str': '2020-02-01',
                    'path_md': 'journal.md', 'canonical': 'https://example.test/journal/',
                    'content': '<h2>Mercredi 1er</h2><p>' + 'Le récit se poursuit naturellement dans la même colonne. ' * 8
                               + '</p><h2>Jeudi 2</h2><p>' + 'La journée suivante continue sans recommencer les colonnes. ' * 8 + '</p>'}
            _, pagination = pdf_export.export_pdf([post], root / 'days.pdf', {'layout': 'carnet'}, build_dir=root / 'tex')
            with pdfium.PdfDocument(root / 'days.pdf') as pdf:
                page = pdf[pagination[1]['start'] - 1]
                textpage = page.get_textpage()
                positions = []
                for label in ('Mercredi 1er', 'Jeudi 2'):
                    position = textpage.search(label).get_next()
                    self.assertIsNotNone(position)
                    box = textpage.get_charbox(position[0])
                    positions.append(box)
                self.assertLess(positions[0][0] * 25.4 / 72, 100)
                self.assertGreater(positions[1][0] * 25.4 / 72, 100)
                textpage.close()
                page.close()

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_carnet_paragraphs_and_headings_follow_one_baseline_grid(self):
        import pypdfium2 as pdfium

        for justified in (False, True):
            with self.subTest(justified=justified), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                Image.new('RGB', (600, 317), 'blue').save(root / 'photo.webp')
                labels = ['REPERESECTIONX']
                content = '<h1>Un titre de section</h1><p>REPERESECTIONX Le début du récit.</p>'
                for day in range(1, 10):
                    content += f'<h2>Journée {day}, un titre assez long pour occuper plusieurs lignes dans la colonne</h2>'
                    for paragraph in range(3):
                        label = f'REPERE{day}P{paragraph}X'
                        labels.append(label)
                        content += f'<p>{label} ' + 'Le voyage continue dans le paysage et les villages. ' * 4 + f'REPEREFIN{day}P{paragraph}X</p>'
                        if paragraph == 0:
                            content += '<h3>Un intertitre</h3>'
                        if day == 3 and paragraph == 1:
                            content += '<p><img src="photo.webp" alt="Dessin"></p>'
                post = {'id': 1, 'title': 'Mars 1999', 'pub_date_str': '1999-04-01',
                        'path_md': 'journal.md', 'source_path': str(root / 'journal.md'),
                        'canonical': 'https://example.test/journal/', 'content': content}
                pdf_export.export_pdf([post], root / 'grid.pdf', {'layout': 'carnet', 'justification': justified},
                                      build_dir=root / 'tex')
                found = set()
                adjacent_paragraphs = 0
                with pdfium.PdfDocument(root / 'grid.pdf') as pdf:
                    for index in range(len(pdf)):
                        page = pdf[index]
                        textpage = page.get_textpage()
                        baselines = []
                        margin = 22 if (index + 1) % 2 else 16
                        for label in labels:
                            if position := textpage.search(label).get_next():
                                found.add(label)
                                left, low, _, _ = textpage.get_charbox(position[0])
                                left *= 25.4 / 72
                                column = margin if left < 100 else margin + (209.55 - 22 - 16 + 6) / 2
                                self.assertAlmostEqual(left - column, 5 if label.endswith('P2X') else 0, delta=.3)
                                baselines.append(low)
                        for baseline in baselines[1:]:
                            steps = (baselines[0] - baseline) / 13.5
                            self.assertAlmostEqual(steps, round(steps), delta=.01)
                        for day in range(1, 10):
                            if day == 3:
                                continue
                            end = textpage.search(f'REPEREFIN{day}P1X').get_next()
                            start = textpage.search(f'REPERE{day}P2X').get_next()
                            if end and start:
                                before, after = textpage.get_charbox(end[0]), textpage.get_charbox(start[0])
                                if (before[0] * 25.4 / 72 < 100) == (after[0] * 25.4 / 72 < 100):
                                    self.assertAlmostEqual(before[1] - after[1], 13.5, delta=.03)
                                    adjacent_paragraphs += 1
                        textpage.close()
                        page.close()
                self.assertEqual(found, set(labels))
                self.assertGreaterEqual(adjacent_paragraphs, 2)

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_long_unspaced_text_wraps_inside_columns_without_adding_hyphens(self):
        import pypdfium2 as pdfium

        runs = [('x', 180), ('y', 140), ('W', 100)]
        content = ('<h2>Vendredi 20</h2><p>AVANT ' + 'x' * 180 + ' APRES.</p>'
                   '<p><em>' + 'y' * 140 + '</em></p><p><strong>' + 'W' * 100 + '</strong></p>')
        for justified in (False, True):
            for hyphenation in (False, True):
                with self.subTest(justified=justified, hyphenation=hyphenation), tempfile.TemporaryDirectory() as directory:
                    root = Path(directory)
                    post = {'id': 1, 'title': 'Mars 1999', 'pub_date_str': '1999-04-01',
                            'path_md': 'journal.md', 'canonical': 'https://example.test/journal/', 'content': content}
                    pdf_export.export_pdf([post], root / 'long-text.pdf',
                                          {'layout': 'carnet', 'justification': justified, 'hyphenation': hyphenation},
                                          build_dir=root / 'tex')
                    counts = dict.fromkeys((char for char, _ in runs), 0)
                    with pdfium.PdfDocument(root / 'long-text.pdf') as pdf:
                        for index in range(2, len(pdf)):
                            page = pdf[index]
                            tp = page.get_textpage()
                            margin = (22 if (index + 1) % 2 else 16) * 72 / 25.4
                            width = (209.55 - 22 - 16 - 6) / 2 * 72 / 25.4
                            columns = ((margin, margin + width),
                                       (margin + width + 6 * 72 / 25.4, margin + 2 * width + 6 * 72 / 25.4))
                            for char_index in range(tp.count_chars()):
                                char = tp.get_text_range(char_index, 1)
                                if char in counts:
                                    counts[char] += 1
                                    box = tp.get_charbox(char_index)
                                    self.assertTrue(any(left - .5 <= box[0] and box[2] <= right + .5
                                                        for left, right in columns), (char, box))
                                self.assertNotEqual(pdfium.raw.FPDFText_IsHyphen(tp, char_index), 1)
                            if index < len(pdf) - 1:
                                baselines = [obj.get_matrix().f for obj in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_TEXT])
                                             if obj.get_font().get_family_name() == 'Lora' and abs(obj.get_font_size() - 11) < .02]
                                for baseline in baselines[1:]:
                                    steps = (baselines[0] - baseline) / 13.5
                                    self.assertAlmostEqual(steps, round(steps), delta=.002)
                            tp.close()
                            page.close()
                    self.assertEqual(counts, dict(runs))

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_year_title_is_at_the_upper_third_for_each_page_format(self):
        import pypdfium2 as pdfium

        for height, top in ((279.4, 22), (230, 32)):
            with self.subTest(height=height, top=top), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                post = {'id': 1, 'title': 'Mars 1999', 'pub_date_str': '1999-04-01',
                        'path_md': 'journal.md', 'canonical': 'https://example.test/journal/',
                        'content': '<p>Le récit commence.</p>'}
                _, pagination = pdf_export.export_pdf([post], root / 'year.pdf',
                    {'layout': 'carnet', 'page_height': height, 'top-magin': top}, build_dir=root / 'tex')
                self.assertEqual(pagination[1]['start'], 5)
                with pdfium.PdfDocument(root / 'year.pdf') as pdf:
                    page = pdf[2]
                    tp = page.get_textpage()
                    self.assertEqual(tp.get_text_range().strip().split(), ['1999'])
                    year = tp.search('1999').get_next()
                    boxes = [tp.get_charbox(char) for char in range(year[0], sum(year))]
                    center_y = (min(box[1] for box in boxes) + max(box[3] for box in boxes)) / 2
                    self.assertAlmostEqual(page.get_height() - center_y, page.get_height() / 3, delta=3)
                    center_x = (min(box[0] for box in boxes) + max(box[2] for box in boxes)) / 2 * 25.4 / 72
                    self.assertAlmostEqual(center_x, 22 + (209.55 - 22 - 16) / 2, delta=.5)
                    tp.close()
                    page.close()

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_year_spacing_and_month_rules_follow_the_heading_width_and_grid(self):
        import pypdfium2 as pdfium

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            posts = [{'id': identifier, 'title': f'{month} 1999', 'pub_date_str': '1999-05-01',
                      'path_md': f'{identifier}.md', 'canonical': f'https://example.test/{identifier}/',
                      'content': '<p>REPERE Un paragraphe avant le mois suivant.</p>'}
                     for identifier, month in ((1, 'Mars'), (2, 'Avril'))]
            _, pagination = pdf_export.export_pdf(posts, root / 'months.pdf', {'layout': 'carnet'}, build_dir=root / 'tex')
            self.assertEqual(pagination[2]['start'], pagination[1]['end'] + 1)
            with pdfium.PdfDocument(root / 'months.pdf') as pdf:
                page = pdf[pagination[1]['start'] - 3]
                textpage = page.get_textpage()
                self.assertEqual(self.horizontal_rules(page), [])
                year = textpage.search('1999').get_next()
                self.assertIsNotNone(year)
                year_top = max(textpage.get_charbox(char)[3] for char in range(year[0], sum(year)))
                self.assertGreaterEqual(page.get_height() - 22 * 72 / 25.4 - year_top, 2 * 13.5 - .2)
                textpage.close()
                page.close()
                for post in posts:
                    number = pagination[post['id']]['start']
                    page = pdf[number - 1]
                    textpage = page.get_textpage()
                    rules = self.horizontal_rules(page)
                    self.assertEqual(len(rules), 1)
                    month = post['title'].split()[0]
                    position = textpage.search(month).get_next()
                    self.assertIsNotNone(position)
                    letters = [textpage.get_charbox(char) for char in range(position[0], sum(position))]
                    center = (min(box[0] for box in letters) + max(box[2] for box in letters)) / 2
                    below = [box for box in rules if box[3] < min(letter[1] for letter in letters)]
                    rule = max(below, key=lambda box: box[3])
                    self.assertAlmostEqual((rule[0] + rule[2]) / 2, center, delta=1.5)
                    advances = [textpage.get_charbox(char, loose=True) for char in range(position[0], sum(position))]
                    width = max(box[2] for box in advances) - min(box[0] for box in advances)
                    self.assertAlmostEqual(rule[2] - rule[0], width, delta=.2)
                    following = textpage.search('REPERE', index=sum(position)).get_next()
                    self.assertIsNotNone(following)
                    first = textpage.get_charbox(following[0])
                    self.assertGreaterEqual(rule[1] - first[3], 3 * 13.5 - .2)
                    self.assertAlmostEqual(first[0] * 25.4 / 72, 22 if number % 2 else 16, delta=.3)
                    gap = page.get_height() - 22 * 72 / 25.4 - max(box[3] for box in letters)
                    self.assertGreaterEqual(gap, -.2)
                    self.assertLess(gap, 13.5)
                    textpage.close()
                    page.close()

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_single_widow_is_pulled_into_the_previous_column_with_bounded_local_leading(self):
        import pypdfium2 as pdfium

        for column, separator, widow in ((0, False, True), (1, False, True), (0, True, True), (0, False, False)):
            with self.subTest(column=column, separator=separator, widow=widow), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                post = {'id': 1, 'title': 'Mars 1999', 'pub_date_str': '1999-04-01',
                        'path_md': 'journal.md', 'canonical': 'https://example.test/journal/', 'content': '<p>Introduction.</p>'}
                document, articles = pdf_export.prepare_document([post], 'carnet', root / 'images')
                document['blocks'].extend(articles[0][:-1])
                count = 47 if separator else 49 if widow else 50
                latex = r'\ArchiveCloseColumns\clearpage\ArchiveColumns '
                if column:
                    latex += r'\noindent GAUCHE\par\vfill\columnbreak '
                lines = [f'REPERE{number:02d} Le récit continue.' for number in range(count)]
                latex += r'\noindent '
                if separator:
                    latex += r'\\'.join(lines[:10]) + r'\par\ArchiveSeparator\noindent '
                latex += r'\\'.join(lines[10:] if separator else lines)
                latex += r'\par\noindent ' + r'\\'.join(f'AUTRE{number:02d} La suite du texte.' for number in range(30))
                latex += r'\par\ArchiveCloseColumns\clearpage '
                document['blocks'].append(pdf_export.pdf_carnet.raw(latex))
                with pdfium.PdfDocument(self.render_carnet_document(document, root)) as pdf:
                    positions = {}
                    for index in range(len(pdf)):
                        page = pdf[index]
                        tp = page.get_textpage()
                        for prefix, length in (('REPERE', count), ('AUTRE', 30)):
                            for number in range(length):
                                label = f'{prefix}{number:02d}'
                                if found := tp.search(label).get_next():
                                    box = tp.get_charbox(found[0])
                                    positions[label] = (index, int((box[0] + box[2]) / 2 > page.get_width() / 2), box)
                        tp.close()
                        page.close()
                    self.assertEqual(len(positions), count + 30)
                    previous = [positions[f'REPERE{number:02d}'] for number in range(count)]
                    if not widow:
                        self.assertEqual(previous[-2][:2], previous[-1][:2])
                        self.assertNotEqual(previous[0][:2], previous[-1][:2])
                        previous = previous[:-2]
                    self.assertEqual(len({position[:2] for position in previous}), 1,
                                     [(number, position[:2]) for number, position in enumerate(previous)])
                    leading = [upper[2][1] - lower[2][1] for upper, lower in zip(previous, previous[1:])]
                    for number, value in enumerate(leading):
                        nominal = 3 * 13.5 if separator and number == 9 else 13.5
                        if widow and not (separator and number == 9):
                            self.assertGreaterEqual(value, nominal - 72 / 72.27 - .05)
                            self.assertLess(value, nominal)
                        else:
                            self.assertAlmostEqual(value, nominal, delta=.05)
                    self.assertEqual(previous[0][1], column)
                    if separator:
                        page = pdf[previous[0][0]]
                        rules = self.horizontal_rules(page)
                        self.assertEqual(len(rules), 1)
                        tp = page.get_textpage()
                        above = tp.search('REPERE09 Le récit continue.').get_next()
                        below = tp.search('REPERE10 Le récit continue.').get_next()
                        bottom = min(tp.get_charbox(char)[1] for char in range(above[0], sum(above)))
                        top = max(tp.get_charbox(char)[3] for char in range(below[0], sum(below)))
                        self.assertAlmostEqual(rules[0][1], (bottom + top) / 2, delta=.3)
                        tp.close()
                        page.close()
                    following = [positions[f'AUTRE{number:02d}'] for number in range(30)]
                    self.assertEqual(len({position[:2] for position in following}), 1)
                    self.assertNotEqual(previous[0][:2], following[0][:2])
                    for upper, lower in zip(following, following[1:]):
                        self.assertAlmostEqual(upper[2][1] - lower[2][1], 13.5, delta=.05)
                    for position in positions.values():
                        self.assertGreaterEqual(position[2][1] * 25.4 / 72, 26 - .2)

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_separator_saves_one_line_and_centers_between_visible_text_edges(self):
        import pypdfium2 as pdfium

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            before, after = 'REPEREAVANT gypq.', 'REPEREAPRES Éclats droits.'
            post = {'id': 1, 'title': 'Mars 1999', 'pub_date_str': '1999-04-01',
                    'path_md': 'journal.md', 'canonical': 'https://example.test/journal/',
                    'content': f'<p>{before}</p><hr><p>{after}</p><p>' + 'Le récit continue. ' * 200 + '</p>'}
            _, pagination = pdf_export.export_pdf([post], root / 'separator.pdf', {'layout': 'carnet'}, build_dir=root / 'tex')
            with pdfium.PdfDocument(root / 'separator.pdf') as pdf:
                page = pdf[pagination[1]['start'] - 1]
                tp = page.get_textpage()
                positions = [tp.search(label).get_next() for label in (before, after)]
                self.assertTrue(all(positions))
                edges = [[tp.get_charbox(char) for char in range(position[0], sum(position))] for position in positions]
                upper = min(box[1] for box in edges[0])
                lower = max(box[3] for box in edges[1])
                rules = [box for box in self.horizontal_rules(page) if lower < box[1] < upper]
                self.assertEqual(len(rules), 1)
                self.assertAlmostEqual((rules[0][1] + rules[0][3]) / 2, (upper + lower) / 2, delta=.3)
                self.assertAlmostEqual(edges[0][0][1] - edges[1][0][1], 3 * 13.5, delta=.05)
                tp.close()
                page.close()

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_separator_can_end_a_column_and_trims_space_at_column_edges(self):
        import pypdfium2 as pdfium

        for edge in ('bottom', 'top'):
            for column in (0, 1):
                with self.subTest(edge=edge, column=column), tempfile.TemporaryDirectory() as directory:
                    root = Path(directory)
                    post = {'id': 1, 'title': 'Mars 1999', 'pub_date_str': '1999-04-01',
                            'path_md': 'journal.md', 'canonical': 'https://example.test/journal/',
                            'content': '<p>Introduction.</p>'}
                    document, articles = pdf_export.prepare_document([post], 'carnet', root / 'images')
                    document['blocks'].extend(articles[0][:-1])
                    latex = r'\ArchiveCloseColumns\clearpage\ArchiveColumns '
                    if column:
                        latex += r'\noindent GAUCHE\par\vfill\columnbreak '
                    if edge == 'bottom':
                        latex += r'\vspace*{\dimexpr\textheight-3.5\ArchiveGrid\relax}\noindent AVANT\par '
                    else:
                        latex += r'\noindent AVANT\par\vfill\columnbreak '
                    latex += r'\ArchiveSeparator\noindent APRES\par '
                    latex += r'\noindent Le texte continue.\par ' * 60
                    latex += r'\ArchiveCloseColumns\clearpage '
                    document['blocks'].append(pdf_export.pdf_carnet.raw(latex))
                    with pdfium.PdfDocument(self.render_carnet_document(document, root)) as pdf:
                        positions, rules = {}, []
                        settings = pdf_export.pdf_settings({'layout': 'carnet'})
                        width = (209.55 - 22 - 16 - 6) / 2 * 72 / 25.4
                        for index in range(len(pdf)):
                            page = pdf[index]
                            tp = page.get_textpage()
                            for label in ('AVANT', 'APRES'):
                                if found := tp.search(label).get_next():
                                    box = tp.get_charbox(found[0])
                                    positions[label] = (index, int((box[0] + box[2]) / 2 > page.get_width() / 2), box)
                            rules.extend((index, int((box[0] + box[2]) / 2 > page.get_width() / 2), box)
                                         for box in self.horizontal_rules(page)
                                         if abs(box[2] - box[0] - .2 * width) < .2)
                            tp.close()
                            page.close()
                        self.assertEqual(len(rules), 1)
                        before, after = positions['AVANT'], positions['APRES']
                        self.assertEqual(before[1], column, (positions, rules))
                        self.assertEqual(after[:2], (before[0] + column, 1 - column), (positions, rules))
                        expected = before if edge == 'bottom' else after
                        self.assertEqual(rules[0][:2], expected[:2])
                        if edge == 'bottom':
                            textheight = (279.4 - 22 - 16 - 10) * 72 / 25.4 // 13.5 * 13.5
                            bottom = (279.4 - 22) * 72 / 25.4 - textheight
                            self.assertGreater(before[2][1], rules[0][2][3])
                            self.assertLess(rules[0][2][1] - bottom, 13.5)
                            self.assertGreaterEqual(rules[0][2][1], bottom - .2)
                        else:
                            page_top = (279.4 - settings['top-magin']) * 72 / 25.4
                            self.assertAlmostEqual(rules[0][2][3], page_top, delta=.5)
                            self.assertGreater(rules[0][2][1], after[2][3])
                            self.assertAlmostEqual(before[2][1] - after[2][1], 13.5, delta=.05)

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_markdown_rules_remain_visible_without_leaving_the_baseline_grid(self):
        import pypdfium2 as pdfium

        content = pdf_export.run(['pandoc', '--from=markdown', '--to=html'],
                                 input='REPEREAVANT Le début.\n\n---\n\nREPEREAPRES La suite.\n\n' + 'Le récit continue. ' * 200)
        for layout in ('compact', 'carnet'):
            with self.subTest(layout=layout), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                post = {'id': 1, 'title': 'Mars 1999', 'pub_date_str': '1999-04-01',
                        'path_md': 'journal.md', 'canonical': 'https://example.test/journal/', 'content': content}
                _, pagination = pdf_export.export_pdf([post], root / 'rules.pdf', {'layout': layout}, build_dir=root / 'tex')
                with pdfium.PdfDocument(root / 'rules.pdf') as pdf:
                    page = pdf[pagination[1]['start'] - 1]
                    tp = page.get_textpage()
                    before = tp.search('REPEREAVANT').get_next()
                    after = tp.search('REPEREAPRES').get_next()
                    self.assertIsNotNone(before)
                    self.assertIsNotNone(after)
                    first, last = tp.get_charbox(before[0]), tp.get_charbox(after[0])
                    if layout == 'carnet':
                        settings = pdf_export.pdf_settings({'layout': layout})
                        column = (page.get_width() - (settings['inside-margin'] + settings['outside-margin'] + 6) * 72 / 25.4) / 2
                        rules = [box for box in self.horizontal_rules(page) if abs(box[2] - box[0] - .2 * column) < .2]
                        self.assertEqual(len(rules), 1)
                        self.assertAlmostEqual(rules[0][2] - rules[0][0], .2 * column, delta=.2)
                        after_column = int(last[0] > page.get_width() / 2)
                        self.assertAlmostEqual((rules[0][0] + rules[0][2]) / 2,
                                               settings['inside-margin'] * 72 / 25.4 + column / 2
                                               + after_column * (column + 6 * 72 / 25.4), delta=.2)
                        self.assertGreater(rules[0][1], last[3])
                        self.assertAlmostEqual((first[1] - last[1]) / 13.5,
                                               round((first[1] - last[1]) / 13.5), delta=.002)
                    else:
                        rules = [box for box in self.horizontal_rules(page) if last[3] < box[1] < first[1]]
                        self.assertEqual(len(rules), 1)
                    tp.close()
                    page.close()

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_section_starts_keep_two_lines_after_headings_and_separators(self):
        import pypdfium2 as pdfium

        for justified in (False, True):
            with self.subTest(justified=justified), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                content = ''
                labels = []
                for number in range(32):
                    content += '<p>' + '<br>'.join('Du texte avant la section.' for _ in range(number % 7 + 1)) + '</p>'
                    heading = f'TITRE{number}X' if number % 2 == 0 else None
                    content += f'<h2>{heading}</h2>' if heading else '<hr>'
                    first, second = f'DEBUT{number}X', f'SUITE{number}X'
                    content += f'<p>{first} La section commence.<br>{second} Elle continue.<br>Fin du paragraphe.</p>'
                    labels.append((heading, first, second))
                post = {'id': 1, 'title': 'Mars 1999', 'pub_date_str': '1999-04-01',
                        'path_md': 'journal.md', 'canonical': 'https://example.test/journal/', 'content': content}
                pdf_export.export_pdf([post], root / 'starts.pdf',
                                      {'layout': 'carnet', 'page_height': 180, 'justification': justified},
                                      build_dir=root / 'tex')
                positions = {}
                with pdfium.PdfDocument(root / 'starts.pdf') as pdf:
                    for index in range(len(pdf)):
                        page = pdf[index]
                        tp = page.get_textpage()
                        for label in (label for group in labels for label in group if label):
                            if position := tp.search(label).get_next():
                                box = tp.get_charbox(position[0])
                                positions[label] = (index, box[0] * 25.4 / 72 < 100)
                        tp.close()
                        page.close()
                for heading, first, second in labels:
                    self.assertIn(first, positions)
                    self.assertIn(second, positions)
                    self.assertEqual(positions[first], positions[second], first)
                    if heading:
                        self.assertIn(heading, positions)
                        self.assertEqual(positions[heading], positions[first], heading)

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_headings_stay_with_the_beginning_of_their_text_in_the_same_column(self):
        import pypdfium2 as pdfium

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            Image.new('RGB', (480, 390), 'blue').save(root / 'photo.webp')
            posts = []
            pairs = []
            for identifier, month in ((1, 'Janvier'), (2, 'Février'), (3, 'Mars')):
                content = f'<p>INTRO{identifier} ' + 'Le récit commence dans cette colonne. ' * 6 + '</p>'
                if identifier == 1:
                    content += '<p><img src="photo.webp" alt="Ouverture"></p>'
                for day in range(1, 17):
                    heading, beginning = f'TITRE{identifier}J{day}X', f'DEBUT{identifier}J{day}X'
                    content += f'<h2>{heading} Une longue journée de voyage et de réflexion dans le paysage</h2>'
                    content += f'<p>{beginning} ' + 'Le texte continue après le titre sans changer de colonne. ' * (day % 3 + 2) + '</p>'
                    pairs.append((heading, beginning))
                    content += f'<h3>SOUS{identifier}J{day}X</h3><p>SUITE{identifier}J{day}X Un texte sous son intertitre.</p>'
                    pairs.append((f'SOUS{identifier}J{day}X', f'SUITE{identifier}J{day}X'))
                    if day % 3 == 0:
                        content += '<p><img src="photo.webp" alt="Dessin 45%"></p>'
                posts.append({'id': identifier, 'title': f'{month} 1999', 'pub_date_str': '1999-04-01',
                              'path_md': f'{identifier}.md', 'source_path': str(root / f'{identifier}.md'),
                              'canonical': f'https://example.test/{identifier}/', 'content': content})
            pdf_export.export_pdf(posts, root / 'headings.pdf', {'layout': 'carnet'}, build_dir=root / 'tex')
            positions = {}
            with pdfium.PdfDocument(root / 'headings.pdf') as pdf:
                for index in range(len(pdf)):
                    page = pdf[index]
                    textpage = page.get_textpage()
                    for pair in pairs:
                        for label in pair:
                            if found := textpage.search(label, match_case=True).get_next():
                                box = textpage.get_charbox(found[0])
                                positions[label] = (index, box[0] * 25.4 / 72 < 100)
                    textpage.close()
                    page.close()
            for heading, beginning in pairs:
                with self.subTest(heading=heading):
                    self.assertIn(heading, positions)
                    self.assertIn(beginning, positions)
                    self.assertEqual(positions[heading], positions[beginning])

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_a_landscape_keeps_its_column_and_the_following_text(self):
        import pypdfium2 as pdfium

        for repetitions in (42, 45):
            with self.subTest(repetitions=repetitions), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                Image.new('RGB', (1200, 420), 'blue').save(root / 'panorama.webp')
                post = {'id': 1, 'title': 'Mars 1999', 'pub_date_str': '1999-04-01',
                        'path_md': 'journal.md', 'source_path': str(root / 'journal.md'),
                        'canonical': 'https://example.test/journal/',
                        'content': '<h2>Dimanche 7</h2><p>' + 'Le voyage continue dans le paysage et les villages. ' * repetitions
                                   + '</p><p><img src="panorama.webp" alt="Panorama"></p><p>CONTINUATION.</p>'}
                _, pagination = pdf_export.export_pdf([post], root / 'footer.pdf', {'layout': 'carnet'}, build_dir=root / 'tex')
                with pdfium.PdfDocument(root / 'footer.pdf') as pdf:
                    pictures = [(index, self.visible_image_bounds(image)) for index in range(len(pdf))
                                for image in pdf[index].get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])]
                    self.assertEqual(len(pictures), 1)
                    index, image = pictures[0]
                    self.assertEqual(index + 1, pagination[1]['start'])
                    width = (image[2] - image[0]) * 25.4 / 72
                    self.assertAlmostEqual(width, (209.55 - 22 - 16 - 6) / 2, delta=.2)
                    self.assertAlmostEqual((image[2] - image[0]) / (image[3] - image[1]), 1200 / 420, delta=.002)
                    self.assertGreaterEqual(image[1] * 25.4 / 72, 26 - .2)
                    page = pdf[index]
                    textpage = page.get_textpage()
                    caption = textpage.search('7 mars 1999 — Panorama').get_next()
                    self.assertIsNotNone(caption)
                    continuation = textpage.search('CONTINUATION.').get_next()
                    self.assertIsNotNone(continuation)
                    following = textpage.get_charbox(continuation[0])
                    self.assertAlmostEqual((following[0] - image[0]) * 25.4 / 72, 5, delta=.3)
                    self.assertLess(following[3], image[1])
                    for char in range(textpage.count_chars()):
                        if not textpage.get_text_range(char, 1).strip():
                            continue
                        left, low, right, high = textpage.get_charbox(char)
                        self.assertFalse(left < image[2] - .1 and right > image[0] + .1
                                         and low < image[3] - .1 and high > image[1] + .1)
                    textpage.close()
                    page.close()

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_linear_columns_take_priority_over_photo_combinations(self):
        import pypdfium2 as pdfium

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, size in (('first', (600, 430)), ('second', (600, 431)), ('third', (600, 650))):
                Image.new('RGB', size, 'blue').save(root / f'{name}.webp')
            post = {'id': 1, 'title': 'Mars 1999', 'pub_date_str': '1999-04-01',
                    'path_md': 'journal.md', 'source_path': str(root / 'journal.md'),
                    'canonical': 'https://example.test/journal/',
                    'content': '<h2>Lundi 8</h2><p>Le récit commence.</p>'
                               '<p><img src="first.webp" alt="Premier dessin"></p>'
                               '<p><img src="second.webp" alt="Deuxième dessin"></p>'
                               '<h2>Mardi 9</h2><p>REPRISE.<br>' + '<br>'.join(['Le voyage continue.'] * 13)
                               + '</p><p><img src="third.webp" alt="Troisième dessin"></p>'
                               '<h2>Mercredi 10</h2><p>SUITE. ' + 'Le récit continue dans les colonnes. ' * 30 + '</p>'}
            pdf_export.export_pdf([post], root / 'linear.pdf',
                {'layout': 'carnet', 'page_height': 279.4 + 2 * 13.5 * 25.4 / 72,
                 'top-magin': 10, 'bottom-magin': 10, 'inside-margin': 10, 'outside-margin': 20},
                build_dir=root / 'tex')
            with pdfium.PdfDocument(root / 'linear.pdf') as pdf:
                pictures = [(index, self.visible_image_bounds(image)) for index in range(len(pdf))
                            for image in pdf[index].get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])]
                self.assertEqual(len(pictures), 3)
                self.assertEqual(len({index for index, _ in pictures}), 1)
                first, second, third = [bounds for _, bounds in pictures]
                self.assertAlmostEqual(first[0], second[0], delta=.2)
                self.assertLess(second[3], first[1])
                self.assertGreater(third[0], first[2])
                for bounds in (first, second, third):
                    self.assertAlmostEqual((bounds[2] - bounds[0]) * 25.4 / 72,
                                           (209.55 - 10 - 20 - 6) / 2, delta=.2)
                page = pdf[pictures[0][0]]
                textpage = page.get_textpage()
                reprise = textpage.search('REPRISE.').get_next()
                self.assertIsNotNone(reprise)
                start = textpage.get_charbox(reprise[0])
                self.assertLess(start[3], second[1])
                self.assertLess(start[0], third[0])
                heading = textpage.search('Mercredi 10').get_next()
                self.assertIsNotNone(heading)
                following = textpage.get_charbox(heading[0])
                self.assertGreater(following[0], first[2])
                self.assertLess(following[3], third[1])
                textpage.close()
                page.close()

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_column_photo_can_move_before_an_earlier_day_to_fill_the_left_column(self):
        import pypdfium2 as pdfium

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            Image.new('RGB', (480, 640), 'blue').save(root / 'portrait.webp')
            labels = ([f'AVANT{number:02d}' for number in range(23)]
                      + [f'LUNDI{number:02d}' for number in range(3)]
                      + [f'APRES{number:02d}' for number in range(60)])
            post = {'id': 1, 'title': 'Décembre 2015', 'pub_date_str': '2016-01-01',
                    'path_md': 'journal.md', 'source_path': str(root / 'journal.md'),
                    'canonical': 'https://example.test/journal/',
                    'content': '<h2>Samedi 5</h2><p>' + '<br>'.join(f'{label} Le récit continue.' for label in labels[:23])
                               + '</p><h2>Lundi 7</h2><p>' + '<br>'.join(f'{label} La rencontre.' for label in labels[23:26])
                               + '</p><p><img src="portrait.webp" alt="Portrait"></p><h2>Mardi 8</h2><p>'
                               + '<br>'.join(f'{label} Le récit reprend.' for label in labels[26:]) + '</p>'}
            pdf_export.export_pdf([post], root / 'move.pdf', {'layout': 'carnet'}, build_dir=root / 'tex')
            positions, pictures = {}, []
            with pdfium.PdfDocument(root / 'move.pdf') as pdf:
                for index in range(len(pdf)):
                    page = pdf[index]
                    tp = page.get_textpage()
                    images = [self.visible_image_bounds(image) for image in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])]
                    pictures.extend((index, image) for image in images)
                    for label in [*labels, 'Lundi 7']:
                        if found := tp.search(label).get_next():
                            box = tp.get_charbox(found[0])
                            positions[label] = (index, int((box[0] + box[2]) / 2 > page.get_width() / 2), -box[3])
                    for image in images:
                        self.assertLess((image[0] + image[2]) / 2, page.get_width() / 2)
                        grid = 13.5 * 25.4 / 72
                        bottom = 279.4 - 22 - int((279.4 - 22 - 26) / grid) * grid
                        self.assertGreaterEqual(image[1] * 25.4 / 72, bottom - .2)
                        self.assertLess(image[1] * 25.4 / 72 - bottom, 8)
                        self.assertIn('7 décembre 2015 — Portrait', tp.get_text_range())
                        for char in range(tp.count_chars()):
                            if tp.get_text_range(char, 1).strip():
                                left, low, right, high = tp.get_charbox(char)
                                self.assertFalse(left < image[2] - .1 and right > image[0] + .1
                                                 and low < image[3] - .1 and high > image[1] + .1)
                    tp.close()
                    page.close()
            self.assertEqual(len(pictures), 1)
            self.assertEqual(len(positions), len(labels) + 1)
            self.assertEqual([positions[label] for label in labels], sorted(positions[label] for label in labels))
            self.assertEqual(positions['Lundi 7'][:2], positions['LUNDI01'][:2])
            self.assertEqual(pictures[0][0], positions['AVANT00'][0])

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_column_illustration_fills_the_left_column_without_losing_text(self):
        import pypdfium2 as pdfium

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            Image.new('RGB', (480, 390), 'blue').save(root / 'photo.webp')
            content = ('<h2>Dimanche 2</h2>'
                       '<p>Une introduction.</p><p><img src="photo.webp" alt="Première 20%"></p>'
                       '<h2>Mercredi 29</h2>')
            for number in range(3):
                content += '<p>' + f'MARQUE{number}. ' + 'Le récit évoque des paysages et des idées en mouvement. ' * 24 + '</p>'
            content += '<p><img src="photo.webp" alt="Dessin"></p><h2>Jeudi 30</h2><p>' + 'SUITE Le récit reprend. ' * 100 + '</p>'
            post = {'id': 1, 'title': 'Décembre 1999', 'pub_date_str': '2000-01-01',
                    'path_md': 'journal.md', 'source_path': str(root / 'journal.md'),
                    'canonical': 'https://example.test/journal/', 'content': content}
            pdf_export.export_pdf([post], root / 'packed.pdf', {'layout': 'carnet'}, build_dir=root / 'tex')
            with pdfium.PdfDocument(root / 'packed.pdf') as pdf:
                pictures = [(index, self.visible_image_bounds(image)) for index in range(len(pdf))
                            for image in pdf[index].get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])]
                self.assertEqual(len(pictures), 2)
                index, bounds = pictures[-1]
                self.assertLess(bounds[0] * 25.4 / 72, 100)
                grid = 13.5 * 25.4 / 72
                body_bottom = 279.4 - 22 - int((279.4 - 22 - 26) / grid) * grid
                self.assertLess(bounds[1] * 25.4 / 72 - body_bottom, 5)
                texts = []
                for page_index in range(len(pdf)):
                    page = pdf[page_index]
                    textpage = page.get_textpage()
                    texts.append(textpage.get_text_range())
                    if page_index == index:
                        baselines = [obj.get_matrix().f for obj in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_TEXT])
                                     if obj.get_font().get_family_name() == 'Lora' and abs(obj.get_font_size() - 11) < .02]
                        self.assertGreater(len(baselines), 2)
                        for baseline in baselines[1:]:
                            steps = (baselines[0] - baseline) / 13.5
                            self.assertAlmostEqual(steps, round(steps), delta=.002)
                    for image_page, image in pictures:
                        if image_page != page_index:
                            continue
                        for char in range(textpage.count_chars()):
                            if textpage.get_text_range(char, 1).strip():
                                left, low, right, high = textpage.get_charbox(char)
                                self.assertFalse(left < image[2] - .1 and right > image[0] + .1
                                                 and low < image[3] - .1 and high > image[1] + .1)
                    textpage.close()
                    page.close()
                text = ''.join(texts)
                for number in range(3):
                    self.assertEqual(text.count(f'MARQUE{number}'), 1)
                self.assertEqual(text.count('paysages'), 72)
                self.assertEqual(text.count('SUITE'), 100)
                self.assertEqual(text.count('29 décembre 1999 — Dessin'), 1)

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_final_single_image_fills_free_space_below_balanced_text(self):
        import pypdfium2 as pdfium

        for size, count, enlarge in (((480, 640), 0, True), ((800, 400), 12, True),
                                      ((480, 900), 4, True), ((480, 640), 50, False)):
            with self.subTest(size=size, count=count), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                Image.new('RGB', size, 'blue').save(root / 'photo.webp')
                labels = [f'REPERE{number:02d}' for number in range(count)]
                before = '<p>' + '<br>'.join(f'{label} Le récit commence.' for label in labels[:count // 2]) + '</p>'
                after = '<p>' + '<br>'.join(f'{label} Le récit continue.' for label in labels[count // 2:]) + '</p>'
                post = {'id': 1, 'title': 'Janvier 2020', 'pub_date_str': '2020-02-01',
                        'path_md': 'journal.md', 'source_path': str(root / 'journal.md'),
                        'canonical': 'https://example.test/journal/',
                        'content': '<h2>Samedi 4</h2>' + before + '<p><img src="photo.webp" alt="Dernière image"></p>' + after}
                _, pagination = pdf_export.export_pdf([post], root / 'final.pdf', {'layout': 'carnet'}, build_dir=root / 'tex')
                self.assertEqual(pagination[1]['start'], pagination[1]['end'])
                with pdfium.PdfDocument(root / 'final.pdf') as pdf:
                    page = pdf[pagination[1]['end'] - 1]
                    tp = page.get_textpage()
                    pictures = [self.visible_image_bounds(image) for image in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])]
                    self.assertEqual(len(pictures), 1)
                    image = pictures[0]
                    width = (image[2] - image[0]) * 25.4 / 72
                    if enlarge:
                        self.assertGreater(width, (209.55 - 22 - 16 - 6) / 2 + 1)
                        self.assertAlmostEqual((image[0] + image[2]) / 2 * 25.4 / 72,
                                               22 + (209.55 - 22 - 16) / 2, delta=.2)
                    else:
                        self.assertAlmostEqual(width, (209.55 - 22 - 16 - 6) / 2, delta=.2)
                    self.assertLessEqual(width, 209.55 - 22 - 16 + .2)
                    self.assertAlmostEqual((image[2] - image[0]) / (image[3] - image[1]), size[0] / size[1], delta=.002)
                    caption = tp.search('4 janvier 2020 — Dernière image').get_next()
                    self.assertIsNotNone(caption)
                    caption_boxes = [tp.get_charbox(char) for char in range(caption[0], sum(caption))]
                    self.assertLess(max(box[3] for box in caption_boxes), image[1])
                    grid = 13.5 * 25.4 / 72
                    bottom = 279.4 - 22 - int((279.4 - 22 - 26) / grid) * grid
                    self.assertGreaterEqual(min(box[1] for box in caption_boxes) * 25.4 / 72, bottom - .2)
                    if enlarge and width < 209.55 - 22 - 16 - .2:
                        self.assertLess(min(box[1] for box in caption_boxes) * 25.4 / 72 - bottom, 6)
                    for label in labels:
                        found = tp.search(label).get_next()
                        self.assertIsNotNone(found)
                        if enlarge:
                            self.assertGreater(tp.get_charbox(found[0])[1] - image[3], 13.5 - .5)
                        else:
                            box = tp.get_charbox(found[0])
                            self.assertFalse(box[0] < image[2] - .1 and box[2] > image[0] + .1
                                             and box[1] < image[3] - .1 and box[3] > image[1] + .1)
                    tp.close()
                    page.close()

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_lone_penultimate_photo_enlarges_below_last_month_text(self):
        import pypdfium2 as pdfium

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            Image.new('RGB', (640, 480), 'blue').save(root / 'photo.webp')
            lines = [f'<p>Ligne {n:03d} du carnet.</p>' for n in range(110)]
            lines.insert(46, '<p><img src="photo.webp" alt="Le port"></p>')
            post = dict(id=8, title='Mai 2020', pub_date_str='2020-06-01', path_md='mai.md',
                        source_path=str(root / 'mai.md'), canonical='https://example.test/mai/',
                        content='<h2>Vendredi 1</h2>' + ''.join(lines))
            _, pages = pdf_export.export_pdf([post], root / 'month.pdf', {'layout': 'carnet'}, build_dir=root / 'tex')
            self.assertEqual(pages[8]['end'], pages[8]['start'] + 1)
            with pdfium.PdfDocument(root / 'month.pdf') as pdf:
                text = ''
                for n in range(pages[8]['start'], pages[8]['end'] + 1):
                    page = pdf[n - 1]
                    tp = page.get_textpage()
                    text += tp.get_text_range()
                    images = list(page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE]))
                    self.assertEqual(len(images), int(n == pages[8]['end']))
                    if images:
                        left, _, right, top = self.visible_image_bounds(images[0])
                        self.assertGreater(right - left, page.get_width() / 2)
                        last = tp.search('Ligne 109').get_next()
                        self.assertGreater(tp.get_charbox(last[0])[1], top)
                self.assertEqual(text.count('du carnet.'), 110)
                self.assertEqual(text.count('1 mai 2020 — Le port'), 1)

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_last_page_of_each_month_has_no_folio_including_single_pages_and_photo_sheets(self):
        import pypdfium2 as pdfium

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            Image.new('RGB', (480, 360), 'blue').save(root / 'photo.webp')
            posts = [{'id': identifier, 'title': f'{month} 2020', 'pub_date_str': '2020-04-01',
                      'path_md': f'{identifier}.md', 'source_path': str(root / f'{identifier}.md'),
                      'canonical': f'https://example.test/{identifier}/', 'content': content}
                     for identifier, month, content in (
                         (1, 'Janvier', '<p>' + 'Le récit remplit plusieurs pages du carnet. ' * 150 + '</p>'),
                         (2, 'Février', '<p>Un chapitre court.</p>'),
                         (3, 'Mars', '<p>Le récit précède les planches.</p>'
                          + ''.join(f'<p><img src="photo.webp" alt="Photo {number}"></p>' for number in range(9))))]
            _, pagination = pdf_export.export_pdf(posts, root / 'folios.pdf', {'layout': 'carnet'}, build_dir=root / 'tex')
            self.assertGreater(pagination[1]['end'], pagination[1]['start'])
            self.assertEqual(pagination[2]['end'], pagination[2]['start'])
            pictures = 0
            with pdfium.PdfDocument(root / 'folios.pdf') as pdf:
                for post in posts:
                    for number in range(pagination[post['id']]['start'], pagination[post['id']]['end'] + 1):
                        page = pdf[number - 1]
                        images = list(page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE]))
                        pictures += len(images)
                        if post['id'] == 3 and number == pagination[3]['end']:
                            self.assertTrue(images)
                        tp = page.get_textpage()
                        footer = ''.join(tp.get_text_range(char, 1) for char in range(tp.count_chars())
                                         if tp.get_charbox(char)[1] * 25.4 / 72 < 19.5).strip()
                        self.assertEqual(footer, '' if number == pagination[post['id']]['end'] else str(number))
                        tp.close()
                        page.close()
            self.assertEqual(pictures, 9)

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_only_outer_folios_are_printed_and_all_ink_stays_inside_margins(self):
        import pypdfium2 as pdfium

        for top, bottom, inside, outside in ((22, 16, 22, 16), (28, 25, 28, 18)):
            with self.subTest(top=top, bottom=bottom), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                post = {'id': 1, 'title': 'Janvier 2019', 'pub_date_str': '2019-02-01',
                        'path_md': 'journal.md', 'canonical': 'https://example.test/journal/',
                        'content': '<h2>Samedi 5, Weston</h2><p>'
                                   + 'Texte témoin pour vérifier les marges et la pagination. ' * 150 + '</p>'}
                config = {'layout': 'carnet', 'title': 'RecueilUniquePourPied', 'author': 'AuteurUniquePourEntete',
                          'top-magin': top, 'bottom-magin': bottom, 'inside-margin': inside, 'outside-margin': outside}
                _, pagination = pdf_export.export_pdf([post], root / 'folios.pdf', config, build_dir=root / 'tex')
                self.assertGreater(pagination[1]['end'], pagination[1]['start'])
                with pdfium.PdfDocument(root / 'folios.pdf') as pdf:
                    for index in range(len(pdf)):
                        page = pdf[index]
                        textpage = page.get_textpage()
                        left_margin, right_margin = (inside, outside) if (index + 1) % 2 else (outside, inside)
                        footer = []
                        body_bottom = float('inf')
                        footer_top = bottom
                        for char in range(textpage.count_chars()):
                            value = textpage.get_text_range(char, 1)
                            if not value.strip():
                                continue
                            left, low, right, high = (number * 25.4 / 72 for number in textpage.get_charbox(char))
                            self.assertGreaterEqual(left, left_margin - .2)
                            self.assertLessEqual(right, 209.55 - right_margin + .2)
                            self.assertGreaterEqual(low, bottom - .2)
                            self.assertLessEqual(high, 279.4 - top + .2)
                            if low < bottom + 3.5:
                                footer.append((value, left, right))
                                footer_top = max(footer_top, high)
                            else:
                                body_bottom = min(body_bottom, low)
                        if pagination[1]['start'] <= index + 1 <= pagination[1]['end']:
                            text = textpage.get_text_range()
                            self.assertNotIn(config['author'], text)
                            self.assertNotIn(config['title'], text)
                            self.assertEqual(''.join(value for value, _, _ in footer),
                                             '' if index + 1 == pagination[1]['end'] else str(index + 1))
                            self.assertGreaterEqual(body_bottom - footer_top, 6)
                            if index + 1 == pagination[1]['end']:
                                self.assertEqual(footer, [])
                            elif (index + 1) % 2:
                                self.assertAlmostEqual(max(right for _, _, right in footer), 209.55 - outside, delta=.5)
                            else:
                                self.assertAlmostEqual(min(left for _, left, _ in footer), outside, delta=.5)
                        textpage.close()
                        page.close()

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_tall_montage_uses_a_full_page_instead_of_leaving_a_sliver_of_text(self):
        import pypdfium2 as pdfium

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            Image.new('RGB', (480, 480), 'blue').save(root / 'photo.webp')
            post = {'id': 1, 'title': 'Avril 2016', 'pub_date_str': '2016-05-01',
                    'path_md': 'journal.md', 'source_path': str(root / 'journal.md'),
                    'canonical': 'https://example.test/journal/',
                    'content': '<h2>Samedi 9</h2><p>AVANT Le récit commence.</p>'
                               + ''.join(f'<p><img src="photo.webp" alt="Photo {number}"></p>' for number in range(1, 4))
                               + '<h2>Dimanche 10</h2><p>APRES ' + 'Le récit continue dans les colonnes. ' * 60 + '</p>'}
            with pdfium.PdfDocument(self.render_standalone_montages([post], root)) as pdf:
                pictures = [(index, self.visible_image_bounds(image)) for index in range(len(pdf))
                            for image in pdf[index].get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])]
                self.assertEqual(len(pictures), 3)
                self.assertEqual(len({index for index, _ in pictures}), 1)
                page = pdf[pictures[0][0]]
                textpage = page.get_textpage()
                body = [textpage.get_text_range(char, 1) for char in range(textpage.count_chars())
                        if textpage.get_text_range(char, 1).strip()
                        and abs(pdfium.raw.FPDFText_GetFontSize(textpage.raw, char) - 11) < .02]
                self.assertEqual(body, [])
                for number in range(1, 4):
                    self.assertIn(f'9 avril 2016 — Photo {number}', textpage.get_text_range())
                boxes = [bounds for _, bounds in pictures]
                self.assertGreater((max(box[3] for box in boxes) - min(box[1] for box in boxes)) * 25.4 / 72,
                                   .9 * (279.4 - 22 - 16 - 10))
                for box in boxes:
                    self.assertAlmostEqual((box[2] - box[0]) / (box[3] - box[1]), 1, delta=.002)
                    self.assertGreaterEqual(box[1] * 25.4 / 72, 26 - .2)
                    self.assertLessEqual(box[3] * 25.4 / 72, 279.4 - 22 + .2)
                textpage.close()
                page.close()
                text = ''.join(pdf[index].get_textpage().get_text_range() for index in range(len(pdf)))
                self.assertEqual(text.count('AVANT'), 1)
                self.assertEqual(text.count('APRES'), 1)
                self.assertEqual(text.count('Dimanche 10'), 1)

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_three_photos_open_full_width_and_allow_text_below(self):
        import pypdfium2 as pdfium

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            Image.new('RGB', (480, 320), 'blue').save(root / 'photo.webp')
            post = {'id': 1, 'title': 'Janvier 2019', 'pub_date_str': '2019-02-01',
                    'path_md': 'journal.md', 'source_path': str(root / 'journal.md'),
                    'canonical': 'https://example.test/journal/',
                    'content': '<h2>Samedi 5, Weston</h2><p>Introduction avant les photos.</p>'
                               + '<p><img src="photo.webp" alt="Photo"></p>' * 3
                               + '<h2>Vendredi 11, Weston</h2><p>'
                               + 'Le texte continue sous les photos. ' * 35 + '</p>'}
            with pdfium.PdfDocument(self.render_standalone_montages([post], root)) as pdf:
                pictures = [(index, self.visible_image_bounds(image)) for index in range(len(pdf))
                            for image in pdf[index].get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])]
                self.assertEqual(len(pictures), 3)
                self.assertEqual(len({index for index, _ in pictures}), 1)
                index, first = max(pictures, key=lambda picture: picture[1][3])
                self.assertAlmostEqual((first[2] - first[0]) * 25.4 / 72, 209.55 - 22 - 16, delta=.2)
                page = pdf[index]
                textpage = page.get_textpage()
                following = textpage.search('Vendredi 11, Weston').get_next()
                self.assertIsNotNone(following)
                self.assertLess(textpage.get_charbox(following[0])[3], min(bounds[1] for _, bounds in pictures))
                search = textpage.search('5 janvier 2019 — Photo')
                captions = []
                while position := search.get_next():
                    captions.append(position)
                self.assertEqual(len(captions), 3)
                caption_bottom = min(textpage.get_charbox(char)[1] for position in captions
                                     for char in range(position[0], sum(position)))
                title_top = max(textpage.get_charbox(char)[3] for char in range(following[0], sum(following)))
                self.assertGreaterEqual(caption_bottom - title_top, 13.5)
                self.assertIsNotNone(textpage.search('Le texte continue sous les photos.').get_next())
                textpage.close()
                page.close()

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_three_photo_montages_vary_within_and_between_months(self):
        import pypdfium2 as pdfium

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            Image.new('RGB', (480, 320), 'blue').save(root / 'photo.webp')
            posts = []
            for identifier, title, days in ((1, 'Janvier 2019', (5, 6)), (2, 'Février 2019', (1,))):
                content = ''
                for day in days:
                    content += f'<h2>Journée {day}</h2><p>Le texte précède les photos.</p>'
                    for number in range(1, 4):
                        content += f'<p><img src="photo.webp" alt="Photo {identifier}-{day}-{number}"></p>'
                content += '<h2>Journée 11</h2><p>Le texte suit les photos.</p>'
                posts.append({'id': identifier, 'title': title, 'pub_date_str': '2019-03-01',
                              'path_md': f'{identifier}.md', 'source_path': str(root / f'{identifier}.md'),
                              'canonical': f'https://example.test/{identifier}/', 'content': content})
            with pdfium.PdfDocument(self.render_standalone_montages(posts, root)) as pdf:
                pictures = [(index, self.visible_image_bounds(image)) for index in range(len(pdf))
                            for image in pdf[index].get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])]
                self.assertEqual(len(pictures), 9)
                for start, large_index in ((0, 0), (3, 2), (6, 2)):
                    group = pictures[start:start + 3]
                    self.assertEqual(len({index for index, _ in group}), 1)
                    boxes = [bounds for _, bounds in group]
                    large = boxes[large_index]
                    pair = [bounds for number, bounds in enumerate(boxes) if number != large_index]
                    self.assertAlmostEqual((large[2] - large[0]) * 25.4 / 72, 209.55 - 22 - 16, delta=.2)
                    self.assertAlmostEqual(pair[0][3], pair[1][3], delta=.2)
                    self.assertLess(pair[0][0], pair[1][0])
                    self.assertGreaterEqual((pair[1][0] - pair[0][2]) * 25.4 / 72, 6 - .2)
                    for bounds in pair:
                        self.assertAlmostEqual((bounds[2] - bounds[0]) * 25.4 / 72, (209.55 - 22 - 16 - 6) / 2, delta=.2)
                        if large_index == 0:
                            self.assertLess(bounds[3], large[1])
                        else:
                            self.assertGreater(bounds[1], large[3])
                text = ''.join(pdf[index].get_textpage().get_text_range() for index in range(len(pdf)))
                for identifier, day in ((1, 5), (1, 6), (2, 1)):
                    for number in range(1, 4):
                        self.assertEqual(text.count(f'Photo {identifier}-{day}-{number}'), 1)

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_aligned_photo_run_keeps_common_frames_and_all_captions(self):
        import pypdfium2 as pdfium

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, size in (('panorama', (1200, 400)), ('square', (1200, 900)),
                               ('portrait', (600, 900)), ('second', (1200, 920))):
                Image.new('RGB', size, 'blue').save(root / f'{name}.webp')
            post = {'id': 2, 'title': 'Mars 1999', 'pub_date_str': '1999-04-01',
                    'path_md': 'journal.md', 'source_path': str(root / 'journal.md'),
                    'canonical': 'https://example.test/journal/',
                    'content': '<h2>Dimanche 7</h2><p>Le texte précède les dessins.</p>'
                               + ''.join(f'<p><img src="{name}.webp" alt="{name}"></p>'
                                         for name in ('panorama', 'square', 'portrait', 'second'))
                               + '<h2>Lundi 8</h2><p>Le texte reprend après les dessins.</p>'}
            with pdfium.PdfDocument(self.render_standalone_montages([post], root)) as pdf:
                pictures = [(index, self.visible_image_bounds(image)) for index in range(len(pdf))
                            for image in pdf[index].get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])]
                self.assertEqual(len(pictures), 4)
                self.assertEqual(len({index for index, _ in pictures}), 1)
                bounds = sorted((box for _, box in pictures), key=lambda box: (-box[3], box[0]))
                for left, right in ((bounds[0], bounds[1]), (bounds[2], bounds[3])):
                    self.assertGreaterEqual((right[0] - left[2]) * 25.4 / 72, 6 - .2)
                    self.assertAlmostEqual(left[1], right[1], delta=.2)
                    self.assertAlmostEqual(left[3], right[3], delta=.2)
                self.assertLess(max(box[3] for box in bounds[2:]), min(box[1] for box in bounds[:2]))
                for box in bounds:
                    self.assertAlmostEqual((box[2] - box[0]) / (box[3] - box[1]), 4 / 3, delta=.002)
                    self.assertGreaterEqual(box[1] * 25.4 / 72, 26 - .2)
                page = pdf[pictures[0][0]]
                textpage = page.get_textpage()
                for name in ('panorama', 'square', 'portrait', 'second'):
                    caption = textpage.search(f'7 mars 1999 — {name}').get_next()
                    self.assertIsNotNone(caption)
                    self.assertEqual(textpage.get_text_range().count(f'7 mars 1999 — {name}'), 1)
                    letters = [textpage.get_charbox(char) for char in range(caption[0], sum(caption))]
                    center = (min(letter[0] for letter in letters) + max(letter[2] for letter in letters)) / 2
                    self.assertTrue(any(max(letter[3] for letter in letters) < image[1]
                                        and image[1] - min(letter[1] for letter in letters) < 13.5
                                        and abs(center - (image[0] + image[2]) / 2) < 1.5 for image in bounds))
                    for letter in letters:
                        for other in bounds:
                            self.assertFalse(letter[0] < other[2] - .1 and letter[2] > other[0] + .1
                                             and letter[1] < other[3] - .1 and letter[3] > other[1] + .1)
                textpage.close()
                page.close()

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_tall_montage_keeps_text_separate_and_short_montage_shares_space(self):
        import pypdfium2 as pdfium

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, size in (('first', (1200, 900)), ('second', (1200, 920)),
                               ('portrait', (600, 900)), ('landscape', (1200, 600))):
                Image.new('RGB', size, 'blue').save(root / f'{name}.webp')
            post = {'id': 2, 'title': 'Mars 1999', 'pub_date_str': '1999-04-01',
                    'path_md': 'journal.md', 'source_path': str(root / 'journal.md'),
                    'canonical': 'https://example.test/journal/',
                    'content': '<h2>Dimanche 7</h2><p>Le texte précède les dessins.</p>'
                               + ''.join(f'<p><img src="{name}.webp" alt="{name}"></p>'
                                         for name in ('first', 'second', 'portrait'))
                               + '<h2>Lundi 8</h2><p>' + 'Le voyage continue dans le paysage. ' * 35 + '</p>'
                               + '<p><img src="landscape.webp" alt="Paysage"></p>' * 3
                               + '<h2>Mardi 9</h2><p>Le texte continue sous la petite composition.</p>'}
            with pdfium.PdfDocument(self.render_standalone_montages([post], root)) as pdf:
                pictures = [(index, self.visible_image_bounds(image)) for index in range(len(pdf))
                            for image in pdf[index].get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])]
                self.assertEqual(len(pictures), 6)
                first, following = pictures[:3], pictures[3:]
                self.assertEqual(len({index for index, _ in first}), 1)
                self.assertEqual(len({index for index, _ in following}), 1)
                for _, bounds in first[:2]:
                    self.assertAlmostEqual((bounds[2] - bounds[0]) * 25.4 / 72,
                                           (209.55 - 22 - 16 - 6) / 2, delta=.2)
                index = pictures[0][0]
                page = pdf[index]
                textpage = page.get_textpage()
                following_title = textpage.search('Lundi 8').get_next()
                self.assertIsNone(following_title)
                self.assertIsNone(textpage.search('Le voyage continue').get_next())
                for char in range(textpage.count_chars()):
                    if textpage.get_text_range(char, 1).strip():
                        self.assertNotAlmostEqual(pdfium.raw.FPDFText_GetFontSize(textpage.raw, char), 11, delta=.02)
                text = ''.join(pdf[index].get_textpage().get_text_range() for index in range(len(pdf)))
                self.assertEqual(text.count('Lundi 8'), 1)
                self.assertEqual(' '.join(text.split()).count('Le voyage continue'), 35)
                self.assertIn('Mardi 9', pdf[following[0][0]].get_textpage().get_text_range())
                for (_, bounds), name, ratio in zip(first, ('first', 'second', 'portrait'),
                                                   (1200 / 900, 1200 / 920, 600 / 900)):
                    self.assertAlmostEqual((bounds[2] - bounds[0]) / (bounds[3] - bounds[1]), ratio, delta=.002)
                    self.assertGreaterEqual(bounds[1] * 25.4 / 72, 26 - .2)
                    self.assertLessEqual(bounds[3] * 25.4 / 72, 279.4 - 22 + .2)
                    self.assertIsNotNone(textpage.search(f'7 mars 1999 — {name}').get_next())
                for char in range(textpage.count_chars()):
                    if not textpage.get_text_range(char, 1).strip():
                        continue
                    left, low, right, high = textpage.get_charbox(char)
                    for _, bounds in first:
                        self.assertFalse(left < bounds[2] - .1 and right > bounds[0] + .1
                                         and low < bounds[3] - .1 and high > bounds[1] + .1)
                textpage.close()
                page.close()

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_portrait_montage_keeps_the_gutter_and_captions_when_height_is_reduced(self):
        import pypdfium2 as pdfium

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, size in (('portrait', (400, 900)),
                               ('second', (800, 1800)), ('landscape', (900, 500))):
                Image.new('RGB', size, 'blue').save(root / f'{name}.webp')
            post = {'id': 2, 'title': 'Janvier 2019', 'pub_date_str': '2019-02-01',
                    'path_md': 'journal.md', 'source_path': str(root / 'journal.md'),
                    'canonical': 'https://example.test/journal/',
                    'content': '<h2>Samedi 5</h2><p>Introduction.</p>'
                               '<p><img src="portrait.webp" alt="Une longue légende ' + 'dans le paysage ' * 35 + '"></p>'
                               '<p><img src="second.webp" alt="Deuxième"></p><p><img src="landscape.webp" alt="Troisième"></p>'
                               '<h2>Vendredi 11</h2><p>Le texte reprend.</p>'}
            with pdfium.PdfDocument(self.render_standalone_montages([post], root)) as pdf:
                pictures = [(index, self.visible_image_bounds(image)) for index in range(len(pdf))
                            for image in pdf[index].get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])]
                self.assertEqual(len(pictures), 3)
                montage = pictures
                self.assertEqual(len({index for index, _ in montage}), 1)
                index = montage[0][0]
                margin = 22 if (index + 1) % 2 else 16
                left, right, hero = [bounds for _, bounds in montage]
                self.assertLessEqual(left[2] * 25.4 / 72, margin + (209.55 - 22 - 16 - 6) / 2 + .2)
                self.assertGreaterEqual(right[0] * 25.4 / 72, margin + (209.55 - 22 - 16 + 6) / 2 - .2)
                self.assertLess((hero[2] - hero[0]) * 25.4 / 72, 209.55 - 22 - 16 - .2)
                page = pdf[index]
                textpage = page.get_textpage()
                self.assertIn('Une longue légende', textpage.get_text_range())
                for char in range(textpage.count_chars()):
                    if not textpage.get_text_range(char, 1).strip():
                        continue
                    x1, low, x2, high = textpage.get_charbox(char)
                    self.assertGreaterEqual(low * 25.4 / 72, 16 - .2)
                    for _, image in montage:
                        self.assertFalse(x1 < image[2] - .1 and x2 > image[0] + .1
                                         and low < image[3] - .1 and high > image[1] + .1)
                textpage.close()
                page.close()

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_column_photos_after_a_wide_montage_never_extend_into_the_footer(self):
        import pypdfium2 as pdfium

        for count in (6, 7):
            with self.subTest(count=count), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                Image.new('RGB', (480, 360), 'blue').save(root / 'photo.webp')
                content = '<h2>Journée 1</h2><p>Introduction.</p>'
                for day in range(2, 2 + count):
                    content += f'<h2>Journée {day}</h2><p><img src="photo.webp" alt="Photo {day}"></p>'
                content += '<h2>Journée 20</h2><p>Le texte reprend après toutes les photos.</p>'
                post = {'id': 1, 'title': 'Janvier 2019', 'pub_date_str': '2019-02-01',
                        'path_md': 'journal.md', 'source_path': str(root / 'journal.md'),
                        'canonical': 'https://example.test/journal/', 'content': content}
                _, pagination = pdf_export.export_pdf([post], root / 'bounds.pdf', {'layout': 'carnet'}, build_dir=root / 'tex')
                with pdfium.PdfDocument(root / 'bounds.pdf') as pdf:
                    pictures = [(index, self.visible_image_bounds(image)) for index in range(len(pdf))
                                for image in pdf[index].get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])]
                    self.assertEqual(len(pictures), count)
                    for index, bounds in pictures:
                        left, low, right, high = (value * 25.4 / 72 for value in bounds)
                        margin = 22 if (index + 1) % 2 else 16
                        self.assertGreaterEqual(left, margin - .2)
                        self.assertLessEqual(right, margin + 209.55 - 22 - 16 + .2)
                        self.assertGreaterEqual(low, 16 + 10 - .2)
                        self.assertLessEqual(high, 279.4 - 22 + .2)
                        self.assertLessEqual(index + 1, pagination[1]['end'])
                    texts = []
                    for index in range(len(pdf)):
                        page = pdf[index]
                        textpage = page.get_textpage()
                        texts.append(textpage.get_text_range())
                        for char in range(textpage.count_chars()):
                            if not textpage.get_text_range(char, 1).strip():
                                continue
                            low = textpage.get_charbox(char)[1] * 25.4 / 72
                            self.assertGreaterEqual(low, 16 - .2)
                            if pagination[1]['start'] <= index + 1 <= pagination[1]['end'] and low >= 19.5:
                                self.assertGreaterEqual(low, 16 + 10 - .2)
                        textpage.close()
                        page.close()
                    text = ''.join(texts)
                    for day in range(2, 2 + count):
                        self.assertIn(f'{day} janvier 2019 — Photo {day}', text)
                    self.assertIn('Le texte reprend après toutes les photos.', text)

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_different_image_formats_stay_in_sequence(self):
        import pypdfium2 as pdfium

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            Image.new('RGB', (300, 500), 'blue').save(root / 'portrait.webp')
            Image.new('RGB', (600, 350), 'orange').save(root / 'landscape.webp')
            post = {'id': 1, 'title': 'Janvier 1999', 'pub_date_str': '1999-02-01',
                    'path_md': 'journal.md', 'source_path': str(root / 'journal.md'),
                    'canonical': 'https://example.test/journal/',
                    'content': '<h2>Dimanche 24</h2><p>Le texte précède les dessins.</p>'
                               '<p><img src="portrait.webp" alt="Gribouillage"></p>'
                               '<p><img src="landscape.webp" alt="Café français"></p>'
                               '<p>La suite du récit.</p>'}
            _, articles = pdf_export.prepare_document([post], 'carnet', root / 'images')
            latex = '\n'.join(block['c'][1] for block in articles[0] if block['t'] == 'RawBlock')
            self.assertNotIn('\\ArchivePhotoLayout{', latex)
            self.assertEqual(latex.count('\\ArchiveColumnPhotos'), 2)
            pdf_export.export_pdf([post], root / 'drawings.pdf', {'layout': 'carnet'}, build_dir=root / 'tex')
            with pdfium.PdfDocument(root / 'drawings.pdf') as pdf:
                pictures = [(index, self.visible_image_bounds(image)) for index in range(len(pdf))
                            for image in pdf[index].get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])]
                self.assertEqual(len(pictures), 2)
                for (_, bounds), ratio in zip(pictures, (300 / 500, 600 / 350)):
                    self.assertAlmostEqual((bounds[2] - bounds[0]) / (bounds[3] - bounds[1]), ratio, delta=.002)
                    self.assertAlmostEqual((bounds[2] - bounds[0]) * 25.4 / 72, (209.55 - 22 - 16 - 6) / 2, delta=.2)

    @unittest.skipUnless(shutil.which('pandoc'), 'Pandoc requis')
    def test_photo_grouping_does_not_depend_on_the_day(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            Image.new('RGB', (480, 320), 'blue').save(root / 'photo.webp')
            for other_day in ('', '<h2>Dimanche 2</h2>'):
                with self.subTest(other_day=bool(other_day)):
                    post = {'id': 1, 'title': 'Janvier 2020', 'pub_date_str': '2020-02-01',
                            'path_md': 'journal.md', 'source_path': str(root / 'journal.md'),
                            'canonical': 'https://example.test/journal/',
                            'content': '<h2>Mercredi 1er</h2><p>Le texte précède les photos.</p>'
                                       '<p><img src="photo.webp" alt="Première"></p>' + other_day
                                       + '<p><img src="photo.webp" alt="Deuxième"></p><h2>Lundi 3</h2><p>Le texte reprend.</p>'}
                    _, articles = pdf_export.prepare_document([post], 'carnet', root / 'images')
                    layouts = [block for block in articles[0] if block['t'] == 'RawBlock'
                               and block['c'][1].startswith('\\ArchivePhotoLayout{')]
                    self.assertEqual(len(layouts), 1)

    def test_photo_sheets_use_balanced_rows_up_to_nine_images(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            paths = []
            for index in range(9):
                path = root / f'{index}.png'
                Image.new('RGB', (480, 320), 'blue').save(path)
                paths.append(path)
            for count, expected in ((4, [2, 2]), (5, [2, 1, 2]), (6, [3, 3]), (7, [2, 3, 2]), (8, [3, 2, 3]), (9, [3, 3, 3])):
                with self.subTest(count=count):
                    records = [({'t': 'Image', 'c': [['', [], []], [], [str(path), '']]}, '') for path in paths[:count]]
                    rows = pdf_export.pdf_carnet.photo_rows(records, True)
                    self.assertEqual([len(row) for row in rows], expected)
                    self.assertEqual(sorted(image['c'][2][0] for row in rows for image, _ in row),
                                     sorted(str(path) for path in paths[:count]))
            for index, path in enumerate(paths):
                Image.new('RGB', (200 + index * 75, 500), 'blue').save(path)
            records = [({'t': 'Image', 'c': [['', [], []], [], [str(path), '']]}, '') for path in paths[:8]]
            rows = pdf_export.pdf_carnet.photo_rows(records, True)
            self.assertIsNotNone(rows)
            self.assertEqual([len(row) for row in rows], [3, 2, 3])

    def test_sheet_trial_uses_spare_room_from_end_of_month_not_sheet_page(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image = root / 'photo.png'
            Image.new('RGB', (480, 320)).save(image)
            records = [({'c': [[f'10-{i}', [], []], [], [str(image), '']]}, '') for i in range(6)]
            sheet = pdf_export.pdf_carnet.PhotoSheet(records)
            aux = root / 'archive.aux'
            pages = {10: {'start': 5, 'end': 9}}
            labels = ''.join(f'\\newlabel{{archive-photo-{i}}}{{{{80}}{{7}}}}\n' for i in sheet.ids)
            seven = pdf_export.pdf_carnet.PhotoSheet(records + [({'c': [['10-6', [], []], [], [str(image), '']]}, '')])
            for room_page, room, enlarge in ((7, 200, False), (9, 40, False), (9, 200, True)):
                aux.write_text(labels + r'\newlabel{archive-photo-10-6}{{80}{7}}' + f'\\newlabel{{archive-room-10}}{{{{{room}}}{{{room_page}}}}}')
                self.assertEqual(bool(pdf_export.pdf_carnet.sheet_trials([seven], aux, pages)), enlarge)
                trials = pdf_export.pdf_carnet.sheet_trials([sheet], aux, pages)
                self.assertIn(10, trials)
                self.assertEqual(pdf_export.pdf_carnet.sheet_trials([sheet, sheet], aux, pages, {1})[10][0], 0)
                if enlarge:
                    _, alternative = trials[10]
                    self.assertEqual(alternative.ids, sheet.ids)
                    self.assertEqual(alternative['c'][1].count(r'\noindent\makebox'), 2)
                    for rows in ((2,), (1, 1)):
                        split = sheet.split_four_two(3, rows)['c'][1]
                        first, second = split.split(r'\ArchiveSheetFromPage{3}')
                        self.assertEqual(first.count(r'\noindent\makebox'), 2)
                        self.assertEqual(second.count(r'\noindent\makebox'), len(rows))
                        for n, identifier in enumerate(sheet.ids):
                            marker = rf'\ArchiveMontageImage{{{identifier}}}'
                            self.assertEqual((first.count(marker), second.count(marker)), (int(n < 4), int(n >= 4)))

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_six_photos_fill_a_page_before_the_last_spread(self):
        import pypdfium2 as pdfium

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            Image.new('RGB', (480, 480), 'blue').save(root / 'photo.webp')
            post = dict(id=2, title='Mars 2020', pub_date_str='2020-04-01',
                        source_path=str(root / 'm.md'), path_md='m.md', canonical='https://example.test/',
                        content='<h2>Dimanche 1</h2>' + '<p>Avant.</p>' * 130
                        + ''.join(f'<p><img src="photo.webp" alt="Photo {n}"></p>' for n in range(6))
                        + '<p>Après.</p>' * 130)
            _, pages = pdf_export.export_pdf([post], root / 'month.pdf', {'layout': 'carnet'}, build_dir=root / 'tex')
            start, end = pages[2]['start'], pages[2]['end']
            self.assertEqual(end - start + 1, 4)
            with pdfium.PdfDocument(root / 'month.pdf') as pdf:
                page = pdf[start]
                boxes = [self.visible_image_bounds(i) for i in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])]
                self.assertEqual(len(boxes), 6)
                self.assertGreater(max(b[3] for b in boxes) - min(b[1] for b in boxes), .77 * page.get_height())
                captions = page.get_textpage().get_text_range()
                for n in range(6):
                    self.assertIn(f'Photo {n}', captions)
                self.assertNotIn('Avant.', captions)
                self.assertNotIn('Après.', captions)
                text = ''.join(pdf[i].get_textpage().get_text_range() for i in range(start - 1, end))
                self.assertEqual((text.count('Avant.'), text.count('Après.')), (130, 130))

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_penultimate_sheet_uses_full_height_without_extending_month(self):
        import pypdfium2 as pdfium

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            Image.new('RGB', (640, 480), 'blue').save(root / 'a.webp')
            post = dict(id=9, title='Mars 2020', pub_date_str='2020-04-01', source_path=str(root / 'm.md'),
                        path_md='m.md', canonical='https://example.test/', content='<h2>Dimanche 1</h2>'
                        + '<p>Le texte avance.</p>' * 108
                        + ''.join(f'<p><img src="a.webp" alt="Image {i}"></p>' for i in range(9))
                        + '<p>Fin de chapitre.</p>' * 42)
            _, pages = pdf_export.export_pdf([post], root / 'm.pdf', {'layout': 'carnet'}, build_dir=root / 'tex')
            start, end = pages[9]['start'], pages[9]['end']
            self.assertEqual(end - start + 1, 3)
            with pdfium.PdfDocument(root / 'm.pdf') as pdf:
                page = pdf[end - 2]
                images = [self.visible_image_bounds(im) for im in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])]
                self.assertEqual(len(images), 9)
                height = max(b[3] for b in images) - min(b[1] for b in images)
                self.assertGreater(height, page.get_height() * .77)
                text = ''.join(pdf[i].get_textpage().get_text_range() for i in range(start - 1, end))
                for i in range(9):
                    self.assertEqual(text.count(f'Image {i}'), 1)
                self.assertEqual(text.count('Le texte avance.'), 108)
                self.assertEqual(text.count('Fin de chapitre.'), 42)

    @unittest.skipUnless(shutil.which('pandoc'), 'Pandoc requis')
    def test_a_separator_splits_consecutive_photo_runs_without_a_rule_after_photos(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            Image.new('RGB', (480, 320), 'blue').save(root / 'photo.webp')
            pair = '<p><img src="photo.webp" alt="Matin"><img src="photo.webp" alt="Soir"></p>'
            post = {'id': 1, 'title': 'Janvier 2020', 'pub_date_str': '2020-02-01',
                    'path_md': 'journal.md', 'source_path': str(root / 'journal.md'),
                    'canonical': 'https://example.test/journal/',
                    'content': '<h2>Mercredi 1er</h2><p>Le récit commence.</p>' + pair + '<hr>' + pair}
            _, articles = pdf_export.prepare_document([post], 'carnet', root / 'images')
            blocks = [block['c'][1] for block in articles[0] if block['t'] == 'RawBlock']
            layouts = [index for index, block in enumerate(blocks) if block.startswith(r'\ArchivePhotoLayout{')]
            self.assertEqual(len(layouts), 2)
            self.assertNotIn(r'\ArchiveSeparator', blocks)

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_carnet_omits_rules_after_images_and_preserves_rules_after_text(self):
        import pypdfium2 as pdfium

        for inline in (False, True):
            with self.subTest(inline=inline), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                Image.new('RGB', (480, 320), 'blue').save(root / 'photo.webp')
                picture = '<p>' + ('Du texte avec la photo. ' if inline else '') + '<img src="photo.webp" alt="Matin"></p>'
                post = {'id': 1, 'title': 'Janvier 2020', 'pub_date_str': '2020-02-01',
                        'path_md': 'journal.md', 'source_path': str(root / 'journal.md'),
                        'canonical': 'https://example.test/journal/',
                        'content': '<h2>Mercredi 1er</h2><p>Le récit commence.</p>' + picture
                                   + '<hr><p>REPEREAVANT Le récit continue.</p><hr><p>REPEREAPRES La fin.</p>'}
                _, articles = pdf_export.prepare_document([post], 'carnet', root / 'images')
                self.assertEqual(sum(block == pdf_export.pdf_carnet.raw(r'\ArchiveSeparator') for block in articles[0]), 1)
                pdf_export.export_pdf([post], root / 'rules.pdf', {'layout': 'carnet'}, build_dir=root / 'tex')
                pictures, rules, text = 0, 0, ''
                with pdfium.PdfDocument(root / 'rules.pdf') as pdf:
                    for index in range(len(pdf)):
                        page = pdf[index]
                        pictures += sum(1 for _ in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE]))
                        rules += len(self.horizontal_rules(page))
                        tp = page.get_textpage()
                        text += tp.get_text_range()
                        tp.close()
                        page.close()
                self.assertEqual(pictures, 1)
                self.assertEqual(rules, 2)  # Le mois et le separateur apres le texte.
                self.assertIn('REPEREAVANT', text)
                self.assertIn('REPEREAPRES', text)

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_a_photo_pair_does_not_split_the_middle_of_the_columns(self):
        import pypdfium2 as pdfium

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            Image.new('RGB', (480, 320), 'blue').save(root / 'photo.webp')
            post = {'id': 1, 'title': 'Janvier 2020', 'pub_date_str': '2020-02-01',
                    'path_md': 'journal.md', 'source_path': str(root / 'journal.md'),
                    'canonical': 'https://example.test/journal/',
                    'content': '<h2>Mercredi 1er</h2><p>' + 'Le récit continue dans les colonnes avec le voyage. ' * 20
                               + '</p><p><img src="photo.webp" alt="Première"></p>'
                                 '<p><img src="photo.webp" alt="Deuxième"></p>'
                                 '<h2>Jeudi 2</h2><p>Le texte reste dans le flux normal.</p>'}
            pdf_export.export_pdf([post], root / 'columns.pdf', {'layout': 'carnet'}, build_dir=root / 'tex')
            with pdfium.PdfDocument(root / 'columns.pdf') as pdf:
                pictures = [(index, self.visible_image_bounds(image)) for index in range(len(pdf))
                            for image in pdf[index].get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])]
                self.assertEqual(len(pictures), 2)
                self.assertEqual(pictures[0][0], pictures[1][0])
                first, second = [bounds for _, bounds in pictures]
                self.assertLess(first[0], second[0])
                self.assertGreater(second[3] - first[3], 10)

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_incomplete_sheets_collect_photos_from_neighboring_pages(self):
        import pypdfium2 as pdfium

        for count, expected in ((6, [8]), (14, [6, 8, 2])):
            with self.subTest(count=count), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                Image.new('RGB', (480, 360), 'blue').save(root / 'photo.webp')
                pictures = lambda start, end: ''.join(f'<p><img src="photo.webp" alt="Photo {number:02d}"></p>' for number in range(start, end))
                post = {'id': 1, 'title': 'Avril 2015', 'pub_date_str': '2015-05-01',
                        'path_md': 'journal.md', 'source_path': str(root / 'journal.md'),
                        'canonical': 'https://example.test/journal/',
                        'content': '<h2>Mercredi 15</h2><p>INTRO Le récit commence.</p>' + pictures(0, count)
                                   + '<h2>Jeudi 16</h2><p>PASSAGE ' + 'voyage ' * 550 + '</p>'
                                   + pictures(count, count + 2) + '<p>REPRISE Le récit continue.</p>'}
                pdf_export.export_pdf([post], root / 'nearby.pdf', {'layout': 'carnet'}, build_dir=root / 'tex')
                counts, text = [], ''
                with pdfium.PdfDocument(root / 'nearby.pdf') as pdf:
                    for index in range(len(pdf)):
                        page = pdf[index]
                        images = [self.visible_image_bounds(image) for image in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])]
                        if images:
                            counts.append(len(images))
                        tp = page.get_textpage()
                        text += tp.get_text_range()
                        for image in images:
                            self.assertGreaterEqual(image[1] * 25.4 / 72, 26 - .2)
                            for char in range(tp.count_chars()):
                                if tp.get_text_range(char, 1).strip():
                                    box = tp.get_charbox(char)
                                    self.assertFalse(box[0] < image[2] - .1 and box[2] > image[0] + .1
                                                     and box[1] < image[3] - .1 and box[3] > image[1] + .1)
                        tp.close()
                        page.close()
                self.assertEqual(counts, expected)
                for number in range(count + 2):
                    date = '15' if number < count else '16'
                    self.assertEqual(text.count(f'{date} avril 2015 — Photo {number:02d}'), 1)
                for label in ('INTRO', 'PASSAGE', 'REPRISE'):
                    self.assertEqual(text.count(label), 1)
                self.assertLess(text.index('INTRO'), text.index('PASSAGE'))
                self.assertLess(text.index('PASSAGE'), text.index('REPRISE'))

    def test_reflowed_sheet_can_pick_up_one_new_neighbor_in_its_month(self):
        c = pdf_export.pdf_carnet
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'photo.png'
            Image.new('RGB', (80, 60)).save(path)
            def record(identifier):
                return ({'c': [[identifier, [], []], [], [str(path), '']]}, '')
            sheet = c.PhotoSheet([record(f'3-{n}') for n in range(8)])
            blocks = [sheet] + [c.ColumnPhoto(record(i), c.raw('')) for i in ('3-8', '4-0', '3-9')]
            pages = dict.fromkeys(sheet.ids, 66) | {'3-8': 67, '4-0': 66, '3-9': 69}
            self.assertEqual(c.sheet_neighbors(blocks, {3: (0, sheet)}, pages), {3: (1, 1, '3-8')})

    def test_photo_plan_uses_only_same_or_neighboring_pages_within_each_month(self):
        with tempfile.TemporaryDirectory() as directory:
            aux = Path(directory) / 'archive.aux'
            frames = [[pdf_export.pdf_carnet.raw('\\ArchivePhotoSheet{' + ''.join(
                f'\\ArchiveMontageImage{{1-{number}}}{{photo.jpg}}' for number in indices) + '}')
                for indices in (range(8), range(8, 14))]]
            for tail_page, nearby_pages, other_month, extra, merge in (
                    (8, (7, 7), False, False, True), (7, (8, 8), False, False, True),
                    (7, (6, 8), False, False, True), (7, (9, 9), False, False, False),
                    (7, (8, 8), True, False, False), (7, (8, 8), False, True, True)):
                with self.subTest(tail_page=tail_page, nearby_pages=nearby_pages, other_month=other_month, extra=extra):
                    pages = {f'1-{number}': 5 for number in range(8)}
                    pages.update((f'1-{number}', tail_page) for number in range(8, 14))
                    pages.update((f'{2 if other_month else 1}-{number}', page) for number, page in zip((14, 15), nearby_pages))
                    if extra:
                        pages['1-16'] = nearby_pages[-1]
                    aux.write_text(''.join(f'\\newlabel{{archive-photo-{identifier}}}{{{{}}{{{page}}}{{}}{{}}{{}}}}\n'
                                           for identifier, page in pages.items()))
                    plan = pdf_export.pdf_carnet.photo_plan(aux, frames)
                    expected = tuple(f'1-{number}' for number in range(8, 17 if extra else 16))
                    self.assertEqual(plan, {identifier: expected for identifier in expected} if merge else {})

    def test_eight_photo_sheet_absorbs_only_a_nearby_ninth_in_the_same_month(self):
        with tempfile.TemporaryDirectory() as directory:
            aux = Path(directory) / 'archive.aux'
            frame = tuple(f'1-{number}' for number in range(8))
            articles = [[pdf_export.pdf_carnet.raw('\\ArchivePhotoSheet{' + ''.join(
                f'\\ArchiveMontageImage{{{identifier}}}{{photo.jpg}}' for identifier in frame) + '}')]]
            for page, month in ((6, 1), (7, 1), (8, 1), (9, 1), (7, 2)):
                with self.subTest(page=page, month=month):
                    ninth = f'{month}-8'
                    pages = {identifier: 7 for identifier in frame} | {ninth: page}
                    aux.write_text(''.join(f'\\newlabel{{archive-photo-{identifier}}}{{{{}}{{{number}}}{{}}{{}}{{}}}}\n'
                                           for identifier, number in pages.items()))
                    group = (*frame, ninth)
                    expected = {identifier: group for identifier in group} if month == 1 and abs(page - 7) <= 1 else {}
                    self.assertEqual(pdf_export.pdf_carnet.photo_plan(aux, articles), expected)

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_two_trailing_column_photos_expand_as_a_centered_stack(self):
        import pypdfium2 as pdfium

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, height in [('a', 270), ('b', 320)]:
                Image.new('RGB', (480, height)).save(root / f'{name}.png')
            post = dict(id=1, title='Septembre 2016', pub_date_str='2016-10-01', path_md='m.md',
                        source_path=str(root / 'm.md'), canonical='https://example.test/',
                        content='<h2>Mercredi 28</h2><p>Le récit commence.</p>'
                                '<p><img src="a.png" alt="Bouzigues"></p><p><img src="b.png" alt="Agaves"></p>')
            _, pages = pdf_export.export_pdf([post], root / 'pair.pdf', {'layout': 'carnet'}, build_dir=root / 'tex')
            self.assertEqual(pages[1]['start'], pages[1]['end'])
            with pdfium.PdfDocument(root / 'pair.pdf') as pdf:
                page = pdf[pages[1]['end'] - 1]
                first, second = [self.visible_image_bounds(im) for im in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])]
                for left, _, right, _ in (first, second):
                    self.assertGreater((right - left) * 25.4 / 72, (209.55 - 22 - 16 - 6) / 2)
                    self.assertAlmostEqual((right + left) / 2 * 25.4 / 72, (209.55 + 22 - 16) / 2, delta=.2)
                self.assertLess(second[3], first[1])
                for caption in ('Bouzigues', 'Agaves'):
                    self.assertEqual(page.get_textpage().get_text_range().count(caption), 1)

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_text_keeps_photo_series_separate_when_the_final_columns_balance(self):
        import pypdfium2 as pdfium

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            Image.new('RGB', (480, 320), 'blue').save(root / 'photo.webp')
            post = {'id': 1, 'title': 'Février 2019', 'pub_date_str': '2019-03-01',
                    'path_md': 'journal.md', 'source_path': str(root / 'journal.md'),
                    'canonical': 'https://example.test/journal/',
                    'content': '<h2>Dimanche 10</h2><p>Le récit commence.</p>'
                               '<p><img src="photo.webp" alt="Photo 1"></p><p><img src="photo.webp" alt="Photo 2"></p>'
                               '<p>Un passage entre les deux séries.</p>'
                               '<p><img src="photo.webp" alt="Photo 3"></p><p><img src="photo.webp" alt="Photo 4"></p>'
                               '<p>La suite du récit.</p>'}
            document, articles = pdf_export.prepare_document([post], 'carnet', root / 'images')
            layouts = [block['c'][1] for block in articles[0] if block['t'] == 'RawBlock'
                       and block['c'][1].startswith('\\ArchivePhotoLayout{')]
            self.assertEqual(len(layouts), 2)
            self.assertIn('Photo 1', layouts[0])
            self.assertIn('Photo 2', layouts[0])
            self.assertNotIn('Photo 3', layouts[0])
            self.assertIn('Photo 3', layouts[1])
            self.assertIn('Photo 4', layouts[1])
            pdf_export.export_pdf([post], root / 'sequences.pdf', {'layout': 'carnet'}, build_dir=root / 'tex')
            with pdfium.PdfDocument(root / 'sequences.pdf') as pdf:
                pictures = [(index, self.visible_image_bounds(image)) for index in range(len(pdf))
                            for image in pdf[index].get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])]
                self.assertEqual(len(pictures), 4)
                self.assertEqual(pictures[0][0], pictures[2][0])
                for _, bounds in pictures:
                    self.assertAlmostEqual((bounds[2] - bounds[0]) * 25.4 / 72,
                                           (209.55 - 22 - 16 - 6) / 2, delta=.2)
                    self.assertTrue(abs(bounds[0] * 25.4 / 72 - 22) < .2
                                    or abs(bounds[0] * 25.4 / 72 - (22 + (209.55 - 22 - 16 + 6) / 2)) < .2)
                page = pdf[pictures[0][0]]
                textpage = page.get_textpage()
                passage = textpage.search('Un passage entre').get_next()
                self.assertIsNotNone(passage)
                self.assertEqual(textpage.get_text_range().count('Un passage entre'), 1)
                self.assertEqual(textpage.get_text_range().count('La suite du récit.'), 1)
                for number in range(1, 5):
                    caption = textpage.search(f'10 février 2019 — Photo {number}').get_next()
                    self.assertIsNotNone(caption)
                    glyphs = [textpage.get_charbox(char) for char in range(caption[0], sum(caption))]
                    center = (min(box[0] for box in glyphs) + max(box[2] for box in glyphs)) / 2
                    self.assertTrue(any(abs(center - (box[0] + box[2]) / 2) < 1.5
                                        and max(glyph[3] for glyph in glyphs) < box[1]
                                        and box[1] - min(glyph[1] for glyph in glyphs) < 13.5
                                        for _, box in pictures))
                for char in range(textpage.count_chars()):
                    if textpage.get_text_range(char, 1).strip():
                        box = textpage.get_charbox(char)
                        for _, image in pictures:
                            self.assertFalse(box[0] < image[2] - .1 and box[2] > image[0] + .1
                                             and box[1] < image[3] - .1 and box[3] > image[1] + .1)
                textpage.close()
                page.close()

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_linear_photos_remain_in_balanced_columns_at_the_end_of_the_month(self):
        import pypdfium2 as pdfium

        for count in (3, 4):
            with self.subTest(count=count), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                Image.new('RGB', (480, 320), 'blue').save(root / 'photo.webp')
                content = '<h2>Dimanche 10</h2><p>' + 'Le récit continue dans les colonnes avec le voyage. ' * 20 + '</p>'
                for day in range(11, 11 + count):
                    content += f'<h2>Journée {day}</h2><p><img src="photo.webp" alt="Spring Photo {day}"></p>'
                content += '<h2>Journée 16</h2><p>Le texte reprend après les images.</p>'
                post = {'id': 1, 'title': 'Février 2019', 'pub_date_str': '2019-03-01',
                        'path_md': 'journal.md', 'source_path': str(root / 'journal.md'),
                        'canonical': 'https://example.test/journal/', 'content': content}
                _, pagination = pdf_export.export_pdf([post], root / 'fill.pdf', {'layout': 'carnet'}, build_dir=root / 'tex')
                with pdfium.PdfDocument(root / 'fill.pdf') as pdf:
                    pictures = [(index, self.visible_image_bounds(image)) for index in range(len(pdf))
                                for image in pdf[index].get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])]
                    self.assertEqual(len(pictures), count)
                    self.assertEqual(pictures[0][0] + 1, pagination[1]['start'])
                    first = pictures[0][1]
                    self.assertLess(first[0] * 25.4 / 72, 100)
                    self.assertGreaterEqual(first[1] * 25.4 / 72, 26 - .2)
                    self.assertGreaterEqual(sum(index == pictures[0][0] for index, _ in pictures), 2)
                    for index, image in pictures:
                        self.assertLessEqual((image[2] - image[0]) * 25.4 / 72, (209.55 - 22 - 16 - 6) / 2 + .2)
                        self.assertGreaterEqual(image[1] * 25.4 / 72, 26 - .2)
                        page = pdf[index]
                        textpage = page.get_textpage()
                        for char in range(textpage.count_chars()):
                            if textpage.get_text_range(char, 1).strip():
                                left, low, right, high = textpage.get_charbox(char)
                                self.assertFalse(left < image[2] - .1 and right > image[0] + .1
                                                 and low < image[3] - .1 and high > image[1] + .1)
                        textpage.close()
                        page.close()
                    last_page = pdf[pagination[1]['end'] - 1]
                    tp = last_page.get_textpage()
                    title = tp.search('Journée 16').get_next()
                    paragraph = tp.search('Le texte reprend après les images.').get_next()
                    self.assertIsNotNone(title)
                    self.assertIsNotNone(paragraph)
                    title_box, paragraph_box = tp.get_charbox(title[0]), tp.get_charbox(paragraph[0])
                    self.assertEqual(title_box[0] > last_page.get_width() / 2,
                                     paragraph_box[0] > last_page.get_width() / 2)
                    self.assertGreater(title_box[1], paragraph_box[3])
                    tp.close()
                    last_page.close()

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_alternate_five_photo_sheet_fills_outer_pairs_first(self):
        import pypdfium2 as pdfium

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            Image.new('RGB', (480, 480), 'blue').save(root / 'photo.webp')
            posts = [dict(id=n, title=month + ' 2019', pub_date_str='2019-04-01',
                          path_md='journal.md', source_path=str(root / 'journal.md'),
                          canonical='https://example.test/', content='<h2>Jour 1</h2><p>Début.</p>'
                          + ''.join(f'<p><img src="photo.webp" alt="Photo {i}"></p>' for i in range(5)))
                     for n, month in enumerate(('Janvier', 'Février', 'Mars'), 1)]
            pdf_export.export_pdf(posts, root / 'five.pdf', {'layout': 'carnet'}, build_dir=root / 'tex')
            with pdfium.PdfDocument(root / 'five.pdf') as pdf:
                widths = []
                for page in pdf:
                    boxes = [self.visible_image_bounds(im) for im in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])]
                    if boxes:
                        self.assertEqual(len(boxes), 5)
                        widths.append([(b[2] - b[0]) * 25.4 / 72 for b in boxes])
                        for i in range(5):
                            self.assertIn(f'Photo {i}', page.get_textpage().get_text_range())
                self.assertEqual(len(widths), 3)
                for i in (0, 1, 3, 4):
                    self.assertAlmostEqual(widths[0][i] / widths[0][2],
                                           (209.55 - 22 - 16 - 6) / (2 * (209.55 - 22 - 16)), delta=.001)
                    for paired in widths[1:]:
                        self.assertAlmostEqual(paired[i], (209.55 - 22 - 16 - 6) / 2, delta=.2)
                        self.assertLess(widths[0][i], paired[i])
                        self.assertLess(paired[2], widths[0][2])

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_five_photos_keep_a_two_one_two_full_page_composition(self):
        import pypdfium2 as pdfium

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            Image.new('RGB', (480, 320), 'blue').save(root / 'photo.webp')
            content = '<h2>Samedi 5</h2><p>Introduction.</p>'
            for day in range(6, 11):
                content += f'<h2>Journée {day}</h2><p><img src="photo.webp" alt="Photo {day}"></p>'
            content += '<h2>Vendredi 11</h2><p>Le récit reprend.</p>'
            post = {'id': 1, 'title': 'Janvier 2019', 'pub_date_str': '2019-02-01',
                    'path_md': 'journal.md', 'source_path': str(root / 'journal.md'),
                    'canonical': 'https://example.test/journal/', 'content': content}
            pdf_export.export_pdf([post], root / 'five.pdf', {'layout': 'carnet'}, build_dir=root / 'tex')
            with pdfium.PdfDocument(root / 'five.pdf') as pdf:
                pictures = [(index, self.visible_image_bounds(image)) for index in range(len(pdf))
                            for image in pdf[index].get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])]
                self.assertEqual(len(pictures), 5)
                montage = pictures
                self.assertEqual(len({index for index, _ in montage}), 1)
                boxes = [bounds for _, bounds in montage]
                self.assertAlmostEqual(boxes[0][3], boxes[1][3], delta=.2)
                self.assertAlmostEqual(boxes[3][3], boxes[4][3], delta=.2)
                self.assertGreater(min(boxes[0][1], boxes[1][1]), boxes[2][3])
                self.assertGreater(boxes[2][1], max(boxes[3][3], boxes[4][3]))
                hero_width = boxes[2][2] - boxes[2][0]
                self.assertLess(hero_width * 25.4 / 72, 209.55 - 22 - 16 - .2)
                for number in (0, 1, 3, 4):
                    self.assertAlmostEqual(boxes[number][2] - boxes[number][0],
                                           hero_width * (209.55 - 22 - 16 - 6) / (2 * (209.55 - 22 - 16)), delta=.2)
                left_margin = 22 if (montage[0][0] + 1) % 2 else 16
                for left, right in ((boxes[0], boxes[1]), (boxes[3], boxes[4])):
                    self.assertLessEqual(left[2] * 25.4 / 72, left_margin + (209.55 - 22 - 16 - 6) / 2 + .2)
                    self.assertGreaterEqual(right[0] * 25.4 / 72, left_margin + (209.55 - 22 - 16 + 6) / 2 - .2)
                self.assertGreater((max(box[3] for box in boxes) - min(box[1] for box in boxes)) * 25.4 / 72, 200)
                page = pdf[montage[0][0]]
                textpage = page.get_textpage()
                text = textpage.get_text_range()
                for day in range(6, 11):
                    self.assertIn(f'{day} janvier 2019 — Photo {day}', text)
                footer_top = 16
                content_bottom = float('inf')
                for char in range(textpage.count_chars()):
                    if textpage.get_text_range(char, 1).strip():
                        box = textpage.get_charbox(char)
                        low, high = box[1] * 25.4 / 72, box[3] * 25.4 / 72
                        self.assertGreaterEqual(low, 16 - .2)
                        if low < 19.5:
                            footer_top = max(footer_top, high)
                        else:
                            content_bottom = min(content_bottom, low)
                self.assertGreaterEqual(content_bottom - footer_top, 6)
                textpage.close()
                page.close()

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_short_sheet_uses_text_below_even_when_a_later_photo_remains(self):
        import pypdfium2 as pdfium

        for group_count, later_size in ((8, (480, 360)), (8, (800, 150)), (9, (480, 360))):
            with self.subTest(group_count=group_count, later_size=later_size), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                Image.new('RGB', (480, 360), 'blue').save(root / 'photo.webp')
                Image.new('RGB', later_size, 'orange').save(root / 'later.webp')
                post = {'id': 1, 'title': 'Avril 2015', 'pub_date_str': '2015-05-01',
                        'path_md': 'journal.md', 'source_path': str(root / 'journal.md'),
                        'canonical': 'https://example.test/journal/',
                        'content': '<h2>Mercredi 15</h2><p>INTRO ' + 'voyage ' * 350 + '</p>'
                                   + ''.join(f'<p><img src="photo.webp" alt="Photo {number}"></p>' for number in range(group_count))
                                   + '<h2>Jeudi 16</h2><p>AVANT ' + 'voyage ' * 100 + '</p>'
                                   + '<p><img src="later.webp" alt="Dernière photo"></p>'
                                   + '<p>APRES ' + 'voyage ' * 200 + '</p>'}
                _, pagination = pdf_export.export_pdf([post], root / 'filled.pdf', {'layout': 'carnet'}, build_dir=root / 'tex')
                counts, text, found = [], '', False
                with pdfium.PdfDocument(root / 'filled.pdf') as pdf:
                    for index in range(len(pdf)):
                        page = pdf[index]
                        images = [self.visible_image_bounds(image) for image in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])]
                        counts.append(len(images))
                        tp = page.get_textpage()
                        text += tp.get_text_range()
                        if len(images) in (8, 9):
                            found = True
                            body = [tp.get_charbox(char) for char in range(tp.count_chars())
                                    if tp.get_text_range(char, 1).strip()
                                    and abs(pdfium.raw.FPDFText_GetFontSize(tp.raw, char) - 11) < .02]
                            self.assertGreater(len(body), 100)
                            self.assertTrue(any(box[0] < page.get_width() / 2 for box in body))
                            self.assertTrue(any(box[2] > page.get_width() / 2 for box in body))
                            if index + 1 == pagination[1]['start']:
                                self.assertGreater(min(box[1] for box in body), max(image[3] for image in images))
                            else:
                                self.assertLess(max(box[3] for box in body), min(image[1] for image in images))
                        for image in images:
                            self.assertGreaterEqual(image[1] * 25.4 / 72, 26 - .2)
                            for char in range(tp.count_chars()):
                                if tp.get_text_range(char, 1).strip():
                                    box = tp.get_charbox(char)
                                    self.assertFalse(box[0] < image[2] - .1 and box[2] > image[0] + .1
                                                     and box[1] < image[3] - .1 and box[3] > image[1] + .1)
                        tp.close()
                        page.close()
                self.assertTrue(found)
                self.assertEqual(sum(counts), group_count + 1)
                self.assertLessEqual(max(counts), 9)
                if group_count == 8:
                    self.assertIn(9, counts)
                for label in ('INTRO', 'AVANT', 'APRES', 'Dernière photo'):
                    self.assertEqual(text.count(label), 1)

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_sheet_room_accepts_legal_column_line_shrink(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            post = {'id': 1, 'title': 'Novembre 2015', 'pub_date_str': '2015-12-01',
                    'path_md': 'journal.md', 'content': '<h2>Jeudi 25</h2><p>Le texte continue après la planche.</p>'}
            document, _ = pdf_export.prepare_document([post], 'carnet', root / 'images')
            column = (r'\nobreak\vskip4pt minus1pt' + '\n').join([r'\hbox{\vrule width0pt height6pt depth0pt}'] * 9)
            document['blocks'].append(pdf_export.pdf_carnet.raw(
                '\\makeatletter\n\\begingroup\n\\newbox\\ArchiveTestBody\n'
                '\\let\\ArchiveTextBox\\ArchiveTestBody\n\\topskip=0pt\n'
                '\\@colroom=100pt\\ArchiveRequiredSpace=20pt\n'
                '\\setbox\\ArchiveLayoutBox=\\hbox{}\n'
                '\\setbox\\partial@page=\\box\\voidb@x\n'
                '\\setbox\\ArchiveTestBody=\\vbox{\\offinterlineskip ' + column + '\n\\penalty-10000\n' + column + '}\n'
                '\\ArchiveCheckSheetRoom\n'
                '\\ifArchiveSheetFits\\typeout{CARNET-SHEET-SHRINK-FITS}\\else'
                '\\typeout{CARNET-SHEET-SHRINK-REJECTED}\\fi\n\\endgroup\\makeatother'))
            self.render_carnet_document(document, root)
            log = (root / 'tex/archive.log').read_text()
            self.assertIn('CARNET-SHEET-SHRINK-FITS', log)
            self.assertNotIn('CARNET-SHEET-SHRINK-REJECTED', log)

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_short_photo_sheets_share_their_page_with_text_instead_of_blank_space(self):
        import pypdfium2 as pdfium

        for count in (4, 6, 8):
            with self.subTest(count=count), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                Image.new('RGB', (480, 360), 'blue').save(root / 'photo.webp')
                post = {'id': 1, 'title': 'Janvier 2020', 'pub_date_str': '2020-02-01',
                        'path_md': 'journal.md', 'source_path': str(root / 'journal.md'),
                        'canonical': 'https://example.test/journal/',
                        'content': '<h2>Mercredi 1er</h2><p>' + 'Le récit continue dans les colonnes. ' * 180 + '</p>'
                                   + ''.join(f'<p><img src="photo.webp" alt="Photo {number}"></p>' for number in range(1, count + 1))
                                   + '<p>' + 'La suite du récit remplit la place disponible. ' * 180 + '</p>'}
                if count == 4:
                    _, articles = pdf_export.prepare_document([post], 'carnet', root / 'images')
                    sheets = [block for block in articles[0] if block['t'] == 'RawBlock'
                              and block['c'][1].startswith('\\ArchivePhotoSheet{')]
                    self.assertEqual(len(sheets), 1)
                _, pagination = pdf_export.export_pdf([post], root / 'shared.pdf', {'layout': 'carnet'}, build_dir=root / 'tex')
                image_pages = []
                with pdfium.PdfDocument(root / 'shared.pdf') as pdf:
                    for index in range(len(pdf)):
                        page = pdf[index]
                        pictures = [self.visible_image_bounds(image) for image in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])]
                        if pictures:
                            image_pages.append(index)
                            self.assertEqual(len(pictures), count)
                            if count == 4:
                                rows = sorted(pictures, key=lambda box: (-box[3], box[0]))
                                self.assertAlmostEqual(rows[0][3], rows[1][3], delta=.2)
                                self.assertAlmostEqual(rows[2][3], rows[3][3], delta=.2)
                                self.assertGreater(min(rows[0][1], rows[1][1]), max(rows[2][3], rows[3][3]))
                            tp = page.get_textpage()
                            if index + 1 == pagination[1]['start']:
                                intro = tp.search('Le récit continue').get_next()
                                self.assertIsNotNone(intro)
                                self.assertGreater(tp.get_charbox(intro[0])[1], max(box[3] for box in pictures))
                            body = [tp.get_charbox(char) for char in range(tp.count_chars())
                                    if tp.get_text_range(char, 1).strip()
                                    and abs(pdfium.raw.FPDFText_GetFontSize(tp.raw, char) - 11) < .02]
                            self.assertGreater(len(body), 100)
                            self.assertTrue(any(box[0] < page.get_width() / 2 for box in body))
                            self.assertTrue(any(box[0] > page.get_width() / 2 for box in body))
                            for box in body:
                                for picture in pictures:
                                    self.assertFalse(box[0] < picture[2] - .1 and box[2] > picture[0] + .1
                                                     and box[1] < picture[3] - .1 and box[3] > picture[1] + .1)
                            for number in range(1, count + 1):
                                self.assertIn(f'1 janvier 2020 — Photo {number}', tp.get_text_range())
                            tp.close()
                        page.close()
                self.assertEqual(len(image_pages), 1)

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_month_end_balances_the_last_two_text_columns(self):
        import pypdfium2 as pdfium

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            posts = [{'id': identifier, 'title': f'{month} 2020', 'pub_date_str': '2020-03-01',
                      'path_md': f'{identifier}.md', 'canonical': f'https://example.test/{identifier}/',
                      'content': '<h2>Mercredi 1er</h2>' + ''.join('<p>' + f'REPERE{identifier}-{number} '
                                 + 'Un récit dans les colonnes du carnet. ' * 4 + '</p>' for number in range(8))}
                     for identifier, month in ((1, 'Janvier'), (2, 'Février'))]
            _, pagination = pdf_export.export_pdf(posts, root / 'balanced.pdf', {'layout': 'carnet'}, build_dir=root / 'tex')
            with pdfium.PdfDocument(root / 'balanced.pdf') as pdf:
                for post in posts:
                    page = pdf[pagination[post['id']]['end'] - 1]
                    tp = page.get_textpage()
                    columns = [[], []]
                    for char in range(tp.count_chars()):
                        if tp.get_text_range(char, 1).strip() and abs(pdfium.raw.FPDFText_GetFontSize(tp.raw, char) - 11) < .02:
                            box = tp.get_charbox(char)
                            columns[int(box[0] > page.get_width() / 2)].append(box)
                    self.assertTrue(all(columns))
                    self.assertLessEqual(abs(min(box[1] for box in columns[0]) - min(box[1] for box in columns[1])), 13.5)
                    for number in range(8):
                        self.assertEqual(tp.get_text_range().count(f'REPERE{post["id"]}-{number}'), 1)
                    tp.close()
                    page.close()

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_pending_photo_sheets_are_flushed_before_the_next_month_even_after_a_page_break(self):
        import pypdfium2 as pdfium

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            Image.new('RGB', (480, 360), 'blue').save(root / 'photo.webp')
            posts = [{'id': identifier, 'title': f'{month} 2020', 'pub_date_str': '2020-03-01',
                      'path_md': f'{identifier}.md', 'source_path': str(root / f'{identifier}.md'),
                      'canonical': f'https://example.test/{identifier}/',
                      'content': '<h2>Mercredi 1er</h2><p>Le récit commence.</p>'
                                 + (''.join(f'<p><img src="photo.webp" alt="Photo {number}"></p>' for number in range(1, 10))
                                    if identifier == 1 else '<p>Le récit du mois suivant.</p>')}
                     for identifier, month in ((1, 'Janvier'), (2, 'Février'))]
            document, articles = pdf_export.prepare_document(posts, 'carnet', root / 'images')
            document['blocks'] = [*articles[0][:-1], pdf_export.pdf_carnet.raw(r'\ArchiveSpanColumns\clearpage'),
                                  articles[0][-1], *articles[1]]
            destination = self.render_carnet_document(document, root)
            _, pagination = pdf_export.read_pagination(root / 'tex/archive.archive')
            self.assertEqual(pagination[2]['start'], pagination[1]['end'] + 1)
            count = 0
            with pdfium.PdfDocument(destination) as pdf:
                for index in range(len(pdf)):
                    page = pdf[index]
                    images = list(page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE]))
                    count += len(images)
                    self.assertLessEqual(len(images), 9)
                    if images:
                        self.assertLess(index + 1, pagination[2]['start'])
                    page.close()
            self.assertEqual(count, 9)

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_photo_sheet_moves_before_unfinished_text_without_breaking_its_columns(self):
        import pypdfium2 as pdfium

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            Image.new('RGB', (480, 360), 'blue').save(root / 'photo.webp')
            before = '<h2>Mercredi 1er</h2><p>AVANT ' + 'Le récit continue dans les colonnes sans interruption. ' * 130 + '</p>'
            pictures = ''.join(f'<p><img src="photo.webp" alt="Photo {number}"></p>' for number in range(1, 6))
            after = '<p>APRES ' + 'La suite du récit remplit la place encore disponible. ' * 170 + '</p>'
            documents = []
            gallery_page, following_page = None, None
            for name, content in (('text', before + after), ('sheets', before + pictures + after)):
                post = {'id': 1, 'title': 'Janvier 2020', 'pub_date_str': '2020-02-01',
                        'path_md': 'journal.md', 'source_path': str(root / 'journal.md'),
                        'canonical': 'https://example.test/journal/', 'content': content}
                pdf_export.export_pdf([post], root / f'{name}.pdf', {'layout': 'carnet'}, build_dir=root / name)
                text_pages = []
                with pdfium.PdfDocument(root / f'{name}.pdf') as pdf:
                    for index in range(len(pdf)):
                        page = pdf[index]
                        tp = page.get_textpage()
                        images = list(page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE]))
                        glyphs = []
                        left_margin = (22 if (index + 1) % 2 else 16) * 72 / 25.4
                        for char in range(tp.count_chars()):
                            text = tp.get_text_range(char, 1)
                            if text.strip() and abs(pdfium.raw.FPDFText_GetFontSize(tp.raw, char) - 11) < .02:
                                box = tp.get_charbox(char)
                                glyphs.append((text, box[0] - left_margin, box[1]))
                        if glyphs:
                            text_pages.append(glyphs)
                        if images:
                            self.assertIsNone(gallery_page)
                            gallery_page = index + 1
                            self.assertEqual(len(images), 5)
                            self.assertEqual(glyphs, [])
                            for number in range(1, 6):
                                self.assertIn(f'1 janvier 2020 — Photo {number}', tp.get_text_range())
                        if name == 'sheets' and tp.search('APRES').get_next():
                            following_page = index + 1
                        tp.close()
                        page.close()
                documents.append(text_pages)
            self.assertIsNotNone(gallery_page)
            self.assertIsNotNone(following_page)
            self.assertLess(gallery_page, following_page)
            self.assertEqual(len(documents[0]), len(documents[1]))
            for original, with_sheets in zip(*documents, strict=True):
                self.assertEqual(''.join(glyph[0] for glyph in original), ''.join(glyph[0] for glyph in with_sheets))
                for first, second in zip(original, with_sheets, strict=True):
                    self.assertAlmostEqual(first[1], second[1], delta=.05)
                    self.assertAlmostEqual(first[2], second[2], delta=.05)

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_photo_sheets_keep_rows_captions_and_a_maximum_of_nine_per_page(self):
        import pypdfium2 as pdfium

        shapes = {5: [2, 1, 2], 6: [3, 3], 7: [2, 3, 2], 8: [3, 2, 3], 9: [3, 3, 3]}
        for count, page_counts in ((7, [7]), (8, [8]), (9, [9]), (13, [8, 5])):
            with self.subTest(count=count), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                Image.new('RGB', (480, 360), 'blue').save(root / 'photo.webp')
                post = {'id': 1, 'title': 'Janvier 2020', 'pub_date_str': '2020-02-01',
                        'path_md': 'journal.md', 'source_path': str(root / 'journal.md'),
                        'canonical': 'https://example.test/journal/',
                        'content': '<h2>Mercredi 1er</h2><p>Le récit commence.</p>'
                                   + ''.join(f'<p><img src="photo.webp" alt="Photo {number} FIN"></p>' for number in range(1, count + 1))
                                   + '<h2>Jeudi 2</h2><p>Le récit reprend.</p>'}
                pdf_export.export_pdf([post], root / 'sheets.pdf', {'layout': 'carnet'}, build_dir=root / 'tex')
                groups = {}
                with pdfium.PdfDocument(root / 'sheets.pdf') as pdf:
                    text = ''
                    number = 0
                    for index in range(len(pdf)):
                        page = pdf[index]
                        tp = page.get_textpage()
                        text += tp.get_text_range()
                        pictures = [self.visible_image_bounds(obj) for obj in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])]
                        if pictures:
                            groups[index] = pictures
                        rows = []
                        for bounds in sorted(pictures, key=lambda box: (-box[3], box[0])):
                            if not rows or abs(rows[-1][0][3] - bounds[3]) > .5:
                                rows.append([])
                            rows[-1].append(bounds)
                        if len(pictures) >= 5:
                            self.assertEqual([len(row) for row in rows], shapes[len(pictures)])
                        for row in rows:
                            for left, right in zip(row, row[1:]):
                                self.assertGreaterEqual((right[0] - left[2]) * 25.4 / 72, 6 - .2)
                        for bounds in pictures:
                            number += 1
                            margin = 22 if (index + 1) % 2 else 16
                            self.assertGreaterEqual(bounds[0] * 25.4 / 72, margin - .2)
                            self.assertLessEqual(bounds[2] * 25.4 / 72, margin + 209.55 - 22 - 16 + .2)
                            self.assertGreaterEqual(bounds[1] * 25.4 / 72, 26 - .2)
                            self.assertLessEqual(bounds[3] * 25.4 / 72, 279.4 - 22 + .2)
                            self.assertAlmostEqual((bounds[2] - bounds[0]) / (bounds[3] - bounds[1]), 480 / 360, delta=.002)
                            caption = tp.search(f'1 janvier 2020 — Photo {number} FIN').get_next()
                            self.assertIsNotNone(caption)
                            glyphs = [tp.get_charbox(char) for char in range(caption[0], sum(caption))]
                            self.assertLess(max(box[3] for box in glyphs), bounds[1])
                            self.assertAlmostEqual((min(box[0] for box in glyphs) + max(box[2] for box in glyphs)) / 2,
                                                   (bounds[0] + bounds[2]) / 2, delta=1.5)
                        for char in range(tp.count_chars()):
                            if not tp.get_text_range(char, 1).strip():
                                continue
                            box = tp.get_charbox(char)
                            for picture in pictures:
                                self.assertFalse(box[0] < picture[2] - .1 and box[2] > picture[0] + .1
                                                 and box[1] < picture[3] - .1 and box[3] > picture[1] + .1)
                        tp.close()
                        page.close()
                    self.assertEqual(number, count)
                    self.assertEqual([len(pictures) for pictures in groups.values()], page_counts)
                    self.assertIn('Le récit commence.', text)
                    self.assertIn('Le récit reprend.', text)

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_nine_photo_sheet_can_join_text_separated_runs(self):
        import pypdfium2 as pdfium

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            Image.new('RGB', (800, 200), 'blue').save(root / 'photo.webp')
            pictures = lambda start, end: ''.join(f'<p><img src="photo.webp" alt="Photo {number}"></p>' for number in range(start, end))
            post = {'id': 1, 'title': 'Janvier 2020', 'pub_date_str': '2020-02-01',
                    'path_md': 'journal.md', 'source_path': str(root / 'journal.md'),
                    'canonical': 'https://example.test/journal/',
                    'content': '<h2>Mercredi 1er</h2><p>Le récit commence.</p>'
                               + pictures(1, 7) + '<h2>Jeudi 2</h2><p>Le texte sépare les séries.</p>' + pictures(7, 10)}
            pdf_export.export_pdf([post], root / 'limit.pdf', {'layout': 'carnet'}, build_dir=root / 'tex')
            counts = []
            with pdfium.PdfDocument(root / 'limit.pdf') as pdf:
                for index in range(len(pdf)):
                    page = pdf[index]
                    counts.append(sum(1 for _ in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])))
                    page.close()
            self.assertEqual(sum(counts), 9)
            self.assertIn(9, counts)

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_mixed_format_photo_sheets_preserve_each_image_and_caption(self):
        import pypdfium2 as pdfium

        for count in (4, 5, 8, 11):
            with self.subTest(count=count), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                sizes = {}
                for number in range(1, count + 1):
                    size = (170 + number * 75, 600)
                    Image.new('RGB', size, 'blue').save(root / f'photo-{number}.webp')
                    sizes[size] = number
                post = {'id': 1, 'title': 'Janvier 2020', 'pub_date_str': '2020-02-01',
                        'path_md': 'journal.md', 'source_path': str(root / 'journal.md'),
                        'canonical': 'https://example.test/journal/',
                        'content': '<h2>Mercredi 1er</h2><p>Le récit commence.</p>'
                                   + ''.join(f'<p><img src="photo-{number}.webp" alt="Photo {number}"></p>' for number in range(1, count + 1))
                                   + '<h2>Jeudi 2</h2><p>Le récit reprend.</p>'}
                pdf_export.export_pdf([post], root / 'mixed.pdf', {'layout': 'carnet'}, build_dir=root / 'tex')
                found = set()
                image_pages = set()
                with pdfium.PdfDocument(root / 'mixed.pdf') as pdf:
                    for index in range(len(pdf)):
                        page = pdf[index]
                        tp = page.get_textpage()
                        for image in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE]):
                            image_pages.add(index)
                            size = image.get_px_size()
                            number = sizes[size]
                            self.assertNotIn(number, found)
                            found.add(number)
                            box = image.get_bounds()
                            self.assertAlmostEqual((box[2] - box[0]) / (box[3] - box[1]), size[0] / size[1], delta=.002)
                            box = self.visible_image_bounds(image)
                            caption = tp.search(f'1 janvier 2020 — Photo {number}').get_next()
                            self.assertIsNotNone(caption)
                            glyphs = [tp.get_charbox(char) for char in range(caption[0], sum(caption))]
                            self.assertLess(max(glyph[3] for glyph in glyphs), box[1])
                            self.assertGreaterEqual(box[1] * 25.4 / 72, 26 - .2)
                            for char in range(tp.count_chars()):
                                if tp.get_text_range(char, 1).strip():
                                    glyph = tp.get_charbox(char)
                                    self.assertFalse(glyph[0] < box[2] - .1 and glyph[2] > box[0] + .1
                                                     and glyph[1] < box[3] - .1 and glyph[3] > box[1] + .1)
                        tp.close()
                        page.close()
                self.assertEqual(found, set(range(1, count + 1)))
                self.assertEqual(len(image_pages), (count + 7) // 8)

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_photo_sheets_leave_space_for_the_month_text_when_they_fit(self):
        import pypdfium2 as pdfium

        for count in (6, 8):
            with self.subTest(count=count), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                Image.new('RGB', (480, 360), 'blue').save(root / 'photo.webp')
                post = {'id': 1, 'title': 'Janvier 2020', 'pub_date_str': '2020-02-01',
                        'path_md': 'journal.md', 'source_path': str(root / 'journal.md'),
                        'canonical': 'https://example.test/journal/',
                        'content': '<h2>Mercredi 1er</h2><p>Le récit commence avec une promenade au bord de l’étang.</p>'
                                   + ''.join(f'<p><img src="photo.webp" alt="Photo {number}"></p>' for number in range(1, count + 1))
                                   + '<h2>Jeudi 2</h2><p>Le récit continue.</p>'}
                _, pagination = pdf_export.export_pdf([post], root / 'opening.pdf',
                    {'layout': 'carnet', 'page_height': 300, 'top-magin': 10, 'bottom-magin': 10,
                     'inside-margin': 10, 'outside-margin': 20},
                    build_dir=root / 'tex')
                with pdfium.PdfDocument(root / 'opening.pdf') as pdf:
                    pictures = [(index, self.visible_image_bounds(image)) for index in range(len(pdf))
                                for image in pdf[index].get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])]
                    self.assertEqual(len(pictures), count)
                    self.assertTrue(all(index + 1 == pagination[1]['start'] for index, _ in pictures))
                    opening = pdf[pagination[1]['start'] - 1]
                    opening_text = opening.get_textpage()
                    self.assertIn('Janvier', opening_text.get_text_range())
                    self.assertIn('Le récit commence', opening_text.get_text_range())
                    self.assertIn('Le récit continue.', opening_text.get_text_range())
                    opening_text.close()
                    opening.close()
                    boxes = [bounds for _, bounds in pictures]
                    start = 0
                    for row_size in ((3, 3) if count == 6 else (3, 2, 3)):
                        row = boxes[start:start + row_size]
                        start += row_size
                        for image in row:
                            self.assertAlmostEqual((image[2] - image[0]) * 25.4 / 72,
                                                   (209.55 - 10 - 20 - (row_size - 1) * 6) / row_size, delta=.2)
                            self.assertAlmostEqual(image[3], row[0][3], delta=.2)
                        for left, right in zip(row, row[1:]):
                            self.assertGreaterEqual((right[0] - left[2]) * 25.4 / 72, 6 - .2)
                    page = pdf[pictures[0][0]]
                    textpage = page.get_textpage()
                    for label in ('Le récit commence', 'Le récit continue.'):
                        position = textpage.search(label).get_next()
                        self.assertIsNotNone(position)
                        self.assertLess(textpage.get_charbox(position[0])[3], min(box[1] for box in boxes))
                    for number, image in enumerate(boxes, 1):
                        caption = textpage.search(f'1 janvier 2020 — Photo {number}').get_next()
                        self.assertIsNotNone(caption)
                        glyphs = [textpage.get_charbox(char) for char in range(caption[0], sum(caption))]
                        self.assertLess(max(box[3] for box in glyphs), image[1])
                        self.assertAlmostEqual((min(box[0] for box in glyphs) + max(box[2] for box in glyphs)) / 2,
                                               (image[0] + image[2]) / 2, delta=1.5)
                        self.assertGreaterEqual(image[1] * 25.4 / 72, 20 - .2)
                        if number <= 3:
                            self.assertGreater(min(box[1] for box in glyphs), max(box[3] for box in boxes[3:6]))
                    for char in range(textpage.count_chars()):
                        if not textpage.get_text_range(char, 1).strip():
                            continue
                        left, low, right, high = textpage.get_charbox(char)
                        for image in boxes:
                            self.assertFalse(left < image[2] - .1 and right > image[0] + .1
                                             and low < image[3] - .1 and high > image[1] + .1)
                    textpage.close()
                    page.close()

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_aligned_photos_use_the_dominant_composition_format(self):
        import pypdfium2 as pdfium

        sizes = ((1200, 900), (1200, 892), (1200, 1600), (1200, 760), (1200, 1176), (1200, 1307))
        for count in (4, 6):
            with self.subTest(count=count), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                for number, size in enumerate(sizes[:count], 1):
                    Image.new('RGB', size, 'blue').save(root / f'photo-{number}.webp')
                post = {'id': 1, 'title': 'Mars 2016', 'pub_date_str': '2016-04-08',
                        'path_md': 'journal.md', 'source_path': str(root / 'journal.md'),
                        'content': '<h2>Jeudi 10</h2><p>INTRO Le récit commence.</p>'
                                   + ''.join(f'<p><img src="photo-{number}.webp" alt="Photo {number}"></p>' for number in range(1, count + 1))
                                   + '<p>REPRISE ' + 'La suite du carnet. ' * 100 + '</p>'}
                pdf_export.export_pdf([post], root / 'dominant.pdf', {'layout': 'carnet'}, build_dir=root / 'tex')
                total, text = 0, ''
                with pdfium.PdfDocument(root / 'dominant.pdf') as pdf:
                    for index in range(len(pdf)):
                        page = pdf[index]
                        pictures = [self.visible_image_bounds(image) for image in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])]
                        tp = page.get_textpage()
                        text += tp.get_text_range()
                        if pictures:
                            self.assertEqual(len(pictures), count)
                        total += len(pictures)
                        for box in pictures:
                            self.assertAlmostEqual((box[2] - box[0]) / (box[3] - box[1]), 4 / 3, delta=.002)
                            self.assertGreaterEqual(box[1] * 25.4 / 72, 26 - .2)
                            for char in range(tp.count_chars()):
                                if tp.get_text_range(char, 1).strip():
                                    glyph = tp.get_charbox(char)
                                    self.assertFalse(glyph[0] < box[2] - .1 and glyph[2] > box[0] + .1
                                                     and glyph[1] < box[3] - .1 and glyph[3] > box[1] + .1)
                        tp.close()
                        page.close()
                self.assertEqual(total, count)
                for label in ('INTRO', 'REPRISE', *(f'Photo {number}' for number in range(1, count + 1))):
                    self.assertEqual(text.count(label), 1)

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_four_photo_sheet_crops_mixed_formats_to_equal_frames(self):
        import pypdfium2 as pdfium

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            originals = {}
            for number, size in enumerate(((660, 400), (760, 400), (840, 300), (860, 300)), 1):
                path = root / f'photo-{number}.webp'
                Image.new('RGB', size, 'blue').save(path)
                originals[path] = path.read_bytes()
            post = {'id': 1, 'title': 'Septembre 2015', 'pub_date_str': '2015-10-01',
                    'path_md': 'journal.md', 'source_path': str(root / 'journal.md'),
                    'canonical': 'https://example.test/journal/',
                    'content': '<h2>Mercredi 2</h2><p>INTRO Le récit commence.</p>'
                               + ''.join(f'<p><img src="photo-{number}.webp" alt="Photo {number}"></p>' for number in range(1, 5))
                               + '<p>REPRISE ' + 'Le récit continue. ' * 100 + '</p>'}
            pdf_export.export_pdf([post], root / 'cropped.pdf', {'layout': 'carnet'}, build_dir=root / 'tex')
            count, text = 0, ''
            with pdfium.PdfDocument(root / 'cropped.pdf') as pdf:
                for index in range(len(pdf)):
                    page = pdf[index]
                    pictures = [self.visible_image_bounds(image) for image in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])]
                    tp = page.get_textpage()
                    text += tp.get_text_range()
                    if pictures:
                        self.assertEqual(len(pictures), 4)
                        count += len(pictures)
                        widths = [box[2] - box[0] for box in pictures]
                        heights = [box[3] - box[1] for box in pictures]
                        self.assertLess(max(widths) - min(widths), .2)
                        self.assertLess(max(heights) - min(heights), .2)
                        boxes = sorted(pictures, key=lambda box: (-box[3], box[0]))
                        for left, right in ((boxes[0], boxes[1]), (boxes[2], boxes[3])):
                            self.assertAlmostEqual(left[3], right[3], delta=.2)
                            self.assertGreaterEqual((right[0] - left[2]) * 25.4 / 72, 6 - .2)
                        for number in range(1, 5):
                            caption = tp.search(f'2 septembre 2015 — Photo {number}').get_next()
                            self.assertIsNotNone(caption)
                            glyphs = [tp.get_charbox(char) for char in range(caption[0], sum(caption))]
                            self.assertTrue(any(max(box[3] for box in glyphs) < image[1]
                                                and image[1] - min(box[1] for box in glyphs) < 13.5 for image in pictures))
                        for char in range(tp.count_chars()):
                            if tp.get_text_range(char, 1).strip():
                                box = tp.get_charbox(char)
                                self.assertFalse(any(box[0] < image[2] - .1 and box[2] > image[0] + .1
                                                     and box[1] < image[3] - .1 and box[3] > image[1] + .1 for image in pictures))
                    tp.close()
                    page.close()
            self.assertEqual(count, 4)
            for label in ('INTRO', 'REPRISE'):
                self.assertEqual(text.count(label), 1)
            for path, data in originals.items():
                self.assertEqual(path.read_bytes(), data)

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_four_photos_keep_the_gutter_and_each_caption_below_its_image(self):
        import pypdfium2 as pdfium

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            Image.new('RGB', (480, 320), 'blue').save(root / 'photo.webp')
            post = {'id': 1, 'title': 'Janvier 2019', 'pub_date_str': '2019-02-01',
                    'path_md': 'journal.md', 'source_path': str(root / 'journal.md'),
                    'canonical': 'https://example.test/journal/',
                    'content': '<h2>Samedi 5, Weston</h2><p>Introduction avant la matrice.</p>'
                               + ''.join(f'<p><img src="photo.webp" alt="Photo {number}"></p>' for number in range(1, 5))
                               + '<h2>Vendredi 11, Weston</h2><p>Reprise après la matrice.</p>'}
            with pdfium.PdfDocument(self.render_standalone_montages([post], root)) as pdf:
                pictures = [(index, self.visible_image_bounds(image)) for index in range(len(pdf))
                            for image in pdf[index].get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])]
                self.assertEqual(len(pictures), 4)
                self.assertEqual(len({index for index, _ in pictures}), 1)
                margin = 22 if (pictures[0][0] + 1) % 2 else 16
                bounds = sorted((bounds for _, bounds in pictures), key=lambda bounds: (-bounds[3], bounds[0]))
                for left, right in ((bounds[0], bounds[1]), (bounds[2], bounds[3])):
                    self.assertGreaterEqual((right[0] - left[2]) * 25.4 / 72, 6 - .2)
                    self.assertLessEqual(left[2] * 25.4 / 72, margin + (209.55 - 22 - 16 - 6) / 2 + .2)
                    self.assertGreaterEqual(right[0] * 25.4 / 72, margin + (209.55 - 22 - 16 + 6) / 2 - .2)
                page = pdf[pictures[0][0]]
                textpage = page.get_textpage()
                for number, image in enumerate(bounds, 1):
                    position = textpage.search(f'5 janvier 2019 — Photo {number}').get_next()
                    self.assertIsNotNone(position)
                    letters = [textpage.get_charbox(char) for char in range(position[0], sum(position))]
                    self.assertLess(max(letter[3] for letter in letters), image[1])
                    self.assertAlmostEqual((min(letter[0] for letter in letters) + max(letter[2] for letter in letters)) / 2,
                                           (image[0] + image[2]) / 2, delta=1.5)
                    if number <= 2:
                        self.assertGreater(min(letter[1] for letter in letters), max(bounds[2][3], bounds[3][3]))
                following = textpage.search('Vendredi 11, Weston').get_next()
                self.assertIsNotNone(following)
                self.assertLess(textpage.get_charbox(following[0])[3], min(box[1] for box in bounds))
                search = textpage.search('5 janvier 2019 — Photo')
                captions = []
                while position := search.get_next():
                    captions.append(position)
                self.assertEqual(len(captions), 4)
                caption_bottom = min(textpage.get_charbox(char)[1] for position in captions
                                     for char in range(position[0], sum(position)))
                title_top = max(textpage.get_charbox(char)[3] for char in range(following[0], sum(following)))
                self.assertGreaterEqual(caption_bottom - title_top, 13.5)
                textpage.close()
                page.close()

    @unittest.skipUnless(shutil.which('pandoc') and shutil.which('lualatex'), 'Pandoc et LuaLaTeX requis')
    def test_command_selects_named_profiles_filters_and_separates_outputs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'sites').mkdir()
            (root / '_temp').mkdir()
            config = {
                'title': 'Le site', 'author': 'Auteur', 'canonical_domain': 'https://example.test/',
                'pdf_broché': {'layout': 'compact', 'include': ['digest'], 'type': 'paperback',
                              'cover': {'spine-per-page': .06, 'spine-extra': 0,
                                        'bleed-horizontal': 3.175, 'bleed-vertical': 3.175,
                                        'safe-margin': 3.175, 'spine-safe-margin': 1.5}},
                'pdp_color': {'layout': 'carnet', 'include': ['carnet']},
            }
            (root / 'sites/test.yml').write_text(yaml.safe_dump(config, allow_unicode=True))
            database = root / '_temp/posts.db'
            with closing(sqlite3.connect(database)) as db:
                db.executescript('''
                    CREATE TABLE posts (id INTEGER, site TEXT, type INTEGER, pub_date INTEGER,
                        title TEXT, path_md TEXT, pub_date_str TEXT, url TEXT, content TEXT);
                    CREATE TABLE tags (tag_id INTEGER, tag_slug TEXT);
                    CREATE TABLE connectors (con_post_id INTEGER, con_tag_id INTEGER);
                    INSERT INTO tags VALUES (1, 'digest'), (2, 'carnet');
                    INSERT INTO connectors VALUES (1,1), (2,2);
                ''')
                for identifier in (1, 2):
                    db.execute('INSERT INTO posts VALUES (?,?,?,?,?,?,?,?,?)', (
                        identifier, 'test', 0, identifier, f'Article {identifier}', 'article.md',
                        '2026-11-20T12:00:00+01:00', f'/article-{identifier}/', '<h2>Vendredi 20</h2><p>Texte.</p>'))
                db.commit()
            before = database.read_bytes()
            cwd = Path.cwd()
            try:
                with patch.object(pdf_export, 'ROOT', root), patch.object(pdf_export, 'tools', helpers):
                    for profile, identifier in (('pdf_broché', '1'), ('pdp_color', '2')):
                        pdf_export.main([profile, '--site', 'test'])
                        pdf = root / '_output' / f'test-{profile}.pdf'
                        self.assertTrue(pdf.is_file())
                        with pdf.with_suffix('.csv').open() as file:
                            self.assertEqual([row['id'] for row in csv.DictReader(file)], [identifier])
                    with self.assertRaisesRegex(ValueError, 'absent'):
                        pdf_export.main(['absent', '--site', 'test'])
                    interior = root / '_output/test-pdf_broché.pdf'
                    snapshots = {path: (path.read_bytes(), path.stat().st_mtime_ns)
                                 for path in (interior, interior.with_suffix('.csv'))}
                    pdf_export.main(['pdf_broché', 'cover', '--site', 'test'])
                    self.assertTrue(interior.with_name('test-pdf_broché-cover.pdf').is_file())
                    self.assertEqual({path: (path.read_bytes(), path.stat().st_mtime_ns)
                                      for path in snapshots}, snapshots)
            finally:
                os.chdir(cwd)
            self.assertEqual(database.read_bytes(), before)
            self.assertFalse((root / '_output/test.pdf').exists())


if __name__ == '__main__':
    unittest.main()
