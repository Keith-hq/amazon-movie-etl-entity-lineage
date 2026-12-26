"""Build a queryable, source-traceable 2023 parent-product supplement.

Rows are candidates linked by exact identifier equality. Parent metadata is
kept at parent scope, and no classification or movie identity is inferred.
The source warehouse is never opened for writing.
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile


ROOT = Path(__file__).resolve().parents[1]
AUDIT_DIR = ROOT / 'reports' / 'ucsd2023_20261214'
DATABASE = Path('D:/datasets/amazon-movie-etl-entity-lineage/acceptance_20261107/warehouse.sqlite')
FIELDS = ('title', 'main_category', 'description', 'features', 'categories', 'store', 'details')


def sha256(path: Path) -> str:
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def encode(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def build(audit_dir: Path, source_database: Path, output: Path) -> dict:
    audit_dir = audit_dir.resolve()
    source_database = source_database.resolve()
    output = output.resolve()
    matches = audit_dir / 'inventory_matches.jsonl'
    audit = json.loads((audit_dir / 'summary.json').read_text(encoding='utf-8'))
    if audit.get('gzip_crc_verified') is not True:
        raise ValueError('A complete CRC-verified metadata scan is required')
    if sha256(matches) != audit['match_output_sha256']:
        raise ValueError('Inventory matches differ from the completed scan')
    source = Path(audit['source_path']).resolve()
    if source.stat().st_size != audit['source_bytes'] or sha256(source) != audit['source_sha256']:
        raise ValueError('Metadata source differs from the completed scan')
    if output in {source, source_database, matches, (audit_dir / 'summary.json').resolve()}:
        raise ValueError('Output must not replace an input or the source warehouse')
    if output.exists():
        raise FileExistsError(f'Output already exists: {output}')
    output.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(source_database.as_uri() + '?mode=ro', uri=True)) as db:
        inventory = {row[0] for row in db.execute('SELECT product_id FROM product')}
    if len(inventory) != audit['inventory_products']:
        raise ValueError('Inventory count differs from the completed scan')

    fd, temporary_name = tempfile.mkstemp(prefix=output.stem + '.', suffix='.tmp', dir=output.parent)
    os.close(fd)
    temporary = Path(temporary_name)
    counts = Counter()
    try:
        with closing(sqlite3.connect(temporary)) as db, db:
            db.executescript('''
                PRAGMA foreign_keys=ON;
                CREATE TABLE source_file (
                    sha256 TEXT PRIMARY KEY, url TEXT NOT NULL, path TEXT NOT NULL,
                    bytes INTEGER NOT NULL, verified_gzip INTEGER NOT NULL,
                    acquired_at TEXT, acquired_at_basis TEXT NOT NULL
                );
                CREATE TABLE parent_record (
                    source_id TEXT PRIMARY KEY, source_sha256 TEXT NOT NULL REFERENCES source_file(sha256),
                    line_number INTEGER NOT NULL, uncompressed_start INTEGER NOT NULL,
                    uncompressed_end INTEGER NOT NULL, raw_line_sha256 TEXT NOT NULL,
                    parent_asin TEXT NOT NULL, raw_json TEXT NOT NULL,
                    UNIQUE(source_sha256, line_number)
                );
                CREATE TABLE inventory_candidate (
                    product_id TEXT NOT NULL, source_id TEXT NOT NULL REFERENCES parent_record(source_id),
                    matching_basis TEXT NOT NULL, already_mapped_to_work INTEGER NOT NULL,
                    PRIMARY KEY(product_id, source_id)
                );
                CREATE TABLE parent_field (
                    source_id TEXT NOT NULL REFERENCES parent_record(source_id),
                    field_locator TEXT NOT NULL, value_json TEXT NOT NULL,
                    PRIMARY KEY(source_id, field_locator)
                );
                CREATE INDEX ix_parent_record_asin ON parent_record(parent_asin);
                CREATE INDEX ix_candidate_product ON inventory_candidate(product_id);
                CREATE VIEW product_parent_field_candidate AS
                SELECT c.product_id, c.matching_basis, c.already_mapped_to_work,
                       r.parent_asin, f.field_locator, f.value_json, r.source_id,
                       r.line_number, r.raw_line_sha256, r.uncompressed_start,
                       r.uncompressed_end, s.sha256 AS source_sha256, s.url AS source_url,
                       s.acquired_at, s.acquired_at_basis
                FROM inventory_candidate c JOIN parent_record r USING(source_id)
                JOIN parent_field f USING(source_id) JOIN source_file s ON r.source_sha256=s.sha256;
            ''')
            manifest_path = Path(audit['download_manifest'])
            manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
            acquired = manifest.get('acquired_at') or manifest.get('downloaded_at') or manifest.get('completed_at')
            basis = 'download manifest timestamp' if acquired else 'timestamp absent from download manifest'
            db.execute('INSERT INTO source_file VALUES (?,?,?,?,?,?,?)',
                       (audit['source_sha256'], audit['source_url'], str(source), audit['source_bytes'], 1, acquired, basis))
            with matches.open('r', encoding='utf-8') as stream:
                for text in stream:
                    if not text.strip():
                        continue
                    row = json.loads(text)
                    data = row['metadata']
                    product_id = row['product_id']
                    if product_id not in inventory or data.get('parent_asin') != product_id:
                        raise ValueError('Match is not an exact inventory-to-parent ID candidate')
                    if row['source_file_sha256'] != audit['source_sha256'] or row['matching_basis'] != 'exact_string_parent_asin_candidate':
                        raise ValueError('Match provenance or matching basis differs from scan')
                    line = row['record_number']
                    source_id = f"ucsd2023:{audit['source_sha256']}:{line}"
                    db.execute('INSERT INTO parent_record VALUES (?,?,?,?,?,?,?,?)',
                               (source_id, audit['source_sha256'], line, row['uncompressed_byte_start'],
                                row['uncompressed_byte_end'], row['raw_record_sha256'], product_id, encode(data)))
                    db.execute('INSERT INTO inventory_candidate VALUES (?,?,?,?)',
                               (product_id, source_id, row['matching_basis'], int(row['already_mapped_to_work'])))
                    counts['records'] += 1
                    for field in FIELDS:
                        value = data.get(field)
                        if value is None or value == '' or value == [] or value == {}:
                            continue
                        if field == 'details' and isinstance(value, dict):
                            values = [(f'details.{key}', item) for key, item in value.items()
                                      if item is not None and item != '' and item != [] and item != {}]
                        else:
                            values = [(field, value)]
                        db.executemany('INSERT INTO parent_field VALUES (?,?,?)',
                                       [(source_id, locator, encode(item)) for locator, item in values])
                        counts['field_values'] += len(values)
                        counts['field:' + field] += len(values)
            if counts['records'] != audit['matching_rows']:
                raise ValueError('Supplement row count differs from scan')
            products = db.execute('SELECT COUNT(DISTINCT product_id) FROM inventory_candidate').fetchone()[0]
            if products != audit['matched_distinct_products']:
                raise ValueError('Supplement distinct product count differs from scan')
            if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok' or db.execute('PRAGMA foreign_key_check').fetchall():
                raise ValueError('Supplement database integrity check failed')
        os.rename(temporary, output)
    finally:
        if temporary.exists():
            temporary.unlink()
    return {
        'generated_at': datetime.now(timezone.utc).isoformat(),
        'output': str(output), 'output_sha256': sha256(output), 'bytes': output.stat().st_size,
        'source_file_sha256': audit['source_sha256'], 'matches_sha256': audit['match_output_sha256'],
        'source_records': counts['records'], 'candidate_products': products,
        'parent_field_values': counts['field_values'],
        'fields': {name.removeprefix('field:'): value for name, value in counts.items() if name.startswith('field:')},
        'scope': '2023 parent-level evidence linked to historical inventory by exact identifier equality; candidate linkage, not proven historical edition identity or movie match.',
        'query_example': "SELECT * FROM product_parent_field_candidate WHERE product_id = ? ORDER BY line_number, field_locator",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--audit-dir', type=Path, default=AUDIT_DIR)
    parser.add_argument('--inventory-db', type=Path, default=DATABASE)
    parser.add_argument('--output', type=Path, default=AUDIT_DIR / 'supplement.sqlite')
    args = parser.parse_args()
    summary = args.output.with_name(args.output.stem + '_summary.json')
    if summary.exists():
        raise FileExistsError(f'Summary already exists: {summary}')
    result = build(args.audit_dir, args.inventory_db, args.output)
    summary.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
