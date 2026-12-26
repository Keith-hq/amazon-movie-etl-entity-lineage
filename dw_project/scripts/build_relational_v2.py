"""Build the v2 relational star schema from the classmate supplement (IMDb-anchored entity model).

Sources
-------
* ODS warehouse (reviews, product list)                    : D:/datasets/amazon-movie-etl-entity-lineage/warehouse.sqlite
* classmate supplement DB (cm_* tables, ucsd_all, kaggle)  : dw_project/data/supplement/classmate_20261226/classmate_supplement_20261226.sqlite
* classmate field exports (movie titles, person names)     : D:/datasets/classmate_bundle_20261226/data/exports/full_exports

Target: dw_project/data/relational_v2/dw_relational.sqlite
"""
from __future__ import annotations

import gzip
import json
import sqlite3
import time
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = Path('D:/datasets/amazon-movie-etl-entity-lineage/warehouse.sqlite')
SUP = ROOT / 'data' / 'supplement' / 'classmate_20261226' / 'classmate_supplement_20261226.sqlite'
EXPORTS = Path('D:/datasets/classmate_bundle_20261226/data/exports/full_exports')
OUT = ROOT / 'data' / 'relational_v2' / 'dw_relational.sqlite'

DDL = [
    """CREATE TABLE dim_date (
        date_key INTEGER PRIMARY KEY, date TEXT NOT NULL, year INTEGER NOT NULL,
        quarter INTEGER NOT NULL, month INTEGER NOT NULL, day INTEGER NOT NULL,
        weekday INTEGER NOT NULL, weekday_name TEXT NOT NULL, is_weekend INTEGER NOT NULL)""",
    """CREATE TABLE dim_movie (
        movie_id TEXT PRIMARY KEY, title TEXT, original_title TEXT, release_year INTEGER,
        release_date TEXT, release_precision TEXT, imdb_id TEXT, quality_status TEXT, title_type TEXT)""",
    """CREATE TABLE dim_person (person_id TEXT PRIMARY KEY, canonical_name TEXT, external_id TEXT)""",
    """CREATE TABLE dim_genre (genre TEXT PRIMARY KEY)""",
    """CREATE TABLE dim_product (product_id TEXT PRIMARY KEY, classification TEXT, classification_raw TEXT, crawl_status TEXT)""",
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
CLASS_MAP = {'pending': 'uncertain', 'television_series': 'series', 'compilation': 'collection',
             'concert_or_other': 'concert_other', 'movie': 'movie', 'non_movie': 'non_movie'}


def load_selected_fields():
    """(entity_type, entity_id, field_name) -> value, from field_selection(_member) + field_assertion."""
    accepted = {}
    with gzip.open(EXPORTS / 'field_selection_member.jsonl.gz', 'rt', encoding='utf-8', errors='replace') as f:
        for line in f:
            try:
                d = json.loads(line)
            except Exception:
                continue
            if d.get('disposition') == 'accepted':
                accepted[d['selection_id']] = d['assertion_id']
    chosen = {}
    with gzip.open(EXPORTS / 'field_selection.jsonl.gz', 'rt', encoding='utf-8', errors='replace') as f:
        for line in f:
            try:
                d = json.loads(line)
            except Exception:
                continue
            if d.get('entity_type') not in ('movie', 'person'):
                continue
            aid = accepted.get(d['selection_id'])
            if aid and d.get('selection_status') == 'selected':
                chosen.setdefault((d['entity_type'], d['entity_id'], d['field_name']), set()).add(aid)
    values = {}
    fallback = {}
    with gzip.open(EXPORTS / 'field_assertion.jsonl.gz', 'rt', encoding='utf-8', errors='replace') as f:
        for line in f:
            try:
                d = json.loads(line)
            except Exception:
                continue
            et = d.get('entity_type')
            if et not in ('movie', 'person'):
                continue
            key = (et, d.get('entity_id'), d.get('field_name'))
            raw = d.get('normalized_value_json')
            try:
                val = json.loads(raw) if raw is not None else None
            except Exception:
                val = raw
            if key not in fallback and val not in (None, ''):
                fallback[key] = val
            if key in chosen and d['assertion_id'] in chosen[key]:
                values[key] = val
    for k, v in fallback.items():
        values.setdefault(k, v)
    return values


def main():
    OUT.parent.mkdir(parents=True, exist_ok=True)
    if OUT.exists():
        OUT.unlink()
    started = time.perf_counter()
    timings = {}
    print('loading selected fields from exports ...', flush=True)
    t = time.perf_counter()
    fields = load_selected_fields()
    timings['load_fields'] = round(time.perf_counter() - t, 1)
    print('fields loaded', len(fields), timings['load_fields'], 's', flush=True)

    con = sqlite3.connect(str(OUT))
    con.execute('PRAGMA journal_mode=OFF'); con.execute('PRAGMA synchronous=OFF')
    con.execute('PRAGMA temp_store=MEMORY'); con.execute('PRAGMA cache_size=-400000')
    con.execute('ATTACH DATABASE ? AS src', (str(SOURCE),))
    con.execute('ATTACH DATABASE ? AS sup', (str(SUP),))
    for statement in DDL:
        con.execute(statement)

    rows = []
    day = date(1997, 1, 1); end = date(2013, 12, 31)
    while day <= end:
        wd = day.weekday()
        rows.append((int(day.strftime('%Y%m%d')), day.isoformat(), day.year, (day.month - 1) // 3 + 1, day.month, day.day, wd, WEEKDAY_NAMES[wd], 1 if wd >= 5 else 0))
        day += timedelta(days=1)
    con.executemany('INSERT INTO dim_date VALUES (?,?,?,?,?,?,?,?,?)', rows)

    t = time.perf_counter()
    rel = {r[0]: r[1] for r in con.execute('SELECT movie_id, MIN(release_year) FROM sup.cm_movie_release GROUP BY 1')}
    movies = []
    for mid, status in con.execute('SELECT movie_id, entity_status FROM sup.cm_movie'):
        title = fields.get(('movie', mid, 'title'))
        otitle = fields.get(('movie', mid, 'original_title'))
        ttype = fields.get(('movie', mid, 'title_type'))
        yr = rel.get(mid)
        if yr is None:
            yr = fields.get(('movie', mid, 'release_year'))
            try:
                yr = int(yr) if yr is not None else None
            except Exception:
                yr = None
        imdb = mid[5:] if mid.startswith('imdb:') else None
        movies.append((mid, title, otitle, yr, None, 'year' if yr is not None else None, imdb, status, ttype))
    con.executemany('INSERT INTO dim_movie VALUES (?,?,?,?,?,?,?,?,?)', movies)
    timings['dim_movie'] = round(time.perf_counter() - t, 2)
    print('dim_movie', len(movies), 'with title', sum(1 for m in movies if m[1]), flush=True)

    t = time.perf_counter()
    persons = []
    for pid, status in con.execute('SELECT person_id, entity_status FROM sup.cm_person'):
        name = fields.get(('person', pid, 'name_raw'))
        persons.append((pid, name or pid, pid[5:] if pid.startswith('imdb:') else None))
    con.executemany('INSERT INTO dim_person VALUES (?,?,?)', persons)
    timings['dim_person'] = round(time.perf_counter() - t, 2)
    print('dim_person', len(persons), 'named', sum(1 for p in persons if p[1] != p[0]), flush=True)

    t = time.perf_counter()
    con.execute('INSERT INTO dim_genre SELECT canonical_name FROM sup.cm_genre')
    con.execute("""INSERT INTO dim_product
        SELECT p.product_id,
               CASE e.classification WHEN 'pending' THEN 'uncertain' WHEN 'television_series' THEN 'series'
                    WHEN 'compilation' THEN 'collection' WHEN 'concert_or_other' THEN 'concert_other' ELSE e.classification END,
               e.classification, p.crawl_status
        FROM src.product p LEFT JOIN sup.cm_product_edition e ON e.product_id = p.product_id""")
    con.execute("""INSERT OR IGNORE INTO bridge_movie_genre
        SELECT g.movie_id, x.canonical_name FROM sup.cm_movie_genre g JOIN sup.cm_genre x ON x.genre_id = g.genre_id
        WHERE g.mapping_status = 'confirmed' GROUP BY g.movie_id, x.canonical_name""")
    con.execute("""INSERT OR IGNORE INTO bridge_movie_person
        SELECT movie_id, person_id,
               CASE credit_role WHEN 'actor' THEN 'cast' WHEN 'director' THEN 'director' ELSE 'other' END,
               MIN(billing_order) FROM sup.cm_movie_person WHERE mapping_status = 'confirmed'
        GROUP BY movie_id, person_id, CASE credit_role WHEN 'actor' THEN 'cast' WHEN 'director' THEN 'director' ELSE 'other' END""")
    con.execute("""INSERT OR IGNORE INTO bridge_product_movie
        SELECT product_id, movie_id, relationship_type, mapping_status FROM sup.cm_product_movie WHERE mapping_status = 'confirmed'""")
    timings['dims_and_bridges'] = round(time.perf_counter() - t, 2)

    t = time.perf_counter()
    con.execute('CREATE TEMP TABLE pm AS SELECT product_id, MIN(movie_id) AS movie_id FROM bridge_product_movie GROUP BY product_id')
    con.execute('CREATE INDEX temp.idx_pm_pid ON pm(product_id)')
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
    con.execute('ANALYZE'); con.commit()
    timings['indexes_and_analyze'] = round(time.perf_counter() - t, 2)

    counts = {}
    for table in ['dim_date', 'dim_movie', 'dim_person', 'dim_genre', 'dim_product', 'bridge_movie_genre', 'bridge_movie_person', 'bridge_product_movie', 'fact_review']:
        counts[table] = con.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
    counts['fact_review_with_movie'] = con.execute('SELECT COUNT(*) FROM fact_review WHERE movie_id IS NOT NULL').fetchone()[0]
    counts['distinct_reviewers'] = con.execute('SELECT COUNT(DISTINCT reviewer_id) FROM fact_review').fetchone()[0]
    counts['movies_with_title'] = con.execute('SELECT COUNT(*) FROM dim_movie WHERE title IS NOT NULL').fetchone()[0]
    counts['movies_with_release_year'] = con.execute('SELECT COUNT(*) FROM dim_movie WHERE release_year IS NOT NULL').fetchone()[0]
    counts['persons_named'] = con.execute('SELECT COUNT(*) FROM dim_person WHERE canonical_name <> person_id').fetchone()[0]
    counts['classification'] = dict(con.execute('SELECT classification, COUNT(*) FROM dim_product GROUP BY 1').fetchall())
    con.execute('DETACH DATABASE src'); con.execute('DETACH DATABASE sup'); con.close()
    report = {'generated_at': time.strftime('%Y-%m-%dT%H:%M:%S'), 'source_db': str(SOURCE), 'supplement_db': str(SUP),
              'target_db': str(OUT), 'db_bytes': OUT.stat().st_size, 'counts': counts, 'timings_seconds': timings,
              'total_seconds': round(time.perf_counter() - started, 1)}
    (OUT.parent / 'build_report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)


if __name__ == '__main__':
    main()
