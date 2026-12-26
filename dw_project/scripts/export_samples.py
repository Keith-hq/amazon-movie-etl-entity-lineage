"""Export a compact, GitHub-friendly CSV sample of the relational star schema.

Full data (2.16 GB SQLite, 636 MB Parquet, Neo4j store) stays local; this script writes
the dimension/bridge tables in full and the complete movie-linked review fact (252,525 rows)
plus a 100,000-row random sample of the full review fact to dw_project/data/samples/.
"""
from __future__ import annotations

import csv
import random
import sqlite3
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / 'data' / 'relational_v2' / 'dw_relational.sqlite'
OUT = ROOT / 'data' / 'samples_v2'


def dump(con, sql, name, header=True):
    cur = con.execute(sql)
    cols = [d[0] for d in cur.description]
    n = 0
    with (OUT / name).open('w', encoding='utf-8', newline='') as f:
        w = csv.writer(f)
        if header:
            w.writerow(cols)
        while True:
            rows = cur.fetchmany(50000)
            if not rows:
                break
            w.writerows(rows)
            n += len(rows)
    print(f'{name}: {n} rows, {(OUT / name).stat().st_size / 1048576:.1f} MB', flush=True)
    return n


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    con = sqlite3.connect(str(DB))
    con.execute('PRAGMA temp_store=MEMORY')
    counts = {}
    counts['dim_movie.csv'] = dump(con, 'SELECT * FROM dim_movie ORDER BY movie_id', 'dim_movie.csv')
    counts['dim_person.csv'] = dump(con, 'SELECT * FROM dim_person ORDER BY person_id', 'dim_person.csv')
    counts['dim_genre.csv'] = dump(con, 'SELECT * FROM dim_genre ORDER BY genre', 'dim_genre.csv')
    counts['dim_date.csv'] = dump(con, 'SELECT * FROM dim_date ORDER BY date_key', 'dim_date.csv')
    counts['dim_product.csv'] = dump(con, 'SELECT * FROM dim_product ORDER BY product_id', 'dim_product.csv')
    counts['bridge_movie_genre.csv'] = dump(con, 'SELECT * FROM bridge_movie_genre ORDER BY movie_id, genre', 'bridge_movie_genre.csv')
    counts['bridge_movie_person.csv'] = dump(con, 'SELECT * FROM bridge_movie_person ORDER BY movie_id, person_id, role', 'bridge_movie_person.csv')
    counts['bridge_product_movie.csv'] = dump(con, 'SELECT * FROM bridge_product_movie ORDER BY product_id, movie_id', 'bridge_product_movie.csv')
    counts['fact_movie_review.csv'] = dump(con, 'SELECT * FROM fact_review WHERE movie_id IS NOT NULL ORDER BY review_id', 'fact_movie_review.csv')
    # 100k random sample of the full 7.9M fact (deterministic seed), for demonstrating the full fact grain
    cur = con.execute('SELECT review_id, product_id, movie_id, reviewer_id, score, review_date_key, helpful_votes, total_votes, review_year, review_quarter, review_month, weekday FROM fact_review')
    cols = [d[0] for d in cur.description]
    rng = random.Random(20261226)
    n = 0
    with (OUT / 'fact_review_sample_100k.csv').open('w', encoding='utf-8', newline='') as f:
        w = csv.writer(f); w.writerow(cols)
        while True:
            rows = cur.fetchmany(200000)
            if not rows:
                break
            for r in rows:
                if rng.random() < 0.01264:  # ~100k of 7.91M
                    w.writerow(r); n += 1
    counts['fact_review_sample_100k.csv'] = n
    print(f'fact_review_sample_100k.csv: {n} rows, {(OUT / "fact_review_sample_100k.csv").stat().st_size / 1048576:.1f} MB', flush=True)
    con.close()
    total = sum(p.stat().st_size for p in OUT.glob('*.csv'))
    print('total CSV MB', round(total / 1048576, 1), 'seconds', round(time.time() - t0, 1), flush=True)


if __name__ == '__main__':
    main()

