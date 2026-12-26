"""Regression cases for immutable pilot evidence transfer; fixtures are synthetic."""
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager

from amazon_etl.crawl_import import ATTEMPT_COLUMNS, audit_source, import_pilot
from amazon_etl.crawler import ensure_crawl_schema
from amazon_etl.ingest import connect, initialize, ingest_lock


@contextmanager
def database(path, warehouse=False):
    db = connect(path) if warehouse else sqlite3.connect(path)
    try:
        with db:
            yield db
    finally:
        db.close()


class CrawlImportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / 'pilot.sqlite'
        self.target = self.root / 'warehouse.sqlite'
        self.snapshots = self.root / 'snapshots'
        self.snapshots.mkdir()
        self.products = ('B000000001', 'B000000002')
        with database(self.source) as db:
            ensure_crawl_schema(db)
            for asin in self.products:
                db.execute("INSERT INTO product VALUES (?,'blocked','http_403','uncertain')", (asin,))
            for number, asin in enumerate((None, *self.products)):
                url = 'https://www.amazon.com/robots.txt' if asin is None else 'https://www.amazon.com/dp/' + asin
                body = (url + ' blocked response').encode()
                digest = hashlib.sha256(body).hexdigest()
                path = self.snapshots / (digest + '.html')
                path.write_bytes(body)
                values = ('a' + str(number), 'pilot-session', asin, 'live', url, url, url,
                          hashlib.sha256(url.encode()).hexdigest(), '2026-10-24T12:00:00+00:00',
                          '2026-10-24T12:00:01+00:00', 200 if asin is None else 403,
                          'not_collected' if asin is None else 'blocked',
                          'response_http_200' if asin is None else 'http_403', str(path), digest, 1, 0, '[]', 'test-rule')
                db.execute('INSERT INTO crawl_attempt (' + ','.join(ATTEMPT_COLUMNS) + ') VALUES (' + ','.join('?' for _ in ATTEMPT_COLUMNS) + ')', values)
        with database(self.target, warehouse=True) as db:
            initialize(db)
            db.executemany('INSERT INTO product(product_id) VALUES (?)', [(p,) for p in self.products])

    def run_import(self, **kwargs):
        return import_pilot(self.source, self.target, self.snapshots, expected_products=2, **kwargs)

    def test_preserves_raw_attempts_snapshots_and_repeat_is_idempotent(self):
        first = self.run_import()
        self.assertEqual(first['inserted_attempts'], 3)
        self.assertEqual(first['updated_products'], 2)
        self.assertEqual(first['snapshot_files_verified'], 3)
        with database(self.target) as target, database(self.source) as source:
            self.assertEqual(target.execute('SELECT * FROM crawl_attempt ORDER BY attempt_id').fetchall(),
                             source.execute('SELECT * FROM crawl_attempt ORDER BY attempt_id').fetchall())
            self.assertEqual(target.execute('SELECT COUNT(*) FROM product').fetchone()[0], 2)
            initial_batch = target.execute('SELECT * FROM crawl_import_batch').fetchall()
        second = self.run_import()
        self.assertEqual(second['inserted_attempts'], 0)
        self.assertEqual(second['updated_products'], 0)
        with database(self.target) as db:
            self.assertEqual(db.execute('SELECT * FROM crawl_import_batch').fetchall(), initial_batch)

    def test_missing_inventory_product_rejects_entire_import(self):
        with database(self.target) as db:
            db.execute('DELETE FROM product WHERE product_id=?', (self.products[1],))
        with self.assertRaisesRegex(ValueError, 'refusing to create missing products'):
            self.run_import()
        with database(self.target) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM crawl_attempt').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM product').fetchone()[0], 1)

    def test_corrupt_snapshot_aborts_before_destination_mutation(self):
        next(self.snapshots.glob('*.html')).write_bytes(b'corrupt')
        with self.assertRaisesRegex(ValueError, 'SHA-256 mismatch'):
            self.run_import()
        with database(self.target) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM sqlite_master WHERE name='crawl_attempt'").fetchone()[0], 0)

    def test_existing_attempt_conflict_rolls_back_other_attempts(self):
        with database(self.target) as db:
            ensure_crawl_schema(db)
            with database(self.source) as source:
                row = list(source.execute('SELECT * FROM crawl_attempt WHERE attempt_id=?', ('a2',)).fetchone())
            row[ATTEMPT_COLUMNS.index('reason')] = 'conflicting-import'
            db.execute('INSERT INTO crawl_attempt VALUES (' + ','.join('?' for _ in row) + ')', row)
        with self.assertRaisesRegex(ValueError, 'Conflicting existing crawl attempt ID'):
            self.run_import()
        with database(self.target) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM crawl_attempt').fetchone()[0], 1)

    def test_failure_status_does_not_overwrite_entity_classification(self):
        with database(self.target) as db:
            db.execute("UPDATE product SET classification='movie' WHERE product_id=?", (self.products[0],))
        self.run_import()
        with database(self.target) as db:
            self.assertEqual(db.execute('SELECT classification FROM product WHERE product_id=?', (self.products[0],)).fetchone()[0], 'movie')

    def test_newer_crawl_state_is_not_overwritten_by_old_pilot(self):
        for finished_at in ('2026-10-25T12:00:01+00:00', '2026-10-24T07:00:01-07:00'):
            with self.subTest(finished_at=finished_at):
                with database(self.target) as db:
                    ensure_crawl_schema(db)
                    with database(self.source) as source:
                        row = list(source.execute('SELECT * FROM crawl_attempt WHERE attempt_id=?', ('a1',)).fetchone())
                    row[0] = 'later'
                    row[1] = 'later-session'
                    row[ATTEMPT_COLUMNS.index('finished_at')] = finished_at
                    row[ATTEMPT_COLUMNS.index('crawl_status')] = 'not_found'
                    db.execute('INSERT OR REPLACE INTO crawl_attempt VALUES (' + ','.join('?' for _ in row) + ')', row)
                    db.execute("UPDATE product SET crawl_status='not_found',crawl_reason='newer-state' WHERE product_id=?", (self.products[0],))
                self.run_import()
                with database(self.target) as db:
                    self.assertEqual(db.execute('SELECT crawl_status,crawl_reason FROM product WHERE product_id=?', (self.products[0],)).fetchone(), ('not_found','newer-state'))

    def test_ingest_lock_prevents_concurrent_writer_and_dry_run_is_read_only(self):
        with ingest_lock(self.target):
            with self.assertRaises(RuntimeError):
                self.run_import()
            report = self.run_import(dry_run=True)
        self.assertEqual(report['status'], 'validated_not_imported')
        with database(self.target) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM sqlite_master WHERE name='crawl_attempt'").fetchone()[0], 0)

    def test_shared_snapshot_wrong_row_hash_is_detected(self):
        with database(self.source) as db:
            path, digest = db.execute('SELECT snapshot_path,content_sha256 FROM crawl_attempt WHERE attempt_id=?', ('a1',)).fetchone()
            db.execute('UPDATE crawl_attempt SET snapshot_path=?,content_sha256=? WHERE attempt_id=?', (path, '0'*64, 'a2'))
        with self.assertRaisesRegex(ValueError, 'SHA-256 mismatch'):
            audit_source(self.source, self.snapshots, expected_products=2)

    def test_repeated_pilot_selects_newest_session_for_same_inventory(self):
        with database(self.source) as db:
            rows = db.execute('SELECT * FROM crawl_attempt').fetchall()
            for original in rows:
                row = list(original)
                row[0] = 'new-' + row[0]
                row[1] = 'new-session'
                row[ATTEMPT_COLUMNS.index('started_at')] = '2026-10-25T12:00:00+00:00'
                row[ATTEMPT_COLUMNS.index('finished_at')] = '2026-10-25T12:00:01+00:00'
                db.execute('INSERT INTO crawl_attempt VALUES (' + ','.join('?' for _ in row) + ')', row)
        result = audit_source(self.source, self.snapshots, expected_products=2)
        self.assertEqual(result['session_id'], 'new-session')
        self.assertEqual(result['superseded_session_ids'], ['pilot-session'])
        self.assertEqual(result['attempt_rows'], 3)
        imported = self.run_import()
        self.assertEqual(imported['inserted_attempts'], 3)
        with database(self.source) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM crawl_attempt').fetchone()[0], 6)

    def test_repeated_pilot_rejects_different_inventory(self):
        with database(self.source) as db:
            row = list(db.execute('SELECT * FROM crawl_attempt WHERE attempt_id=?', ('a1',)).fetchone())
            row[0] = 'other-attempt'
            row[1] = 'other-session'
            db.execute('INSERT INTO crawl_attempt VALUES (' + ','.join('?' for _ in row) + ')', row)
        with self.assertRaisesRegex(ValueError, 'different product inventories'):
            self.run_import()

    def test_orphan_page_in_source_is_not_silently_skipped(self):
        with database(self.source) as db:
            row = db.execute('SELECT snapshot_path,content_sha256 FROM crawl_attempt WHERE attempt_id=?', ('a1',)).fetchone()
            db.execute('INSERT INTO product_page VALUES (?,?,?,?,?,?,?,?,?)',
                       ('missing-attempt', self.products[0], 'live', 'https://www.amazon.com/dp/' + self.products[0],
                        row[0], row[1], '{}', 'uncertain', '2026-10-24T12:00:01+00:00'))
        with self.assertRaisesRegex(ValueError, 'foreign key violations: product_page'):
            self.run_import()
        with database(self.target) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM sqlite_master WHERE name='crawl_attempt'").fetchone()[0], 0)


if __name__ == '__main__':
    unittest.main()
