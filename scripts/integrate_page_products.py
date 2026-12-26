"""Integrate acquired product pages as an auditable supplementary source.

Every success row must have a snapshot whose decompressed SHA-256 matches the
recorded content hash.  Failed attempts are retained as attempts and update the
product status, but never count as coverage.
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
OUTCOMES = ROOT / 'reports/page_acquisition_20261224/outcomes.jsonl'
RAW = Path('D:/datasets/amazon-movie-etl-entity-lineage/raw')
STATUS_RANK = {'success': 3, 'not_found': 2, 'parse_failed': 1, 'blocked': 0}
BASE_TABLES = (
    'sup_historical_record',
    'sup_inventory_candidate',
    'sup_snap_2006_product',
    'sup_review_parent_link',
)


def now():
    return datetime.now(timezone.utc).isoformat()


def sha_file(path: Path) -> str:
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def tables(con):
    return {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}


DDL = [
    """CREATE TABLE IF NOT EXISTS sup_page_source (
        sha256 TEXT PRIMARY KEY, path TEXT NOT NULL, bytes INTEGER NOT NULL,
        acquired_at TEXT NOT NULL, user_agent TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS sup_page_product (
        product_id TEXT PRIMARY KEY REFERENCES product(product_id),
        source_url TEXT NOT NULL, final_url TEXT, fetched_at TEXT NOT NULL,
        http_status INTEGER NOT NULL, content_sha256 TEXT NOT NULL,
        snapshot_path TEXT NOT NULL, title TEXT, classification TEXT NOT NULL,
        crawl_status TEXT NOT NULL, crawl_reason TEXT, parsed_json TEXT NOT NULL,
        source_sha256 TEXT NOT NULL REFERENCES sup_page_source(sha256))""",
    """CREATE TABLE IF NOT EXISTS sup_page_field (
        product_id TEXT NOT NULL REFERENCES sup_page_product(product_id),
        field_locator TEXT NOT NULL, value_json TEXT NOT NULL,
        PRIMARY KEY(product_id, field_locator))""",
    """CREATE TABLE IF NOT EXISTS sup_page_attempt (
        source_sha256 TEXT NOT NULL REFERENCES sup_page_source(sha256),
        product_id TEXT NOT NULL REFERENCES product(product_id),
        attempt_at TEXT NOT NULL, http_status INTEGER, final_url TEXT,
        crawl_status TEXT NOT NULL, crawl_reason TEXT, content_sha256 TEXT,
        snapshot_path TEXT, elapsed_ms INTEGER,
        PRIMARY KEY(source_sha256, product_id, attempt_at))""",
    """CREATE INDEX IF NOT EXISTS ix_sup_page_product_title ON sup_page_product(title)""",
    """CREATE VIEW IF NOT EXISTS sup_page_field_lineage AS
        SELECT p.product_id, p.source_url, p.final_url, p.fetched_at,
               p.content_sha256, p.snapshot_path, p.title, p.classification,
               f.field_locator, f.value_json, s.sha256 AS outcomes_sha256
        FROM sup_page_product p
        JOIN sup_page_field f USING(product_id)
        JOIN sup_page_source s ON p.source_sha256=s.sha256""",
]


def flatten(parsed: dict):
    fields = {'title': parsed.get('title'), 'classification': parsed.get('classification')}
    for key in ('directors', 'cast', 'genres', 'external_ids', 'edition'):
        if parsed.get(key):
            fields[key] = parsed[key]
    evidence = parsed.get('evidence') or {}
    for key in ('breadcrumbs', 'primary_asins', 'schema_types'):
        if evidence.get(key):
            fields['evidence.' + key] = evidence[key]
    for key, value in (evidence.get('details') or {}).items():
        fields['detail.' + key] = value
    return fields


def latest_outcomes(rows):
    latest = {}
    for row in rows:
        current = latest.get(row['product_id'])
        if current is None or STATUS_RANK.get(row['crawl_status'], -1) >= STATUS_RANK.get(current['crawl_status'], -1):
            latest[row['product_id']] = row
    return latest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, default=DB)
    parser.add_argument('--outcomes', type=Path, default=OUTCOMES)
    parser.add_argument('--raw', type=Path, default=RAW)
    parser.add_argument('--output', type=Path, default=ROOT / 'reports/page_acquisition_20261224/integration.json')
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
                # The crawler may be appending its last line while this snapshot is read.
                continue
    latest = latest_outcomes(rows)
    user_agents = sorted({row.get('user_agent') or 'AmazonMovieETL/1.0 (+https://github.com/Keith-hq/amazon-movie-etl-entity-lineage)' for row in rows})
    snapshot_root = (args.raw / 'product_pages').resolve()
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
        for table in BASE_TABLES:
            if table in existing:
                covered_before |= {r[0] for r in con.execute(f'SELECT DISTINCT product_id FROM {table}')}
        before = {r[0]: (r[1], r[2]) for r in con.execute('SELECT product_id, crawl_status, crawl_reason FROM product')}
        con.execute('BEGIN IMMEDIATE')
        try:
            for statement in DDL:
                con.execute(statement)
            con.execute('INSERT OR IGNORE INTO sup_page_source(sha256,path,bytes,acquired_at,user_agent) VALUES(?,?,?,?,?)',
                        (outcomes_hash, str(args.outcomes.resolve()), args.outcomes.stat().st_size, now(),
                         json.dumps(user_agents, ensure_ascii=False)))
            inserted_products = 0
            inserted_fields = 0
            alternate_evidence = 0
            for product, row in sorted(latest.items()):
                parsed = row.get('parsed') or {}
                parsed_json = json.dumps(parsed, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
                values = (product, row.get('final_url') or f'https://www.amazon.com/dp/{product}', row.get('final_url'),
                          row.get('fetched_at'), row.get('http_status') or 0, row.get('content_sha256'),
                          row.get('snapshot_path'), row.get('title'), row.get('classification') or 'uncertain',
                          row.get('crawl_status'), row.get('crawl_reason'), parsed_json, outcomes_hash)
                if row.get('crawl_status') == 'success':
                    existing_row = con.execute('SELECT * FROM sup_page_product WHERE product_id=?', (product,)).fetchone()
                    if existing_row is None:
                        con.execute('INSERT INTO sup_page_product VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)', values)
                        inserted_products += 1
                        for locator, value in flatten(parsed).items():
                            con.execute('INSERT OR IGNORE INTO sup_page_field VALUES(?,?,?)',
                                        (product, locator, json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))))
                            inserted_fields += 1
                    elif tuple(existing_row)[:12] != values[:12]:
                        # source_sha256 (column 13) records which outcome snapshot first
                        # supplied the row; later snapshots may append unrelated products.
                        # A different marketplace or capture time can supply another valid
                        # page for the same ASIN; keep the first as the canonical row and
                        # retain the new attempt below.
                        alternate_evidence += 1
                con.execute('INSERT OR IGNORE INTO sup_page_attempt(source_sha256,product_id,attempt_at,http_status,final_url,crawl_status,crawl_reason,content_sha256,snapshot_path,elapsed_ms) VALUES(?,?,?,?,?,?,?,?,?,?)',
                            (outcomes_hash, product, row.get('fetched_at'), row.get('http_status'), row.get('final_url'),
                             row.get('crawl_status'), row.get('crawl_reason'), row.get('content_sha256'),
                             row.get('snapshot_path'), row.get('elapsed_ms')))
                status, reason = row.get('crawl_status'), row.get('crawl_reason')
                if status == 'success':
                    classification = row.get('classification') or 'uncertain'
                    con.execute("UPDATE product SET crawl_status=?, crawl_reason=?, classification=CASE WHEN classification='uncertain' THEN ? ELSE classification END WHERE product_id=? AND crawl_status<>'success'",
                                (status, reason, classification, product))
                else:
                    con.execute("UPDATE product SET crawl_status=?, crawl_reason=? WHERE product_id=? AND crawl_status<>'success'",
                                (status, reason, product))
            for table in ('sup_page_product', 'sup_page_field', 'sup_page_attempt', 'sup_page_source'):
                foreign = con.execute(f'PRAGMA foreign_key_check({table})').fetchmany(5)
                if foreign:
                    raise ValueError(f'Foreign key errors in {table}: {foreign}')
            con.commit()
        except Exception:
            con.rollback()
            raise
        covered_after = covered_before | {r[0] for r in con.execute('SELECT product_id FROM sup_page_product')}
        total = con.execute('SELECT COUNT(*) FROM product').fetchone()[0]
        status_counts = dict(con.execute('SELECT crawl_status, COUNT(*) FROM product GROUP BY 1').fetchall())
        still_missing = con.execute(
            "SELECT COUNT(*) FROM product WHERE crawl_status <> 'success'").fetchone()[0]
        # Products not covered by any source and not successfully crawled.
        uncovered = total - len(covered_after)
        summary = {
            'generated_at': now(),
            'outcomes_sha256': outcomes_hash,
            'outcome_rows': len(rows),
            'outcome_products': len(latest),
            'verified_success': len(verified),
            'inserted_page_products': inserted_products,
            'inserted_page_fields': inserted_fields,
            'alternate_success_evidence': alternate_evidence,
            'covered_before': len(covered_before),
            'covered_after': len(covered_after),
            'total_products': total,
            'product_status_counts': status_counts,
            'not_success_products': still_missing,
            'uncovered_products': uncovered,
            'scope': 'Page titles and details are source evidence for the exact ASIN; classification does not confirm a work identity.',
        }
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print(json.dumps(summary, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
