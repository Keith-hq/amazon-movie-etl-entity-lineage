"""Build a source-traceable credit supplement for existing warehouse works."""
from __future__ import annotations

import gzip
import hashlib
import json
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import sys


ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / 'reports/ucsd2023_20261214'
INPUT = REPORTS / 'existing_work_new_credits.jsonl'
OUTPUT = REPORTS / 'imdb_credit_supplement.sqlite'
SUMMARY = REPORTS / 'imdb_credit_supplement_summary.json'
WAREHOUSE = Path('D:/datasets/amazon-movie-etl-entity-lineage/acceptance_20261107/warehouse.sqlite')
RAW = Path('D:/datasets/amazon-movie-etl-entity-lineage/raw')


def file_hash(path: Path) -> str:
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def verified_source_rows(records: list[dict], manifests: dict) -> dict[str, int]:
    targets: dict[str, dict[int, tuple[str, str]]] = {}
    for record in records:
        for field, source in (('imdb_person_evidence', 'name.basics.tsv.gz'),
                              ('imdb_credit_evidence', 'title.principals.tsv.gz')):
            evidence = record[field]
            if evidence['source_file_sha256'] != manifests[source]['sha256']:
                raise ValueError('IMDb source identity mismatch')
            value = (evidence['raw_record_sha256'], evidence['raw_tsv'])
            prior = targets.setdefault(source, {}).setdefault(evidence['record_number'], value)
            if prior != value:
                raise ValueError('Inconsistent expected source record')
    counts = {}
    for source, rows in targets.items():
        path = RAW / source
        if file_hash(path) != manifests[source]['sha256']:
            raise ValueError('IMDb source file changed')
        found = 0
        with gzip.open(path, 'rb') as stream:
            next(stream)
            for number, raw in enumerate(stream, 2):
                expected = rows.get(number)
                if expected:
                    if hashlib.sha256(raw).hexdigest() != expected[0] or raw.rstrip(b'\r\n').decode('utf-8') != expected[1]:
                        raise ValueError(f'Source record mismatch: {source}:{number}')
                    found += 1
        if found != len(rows):
            raise ValueError(f'Missing source records: {source}')
        counts[source] = found
        print(json.dumps({'source': source, 'verified_rows': found}), flush=True)
    return counts


def main() -> None:
    if OUTPUT.exists() or SUMMARY.exists():
        raise FileExistsError('Refusing to overwrite an existing supplement')
    evidence_summary = json.loads((REPORTS / 'existing_work_new_credits_summary.json').read_text(encoding='utf-8'))
    manifests = json.loads((REPORTS / 'imdb_work_candidates_summary.json').read_text(encoding='utf-8'))['imdb_source_manifests']
    if file_hash(INPUT) != evidence_summary['output_sha256']:
        raise ValueError('Credit evidence hash does not match its summary')
    with INPUT.open(encoding='utf-8') as stream:
        records = [json.loads(line) for line in stream if line.strip()]
    if len(records) != evidence_summary['new_unique_credits']:
        raise ValueError('Credit evidence count mismatch')
    verified = verified_source_rows(records, manifests)
    with closing(sqlite3.connect(WAREHOUSE.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        works = {movie: imdb for movie, imdb in db.execute('SELECT movie_id,imdb_id FROM movie WHERE imdb_id IS NOT NULL')}
        existing = {(movie, person, role) for movie, person, role in db.execute('''
            SELECT mp.movie_id,p.external_id,mp.role FROM movie_person mp
            JOIN person p ON p.person_id=mp.person_id WHERE p.external_id IS NOT NULL
        ''')}
    with closing(sqlite3.connect(OUTPUT)) as db:
        db.execute('PRAGMA foreign_keys=ON')
        db.executescript('''
            CREATE TABLE existing_work (movie_id TEXT PRIMARY KEY, imdb_id TEXT UNIQUE NOT NULL);
            CREATE TABLE person (external_id TEXT PRIMARY KEY, canonical_name TEXT NOT NULL);
            CREATE TABLE source_record (
                source_sha256 TEXT NOT NULL, line_number INTEGER NOT NULL,
                raw_sha256 TEXT NOT NULL, source_url TEXT NOT NULL, raw_tsv TEXT NOT NULL,
                PRIMARY KEY(source_sha256,line_number)
            );
            CREATE TABLE credit_assertion (
                movie_id TEXT NOT NULL REFERENCES existing_work(movie_id),
                person_id TEXT NOT NULL REFERENCES person(external_id), role TEXT NOT NULL,
                billing_order INTEGER, discovered_via_product_id TEXT NOT NULL,
                person_source_sha256 TEXT NOT NULL, person_source_line INTEGER NOT NULL,
                credit_source_sha256 TEXT NOT NULL, credit_source_line INTEGER NOT NULL,
                PRIMARY KEY(movie_id,person_id,role),
                FOREIGN KEY(person_source_sha256,person_source_line) REFERENCES source_record(source_sha256,line_number),
                FOREIGN KEY(credit_source_sha256,credit_source_line) REFERENCES source_record(source_sha256,line_number)
            );
            CREATE VIEW credit_lineage AS
                SELECT c.movie_id,w.imdb_id,c.person_id,p.canonical_name,c.role,c.billing_order,
                       c.discovered_via_product_id,
                       ps.source_url AS person_url,ps.source_sha256 AS person_file_sha256,
                       ps.line_number AS person_line,ps.raw_sha256 AS person_row_sha256,ps.raw_tsv AS person_raw_tsv,
                       cs.source_url AS credit_url,cs.source_sha256 AS credit_file_sha256,
                       cs.line_number AS credit_line,cs.raw_sha256 AS credit_row_sha256,cs.raw_tsv AS credit_raw_tsv
                FROM credit_assertion c JOIN existing_work w USING(movie_id)
                JOIN person p ON c.person_id=p.external_id
                JOIN source_record ps ON c.person_source_sha256=ps.source_sha256 AND c.person_source_line=ps.line_number
                JOIN source_record cs ON c.credit_source_sha256=cs.source_sha256 AND c.credit_source_line=cs.line_number;
        ''')
        def ingest() -> int:
            inserted = 0
            for record in records:
                movie, imdb, person, role = (record['movie_id'], record['imdb_id'], record['person_external_id'], record['role'])
                if works.get(movie) != imdb or (movie, person, role) in existing or role != 'cast':
                    raise ValueError('Existing work identity or credit precondition changed')
                if record['imdb_person_evidence']['nconst'] != person or record['imdb_credit_evidence']['tconst'] != imdb:
                    raise ValueError('IMDb credit identity mismatch')
                if role == 'cast' and (record['imdb_credit_evidence']['nconst'] != person or record['imdb_credit_evidence']['category'] not in {'actor', 'actress'}):
                    raise ValueError('IMDb credit role mismatch')
                db.execute('INSERT OR IGNORE INTO existing_work VALUES (?,?)', (movie, imdb))
                db.execute('INSERT OR IGNORE INTO person VALUES (?,?)', (person, record['person_name']))
                actual_name = db.execute('SELECT canonical_name FROM person WHERE external_id=?', (person,)).fetchone()[0]
                if actual_name != record['person_name']:
                    raise ValueError('Conflicting names for the same IMDb person ID')
                for evidence in (record['imdb_person_evidence'], record['imdb_credit_evidence']):
                    db.execute('INSERT OR IGNORE INTO source_record VALUES (?,?,?,?,?)',
                               (evidence['source_file_sha256'], evidence['record_number'], evidence['raw_record_sha256'], evidence['source_url'], evidence['raw_tsv']))
                p, c = record['imdb_person_evidence'], record['imdb_credit_evidence']
                inserted += db.execute('INSERT OR IGNORE INTO credit_assertion VALUES (?,?,?,?,?,?,?,?,?)',
                    (movie, person, role, record['billing_order'], record['source_product_id'],
                     p['source_file_sha256'], p['record_number'], c['source_file_sha256'], c['record_number'])).rowcount
            return inserted
        with db:
            inserted = ingest()
            second = ingest()
            if inserted != len(records) or second:
                raise ValueError('Credit replay is not idempotent')
            if db.execute('PRAGMA foreign_key_check').fetchall() or db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise ValueError('Supplement integrity check failed')
            result_count = db.execute('SELECT COUNT(*) FROM credit_lineage').fetchone()[0]
            if result_count != inserted:
                raise ValueError('Every credit must resolve both source records')
    summary = {'generated_at': datetime.now(timezone.utc).isoformat(), 'output': str(OUTPUT),
               'output_sha256': file_hash(OUTPUT), 'bytes': OUTPUT.stat().st_size,
               'source_warehouse': str(WAREHOUSE), 'input_sha256': evidence_summary['output_sha256'],
               'verified_raw_source_rows': verified, 'credits': inserted, 'replay_inserted': second,
               'scope': 'Source-backed IMDb work-person assertions for existing warehouse movies, stored in an independent supplement with field-level source records; not merged into the production warehouse.',
               'query': 'SELECT * FROM credit_lineage WHERE movie_id = ?'}
    SUMMARY.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        raise
