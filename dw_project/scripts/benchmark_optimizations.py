"""Measure three isolated optimizations without modifying the warehouses."""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dwlib.runtime import create_spark, neo4j_driver, sqlite_connect  # noqa: E402


def compare(before, after, repeats):
    runners = {'before': before, 'after': after}
    expected = before()
    if after() != expected:
        raise ValueError('Optimization changed the answer')
    measurements = {name: [] for name in runners}
    for trial in range(repeats):
        order = ('before', 'after') if trial % 2 == 0 else ('after', 'before')
        for name in order:
            started = time.perf_counter()
            answer = runners[name]()
            elapsed = (time.perf_counter() - started) * 1000
            if answer != expected:
                raise ValueError(f'{name} returned a different answer')
            measurements[name].append(round(elapsed, 4))
    return {
        'answer': expected,
        'runs_ms': measurements,
        'medians_ms': {name: round(statistics.median(times), 4) for name, times in measurements.items()},
    }


def sqlite_experiment(repeats):
    before = 'SELECT COUNT(*) FROM dim_movie NOT INDEXED WHERE release_year = ?'
    after = 'SELECT COUNT(*) FROM dim_movie WHERE release_year = ?'
    year = (2008,)
    con = sqlite_connect()
    try:
        result = compare(
            lambda: con.execute(before, year).fetchone()[0],
            lambda: con.execute(after, year).fetchone()[0], repeats,
        )
        result['plans'] = {
            name: [row[3] for row in con.execute('EXPLAIN QUERY PLAN ' + sql, year)]
            for name, sql in [('before', before), ('after', after)]
        }
        return result
    finally:
        con.close()


def spark_experiment(repeats):
    before = ('SELECT SUM(CASE WHEN review_year = 2008 AND movie_id IS NOT NULL '
              'THEN 1 ELSE 0 END) FROM fact_review')
    after = 'SELECT COUNT(*) FROM fact_review WHERE year = 2008 AND review_year = 2008 AND movie_id IS NOT NULL'
    spark = create_spark()
    try:
        result = compare(lambda: spark.sql(before).first()[0], lambda: spark.sql(after).first()[0], repeats)
        result['plans'] = {
            name: spark.sql(sql)._jdf.queryExecution().executedPlan().toString()
            for name, sql in [('before', before), ('after', after)]
        }
        return result
    finally:
        spark.stop()


def neo4j_experiment(repeats):
    before = "MATCH (m:Movie) WHERE coalesce(m.movie_id, '') = $id RETURN m.title AS title"
    after = "MATCH (m:Movie {movie_id: $id}) RETURN m.title AS title"
    movie = 'imdb:tt0304141'
    with neo4j_driver() as driver, driver.session() as session:
        result = compare(
            lambda: session.run(before, id=movie).single()['title'],
            lambda: session.run(after, id=movie).single()['title'], repeats,
        )
        result['plans'] = {
            name: session.run('EXPLAIN ' + cypher, id=movie).consume().plan
            for name, cypher in [('before', before), ('after', after)]
        }
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repeats', type=int, default=5)
    parser.add_argument('--out', type=Path, default=ROOT / 'data' / 'benchmarks' / 'optimization_ablation.json')
    args = parser.parse_args()
    if args.repeats < 2:
        parser.error('--repeats must be at least 2')
    report = {
        'generated_at': time.strftime('%Y-%m-%dT%H:%M:%S'),
        'repeats': args.repeats,
        'warmups_per_variant': 1,
        'same_data': 'One active warehouse snapshot; identical answer required for each before/after pair',
        'results': {},
    }
    for name, run in [('sqlite', sqlite_experiment), ('spark', spark_experiment), ('neo4j', neo4j_experiment)]:
        result = run(args.repeats)
        report['results'][name] = result
        print(name, result['medians_ms'], flush=True)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
