"""Build the corrected film analysis snapshot without modifying its inputs."""
from __future__ import annotations

import argparse
from contextlib import closing
import csv
import json
from pathlib import Path
import sqlite3
import sys

PROJECT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT))
from dw_project.scripts.build_relational_v2 import OUT as BASE, SOURCE as ODS
from dw_project.scripts.reconcile_catalog import readonly


def scalar(conn, statement):
    return conn.execute(statement).fetchone()[0]


def build_snapshot(base, ods, catalog, output):
    if output.exists():
        raise FileExistsError(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix('.building.sqlite')
    if temporary.exists():
        raise FileExistsError(temporary)
    try:
        with closing(readonly(base)) as baseline, closing(sqlite3.connect(temporary.resolve().as_uri(), uri=True)) as db:
            baseline.backup(db)
            db.execute('PRAGMA temp_store=MEMORY')
            db.execute('PRAGMA cache_size=-200000')
            db.execute('ATTACH ? AS ods', (ods.resolve().as_uri() + '?mode=ro',))
            db.execute('ATTACH ? AS policy', (catalog.resolve().as_uri() + '?mode=ro',))
            with db:
                products = scalar(db, 'SELECT COUNT(*) FROM dim_product')
                if products != scalar(db, 'SELECT COUNT(*) FROM policy.decision') or scalar(db, """
                    SELECT COUNT(*) FROM dim_product p LEFT JOIN policy.decision d USING(product_id)
                    WHERE d.product_id IS NULL OR p.classification IS NOT d.old_classification
                """):
                    raise ValueError('Product catalogue does not match the baseline inventory')
                db.execute('CREATE TABLE catalog_decision AS SELECT * FROM policy.decision')
                db.execute('CREATE UNIQUE INDEX catalog_decision_asin ON catalog_decision(product_id)')
                db.execute('CREATE INDEX catalog_decision_movie ON catalog_decision(movie_id) WHERE movie_id IS NOT NULL')
                old_counts = dict(db.execute('SELECT classification,COUNT(*) FROM dim_product GROUP BY 1'))
                old_facts = scalar(db, 'SELECT COUNT(*) FROM fact_review WHERE movie_id IS NOT NULL')
                old_works = dict(db.execute('SELECT title_type,COUNT(*) FROM dim_movie GROUP BY 1'))
                old_nonfeature_facts = dict(db.execute("""
                    SELECT m.title_type,COUNT(*) FROM fact_review f JOIN dim_movie m USING(movie_id)
                    WHERE m.title_type IS NOT 'movie' GROUP BY 1
                """))
                db.execute("""
                    CREATE TEMP TABLE extra_movie AS
                    SELECT m.movie_id AS ods_id, d.movie_id, m.imdb_id, m.title, m.original_title, m.release_year,
                           m.release_date, m.release_precision, m.quality_status
                    FROM (SELECT DISTINCT movie_id FROM catalog_decision WHERE movie_id IS NOT NULL) d
                    JOIN ods.movie m ON d.movie_id='imdb:'||m.imdb_id
                    WHERE NOT EXISTS(SELECT 1 FROM dim_movie e WHERE e.movie_id=d.movie_id)
                """)
                db.execute("""
                    INSERT INTO dim_movie
                    SELECT movie_id,title,original_title,release_year,release_date,release_precision,imdb_id,
                           quality_status,'movie' FROM extra_movie
                """)
                db.execute("""
                    INSERT OR IGNORE INTO dim_person
                    SELECT 'imdb:'||p.external_id,p.canonical_name,p.external_id
                    FROM extra_movie e JOIN ods.current_movie_person mp ON mp.movie_id=e.ods_id
                    JOIN ods.person p USING(person_id)
                    WHERE p.external_id GLOB 'nm[0-9]*' AND p.canonical_name IS NOT NULL
                """)
                db.execute("""
                    INSERT OR IGNORE INTO bridge_movie_person
                    SELECT e.movie_id,'imdb:'||p.external_id, CASE mp.role WHEN 'starring' THEN 'cast' ELSE mp.role END,
                           MIN(mp.billing_order)
                    FROM extra_movie e JOIN ods.current_movie_person mp ON mp.movie_id=e.ods_id
                    JOIN ods.person p USING(person_id)
                    WHERE mp.role IN ('cast','director','starring') AND p.external_id GLOB 'nm[0-9]*'
                      AND EXISTS(SELECT 1 FROM dim_person d WHERE d.person_id='imdb:'||p.external_id)
                    GROUP BY 1,2,3
                """)
                db.execute("""
                    INSERT OR IGNORE INTO dim_genre SELECT g.genre FROM extra_movie e
                    JOIN ods.movie_genre g ON g.movie_id=e.ods_id
                """)
                db.execute("""
                    INSERT OR IGNORE INTO bridge_movie_genre SELECT e.movie_id,g.genre FROM extra_movie e
                    JOIN ods.movie_genre g ON g.movie_id=e.ods_id
                """)
                if scalar(db, "SELECT COUNT(*) FROM policy.sqlite_master WHERE name='verified_work'"):
                    for movie in db.execute('SELECT * FROM policy.verified_work').fetchall():
                        mid, title, original, year, imdb, genres, director, name = movie
                        db.execute("""
                            INSERT OR IGNORE INTO dim_movie VALUES (?,?,?,?,NULL,'year',?,'verified','movie')
                        """, (mid, title, original, year, imdb))
                        db.execute('INSERT OR IGNORE INTO dim_person VALUES (?,?,?)', (director, name, director.split(':')[1]))
                        db.execute("INSERT OR IGNORE INTO bridge_movie_person VALUES (?,?,'director',NULL)", (mid, director))
                        for genre in (x for x in genres.split(',') if x and x != '\\N'):
                            db.execute('INSERT OR IGNORE INTO dim_genre VALUES (?)', (genre,))
                            db.execute('INSERT OR IGNORE INTO bridge_movie_genre VALUES (?,?)', (mid, genre))
                missing = scalar(db, """
                    SELECT COUNT(*) FROM catalog_decision c
                    WHERE c.movie_id IS NOT NULL AND NOT EXISTS (
                        SELECT 1 FROM dim_movie m WHERE m.movie_id=c.movie_id AND m.title_type='movie')
                """)
                if missing:
                    raise ValueError(f'{missing} mapped products lack a verified feature dimension row')
                db.execute("DELETE FROM bridge_movie_genre WHERE movie_id IN (SELECT movie_id FROM dim_movie WHERE title_type IS NOT 'movie')")
                db.execute("DELETE FROM bridge_movie_person WHERE movie_id IN (SELECT movie_id FROM dim_movie WHERE title_type IS NOT 'movie')")
                db.execute("DELETE FROM dim_movie WHERE title_type IS NOT 'movie'")
                db.execute("DELETE FROM dim_genre WHERE genre NOT IN (SELECT genre FROM bridge_movie_genre)")
                db.execute("UPDATE dim_product SET classification=(SELECT classification FROM catalog_decision d WHERE d.product_id=dim_product.product_id)")
                db.execute('DELETE FROM bridge_product_movie')
                db.execute("""
                    INSERT INTO bridge_product_movie
                    SELECT product_id,movie_id,'single_film_edition','confirmed' FROM catalog_decision
                    WHERE classification='movie' AND movie_id IS NOT NULL
                """)
                # Only touch products whose movie mapping changed. The fact
                # keeps its stable SNAP review_id and all original review rows.
                db.execute("""
                    UPDATE fact_review AS f SET movie_id=(
                        SELECT b.movie_id FROM bridge_product_movie b WHERE b.product_id=f.product_id
                    )
                    WHERE f.movie_id IS NOT NULL OR f.product_id IN (SELECT product_id FROM bridge_product_movie)
                """)
                db.execute('ANALYZE main')
                print('Film dimensions and review assignments rebuilt', flush=True)
            db.execute("""
                CREATE TABLE catalog_review_coverage AS
                SELECT p.product_id,p.classification,c.reason, count(f.review_id) AS reviews,
                       count(f.movie_id) AS film_reviews
                FROM dim_product p JOIN catalog_decision c USING(product_id) LEFT JOIN fact_review f USING(product_id)
                GROUP BY p.product_id
            """)
            db.execute('CREATE UNIQUE INDEX catalog_coverage_asin ON catalog_review_coverage(product_id)')
            totals = db.execute("""
                SELECT classification,COUNT(*),SUM(reviews),SUM(film_reviews)
                FROM catalog_review_coverage GROUP BY 1
            """).fetchall()
            reviews = scalar(db, 'SELECT COUNT(*) FROM fact_review')
            if reviews != scalar(baseline, 'SELECT COUNT(*) FROM fact_review') or sum(r[2] for r in totals) != reviews:
                raise ValueError('SNAP review conservation failed')
            if any(films and category != 'movie' for category, _, _, films in totals):
                raise ValueError('Non-movie or unresolved product is linked to feature review facts')
            if scalar(db, 'SELECT COUNT(*) FROM bridge_product_movie') != scalar(db, 'SELECT COUNT(DISTINCT product_id) FROM bridge_product_movie'):
                raise ValueError('One-review-to-one-film scope can admit only singleton product mappings')
            report = {
                'baseline_products': old_counts, 'baseline_movie_dimension_by_imdb_type': old_works,
                'baseline_non_feature_review_assignments_by_imdb_type': old_nonfeature_facts,
                'baseline_assigned_reviews': old_facts, 'all_reviews': reviews,
                'feature_works': scalar(db, 'SELECT COUNT(*) FROM dim_movie'),
                'added_ods_works': scalar(db, 'SELECT COUNT(*) FROM extra_movie'),
                'added_verified_film_reviews': scalar(db, """
                    SELECT SUM(r.film_reviews) FROM catalog_review_coverage r JOIN catalog_decision d USING(product_id)
                    WHERE d.old_classification='uncertain' AND r.film_reviews>0
                """) or 0,
                'classification': {c: {'products': p, 'reviews': r, 'film_reviews': f} for c, p, r, f in totals},
                'pending_with_catalog_evidence': scalar(db, """
                    SELECT COUNT(*) FROM catalog_decision WHERE classification='uncertain' AND sources_json<>'[]'
                """),
                'decisions': dict(db.execute('SELECT reason,COUNT(*) FROM catalog_decision GROUP BY 1')),
            }
            queue_path = output.with_name('pending_priority.csv')
            ranked = db.execute("""
                SELECT p.product_id,r.reviews,d.reason,d.sources_json
                FROM dim_product p JOIN catalog_review_coverage r USING(product_id)
                JOIN catalog_decision d USING(product_id)
                WHERE p.classification='uncertain' ORDER BY r.reviews DESC,p.product_id LIMIT 1000
            """)
            with queue_path.open('w', encoding='utf-8-sig', newline='') as stream:
                writer = csv.writer(stream)
                writer.writerow(['product_id', 'snap_reviews', 'decision_reason', 'catalog_sources'])
                writer.writerows(ranked)
            db.commit()
            db.execute('DETACH DATABASE ods')
            db.execute('DETACH DATABASE policy')
            if db.execute('PRAGMA main.quick_check').fetchone() != ('ok',):
                raise ValueError('The corrected SQLite file failed quick_check')
        temporary.replace(output)
        output.with_name('catalog_reconciliation.json').write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
    except BaseException:
        # Preserve the immutable source databases. A failed candidate is safe
        # to discard and can never replace the published SQLite file.
        temporary.unlink(missing_ok=True)
        raise


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', type=Path, default=BASE)
    parser.add_argument('--ods', type=Path, default=ODS)
    parser.add_argument('--catalog', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    build_snapshot(args.base, args.ods, args.catalog, args.output)
