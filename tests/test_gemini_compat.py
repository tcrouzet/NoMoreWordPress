import ast
from pathlib import Path
import re
import unittest

from tools.gemini_compat import md2gemini


class GeminiConversionTests(unittest.TestCase):
    def test_export_omits_yaml_frontmatter_and_keeps_body_separators(self):
        script = Path(__file__).resolve().parents[1] / 'tools/sync_gmi.py'
        function = next(node for node in ast.parse(script.read_text()).body
                        if isinstance(node, ast.FunctionDef) and node.name == 'markdown_to_gemini')
        namespace = {'re': re, 'md2gemini': md2gemini}
        exec(compile(ast.Module(body=[function], type_ignores=[]), str(script), 'exec'), namespace)
        body = '# Mon titre\n\nAvant.\n\n---\n\nAprès.\n'
        for header in ('', '---\nmetatitle: SECRET_METADATA\nimage: _i/prive.webp\n---\n'):
            with self.subTest(frontmatter=bool(header)):
                gemini, title = namespace['markdown_to_gemini'](header + body, '2026', '12')
                self.assertEqual(title, 'Mon titre')
                self.assertNotIn('SECRET_METADATA', gemini)
                self.assertNotIn('prive.webp', gemini)
                self.assertIn('Avant.', gemini)
                self.assertIn('Après.', gemini)
                self.assertIn(md2gemini('---'), gemini)

    def test_markdown_features(self):
        cases = [
            ('Texte simple', 'Texte simple'),
            ('[Texte](https://example.org)', '=> https://example.org Texte'),
            ('![Photo](_i/photo.webp)', '=> _i/photo.webp Photo'),
            ('Avant `code` après', 'code'),
            ('Avant **gras** et _italique_', 'italique'),
            ('> Une citation', '> Une citation'),
            ('- Un\n- Deux', '* Deux'),
            ('[Référence][ref]\n\n[ref]: https://example.org', '=> https://example.org Référence'),
            ('[ref]\n\n[ref]: https://example.org', '=> https://example.org ref'),
            ('[référence inconnue]', '[référence inconnue]'),
            ('Voir https://example.org', '=> https://example.org'),
            ('| Nom |\n| --- |\n| Test |', 'Test'),
        ]
        for markdown, expected in cases:
            with self.subTest(markdown=markdown):
                self.assertIn(expected, md2gemini(markdown, links='copy'))


if __name__ == '__main__':
    unittest.main()
