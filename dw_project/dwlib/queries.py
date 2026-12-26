"""Unified query catalogue for the three storage models.

Every query is defined once (id, title, category, parameters) and implemented in
three dialects:

* sqlite : named placeholders ``:name`` executed on the relational star schema
* spark  : ``{name}`` placeholders rendered into Spark SQL literals on Parquet tables
* cypher : ``$name`` parameters executed on the Neo4j property graph

All review-time statistics are restricted to reviews whose product is mapped to
a confirmed movie (``movie_id IS NOT NULL`` / ``:Review`` nodes only).
"""
from __future__ import annotations

QUERIES = [
    {
        'id': 'Q01', 'title': '某年上映电影数量', 'category': '时间',
        'description': '统计 release_year 等于给定年份的电影作品数（上映年份精度为年）。',
        'params': [{'name': 'year', 'label': '年份', 'type': 'int', 'default': 2008}],
        'sqlite': 'SELECT COUNT(*) AS movies FROM dim_movie WHERE release_year = :year',
        'spark': 'SELECT COUNT(*) AS movies FROM dim_movie WHERE release_year = {year}',
        'cypher': 'MATCH (m:Movie) WHERE m.release_year = $year RETURN count(m) AS movies',
    },
    {
        'id': 'Q02', 'title': '按片名关键字查电影及版本数', 'category': '名称',
        'description': '片名包含关键字的电影作品，以及各自在评论库存中确认映射的商品版本数。',
        'params': [{'name': 'keyword', 'label': '片名关键字', 'type': 'str', 'default': 'Harry Potter'}],
        'sqlite': ("SELECT m.movie_id AS movie_id, m.title AS title, m.release_year AS release_year, COUNT(DISTINCT b.product_id) AS versions "
                   "FROM dim_movie m LEFT JOIN bridge_product_movie b ON b.movie_id = m.movie_id "
                   "WHERE m.title LIKE :pattern GROUP BY m.movie_id, m.title, m.release_year "
                   "ORDER BY m.release_year, m.title, m.movie_id"),
        'spark': ("SELECT m.movie_id AS movie_id, m.title AS title, m.release_year AS release_year, COUNT(DISTINCT b.product_id) AS versions "
                  "FROM dim_movie m LEFT JOIN bridge_product_movie b ON b.movie_id = m.movie_id "
                  "WHERE m.title LIKE {pattern} GROUP BY m.movie_id, m.title, m.release_year "
                  "ORDER BY m.release_year, m.title, m.movie_id"),
        'cypher': ("MATCH (m:Movie) WHERE m.title CONTAINS $keyword "
                   "OPTIONAL MATCH (p:Product)-[:EDITION_OF]->(m) "
                   "RETURN m.movie_id AS movie_id, m.title AS title, m.release_year AS release_year, count(DISTINCT p) AS versions "
                   "ORDER BY m.release_year, m.title, m.movie_id"),
        'derived': {'pattern': "'%' + {keyword} + '%'"},
    },
    {
        'id': 'Q03', 'title': '某导演执导电影数量', 'category': '导演',
        'description': '按规范姓名精确匹配导演，统计其执导的不同电影作品数。',
        'params': [{'name': 'name', 'label': '导演姓名', 'type': 'str', 'default': 'Sam Newfield'}],
        'sqlite': ("SELECT COUNT(DISTINCT bp.movie_id) AS movies FROM bridge_movie_person bp "
                   "JOIN dim_person p ON p.person_id = bp.person_id "
                   "WHERE bp.role = 'director' AND p.canonical_name = :name"),
        'spark': ("SELECT COUNT(DISTINCT bp.movie_id) AS movies FROM bridge_movie_person bp "
                  "JOIN dim_person p ON p.person_id = bp.person_id "
                  "WHERE bp.role = 'director' AND p.canonical_name = {name}"),
        'cypher': "MATCH (p:Person {name: $name})-[:DIRECTED]->(m:Movie) RETURN count(DISTINCT m) AS movies",
    },
    {
        'id': 'Q04', 'title': '某演员参演电影数量', 'category': '演员',
        'description': '数据源只提供有限的演员名单（cast），此处统计其参演的不同电影作品数，不区分主演。',
        'params': [{'name': 'name', 'label': '演员姓名', 'type': 'str', 'default': 'Amitabh Bachchan'}],
        'sqlite': ("SELECT COUNT(DISTINCT bp.movie_id) AS movies FROM bridge_movie_person bp "
                   "JOIN dim_person p ON p.person_id = bp.person_id "
                   "WHERE bp.role = 'cast' AND p.canonical_name = :name"),
        'spark': ("SELECT COUNT(DISTINCT bp.movie_id) AS movies FROM bridge_movie_person bp "
                  "JOIN dim_person p ON p.person_id = bp.person_id "
                  "WHERE bp.role = 'cast' AND p.canonical_name = {name}"),
        'cypher': "MATCH (p:Person {name: $name})-[:ACTED_IN]->(m:Movie) RETURN count(DISTINCT m) AS movies",
    },
    {
        'id': 'Q05', 'title': '某类型电影数量', 'category': '类型',
        'description': '统计属于给定类型的电影作品数（类型为多值，经 bridge_movie_genre 关联）。',
        'params': [{'name': 'genre', 'label': '类型', 'type': 'str', 'default': 'Action'}],
        'sqlite': 'SELECT COUNT(*) AS movies FROM bridge_movie_genre WHERE genre = :genre',
        'spark': 'SELECT COUNT(*) AS movies FROM bridge_movie_genre WHERE genre = {genre}',
        'cypher': "MATCH (:Genre {name: $genre})<-[:HAS_GENRE]-(m:Movie) RETURN count(m) AS movies",
    },
    {
        'id': 'Q06', 'title': '执导电影最多的导演 Top 10', 'category': '导演',
        'description': '按执导的不同电影作品数降序排列。',
        'params': [],
        'sqlite': ("SELECT p.person_id AS person_id, p.canonical_name AS name, COUNT(DISTINCT bp.movie_id) AS movies "
                   "FROM bridge_movie_person bp JOIN dim_person p ON p.person_id = bp.person_id "
                   "WHERE bp.role = 'director' GROUP BY p.person_id, p.canonical_name "
                   "ORDER BY movies DESC, name ASC, person_id ASC LIMIT 10"),
        'spark': ("SELECT p.person_id AS person_id, p.canonical_name AS name, COUNT(DISTINCT bp.movie_id) AS movies "
                  "FROM bridge_movie_person bp JOIN dim_person p ON p.person_id = bp.person_id "
                  "WHERE bp.role = 'director' GROUP BY p.person_id, p.canonical_name "
                  "ORDER BY movies DESC, name ASC, person_id ASC LIMIT 10"),
        'cypher': ("MATCH (p:Person)-[:DIRECTED]->(m:Movie) "
                   "RETURN p.person_id AS person_id, p.name AS name, count(DISTINCT m) AS movies ORDER BY movies DESC, name ASC, person_id ASC LIMIT 10"),
    },
    {
        'id': 'Q07', 'title': '参演电影最多的演员 Top 10', 'category': '演员',
        'description': '按参演的不同电影作品数降序排列。',
        'params': [],
        'sqlite': ("SELECT p.person_id AS person_id, p.canonical_name AS name, COUNT(DISTINCT bp.movie_id) AS movies "
                   "FROM bridge_movie_person bp JOIN dim_person p ON p.person_id = bp.person_id "
                   "WHERE bp.role = 'cast' GROUP BY p.person_id, p.canonical_name "
                   "ORDER BY movies DESC, name ASC, person_id ASC LIMIT 10"),
        'spark': ("SELECT p.person_id AS person_id, p.canonical_name AS name, COUNT(DISTINCT bp.movie_id) AS movies "
                  "FROM bridge_movie_person bp JOIN dim_person p ON p.person_id = bp.person_id "
                  "WHERE bp.role = 'cast' GROUP BY p.person_id, p.canonical_name "
                  "ORDER BY movies DESC, name ASC, person_id ASC LIMIT 10"),
        'cypher': ("MATCH (p:Person)-[:ACTED_IN]->(m:Movie) "
                   "RETURN p.person_id AS person_id, p.name AS name, count(DISTINCT m) AS movies ORDER BY movies DESC, name ASC, person_id ASC LIMIT 10"),
    },
    {
        'id': 'Q08', 'title': '经常合作的导演-演员组合 Top 10', 'category': '合作关系',
        'description': '同一部电影中导演与演员的合作次数。',
        'params': [],
        'sqlite': ("SELECT pd.person_id AS director_id, pa.person_id AS actor_id, pd.canonical_name AS director, pa.canonical_name AS actor, COUNT(DISTINCT d.movie_id) AS movies "
                   "FROM bridge_movie_person d JOIN bridge_movie_person a ON a.movie_id = d.movie_id AND a.role = 'cast' "
                   "JOIN dim_person pd ON pd.person_id = d.person_id JOIN dim_person pa ON pa.person_id = a.person_id "
                   "WHERE d.role = 'director' AND d.person_id <> a.person_id "
                   "GROUP BY pd.person_id, pa.person_id, pd.canonical_name, pa.canonical_name "
                   "ORDER BY movies DESC, director ASC, actor ASC, director_id ASC, actor_id ASC LIMIT 10"),
        'spark': ("SELECT pd.person_id AS director_id, pa.person_id AS actor_id, pd.canonical_name AS director, pa.canonical_name AS actor, COUNT(DISTINCT d.movie_id) AS movies "
                  "FROM bridge_movie_person d JOIN bridge_movie_person a ON a.movie_id = d.movie_id AND a.role = 'cast' "
                  "JOIN dim_person pd ON pd.person_id = d.person_id JOIN dim_person pa ON pa.person_id = a.person_id "
                  "WHERE d.role = 'director' AND d.person_id <> a.person_id "
                  "GROUP BY pd.person_id, pa.person_id, pd.canonical_name, pa.canonical_name "
                  "ORDER BY movies DESC, director ASC, actor ASC, director_id ASC, actor_id ASC LIMIT 10"),
        'cypher': ("MATCH (d:Person)-[:DIRECTED]->(m:Movie)<-[:ACTED_IN]-(a:Person) WHERE d <> a "
                   "WITH d, a, count(DISTINCT m) AS movies "
                   "RETURN d.person_id AS director_id, a.person_id AS actor_id, d.name AS director, a.name AS actor, movies "
                   "ORDER BY movies DESC, director ASC, actor ASC, director_id ASC, actor_id ASC LIMIT 10"),
    },
    {
        'id': 'Q09', 'title': '经常合作的演员组合 Top 10', 'category': '合作关系',
        'description': '同一部电影中同时参演的两位不同演员的合作次数（演员名单覆盖有限，结果条数受数据源限制）。',
        'params': [],
        'sqlite': ("SELECT x.person_id AS actor_a_id, y.person_id AS actor_b_id, pa.canonical_name AS actor_a, pb.canonical_name AS actor_b, COUNT(DISTINCT x.movie_id) AS movies "
                   "FROM bridge_movie_person x JOIN bridge_movie_person y ON y.movie_id = x.movie_id AND y.role = 'cast' "
                   "AND x.person_id < y.person_id JOIN dim_person pa ON pa.person_id = x.person_id "
                   "JOIN dim_person pb ON pb.person_id = y.person_id WHERE x.role = 'cast' "
                   "GROUP BY x.person_id, y.person_id, pa.canonical_name, pb.canonical_name "
                   "ORDER BY movies DESC, actor_a ASC, actor_b ASC, actor_a_id ASC, actor_b_id ASC LIMIT 10"),
        'spark': ("SELECT x.person_id AS actor_a_id, y.person_id AS actor_b_id, pa.canonical_name AS actor_a, pb.canonical_name AS actor_b, COUNT(DISTINCT x.movie_id) AS movies "
                  "FROM bridge_movie_person x JOIN bridge_movie_person y ON y.movie_id = x.movie_id AND y.role = 'cast' "
                  "AND x.person_id < y.person_id JOIN dim_person pa ON pa.person_id = x.person_id "
                  "JOIN dim_person pb ON pb.person_id = y.person_id WHERE x.role = 'cast' "
                  "GROUP BY x.person_id, y.person_id, pa.canonical_name, pb.canonical_name "
                  "ORDER BY movies DESC, actor_a ASC, actor_b ASC, actor_a_id ASC, actor_b_id ASC LIMIT 10"),
        'cypher': ("MATCH (a:Person)-[:ACTED_IN]->(m:Movie)<-[:ACTED_IN]-(b:Person) WHERE a.person_id < b.person_id "
                   "WITH a, b, count(DISTINCT m) AS movies "
                   "RETURN a.person_id AS actor_a_id, b.person_id AS actor_b_id, a.name AS actor_a, b.name AS actor_b, movies "
                   "ORDER BY movies DESC, actor_a ASC, actor_b ASC, actor_a_id ASC, actor_b_id ASC LIMIT 10"),
    },
    {
        'id': 'Q10', 'title': '评分 3 分以上且评论数达标的电影 Top 10', 'category': '用户评价',
        'description': '按电影评论的平均分降序；仅统计评论数不少于 min_reviews 的电影。',
        'params': [{'name': 'min_avg', 'label': '最低平均分', 'type': 'float', 'default': 3},
                   {'name': 'min_reviews', 'label': '最少评论数', 'type': 'int', 'default': 5}],
        'sqlite': ("SELECT f.movie_id AS movie_id, m.title AS title, ROUND(AVG(f.score), 3) AS avg_score, COUNT(*) AS reviews "
                   "FROM fact_review f JOIN dim_movie m ON m.movie_id = f.movie_id WHERE f.movie_id IS NOT NULL "
                   "GROUP BY f.movie_id, m.title HAVING COUNT(*) >= :min_reviews AND AVG(f.score) >= :min_avg "
                   "ORDER BY avg_score DESC, reviews DESC, title ASC, movie_id ASC LIMIT 10"),
        'spark': ("SELECT f.movie_id AS movie_id, m.title AS title, ROUND(AVG(f.score), 3) AS avg_score, COUNT(*) AS reviews "
                  "FROM fact_review f JOIN dim_movie m ON m.movie_id = f.movie_id WHERE f.movie_id IS NOT NULL "
                  "GROUP BY f.movie_id, m.title HAVING COUNT(*) >= {min_reviews} AND AVG(f.score) >= {min_avg} "
                  "ORDER BY avg_score DESC, reviews DESC, title ASC, movie_id ASC LIMIT 10"),
        'cypher': ("MATCH (m:Movie)-[:HAS_REVIEW]->(r:Review) WITH m, avg(r.score) AS avg_score, count(r) AS reviews "
                   "WHERE reviews >= $min_reviews AND avg_score >= $min_avg "
                   "RETURN m.movie_id AS movie_id, m.title AS title, round(avg_score, 3) AS avg_score, reviews "
                   "ORDER BY avg_score DESC, reviews DESC, title ASC, movie_id ASC LIMIT 10"),
    },
    {
        'id': 'Q11', 'title': '评论最多的电影 Top 10', 'category': '用户评价',
        'description': '按电影关联评论数降序，并给出平均分。',
        'params': [],
        'sqlite': ("SELECT f.movie_id AS movie_id, m.title AS title, COUNT(*) AS reviews, ROUND(AVG(f.score), 3) AS avg_score "
                   "FROM fact_review f JOIN dim_movie m ON m.movie_id = f.movie_id WHERE f.movie_id IS NOT NULL "
                   "GROUP BY f.movie_id, m.title ORDER BY reviews DESC, title ASC, movie_id ASC LIMIT 10"),
        'spark': ("SELECT f.movie_id AS movie_id, m.title AS title, COUNT(*) AS reviews, ROUND(AVG(f.score), 3) AS avg_score "
                  "FROM fact_review f JOIN dim_movie m ON m.movie_id = f.movie_id WHERE f.movie_id IS NOT NULL "
                  "GROUP BY f.movie_id, m.title ORDER BY reviews DESC, title ASC, movie_id ASC LIMIT 10"),
        'cypher': ("MATCH (m:Movie)-[:HAS_REVIEW]->(r:Review) "
                   "RETURN m.movie_id AS movie_id, m.title AS title, count(r) AS reviews, round(avg(r.score), 3) AS avg_score "
                   "ORDER BY reviews DESC, title ASC, movie_id ASC LIMIT 10"),
    },
    {
        'id': 'Q12', 'title': '各年份电影评论数', 'category': '时间',
        'description': '按评论时间年份统计电影关联评论数（1997–2012）。',
        'params': [],
        'sqlite': ("SELECT review_year AS year, COUNT(*) AS reviews FROM fact_review WHERE movie_id IS NOT NULL "
                   "GROUP BY review_year ORDER BY year"),
        'spark': ("SELECT review_year AS year, COUNT(*) AS reviews FROM fact_review WHERE movie_id IS NOT NULL "
                  "GROUP BY review_year ORDER BY year"),
        'cypher': "MATCH (r:Review) RETURN r.review_year AS year, count(*) AS reviews ORDER BY year",
    },
    {
        'id': 'Q13', 'title': '某年各季度电影评论数', 'category': '时间',
        'description': '按评论时间的季度统计（上映日期只有年份精度，故季度/月度统计使用评论时间，见治理说明）。',
        'params': [{'name': 'year', 'label': '年份', 'type': 'int', 'default': 2008}],
        'sqlite': ("SELECT review_quarter AS quarter, COUNT(*) AS reviews FROM fact_review "
                   "WHERE movie_id IS NOT NULL AND review_year = :year GROUP BY review_quarter ORDER BY quarter"),
        'spark': ("SELECT review_quarter AS quarter, COUNT(*) AS reviews FROM fact_review "
                  "WHERE movie_id IS NOT NULL AND review_year = {year} GROUP BY review_quarter ORDER BY quarter"),
        'cypher': ("MATCH (r:Review) WHERE r.review_year = $year "
                   "RETURN r.review_quarter AS quarter, count(*) AS reviews ORDER BY quarter"),
    },
    {
        'id': 'Q14', 'title': '某年某月电影评论数', 'category': '时间',
        'description': '按评论时间的年份与月份统计。',
        'params': [{'name': 'year', 'label': '年份', 'type': 'int', 'default': 2008},
                   {'name': 'month', 'label': '月份', 'type': 'int', 'default': 6}],
        'sqlite': ("SELECT COUNT(*) AS reviews FROM fact_review WHERE movie_id IS NOT NULL "
                   "AND review_year = :year AND review_month = :month"),
        'spark': ("SELECT COUNT(*) AS reviews FROM fact_review WHERE movie_id IS NOT NULL "
                  "AND review_year = {year} AND review_month = {month}"),
        'cypher': ("MATCH (r:Review) WHERE r.review_year = $year AND r.review_month = $month RETURN count(r) AS reviews"),
    },
    {
        'id': 'Q15', 'title': '某星期几的电影评论数', 'category': '时间',
        'description': 'weekday 取值 0=周一 … 6=周日（如 1=周二）。',
        'params': [{'name': 'weekday', 'label': '星期（0周一…6周日）', 'type': 'int', 'default': 1}],
        'sqlite': "SELECT COUNT(*) AS reviews FROM fact_review WHERE movie_id IS NOT NULL AND weekday = :weekday",
        'spark': "SELECT COUNT(*) AS reviews FROM fact_review WHERE movie_id IS NOT NULL AND weekday = {weekday}",
        'cypher': "MATCH (r:Review) WHERE r.weekday = $weekday RETURN count(r) AS reviews",
    },
    {
        'id': 'Q16', 'title': '正面评价最多的电影 Top 10', 'category': '用户评价',
        'description': '正面评价定义为评分 >= min_score（默认 4 分）；按正面评价条数降序。',
        'params': [{'name': 'min_score', 'label': '正面评价最低分', 'type': 'int', 'default': 4}],
        'sqlite': ("SELECT f.movie_id AS movie_id, m.title AS title, COUNT(*) AS positive_reviews FROM fact_review f "
                   "JOIN dim_movie m ON m.movie_id = f.movie_id WHERE f.score >= :min_score "
                   "GROUP BY f.movie_id, m.title ORDER BY positive_reviews DESC, title ASC, movie_id ASC LIMIT 10"),
        'spark': ("SELECT f.movie_id AS movie_id, m.title AS title, COUNT(*) AS positive_reviews FROM fact_review f "
                  "JOIN dim_movie m ON m.movie_id = f.movie_id WHERE f.score >= {min_score} "
                  "GROUP BY f.movie_id, m.title ORDER BY positive_reviews DESC, title ASC, movie_id ASC LIMIT 10"),
        'cypher': ("MATCH (m:Movie)-[:HAS_REVIEW]->(r:Review) WHERE r.score >= $min_score "
                   "RETURN m.movie_id AS movie_id, m.title AS title, count(r) AS positive_reviews "
                   "ORDER BY positive_reviews DESC, title ASC, movie_id ASC LIMIT 10"),
    },
    {
        'id': 'Q17', 'title': '类型 + 年份区间组合统计', 'category': '组合查询',
        'description': '某类型在给定上映年份区间内的电影数、评论数与平均分。',
        'params': [{'name': 'genre', 'label': '类型', 'type': 'str', 'default': 'Drama'},
                   {'name': 'year_from', 'label': '起始年', 'type': 'int', 'default': 2000},
                   {'name': 'year_to', 'label': '结束年', 'type': 'int', 'default': 2010}],
        'sqlite': ("SELECT COUNT(DISTINCT m.movie_id) AS movies, COUNT(f.review_id) AS reviews, "
                   "ROUND(AVG(f.score), 3) AS avg_score FROM dim_movie m "
                   "JOIN bridge_movie_genre g ON g.movie_id = m.movie_id AND g.genre = :genre "
                   "LEFT JOIN fact_review f ON f.movie_id = m.movie_id "
                   "WHERE m.release_year BETWEEN :year_from AND :year_to"),
        'spark': ("SELECT COUNT(DISTINCT m.movie_id) AS movies, COUNT(f.review_id) AS reviews, "
                  "ROUND(AVG(f.score), 3) AS avg_score FROM dim_movie m "
                  "JOIN bridge_movie_genre g ON g.movie_id = m.movie_id AND g.genre = {genre} "
                  "LEFT JOIN fact_review f ON f.movie_id = m.movie_id "
                  "WHERE m.release_year BETWEEN {year_from} AND {year_to}"),
        'cypher': ("MATCH (m:Movie)-[:HAS_GENRE]->(:Genre {name: $genre}) "
                   "WHERE m.release_year >= $year_from AND m.release_year <= $year_to "
                   "OPTIONAL MATCH (m)-[:HAS_REVIEW]->(r:Review) "
                   "RETURN count(DISTINCT m) AS movies, count(r) AS reviews, round(avg(r.score), 3) AS avg_score"),
    },
    {
        'id': 'Q18', 'title': '各类型电影数量排行', 'category': '类型',
        'description': '按类型统计电影作品数（多值类型分别计数）。',
        'params': [],
        'sqlite': 'SELECT genre, COUNT(*) AS movies FROM bridge_movie_genre GROUP BY genre ORDER BY movies DESC, genre ASC',
        'spark': 'SELECT genre, COUNT(*) AS movies FROM bridge_movie_genre GROUP BY genre ORDER BY movies DESC, genre ASC',
        'cypher': ("MATCH (g:Genre)<-[:HAS_GENRE]-(m:Movie) "
                   "RETURN g.name AS genre, count(m) AS movies ORDER BY movies DESC, genre ASC"),
    },
    {
        'id': 'Q19', 'title': '商品分类分布（非电影数据识别）', 'category': '溯源',
        'description': '全部 253,059 个评论商品按分类统计；series/concert_other/collection/non_movie 为非电影类，uncertain 为证据不足待确认。',
        'params': [],
        'sqlite': 'SELECT classification, COUNT(*) AS products FROM dim_product GROUP BY classification ORDER BY products DESC',
        'spark': 'SELECT classification, COUNT(*) AS products FROM dim_product GROUP BY classification ORDER BY products DESC',
        'cypher': 'MATCH (p:Product) RETURN p.classification AS classification, count(p) AS products ORDER BY products DESC',
    },
    {
        'id': 'Q20', 'title': '哈利波特系列电影及版本数（溯源）', 'category': '溯源',
        'description': '在已确认的电影实体中查找哈利波特系列，并统计每个作品在评论库存中确认映射的商品版本数。',
        'params': [],
        'sqlite': ("SELECT m.movie_id AS movie_id, m.title AS title, m.release_year AS release_year, COUNT(DISTINCT b.product_id) AS versions "
                   "FROM dim_movie m LEFT JOIN bridge_product_movie b ON b.movie_id = m.movie_id "
                   "WHERE m.title LIKE '%Harry Potter%' GROUP BY m.movie_id, m.title, m.release_year "
                   "ORDER BY m.release_year, m.movie_id"),
        'spark': ("SELECT m.movie_id AS movie_id, m.title AS title, m.release_year AS release_year, COUNT(DISTINCT b.product_id) AS versions "
                  "FROM dim_movie m LEFT JOIN bridge_product_movie b ON b.movie_id = m.movie_id "
                  "WHERE m.title LIKE '%Harry Potter%' GROUP BY m.movie_id, m.title, m.release_year "
                  "ORDER BY m.release_year, m.movie_id"),
        'cypher': ("MATCH (m:Movie) WHERE m.title CONTAINS 'Harry Potter' "
                   "OPTIONAL MATCH (p:Product)-[:EDITION_OF]->(m) "
                   "RETURN m.movie_id AS movie_id, m.title AS title, m.release_year AS release_year, count(DISTINCT p) AS versions "
                   "ORDER BY m.release_year, m.movie_id"),
    },
    {
        'id': 'Q21', 'title': '电影评论评分分布', 'category': '用户评价',
        'description': '按 1–5 星统计电影关联评论条数。',
        'params': [],
        'sqlite': ("SELECT score, COUNT(*) AS reviews FROM fact_review WHERE movie_id IS NOT NULL "
                   "GROUP BY score ORDER BY score"),
        'spark': ("SELECT score, COUNT(*) AS reviews FROM fact_review WHERE movie_id IS NOT NULL "
                  "GROUP BY score ORDER BY score"),
        'cypher': 'MATCH (r:Review) RETURN r.score AS score, count(*) AS reviews ORDER BY score',
    },
    {
        'id': 'Q22', 'title': '各上映年份电影数量', 'category': '时间',
        'description': '按 release_year 统计电影作品数（全部年份）。',
        'params': [],
        'sqlite': 'SELECT release_year AS year, COUNT(*) AS movies FROM dim_movie GROUP BY release_year ORDER BY year',
        'spark': 'SELECT release_year AS year, COUNT(*) AS movies FROM dim_movie GROUP BY release_year ORDER BY year',
        'cypher': 'MATCH (m:Movie) RETURN m.release_year AS year, count(m) AS movies ORDER BY year',
    },
]

BY_ID = {q['id']: q for q in QUERIES}


def spark_literal(value):
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, (int, float)):
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"


def spark_sql(query: dict, params: dict) -> str:
    """Render {name} placeholders into Spark SQL literals. Derived placeholders (e.g. pattern) are quoted LIKE patterns."""
    derived = query.get('derived', {})
    sql = query['spark']
    for name, value in params.items():
        if name in derived:
            continue
        sql = sql.replace('{' + name + '}', spark_literal(value))
    # derived keys such as pattern = '%' + keyword + '%'
    if 'pattern' in derived:
        kw = str(params.get('keyword', '')).replace("'", "''")
        sql = sql.replace('{pattern}', "'%" + kw + "%'")
    return sql


def normalise_params(query: dict, provided: dict | None) -> dict:
    provided = provided or {}
    out = {}
    for p in query.get('params', []):
        raw = provided.get(p['name'], p.get('default'))
        if p['type'] == 'int':
            out[p['name']] = int(raw)
        elif p['type'] == 'float':
            out[p['name']] = float(raw)
        else:
            out[p['name']] = str(raw)
    if 'keyword' in out:
        out['pattern'] = '%' + out['keyword'] + '%'
    return out
