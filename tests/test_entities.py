"""Synthetic regression tests; these are not human matching evaluation labels."""
import hashlib
import json
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from amazon_etl.entities import (evaluate_pairs, impact, integrate, person_lineage,
                                 predict_pair, product_lineage, query_lineage, connection, audit_entities,
                                 finalize_ucsd_feed, canonical)


class EntityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = self.root / 'test.sqlite'
        with connection(self.db) as db:
            db.execute('CREATE TABLE product(product_id TEXT PRIMARY KEY)')

    def write(self, rows, name='input.jsonl'):
        path = self.root / name
        path.write_text(''.join(json.dumps(r) + '\n' for r in rows), encoding='utf-8')
        with connection(self.db) as db:
            db.executemany('INSERT OR IGNORE INTO product(product_id) VALUES (?)', [(r['product_id'],) for r in rows])
        return path

    def row(self, product='P1', **work):
        result = {'source_id': 'page:' + product, 'source_kind': 'synthetic_fixture',
                  'url': 'https://example.invalid/' + product, 'snapshot_sha256': 'a' * 64,
                  'acquired_at': '2026-10-24T00:00:00+00:00', 'product_id': product,
                  'classification': 'movie', 'title': 'A Work', 'year': 2000,
                  'imdb_id': 'tt1234567', 'directors': [{'name': 'Director', 'external_id': 'nm1234567'}]}
        result.update(work)
        return result

    def scalar(self, query, args=()):
        with connection(self.db) as db:
            return db.execute(query, args).fetchone()[0]

    def test_versions_merge_and_remakes_never_merge(self):
        rows = [self.row(), self.row('P2', edition={'format': 'Blu-ray'}),
                self.row('P3', year=2020, imdb_id='tt7654321')]
        integrate(self.db, self.write(rows))
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM movie'), 2)
        self.assertEqual(self.scalar('SELECT COUNT(DISTINCT movie_id) FROM product_movie WHERE product_id IN (\'P1\',\'P2\')'), 1)
        self.assertGreater(self.scalar('SELECT COUNT(*) FROM merge_decision WHERE decision=\'do_not_merge\''), 0)

    def test_missing_year_title_only_and_untrusted_ids_do_not_merge(self):
        rows = [self.row('P1', imdb_id=None, year=None), self.row('P2', imdb_id=None, year=None),
                self.row('P3', source_kind='unverified_feed'), self.row('P4', source_kind='unverified_feed')]
        integrate(self.db, self.write(rows))
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM movie'), 4)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM movie WHERE release_date IS NOT NULL'), 0)

    def test_name_collision_multiple_roles_and_explicit_starring(self):
        rows = [self.row('P1', directors=[{'name': 'Alex Lee'}], cast=[{'name': 'Alex Lee'}]),
                self.row('P2', directors=[{'name': 'D. One', 'external_id': 'nm1234567'}],
                         cast=[{'name': 'Director One', 'external_id': 'nm1234567'}],
                         starring=[{'name': 'Director One', 'external_id': 'nm1234567'}])]
        integrate(self.db, self.write(rows))
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM person'), 3)
        self.assertEqual(self.scalar('SELECT COUNT(DISTINCT role) FROM movie_person WHERE person_id=(SELECT person_id FROM person WHERE external_id=\'nm1234567\')'), 3)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM person_alias WHERE person_id=(SELECT person_id FROM person WHERE external_id=\'nm1234567\')'), 2)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM movie_person WHERE role=\'starring\''), 1)

    def test_year_precision_and_product_dates_are_separate(self):
        rows = [self.row(edition={'product_release_date': '2010-01-01'})]
        integrate(self.db, self.write(rows))
        self.assertIsNone(self.scalar('SELECT release_date FROM movie'))
        self.assertEqual(self.scalar('SELECT release_precision FROM movie'), 'year')
        movie = self.scalar('SELECT movie_id FROM movie')
        self.assertEqual(query_lineage(self.db, 'movie', movie, 'release_year')['final_values'], [2000])
        self.assertEqual(query_lineage(self.db, 'product', 'P1', 'edition.product_release_date')['final_values'], ['2010-01-01'])

    def test_date_precision_validation_and_semantics(self):
        rows = [self.row('P1', release_date='2000-06', release_precision='month', date_semantics='theatrical_release'),
                self.row('P2', imdb_id='tt2345678', release_date='2000-01-01', release_precision='year', date_semantics='original_release'),
                self.row('P3', imdb_id='tt3456789', release_date='2000-05-01', date_semantics='product_release')]
        integrate(self.db, self.write(rows))
        self.assertEqual(self.scalar('SELECT release_date FROM movie WHERE imdb_id=\'tt1234567\''), '2000-06')
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM movie_release'), 1)
        self.assertGreaterEqual(self.scalar('SELECT COUNT(*) FROM entity_quality_issue'), 2)

    def test_year_only_date_input_remains_year_with_missing_full_date(self):
        row = self.row(year=None, release_date='2001', release_precision='year', date_semantics='original_release')
        integrate(self.db, self.write([row]))
        self.assertIsNone(self.scalar('SELECT release_date FROM movie'))
        self.assertEqual(self.scalar('SELECT release_year FROM movie'), 2001)
        self.assertEqual(self.scalar('SELECT release_precision FROM movie'), 'year')
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM movie_release'), 0)
        movie = self.scalar('SELECT movie_id FROM movie')
        lineage = query_lineage(self.db, 'movie', movie, 'release_date')
        self.assertEqual(lineage['final_values'], [])
        self.assertTrue(any(c['missing_reason'] == 'only_year_known' for c in lineage['candidates']))
        self.assertTrue(any(c['raw_value'] == '"2001"' for c in lineage['candidates']))

    def test_conflict_keeps_all_candidates_and_parent_chain(self):
        rows = [self.row('P1', title='First Title'), self.row('P2', title='Second Title')]
        integrate(self.db, self.write(rows))
        movie = self.scalar('SELECT movie_id FROM movie')
        data = query_lineage(self.db, 'movie', movie, 'title')
        self.assertEqual(data['final_values'], [])
        self.assertEqual(data['selections'][0]['decision'], 'conflict')
        self.assertEqual(len(data['candidates']), 4)
        self.assertTrue(all(r['parents'] for r in data['candidates'] if r['stage'] == 'normalized'))
        self.assertIsNone(self.scalar('SELECT title FROM movie'))

    def test_source_change_preserves_history_and_recomputes(self):
        first = self.row(title='Old')
        integrate(self.db, self.write([first]))
        source = self.scalar('SELECT source_record_id FROM source_record')
        changed = self.row(title='New', snapshot_sha256='b' * 64)
        integrate(self.db, self.write([changed], 'changed.jsonl'))
        movie = self.scalar('SELECT movie_id FROM movie')
        lineage = query_lineage(self.db, 'movie', movie, 'title')
        self.assertEqual(lineage['final_values'], ['New'])
        self.assertEqual(len(lineage['candidates']), 4)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM source_record WHERE is_current=1'), 1)
        self.assertTrue(impact(self.db, source))

    def test_partial_rule_upgrade_preserves_other_sources(self):
        a, b = self.row('P1', title='Title A'), self.row('P2', title='Title B')
        integrate(self.db, self.write([a, b]))
        integrate(self.db, self.write([a], 'upgrade.jsonl'), rule_version='1.1.0')
        movie = self.scalar('SELECT movie_id FROM movie')
        data = query_lineage(self.db, 'movie', movie, 'title')
        self.assertEqual(data['selections'][0]['decision'], 'conflict')
        self.assertEqual(len(json.loads(data['selections'][0]['candidate_assertion_ids'])), 2)
        self.assertTrue(audit_entities(self.db, allow_synthetic=True)['passed'])

    def test_atomic_failure_and_idempotency(self):
        path = self.write([self.row()])
        integrate(self.db, path)
        tables = ('movie', 'person', 'field_assertion', 'field_selection', 'merge_decision', 'product_movie', 'movie_person')
        before = {t: self.scalar('SELECT COUNT(*) FROM ' + t) for t in tables}
        result = integrate(self.db, path)
        self.assertEqual(result['inserted_count'], 0)
        self.assertEqual(result['updated_count'], 0)
        self.assertEqual(result['merged_count'], 0)
        self.assertEqual(before, {t: self.scalar('SELECT COUNT(*) FROM ' + t) for t in tables})
        bad = self.row('P3', acquired_at='timezone missing')
        with self.assertRaises(ValueError):
            integrate(self.db, self.write([self.row('P2'), bad], 'bad.jsonl'))
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM source_record'), 1)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM entity_run WHERE status=\'failed\''), 1)

    def test_retry_marks_matching_abandoned_run_interrupted(self):
        path = self.write([self.row()])
        integrate(self.db, path)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        with connection(self.db) as db:
            db.execute(
                'INSERT INTO entity_run(run_id,rule_version,input_path,input_sha256,started_at,status) '
                'VALUES (?,?,?,?,?,?)',
                ('abandoned', '1.0.0', str(path.resolve()), digest,
                 '2026-10-24T00:00:00+00:00', 'running'),
            )
        integrate(self.db, path)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM entity_run WHERE status='interrupted'"), 1)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM entity_run WHERE status='completed'"), 2)

    def test_batch_foreign_keys_remain_enforced_without_full_warehouse_scan(self):
        path = self.write([self.row()])
        def broken_row(integrator, raw, line):
            integrator.db.execute('INSERT INTO source_integration VALUES (?,?)', ('missing-source', '1.0.0'))
        with patch('amazon_etl.entities.Integrator.row', broken_row):
            with self.assertRaises(sqlite3.IntegrityError):
                integrate(self.db, path)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM source_integration'), 0)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM entity_run WHERE status='failed'"), 1)

    def test_entity_integration_respects_other_importer_lock(self):
        from amazon_etl.ingest import ingest_lock
        path = self.write([self.row()])
        with ingest_lock(self.db):
            with self.assertRaises(RuntimeError):
                integrate(self.db, path)

    def test_collection_many_to_many_and_unknown_contents(self):
        rows = [self.row('C1', classification='collection', movies=[{'title': 'A', 'imdb_id': 'tt1234567'}, {'title': 'B', 'imdb_id': 'tt2345678'}]),
                self.row('C2', classification='collection')]
        integrate(self.db, self.write(rows))
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM product_movie'), 2)
        self.assertEqual({r['relation_type'] for r in product_lineage(self.db, 'C1')['mappings']}, {'contains'})
        self.assertEqual(product_lineage(self.db, 'C2')['mappings'], [])

    def test_all_nonempty_canonical_fields_have_current_source_assertions(self):
        integrate(self.db, self.write([self.row(genres=['Drama', 'Sci-Fi'], cast=[{'name': 'Actor'}])]))
        movie = self.scalar('SELECT movie_id FROM movie')
        for field in ('title', 'release_year', 'release_precision', 'imdb_id', 'genres', 'directors', 'cast'):
            lineage = query_lineage(self.db, 'movie', movie, field)
            self.assertTrue(lineage['final_values'], field)
            self.assertTrue(all(c['source_current'] for c in lineage['candidates'] if c['adopted']))
        with connection(self.db) as db:
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(), [])

    def test_five_merge_and_five_nonmerge_examples_and_snapshot_hashes(self):
        base = Path(__file__).resolve().parents[1] / 'data' / 'fixtures'
        rows = [json.loads(line) for line in (base / 'entities.jsonl').read_text(encoding='utf-8').splitlines()]
        for row in rows:
            snapshot = Path(__file__).resolve().parents[1] / row['snapshot_path']
            self.assertEqual(hashlib.sha256(snapshot.read_bytes()).hexdigest(), row['snapshot_sha256'])
        integrate(self.db, self.write(rows))
        examples = json.loads((base / 'entity_examples.json').read_text(encoding='utf-8'))
        for left, right in examples['movie_merge_pairs']:
            a, b = product_lineage(self.db, left)['mappings'], product_lineage(self.db, right)['mappings']
            self.assertEqual(a[0]['movie_id'], b[0]['movie_id'])
        for left, right in examples['movie_do_not_merge_pairs']:
            a, b = product_lineage(self.db, left)['mappings'], product_lineage(self.db, right)['mappings']
            self.assertNotEqual(a[0]['movie_id'], b[0]['movie_id'])
        for pair in examples['person_alias_merge_pairs']:
            self.assertEqual(predict_pair(**pair, entity_type='person'), 'auto_merge')
        for pair in examples['person_do_not_merge_pairs']:
            self.assertEqual(predict_pair(**pair, entity_type='person'), 'do_not_merge')

    def test_evaluator_rejects_unlabelled_synthetic_and_small_samples(self):
        path = self.root / 'eval.jsonl'
        path.write_text(json.dumps({'left': {}, 'right': {}}), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'human'):
            evaluate_pairs(path)
        row = {'pair_id': 'p1', 'annotation_origin': 'human', 'split': 'evaluation', 'annotator': 'test',
               'annotation_method': 'manual_evidence_review', 'human_review_confirmed': True,
               'annotated_at': '2026-10-24T00:00:00+00:00', 'evidence': 'synthetic regression only',
               'left': {}, 'right': {}, 'label': False, 'synthetic': True}
        path.write_text(json.dumps(row), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'Synthetic'):
            evaluate_pairs(path)
        row.pop('synthetic')
        path.write_text(json.dumps(row), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, '100'):
            evaluate_pairs(path)

    def test_programmatic_labels_cannot_impersonate_a_human_review(self):
        path = self.root / 'evaluation.jsonl'
        row = {'pair_id': 'p1', 'annotation_origin': 'human', 'split': 'evaluation',
               'annotator': 'test', 'annotated_at': '2026-11-01T00:00:00+00:00',
               'evidence': 'automatic identifier comparison', 'left': {}, 'right': {}, 'label': False}
        with self.assertRaisesRegex(ValueError, 'human review confirmation'):
            path.write_text(json.dumps(row), encoding='utf-8')
            evaluate_pairs(path)
        row.update(annotation_method='manual_evidence_review', human_review_confirmed=True,
                   annotated_at='2026-11-01T00:00:00')
        with self.assertRaisesRegex(ValueError, 'timezone'):
            path.write_text(json.dumps(row), encoding='utf-8')
            evaluate_pairs(path)

    def test_evaluation_accepts_reviewed_pairs_and_counts_pending_separately(self):
        path = self.root / 'evaluation.jsonl'
        rows = []
        for index in range(100):
            rows.append({'pair_id': str(index), 'annotation_origin': 'human', 'split': 'evaluation',
                         'annotation_method': 'manual_evidence_review', 'human_review_confirmed': True,
                         'annotator': 'test', 'annotated_at': '2026-11-01T00:00:00+00:00',
                         'evidence': 'synthetic regression only', 'label': index < 50,
                         'left': {'imdb_id': f'tt{index + 1000000}'},
                         'right': {'imdb_id': f'tt{index + (1000000 if index < 50 else 2000000)}'}})
        rows.append({'label': None, 'annotation_origin': 'unlabelled', 'split': 'evaluation'})
        path.write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')
        result = evaluate_pairs(path)
        self.assertEqual((result['pairs'], result['pending_pairs']), (100, 1))
        self.assertEqual((result['tp'], result['tn'], result['f1']), (50, 50, 1.0))

    def test_audit_detects_corruption_and_fixture_contamination(self):
        integrate(self.db, self.write([self.row(genres=['Drama'])]))
        self.assertTrue(audit_entities(self.db, allow_synthetic=True)['passed'])
        self.assertFalse(audit_entities(self.db)['passed'])
        with connection(self.db) as db:
            db.execute("UPDATE movie SET release_year=1984")
        audit = audit_entities(self.db, allow_synthetic=True)
        self.assertFalse(audit['passed'])
        self.assertFalse(audit['checks']['canonical_fields'])

    def test_current_relationships_remove_superseded_source_members(self):
        integrate(self.db, self.write([self.row(cast=[{'name': 'Old Person'}])]))
        integrate(self.db, self.write([self.row(snapshot_sha256='b'*64, cast=[])], 'change.jsonl'))
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM movie_person WHERE role='cast'"), 1)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM current_movie_person WHERE role='cast'"), 0)
        self.assertTrue(audit_entities(self.db, allow_synthetic=True)['passed'])

    def test_genre_audit_rejects_unselected_member_evidence(self):
        integrate(self.db, self.write([self.row(genres=['Drama', 'Comedy'])]))
        self.assertTrue(audit_entities(self.db, allow_synthetic=True)['passed'])
        with connection(self.db) as db:
            db.execute("UPDATE field_selection SET is_current=0 WHERE field_name='genres' AND normalized_value=?", (canonical('Drama'),))
        audit = audit_entities(self.db, allow_synthetic=True)
        self.assertFalse(audit['passed'])
        self.assertFalse(audit['checks']['member_evidence'])
        self.assertTrue(any('genre_without_evidence' in e for e in audit['errors'] if isinstance(e, dict)))

    def test_product_classification_current_conflict_and_feed_withdrawal(self):
        with connection(self.db) as db:
            db.execute("ALTER TABLE product ADD COLUMN classification TEXT NOT NULL DEFAULT 'uncertain'")
        integrate(self.db, self.write([self.row(source_kind='ucsd_2018')]))
        self.assertEqual(self.scalar("SELECT classification FROM product WHERE product_id='P1'"), 'movie')
        other = self.row(source_id='other:P1', classification='non_movie', source_kind='ucsd_2018')
        integrate(self.db, self.write([other], 'other.jsonl'))
        self.assertEqual(self.scalar("SELECT classification FROM product WHERE product_id='P1'"), 'uncertain')
        # Simulate the completed importer contracts with one live stable slot.
        feed = 'f'*64
        with connection(self.db) as db:
            db.executescript('''
              CREATE TABLE metadata_file(file_sha256 TEXT PRIMARY KEY,status TEXT,gzip_verified INTEGER,matched_count INTEGER);
              CREATE TABLE metadata_product(source_id TEXT PRIMARY KEY,snapshot_sha256 TEXT);
              CREATE TABLE metadata_feed_member(file_sha256 TEXT,source_id TEXT,raw_evidence_id TEXT);
            ''')
            db.execute('INSERT INTO metadata_file VALUES (?,?,?,?)', (feed, 'completed', 1, 1))
            db.execute('INSERT INTO metadata_product VALUES (?,?)', ('raw:1', 'a'*64))
            db.execute('INSERT INTO metadata_feed_member VALUES (?,?,?)', (feed, 'missing:slot', 'raw:1'))
            db.execute('INSERT INTO metadata_feed_member VALUES (?,?,?)', ('0'*64, 'other:P1', 'raw:1'))
        with self.assertRaisesRegex(ValueError, 'partial integration'):
            finalize_ucsd_feed(self.db, feed)
        with connection(self.db) as db:
            db.execute("UPDATE metadata_feed_member SET source_id='page:P1' WHERE file_sha256=?", (feed,))
        stats = finalize_ucsd_feed(self.db, feed)
        self.assertEqual(stats['retired_count'], 1)
        self.assertEqual(self.scalar("SELECT classification FROM product WHERE product_id='P1'"), 'movie')
        self.assertTrue(audit_entities(self.db)['passed'])

    def test_feed_finalize_preserves_independent_extra_evidence(self):
        """A completed feed may withdraw only source slots it has managed."""
        integrate(self.db, self.write([self.row(source_id='ucsd2018:embedded:P1', source_kind='ucsd_2018')]))
        with connection(self.db) as db:
            db.executescript('''
              CREATE TABLE metadata_file(file_sha256 TEXT PRIMARY KEY,status TEXT,gzip_verified INTEGER,matched_count INTEGER);
              CREATE TABLE metadata_product(source_id TEXT PRIMARY KEY,snapshot_sha256 TEXT);
              CREATE TABLE metadata_feed_member(file_sha256 TEXT,source_id TEXT,raw_evidence_id TEXT);
            ''')
            db.execute('INSERT INTO metadata_file VALUES (?,?,?,?)', ('f'*64, 'completed', 1, 0))
        result = finalize_ucsd_feed(self.db, 'f'*64)
        self.assertEqual(result['retired_count'], 0)
        self.assertEqual(self.scalar("SELECT COUNT(*) FROM source_record WHERE source_id='ucsd2018:embedded:P1' AND is_current=1"), 1)
        self.assertEqual(self.scalar('SELECT COUNT(*) FROM current_product_movie'), 1)

    def test_additional_cross_source_parent_records_are_verified_and_traversable(self):
        from amazon_etl.entities import Integrator, now, canonical
        run = 'cross-source-test-run'
        source = 'src_' + 'a'*32
        raw_tsv = 'tt1234567\tnm1234567\tnm1234568\n'
        dep_hash = hashlib.sha256(raw_tsv.encode()).hexdigest()
        dep = {'source_url':'https://datasets.imdbws.com/title.crew.tsv.gz','source_file_sha256':'b'*64,
               'record_number':42,'raw_record_sha256':dep_hash,'raw_tsv':raw_tsv.rstrip('\n')}
        with connection(self.db) as db:
            from amazon_etl.entities import SCHEMA
            db.executescript(SCHEMA.read_text(encoding='utf-8'))
            db.execute("INSERT INTO entity_run(run_id,rule_version,input_path,input_sha256,started_at,status) VALUES (?,?,?,?,?,?)", (run,'1.0.0','test','c'*64,now(),'running'))
            db.execute("INSERT INTO source_record VALUES (?,?,?,?,?,?,?,?,?,?,?)",(source,'source','imdb_dataset','https://example.invalid/','d'*64,'e'*64,now(),'line:1','{}',1,run))
        with connection(self.db) as db:
            integrator = Integrator(db,run,'1.0.0')
            integrator.assertion('movie','m1','directors','Director','person1',source,'director[0]',evidence={'dependencies':[dep]})
        with connection(self.db) as db:
            deps=db.execute("SELECT s.source_kind,s.source_id,a.stage,a.raw_value FROM source_record s JOIN field_assertion a USING(source_record_id) WHERE s.source_kind='imdb_dataset_evidence'").fetchall()
            self.assertEqual(len(deps),1)
            self.assertEqual(deps[0][0],'imdb_dataset_evidence')
            self.assertEqual(deps[0][2],'extracted')
            self.assertEqual(deps[0][3],canonical(raw_tsv.rstrip('\n')))
            edge=db.execute("SELECT COUNT(*) FROM assertion_edge WHERE operation='cross_source_identity_resolution'").fetchone()[0]
            self.assertEqual(edge,1)
        dep['raw_tsv']='corrupt'
        with self.assertRaisesRegex(ValueError,'does not match'):
            with connection(self.db) as db:
                Integrator(db,run,'1.0.0').assertion('movie','m2','directors','Director','person2',source,'director[0]',evidence={'dependencies':[dep]})


if __name__ == '__main__':
    unittest.main()
