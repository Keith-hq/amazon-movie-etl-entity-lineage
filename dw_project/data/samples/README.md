# data/samples — 可随 Git 仓库分发的紧凑数据集（CSV，UTF-8，带表头）

由 `scripts/export_samples.py` 从关系型星型模型 `data/relational/dw_relational.sqlite` 导出，用于在 GitHub 上直接查看/复用数据；完整数据（2.16 GB SQLite、636 MB Parquet、Neo4j 存储）体积超出 GitHub 普通仓库限制，保留在本地并由脚本可重建。

| 文件 | 行数 | 大小 | 说明 |
|---|---:|---:|---|
| dim_movie.csv | 8,903 | 0.8 MB | 电影作品维表（movie_id, title, original_title, release_year, release_date(全空), release_precision, imdb_id, quality_status） |
| dim_person.csv | 12,647 | 0.7 MB | 人物维表（person_id, canonical_name, external_id） |
| dim_genre.csv | 22 | <0.1 MB | 类型维表 |
| dim_date.csv | 6,209 | 0.3 MB | 日期维表 1997-01-01..2013-12-31 |
| dim_product.csv | 253,059 | 8.6 MB | 商品维表（product_id, classification, crawl_status） |
| bridge_movie_genre.csv | 19,595 | 0.7 MB | 电影-类型桥表 |
| bridge_movie_person.csv | 18,804 | 1.2 MB | 电影-人物桥表（role = director / cast） |
| bridge_product_movie.csv | 8,983 | 0.5 MB | 商品-作品确认映射（confirmed） |
| fact_movie_review.csv | 252,525 | 35.9 MB | 电影关联评论事实（movie_id 非空，覆盖 8,903 部作品），字段同 fact_review |
| fact_review_sample_100k.csv | 99,828 | 11.6 MB | 全部 7,911,684 条评论事实的约 1.26% 随机抽样（seed=20261226，含 movie_id 为空的非电影/未确认评论），用于展示完整事实表粒度 |

## fact_review 字段

`review_id, product_id, movie_id(可空), reviewer_id, score, review_date_key(YYYYMMDD), helpful_votes, total_votes, review_year, review_quarter, review_month, weekday(0=周一…6=周日)`

## 说明

- 全量评论 7,911,684 条中仅 252,525 条有 movie_id（经商品→作品确认映射解析）；其余 7,659,159 条评论的 movie_id 为空，完整数据在本地 SQLite/Parquet 中。
- 这些 CSV 可直接回答 `dwlib/queries.py` 中除“全量评论计数类”以外的大多数查询；例如 `SELECT COUNT(*) FROM fact_movie_review WHERE review_year=2008 AND review_quarter=1` → 5645。
- 重新生成：`dw_project\.venv\Scripts\python.exe -B -u dw_project\scripts\export_samples.py`（需先构建 `data/relational/dw_relational.sqlite`）。
- 全量数据恢复：见 `dw_project/README.md` 第 7 节（build_relational.py → build_file_dw.py → load_graph.py）。
