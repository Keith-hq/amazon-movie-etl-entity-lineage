"""Small synthetic TSV files verify parser mechanics, not matching accuracy."""
import gzip
import json
import tempfile
import unittest
from pathlib import Path

from amazon_etl.entities import connection
from amazon_etl.imdb import HEADER, build_candidates, verify_basics


class IMDbTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.basics = self.root / 'basics.tsv.gz'
        self.db = self.root / 'test.sqlite'
        with connection(self.db) as db:
            db.execute('CREATE TABLE product(product_id TEXT PRIMARY KEY)')
            db.execute("INSERT INTO product VALUES ('P1')")
        self.metadata = self.root / 'metadata.jsonl'
        self.metadata.write_text(json.dumps({'product_id': 'P1', 'source_id': 'metadata:1',
                                             'source_kind': 'test_parser', 'title': 'Example [DVD]',
                                             'classification': 'movie'}) + '\n', encoding='utf-8')

    def fixture(self, rows):
        with gzip.open(self.basics, 'wt', encoding='utf-8', newline='') as stream:
            stream.write('\t'.join(HEADER) + '\n')
            stream.write('\n'.join(rows) + '\n')

    def test_candidates_remain_review_and_original_date_is_year_only(self):
        self.fixture(['tt1234567\tmovie\tExample\tExample\t0\t2000\t\\N\t100\tDrama',
                      'tt2345678\tmovie\tExample\tExample\t0\t2020\t\\N\t100\tDrama',
                      'tt3456789\ttvSeries\tExample\tExample\t0\t1990\t2000\t20\tComedy'])
        stats = build_candidates(self.db, self.basics, self.metadata)
        self.assertEqual(stats['candidate_records'], 1)
        self.assertEqual(stats['auto_linked_products'], 0)
        with connection(self.db) as db:
            self.assertEqual(db.execute('SELECT match_status FROM imdb_candidate').fetchone()[0], 'review')
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='movie'").fetchone())
            self.assertIn('requires human verification', db.execute('SELECT evidence_json FROM imdb_candidate').fetchone()[0])
        rerun = build_candidates(self.db, self.basics, self.metadata)
        self.assertEqual(rerun['inserted_candidates'], 0)
        manifest = verify_basics(self.basics)
        self.assertTrue(manifest['gzip_crc_valid'])
        self.assertEqual(manifest['records'], 3)

    def test_bad_columns_quarantined_and_synthetic_production_guard(self):
        self.fixture(['tt1234567\tmovie\tExample\tExample\t0\t2000\t\\N\t100\tDrama', 'broken\trow'])
        stats = build_candidates(self.db, self.basics, self.metadata)
        self.assertEqual(stats['malformed_rows'], 1)
        with connection(self.db) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM imdb_import_issue').fetchone()[0], 1)
        self.metadata.write_text(json.dumps({'product_id': 'P1', 'source_id': 'fixture', 'synthetic': True}), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'Synthetic'):
            build_candidates(self.db, self.basics, self.metadata)

    def test_corrupt_gzip_rolls_back(self):
        self.fixture(['tt1234567\tmovie\tExample\tExample\t0\t2000\t\\N\t100\tDrama'])
        data = bytearray(self.basics.read_bytes())
        data[-8] ^= 1
        self.basics.write_bytes(data)
        with self.assertRaises((OSError, EOFError)):
            build_candidates(self.db, self.basics, self.metadata)
        with connection(self.db) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM imdb_candidate').fetchone()[0], 0)


if __name__ == '__main__':
    unittest.main()
