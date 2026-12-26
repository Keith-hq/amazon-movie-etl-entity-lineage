"""Export the relational star schema to Hive-style Parquet datasets (the file-based warehouse).

The Parquet warehouse is the storage layer queried by Spark SQL (see spark_queries.py).
fact_review is partitioned by review_year; dimension and bridge tables are single Parquet files.
"""
from __future__ import annotations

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
FACT_SCHEMA = pa.schema([
    ('review_id', pa.string()), ('product_id', pa.string()), ('movie_id', pa.string()), ('reviewer_id', pa.string()),
    ('score', pa.float64()), ('review_date_key', pa.int32()), ('helpful_votes', pa.int32()), ('total_votes', pa.int32()),
    ('review_year', pa.int32()), ('review_quarter', pa.int32()), ('review_month', pa.int32()), ('weekday', pa.int32()),
])
FACT_COLS = [f.name for f in FACT_SCHEMA]


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    con = sqlite3.connect(str(REL))
    con.execute('PRAGMA cache_size=-200000')
    report = {'tables': {}, 'seconds': {}}

    for name, schema in TABLES.items():
        t = time.perf_counter()
        cols = [f.name for f in schema]
        cur = con.execute(f"SELECT {', '.join(cols)} FROM {name}")
        arrays = {c: [] for c in cols}
        n = 0
        while True:
            rows = cur.fetchmany(100000)
            if not rows:
                break
            for i, c in enumerate(cols):
                arrays[c].extend(r[i] for r in rows)
            n += len(rows)
        table = pa.table({c: pa.array(arrays[c], type=schema.field(c).type) for c in cols}, schema=schema)
        target = OUT / name
        target.mkdir(parents=True, exist_ok=True)
        pq.write_table(table, target / 'part-00000.parquet', compression='snappy')
        report['tables'][name] = n
        report['seconds'][name] = round(time.perf_counter() - t, 2)
        print(f'{name}: {n} rows -> {target}', flush=True)

    # fact_review partitioned by review_year
    t = time.perf_counter()
    years = [r[0] for r in con.execute('SELECT DISTINCT review_year FROM fact_review ORDER BY 1')]
    total = 0
    for year in years:
        cur = con.execute(f"SELECT {', '.join(FACT_COLS)} FROM fact_review WHERE review_year = ?", (year,))
        rows = cur.fetchall()
        cols = {c: [r[i] for r in rows] for i, c in enumerate(FACT_COLS)}
        table = pa.table({c: pa.array(cols[c], type=FACT_SCHEMA.field(c).type) for c in FACT_COLS}, schema=FACT_SCHEMA)
        target = OUT / 'fact_review' / f'year={year}'
        target.mkdir(parents=True, exist_ok=True)
        pq.write_table(table, target / 'part-00000.parquet', compression='snappy')
        total += len(rows)
        print(f'fact_review year={year}: {len(rows)} rows', flush=True)
    report['tables']['fact_review'] = total
    report['seconds']['fact_review'] = round(time.perf_counter() - t, 2)
    con.close()

    # sizes
    report['bytes'] = sum(p.stat().st_size for p in OUT.rglob('*') if p.is_file())
    report['files'] = sum(1 for p in OUT.rglob('*') if p.is_file())
    report['total_seconds'] = round(time.perf_counter() - started, 1)
    (ROOT / 'data' / 'file_dw_v2' / 'build_report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)


if __name__ == '__main__':
    main()
