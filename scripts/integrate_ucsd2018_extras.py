"""Integrate the small UCSD 2018 category metadata files as historical records."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import sqlite3

ROOT = Path(__file__).resolve().parents[1]
DB = Path('D:/datasets/amazon-movie-etl-entity-lineage/warehouse.sqlite')
RAW = Path('D:/datasets/amazon-movie-etl-entity-lineage/raw')
FILES = ('ucsd2018_meta_Video_Games.json.gz', 'ucsd2018_meta_Software.json.gz')
BASE_TABLES = ('sup_historical_record', 'sup_inventory_candidate', 'sup_snap_2006_product',
               'sup_review_parent_link', 'sup_page_product', 'sup_snap_2014_product')


def now():
    return datetime.now(timezone.utc).isoformat()


def sha_file(path: Path) -> str:
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, default=DB)
    parser.add_argument('--output', type=Path, default=ROOT / 'reports/ucsd2018_extras_20261224/summary.json')
    args = parser.parse_args()
    with sqlite3.connect(args.db.resolve().as_uri() + '?mode=ro', uri=True) as con:
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        covered = set()
        for table in BASE_TABLES:
            if table in tables:
                covered |= {r[0] for r in con.execute(f'SELECT DISTINCT product_id FROM {table}')}
        target = {r[0] for r in con.execute("SELECT product_id FROM product WHERE crawl_status <> 'success'")} - covered
    results = []
    for name in FILES:
        path = RAW / name
        manifest = json.loads(Path(str(path) + '.manifest.json').read_text(encoding='utf-8-sig'))
        source_hash = sha_file(path)
        if manifest['sha256'] != source_hash or manifest['bytes'] != path.stat().st_size:
            raise ValueError(f'Manifest mismatch: {path}')
        with gzip.open(path, 'rb') as stream:
            offset = 0
            for number, raw in enumerate(stream, 1):
                start, offset = offset, offset + len(raw)
                try:
                    item = json.loads(raw)
                except ValueError:
                    continue
                asin = item.get('asin')
                if asin not in target:
                    continue
                results.append({'product_id': asin, 'title': item.get('title'), 'source_url': manifest['url'],
                                'source_sha256': source_hash, 'line_number': number,
                                'uncompressed_start': start, 'uncompressed_end': offset,
                                'raw_line_sha256': hashlib.sha256(raw).hexdigest(),
                                'raw_json': raw.decode('utf-8')})
    with sqlite3.connect(args.db.resolve().as_uri() + '?mode=rw', uri=True, timeout=60) as con:
        con.execute('PRAGMA foreign_keys=ON')
        con.execute('BEGIN IMMEDIATE')
        try:
            for result in results:
                con.execute('INSERT OR IGNORE INTO sup_historical_source VALUES(?,?,?,?)',
                            (result['source_sha256'], result['source_url'], (RAW / result['source_url'].rsplit('/', 1)[-1]).stat().st_size, now()))
                con.execute('INSERT OR IGNORE INTO sup_historical_record VALUES(?,?,?,?,?,?,?)',
                            (result['source_sha256'], result['line_number'], result['product_id'],
                             result['uncompressed_start'], result['uncompressed_end'],
                             result['raw_line_sha256'], result['raw_json']))
            con.commit()
        except Exception:
            con.rollback()
            raise
    summary = {'generated_at': now(), 'matched_products': len(results),
               'matched_with_title': sum(1 for r in results if r.get('title')),
               'products': [{'product_id': r['product_id'], 'title': r['title']} for r in results]}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
