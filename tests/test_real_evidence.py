"""Regression tests for scope boundaries in real embedded HTML evidence."""
import importlib.util
import unittest
from pathlib import Path

SPEC = importlib.util.spec_from_file_location('build_real_evidence', Path(__file__).resolve().parents[1] / 'scripts' / 'build_real_evidence.py')
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class EmbeddedEvidenceTests(unittest.TestCase):
    def test_only_product_detail_scope_is_used(self):
        parser = MODULE.EmbeddedDetails()
        parser.feed('''<div id="recommendations"><li><b>Directors:</b> Wrong Person</li>
        <a href="https://www.imdb.com/title/tt1111111/">Unrelated on IMDb</a></div>
        <div id="detail-bullets"><ul><li><b>ASIN:</b> B000000001</li>
        <li><b>Directors:</b><a href="/search">Actual Director</a></li>
        <li><b>DVD Release Date:</b> May 1, 2001</li>
        <li><b>Learn more about <a href="https://www.imdb.com/title/tt2222222/">Work on IMDb</a></b></li>
        </ul></div><div><li><b>Actors:</b> Wrong Cast</li></div>''')
        self.assertEqual(parser.fields['ASIN'], 'B000000001')
        self.assertEqual(parser.fields['Directors'], 'Actual Director')
        self.assertEqual(parser.fields['DVD Release Date'], 'May 1, 2001')
        self.assertNotIn('Actors', parser.fields)
        self.assertEqual(len(parser.links), 1)
        self.assertEqual(parser.links[0]['href'], 'https://www.imdb.com/title/tt2222222/')

    def test_missing_asin_never_gets_invented(self):
        parser = MODULE.EmbeddedDetails()
        parser.feed('<div id="detail-bullets"><li><b>Directors:</b> A Person</li></div>')
        self.assertNotIn('ASIN', parser.fields)
        self.assertEqual(parser.links, [])

    def test_person_alias_shape_requires_long_token_or_reordering(self):
        relation = MODULE.person_alias_relation
        self.assertEqual(relation('Jr. Harry Connick', 'Harry Connick Jr.'), 'same_tokens_reordered')
        self.assertEqual(relation('Zhou Xun', 'Xun Zhou'), 'same_tokens_reordered')
        self.assertEqual(relation('Thandie Newton', 'Thandiwe Newton'), 'single_token_spelling_variant')
        self.assertEqual(relation('Tatyana Samojlova', 'Tatyana Samoylova'), 'single_token_spelling_variant')
        self.assertIsNone(relation('Sean Ellis', 'Stan Ellis'))
        self.assertEqual(relation('Carl Payne', 'Carl Anthony Payne II'), 'canonical_name_adds_qualifier_tokens')

    def test_diacritics_count_as_variants_but_case_and_punctuation_do_not(self):
        relation = MODULE.person_alias_relation
        self.assertEqual(relation('Kare Hedebrant', 'Kåre Hedebrant'), 'diacritic_spelling_variant')
        self.assertIsNone(relation('MICHAEL NOURI', 'Michael Nouri'))
        self.assertIsNone(relation('Ching Wan Lau', 'Ching-Wan Lau'))


if __name__ == '__main__':
    unittest.main()
