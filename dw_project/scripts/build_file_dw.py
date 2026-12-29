"""Export the relational star schema to Hive-style Parquet datasets (the file-based warehouse).

The Parquet warehouse is the storage layer queried by Spark SQL (see spark_queries.py).
fact_review is partitioned by review_year; dimension and bridge tables are single Parquet files.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import time
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[1]
REL = ROOT / 'data' / 'relational_v2' / 'dw_relational.sqlite'
OUT = ROOT / 'data' / 'file_dw_v2' / 'warehouse'

TABLES = {
    'dim_movie': pa.schema([('movie_id', pa.string()), ('title', pa.string()), ('original_title', pa.string()),
                            ('release_year', pa.int32()), ('release_date', pa.string()),
                            ('release_precision', pa.string()), ('imdb_id', pa.string()),
                            ('quality_status', pa.string()), ('title_type', pa.string())]),
    'dim_person': pa.schema([('person_id', pa.string()), ('canonical_name', pa.string()), ('external_id', pa.string())]),
    'dim_genre': pa.schema([('genre', pa.string())]),
    'dim_product': pa.schema([('product_id', pa.string()), ('classification', pa.string()), ('classification_raw', pa.string()), ('crawl_status', pa.string())]),
    'dim_date': pa.schema([('date_key', pa.int32()), ('date', pa.string()), ('year', pa.int32()), ('quarter', pa.int32()),
                           ('month', pa.int32()), ('day', pa.int32()), ('weekday', pa.int32()),
                           ('weekday_name', pa.string()), ('is_weekend', pa.int32())]),
    'bridge_movie_genre': pa.schema([('movie_id', pa.string()), ('genre', pa.string())]),
    'bridge_movie_person': pa.schema([('movie_id', pa.string()), ('person_id', pa.string()), ('role', pa.string()),
                                      ('billing_order', pa.int32())]),
    'bridge_product_movie': pa.schema([('product_id', pa.string()), ('movie_id', pa.string()),
                                       ('relation_type', pa.string()), ('match_status', pa.string())]),
}
AUDIT_TABLES = {
    'catalog_decision': pa.schema([
        ('product_id', pa.string()), ('old_classification', pa.string()), ('classification', pa.string()),
        ('movie_id', pa.string()), ('reason', pa.string()), ('sources_json', pa.string()),
        ('evidence_json', pa.string()), ('rule_version', pa.string()), ('subtype', pa.string()),
    ]),
    'catalog_review_coverage': pa.schema([
        ('product_id', pa.string()), ('classification', pa.string()), ('reason', pa.string()),
        ('reviews', pa.int64()), ('film_reviews', pa.int64()),
    ]),
    'audit_review_attribution': pa.schema([
        ('review_id', pa.string()), ('snap_record_number', pa.int64()), ('product_id', pa.string()),
        ('movie_id', pa.string()), ('reason', pa.string()), ('anchor_asin', pa.string()),
        ('anchor_snap_record_number', pa.int64()), ('edition_check', pa.string()),
    ]),
    'movie_release_evidence': pa.schema([
        ('movie_id', pa.string()), ('imdb_id', pa.string()), ('release_date', pa.string()),
        ('date_basis', pa.string()), ('sources_json', pa.string()),
    ]),
}
FACT_SCHEMA = pa.schema([
    ('review_id', pa.string()), ('product_id', pa.string()), ('movie_id', pa.string()), ('reviewer_id', pa.string()),
    ('score', pa.float64()), ('review_date_key', pa.int32()), ('helpful_votes', pa.int32()), ('total_votes', pa.int32()),
    ('review_year', pa.int32()), ('review_quarter', pa.int32()), ('review_month', pa.int32()), ('weekday', pa.int32()),
])
FACT_COLS = [f.name for f in FACT_SCHEMA]


def export_table(con, name, schema, warehouse):
    columns = [field.name for field in schema]
    cursor = con.execute(f"SELECT {', '.join(columns)} FROM {name}")
    arrays = {column: [] for column in columns}
    while rows := cursor.fetchmany(100000):
        for index, column in enumerate(columns):
            arrays[column].extend(row[index] for row in rows)
    table = pa.table({c: pa.array(arrays[c], type=schema.field(c).type) for c in columns}, schema=schema)
    target = warehouse / name
    target.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, target / 'part-00000.parquet', compression='snappy')
    return table.num_rows


def main(rel=REL, out=OUT, report_path=None):
    out.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    con = sqlite3.connect(rel.resolve().as_uri() + '?mode=ro', uri=True)
    con.execute('PRAGMA cache_size=-200000')
    report = {'tables': {}, 'seconds': {}}

    available = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    tables = dict(TABLES)
    for name, schema in AUDIT_TABLES.items():
        if name in available:
            columns = {row[1] for row in con.execute(f'PRAGMA table_info({name})')}
            tables[name] = pa.schema([field for field in schema if field.name in columns])
    for name, schema in tables.items():
        t = time.perf_counter()
        n = export_table(con, name, schema, out)
        report['tables'][name] = n
        report['seconds'][name] = round(time.perf_counter() - t, 2)
        print(f'{name}: {n} rows -> {out / name}', flush=True)

    # fact_review partitioned by review_year
    t = time.perf_counter()
    years = [r[0] for r in con.execute('SELECT DISTINCT review_year FROM fact_review ORDER BY 1')]
    total = 0
    for year in years:
        cur = con.execute(f"SELECT {', '.join(FACT_COLS)} FROM fact_review WHERE review_year = ?", (year,))
        rows = cur.fetchall()
        cols = {c: [r[i] for r in rows] for i, c in enumerate(FACT_COLS)}
        table = pa.table({c: pa.array(cols[c], type=FACT_SCHEMA.field(c).type) for c in FACT_COLS}, schema=FACT_SCHEMA)
        target = out / 'fact_review' / f'year={year}'
        target.mkdir(parents=True, exist_ok=True)
        pq.write_table(table, target / 'part-00000.parquet', compression='snappy')
        total += len(rows)
        print(f'fact_review year={year}: {len(rows)} rows', flush=True)
    report['tables']['fact_review'] = total
    report['seconds']['fact_review'] = round(time.perf_counter() - t, 2)
    con.close()

    # sizes
    report['bytes'] = sum(p.stat().st_size for p in out.rglob('*.parquet'))
    report['files'] = sum(1 for p in out.rglob('*.parquet'))
    report['total_seconds'] = round(time.perf_counter() - started, 1)
    report_path = report_path or out.parent / 'build_report.json'
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    schema = {name: {field.name: str(field.type) for field in definition}
              for name, definition in {**tables, 'fact_review': FACT_SCHEMA}.items()}
    (out.parent / 'schema.json').write_text(json.dumps({
        'format': 'parquet', 'compression': 'snappy',
        'partition_columns': {'fact_review': {'year': 'int32'}}, 'tables': schema,
    }, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rel', type=Path, default=REL)
    parser.add_argument('--out', type=Path, default=OUT)
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    main(args.rel, args.out, args.report)
