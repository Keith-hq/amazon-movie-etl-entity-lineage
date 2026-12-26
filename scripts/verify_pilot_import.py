"""Exercise the real pilot import in a new isolated database, without reviews."""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from amazon_etl.crawl_import import ATTEMPT_COLUMNS, PAGE_COLUMNS, audit_source, file_sha256, import_pilot, readonly
from amazon_etl.ingest import connect, initialize


def table_digest(db, table, columns):
    rows = [list(row) for row in db.execute('SELECT ' + ','.join(columns) + ' FROM ' + table)]
    encoded = '\n'.join(sorted(json.dumps(row, ensure_ascii=False, separators=(',', ':')) for row in rows))
    return {'rows': len(rows), 'sha256': hashlib.sha256(encoded.encode('utf-8')).hexdigest()}


def verify(source_db, target_db, snapshot_root, report_path):
    target_db = Path(target_db).resolve()
    if target_db.exists():
        raise FileExistsError('Refusing to overwrite an existing acceptance database: ' + str(target_db))
    source_audit = audit_source(source_db, snapshot_root)
    target_db.parent.mkdir(parents=True, exist_ok=True)
    with closing(connect(target_db)) as db:
        initialize(db)
        with db:
            db.executemany('INSERT INTO product(product_id,crawl_reason) VALUES (?,?)',
                           [(asin, 'Isolated pilot import acceptance inventory; no reviews are loaded.')
                            for asin in source_audit['product_ids']])
    first = import_pilot(source_db, target_db, snapshot_root)
    second = import_pilot(source_db, target_db, snapshot_root)
    with closing(readonly(source_db)) as source, closing(readonly(target_db)) as target:
        digests = {}
        for table, columns in (('crawl_attempt', ATTEMPT_COLUMNS), ('product_page', PAGE_COLUMNS)):
            digests[table] = {'source': table_digest(source, table, columns),
                              'target': table_digest(target, table, columns)}
        states_sql = 'SELECT product_id,crawl_status,crawl_reason FROM product ORDER BY product_id'
        states_equal = [tuple(row) for row in source.execute(states_sql)] == [tuple(row) for row in target.execute(states_sql)]
        checks = {
            'attempt_columns_preserved': digests['crawl_attempt']['source'] == digests['crawl_attempt']['target'],
            'page_columns_preserved': digests['product_page']['source'] == digests['product_page']['target'],
            'product_status_and_reason_preserved': states_equal,
            'first_import_101_attempts': first['inserted_attempts'] == 101,
            'replay_has_zero_changes': all(second[key] == 0 for key in ('inserted_attempts', 'inserted_product_pages', 'updated_products')),
            'only_existing_100_products': target.execute('SELECT COUNT(*) FROM product').fetchone()[0] == 100,
            'isolated_no_review_rows': target.execute('SELECT COUNT(*) FROM review').fetchone()[0] == 0,
            'one_immutable_batch_record': target.execute('SELECT COUNT(*) FROM crawl_import_batch').fetchone()[0] == 1,
            'foreign_keys': not target.execute('PRAGMA foreign_key_check').fetchall(),
            'sqlite_integrity': [row[0] for row in target.execute('PRAGMA integrity_check')] == ['ok'],
            'source_database_unchanged': file_sha256(source_db) == source_audit['source_db_sha256'],
        }
    report = {
        'passed': all(checks.values()),
        'scope': 'Isolated pilot evidence import acceptance; no production writes and no review rows.',
        'verified_at': datetime.now(timezone.utc).isoformat(),
        'source_db': str(Path(source_db).resolve()), 'source_db_sha256': source_audit['source_db_sha256'],
        'acceptance_db': str(target_db), 'acceptance_db_sha256': file_sha256(target_db),
        'session_id': source_audit['session_id'], 'product_requests': source_audit['product_requests'],
        'attempt_rows': source_audit['attempt_rows'], 'robots_requests': source_audit['robots_requests'],
        'snapshot_files_verified': source_audit['snapshot_files_verified'],
        'product_status_counts': source_audit['product_status_counts'], 'checks': checks, 'row_digests': digests,
        'first_import': {key: first[key] for key in ('inserted_attempts', 'inserted_product_pages', 'updated_products')},
        'replay': {key: second[key] for key in ('inserted_attempts', 'inserted_product_pages', 'updated_products')},
    }
    report_path = Path(report_path)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    if not report['passed']:
        raise AssertionError(json.dumps(checks, indent=2))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-db', type=Path, default=Path('reports/pilot/crawl.sqlite'))
    parser.add_argument('--db', type=Path, default=Path('reports/pilot/import_acceptance.sqlite'))
    parser.add_argument('--snapshot-root', type=Path, default=Path('D:/datasets/amazon-movie-etl-entity-lineage/pilot_snapshots'))
    parser.add_argument('--report', type=Path, default=Path('reports/pilot/import_acceptance.json'))
    args = parser.parse_args()
    report = verify(args.source_db, args.db, args.snapshot_root, args.report)
    print(json.dumps({'passed': report['passed'], 'checks': report['checks'], 'first_import': report['first_import'], 'replay': report['replay']}, indent=2))


if __name__ == '__main__':
    main()
