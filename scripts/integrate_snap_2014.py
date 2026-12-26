"""Match and integrate the SNAP 2014 Movies metadata supplement.

The SNAP category file stores one Python dictionary per line (single quotes),
not JSON, so it is parsed with ast.literal_eval.  Every accepted record keeps
its source line, byte range and hash; the table is a supplement and does not
pretend to be a live product-page crawl.
"""
from __future__ import annotations

import argparse
import ast
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DB = Path('D:/datasets/amazon-movie-etl-entity-lineage/warehouse.sqlite')
SOURCE = Path('D:/datasets/amazon-movie-etl-entity-lineage/raw/meta_Movies_and_TV_snap2014.json.gz')
SOURCE_URL = 'https://snap.stanford.edu/data/amazon/productGraph/categoryFiles/meta_Movies_and_TV.json.gz'
OUT = ROOT / 'reports/snap2014_20261224'
BASE_TABLES = ('sup_historical_record', 'sup_inventory_candidate', 'sup_snap_2006_product',
               'sup_review_parent_link', 'sup_page_product')


def now():
    return datetime.now(timezone.utc).isoformat()


def sha_file(path: Path) -> str:
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def tables(con):
    return {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def target_products(db_path: Path):
    with sqlite3.connect(db_path.resolve().as_uri() + '?mode=ro', uri=True) as con:
        existing = tables(con)
        covered = set()
        for table in BASE_TABLES:
            if table in existing:
                covered |= {row[0] for row in con.execute(f'SELECT DISTINCT product_id FROM {table}')}
        rows = con.execute("SELECT product_id FROM product WHERE crawl_status <> 'success'").fetchall()
    return {row[0] for row in rows} - covered


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, default=DB)
    parser.add_argument('--source', type=Path, default=SOURCE)
    parser.add_argument('--output-dir', type=Path, default=OUT)
    parser.add_argument('--audit-only', action='store_true')
    args = parser.parse_args()

    args.output_dir.mkdir(parents=True, exist_ok=True)
    source_hash = sha_file(args.source)
    manifest_path = Path(str(args.source) + '.manifest.json')
    manifest = {}
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding='utf-8-sig'))
        if manifest.get('sha256') != source_hash or manifest.get('bytes') != args.source.stat().st_size:
            raise ValueError('Source does not match its manifest')
    # gzip CRC check over the complete stream.
    with gzip.open(args.source, 'rb') as stream:
        while stream.read(1024 * 1024):
            pass

    target = target_products(args.db)
    matches = {}
    counts = {'source_records': 0, 'parse_errors': 0, 'duplicate_asins': 0}
    offset = 0
    with gzip.open(args.source, 'rb') as stream:
        for number, raw in enumerate(stream, 1):
            start, offset = offset, offset + len(raw)
            counts['source_records'] += 1
            try:
                item = ast.literal_eval(raw.decode('utf-8', errors='replace'))
            except (ValueError, SyntaxError):
                counts['parse_errors'] += 1
                continue
            if not isinstance(item, dict):
                counts['parse_errors'] += 1
                continue
            asin = item.get('asin')
            if asin not in target:
                continue
            if asin in matches:
                counts['duplicate_asins'] += 1
                continue
            matches[asin] = {
                'product_id': asin,
                'title': item.get('title'),
                'categories': item.get('categories'),
                'description': item.get('description'),
                'price': item.get('price'),
                'sales_rank': item.get('salesRank'),
                'im_url': item.get('imUrl'),
                'source_url': SOURCE_URL,
                'source_sha256': source_hash,
                'line_number': number,
                'uncompressed_start': start,
                'uncompressed_end': offset,
                'raw_line_sha256': hashlib.sha256(raw).hexdigest(),
                'match_basis': 'exact_asin',
                'scope': 'Historical SNAP product record, not a live page or confirmed work identity.',
            }

    output = args.output_dir / 'new_source_matches.jsonl'
    with output.open('w', encoding='utf-8', newline='\n') as stream:
        for asin in sorted(matches):
            stream.write(json.dumps(matches[asin], ensure_ascii=False, separators=(',', ':')) + '\n')
    with_title = sum(1 for item in matches.values() if item.get('title'))
    summary = {
        'generated_at': now(),
        'source_url': SOURCE_URL,
        'source_sha256': source_hash,
        'source_bytes': args.source.stat().st_size,
        'gzip_crc_verified': True,
        'target_products': len(target),
        'matched_products': len(matches),
        'matched_with_title': with_title,
        'still_uncovered_before_integration': len(target - set(matches)),
        'counts': counts,
        'output_sha256': sha_file(output),
    }

    if not args.audit_only:
        with sqlite3.connect(args.db.resolve().as_uri() + '?mode=rw', uri=True, timeout=60) as con:
            con.execute('PRAGMA foreign_keys=ON')
            con.execute('BEGIN IMMEDIATE')
            try:
                con.execute("""CREATE TABLE IF NOT EXISTS sup_snap_2014_source (
                    sha256 TEXT PRIMARY KEY, url TEXT NOT NULL, path TEXT NOT NULL,
                    bytes INTEGER NOT NULL, gzip_crc_verified INTEGER NOT NULL, acquired_at TEXT NOT NULL)""")
                con.execute("""CREATE TABLE IF NOT EXISTS sup_snap_2014_product (
                    product_id TEXT PRIMARY KEY REFERENCES product(product_id),
                    source_sha256 TEXT NOT NULL REFERENCES sup_snap_2014_source(sha256),
                    line_number INTEGER NOT NULL, title TEXT, categories_json TEXT,
                    description TEXT, price REAL, sales_rank_json TEXT, im_url TEXT,
                    raw_line_sha256 TEXT NOT NULL, uncompressed_start INTEGER NOT NULL,
                    uncompressed_end INTEGER NOT NULL, source_url TEXT NOT NULL)""")
                con.execute('INSERT OR IGNORE INTO sup_snap_2014_source VALUES(?,?,?,?,?,?)',
                            (source_hash, SOURCE_URL, str(args.source.resolve()), args.source.stat().st_size, 1, now()))
                inserted = 0
                for asin, item in sorted(matches.items()):
                    values = (asin, source_hash, item['line_number'], item['title'],
                              json.dumps(item['categories'], ensure_ascii=False) if item['categories'] is not None else None,
                              item['description'], item['price'],
                              json.dumps(item['sales_rank'], ensure_ascii=False) if item['sales_rank'] is not None else None,
                              item['im_url'], item['raw_line_sha256'], item['uncompressed_start'],
                              item['uncompressed_end'], item['source_url'])
                    existing = con.execute('SELECT * FROM sup_snap_2014_product WHERE product_id=?', (asin,)).fetchone()
                    if existing is None:
                        con.execute('INSERT INTO sup_snap_2014_product VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)', values)
                        inserted += 1
                    elif tuple(existing) != values:
                        raise ValueError(f'Conflicting SNAP 2014 record: {asin}')
                con.commit()
            except Exception:
                con.rollback()
                raise
            summary['inserted_products'] = inserted
            total_covered = con.execute(
                "SELECT COUNT(DISTINCT product_id) FROM ("
                "SELECT product_id FROM sup_historical_record UNION SELECT product_id FROM sup_inventory_candidate "
                "UNION SELECT product_id FROM sup_snap_2006_product UNION SELECT product_id FROM sup_review_parent_link "
                "UNION SELECT product_id FROM sup_page_product UNION SELECT product_id FROM sup_snap_2014_product)").fetchone()[0]
            summary['covered_after'] = total_covered
            summary['uncovered_after'] = con.execute('SELECT COUNT(*) FROM product').fetchone()[0] - total_covered
    (args.output_dir / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
