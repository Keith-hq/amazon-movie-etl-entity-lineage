"""Build the relational data warehouse (star schema) for the final project.

Source : existing ODS warehouse (D:/datasets/amazon-movie-etl-entity-lineage/warehouse.sqlite)
Target : dw_project/data/relational/dw_relational.sqlite

Layers
------
ODS  : review / product / movie / person / movie_person / movie_genre / product_movie ...
DWD  : dim_movie, dim_person, dim_genre, dim_product, bridge_*   (cleaned, deduplicated)
DWS  : fact_review (grain = one review, with movie_id resolved through confirmed product_movie)
ADS  : queries in dw_project/dwlib/queries.py (not materialised here)
"""
from __future__ import annotations

import json
import sqlite3
import time
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = Path('D:/datasets/amazon-movie-etl-entity-lineage/warehouse.sqlite')
OUT = ROOT / 'data' / 'relational' / 'dw_relational.sqlite'

DDL = [
    """CREATE TABLE dim_date (
        date_key INTEGER PRIMARY KEY, date TEXT NOT NULL, year INTEGER NOT NULL,
        quarter INTEGER NOT NULL, month INTEGER NOT NULL, day INTEGER NOT NULL,
        weekday INTEGER NOT NULL, weekday_name TEXT NOT NULL, is_weekend INTEGER NOT NULL)""",
    """CREATE TABLE dim_movie (
        movie_id TEXT PRIMARY KEY, title TEXT, original_title TEXT, release_year INTEGER,
        release_date TEXT, release_precision TEXT, imdb_id TEXT, quality_status TEXT)""",
    """CREATE TABLE dim_person (person_id TEXT PRIMARY KEY, canonical_name TEXT, external_id TEXT)""",
    """CREATE TABLE dim_genre (genre TEXT PRIMARY KEY)""",
    """CREATE TABLE dim_product (product_id TEXT PRIMARY KEY, classification TEXT, crawl_status TEXT)""",
    """CREATE TABLE bridge_movie_genre (movie_id TEXT NOT NULL, genre TEXT NOT NULL, PRIMARY KEY (movie_id, genre))""",
    """CREATE TABLE bridge_movie_person (movie_id TEXT NOT NULL, person_id TEXT NOT NULL, role TEXT NOT NULL,
        billing_order INTEGER, PRIMARY KEY (movie_id, person_id, role))""",
    """CREATE TABLE bridge_product_movie (product_id TEXT NOT NULL, movie_id TEXT NOT NULL,
        relation_type TEXT NOT NULL, match_status TEXT NOT NULL, PRIMARY KEY (product_id, movie_id))""",
    """CREATE TABLE fact_review (
        review_id TEXT PRIMARY KEY, product_id TEXT NOT NULL, movie_id TEXT, reviewer_id TEXT NOT NULL,
        score REAL NOT NULL, review_date_key INTEGER NOT NULL, helpful_votes INTEGER, total_votes INTEGER,
        review_year INTEGER NOT NULL, review_quarter INTEGER NOT NULL, review_month INTEGER NOT NULL,
        weekday INTEGER NOT NULL)""",
]

INDEXES = [
    'CREATE INDEX idx_fact_review_movie ON fact_review(movie_id)',
    'CREATE INDEX idx_fact_review_product ON fact_review(product_id)',
    'CREATE INDEX idx_fact_review_date ON fact_review(review_date_key)',
    'CREATE INDEX idx_fact_review_year ON fact_review(review_year, review_quarter)',
    'CREATE INDEX idx_fact_review_score ON fact_review(score)',
    'CREATE INDEX idx_dim_movie_year ON dim_movie(release_year)',
    'CREATE INDEX idx_bmp_person ON bridge_movie_person(person_id, role)',
    'CREATE INDEX idx_bmp_movie ON bridge_movie_person(movie_id)',
    'CREATE INDEX idx_bmg_genre ON bridge_movie_genre(genre)',
    'CREATE INDEX idx_bpm_movie ON bridge_product_movie(movie_id)',
    'CREATE INDEX idx_dim_person_name ON dim_person(canonical_name)',
]

WEEKDAY_NAMES = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']


def main():
    OUT.parent.mkdir(parents=True, exist_ok=True)
    if OUT.exists():
        OUT.unlink()
    started = time.perf_counter()
    timings = {}
    con = sqlite3.connect(str(OUT))
    con.execute('PRAGMA journal_mode=OFF')
    con.execute('PRAGMA synchronous=OFF')
    con.execute('PRAGMA temp_store=MEMORY')
    con.execute('PRAGMA cache_size=-400000')
    con.execute('ATTACH DATABASE ? AS src', (str(SOURCE),))
    for statement in DDL:
        con.execute(statement)

    # dim_date 1997-01-01 .. 2013-12-31 (covers review dates and release years)
    rows = []
    day = date(1997, 1, 1)
    end = date(2013, 12, 31)
    while day <= end:
        wd = day.weekday()
        rows.append((int(day.strftime('%Y%m%d')), day.isoformat(), day.year, (day.month - 1) // 3 + 1,
                     day.month, day.day, wd, WEEKDAY_NAMES[wd], 1 if wd >= 5 else 0))
        day += timedelta(days=1)
    con.executemany('INSERT INTO dim_date VALUES (?,?,?,?,?,?,?,?,?)', rows)

    t = time.perf_counter()
    con.execute("""INSERT INTO dim_movie
        SELECT movie_id, title, original_title, release_year, release_date, release_precision, imdb_id, quality_status
        FROM src.movie""")
    timings['dim_movie'] = round(time.perf_counter() - t, 2)

    t = time.perf_counter()
    con.execute("""INSERT INTO dim_person
        SELECT person_id, COALESCE(NULLIF(TRIM(canonical_name), ''), person_id), external_id FROM src.person""")
    timings['dim_person'] = round(time.perf_counter() - t, 2)

    t = time.perf_counter()
    con.execute('INSERT INTO dim_genre SELECT DISTINCT genre FROM src.movie_genre')
    con.execute('INSERT INTO dim_product SELECT product_id, classification, crawl_status FROM src.product')
    con.execute("""INSERT OR IGNORE INTO bridge_movie_genre
        SELECT DISTINCT movie_id, genre FROM src.movie_genre""")
    con.execute("""INSERT OR IGNORE INTO bridge_movie_person
        SELECT movie_id, person_id, role, MIN(billing_order) FROM src.movie_person GROUP BY movie_id, person_id, role""")
    con.execute("""INSERT OR IGNORE INTO bridge_product_movie
        SELECT DISTINCT product_id, movie_id, relation_type, match_status FROM src.product_movie WHERE match_status = 'confirmed'""")
    timings['dims_and_bridges'] = round(time.perf_counter() - t, 2)

    # fact_review: one row per review; movie_id resolved through confirmed product->movie mapping
    t = time.perf_counter()
    con.execute('CREATE TEMP TABLE pm AS SELECT product_id, MIN(movie_id) AS movie_id FROM bridge_product_movie GROUP BY product_id')
    con.execute("CREATE INDEX temp.idx_pm_pid ON pm(product_id)")
    con.execute("""
        INSERT INTO fact_review
        SELECT r.source_review_id, r.product_id, pm.movie_id, r.reviewer_id, r.score,
               CAST(REPLACE(SUBSTR(r.review_time_utc, 1, 10), '-', '') AS INTEGER),
               r.helpful_votes, r.total_votes,
               CAST(SUBSTR(r.review_time_utc, 1, 4) AS INTEGER),
               (CAST(SUBSTR(r.review_time_utc, 6, 2) AS INTEGER) - 1) / 3 + 1,
               CAST(SUBSTR(r.review_time_utc, 6, 2) AS INTEGER),
               (CAST(strftime('%w', SUBSTR(r.review_time_utc, 1, 10)) AS INTEGER) + 6) % 7
        FROM src.review r LEFT JOIN pm ON pm.product_id = r.product_id
    """)
    timings['fact_review_insert'] = round(time.perf_counter() - t, 2)

    t = time.perf_counter()
    for statement in INDEXES:
        con.execute(statement)
    con.execute('ANALYZE')
    con.commit()
    timings['indexes_and_analyze'] = round(time.perf_counter() - t, 2)

    counts = {}
    for table in ['dim_date', 'dim_movie', 'dim_person', 'dim_genre', 'dim_product', 'bridge_movie_genre',
                  'bridge_movie_person', 'bridge_product_movie', 'fact_review']:
        counts[table] = con.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
    counts['fact_review_with_movie'] = con.execute('SELECT COUNT(*) FROM fact_review WHERE movie_id IS NOT NULL').fetchone()[0]
    counts['distinct_reviewers'] = con.execute('SELECT COUNT(DISTINCT reviewer_id) FROM fact_review').fetchone()[0]
    con.execute('DETACH DATABASE src')
    con.close()
    report = {'generated_at': time.strftime('%Y-%m-%dT%H:%M:%S'), 'source_db': str(SOURCE), 'target_db': str(OUT),
              'db_bytes': OUT.stat().st_size, 'counts': counts, 'timings_seconds': timings,
              'total_seconds': round(time.perf_counter() - started, 1)}
    (OUT.parent / 'build_report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)


if __name__ == '__main__':
    main()
