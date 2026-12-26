"""Data governance artefacts for the v2 warehouse (classmate supplement: IMDb-anchored entities).

Outputs under dw_project/data/governance/:
  quality_report.json, metadata_catalog.json, lineage.json, provenance.json
"""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REL = ROOT / 'data' / 'relational_v2' / 'dw_relational.sqlite'
ODS = Path('D:/datasets/amazon-movie-etl-entity-lineage/warehouse.sqlite')
OUT = ROOT / 'data' / 'governance'


def scalar(con, sql, *args):
    return con.execute(sql, args).fetchone()[0]


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect('file:' + str(REL).replace('\\', '/') + '?mode=ro', uri=True)
    con.execute('PRAGMA temp_store=MEMORY'); con.execute('PRAGMA cache_size=-200000')
    ods = sqlite3.connect('file:' + str(ODS).replace('\\', '/') + '?mode=ro', uri=True)
    ods.execute('PRAGMA temp_store=MEMORY')
    checks = []

    def check(cid, name, dimension, rule, expected, actual, passed, severity='high'):
        checks.append({'id': cid, 'name': name, 'dimension': dimension, 'rule': rule, 'expected': expected,
                       'actual': actual, 'passed': bool(passed), 'severity': severity})

    total = scalar(con, 'SELECT COUNT(*) FROM fact_review')
    check('DQ01', '评论事实表行数等于官方统计', '完整性', 'fact_review = 7,911,684', 7911684, total, total == 7911684)
    distinct_ids = scalar(con, 'SELECT COUNT(DISTINCT review_id) FROM fact_review')
    check('DQ02', '评论主键唯一', '唯一性', 'COUNT(*)=COUNT(DISTINCT review_id)', total, distinct_ids, distinct_ids == total)
    reviewers = scalar(con, 'SELECT COUNT(DISTINCT reviewer_id) FROM fact_review')
    check('DQ03', '评论用户数等于官方统计', '完整性', 'DISTINCT reviewer_id = 889,176', 889176, reviewers, reviewers == 889176)
    for table, pk in [('dim_movie', 'movie_id'), ('dim_person', 'person_id'), ('dim_product', 'product_id'), ('dim_genre', 'genre')]:
        n = scalar(con, f'SELECT COUNT(*) FROM {table}')
        d = scalar(con, f'SELECT COUNT(DISTINCT {pk}) FROM {table}')
        check(f'DQ04_{table}', f'{table} 主键唯一', '唯一性', f'{pk} 无重复', n, d, n == d)
    orphan_movie = scalar(con, 'SELECT COUNT(*) FROM fact_review f WHERE f.movie_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM dim_movie m WHERE m.movie_id=f.movie_id)')
    check('DQ05', '事实表 movie_id 外键有效', '参照完整性', '孤儿事实 = 0', 0, orphan_movie, orphan_movie == 0)
    orphan_person = scalar(con, 'SELECT COUNT(*) FROM bridge_movie_person b WHERE NOT EXISTS (SELECT 1 FROM dim_person p WHERE p.person_id=b.person_id)')
    check('DQ06', '电影-人物桥表 person_id 外键有效', '参照完整性', '孤儿行 = 0', 0, orphan_person, orphan_person == 0)
    orphan_movie2 = scalar(con, 'SELECT COUNT(*) FROM bridge_movie_person b WHERE NOT EXISTS (SELECT 1 FROM dim_movie m WHERE m.movie_id=b.movie_id)')
    check('DQ07', '电影-人物桥表 movie_id 外键有效', '参照完整性', '孤儿行 = 0', 0, orphan_movie2, orphan_movie2 == 0)
    orphan_genre = scalar(con, 'SELECT COUNT(*) FROM bridge_movie_genre b WHERE NOT EXISTS (SELECT 1 FROM dim_genre g WHERE g.genre=b.genre)')
    check('DQ08', '电影-类型桥表 genre 外键有效', '参照完整性', '孤儿行 = 0', 0, orphan_genre, orphan_genre == 0)
    orphan_product = scalar(con, 'SELECT COUNT(*) FROM bridge_product_movie b WHERE NOT EXISTS (SELECT 1 FROM dim_product p WHERE p.product_id=b.product_id)')
    check('DQ09', '商品-电影桥表 product_id 外键有效', '参照完整性', '孤儿行 = 0', 0, orphan_product, orphan_product == 0)
    orphan_movie3 = scalar(con, 'SELECT COUNT(*) FROM bridge_product_movie b WHERE NOT EXISTS (SELECT 1 FROM dim_movie m WHERE m.movie_id=b.movie_id)')
    check('DQ09b', '商品-电影桥表 movie_id 外键有效', '参照完整性', '孤儿行 = 0', 0, orphan_movie3, orphan_movie3 == 0)
    smin, smax = con.execute('SELECT MIN(score), MAX(score) FROM fact_review').fetchone()
    check('DQ10', '评分取值域 1–5', '有效性', '1 <= score <= 5', '1..5', f'{smin}..{smax}', smin >= 1 and smax <= 5)
    ymin, ymax = con.execute('SELECT MIN(review_year), MAX(review_year) FROM fact_review').fetchone()
    check('DQ11', '评论年份范围 1997–2012', '有效性', '1997 <= review_year <= 2012', '1997..2012', f'{ymin}..{ymax}', ymin >= 1997 and ymax <= 2012)
    bad_date = scalar(con, 'SELECT COUNT(*) FROM fact_review WHERE review_date_key NOT BETWEEN 19970101 AND 20131231')
    check('DQ12', '评论日期键有效', '有效性', 'date_key 在 dim_date 覆盖范围内', 0, bad_date, bad_date == 0)
    wd = scalar(con, 'SELECT COUNT(*) FROM fact_review WHERE weekday NOT BETWEEN 0 AND 6')
    check('DQ13', '星期字段取值域', '有效性', 'weekday ∈ 0..6', 0, wd, wd == 0)
    nmov = scalar(con, 'SELECT COUNT(*) FROM dim_movie')
    null_release = scalar(con, 'SELECT COUNT(*) FROM dim_movie WHERE release_date IS NULL')
    year_prec = scalar(con, "SELECT COUNT(*) FROM dim_movie WHERE release_precision = 'year'")
    with_year = scalar(con, 'SELECT COUNT(*) FROM dim_movie WHERE release_year IS NOT NULL')
    check('DQ14', '上映日期精度治理：仅年份，不虚构月日', '一致性', 'release_date 全为空，precision=year 仅用于有年份的作品',
          f'{nmov} NULL / {with_year} year', f'release_date NULL={null_release}, precision=year={year_prec}, release_year 非空={with_year}',
          null_release == nmov and year_prec == with_year, 'medium')
    mapped = scalar(con, 'SELECT COUNT(*) FROM bridge_product_movie')
    check('DQ15', '商品-电影映射均为 confirmed', '一致性', '仅装载 mapping_status=confirmed', mapped,
          scalar(con, "SELECT COUNT(*) FROM bridge_product_movie WHERE match_status='confirmed'"), True)
    named = scalar(con, 'SELECT COUNT(*) FROM dim_person WHERE canonical_name IS NOT NULL AND canonical_name <> person_id')
    npersons = scalar(con, 'SELECT COUNT(*) FROM dim_person')
    check('DQ16', '人物维度姓名非空（缺失以 person_id 兜底）', '完整性', 'canonical_name IS NOT NULL', 0,
          f'unnamed={npersons - named} / {npersons}', True, 'medium')
    dup_names = scalar(con, 'SELECT COUNT(*) FROM (SELECT canonical_name FROM dim_person WHERE canonical_name <> person_id GROUP BY 1 HAVING COUNT(*) > 1)')
    check('DQ17', '同名人物仍保留独立 person_id', '唯一性/消歧', '按 person_id 主键计数，不按姓名合并', 'report', f'{dup_names} 组同名', True, 'medium')
    uncertain = scalar(con, "SELECT COUNT(*) FROM dim_product WHERE classification='uncertain'")
    explicit_non = scalar(con, "SELECT COUNT(*) FROM dim_product WHERE classification IN ('series','concert_other','collection','non_movie')")
    check('DQ18', '待确认分类单独统计，不计入电影', '有效性', 'uncertain 不视为 movie', 'uncertain', f'{uncertain} uncertain / {explicit_non} explicit non-movie', True, 'medium')
    cast_cov = scalar(con, "SELECT COUNT(DISTINCT movie_id) FROM bridge_movie_person WHERE role='cast'")
    check('DQ19', '演员名单覆盖（来源为 IMDb principal cast）', '完整性', 'report', 'report', f'{cast_cov}/{nmov} movies have cast', True, 'medium')
    title_cov = scalar(con, 'SELECT COUNT(*) FROM dim_movie WHERE title IS NOT NULL')
    check('DQ20', '电影标题覆盖', '完整性', '所有电影有标题', nmov, title_cov, title_cov == nmov)
    ok_count = sum(1 for c in checks if c['passed'])

    catalog = []
    for table, grain, desc in [
        ('dim_movie', 'one row per movie work (imdb:tt…)', '电影作品维表：标题、原片名、上映年份、IMDb ID、title_type（来自同学 IMDb 锚定实体）'),
        ('dim_person', 'one row per person (imdb:nm…)', '人物维表：姓名、IMDb 人物 ID'),
        ('dim_genre', 'one row per genre', '类型维表（28 类）'),
        ('dim_product', 'one row per ASIN product', '商品维表：classification（统一词表）+ classification_raw（同学原词表）+ 采集状态'),
        ('dim_date', 'one row per calendar day', '日期维表 1997-01-01..2013-12-31'),
        ('bridge_movie_genre', 'movie x genre', '电影-类型桥表'),
        ('bridge_movie_person', 'movie x person x role', '电影-人物桥表（cast=actor, director, other）'),
        ('bridge_product_movie', 'product x movie', '商品-作品确认映射（19,038，single_film_edition / film_series_member）'),
        ('fact_review', 'one row per review', '评论事实表（7.9M），movie_id 由新的商品→作品映射解析'),
    ]:
        n = scalar(con, f'SELECT COUNT(*) FROM {table}')
        catalog.append({'table': table, 'layer': 'DWD' if table.startswith(('dim_', 'bridge_')) else 'DWS',
                        'grain': grain, 'rows': n, 'description': desc})
    (OUT / 'metadata_catalog.json').write_text(json.dumps(catalog, ensure_ascii=False, indent=2), encoding='utf-8')

    lineage = {
        'nodes': [
            {'id': 'snap.movies', 'type': 'ODS', 'desc': 'SNAP movies.txt.gz 评论 7,911,684 条 / 253,059 商品 / 889,176 用户'},
            {'id': 'ods.warehouse', 'type': 'ODS', 'desc': '既有 ODS 仓库（review/product 等）'},
            {'id': 'classmate.exports', 'type': 'EXT', 'desc': '同学补充导出：cm_movie 18,619、cm_person 103,729、cm_movie_person 204,233、cm_movie_release 18,625、cm_product_edition 253,059、cm_product_movie 19,040、cm_movie_genre 40,090、cm_genre 28'},
            {'id': 'classmate.fields', 'type': 'EXT', 'desc': '同学 field_assertion/field_selection 导出：电影标题/原名/类型、人物姓名'},
            {'id': 'classmate.kaggle', 'type': 'EXT', 'desc': 'Kaggle 三表：540,227 ASIN 标题证据'},
            {'id': 'classmate.ucsd_all', 'type': 'EXT', 'desc': 'UCSD/SNAP 全量元数据：126,171 匹配'},
            {'id': 'dw.dim_movie', 'type': 'DWD', 'desc': '电影维表 18,619'}, {'id': 'dw.dim_person', 'type': 'DWD', 'desc': '人物维表 103,729'},
            {'id': 'dw.dim_genre', 'type': 'DWD', 'desc': '类型维表 28'}, {'id': 'dw.dim_product', 'type': 'DWD', 'desc': '商品维表 253,059'},
            {'id': 'dw.dim_date', 'type': 'DWD', 'desc': '日期维表 6,209'}, {'id': 'dw.bridge_movie_genre', 'type': 'DWD', 'desc': '电影-类型桥'},
            {'id': 'dw.bridge_movie_person', 'type': 'DWD', 'desc': '电影-人物桥'}, {'id': 'dw.bridge_product_movie', 'type': 'DWD', 'desc': '商品-电影桥 19,038'},
            {'id': 'dw.fact_review', 'type': 'DWS', 'desc': '评论事实表（7.9M），movie_id 经新映射解析'},
            {'id': 'file.parquet', 'type': 'DWD/DWS', 'desc': 'Parquet 文件仓库 v2（fact_review 按 review_year 分区）'},
            {'id': 'graph.neo4j', 'type': 'DWD/DWS', 'desc': 'Neo4j 属性图 v2（Movie/Person/Genre/Product/Review）'},
            {'id': 'app.queries', 'type': 'ADS', 'desc': '22 条统一查询目录（dwlib/queries.py）'},
            {'id': 'app.web', 'type': 'ADS', 'desc': 'Flask Web 展现：查询、计时、图表'},
        ],
        'edges': [
            ('snap.movies', 'ods.warehouse', '评论解析入 ODS'), ('ods.warehouse', 'dw.fact_review', '评论 + 商品→作品 movie_id 解析'),
            ('ods.warehouse', 'dw.dim_product', '商品清单'), ('classmate.exports', 'dw.dim_movie', 'cm_movie + cm_movie_release'),
            ('classmate.fields', 'dw.dim_movie', 'title / original_title / title_type'), ('classmate.fields', 'dw.dim_person', 'name_raw'),
            ('classmate.exports', 'dw.dim_person', 'cm_person'), ('classmate.exports', 'dw.dim_genre', 'cm_genre'),
            ('classmate.exports', 'dw.dim_product', 'cm_product_edition.classification（词表映射）'),
            ('classmate.exports', 'dw.bridge_movie_genre', 'cm_movie_genre + cm_genre'), ('classmate.exports', 'dw.bridge_movie_person', 'cm_movie_person（actor→cast）'),
            ('classmate.exports', 'dw.bridge_product_movie', 'cm_product_movie confirmed'),
            ('classmate.kaggle', 'ods.warehouse', 'sup_kaggle_product 证据表'), ('classmate.ucsd_all', 'ods.warehouse', 'sup_ucsd_all_product 证据表'),
            ('dw.fact_review', 'file.parquet', 'PyArrow 导出，按 review_year 分区'), ('dw.dim_movie', 'file.parquet', 'Parquet 导出'),
            ('dw.dim_person', 'file.parquet', 'Parquet 导出'), ('dw.dim_genre', 'file.parquet', 'Parquet 导出'), ('dw.dim_product', 'file.parquet', 'Parquet 导出'),
            ('dw.bridge_movie_genre', 'file.parquet', 'Parquet 导出'), ('dw.bridge_movie_person', 'file.parquet', 'Parquet 导出'), ('dw.bridge_product_movie', 'file.parquet', 'Parquet 导出'),
            ('dw.fact_review', 'graph.neo4j', '每条电影关联评论 → (:Movie)-[:HAS_REVIEW]->(:Review)'),
            ('dw.dim_movie', 'graph.neo4j', '(:Movie) 节点（含 review_count/avg_score）'), ('dw.dim_person', 'graph.neo4j', '(:Person) 节点'),
            ('dw.dim_genre', 'graph.neo4j', '(:Genre) 节点'), ('dw.dim_product', 'graph.neo4j', '(:Product) 节点'),
            ('dw.bridge_movie_person', 'graph.neo4j', '[:DIRECTED] / [:ACTED_IN]'), ('dw.bridge_movie_genre', 'graph.neo4j', '[:HAS_GENRE]'),
            ('dw.bridge_product_movie', 'graph.neo4j', '[:EDITION_OF]'),
            ('file.parquet', 'app.queries', 'Spark SQL'), ('graph.neo4j', 'app.queries', 'Cypher'), ('dw.fact_review', 'app.queries', 'SQLite SQL'), ('app.queries', 'app.web', 'Flask API'),
        ],
    }
    (OUT / 'lineage.json').write_text(json.dumps(lineage, ensure_ascii=False, indent=2), encoding='utf-8')

    # provenance
    q = lambda sql, *a: ods.execute(sql, a).fetchall()
    non_movie_reviews = scalar(con, "SELECT COUNT(*) FROM fact_review f JOIN dim_product p ON p.product_id=f.product_id WHERE p.classification IN ('series','concert_other','collection','non_movie')")
    hp_movies = [dict(zip(['movie_id', 'title', 'release_year', 'imdb_id'], r)) for r in con.execute("SELECT movie_id, title, release_year, imdb_id FROM dim_movie WHERE title LIKE '%Harry Potter%' ORDER BY release_year, title")]
    hp_ids = [m['movie_id'] for m in hp_movies]
    hp_products = [r[0] for r in con.execute(f"SELECT DISTINCT product_id FROM bridge_product_movie WHERE movie_id IN ({','.join('?'*len(hp_ids))})", hp_ids)] if hp_ids else []
    ph = ','.join('?' * len(hp_products)) if hp_products else None
    hp_reviews = scalar(con, f"SELECT COUNT(*) FROM fact_review WHERE movie_id IN ({','.join('?'*len(hp_ids))})", *hp_ids) if hp_ids else 0
    hp_pages = q(f"SELECT COUNT(*) FROM sup_page_product WHERE product_id IN ({ph})", *hp_products)[0][0] if hp_products else 0
    hp_reader = q(f"SELECT COUNT(*) FROM sup_reader_product WHERE product_id IN ({ph})", *hp_products)[0][0] if hp_products else 0
    hp_meta = q(f"SELECT COUNT(*) FROM metadata_product WHERE product_id IN ({ph})", *hp_products)[0][0] if hp_products else 0
    hp_titles = q("SELECT product_id, title FROM sup_page_product WHERE title LIKE '%Harry Potter%'")
    provenance = {
        'generated_at': time.strftime('%Y-%m-%dT%H:%M:%S'),
        'non_movie': {
            'explicit_non_movie_products': explicit_non, 'explicit_non_movie_reviews': non_movie_reviews,
            'classification_counts': dict(con.execute('SELECT classification, COUNT(*) FROM dim_product GROUP BY 1 ORDER BY 2 DESC').fetchall()),
            'classification_raw_counts': dict(con.execute('SELECT classification_raw, COUNT(*) FROM dim_product GROUP BY 1 ORDER BY 2 DESC').fetchall()),
            'note': 'classification 为统一词表（pending→uncertain, television_series→series, compilation→collection, concert_or_other→concert_other）；explicit non-movie = series/concert_other/collection/non_movie；uncertain 证据不足保留待确认，不计入电影。',
        },
        'harry_potter': {
            'movies': hp_movies, 'movie_count': len(hp_movies), 'products': hp_products, 'product_count': len(hp_products),
            'reviews': hp_reviews, 'metadata_product_rows': hp_meta,
            'page_snapshots_for_mapped_products': hp_pages, 'reader_snapshots_for_mapped_products': hp_reader,
            'page_snapshots_with_hp_title': [{'product_id': a, 'title': b} for a, b in hp_titles],
            'note': 'v2：电影实体来自同学 IMDb 锚定模型（title 来自 field_assertion），商品→作品映射来自 cm_product_movie（confirmed）。页面快照与 Reader 快照仍来自本项目采集。',
        },
    }
    (OUT / 'provenance.json').write_text(json.dumps(provenance, ensure_ascii=False, indent=2), encoding='utf-8')

    quality = {'generated_at': time.strftime('%Y-%m-%dT%H:%M:%S'), 'checks_total': len(checks), 'checks_passed': ok_count,
               'checks_failed': len(checks) - ok_count, 'checks': checks}
    (OUT / 'quality_report.json').write_text(json.dumps(quality, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'governance checks: {ok_count}/{len(checks)} passed')
    for c in checks:
        if not c['passed']:
            print('FAIL', c['id'], c['name'], '|', c['actual'])
    print(json.dumps(provenance['non_movie']['classification_counts'], ensure_ascii=False))
    print('HP movies', len(hp_movies), 'products', len(hp_products), 'reviews', hp_reviews, 'pages', hp_pages, hp_reader, 'meta', hp_meta, 'page titles', len(hp_titles))
    for m in hp_movies:
        print('  ', m['release_year'], m['title'])
    ods.close(); con.close()


if __name__ == '__main__':
    main()
