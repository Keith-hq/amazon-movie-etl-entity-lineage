"""Integrate Jina Reader product-page outcomes as an auditable supplementary source.

Every success row must have a stored gzip snapshot whose decompressed SHA-256
matches the recorded content hash.  Failed attempts are kept as attempts and
never count as coverage.
"""
from __future__ import annotations

import argparse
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
OUTCOMES = ROOT / 'reports/page_acquisition_20261225/reader_pool/outcomes.jsonl'
RAW = Path('D:/datasets/amazon-movie-etl-entity-lineage/raw')
STATUS_RANK = {'success': 3, 'not_found': 2, 'parse_failed': 1, 'blocked': 0}

DDL = [
    """CREATE TABLE IF NOT EXISTS sup_reader_source (
        sha256 TEXT PRIMARY KEY, path TEXT NOT NULL, bytes INTEGER NOT NULL,
        acquired_at TEXT NOT NULL, user_agent TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS sup_reader_product (
        product_id TEXT PRIMARY KEY REFERENCES product(product_id),
        reader_url TEXT NOT NULL, target_url TEXT NOT NULL, host TEXT,
        fetched_at TEXT NOT NULL, http_status INTEGER NOT NULL, content_sha256 TEXT NOT NULL,
        snapshot_path TEXT NOT NULL, title TEXT, classification TEXT NOT NULL,
        parsed_json TEXT NOT NULL, source_sha256 TEXT NOT NULL REFERENCES sup_reader_source(sha256))""",
    """CREATE TABLE IF NOT EXISTS sup_reader_field (
        product_id TEXT NOT NULL REFERENCES sup_reader_product(product_id),
        field_locator TEXT NOT NULL, value_json TEXT NOT NULL,
        PRIMARY KEY(product_id, field_locator))""",
    """CREATE TABLE IF NOT EXISTS sup_reader_attempt (
        source_sha256 TEXT NOT NULL REFERENCES sup_reader_source(sha256),
        product_id TEXT NOT NULL, attempt_at TEXT NOT NULL, http_status INTEGER,
        target_url TEXT, host TEXT, crawl_status TEXT NOT NULL, crawl_reason TEXT,
        content_sha256 TEXT, snapshot_path TEXT,
        PRIMARY KEY(source_sha256, product_id, attempt_at))""",
]


def now():
    return datetime.now(timezone.utc).isoformat()


def sha_file(path: Path) -> str:
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def tables(con):
    return {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def latest_outcomes(rows):
    latest = {}
    for row in rows:
        current = latest.get(row['product_id'])
        if current is None or STATUS_RANK.get(row['crawl_status'], -1) >= STATUS_RANK.get(current['crawl_status'], -1):
            latest[row['product_id']] = row
    return latest


def flatten(parsed: dict):
    fields = {'title': parsed.get('title'), 'classification': parsed.get('classification')}
    if parsed.get('format'):
        fields['format'] = parsed['format']
    for key, value in (parsed.get('details') or {}).items():
        fields['detail.' + key] = value
    for key in ('h1', 'header_title', 'format', 'asin_evidence'):
        if (parsed.get('evidence') or {}).get(key) not in (None, '', []):
            fields['evidence.' + key] = parsed['evidence'][key]
    return fields


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, default=DB)
    parser.add_argument('--outcomes', type=Path, default=OUTCOMES)
    parser.add_argument('--raw', type=Path, default=RAW)
    parser.add_argument('--output', type=Path, default=ROOT / 'reports/page_acquisition_20261225/reader_pool/integration.json')
    args = parser.parse_args()

    outcomes_hash = sha_file(args.outcomes)
    rows = []
    with args.outcomes.open(encoding='utf-8') as stream:
        for line in stream:
            if not line.strip():
                continue
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    latest = latest_outcomes(rows)
    user_agents = sorted({row.get('user_agent') or 'unknown' for row in rows})
    snapshot_root = (args.raw / 'reader_pages').resolve()
    verified = {}
    for product, row in latest.items():
        if row.get('crawl_status') != 'success':
            continue
        path = Path(row['snapshot_path']).resolve()
        if snapshot_root not in path.parents or not path.is_file():
            raise ValueError(f'Snapshot outside approved root or missing: {path}')
        body = gzip.decompress(path.read_bytes())
        if hashlib.sha256(body).hexdigest() != row['content_sha256']:
            raise ValueError(f'Snapshot hash mismatch: {path}')
        if not row.get('title'):
            raise ValueError(f'Success outcome without title: {product}')
        verified[product] = row
    print(f'outcomes={len(rows)} products={len(latest)} verified_success={len(verified)}', flush=True)

    with sqlite3.connect(args.db.resolve().as_uri() + '?mode=rw', uri=True, timeout=60) as con:
        con.execute('PRAGMA foreign_keys=ON')
        existing = tables(con)
        covered_before = set()
        for table in ('sup_historical_record', 'sup_inventory_candidate', 'sup_snap_2006_product',
                      'sup_review_parent_link', 'sup_page_product', 'sup_snap_2014_product'):
            if table in existing:
                covered_before |= {r[0] for r in con.execute(f'SELECT DISTINCT product_id FROM {table}')}
        con.execute('BEGIN IMMEDIATE')
        try:
            for statement in DDL:
                con.execute(statement)
            con.execute('INSERT OR IGNORE INTO sup_reader_source(sha256,path,bytes,acquired_at,user_agent) VALUES(?,?,?,?,?)',
                        (outcomes_hash, str(args.outcomes.resolve()), args.outcomes.stat().st_size, now(),
                         json.dumps(user_agents, ensure_ascii=False)))
            inserted_products = 0
            inserted_fields = 0
            alternate = 0
            for product, row in sorted(latest.items()):
                parsed = row.get('parsed') or {}
                parsed_json = json.dumps(parsed, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
                values = (product, row.get('reader_url'), row.get('final_url'), row.get('locale_host'),
                          row.get('fetched_at'), row.get('http_status') or 0, row.get('content_sha256'),
                          row.get('snapshot_path'), row.get('title'), row.get('classification') or 'uncertain',
                          parsed_json, outcomes_hash)
                if row.get('crawl_status') == 'success':
                    existing_row = con.execute('SELECT * FROM sup_reader_product WHERE product_id=?', (product,)).fetchone()
                    if existing_row is None:
                        con.execute('INSERT INTO sup_reader_product VALUES(?,?,?,?,?,?,?,?,?,?,?,?)', values)
                        inserted_products += 1
                        for locator, value in flatten(parsed).items():
                            con.execute('INSERT OR IGNORE INTO sup_reader_field VALUES(?,?,?)',
                                        (product, locator, json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))))
                            inserted_fields += 1
                    elif tuple(existing_row)[:11] != values[:11]:
                        alternate += 1
                con.execute('INSERT OR IGNORE INTO sup_reader_attempt(source_sha256,product_id,attempt_at,http_status,target_url,host,crawl_status,crawl_reason,content_sha256,snapshot_path) VALUES(?,?,?,?,?,?,?,?,?,?)',
                            (outcomes_hash, product, row.get('fetched_at'), row.get('http_status'), row.get('final_url'),
                             row.get('locale_host'), row.get('crawl_status'), row.get('crawl_reason'),
                             row.get('content_sha256'), row.get('snapshot_path')))
                status, reason = row.get('crawl_status'), row.get('crawl_reason')
                if status == 'success':
                    con.execute("UPDATE product SET crawl_status=?, crawl_reason=? WHERE product_id=? AND crawl_status<>'success'",
                                (status, reason, product))
                else:
                    con.execute("UPDATE product SET crawl_status=?, crawl_reason=? WHERE product_id=? AND crawl_status<>'success'",
                                (status, reason, product))
            for table in ('sup_reader_product', 'sup_reader_field', 'sup_reader_attempt', 'sup_reader_source'):
                foreign = con.execute(f'PRAGMA foreign_key_check({table})').fetchmany(5)
                if foreign:
                    raise ValueError(f'Foreign key errors in {table}: {foreign}')
            con.commit()
        except Exception:
            con.rollback()
            raise
        covered_after = covered_before | {r[0] for r in con.execute('SELECT product_id FROM sup_page_product')} | {r[0] for r in con.execute('SELECT product_id FROM sup_reader_product')}
        total = con.execute('SELECT COUNT(*) FROM product').fetchone()[0]
        summary = {
            'generated_at': now(), 'outcomes_sha256': outcomes_hash, 'outcome_rows': len(rows),
            'outcome_products': len(latest), 'verified_success': len(verified),
            'inserted_reader_products': inserted_products, 'inserted_reader_fields': inserted_fields,
            'alternate_success_evidence': alternate, 'covered_before': len(covered_before),
            'covered_after': len(covered_after), 'total_products': total,
            'uncovered_after': total - len(covered_after),
            'scope': 'Reader-extracted titles and details are source evidence for the exact ASIN; classification does not confirm a work identity.',
        }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print(json.dumps(summary, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
