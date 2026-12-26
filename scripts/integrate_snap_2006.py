"""Import verified SNAP historical product matches as source evidence."""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / 'reports/snap_2006_audit'
RAW = Path('D:/datasets/amazon-movie-etl-entity-lineage/raw/amazon-meta-2006.txt.gz')


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def integrate(db_path, raw_path, matches_path, summary):
    if sha(raw_path) != summary['source_sha256'] or raw_path.stat().st_size != summary['source_bytes']:
        raise ValueError('Source archive differs from verified audit')
    if sha(matches_path) != summary['output_sha256'] or not summary['gzip_crc_verified']:
        raise ValueError('Match file differs from verified audit')
    rows = []
    with matches_path.open(encoding='utf-8') as stream:
        for line in stream:
            item = json.loads(line)
            if item['source_sha256'] != summary['source_sha256'] or item['match_basis'] != 'exact_asin':
                raise ValueError('Match provenance differs from audit')
            rows.append((item['product_id'],item['source_sha256'],item['source_record_id'],item['title'],item['group'],
                         int(item['discontinued']),item['uncompressed_start'],item['uncompressed_end'],
                         item['raw_record_sha256'],item['source_url']))
    if len(rows) != summary['counts']['matched_records'] or len({r[0] for r in rows}) != summary['newly_matched_products']:
        raise ValueError('Match counts differ from audit')
    with closing(sqlite3.connect(db_path.resolve().as_uri() + '?mode=rw', uri=True)) as db:
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('BEGIN IMMEDIATE')
        try:
            db.execute('''CREATE TABLE IF NOT EXISTS sup_snap_2006_product (
                product_id TEXT NOT NULL REFERENCES product(product_id),source_sha256 TEXT NOT NULL,
                source_record_id TEXT NOT NULL,title TEXT,product_group TEXT,discontinued INTEGER NOT NULL,
                uncompressed_start INTEGER NOT NULL,uncompressed_end INTEGER NOT NULL,
                raw_record_sha256 TEXT NOT NULL,source_url TEXT NOT NULL,
                PRIMARY KEY(source_sha256,source_record_id))''')
            db.execute('CREATE INDEX IF NOT EXISTS ix_sup_snap_2006_product ON sup_snap_2006_product(product_id)')
            inserted = 0
            for row in rows:
                inserted += db.execute('INSERT OR IGNORE INTO sup_snap_2006_product VALUES (?,?,?,?,?,?,?,?,?,?)', row).rowcount
                actual = db.execute('SELECT * FROM sup_snap_2006_product WHERE source_sha256=? AND source_record_id=?', (row[1],row[2])).fetchone()
                if actual != row:
                    raise ValueError(f'Conflicting record {row[2]}')
            errors = db.execute('PRAGMA foreign_key_check(sup_snap_2006_product)').fetchmany(5)
            if errors:
                raise ValueError(f'Foreign key errors: {errors}')
            total = db.execute('SELECT COUNT(*) FROM sup_snap_2006_product').fetchone()[0]
            db.commit()
        except Exception:
            db.rollback()
            raise
    return {'completed_at': datetime.now(timezone.utc).isoformat(), 'database': str(db_path.resolve()),
            'source_sha256': summary['source_sha256'], 'matches_sha256': summary['output_sha256'],
            'inserted': inserted, 'total_rows': total,
            'scope': 'Source product evidence only; no product-to-work relationship was inferred.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, required=True)
    parser.add_argument('--raw', type=Path, default=RAW)
    parser.add_argument('--matches', type=Path, default=REPORT / 'new_source_matches.jsonl')
    parser.add_argument('--summary', type=Path, default=REPORT / 'summary.json')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    summary = json.loads(args.summary.read_text(encoding='utf-8'))
    result = integrate(args.db, args.raw, args.matches, summary)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
