"""Import audited review-to-parent links without promoting parent metadata to child facts."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3

try:
    from .audit_review_parent_links import META, OUT, REVIEWS, sha
except ImportError:
    from audit_review_parent_links import META, OUT, REVIEWS, sha


def integrate(db_path, reviews, metadata, links_path, summary):
    if sha(reviews) != summary['review_sha256'] or sha(metadata) != summary['metadata_sha256']:
        raise ValueError('Source archive hash differs from audit')
    if sha(links_path) != summary['output_sha256']:
        raise ValueError('Audit output hash mismatch')
    with closing(sqlite3.connect(db_path.resolve().as_uri() + '?mode=rw', uri=True)) as db:
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('BEGIN IMMEDIATE')
        try:
            db.execute('''CREATE TABLE IF NOT EXISTS sup_review_parent_link (
                product_id TEXT NOT NULL REFERENCES product(product_id), parent_asin TEXT NOT NULL,
                review_source_sha256 TEXT NOT NULL, review_url TEXT NOT NULL, review_count INTEGER NOT NULL,
                review_line INTEGER NOT NULL, review_start INTEGER NOT NULL, review_end INTEGER NOT NULL,
                review_raw_sha256 TEXT NOT NULL, PRIMARY KEY(product_id,parent_asin,review_source_sha256))''')
            db.execute('''CREATE TABLE IF NOT EXISTS sup_review_parent_metadata (
                metadata_source_sha256 TEXT NOT NULL, metadata_url TEXT NOT NULL, line_number INTEGER NOT NULL,
                parent_asin TEXT NOT NULL, uncompressed_start INTEGER NOT NULL, uncompressed_end INTEGER NOT NULL,
                raw_sha256 TEXT NOT NULL, raw_json TEXT NOT NULL, PRIMARY KEY(metadata_source_sha256,line_number))''')
            db.execute('CREATE INDEX IF NOT EXISTS ix_review_parent_metadata ON sup_review_parent_metadata(parent_asin)')
            inserted_links = inserted_metadata = seen = 0
            with links_path.open(encoding='utf-8') as stream:
                for line in stream:
                    item = json.loads(line)
                    values = (item['product_id'], item['parent_asin'], summary['review_sha256'], summary['review_url'],
                              item['review_count'], item['review_line'], item['review_start'], item['review_end'], item['review_raw_sha256'])
                    if values[4] < 1 or values[5] < 1 or values[7] <= values[6]:
                        raise ValueError('Invalid review evidence')
                    inserted_links += db.execute('INSERT OR IGNORE INTO sup_review_parent_link VALUES (?,?,?,?,?,?,?,?,?)', values).rowcount
                    actual = db.execute('SELECT * FROM sup_review_parent_link WHERE product_id=? AND parent_asin=? AND review_source_sha256=?', values[:3]).fetchone()
                    if actual != values:
                        raise ValueError(f'Conflicting review link: {values[:3]}')
                    for record in item['metadata_records']:
                        if record['record'].get('parent_asin') != item['parent_asin']:
                            raise ValueError('Metadata parent does not match review parent')
                        meta = (summary['metadata_sha256'], summary['metadata_url'], record['line'], item['parent_asin'],
                                record['start'], record['end'], record['raw_sha256'],
                                json.dumps(record['record'], ensure_ascii=False, sort_keys=True, separators=(',', ':')))
                        inserted_metadata += db.execute('INSERT OR IGNORE INTO sup_review_parent_metadata VALUES (?,?,?,?,?,?,?,?)', meta).rowcount
                        actual = db.execute('SELECT * FROM sup_review_parent_metadata WHERE metadata_source_sha256=? AND line_number=?', (meta[0], meta[2])).fetchone()
                        if actual != meta:
                            raise ValueError(f'Conflicting metadata line: {meta[2]}')
                    seen += 1
            if seen != summary['distinct_product_parent_pairs']:
                raise ValueError('Audit row count mismatch')
            if db.execute('PRAGMA foreign_key_check(sup_review_parent_link)').fetchone():
                raise ValueError('Review links contain unknown products')
            db.execute('''CREATE VIEW IF NOT EXISTS sup_review_parent_lineage AS
                SELECT l.*,m.metadata_source_sha256,m.metadata_url,m.line_number AS metadata_line,
                       m.uncompressed_start AS metadata_start,m.uncompressed_end AS metadata_end,
                       m.raw_sha256 AS metadata_raw_sha256,m.raw_json AS parent_metadata_json
                FROM sup_review_parent_link l LEFT JOIN sup_review_parent_metadata m ON l.parent_asin=m.parent_asin''')
            db.commit()
        except Exception:
            db.rollback()
            raise
    return {'completed_at': datetime.now(timezone.utc).isoformat(), 'database': str(db_path.resolve()),
            'inserted_links': inserted_links, 'inserted_metadata': inserted_metadata, 'audited_links': seen,
            'review_sha256': summary['review_sha256'], 'metadata_sha256': summary['metadata_sha256'],
            'scope': 'Parent metadata remains parent-level evidence and does not establish a confirmed child edition or work.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, required=True)
    parser.add_argument('--reviews', type=Path, default=REVIEWS)
    parser.add_argument('--metadata', type=Path, default=META)
    parser.add_argument('--links', type=Path, default=OUT / 'parent_links.jsonl')
    parser.add_argument('--summary', type=Path, default=OUT / 'summary.json')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = integrate(args.db, args.reviews, args.metadata, args.links, json.loads(args.summary.read_text(encoding='utf-8')))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
