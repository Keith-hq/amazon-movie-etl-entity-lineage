"""Flask web application: query workbench across the three storage models.

Run (must use the Spark-capable environment at an ASCII path):
    D:\\datasets\\dw_venv\\Scripts\\python.exe dw_project\\web\\app.py
Then open http://127.0.0.1:5000
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
import threading
import time
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from flask import Flask, jsonify, render_template, request  # noqa: E402

from dwlib.queries import QUERIES, BY_ID, normalise_params  # noqa: E402
from dwlib.runtime import (sqlite_connect, create_spark, neo4j_driver, run_sqlite, run_spark, run_neo4j)  # noqa: E402
from dwlib.runtime import BENCHMARKS, GOVERNANCE, GRAPH_REPORT, ODS_DB, PARQUET, REL_DB  # noqa: E402

app = Flask(__name__, template_folder=str(ROOT / 'web' / 'templates'), static_folder=str(ROOT / 'web' / 'static'))
app.json.ensure_ascii = False

_lock = threading.Lock()
_state = {'sqlite': None, 'spark': None, 'driver': None, 'spark_error': None}
HISTORY = ROOT / 'data' / 'benchmarks' / 'web_history.jsonl'


def get_sqlite():
    if _state['sqlite'] is None:
        _state['sqlite'] = sqlite_connect()
    return _state['sqlite']


def get_spark():
    if _state['spark'] is None and _state['spark_error'] is None:
        try:
            _state['spark'] = create_spark()
        except Exception as exc:  # keep UI alive even if Spark cannot start
            _state['spark_error'] = f'{type(exc).__name__}: {exc}'
    return _state['spark']


def get_driver():
    if _state['driver'] is None:
        _state['driver'] = neo4j_driver()
    return _state['driver']


def _clean(rows):
    out = []
    for r in rows:
        d = {}
        for k, v in r.items():
            if hasattr(v, 'item'):
                v = v.item()
            d[k] = v
        out.append(d)
    return out


@app.get('/')
def index():
    return render_template('index.html')


@app.get('/api/overview')
def api_overview():
    con = get_sqlite()
    counts = {t: con.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0] for t in
              ['dim_movie', 'dim_person', 'dim_genre', 'dim_product', 'bridge_movie_person', 'bridge_movie_genre',
               'bridge_product_movie', 'fact_review']}
    counts['fact_review_with_movie'] = con.execute('SELECT COUNT(*) FROM fact_review WHERE movie_id IS NOT NULL').fetchone()[0]
    sizes = {}
    for key, path in [('relational_sqlite', Path(REL_DB)), ('file_parquet', Path(PARQUET))]:
        if path.is_dir():
            sizes[key] = sum(p.stat().st_size for p in path.rglob('*') if p.is_file())
        elif path.exists():
            sizes[key] = path.stat().st_size
    graph = {}
    lp = GRAPH_REPORT
    if lp.exists():
        g = json.loads(lp.read_text(encoding='utf-8'))
        graph = {'node_counts': g.get('node_counts'), 'rel_counts': g.get('rel_counts')}
    return jsonify({'counts': counts, 'sizes': sizes, 'graph': graph,
                    'backends': {'sqlite': 'SQLite 星型模型（关系型）', 'spark': 'Spark 3.5.5 local[4] + Parquet（分布式文件型）',
                                 'neo4j': 'Neo4j 4.4.40 Community（图数据库）'}})


@app.get('/api/queries')
def api_queries():
    return jsonify([{k: q[k] for k in ('id', 'title', 'category', 'description', 'params')} for q in QUERIES])


@app.post('/api/run')
def api_run():
    body = request.get_json(force=True, silent=True) or {}
    qid = body.get('id')
    if qid not in BY_ID:
        return jsonify({'error': 'unknown query id'}), 400
    q = BY_ID[qid]
    try:
        params = normalise_params(q, body.get('params') or {})
    except Exception as exc:
        return jsonify({'error': f'参数错误: {exc}'}), 400
    backends = body.get('backends') or ['sqlite', 'spark', 'neo4j']
    out = {'id': qid, 'title': q['title'], 'params': params, 'backends': {}}
    for b in backends:
        t0 = time.perf_counter()
        try:
            if b == 'sqlite':
                rows, ms = run_sqlite(get_sqlite(), q, params)
            elif b == 'spark':
                spark = get_spark()
                if spark is None:
                    raise RuntimeError(_state['spark_error'] or 'Spark unavailable')
                rows, ms = run_spark(spark, q, params)
            elif b == 'neo4j':
                rows, ms = run_neo4j(get_driver(), q, params)
            else:
                raise ValueError('unknown backend')
            out['backends'][b] = {'ok': True, 'elapsed_ms': round(ms, 2), 'row_count': len(rows),
                                  'columns': list(rows[0].keys()) if rows else [], 'rows': _clean(rows)[:200]}
        except Exception as exc:
            out['backends'][b] = {'ok': False, 'error': f'{type(exc).__name__}: {exc}', 'elapsed_ms': round((time.perf_counter() - t0) * 1000, 2)}
    try:
        HISTORY.parent.mkdir(parents=True, exist_ok=True)
        with HISTORY.open('a', encoding='utf-8') as f:
            f.write(json.dumps({'at': time.strftime('%Y-%m-%dT%H:%M:%S'), 'id': qid, 'params': params,
                                'timings': {b: v.get('elapsed_ms') for b, v in out['backends'].items()}}, ensure_ascii=False) + '\n')
    except Exception:
        pass
    return jsonify(out)


@app.get('/api/benchmark')
def api_benchmark():
    p = BENCHMARKS / 'benchmark_results.json'
    if not p.exists():
        return jsonify({'results': []})
    return jsonify(json.loads(p.read_text(encoding='utf-8')))


@app.get('/api/governance')
def api_governance():
    g = GOVERNANCE
    out = {}
    for name in ['quality_report', 'metadata_catalog', 'lineage', 'provenance']:
        p = g / f'{name}.json'
        out[name] = json.loads(p.read_text(encoding='utf-8')) if p.exists() else None
    return jsonify(out)


@app.get('/api/evidence/product/<asin>')
def api_product_evidence(asin):
    if not re.fullmatch(r'[a-zA-Z0-9]{10}', asin):
        return jsonify({'error': 'ASIN 应为 10 位字母或数字。'}), 400
    with closing(sqlite_connect()) as con:
        con.row_factory = sqlite3.Row
        asin = asin.upper()
        row = con.execute("""
            SELECT p.product_id,p.classification,p.crawl_status,b.movie_id,m.title
            FROM dim_product p LEFT JOIN bridge_product_movie b USING(product_id)
            LEFT JOIN dim_movie m ON m.movie_id=b.movie_id WHERE p.product_id=?
        """, (asin,)).fetchall()
        if not row:
            return jsonify({'error': '该 ASIN 不在 SNAP 商品清单内。'}), 404
        result = {'product': dict(row[0]), 'works': [dict(item) for item in row if item['movie_id']]}
        if con.execute("SELECT 1 FROM sqlite_master WHERE name='catalog_decision'").fetchone():
            decision = con.execute("""
                SELECT d.old_classification,d.reason,d.sources_json,d.evidence_json,d.rule_version,
                       r.reviews,r.film_reviews FROM catalog_decision d
                JOIN catalog_review_coverage r USING(product_id) WHERE d.product_id=?
            """, (asin,)).fetchone()
            if decision:
                result['decision'] = dict(decision)
                for name in ['sources', 'evidence']:
                    result['decision'][name] = json.loads(result['decision'].pop(name + '_json'))
        result['sample_reviews'] = [item['review_id'] for item in con.execute(
            'SELECT review_id FROM fact_review WHERE product_id=? ORDER BY review_id LIMIT 3', (asin,))]
    return jsonify(result)


@app.get('/api/evidence/review/<review_id>')
def api_review_evidence(review_id):
    if not re.fullmatch(r'[a-zA-Z0-9_:-]{1,128}', review_id):
        return jsonify({'error': '评论 ID 格式无效。'}), 400
    if not ODS_DB.is_file():
        return jsonify({'error': '原始层数据库未挂载。'}), 503
    with closing(sqlite_connect()) as con:
        fact = con.execute('SELECT movie_id FROM fact_review WHERE review_id=?', (review_id,)).fetchone()
    if fact is None:
        return jsonify({'error': '仓库中没有该评论 ID。'}), 404
    with closing(sqlite3.connect(ODS_DB.resolve().as_uri() + '?mode=ro', uri=True)) as con:
        con.row_factory = sqlite3.Row
        row = con.execute("""
            SELECT r.source_review_id,r.product_id,r.reviewer_id,r.profile_name,r.helpfulness_raw,
                   r.helpful_votes,r.total_votes,r.score,r.score_raw,r.review_time,r.review_time_utc,
                   r.summary,r.review_text,r.record_number,r.raw_start_line,r.raw_end_line,
                   r.raw_start_offset,r.raw_end_offset,s.url AS source_url,s.sha256 AS source_sha256,
                   s.parser_version
            FROM review r JOIN source_file s USING(file_id) WHERE r.source_review_id=?
        """, (review_id,)).fetchone()
    if row is None:
        return jsonify({'error': '评论存在，但原始层缺少对应记录。'}), 404
    return jsonify(dict(row) | {'movie_id': fact[0]})


@app.get('/api/history')
def api_history():
    if not HISTORY.exists():
        return jsonify([])
    rows = []
    for line in HISTORY.read_text(encoding='utf-8').splitlines()[-100:]:
        try:
            rows.append(json.loads(line))
        except ValueError:
            pass
    return jsonify(rows)


def _warm():
    try:
        get_sqlite()
        get_spark()
        get_driver()
    except Exception as exc:
        print('warmup error', exc, flush=True)


if __name__ == '__main__':
    port = int(os.environ.get('DW_WEB_PORT', '5000'))
    threading.Thread(target=_warm, daemon=True).start()
    app.run(host='127.0.0.1', port=port, threaded=True, debug=False, use_reloader=False)
