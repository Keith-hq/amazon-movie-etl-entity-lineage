"""Independent source readback acceptance against temporary ingested fixtures."""
from __future__ import annotations

from contextlib import closing, redirect_stdout
import gzip
import hashlib
import io
import json
from pathlib import Path
import random
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from amazon_etl.ingest import ingest
from scripts.verify_raw_roundtrip import verify


def record(number, *, encoding='utf-8', eol=b'\n', terminal=True, **changes):
    values = {
        'product/productId': f'B{number:09d}', 'review/userId': f'USER{number}',
        'review/profileName': 'Reader', 'review/helpfulness': '1/2',
        'review/score': '4.0', 'review/time': str(1000000000 + number),
        'review/summary': f'Summary {number}', 'review/text': f'Body {number}',
    }
    values.update(changes)
    raw = eol.join(key.encode('ascii') + b': ' + value.encode(encoding).replace(b'\n', eol)
                    for key, value in values.items())
    return raw + eol if terminal else raw


class RawRoundtripTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.source = self.root / 'movies.txt.gz'
        self.db = self.root / 'warehouse.sqlite'

    def load(self, raw):
        self.source.write_bytes(gzip.compress(raw, mtime=0))
        with redirect_stdout(io.StringIO()):
            result = ingest(self.source, self.db, batch_size=2)
        self.assertEqual(result['status'], 'complete')
        self.assertEqual(result['quarantine_count'], 0)
        return result

    def mutate(self, sql, parameters=()):
        with closing(sqlite3.connect(self.db)) as db:
            with db:
                db.execute(sql, parameters)

    def test_utf8_bom_multiline_fields_body_prefixes_and_no_final_newline(self):
        raw = b'\xef\xbb\xbf' + record(1, **{
            'review/profileName': 'Reader\nsecond display line',
            'review/summary': 'Summary\nreview/score: quoted summary prefix',
            'review/text': '\u4e2d\u6587 caf\u00e9 \U0001f3ac\n\nbody: colons | pipes, commas\nreview/time: quoted\nproduct/productId: not a boundary',
        }) + b'\n' + record(2, terminal=False)
        result = self.load(raw)
        self.assertEqual(result['encoding'], 'utf-8')
        report = verify(self.db, 10)
        self.assertTrue(report['passed'], report['errors'])
        self.assertEqual(report['sample_count'], 2)
        self.assertEqual(report['sampled_records'][0]['raw_start_offset'], 0)
        self.assertEqual(report['sampled_records'][-1]['raw_end_offset'], len(raw))
        self.assertEqual(report['sampled_records'][0]['raw_sha256'], hashlib.sha256(raw[:report['sampled_records'][0]['raw_end_offset']]).hexdigest())

    def test_crlf_and_mixed_line_endings_preserve_profile_summary_and_body(self):
        first = record(1, eol=b'\r\n', **{
            'review/profileName': 'First\nSecond',
            'review/summary': 'first summary\nsecond summary',
            'review/text': 'first body\n\nsecond body',
        })
        raw = first + b'\r\n' + record(2) + b'\n' + record(3, eol=b'\r\n') + b'\r\n\r\n'
        self.load(raw)
        report = verify(self.db, 10)
        self.assertTrue(report['passed'], report['errors'])
        self.assertEqual([row['record_number'] for row in report['sampled_records']], [1, 2, 3])
        self.assertEqual(report['sampled_records'][0]['raw_end_offset'], len(first))

    def test_latin1_is_whole_source_decoding_even_for_earlier_utf8_bytes(self):
        first = record(1, **{'review/text': 'caf\u00e9 in UTF8 bytes'})
        last = record(2, encoding='latin-1', terminal=False, **{
            'review/profileName': 'Ren\u00e9\nDeuxi\u00e8me',
            'review/summary': 'r\u00e9sum\u00e9', 'review/text': 'caf\u00e9\nna\u00efve',
        })
        result = self.load(first + b'\n' + last)
        self.assertEqual(result['encoding'], 'latin-1')
        report = verify(self.db, 10)
        self.assertTrue(report['passed'], report['errors'])

    def test_seeded_sample_always_includes_first_and_last_and_is_read_only(self):
        self.load(b'\n'.join(record(i) for i in range(1, 9)))
        before = hashlib.sha256(self.db.read_bytes()).hexdigest()
        report = verify(self.db, 1)
        expected = sorted({1, 8, *random.Random(report['seed']).sample(range(1, 9), 1)})
        self.assertTrue(report['passed'], report['errors'])
        self.assertEqual([row['record_number'] for row in report['sampled_records']], expected)
        self.assertEqual(report['sampled_records'], verify(self.db, 1)['sampled_records'])
        self.assertEqual(before, hashlib.sha256(self.db.read_bytes()).hexdigest())

    def test_database_field_swap_is_reported(self):
        self.load(record(1))
        self.mutate('UPDATE review SET summary=review_text,review_text=summary')
        report = verify(self.db)
        self.assertFalse(report['passed'])
        self.assertEqual(report['errors'][0]['mismatched_fields'], ['summary', 'review_text'])

    def test_database_ids_are_independently_recomputed(self):
        self.load(record(1))
        for column in ('logical_review_id', 'source_review_id'):
            with self.subTest(column=column):
                with closing(sqlite3.connect(self.db)) as db:
                    original = db.execute('SELECT ' + column + ' FROM review').fetchone()[0]
                self.mutate('UPDATE review SET ' + column + '=?', ('0' * 64,))
                report = verify(self.db)
                self.assertFalse(report['passed'])
                self.assertEqual(report['errors'][0]['mismatched_fields'], [column])
                self.mutate('UPDATE review SET ' + column + '=?', (original,))

    def test_shifted_source_offset_is_rejected(self):
        self.load(record(1))
        self.mutate('UPDATE review SET raw_start_offset=raw_start_offset+1')
        with self.assertRaisesRegex(ValueError, 'Missing expected original field'):
            verify(self.db)

    def test_invalid_or_overlapping_locators_are_rejected_before_unbounded_read(self):
        self.load(record(1) + b'\n' + record(2))
        with closing(sqlite3.connect(self.db)) as db:
            original = db.execute('SELECT raw_start_offset,raw_end_offset FROM review WHERE record_number=1').fetchone()
        for start, end in ((-1, original[1]), (0, 0), (0, -1)):
            with self.subTest(start=start, end=end):
                self.mutate('UPDATE review SET raw_start_offset=?,raw_end_offset=? WHERE record_number=1', (start, end))
                with self.assertRaisesRegex(ValueError, 'Invalid source locator'):
                    verify(self.db)
        self.mutate('UPDATE review SET raw_start_offset=?,raw_end_offset=? WHERE record_number=1', original)
        self.mutate('UPDATE review SET raw_start_offset=0,raw_end_offset=? WHERE record_number=2', (original[1],))
        with self.assertRaisesRegex(ValueError, 'overlap'):
            verify(self.db)

    def test_database_line_numbers_and_encoding_are_verified(self):
        self.load(record(1))
        self.mutate("UPDATE review SET raw_start_line=2,raw_end_line=9,source_encoding='latin-1'")
        report = verify(self.db)
        self.assertFalse(report['passed'])
        self.assertEqual(report['errors'][0]['mismatched_fields'], ['source_encoding', 'raw_start_line', 'raw_end_line'])

    def test_changed_compressed_source_is_rejected(self):
        self.load(record(1))
        self.source.write_bytes(gzip.compress(record(1, **{'review/text': 'changed source'}), mtime=0))
        with self.assertRaisesRegex(ValueError, 'Compressed source changed'):
            verify(self.db)

    def test_incomplete_warehouse_and_invalid_sample_count_are_rejected(self):
        self.load(record(1))
        for count in (0, -1):
            with self.subTest(count=count), self.assertRaisesRegex(ValueError, 'Sample size must be positive'):
                verify(self.db, count)
        self.mutate("UPDATE source_file SET status='interrupted'")
        with self.assertRaisesRegex(ValueError, 'complete single-source warehouse'):
            verify(self.db)

    def test_cli_writes_report_and_returns_failure_for_database_mismatch(self):
        self.load(record(1))
        output = self.root / 'roundtrip.json'
        command = [sys.executable, str(Path(__file__).resolve().parents[1] / 'scripts/verify_raw_roundtrip.py'),
                   '--db', str(self.db), '--output', str(output), '--sample-size', '1']
        first = subprocess.run(command, capture_output=True, text=True, check=False)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertTrue(json.loads(output.read_text(encoding='utf-8'))['passed'])
        self.mutate("UPDATE review SET summary='changed database value'")
        second = subprocess.run(command, capture_output=True, text=True, check=False)
        self.assertEqual(second.returncode, 2, second.stderr)
        report = json.loads(output.read_text(encoding='utf-8'))
        self.assertFalse(report['passed'])
        self.assertEqual(report['errors'][0]['mismatched_fields'], ['summary'])


if __name__ == '__main__':
    unittest.main()
