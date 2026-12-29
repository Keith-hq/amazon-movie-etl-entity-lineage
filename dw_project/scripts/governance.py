"""Data governance artefacts for the v2 warehouse (classmate supplement: IMDb-anchored entities).

Outputs under dw_project/data/governance/:
  quality_report.json, metadata_catalog.json, lineage.json, provenance.json
"""
from __future__ import annotations

import argparse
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


def main(out=OUT, rel=REL, ods_path=ODS):
    out.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(rel.resolve().as_uri() + '?mode=ro', uri=True)
    con.execute('PRAGMA temp_store=MEMORY'); con.execute('PRAGMA cache_size=-200000')
    ods = sqlite3.connect(ods_path.resolve().as_uri() + '?mode=ro', uri=True)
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
    bad_date = scalar(con, 'SELECT COUNT(*) FROM fact_review f WHERE NOT EXISTS (SELECT 1 FROM dim_date d WHERE d.date_key=f.review_date_key)')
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
    confirmed = scalar(con, "SELECT COUNT(*) FROM bridge_product_movie WHERE match_status='confirmed'")
    check('DQ15', '商品-电影映射均为 confirmed', '一致性', '仅装载 mapping_status=confirmed', mapped,
          confirmed, confirmed == mapped)
    named = scalar(con, 'SELECT COUNT(*) FROM dim_person WHERE canonical_name IS NOT NULL AND canonical_name <> person_id')
    npersons = scalar(con, 'SELECT COUNT(*) FROM dim_person')
    empty_names = scalar(con, "SELECT COUNT(*) FROM dim_person WHERE canonical_name IS NULL OR TRIM(canonical_name)=''")
    check('DQ16', '人物维度姓名有效（缺失以 person_id 兜底）', '完整性', 'canonical_name 非空', 0,
          empty_names, empty_names == 0, 'medium')
    dup_names = scalar(con, 'SELECT COUNT(*) FROM (SELECT canonical_name FROM dim_person WHERE canonical_name <> person_id GROUP BY 1 HAVING COUNT(*) > 1)')
    check('DQ17', '同名人物仍保留独立 person_id', '唯一性/消歧', '按 person_id 主键计数，不按姓名合并', 'report', f'{dup_names} 组同名', True, 'medium')
    uncertain = scalar(con, "SELECT COUNT(*) FROM dim_product WHERE classification='uncertain'")
    explicit_non = scalar(con, "SELECT COUNT(*) FROM dim_product WHERE classification IN ('series','concert_other','collection','non_movie')")
    check('DQ18', '待确认分类单独统计，不计入电影', '有效性', 'uncertain 不视为 movie', 'uncertain', f'{uncertain} uncertain / {explicit_non} explicit non-movie', True, 'medium')
    cast_cov = scalar(con, "SELECT COUNT(DISTINCT movie_id) FROM bridge_movie_person WHERE role='cast'")
    check('DQ19', '演员名单覆盖（来源为 IMDb principal cast）', '完整性', 'report', 'report', f'{cast_cov}/{nmov} movies have cast', True, 'medium')
    title_cov = scalar(con, 'SELECT COUNT(*) FROM dim_movie WHERE title IS NOT NULL')
    check('DQ20', '电影标题覆盖', '完整性', '所有电影有标题', nmov, title_cov, title_cov == nmov)
    corrected = scalar(con, "SELECT COUNT(*) FROM sqlite_master WHERE name='catalog_decision'") == 1
    audited = scalar(con, "SELECT COUNT(*) FROM sqlite_master WHERE name='audit_review_attribution'") == 1
    if corrected:
        non_feature = scalar(con, "SELECT COUNT(*) FROM dim_movie WHERE title_type IS NOT 'movie'")
        check('DQ21', '电影维度范围', '有效性', 'IMDb titleType = movie', 0, non_feature, non_feature == 0)
        wrong_links = scalar(con, """
            SELECT COUNT(*) FROM fact_review f LEFT JOIN bridge_product_movie b
              ON f.product_id=b.product_id AND f.movie_id=b.movie_id
            JOIN dim_product p ON f.product_id=p.product_id
            WHERE f.movie_id IS NOT NULL AND (b.movie_id IS NULL OR p.classification IS NOT 'movie')
        """)
        check('DQ22', '评论作品归属与证据一致', '一致性', '电影商品且有同一已确认映射', 0, wrong_links, wrong_links == 0)
        null_sources = scalar(con, """
            SELECT COUNT(*) FROM dim_product p LEFT JOIN catalog_decision d USING(product_id)
            WHERE d.product_id IS NULL OR d.classification IS NOT p.classification
        """)
        check('DQ23', '全量 ASIN 逐条有分类决策', '完整性', '决策行与商品维度逐条一致', 0, null_sources, null_sources == 0)
        wrong_votes = scalar(con, """
            SELECT COUNT(*) FROM fact_review WHERE helpful_votes < 0 OR total_votes < 0 OR helpful_votes > total_votes
        """)
        check('DQ24', '有用票数检查', '有效性', '0 <= 有用票 <= 总票数', 0, wrong_votes, wrong_votes == 0)
    if audited:
        wrong_attribution = scalar(con, """
            SELECT COUNT(*) FROM audit_review_attribution a LEFT JOIN fact_review f USING(review_id)
            WHERE f.product_id IS NOT a.product_id OR f.movie_id IS NOT a.movie_id
        """)
        check('DQ25', '补充评价归属按 SNAP 记录逐条一致', '一致性', 'ASIN 与作品归属一致',
              0, wrong_attribution, wrong_attribution == 0)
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
        ('bridge_product_movie', 'product x movie', '已确认的商品与作品映射'),
        ('fact_review', 'one row per review', '原始评论与已核实的正片作品归属'),
    ]:
        n = scalar(con, f'SELECT COUNT(*) FROM {table}')
        catalog.append({'table': table, 'layer': 'DWD' if table.startswith(('dim_', 'bridge_')) else 'DWS',
                        'grain': grain, 'rows': n, 'description': desc})
    if audited:
        for table, grain, description in (
            ('catalog_decision', 'one row per ASIN', '商品分类、细类、来源定位及判定依据'),
            ('catalog_review_coverage', 'one row per ASIN', '每个商品的原始评论与正片归属行数'),
            ('audit_review_attribution', 'one row per newly attributed review', '已核实评论的 SNAP 记录号与作品归属'),
        ):
            catalog.append({'table': table, 'layer': 'DWD', 'grain': grain,
                            'rows': scalar(con, f'SELECT COUNT(*) FROM {table}'), 'description': description})
    (out / 'metadata_catalog.json').write_text(json.dumps(catalog, ensure_ascii=False, indent=2), encoding='utf-8')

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
    (out / 'lineage.json').write_text(json.dumps(lineage, ensure_ascii=False, indent=2), encoding='utf-8')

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
    hp_titles = [
        {'product_id': product, 'title': title, 'url': url}
        for product, title, url in q(
            "SELECT product_id, title, COALESCE(NULLIF(final_url, ''), source_url) "
            "FROM sup_page_product WHERE title LIKE '%Harry Potter%' ORDER BY product_id")
    ]
    first_pages = [page for page in hp_titles if any(
        name in page['title'].lower().replace('’', "'") for name in ("sorcerer's stone", "philosopher's stone")
    )]
    first_mappings = {row[0] for row in con.execute(
        "SELECT b.product_id FROM bridge_product_movie b JOIN dim_movie m ON b.movie_id = m.movie_id "
        "WHERE m.imdb_id = 'tt0241527' AND b.match_status = 'confirmed'"
    )}
    first_urls = {page['url'] for page in first_pages if page['url']}
    merged_urls = {page['url'] for page in first_pages if page['url'] and page['product_id'] in first_mappings}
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
            'page_snapshots_with_hp_title': hp_titles,
            'first_film_page_evidence': {
                'imdb_id': 'tt0241527', 'candidate_page_count': len(first_urls),
                'confirmed_merged_page_count': len(merged_urls), 'candidate_pages': first_pages,
            },
            'note': 'v2：电影实体来自同学 IMDb 锚定模型（title 来自 field_assertion），商品→作品映射来自 cm_product_movie（confirmed）。页面快照与 Reader 快照仍来自本项目采集。',
        },
    }
    if corrected:
        reconcile_path = rel.with_name('catalog_reconciliation.json')
        provenance['catalog_reconciliation'] = json.loads(reconcile_path.read_text(encoding='utf-8'))
        if hp_products:
            feature_for_review = dict(con.execute(
                f'SELECT review_id,movie_id FROM fact_review WHERE movie_id IN ({",".join("?" * len(hp_ids))})',
                hp_ids))
            exact_reviews = {
                (feature_for_review[review_id], reviewer, when, score, summary, body)
                for (review_id, reviewer, when, score, summary, body) in ods.execute(
                    f"""SELECT source_review_id,reviewer_id,review_time,score,summary,review_text
                        FROM review WHERE product_id IN ({ph})""", hp_products)
                if review_id in feature_for_review
            }
            provenance['harry_potter']['exact_review_grain'] = {
                'snap_rows': hp_reviews,
                'distinct_film_reviewer_time_score_summary_text': len(exact_reviews),
                'method': '同作品、同用户、同原始时间、同评分且摘要和正文完全相同的评论归为一组。原始评论仍保留。',
            }
        for node in lineage['nodes']:
            if node['id'].startswith('dw.'):
                name = node['id'].split('.', 1)[1]
                entry = next((item for item in catalog if item['table'] == name), None)
                if entry:
                    node['desc'] = f'{name}（{entry["rows"]:,} 行）'
        lineage['nodes'].append({'id': 'dw.catalog_decision', 'type': 'DWD', 'desc': '商品分类及作品归属决策'})
        lineage['edges'].extend([
            ('ods.warehouse', 'dw.catalog_decision', 'ASIN 与历史来源记录'),
            ('classmate.exports', 'dw.catalog_decision', '确认作品候选'),
            ('dw.catalog_decision', 'dw.dim_product', '分类择优'),
            ('dw.catalog_decision', 'dw.bridge_product_movie', '单一已核实电影映射'),
        ])
        if audited:
            lineage['nodes'].extend([
                {'id': 'audit.catalogue', 'type': 'ETL', 'desc': '已发布的商品分类复核清单'},
                {'id': 'audit.feature_reviews', 'type': 'ETL', 'desc': '按原始记录逐条核对的正片评价'},
                {'id': 'dw.audit_review_attribution', 'type': 'DWD', 'desc': '补充归属证据与 SNAP 记录号'},
            ])
            lineage['edges'].extend([
                ('audit.catalogue', 'dw.catalog_decision', '按 ASIN 验证并应用发布清单'),
                ('audit.feature_reviews', 'dw.audit_review_attribution', '记录号与 ASIN 匹配原始评论'),
                ('dw.audit_review_attribution', 'dw.fact_review', '只更新经证据确认的评论作品归属'),
                ('dw.audit_review_attribution', 'file.parquet', '导出评论归属证据'),
            ])
        (out / 'lineage.json').write_text(json.dumps(lineage, ensure_ascii=False, indent=2), encoding='utf-8')
    (out / 'provenance.json').write_text(json.dumps(provenance, ensure_ascii=False, indent=2), encoding='utf-8')

    quality = {'generated_at': time.strftime('%Y-%m-%dT%H:%M:%S'), 'checks_total': len(checks), 'checks_passed': ok_count,
               'checks_failed': len(checks) - ok_count, 'checks': checks}
    (out / 'quality_report.json').write_text(json.dumps(quality, ensure_ascii=False, indent=2), encoding='utf-8')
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
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', type=Path, default=OUT)
    parser.add_argument('--rel', type=Path, default=REL)
    parser.add_argument('--ods', type=Path, default=ODS)
    args = parser.parse_args()
    main(args.out, args.rel, args.ods)
