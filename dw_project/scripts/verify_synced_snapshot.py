"""Check SQLite, Spark SQL and Neo4j before publishing an audited course release."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from dwlib.queries import BY_ID, normalise_params
from dwlib.runtime import canonical, create_spark, neo4j_driver, run_neo4j, run_spark, run_sqlite, sqlite_connect

PRODUCT_SQL = """
    SELECT c.product_id,c.classification,d.subtype,c.reviews,c.film_reviews
    FROM catalog_review_coverage c JOIN catalog_decision d ON c.product_id=d.product_id
    ORDER BY c.product_id
"""
PRODUCT_GRAPH = """
    MATCH (p:Product)
    RETURN p.product_id,p.classification,p.subtype,p.source_reviews,p.film_reviews ORDER BY p.product_id
"""


def signature(rows):
    manifest = hashlib.sha256()
    count = 0
    for row in rows:
        manifest.update((json.dumps(list(row), ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"))
        count += 1
    return {"rows": count, "sha256": manifest.hexdigest()}


def compare(label, *values):
    if any(value != values[0] for value in values[1:]):
        raise ValueError(f"{label} differs between backends")
    print(f"{label}: verified", flush=True)
    return values[0]


def verify(output):
    spark = create_spark()
    release_calendar = None
    try:
        with closing(sqlite_connect()) as sqlite, neo4j_driver() as driver, driver.session() as graph:
            products = compare("Complete ASIN classification and review counts",
                               signature(sqlite.execute(PRODUCT_SQL)),
                               signature(spark.sql(PRODUCT_SQL).toLocalIterator()),
                               signature(graph.run(PRODUCT_GRAPH)))
            summary_sql = """
                SELECT classification,count(*),sum(reviews),sum(film_reviews)
                FROM catalog_review_coverage GROUP BY classification ORDER BY classification
            """
            summary = compare("Classification distribution",
                              [tuple(row) for row in sqlite.execute(summary_sql)],
                              [tuple(row) for row in spark.sql(summary_sql).collect()],
                              [tuple(row) for row in graph.run("""
                                  MATCH (p:Product)
                                  RETURN p.classification,count(p),sum(p.source_reviews),sum(p.film_reviews)
                                  ORDER BY p.classification
                              """)])
            fact_sql = "SELECT count(*),count(movie_id) FROM fact_review"
            raw, verified = compare("Raw and linked fact counts in SQLite and Spark",
                                   tuple(sqlite.execute(fact_sql).fetchone()),
                                   tuple(spark.sql(fact_sql).first()))
            compare("Neo4j Review nodes and Movie review edges", (verified, verified),
                    (graph.run("MATCH (r:Review) RETURN count(r)").single()[0],
                     graph.run("MATCH (:Movie)-[r:HAS_REVIEW]->(:Review) RETURN count(r)").single()[0]))
            runs = []
            for table, query in (
                ("dim_movie", "MATCH (m:Movie) RETURN count(m)"),
                ("bridge_product_movie", "MATCH (:Product)-[r:EDITION_OF]->(:Movie) RETURN count(r)"),
                ("bridge_movie_genre", "MATCH (:Movie)-[r:HAS_GENRE]->(:Genre) RETURN count(r)"),
            ):
                statement = f"SELECT count(*) FROM {table}"
                runs.append((table, compare(table, sqlite.execute(statement).fetchone()[0],
                                           spark.sql(statement).first()[0], graph.run(query).single()[0])))
            movie_count_sql = """
                SELECT movie_id,count(*) FROM fact_review WHERE movie_id IS NOT NULL GROUP BY movie_id ORDER BY movie_id
            """
            compare("Review counts by feature work", signature(sqlite.execute(movie_count_sql)),
                    signature(spark.sql(movie_count_sql).toLocalIterator()),
                    signature(graph.run("""
                        MATCH (m:Movie)-[:HAS_REVIEW]->(r:Review)
                        RETURN m.movie_id,count(r) ORDER BY m.movie_id
                    """)))
            evidence_sql = "SELECT count(*) FROM audit_review_attribution"
            imported = compare("Explicit audit records in SQLite and Spark", sqlite.execute(evidence_sql).fetchone()[0],
                               spark.sql(evidence_sql).first()[0])
            sample = sqlite.execute("""
                SELECT a.review_id,a.product_id,a.movie_id
                FROM audit_review_attribution a WHERE a.snap_record_number % 100003 = 0
                ORDER BY a.review_id LIMIT 25
            """).fetchall()
            if not sample:
                raise ValueError("Missing deterministic new-review sample")
            compare("Newly attributed review identities in Neo4j", sample,
                    [tuple(row) for row in graph.run("""
                        UNWIND $ids AS id
                        MATCH (r:Review {review_id:id})<-[:HAS_REVIEW]-(m:Movie)
                        RETURN r.review_id,r.product_id,m.movie_id ORDER BY r.review_id
                    """, ids=[row[0] for row in sample])])
            if sqlite.execute("SELECT 1 FROM sqlite_master WHERE name='movie_release_evidence'").fetchone():
                scope = "SELECT movie_id,release_year,release_date,release_precision FROM dim_movie ORDER BY movie_id"
                inventory = compare("Release dates and precision across every movie",
                                    signature(sqlite.execute(scope)),
                                    signature(spark.sql(scope).toLocalIterator()),
                                    signature(graph.run("""
                                        MATCH (m:Movie)
                                        RETURN m.movie_id,m.release_year,m.release_date,m.release_precision
                                        ORDER BY m.movie_id
                                    """)))
                release_count = "SELECT COUNT(*) FROM movie_release_evidence"
                precise = compare("Date evidence and accepted release days",
                                  sqlite.execute(release_count).fetchone()[0],
                                  spark.sql(release_count).first()[0],
                                  sqlite.execute("SELECT count(release_date) FROM dim_movie").fetchone()[0],
                                  graph.run("""
                                      MATCH (m:Movie) WHERE m.release_precision='day'
                                      RETURN count(m.release_date)
                                  """).single()[0])
                cases = [
                    ("Q26", {"year": 2001, "month": 11}),
                    ("Q26", {"year": 1, "month": 1}),
                    ("Q27", {"year": 2001, "quarter": 4}),
                    ("Q27", {"year": 2001, "quarter": 1}),
                    *[("Q28", {"year": 0, "weekday": weekday}) for weekday in range(1, 8)],
                    ("Q28", {"year": 2001, "weekday": 7}),
                ]
                checks = []
                for query_id, raw_parameters in cases:
                    query = BY_ID[query_id]
                    parameters = normalise_params(query, raw_parameters)
                    results = run_sqlite(sqlite, query, parameters)[0]
                    compare(f"{query_id} {parameters}", canonical(results),
                            canonical(run_spark(spark, query, parameters)[0]),
                            canonical(run_neo4j(driver, query, parameters)[0]))
                    checks.append({"query": query_id, "parameters": parameters, "row": results[0]})
                weekday_total = sum(check["row"]["movies"] or 0 for check in checks
                                    if check["query"] == "Q28" and check["parameters"]["year"] == 0)
                if weekday_total != precise:
                    raise ValueError("The weekday buckets do not add up to the dated works")
                release_calendar = {"inventory": inventory, "dated_movies": precise, "query_cases": checks}
    finally:
        spark.stop()
    counts = {category: {"products": total, "raw_reviews": raw_count, "feature_reviews": film}
              for category, total, raw_count, film in summary}
    result = {"verified": True, "products": products, "classification": counts, "raw_review_rows": raw,
              "feature_review_rows": verified, "added_attributed_rows": imported,
              "sampled_graph_reviews": len(sample), "dimensions_and_bridges": dict(runs)}
    if release_calendar is not None:
        result["release_calendar"] = release_calendar
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(verify(args.output), ensure_ascii=False), flush=True)
