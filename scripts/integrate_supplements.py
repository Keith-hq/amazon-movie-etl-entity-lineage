"""Transactionally import traceable supplements without promoting product candidates."""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3

ROOT = Path(__file__).resolve().parents[1]
AUDIT = ROOT / 'reports/ucsd2023_20261214'
EDITION = ROOT / 'reports/edition_audit_20261214'


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


DDL = [
    'CREATE TABLE IF NOT EXISTS sup_source_file (sha256 TEXT PRIMARY KEY,url TEXT NOT NULL,path TEXT NOT NULL,bytes INTEGER NOT NULL,verified_gzip INTEGER NOT NULL,acquired_at TEXT,acquired_at_basis TEXT NOT NULL)',
    'CREATE TABLE IF NOT EXISTS sup_parent_record (source_id TEXT PRIMARY KEY,source_sha256 TEXT NOT NULL REFERENCES sup_source_file(sha256),line_number INTEGER NOT NULL,uncompressed_start INTEGER NOT NULL,uncompressed_end INTEGER NOT NULL,raw_line_sha256 TEXT NOT NULL,parent_asin TEXT NOT NULL,raw_json TEXT NOT NULL,UNIQUE(source_sha256,line_number))',
    'CREATE TABLE IF NOT EXISTS sup_inventory_candidate (product_id TEXT NOT NULL REFERENCES product(product_id),source_id TEXT NOT NULL REFERENCES sup_parent_record(source_id),matching_basis TEXT NOT NULL,already_mapped_to_work INTEGER NOT NULL,PRIMARY KEY(product_id,source_id))',
    'CREATE TABLE IF NOT EXISTS sup_parent_field (source_id TEXT NOT NULL REFERENCES sup_parent_record(source_id),field_locator TEXT NOT NULL,value_json TEXT NOT NULL,PRIMARY KEY(source_id,field_locator))',
    'CREATE TABLE IF NOT EXISTS sup_credit_work (movie_id TEXT PRIMARY KEY REFERENCES movie(movie_id),imdb_id TEXT UNIQUE NOT NULL)',
    'CREATE TABLE IF NOT EXISTS sup_credit_person (external_id TEXT PRIMARY KEY,canonical_name TEXT NOT NULL)',
    'CREATE TABLE IF NOT EXISTS sup_credit_source (source_sha256 TEXT NOT NULL,line_number INTEGER NOT NULL,raw_sha256 TEXT NOT NULL,source_url TEXT NOT NULL,raw_tsv TEXT NOT NULL,PRIMARY KEY(source_sha256,line_number))',
    'CREATE TABLE IF NOT EXISTS sup_credit_assertion (movie_id TEXT NOT NULL REFERENCES sup_credit_work(movie_id),person_id TEXT NOT NULL REFERENCES sup_credit_person(external_id),role TEXT NOT NULL,billing_order INTEGER,discovered_via_product_id TEXT NOT NULL,person_source_sha256 TEXT NOT NULL,person_source_line INTEGER NOT NULL,credit_source_sha256 TEXT NOT NULL,credit_source_line INTEGER NOT NULL,PRIMARY KEY(movie_id,person_id,role),FOREIGN KEY(person_source_sha256,person_source_line) REFERENCES sup_credit_source(source_sha256,line_number),FOREIGN KEY(credit_source_sha256,credit_source_line) REFERENCES sup_credit_source(source_sha256,line_number))',
    'CREATE TABLE IF NOT EXISTS sup_edition_review (product_id TEXT PRIMARY KEY REFERENCES product(product_id),imdb_id TEXT NOT NULL,comparison TEXT NOT NULL,disposition TEXT NOT NULL,evidence_json TEXT NOT NULL)',
    'CREATE INDEX IF NOT EXISTS ix_sup_parent_asin ON sup_parent_record(parent_asin)',
    'CREATE VIEW IF NOT EXISTS sup_product_field_lineage AS SELECT c.product_id,c.matching_basis,c.already_mapped_to_work,r.parent_asin,f.field_locator,f.value_json,r.source_id,r.line_number,r.raw_line_sha256,r.uncompressed_start,r.uncompressed_end,s.sha256 AS source_sha256,s.url AS source_url,s.acquired_at,s.acquired_at_basis FROM sup_inventory_candidate c JOIN sup_parent_record r USING(source_id) JOIN sup_parent_field f USING(source_id) JOIN sup_source_file s ON r.source_sha256=s.sha256',
    'CREATE VIEW IF NOT EXISTS sup_credit_lineage AS SELECT c.movie_id,w.imdb_id,c.person_id,p.canonical_name,c.role,c.billing_order,c.discovered_via_product_id,ps.source_url AS person_url,ps.source_sha256 AS person_file_sha256,ps.line_number AS person_line,ps.raw_sha256 AS person_row_sha256,ps.raw_tsv AS person_raw_tsv,cs.source_url AS credit_url,cs.source_sha256 AS credit_file_sha256,cs.line_number AS credit_line,cs.raw_sha256 AS credit_row_sha256,cs.raw_tsv AS credit_raw_tsv FROM sup_credit_assertion c JOIN sup_credit_work w USING(movie_id) JOIN sup_credit_person p ON c.person_id=p.external_id JOIN sup_credit_source ps ON c.person_source_sha256=ps.source_sha256 AND c.person_source_line=ps.line_number JOIN sup_credit_source cs ON c.credit_source_sha256=cs.source_sha256 AND c.credit_source_line=cs.line_number',
    "CREATE VIEW IF NOT EXISTS combined_current_cast AS SELECT mp.movie_id,p.external_id AS imdb_person_id,p.canonical_name,mp.role,mp.billing_order,'warehouse_current_selection' AS evidence_origin FROM current_movie_person mp JOIN person p USING(person_id) WHERE mp.role='cast' UNION SELECT movie_id,person_id,canonical_name,role,billing_order,'independent_imdb_assertion' FROM sup_credit_lineage WHERE role='cast'",
]

TABLES = [('sup_source_file','parent.source_file'),('sup_parent_record','parent.parent_record'),
          ('sup_inventory_candidate','parent.inventory_candidate'),('sup_parent_field','parent.parent_field'),
          ('sup_credit_work','credits.existing_work'),('sup_credit_person','credits.person'),
          ('sup_credit_source','credits.source_record'),('sup_credit_assertion','credits.credit_assertion')]


def integrate(db_path, parent_path, credit_path, review_path, expected, historical_path=None):
    paths = [db_path, parent_path, credit_path, review_path] + ([historical_path] if historical_path else [])
    if len({p.resolve() for p in paths}) != len(paths) or not all(p.is_file() for p in paths):
        raise ValueError('Inputs must be distinct existing files')
    if len(expected) != len(paths) - 1:
        raise ValueError('Each input must have an expected SHA-256')
    for path, expected_hash in zip(paths[1:], expected):
        if sha(path) != expected_hash:
            raise ValueError(f'Input hash mismatch: {path}')
    with closing(sqlite3.connect(db_path.resolve().as_uri() + '?mode=rw', uri=True, timeout=30)) as db:
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('ATTACH DATABASE ? AS parent', (parent_path.resolve().as_uri() + '?mode=ro',))
        db.execute('ATTACH DATABASE ? AS credits', (credit_path.resolve().as_uri() + '?mode=ro',))
        if historical_path:
            db.execute('ATTACH DATABASE ? AS historical', (historical_path.resolve().as_uri() + '?mode=ro',))
        mismatch = db.execute('SELECT COUNT(*) FROM credits.existing_work w LEFT JOIN movie m ON m.movie_id=w.movie_id WHERE m.movie_id IS NULL OR m.imdb_id IS NOT w.imdb_id').fetchone()[0]
        missing = db.execute('SELECT COUNT(*) FROM parent.inventory_candidate c LEFT JOIN product p ON p.product_id=c.product_id WHERE p.product_id IS NULL').fetchone()[0]
        if mismatch or missing:
            raise ValueError(f'Warehouse identity mismatch: works={mismatch}, products={missing}')
        if historical_path and db.execute('SELECT COUNT(*) FROM historical.product_record h LEFT JOIN product p ON p.product_id=h.product_id WHERE p.product_id IS NULL').fetchone()[0]:
            raise ValueError('Historical evidence contains products outside this warehouse')
        inserted = {}
        try:
            db.execute('BEGIN IMMEDIATE')
            for statement in DDL:
                db.execute(statement)
            tables = list(TABLES)
            if historical_path:
                db.execute('CREATE TABLE IF NOT EXISTS sup_historical_source (sha256 TEXT PRIMARY KEY,url TEXT NOT NULL,bytes INTEGER NOT NULL,acquired_at TEXT)')
                db.execute('CREATE TABLE IF NOT EXISTS sup_historical_record (source_sha256 TEXT NOT NULL REFERENCES sup_historical_source(sha256),line_number INTEGER NOT NULL,product_id TEXT NOT NULL REFERENCES product(product_id),uncompressed_start INTEGER NOT NULL,uncompressed_end INTEGER NOT NULL,raw_line_sha256 TEXT NOT NULL,raw_json TEXT NOT NULL,PRIMARY KEY(source_sha256,line_number))')
                db.execute('CREATE INDEX IF NOT EXISTS ix_sup_historical_product ON sup_historical_record(product_id)')
                tables += [('sup_historical_source','historical.source_file'),('sup_historical_record','historical.product_record')]
            for target, source in tables:
                print(f'Importing {target}', flush=True)
                source_count = db.execute(f'SELECT COUNT(*) FROM {source}').fetchone()[0]
                before = db.total_changes
                db.execute(f'INSERT OR IGNORE INTO {target} SELECT * FROM {source}')
                inserted[target] = db.total_changes - before
                # Replay must not silently mask changed data under existing keys.
                if inserted[target] != source_count:
                    columns = [row[1] for row in db.execute(f'PRAGMA table_info({target})')]
                    same_row = ' AND '.join(f'd."{name}" IS s."{name}"' for name in columns)
                    difference = db.execute(f'SELECT COUNT(*) FROM {source} s WHERE NOT EXISTS (SELECT 1 FROM {target} d WHERE {same_row})').fetchone()[0]
                    if difference:
                        raise ValueError(f'Existing supplement conflicts with source: {target}: {difference}')
            with review_path.open(encoding='utf-8') as stream:
                for line in stream:
                    row = json.loads(line)
                    values = (row['product_id'], row['imdb_id'], row['comparison'], row['disposition'],
                              json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(',', ':')))
                    db.execute('INSERT OR IGNORE INTO sup_edition_review VALUES (?,?,?,?,?)', values)
                    if db.execute('SELECT * FROM sup_edition_review WHERE product_id=?', (values[0],)).fetchone() != values:
                        raise ValueError(f'Conflicting edition review: {values[0]}')
            for target, _ in tables:
                foreign = db.execute(f'PRAGMA foreign_key_check({target})').fetchmany(5)
                if foreign:
                    raise ValueError(f'Foreign key errors in {target}: {foreign}')
            foreign = db.execute('PRAGMA foreign_key_check(sup_edition_review)').fetchmany(5)
            if foreign:
                raise ValueError(f'Foreign key errors in edition review: {foreign}')
            counts = {target: db.execute(f'SELECT COUNT(*) FROM {target}').fetchone()[0] for target, _ in tables}
            counts['sup_edition_review'] = db.execute('SELECT COUNT(*) FROM sup_edition_review').fetchone()[0]
            db.commit()
        except Exception:
            db.rollback()
            raise
    return {'completed_at': datetime.now(timezone.utc).isoformat(), 'database': str(db_path.resolve()),
            'input_sha256': expected, 'inserted': inserted, 'counts': counts,
            'scope': 'Parent records and pending edition candidates remain evidence, not confirmed product mappings. IMDb credits remain source-backed assertions and are exposed by combined_current_cast.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, required=True)
    parser.add_argument('--parent', type=Path, default=AUDIT / 'supplement.sqlite')
    parser.add_argument('--credits', type=Path, default=AUDIT / 'imdb_credit_supplement.sqlite')
    parser.add_argument('--review', type=Path, default=EDITION / 'edition_review.jsonl')
    parser.add_argument('--historical', type=Path, default=EDITION / 'historical_products.sqlite')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    expected = [json.loads((AUDIT / 'supplement_summary.json').read_text(encoding='utf-8'))['output_sha256'],
                json.loads((AUDIT / 'imdb_credit_supplement_summary.json').read_text(encoding='utf-8'))['output_sha256'],
                json.loads((EDITION / 'summary.json').read_text(encoding='utf-8'))['output_sha256'],
                json.loads((EDITION / 'historical_products.summary.json').read_text(encoding='utf-8'))['output_sha256']]
    result = integrate(args.db, args.parent, args.credits, args.review, expected, args.historical)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
