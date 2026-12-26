"""Audit and import a bounded live crawl into the review warehouse.

Imports immutable attempt rows and content-addressed response snapshots. It
never inserts products: every requested ASIN must already exist in the complete
review-source inventory. Use ``--audit-only`` while the warehouse is ingesting.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
from contextlib import closing
from urllib.parse import quote

from .crawler import ensure_crawl_schema
from .ingest import ingest_lock

ATTEMPT_COLUMNS = (
    'attempt_id', 'session_id', 'product_id', 'source_type', 'original_url',
    'request_url', 'final_url', 'url_sha256', 'started_at', 'finished_at',
    'http_status', 'crawl_status', 'reason', 'snapshot_path', 'content_sha256',
    'network_attempt', 'retry_number', 'redirect_chain_json', 'rule_version')
PAGE_COLUMNS = ('attempt_id', 'product_id', 'source_type', 'url', 'snapshot_path',
                'content_sha256', 'metadata_json', 'classification', 'captured_at')


def file_sha256(path: Path) -> str:
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def readonly(path: Path):
    uri = 'file:' + quote(Path(path).resolve().as_posix(), safe='/:') + '?mode=ro'
    db = sqlite3.connect(uri, uri=True, timeout=60)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA query_only=ON')
    return db


def _table_columns(db, table):
    return {row[1] for row in db.execute(f'PRAGMA table_info({table})')}


def _timestamp(value):
    stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if stamp.tzinfo is None:
        raise ValueError('Timezone missing')
    return stamp


def audit_source(source_db: Path, snapshot_root: Path | None = None,
                 expected_products: int = 100) -> dict:
    """Verify source attempts, referenced bytes, hashes, and product states."""
    source_db = Path(source_db).resolve()
    if not source_db.is_file():
        raise FileNotFoundError(source_db)
    if expected_products <= 0:
        raise ValueError('Expected product count must be positive')
    source_wal = Path(str(source_db) + '-wal')
    if source_wal.exists() and source_wal.stat().st_size:
        raise ValueError('Pilot source has an active WAL; finish and checkpoint its capture before importing')
    database_digest_before = file_sha256(source_db)
    errors = []
    with closing(readonly(source_db)) as source:
        required = {'crawl_attempt', 'product', 'product_page'}
        existing = {r[0] for r in source.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not required.issubset(existing):
            raise ValueError('Pilot database is missing required tables: ' + ','.join(sorted(required - existing)))
        if not set(ATTEMPT_COLUMNS).issubset(_table_columns(source, 'crawl_attempt')):
            raise ValueError('Pilot crawl_attempt schema does not contain the complete audit record')
        if not set(PAGE_COLUMNS).issubset(_table_columns(source, 'product_page')):
            raise ValueError('Pilot product_page schema does not contain the complete evidence record')
        for table in ('crawl_attempt', 'product_page'):
            if source.execute(f'PRAGMA foreign_key_check({table})').fetchall():
                errors.append(f'Pilot source has foreign key violations: {table}')
        sessions = [r[0] for r in source.execute('SELECT DISTINCT session_id FROM crawl_attempt')]
        session_details = []
        for candidate in sessions:
            detail = source.execute(
                'SELECT MIN(started_at) AS first_started, MAX(COALESCE(finished_at, started_at)) AS last_finished '
                'FROM crawl_attempt WHERE session_id=?', (candidate,)
            ).fetchone()
            product_ids = {row[0] for row in source.execute(
                'SELECT product_id FROM crawl_attempt WHERE session_id=? AND product_id IS NOT NULL', (candidate,)
            )}
            session_details.append((candidate, detail['first_started'], detail['last_finished'], product_ids))
        if not session_details:
            raise ValueError('Expected at least one bounded crawl session')
        inventories = {frozenset(detail[3]) for detail in session_details}
        if len(inventories) != 1:
            raise ValueError(f'Crawl sessions contain different product inventories: {len(inventories)}')
        # Repeated runs of the same bounded pilot are valid history. Import the
        # newest session while retaining the older session in the source audit DB.
        session_id, _, _, _ = max(session_details, key=lambda detail: _timestamp(detail[2]))
        attempts = [dict(r) for r in source.execute(
            'SELECT * FROM crawl_attempt WHERE session_id=? ORDER BY started_at,attempt_id', (session_id,))]
        products = [dict(r) for r in source.execute('SELECT * FROM product ORDER BY product_id')]
        pages = [dict(r) for r in source.execute(
            'SELECT pp.* FROM product_page pp JOIN crawl_attempt a USING(attempt_id) WHERE a.session_id=? ORDER BY pp.attempt_id',
            (session_id,))]
        session_product_ids = {row['product_id'] for row in attempts if row['product_id'] is not None}
        product_ids = {row['product_id'] for row in products}
        if len(attempts) != expected_products + 1:
            errors.append(f'Expected {expected_products + 1} requests including robots.txt; found {len(attempts)}')
        if len(session_product_ids) != expected_products:
            errors.append(f'Expected {expected_products} distinct product requests; found {len(session_product_ids)}')
        if product_ids != session_product_ids:
            errors.append('Pilot product inventory differs from the attempted ASIN set')
        robots = [r for r in attempts if r['product_id'] is None]
        if len(robots) != 1 or not all(r['request_url'].endswith('/robots.txt') for r in robots):
            errors.append('Expected exactly one robots.txt request with no product_id')
        if any(r['source_type'] not in ('live', 'cache') for r in attempts):
            errors.append('A network pilot contains non-live/non-cache source provenance')
        if any(r['network_attempt'] != 1 for r in attempts):
            errors.append('Expected exactly one recorded network attempt per request row')
        attempt_ids = {r['attempt_id'] for r in attempts}
        if len(attempt_ids) != len(attempts):
            errors.append('Duplicate attempt IDs in pilot source')
        by_product = Counter(r['product_id'] for r in attempts if r['product_id'] is not None)
        if any(count != 1 for count in by_product.values()):
            errors.append('Expected one terminal request per product; retries must remain separate attempt rows')
        status_counts = dict(Counter(r['crawl_status'] for r in attempts))
        product_status_counts = dict(Counter(r['crawl_status'] for r in attempts if r['product_id'] is not None))
        product_state = {r['product_id']: r for r in products}
        snapshot_paths = {}
        for row in attempts:
            if hashlib.sha256(row['request_url'].encode('utf-8')).hexdigest() != row['url_sha256']:
                errors.append(f'URL SHA-256 mismatch: {row["attempt_id"]}')
            digest = row['content_sha256']
            path_value = row['snapshot_path']
            if not digest or len(digest) != 64 or not path_value:
                errors.append(f'Missing response snapshot/hash: {row["attempt_id"]}')
                continue
            path = Path(path_value).resolve()
            if snapshot_root is not None:
                root = Path(snapshot_root).resolve()
                if root not in path.parents:
                    errors.append(f'Snapshot path escapes declared snapshot root: {row["attempt_id"]}')
                    continue
            for stamp in ('started_at', 'finished_at'):
                try:
                    _timestamp(row[stamp])
                except (ValueError, AttributeError, TypeError):
                    errors.append(f'Invalid {stamp}: {row["attempt_id"]}')
            if not path.is_file():
                errors.append(f'Response snapshot is missing: {path}')
            else:
                snapshot_paths.setdefault(path, file_sha256(path))
                if snapshot_paths[path] != digest:
                    errors.append(f'Response snapshot SHA-256 mismatch: {path}')
        for row in attempts:
            asin = row['product_id']
            if asin is None:
                continue
            state = product_state.get(asin)
            if not state:
                errors.append(f'Attempted product absent from pilot product table: {asin}')
            elif (state['crawl_status'], state['crawl_reason']) != (row['crawl_status'], row['reason']):
                errors.append(f'Pilot product terminal state disagrees with its attempt: {asin}')
        if any(row['attempt_id'] not in attempt_ids for row in pages):
            errors.append('A successful page has no attempt row')
        for page in pages:
            if page['product_id'] not in session_product_ids:
                errors.append(f'Product page references an unrequested ASIN: {page["product_id"]}')
            if page['source_type'] not in ('live', 'cache'):
                errors.append(f'Unexpected product-page source type: {page["source_type"]}')
            path = Path(page['snapshot_path']).resolve()
            if snapshot_root is not None and Path(snapshot_root).resolve() not in path.parents:
                errors.append(f'Product-page snapshot escapes declared snapshot root: {page["attempt_id"]}')
            if not path.is_file() or file_sha256(path) != page['content_sha256']:
                errors.append(f'Product-page content hash verification failed: {page["attempt_id"]}')
            if page['attempt_id'] in attempt_ids:
                attempt = next(r for r in attempts if r['attempt_id'] == page['attempt_id'])
                if attempt['content_sha256'] != page['content_sha256'] or attempt['product_id'] != page['product_id']:
                    errors.append(f'Product-page and attempt evidence disagree: {page["attempt_id"]}')
    database_digest_after = file_sha256(source_db)
    if source_wal.exists() and source_wal.stat().st_size:
        errors.append('Pilot source acquired an active WAL during audit')
    if database_digest_after != database_digest_before:
        errors.append('Pilot SQLite main file changed during audit')
    result = {'passed': not errors, 'scope': 'Newest bounded pilot session for a stable product inventory; not a successful full catalog crawl.',
              'source_db': str(source_db), 'source_db_sha256': database_digest_before,
              'session_id': session_id, 'expected_products': expected_products,
              'session_ids': sessions, 'superseded_session_ids': [value for value in sessions if value != session_id],
              'product_requests': len(session_product_ids), 'attempt_rows': len(attempts),
              'robots_requests': len(robots), 'product_pages': len(pages),
              'network_attempts': sum(r['network_attempt'] for r in attempts),
              'attempt_status_counts_including_robots': status_counts,
              'product_status_counts': product_status_counts,
              'snapshot_files_verified': len(snapshot_paths), 'all_snapshots_hashed': not any('snapshot' in e.lower() for e in errors),
              'source_type_counts': dict(Counter(r['source_type'] for r in attempts)),
              'product_ids': sorted(session_product_ids), 'errors': errors,
              'audited_at': datetime.now(timezone.utc).isoformat()}
    if errors:
        raise ValueError(json.dumps(result, ensure_ascii=False, indent=2))
    return result


def import_pilot(source_db: Path, warehouse_db: Path, snapshot_root: Path | None = None,
                 expected_products: int = 100, dry_run: bool = False) -> dict:
    """Validate then atomically copy immutable crawl evidence to the warehouse.

    Products are update-only. Missing ASINs abort the entire import, even if
    some IDs are already present. Existing attempt IDs must match byte-for-byte
    at the column level, making a repeat safe and auditable.
    """
    if dry_run:
        return _import_pilot(source_db, warehouse_db, snapshot_root, expected_products, dry_run=True)
    # The review importer holds this nonblocking lock for its full run. Do not
    # interleave writers or repeatedly wait for a long production ingestion.
    with ingest_lock(warehouse_db):
        return _import_pilot(source_db, warehouse_db, snapshot_root, expected_products)


def _import_pilot(source_db: Path, warehouse_db: Path, snapshot_root: Path | None = None,
                  expected_products: int = 100, dry_run: bool = False) -> dict:
    source_db, warehouse_db = Path(source_db).resolve(), Path(warehouse_db).resolve()
    if source_db == warehouse_db:
        raise ValueError('Pilot source and production warehouse must be different files')
    if not warehouse_db.is_file():
        raise FileNotFoundError('Production warehouse must already exist: ' + str(warehouse_db))
    audit = audit_source(source_db, snapshot_root, expected_products)
    with closing(readonly(source_db)) as source:
        session_id = audit['session_id']
        attempts = [dict(r) for r in source.execute(
            'SELECT * FROM crawl_attempt WHERE session_id=? ORDER BY started_at,attempt_id', (session_id,))]
        pages = [dict(r) for r in source.execute(
            'SELECT pp.* FROM product_page pp JOIN crawl_attempt a USING(attempt_id) WHERE a.session_id=? ORDER BY pp.attempt_id',
            (session_id,))]
        states = {r['product_id']: dict(r) for r in source.execute('SELECT * FROM product')}
    if file_sha256(source_db) != audit['source_db_sha256']:
        raise ValueError('Pilot source changed after verification')
    source_wal = Path(str(source_db) + '-wal')
    if source_wal.exists() and source_wal.stat().st_size:
        raise ValueError('Pilot source changed in WAL after verification')
    if dry_run:
        with closing(readonly(warehouse_db)) as target:
            missing = sorted(set(audit['product_ids']) - {r[0] for r in target.execute(
                'SELECT product_id FROM product WHERE product_id IN (' + ','.join('?' for _ in audit['product_ids']) + ')',
                audit['product_ids'])})
            if missing:
                raise ValueError('Warehouse is not ready; product IDs not present: ' + ','.join(missing))
            tables = {r[0] for r in target.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            attempts_before = target.execute('SELECT COUNT(*) FROM crawl_attempt').fetchone()[0] if 'crawl_attempt' in tables else 0
        return {'status':'validated_not_imported','dry_run':True,'missing_product_count':0,
                'target_attempt_count_before':attempts_before,'source_audit':audit}
    target = sqlite3.connect(warehouse_db, timeout=120)
    target.row_factory = sqlite3.Row
    target.execute('PRAGMA foreign_keys=ON')
    target.execute('PRAGMA busy_timeout=120000')
    try:
        if not {'product','review','source_file'}.issubset({r[0] for r in target.execute("SELECT name FROM sqlite_master WHERE type='table'")}):
            raise ValueError('Target must be an initialized review warehouse')
        # Create only crawler tables that are absent; the review product table is
        # already present and ensure_crawl_schema never inserts a product row.
        ensure_crawl_schema(target)
        required_tables = {'product','crawl_attempt','product_page'}
        tables = {r[0] for r in target.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not required_tables.issubset(tables):
            raise ValueError('Production warehouse missing required crawl/raw tables')
        target_attempt_columns = _table_columns(target, 'crawl_attempt')
        if not set(ATTEMPT_COLUMNS).issubset(target_attempt_columns):
            raise ValueError('Production crawl_attempt schema is incompatible with pilot evidence')
        target.execute('''CREATE TABLE IF NOT EXISTS crawl_import_batch (
          session_id TEXT PRIMARY KEY, source_db_path TEXT NOT NULL, source_db_sha256 TEXT NOT NULL,
          snapshot_count INTEGER NOT NULL, attempt_count INTEGER NOT NULL, product_count INTEGER NOT NULL,
          page_count INTEGER NOT NULL, imported_at TEXT NOT NULL, status TEXT NOT NULL,
          report_json TEXT NOT NULL)''')
        with target:
            product_ids = audit['product_ids']
            existing = {r[0] for r in target.execute(
                'SELECT product_id FROM product WHERE product_id IN (' + ','.join('?' for _ in product_ids) + ')',
                product_ids)}
            missing = sorted(set(product_ids) - existing)
            if missing:
                raise ValueError('Warehouse is not ready; refusing to create missing products: ' + ','.join(missing))
            before_attempts = target.execute('SELECT COUNT(*) FROM crawl_attempt').fetchone()[0]
            before_pages = target.execute('SELECT COUNT(*) FROM product_page').fetchone()[0]
            inserted_attempts = inserted_pages = 0
            for row in attempts:
                values = tuple(row[column] for column in ATTEMPT_COLUMNS)
                previous = target.execute('SELECT ' + ','.join(ATTEMPT_COLUMNS) + ' FROM crawl_attempt WHERE attempt_id=?',
                                          (row['attempt_id'],)).fetchone()
                if previous:
                    if tuple(previous) != values:
                        raise ValueError(f'Conflicting existing crawl attempt ID: {row["attempt_id"]}')
                else:
                    target.execute('INSERT INTO crawl_attempt (' + ','.join(ATTEMPT_COLUMNS) + ') VALUES (' + ','.join('?' for _ in ATTEMPT_COLUMNS) + ')', values)
                    inserted_attempts += 1
            for row in pages:
                if not set(PAGE_COLUMNS).issubset(_table_columns(target, 'product_page')):
                    raise ValueError('Production product_page schema is incompatible with source evidence')
                values = tuple(row[column] for column in PAGE_COLUMNS)
                previous = target.execute('SELECT ' + ','.join(PAGE_COLUMNS) + ' FROM product_page WHERE attempt_id=?',
                                          (row['attempt_id'],)).fetchone()
                if previous:
                    if tuple(previous) != values:
                        raise ValueError(f'Conflicting existing product-page ID: {row["attempt_id"]}')
                else:
                    target.execute('INSERT INTO product_page (' + ','.join(PAGE_COLUMNS) + ') VALUES (' + ','.join('?' for _ in PAGE_COLUMNS) + ')', values)
                    inserted_pages += 1
            state_updates = 0
            for asin, state in states.items():
                latest = target.execute('SELECT COALESCE(finished_at,started_at) AS observed_at FROM crawl_attempt WHERE product_id=? ORDER BY julianday(COALESCE(finished_at,started_at)) DESC,attempt_id DESC LIMIT 1', (asin,)).fetchone()
                source_latest = max(_timestamp(r['finished_at'] or r['started_at']) for r in attempts if r['product_id'] == asin)
                if latest and _timestamp(latest['observed_at']) > source_latest:
                    continue
                # Work classification is selected by entity integration, not by
                # a failed crawl. Successful page metadata is imported separately.
                changed = target.execute('UPDATE product SET crawl_status=?,crawl_reason=? WHERE product_id=? AND (crawl_status<>? OR COALESCE(crawl_reason,\'\')<>COALESCE(?,\'\'))',
                    (state['crawl_status'], state['crawl_reason'], asin,
                     state['crawl_status'], state['crawl_reason'])).rowcount
                state_updates += changed
            report = {**audit, 'source_db_sha256': file_sha256(source_db), 'inserted_attempts': inserted_attempts,
                      'inserted_product_pages': inserted_pages, 'updated_products': state_updates,
                      'existing_attempts_before': before_attempts, 'existing_product_pages_before': before_pages,
                      'target_attempts_after': target.execute('SELECT COUNT(*) FROM crawl_attempt').fetchone()[0],
                      'target_product_pages_after': target.execute('SELECT COUNT(*) FROM product_page').fetchone()[0]}
            target.execute('''INSERT OR IGNORE INTO crawl_import_batch VALUES (?,?,?,?,?,?,?,?,?,?)''',
              (session_id, str(source_db), report['source_db_sha256'], audit['snapshot_files_verified'],
               len(attempts), len(states), len(pages), datetime.now(timezone.utc).isoformat(), 'completed',
               json.dumps(report, ensure_ascii=False, sort_keys=True)))
            violations = target.execute('PRAGMA foreign_key_check(crawl_attempt)').fetchall()
            violations += target.execute('PRAGMA foreign_key_check(product_page)').fetchall()
            if violations:
                raise ValueError(f'Foreign key violations after crawl evidence import: {violations[:5]}')
        return {'status':'completed','dry_run':False,**report}
    finally:
        target.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description='Audit/import a 100-product live crawl pilot.')
    parser.add_argument('--source-db', type=Path, default=Path('reports/pilot/crawl.sqlite'))
    parser.add_argument('--warehouse-db', type=Path, default=Path('D:/datasets/amazon-movie-etl-entity-lineage/warehouse.sqlite'))
    parser.add_argument('--snapshot-root', type=Path, default=Path('D:/datasets/amazon-movie-etl-entity-lineage/pilot_snapshots'))
    parser.add_argument('--expected-products', type=int, default=100)
    parser.add_argument('--audit-only', action='store_true', help='Verify snapshots and source evidence without opening the warehouse for writes.')
    parser.add_argument('--dry-run', action='store_true', help='Also verify all source ASINs exist in the warehouse; do not write.')
    parser.add_argument('--report', type=Path, default=Path('reports/production/pilot_crawl_import.json'))
    args = parser.parse_args(argv)
    if args.audit_only:
        result = audit_source(args.source_db, args.snapshot_root, args.expected_products)
    else:
        result = import_pilot(args.source_db, args.warehouse_db, args.snapshot_root,
                              args.expected_products, dry_run=args.dry_run)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({k:result[k] for k in ('status','passed','product_requests','attempt_rows','robots_requests','snapshot_files_verified','attempt_status_counts_including_robots','errors') if k in result},ensure_ascii=False,indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
