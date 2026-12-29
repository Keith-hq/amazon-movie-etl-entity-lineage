"""Run every catalogue query on the three storage models and record timings.

Backends: SQLite star schema (relational), Spark SQL on Parquet (distributed file),
Neo4j 4.4 property graph (Cypher).  One warm-up execution is discarded per backend and
query, then ``--repeats`` timed executions are recorded.  Results are compared across
backends (order-insensitive, numeric tolerance 0.001) to prove the same logical answer.
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dwlib.queries import QUERIES, normalise_params  # noqa: E402
from dwlib.runtime import (create_spark, sqlite_connect, neo4j_driver, run_sqlite, run_spark, run_neo4j,  # noqa: E402
                           canonical, PARQUET, REL_DB)

BACKENDS = ['sqlite', 'spark', 'neo4j']


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--repeats', type=int, default=3)
    parser.add_argument('--warmups', type=int, default=1)
    parser.add_argument('--out', type=Path, default=ROOT / 'data' / 'benchmarks')
    parser.add_argument('--figures', type=Path, default=ROOT / 'reports' / 'figures')
    parser.add_argument('--only', default='')
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    args.figures.mkdir(parents=True, exist_ok=True)

    t0 = time.time()
    con = sqlite_connect()
    spark = create_spark()
    driver = neo4j_driver()
    # engine warm-up
    con.execute('SELECT COUNT(*) FROM fact_review').fetchone()
    spark.sql('SELECT COUNT(*) FROM fact_review').collect()
    with driver.session() as s:
        s.run('MATCH (n) RETURN count(n)').consume()
    print(f'engines ready in {time.time() - t0:.1f}s', flush=True)

    runners = {
        'sqlite': lambda q, p: run_sqlite(con, q, p),
        'spark': lambda q, p: run_spark(spark, q, p),
        'neo4j': lambda q, p: run_neo4j(driver, q, p),
    }
    only = {x.strip() for x in args.only.split(',') if x.strip()}
    results = []
    for q in QUERIES:
        if only and q['id'] not in only:
            continue
        params = normalise_params(q, {})
        entry = {'id': q['id'], 'title': q['title'], 'category': q['category'], 'params': params, 'backends': {}}
        rows_by_backend = {}
        for b in BACKENDS:
            runner = runners[b]
            for _ in range(args.warmups):
                runner(q, params)
            runs = []
            rows = None
            for _ in range(args.repeats):
                rows, ms = runner(q, params)
                runs.append(round(ms, 2))
            rows_by_backend[b] = rows
            entry['backends'][b] = {
                'runs_ms': runs, 'median_ms': round(statistics.median(runs), 2),
                'mean_ms': round(statistics.mean(runs), 2), 'min_ms': round(min(runs), 2),
                'rows': len(rows or []),
            }
        canon = {b: canonical(rows_by_backend[b] or []) for b in BACKENDS}
        entry['consistent'] = canon['sqlite'] == canon['spark'] == canon['neo4j']
        entry['consistent_detail'] = {b: (canon[b] == canon['sqlite']) for b in BACKENDS}
        results.append(entry)
        med = {b: entry['backends'][b]['median_ms'] for b in BACKENDS}
        print(f"{q['id']} consistent={entry['consistent']} sqlite={med['sqlite']}ms spark={med['spark']}ms neo4j={med['neo4j']}ms rows={entry['backends']['sqlite']['rows']}", flush=True)

    report = {'generated_at': time.strftime('%Y-%m-%dT%H:%M:%S'), 'repeats': args.repeats, 'warmups': args.warmups,
              'environment': {'sqlite': f'SQLite (single process, {Path(REL_DB).stat().st_size:,} bytes)',
                              'spark': f'Spark {spark.version} {spark.sparkContext.master} + Parquet ({Path(PARQUET).parent.name})',
                              'neo4j': driver.get_server_info().agent}, 'results': results}
    (args.out / 'benchmark_results.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    with (args.out / 'benchmark_results.csv').open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f)
        w.writerow(['id', 'title', 'category', 'sqlite_median_ms', 'spark_median_ms', 'neo4j_median_ms', 'rows', 'consistent'])
        for e in results:
            w.writerow([e['id'], e['title'], e['category'], e['backends']['sqlite']['median_ms'],
                        e['backends']['spark']['median_ms'], e['backends']['neo4j']['median_ms'],
                        e['backends']['sqlite']['rows'], e['consistent']])
    driver.close()
    con.close()
    spark.stop()
    print('saved', args.out, 'total', round(time.time() - t0, 1), 's', flush=True)


if __name__ == '__main__':
    main()
