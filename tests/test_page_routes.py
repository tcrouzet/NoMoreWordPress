import contextlib
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

from bs4 import BeautifulSoup
from tools import tools as tool_helpers

TOOLS_DIR = str(Path(__file__).resolve().parents[1] / 'tools')
sys.path.insert(0, TOOLS_DIR)
try:
    from db import Db
    from layout import Layout
    from logs import DualOutput
    from substack import Substack
    from web import Web
finally:
    sys.path.remove(TOOLS_DIR)


class PageRoutesTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.vault = self.root / 'vault'
        self.vault.mkdir()
        self.exports = [self.root / name for name in ('web', 'static')]
        self.db = Db.__new__(Db)
        self.db.site = 'test'
        self.db.parent_dir = str(self.root)
        self.db.poster = 0
        self.db.config = {
            'vault': str(self.vault), 'vault_comments': '', 'pages': ['page', 'book'],
            'canonical_domain': 'https://example.test/', 'no_export': [],
            'tags': {'book': {'title': 'Bibliographie', 'url': 'bibliographie'}},
            'templates': [{'export': str(path)} for path in self.exports],
        }
        self.db.conn = sqlite3.connect(':memory:')
        self.db.conn.row_factory = sqlite3.Row
        self.addCleanup(self.db.conn.close)
        self.db.new_posts = self.db.updated_posts = self.db.deleted_posts = 0
        self.db.new_tags = self.db.updated_tags = 0
        self.db.used_years = set()
        self.db.substack = Substack(self.db.config)
        self.db.create_tables()
        self.tools_patch = patch('db.tools', tool_helpers)
        self.tools_patch.start()
        self.addCleanup(self.tools_patch.stop)

    def write_post(self, path, tags, body='Texte.', modified=2000, metadata=''):
        source = self.vault / path
        source.parent.mkdir(parents=True, exist_ok=True)
        frontmatter = f'---\n{metadata}\n---\n' if metadata else ''
        source.write_text(frontmatter + f'# Un titre\n\n{body}\n\n{tags} #y2011 #2011-3-27-10h46\n')
        os.utime(source, (modified, modified))
        return source

    def build(self, reset=False):
        output = DualOutput(str(self.root / 'build.log'))
        try:
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
                self.db.db_builder(str(self.vault), reset=reset)
        finally:
            output.close()

    def test_page_tags_keep_the_source_path_and_do_not_add_a_prefix(self):
        cases = [
            ('2011/3/livre.md', '#book', 1, '/2011/3/livre/'),
            ('notes/sous-dossier/livre.md', '#book', 1, '/notes/sous-dossier/livre/'),
            ('books/les-annees-blog.md', '#page', 1, '/books/les-annees-blog/'),
            ('2011/3/accueil.md', '#page', 1, '/2011/3/accueil/'),
            ('page/un-billet.md', '#blog', 0, '/2011/03/27/un-billet/'),
            ('books/autre.md', '#books', 0, '/2011/03/27/autre/'),
            ('contact.md', '#infos', 1, '/contact/'),
            ('routes/parcours.md', '#vtt', 4, '/routes/parcours/'),
        ]
        for path, tags, kind, url in cases:
            with self.subTest(path=path, tags=tags):
                source = self.write_post(path, tags, '![Image](_i/photo.webp)')
                post = self.db.markdown_extract(str(source), path, 2000)
                self.assertEqual((post['type'], post['url']), (kind, url))
                web = Web(self.db.config, self.db)
                self.assertEqual(web.media_source_path(post, '_i/photo.webp'),
                                 str(source.parent / '_i/photo.webp'))
        self.db.config['pages'] = ['fiche']
        source = self.write_post('notes/document.md', '#fiche')
        post = self.db.markdown_extract(str(source), 'notes/document.md', 2000)
        self.assertEqual((post['type'], post['url']), (1, '/notes/document/'))
        source = self.write_post('notes/livre.md', '#book')
        post = self.db.markdown_extract(str(source), 'notes/livre.md', 2000)
        self.assertEqual((post['type'], post['url']), (0, '/2011/03/27/livre/'))

    def test_removing_the_page_tag_removes_the_old_export_and_updates_tag_membership(self):
        for reset in (False, True):
            with self.subTest(reset=reset):
                path = f'books/ouvrage-{reset}.md'
                self.write_post(path, '#book', modified=1000)
                self.build()
                old_url = self.db.get_post_by_path(path)['url']
                for export in self.exports:
                    old_file = export / old_url.strip('/') / 'index.html'
                    old_file.parent.mkdir(parents=True)
                    old_file.write_text('Ancien export')
                    (export / 'intact.txt').write_text('Conserver')
                self.write_post(path, '#blog', modified=2000)
                self.build(reset=reset)
                post = self.db.get_post_by_path(path)
                self.assertEqual((post['type'], post['url']), (0, f'/2011/03/27/ouvrage-{reset}/'))
                for export in self.exports:
                    self.assertFalse((export / old_url.strip('/')).exists())
                    self.assertEqual((export / 'intact.txt').read_text(), 'Conserver')
                tags = self.db.conn.execute('''SELECT tag_slug FROM tags JOIN connectors
                    ON tag_id = con_tag_id WHERE con_post_id = ?''', (post['id'],)).fetchall()
                self.assertEqual([row['tag_slug'] for row in tags], ['blog'])

    def test_markdown_links_use_the_targets_url_even_when_it_is_imported_later(self):
        self.write_post('notes/source.md', '#page', '[Lien](../books/cible.md#passage)')
        self.write_post('books/cible.md', '#book', modified=1000)
        self.build(reset=True)
        post = self.db.get_post_by_path('notes/source.md')
        link = BeautifulSoup(post['content'], 'html.parser').a
        self.assertEqual(link['href'], '/books/cible/#passage')
        self.db.updated(post)
        self.write_post('books/cible.md', '#blog', modified=2000)
        self.build()
        post = self.db.get_post_by_path('notes/source.md')
        self.assertEqual(BeautifulSoup(post['content'], 'html.parser').a['href'], '/2011/03/27/cible/#passage')
        self.assertTrue(post['updated'])

    def test_page_tag_and_summary_have_independent_urls(self):
        self.write_post('notes/livre.md', '#book')
        self.build()
        post = self.db.get_post_by_path('notes/livre.md')
        tag = self.db.conn.execute('SELECT tag_url FROM tags WHERE site=? AND tag_slug=?',
                                   ('test', 'book')).fetchone()
        self.assertEqual(post['url'], '/notes/livre/')
        self.assertEqual(tag['tag_url'], '/bibliographie')

    def test_page_tag_has_priority_over_book_presentation(self):
        source = self.write_post('notes/conflit.md', '#page #book', metadata='baseline: Livre')
        post = self.db.markdown_extract(str(source), 'notes/conflit.md', 2000)
        self.assertEqual((post['type'], post['url']), (1, '/notes/conflit/'))

    def test_same_basename_in_separate_folders_keeps_distinct_urls(self):
        self.write_post('premier/livre.md', '#book')
        self.build()
        source = self.write_post('second/livre.md', '#book')
        post = self.db.markdown_extract(str(source), 'second/livre.md', 2000)
        self.db.insert_post(post)
        self.assertEqual(self.db.get_post_by_path('premier/livre.md')['url'], '/premier/livre/')
        self.assertEqual(self.db.get_post_by_path('second/livre.md')['url'], '/second/livre/')

    def test_book_frontmatter_selects_the_book_type_without_changing_nested_urls(self):
        for path, tag, kind, url in (('books/resistants/resistants.md', '#book', 2, '/books/resistants/resistants/'),
                                     ('books/resistants/resistants-us.md', '#page', 1, '/books/resistants/resistants-us/'),
                                     ('books/les-annees-blog.md', '#page', 1, '/books/les-annees-blog/')):
            with self.subTest(path=path):
                source = self.write_post(path, tag, metadata='baseline: Présentation du livre')
                post = self.db.markdown_extract(str(source), path, 2000)
                self.assertEqual(post['type'], kind)
                self.assertEqual(post['url'], url)
        source = self.write_post('books/resistants/annexe.md', '#book')
        post = self.db.markdown_extract(str(source), 'books/resistants/annexe.md', 2000)
        self.assertEqual((post['type'], post['url']), (1, '/books/resistants/annexe/'))

    def test_changing_between_page_tags_keeps_the_existing_export(self):
        path = 'books/resistants/resistants-us.md'
        self.write_post(path, '#book', modified=1000, metadata='baseline: Présentation')
        self.build()
        for export in self.exports:
            target = export / 'books/resistants/resistants-us/index.html'
            target.parent.mkdir(parents=True)
            target.write_text('Export existant')
        self.write_post(path, '#page', modified=2000, metadata='baseline: Présentation')
        self.build()
        post = self.db.get_post_by_path(path)
        self.assertEqual((post['type'], post['url']), (1, '/books/resistants/resistants-us/'))
        for export in self.exports:
            self.assertEqual((export / 'books/resistants/resistants-us/index.html').read_text(), 'Export existant')

    def test_removing_a_parent_export_keeps_nested_pages(self):
        for export in self.exports:
            target = export / 'books/parent'
            (target / 'enfant').mkdir(parents=True)
            (target / 'index.html').write_text('Parent')
            (target / 'content.html').write_text('Contenu')
            (target / 'enfant/index.html').write_text('Enfant')
        self.db.remove_exported_post({'url': '/books/parent/'})
        for export in self.exports:
            target = export / 'books/parent'
            self.assertFalse((target / 'index.html').exists())
            self.assertFalse((target / 'content.html').exists())
            self.assertEqual((target / 'enfant/index.html').read_text(), 'Enfant')

    def test_unchanged_markdown_is_reclassified_without_a_reset_and_writes_the_page(self):
        path = 'books/les-annees-blog.md'
        source = self.write_post(path, '#page', metadata='baseline: Fac-similé du blog')
        self.build()
        self.db.conn.execute('UPDATE posts SET type=2, updated=FALSE WHERE site=? AND path_md=?',
                             (self.db.site, path))
        self.db.conn.commit()
        for export in self.exports:
            old_file = export / 'books/les-annees-blog/index.html'
            old_file.parent.mkdir(parents=True, exist_ok=True)
            old_file.write_text('Ancienne URL')
        before = (source.read_bytes(), source.stat().st_mtime_ns)
        self.build()
        post = self.db.get_post_by_path(path)
        self.assertEqual((post['type'], post['url']), (1, '/books/les-annees-blog/'))
        self.assertTrue(post['updated'])
        self.assertEqual((source.read_bytes(), source.stat().st_mtime_ns), before)
        config = {**self.db.config, 'version': 1, 'title': 'Le site', 'author': 'Auteur',
                  'templates': [
                      {'name': name, 'domain': 'https://example.test/', 'export': str(export)}
                      for name, export in zip(('tcrouzet', 'minimalist'), self.exports)
                  ]}
        with patch('layout.tools', tool_helpers), patch('web.tools', tool_helpers), patch('jsonld.tools', tool_helpers):
            layout = Layout(config, Web(config, self.db))
            layout.single_gen(post)
        for export in self.exports:
            target = export / 'books/les-annees-blog/index.html'
            self.assertTrue(target.is_file())
            soup = BeautifulSoup(target.read_text(), 'html.parser')
            self.assertEqual(soup.select_one('link[rel="canonical"]')['href'],
                             'https://example.test/books/les-annees-blog/')


if __name__ == '__main__':
    unittest.main()
