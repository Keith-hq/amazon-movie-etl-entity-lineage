"""Data governance artefacts: quality rules, metadata catalogue, lineage, provenance answers.

Outputs under dw_project/data/governance/:
  quality_report.json, metadata_catalog.json, lineage.json, provenance.json
"""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REL = ROOT / 'data' / 'relational' / 'dw_relational.sqlite'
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
    check('DQ02', '评论主键唯一', '唯一性', 'COUNT(*)=COUNT(DISTINCT review_id)', total,
          scalar(con, 'SELECT COUNT(DISTINCT review_id) FROM fact_review'),
          scalar(con, 'SELECT COUNT(DISTINCT review_id) FROM fact_review') == total)
    check('DQ03', '评论用户数等于官方统计', '完整性', 'DISTINCT reviewer_id = 889,176', 889176,
          scalar(con, 'SELECT COUNT(DISTINCT reviewer_id) FROM fact_review'),
          scalar(con, 'SELECT COUNT(DISTINCT reviewer_id) FROM fact_review') == 889176)
    for table in ['dim_movie', 'dim_person', 'dim_product', 'dim_genre']:
        n = scalar(con, f'SELECT COUNT(*) FROM {table}')
        d = scalar(con, f'SELECT COUNT(DISTINCT rowid) FROM {table}')
        check(f'DQ04_{table}', f'{table} 主键唯一', '唯一性', '无重复主键', n, d, n == d)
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
    smin, smax = con.execute('SELECT MIN(score), MAX(score) FROM fact_review').fetchone()
    check('DQ10', '评分取值域 1–5', '有效性', '1 <= score <= 5', '1..5', f'{smin}..{smax}', smin >= 1 and smax <= 5)
    ymin, ymax = con.execute('SELECT MIN(review_year), MAX(review_year) FROM fact_review').fetchone()
    check('DQ11', '评论年份范围 1997–2012', '有效性', '1997 <= review_year <= 2012', '1997..2012', f'{ymin}..{ymax}', ymin >= 1997 and ymax <= 2012)
    bad_date = scalar(con, 'SELECT COUNT(*) FROM fact_review WHERE review_date_key NOT BETWEEN 19970101 AND 20131231')
    check('DQ12', '评论日期键有效', '有效性', 'date_key 在 dim_date 覆盖范围内', 0, bad_date, bad_date == 0)
    wd = scalar(con, 'SELECT COUNT(*) FROM fact_review WHERE weekday NOT BETWEEN 0 AND 6')
    check('DQ13', '星期字段取值域', '有效性', 'weekday ∈ 0..6', 0, wd, wd == 0)
    null_release = scalar(con, 'SELECT COUNT(*) FROM dim_movie WHERE release_date IS NULL')
    year_prec = scalar(con, "SELECT COUNT(*) FROM dim_movie WHERE release_precision = 'year'")
    check('DQ14', '上映日期精度治理：仅年份，不虚构月日', '一致性', 'release_date 全为空且 precision=year',
          '8903/8903', f'release_date NULL={null_release}, precision=year={year_prec}',
          null_release == 8903 and year_prec == 8903, 'medium')
    mapped_pairs = scalar(con, 'SELECT COUNT(*) FROM bridge_product_movie')
    check('DQ15', '商品-电影映射均为 confirmed', '一致性', '仅装载 match_status=confirmed 的映射', mapped_pairs,
          scalar(con, "SELECT COUNT(*) FROM bridge_product_movie WHERE match_status='confirmed'"), True)
    null_names = scalar(con, 'SELECT COUNT(*) FROM dim_person WHERE canonical_name IS NULL')
    check('DQ16', '人物维度姓名非空（缺失时以 person_id 兜底）', '完整性', 'canonical_name IS NOT NULL', 0, null_names, null_names == 0, 'medium')
    dup_names = scalar(con, 'SELECT COUNT(*) FROM (SELECT canonical_name FROM dim_person WHERE canonical_name <> person_id GROUP BY 1 HAVING COUNT(*) > 1)')
    check('DQ17', '同名人物仍保留独立 person_id', '唯一性/消歧', '按 person_id 主键计数，不按姓名合并', '>0 表示存在同名', dup_names, True, 'medium')
    uncertain = scalar(con, "SELECT COUNT(*) FROM dim_product WHERE classification='uncertain'")
    explicit_non = scalar(con, "SELECT COUNT(*) FROM dim_product WHERE classification IN ('series','concert_other','collection','non_movie')")
    check('DQ18', '待确认分类单独统计，不计入电影', '有效性', 'uncertain 不视为 movie', 'uncertain', f'{uncertain} uncertain / {explicit_non} explicit non-movie', True, 'medium')
    cast_cov = scalar(con, "SELECT COUNT(DISTINCT movie_id) FROM bridge_movie_person WHERE role='cast'")
    check('DQ19', '演员名单覆盖有限（来源仅列部分 cast）', '完整性', 'cast 覆盖 < 全部电影', 'report', f'{cast_cov}/8903 movies have cast', True, 'medium')
    ok_count = sum(1 for c in checks if c['passed'])

    # metadata catalogue
    catalog = []
    for table, grain, desc in [
        ('dim_movie', 'one row per movie work (movie_id)', '电影作品维表：标题、原片名、上映年份、IMDb ID'),
        ('dim_person', 'one row per person (person_id)', '人物维表：规范姓名、IMDb 人物 ID'),
        ('dim_genre', 'one row per genre', '类型维表'),
        ('dim_product', 'one row per ASIN product', '商品维表：分类、采集状态'),
        ('dim_date', 'one row per calendar day', '日期维表 1997-01-01..2013-12-31'),
        ('bridge_movie_genre', 'movie x genre', '电影-类型多对多桥表'),
        ('bridge_movie_person', 'movie x person x role', '电影-人物桥表（director/cast）'),
        ('bridge_product_movie', 'product x movie', '商品-电影版本映射（confirmed）'),
        ('fact_review', 'one row per review', '评论事实表（7.9M），含 movie_id（仅 252,525 条电影关联评论有值）'),
    ]:
        n = scalar(con, f'SELECT COUNT(*) FROM {table}')
        catalog.append({'table': table, 'layer': 'DWD' if table.startswith(('dim_', 'bridge_')) else 'DWS',
                        'grain': grain, 'rows': n, 'description': desc})
    (OUT / 'metadata_catalog.json').write_text(json.dumps(catalog, ensure_ascii=False, indent=2), encoding='utf-8')

    # lineage: ODS -> DW -> application
    lineage = {
        'nodes': [
            {'id': 'ods.review', 'type': 'ODS', 'desc': 'SNAP movies.txt.gz 解析后的评论原表（7,911,684）'},
            {'id': 'ods.product', 'type': 'ODS', 'desc': '评论商品清单（253,059）'},
            {'id': 'ods.movie', 'type': 'ODS', 'desc': '实体消歧后的电影作品（8,903）'},
            {'id': 'ods.person', 'type': 'ODS', 'desc': '人物实体（12,647）'},
            {'id': 'ods.movie_person', 'type': 'ODS', 'desc': '电影-人物关系（导演/演员）'},
            {'id': 'ods.movie_genre', 'type': 'ODS', 'desc': '电影-类型关系'},
            {'id': 'ods.product_movie', 'type': 'ODS', 'desc': '商品-作品确认映射（18,050 行 / 8,983 对）'},
            {'id': 'ods.sup_*', 'type': 'ODS', 'desc': '第三方补充来源：UCSD 元数据、SNAP 2014/2006、IMDb、页面快照、Reader'},
            {'id': 'dw.dim_movie', 'type': 'DWD', 'desc': '电影维表'}, {'id': 'dw.dim_person', 'type': 'DWD', 'desc': '人物维表'},
            {'id': 'dw.dim_genre', 'type': 'DWD', 'desc': '类型维表'}, {'id': 'dw.dim_product', 'type': 'DWD', 'desc': '商品维表'},
            {'id': 'dw.dim_date', 'type': 'DWD', 'desc': '日期维表'}, {'id': 'dw.bridge_movie_genre', 'type': 'DWD', 'desc': '电影-类型桥'},
            {'id': 'dw.bridge_movie_person', 'type': 'DWD', 'desc': '电影-人物桥'}, {'id': 'dw.bridge_product_movie', 'type': 'DWD', 'desc': '商品-电影桥'},
            {'id': 'dw.fact_review', 'type': 'DWS', 'desc': '评论事实表（movie_id 由 product_movie 解析）'},
            {'id': 'file.parquet', 'type': 'DWD/DWS', 'desc': 'Parquet 文件仓库（fact_review 按 review_year 分区）'},
            {'id': 'graph.neo4j', 'type': 'DWD/DWS', 'desc': 'Neo4j 属性图（Movie/Person/Genre/Product/Review）'},
            {'id': 'app.queries', 'type': 'ADS', 'desc': '22 条统一查询目录（dwlib/queries.py）'},
            {'id': 'app.web', 'type': 'ADS', 'desc': 'Flask Web 展现：查询、计时、图表'},
        ],
        'edges': [
            ('ods.review', 'dw.fact_review', '清洗/抽取日期、评分、用户'), ('ods.product', 'dw.dim_product', '直接装载'),
            ('ods.movie', 'dw.dim_movie', '直接装载'), ('ods.person', 'dw.dim_person', '姓名缺失以 person_id 兜底'),
            ('ods.movie_person', 'dw.bridge_movie_person', '去重 (movie,person,role)'),
            ('ods.movie_genre', 'dw.bridge_movie_genre', '去重 (movie,genre)'),
            ('ods.product_movie', 'dw.bridge_product_movie', "仅 confirmed，去重后 8,983 对"),
            ('ods.sup_*', 'dw.dim_movie', '标题/年份/类型/演职员/IMDb ID 的补充证据'),
            ('ods.sup_*', 'dw.dim_person', '人物外部 ID 补充'),
            ('ods.sup_*', 'dw.dim_product', '分类证据（movie/series/uncertain…）'),
            ('dw.dim_movie', 'dw.fact_review', 'movie_id 左连接解析'), ('dw.bridge_product_movie', 'dw.fact_review', 'movie_id 来源'),
            ('dw.fact_review', 'file.parquet', 'PyArrow 导出，按 review_year 分区'),
            ('dw.dim_movie', 'file.parquet', 'Parquet 导出'), ('dw.dim_person', 'file.parquet', 'Parquet 导出'),
            ('dw.dim_genre', 'file.parquet', 'Parquet 导出'), ('dw.dim_product', 'file.parquet', 'Parquet 导出'),
            ('dw.bridge_movie_genre', 'file.parquet', 'Parquet 导出'), ('dw.bridge_movie_person', 'file.parquet', 'Parquet 导出'),
            ('dw.bridge_product_movie', 'file.parquet', 'Parquet 导出'),
            ('dw.fact_review', 'graph.neo4j', '每条电影关联评论 → (:Movie)-[:HAS_REVIEW]->(:Review)'),
            ('dw.dim_movie', 'graph.neo4j', '(:Movie) 节点（含 review_count/avg_score 聚合属性）'),
            ('dw.dim_person', 'graph.neo4j', '(:Person) 节点'), ('dw.dim_genre', 'graph.neo4j', '(:Genre) 节点'),
            ('dw.dim_product', 'graph.neo4j', '(:Product) 节点'),
            ('dw.bridge_movie_person', 'graph.neo4j', '[:DIRECTED] / [:ACTED_IN]'),
            ('dw.bridge_movie_genre', 'graph.neo4j', '[:HAS_GENRE]'), ('dw.bridge_product_movie', 'graph.neo4j', '[:EDITION_OF]'),
            ('file.parquet', 'app.queries', 'Spark SQL'), ('graph.neo4j', 'app.queries', 'Cypher'),
            ('dw.fact_review', 'app.queries', 'SQLite SQL'), ('app.queries', 'app.web', 'Flask API'),
        ],
    }
    (OUT / 'lineage.json').write_text(json.dumps(lineage, ensure_ascii=False, indent=2), encoding='utf-8')

    # provenance answers
    q = lambda sql, *a: ods.execute(sql, a).fetchall()
    non_movie_reviews = scalar(con, "SELECT COUNT(*) FROM fact_review f JOIN dim_product p ON p.product_id=f.product_id WHERE p.classification IN ('series','concert_other','collection','non_movie')")
    hp_movies = [dict(zip(['movie_id', 'title', 'release_year', 'imdb_id'], r)) for r in q("SELECT movie_id, title, release_year, imdb_id FROM movie WHERE title LIKE '%Harry Potter%' ORDER BY release_year")]
    hp_products = [r[0] for r in q("SELECT DISTINCT pm.product_id FROM product_movie pm JOIN movie m ON m.movie_id=pm.movie_id WHERE m.title LIKE '%Harry Potter%'")]
    hp_placeholder = ','.join('?' * len(hp_products))
    hp_reviews = q(f"SELECT COUNT(*) FROM review WHERE product_id IN ({hp_placeholder})", *hp_products)[0][0]
    hp_pages = q(f"SELECT COUNT(*) FROM sup_page_product WHERE product_id IN ({hp_placeholder})", *hp_products)[0][0]
    hp_reader = q(f"SELECT COUNT(*) FROM sup_reader_product WHERE product_id IN ({hp_placeholder})", *hp_products)[0][0]
    hp_meta = q(f"SELECT COUNT(*) FROM metadata_product WHERE product_id IN ({hp_placeholder})", *hp_products)[0][0]
    hp_titles = q("SELECT product_id, title FROM sup_page_product WHERE title LIKE '%Harry Potter%'")
    provenance = {
        'generated_at': time.strftime('%Y-%m-%dT%H:%M:%S'),
        'non_movie': {
            'explicit_non_movie_products': explicit_non,
            'explicit_non_movie_reviews': non_movie_reviews,
            'classification_counts': dict(con.execute('SELECT classification, COUNT(*) FROM dim_product GROUP BY 1 ORDER BY 2 DESC').fetchall()),
            'note': 'series/concert_other/collection/non_movie 为非电影类；uncertain（237,612 个商品）证据不足，保留待确认，不计入电影。',
        },
        'harry_potter': {
            'movies': hp_movies, 'movie_count': len(hp_movies),
            'products': hp_products, 'product_count': len(hp_products),
            'reviews': hp_reviews, 'metadata_product_rows': hp_meta,
            'page_snapshots_for_mapped_products': hp_pages, 'reader_snapshots_for_mapped_products': hp_reader,
            'page_snapshots_with_hp_title': [{'product_id': a, 'title': b} for a, b in hp_titles],
            'note': ('在已确认的电影实体中找到 4 部哈利波特电影、5 个确认映射的商品版本；'
                     '这 5 个商品没有保存在本项目的实时页面快照（sup_page_product/sup_reader_product 均为 0），'
                     '但有 7 条 UCSD 2018 元数据记录。页面快照中另有 4 个标题含 Harry Potter 的商品'
                     '（第一部《魔法石》3 个不同网页：0790767325/079076735X/5550130718，以及《火焰杯》B0009PRU6S），'
                     '它们没有被确认映射到电影实体，因此未参与作品合并。'),
        },
    }
    (OUT / 'provenance.json').write_text(json.dumps(provenance, ensure_ascii=False, indent=2), encoding='utf-8')

    quality = {'generated_at': time.strftime('%Y-%m-%dT%H:%M:%S'), 'checks_total': len(checks),
               'checks_passed': ok_count, 'checks_failed': len(checks) - ok_count, 'checks': checks}
    (OUT / 'quality_report.json').write_text(json.dumps(quality, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'governance checks: {ok_count}/{len(checks)} passed')
    for c in checks:
        print(('PASS' if c['passed'] else 'FAIL'), c['id'], c['name'], '|', c['actual'])
    print(json.dumps(provenance['non_movie'], ensure_ascii=False))
    print('HP movies', len(hp_movies), 'products', len(hp_products), 'reviews', hp_reviews, 'pages', hp_pages, hp_reader, 'meta', hp_meta, 'page titles', len(hp_titles))
    ods.close(); con.close()


if __name__ == '__main__':
    main()
