"""Load the property graph model into Neo4j (bolt://127.0.0.1:7687).

Graph model
-----------
Nodes   : Movie, Person, Genre, Product, Review
Rels    : (Person)-[:DIRECTED]->(Movie), (Person)-[:ACTED_IN]->(Movie),
          (Movie)-[:HAS_GENRE]->(Genre), (Product)-[:EDITION_OF]->(Movie),
          (Movie)-[:HAS_REVIEW]->(Review)
Source  : dw_project/data/relational_v2/dw_relational.sqlite (star schema built from the ODS warehouse)
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import time
from pathlib import Path

from neo4j import GraphDatabase

ROOT = Path(__file__).resolve().parents[1]
REL = ROOT / 'data' / 'relational_v2' / 'dw_relational.sqlite'
REPORT = ROOT / 'data' / 'graph_v2' / 'load_report.json'
URI = 'bolt://127.0.0.1:7687'


def chunks(seq, size):
    for i in range(0, len(seq), size):
        yield seq[i:i + size]


def cast_rows(con):
    return [dict(person_id=person, movie_id=movie, billing_order=order)
            for person, movie, order in con.execute(
                "SELECT person_id, movie_id, billing_order FROM bridge_movie_person WHERE role = 'cast'")]


def refresh_cast_billing():
    """Add billing order to existing cast relationships without rebuilding the graph."""
    with sqlite3.connect(REL.as_uri() + '?mode=ro', uri=True) as con:
        rows = cast_rows(con)
    with GraphDatabase.driver(URI, auth=None) as driver, driver.session() as session:
        count = session.run('MATCH ()-[r:ACTED_IN]->() RETURN count(r) AS n').single()['n']
        if count != len(rows):
            raise ValueError(f'v2 cast cardinality mismatch: SQLite={len(rows)}, Neo4j={count}')
        updated = 0
        for batch in chunks(rows, 5000):
            updated += session.run(
                "UNWIND $rows AS row MATCH (p:Person {person_id: row.person_id})"
                "-[r:ACTED_IN]->(m:Movie {movie_id: row.movie_id}) "
                "SET r.billing_order = row.billing_order RETURN count(r) AS n", rows=batch,
            ).single()['n']
        if updated != len(rows):
            raise ValueError(f'Only {updated} of {len(rows)} cast relationships matched')
    print(f'Updated billing_order on {updated} existing cast relationships', flush=True)


def main(rel=REL, uri=URI, report_path=REPORT, replace_existing=False):
    report_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(rel.resolve().as_uri() + '?mode=ro', uri=True)
    driver = GraphDatabase.driver(uri, auth=None)
    started = time.perf_counter()
    report = {'nodes': {}, 'relationships': {}, 'seconds': {}}

    with driver.session() as s:
        if s.run('MATCH (n) RETURN 1 AS present LIMIT 1').single() is not None:
            if not replace_existing:
                raise ValueError('Neo4j already contains nodes. Use an empty course database or explicitly opt into replacement.')
            s.run('MATCH (n) DETACH DELETE n').consume()
        for label, prop in [('Movie', 'movie_id'), ('Person', 'person_id'), ('Genre', 'name'),
                            ('Product', 'product_id'), ('Review', 'review_id')]:
            s.run(f'CREATE CONSTRAINT {label.lower()}_{prop}_uniq IF NOT EXISTS FOR (n:{label}) REQUIRE n.{prop} IS UNIQUE').consume()

        def load_nodes(label, cypher, rows, size=10000, key=None):
            t = time.perf_counter()
            n = 0
            for batch in chunks(rows, size):
                s.run(cypher, rows=batch).consume()
                n += len(batch)
            report['nodes'][label] = n
            report['seconds'][label] = round(time.perf_counter() - t, 2)
            print(f'nodes {label}: {n} in {report["seconds"][label]}s', flush=True)

        # Movie nodes with pre-aggregated review statistics
        stats = {r[0]: (r[1], r[2]) for r in con.execute(
            'SELECT movie_id, COUNT(*), AVG(score) FROM fact_review WHERE movie_id IS NOT NULL GROUP BY movie_id')}
        rows = []
        for mid, title, otitle, year, imdb, released, precision in con.execute(
                'SELECT movie_id, title, original_title, release_year, imdb_id, release_date, release_precision FROM dim_movie'):
            cnt, avg = stats.get(mid, (0, None))
            rows.append({'movie_id': mid, 'title': title, 'original_title': otitle, 'release_year': year,
                         'imdb_id': imdb, 'release_date': released, 'release_precision': precision,
                         'review_count': cnt, 'avg_score': (round(avg, 4) if avg is not None else None)})
        load_nodes('Movie', "UNWIND $rows AS row CREATE (:Movie {movie_id: row.movie_id, title: row.title, "
                   "original_title: row.original_title, release_year: row.release_year, imdb_id: row.imdb_id, "
                   "release_date: row.release_date, release_precision: row.release_precision, "
                   "review_count: row.review_count, avg_score: row.avg_score})", rows, 5000)

        rows = [{'person_id': r[0], 'name': r[1], 'external_id': r[2]} for r in con.execute('SELECT person_id, canonical_name, external_id FROM dim_person')]
        load_nodes('Person', "UNWIND $rows AS row CREATE (:Person {person_id: row.person_id, name: row.name, external_id: row.external_id})", rows, 5000)

        rows = [{'name': r[0]} for r in con.execute('SELECT genre FROM dim_genre')]
        load_nodes('Genre', "UNWIND $rows AS row CREATE (:Genre {name: row.name})", rows, 1000)

        has_subtypes = 'subtype' in {row[1] for row in con.execute('PRAGMA table_info(catalog_decision)')}
        if has_subtypes:
            product_query = """
                SELECT p.product_id,p.classification,d.subtype,c.reviews,c.film_reviews
                FROM dim_product p JOIN catalog_decision d USING(product_id)
                JOIN catalog_review_coverage c USING(product_id)
            """
        else:
            product_query = 'SELECT product_id,classification,classification,NULL,NULL FROM dim_product'
        rows = [{'product_id': pid, 'classification': kind, 'subtype': subtype,
                 'source_reviews': raw_count, 'film_reviews': film_count}
                for pid, kind, subtype, raw_count, film_count in con.execute(product_query)]
        load_nodes('Product', "UNWIND $rows AS row CREATE (:Product {product_id: row.product_id, "
                   "classification: row.classification, subtype: row.subtype, source_reviews: row.source_reviews, "
                   "film_reviews: row.film_reviews})", rows, 10000)

        # Review nodes attached to their movie
        t = time.perf_counter()
        cur = con.execute('SELECT review_id, movie_id, score, review_year, review_quarter, review_month, weekday, product_id '
                          'FROM fact_review WHERE movie_id IS NOT NULL')
        n = 0
        while True:
            batch = cur.fetchmany(5000)
            if not batch:
                break
            rows = [dict(zip(('review_id', 'movie_id', 'score', 'review_year', 'review_quarter',
                              'review_month', 'weekday', 'product_id'), row)) for row in batch]
            s.run("UNWIND $rows AS row MATCH (m:Movie {movie_id: row.movie_id}) "
                  "CREATE (m)-[:HAS_REVIEW]->(:Review {review_id: row.review_id, product_id: row.product_id, "
                  "score: row.score, review_year: row.review_year, review_quarter: row.review_quarter, "
                  "review_month: row.review_month, weekday: row.weekday})", rows=rows).consume()
            n += len(rows)
        report['nodes']['Review'] = n
        report['relationships']['HAS_REVIEW'] = n
        report['seconds']['Review+HAS_REVIEW'] = round(time.perf_counter() - t, 2)
        print(f'Review nodes + HAS_REVIEW: {n}', flush=True)

        def load_rels(name, cypher, rows, size=10000):
            t = time.perf_counter()
            for batch in chunks(rows, size):
                s.run(cypher, rows=batch).consume()
            report['relationships'][name] = len(rows)
            report['seconds'][name] = round(time.perf_counter() - t, 2)
            print(f'rels {name}: {len(rows)} in {report["seconds"][name]}s', flush=True)

        rows = [{'person_id': r[0], 'movie_id': r[1]} for r in con.execute("SELECT person_id, movie_id FROM bridge_movie_person WHERE role = 'director'")]
        load_rels('DIRECTED', "UNWIND $rows AS row MATCH (p:Person {person_id: row.person_id}), (m:Movie {movie_id: row.movie_id}) CREATE (p)-[:DIRECTED]->(m)", rows)
        load_rels('ACTED_IN', "UNWIND $rows AS row MATCH (p:Person {person_id: row.person_id}), "
                  "(m:Movie {movie_id: row.movie_id}) "
                  "CREATE (p)-[:ACTED_IN {billing_order: row.billing_order}]->(m)", cast_rows(con))
        rows = [{'movie_id': r[0], 'genre': r[1]} for r in con.execute('SELECT movie_id, genre FROM bridge_movie_genre')]
        load_rels('HAS_GENRE', "UNWIND $rows AS row MATCH (m:Movie {movie_id: row.movie_id}), (g:Genre {name: row.genre}) CREATE (m)-[:HAS_GENRE]->(g)", rows)
        rows = [{'product_id': r[0], 'movie_id': r[1]} for r in con.execute('SELECT product_id, movie_id FROM bridge_product_movie')]
        load_rels('EDITION_OF', "UNWIND $rows AS row MATCH (p:Product {product_id: row.product_id}), (m:Movie {movie_id: row.movie_id}) CREATE (p)-[:EDITION_OF]->(m)", rows)

        # verification counts
        labels = {r[0]: r[1] for r in s.run('MATCH (n) RETURN labels(n)[0] AS label, count(*) AS c')}
        rels = {r[0]: r[1] for r in s.run('MATCH ()-[r]->() RETURN type(r) AS t, count(*) AS c')}
    driver.close()
    report['node_counts'] = labels
    report['rel_counts'] = rels
    report['total_seconds'] = round(time.perf_counter() - started, 1)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({k: report[k] for k in ('node_counts', 'rel_counts', 'total_seconds')}, ensure_ascii=False, indent=2), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--refresh-cast-billing', action='store_true', help='Update existing ACTED_IN edges in place')
    parser.add_argument('--rel', type=Path, default=REL)
    parser.add_argument('--uri', default=URI)
    parser.add_argument('--report', type=Path, default=REPORT)
    parser.add_argument('--replace-existing', action='store_true', help='Delete existing nodes in the specified dedicated database before loading')
    args = parser.parse_args()
    if args.refresh_cast_billing:
        refresh_cast_billing()
    else:
        main(args.rel, args.uri, args.report, args.replace_existing)
