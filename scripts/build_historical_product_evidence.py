"""Extract every historical UCSD metadata row whose ASIN is in the review inventory."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import sqlite3


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=Path('D:/datasets/amazon-movie-etl-entity-lineage/raw/meta_Movies_and_TV.json.gz'))
    parser.add_argument('--inventory-db', type=Path, default=Path('D:/datasets/amazon-movie-etl-entity-lineage/warehouse.sqlite'))
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError(args.output)
    manifest = json.loads(Path(str(args.source) + '.manifest.json').read_text(encoding='utf-8-sig'))
    source_hash = sha(args.source)
    if source_hash != manifest['sha256'] or args.source.stat().st_size != manifest['bytes']:
        raise ValueError('Source does not match recorded hash and size')
    with sqlite3.connect(args.inventory_db.resolve().as_uri() + '?mode=ro', uri=True) as db:
        inventory = {r[0] for r in db.execute('SELECT product_id FROM product')}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    counts = Counter()
    products = set()
    offsets = 0
    with sqlite3.connect(args.output) as db:
        db.executescript('''
            CREATE TABLE source_file (sha256 TEXT PRIMARY KEY,url TEXT NOT NULL,bytes INTEGER NOT NULL,acquired_at TEXT);
            CREATE TABLE product_record (source_sha256 TEXT NOT NULL REFERENCES source_file(sha256),line_number INTEGER NOT NULL,
                product_id TEXT NOT NULL,uncompressed_start INTEGER NOT NULL,uncompressed_end INTEGER NOT NULL,
                raw_line_sha256 TEXT NOT NULL,raw_json TEXT NOT NULL,PRIMARY KEY(source_sha256,line_number));
            CREATE INDEX ix_historical_product ON product_record(product_id);
        ''')
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('INSERT INTO source_file VALUES (?,?,?,?)', (source_hash,manifest['url'],manifest['bytes'],manifest.get('acquired_at')))
        with gzip.open(args.source, 'rb') as source:
            for number, raw in enumerate(source, 1):
                start = offsets
                offsets += len(raw)
                record = json.loads(raw)
                counts['source_rows'] += 1
                product_id = record.get('asin')
                if product_id not in inventory:
                    continue
                db.execute('INSERT INTO product_record VALUES (?,?,?,?,?,?,?)', (source_hash,number,product_id,start,offsets,
                    hashlib.sha256(raw).hexdigest(),raw.rstrip(b'\r\n').decode('utf-8')))
                products.add(product_id)
                counts['matched_rows'] += 1
                if record.get('title'):
                    counts['matched_rows_with_title'] += 1
        if db.execute('PRAGMA foreign_key_check').fetchall() or db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise ValueError('Output integrity check failed')
    result = {'created_at': datetime.now(timezone.utc).isoformat(), 'source_url': manifest['url'],
              'source_sha256': source_hash, 'source_bytes': manifest['bytes'], 'gzip_crc_verified': True,
              'inventory_products': len(inventory), 'distinct_products': len(products), 'counts': dict(counts),
              'output': str(args.output.resolve()), 'output_bytes': args.output.stat().st_size, 'output_sha256': sha(args.output),
              'scope': 'Historical metadata indexed by its ASIN. A metadata row is not a live page request and does not itself establish a movie match.'}
    summary_path = args.output.with_suffix('.summary.json')
    if summary_path.exists():
        raise FileExistsError(summary_path)
    summary_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
