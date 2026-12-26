from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from scripts.build_ucsd2023_supplement import build


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class SupplementTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / 'source.gz'
        self.source.write_bytes(b'verified source bytes')
        self.inventory = self.root / 'inventory.sqlite'
        with closing(sqlite3.connect(self.inventory)) as db, db:
            db.execute('CREATE TABLE product(product_id TEXT PRIMARY KEY)')
            db.execute('INSERT INTO product VALUES (?)', ('B000000001',))
        self.audit = self.root / 'audit'
        self.audit.mkdir()
        self.manifest = self.root / 'source.manifest.json'
        self.manifest.write_text('{"downloaded_at":"2026-12-14T00:00:00+00:00"}', encoding='utf-8')
        self.matches = self.audit / 'inventory_matches.jsonl'
        self.output = self.root / 'output.sqlite'

    def prepare(self, product_id='B000000001', parent_asin='B000000001'):
        row = {
            'product_id': product_id, 'matching_basis': 'exact_string_parent_asin_candidate',
            'already_mapped_to_work': False, 'source_file_sha256': digest(self.source),
            'record_number': 3, 'uncompressed_byte_start': 21, 'uncompressed_byte_end': 42,
            'raw_record_sha256': 'a' * 64,
            'metadata': {'parent_asin': parent_asin, 'title': 'Example',
                         'details': {'Language': 'English'}, 'features': []},
        }
        self.matches.write_text(json.dumps(row) + '\n', encoding='utf-8')
        summary = {'gzip_crc_verified': True, 'source_path': str(self.source),
                   'source_bytes': self.source.stat().st_size, 'source_sha256': digest(self.source),
                   'source_url': 'https://example.org/data.gz', 'inventory_products': 1,
                   'matching_rows': 1, 'matched_distinct_products': 1,
                   'download_manifest': str(self.manifest), 'match_output_sha256': digest(self.matches)}
        (self.audit / 'summary.json').write_text(json.dumps(summary), encoding='utf-8')

    def test_candidate_evidence_is_queryable_without_changing_inventory(self):
        self.prepare()
        before = digest(self.inventory)
        result = build(self.audit, self.inventory, self.output)
        self.assertEqual(result['candidate_products'], 1)
        self.assertEqual(result['parent_field_values'], 2)
        with closing(sqlite3.connect(self.output)) as db:
            rows = db.execute('SELECT product_id,field_locator,value_json,line_number,raw_line_sha256 '
                              'FROM product_parent_field_candidate ORDER BY field_locator').fetchall()
            self.assertEqual(rows, [('B000000001', 'details.Language', '"English"', 3, 'a' * 64),
                                    ('B000000001', 'title', '"Example"', 3, 'a' * 64)])
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
        self.assertEqual(digest(self.inventory), before)
        with self.assertRaises(FileExistsError):
            build(self.audit, self.inventory, self.output)

    def test_rejects_mismatched_parent_id_without_output(self):
        self.prepare(parent_asin='B000000002')
        with self.assertRaises(ValueError):
            build(self.audit, self.inventory, self.output)
        self.assertFalse(self.output.exists())

    def test_rejects_changed_matches_without_output(self):
        self.prepare()
        with self.matches.open('a', encoding='utf-8') as stream:
            stream.write('changed\n')
        with self.assertRaises(ValueError):
            build(self.audit, self.inventory, self.output)
        self.assertFalse(self.output.exists())


if __name__ == '__main__':
    unittest.main()
