# Amazon 电影数据仓库大项目（三存储模型 + 数据治理 + 性能对比）

本目录是期末大作业「数据仓库大项目」的完整实现：以 SNAP Amazon movie reviews（`movies.txt.gz`）为事实来源，复用工作区已有 ODS 仓库（`D:/datasets/amazon-movie-etl-entity-lineage/warehouse.sqlite`，25.7 GB）中的评论、商品、电影、人物、类型、版本映射与第三方补充证据，建立**关系型星型模型**、**Spark on Parquet 分布式文件型仓库**、**Neo4j 属性图**三套存储模型，统一 22 条查询目录，量化对比三端执行时间，并配套数据治理体系与 Web 展现界面。

## 1. 数据来源与预处理

| 来源 | 内容 | 在项目中的作用 |
|---|---|---|
| Stanford SNAP `movies.txt.gz`（官方统计 7,911,684 评论 / 253,059 商品 / 889,176 用户，1997-08 至 2012-10） | 评论（productId、userId、profileName、helpfulness、score、time、summary、text） | 事实表 `fact_review` 的唯一来源 |
| UCSD 2018 Movies & TV 元数据、SNAP 2014/2006 元数据、IMDb 公开基础表、商品页面快照（`sup_page_product` 6,833 / `sup_reader_product` 1,520） | 标题、上映年份、类型、导演、演员、版本、IMDb ID | 电影/人物/类型/商品维度与商品-作品映射的证据 |
| 评论商品清单 `product` | 253,059 个 ASIN | `dim_product` 与版本映射 `bridge_product_movie` |

**清洗与实体化结果（ODS→DWD）**

- 评论：7,911,684 行全部装载；主键唯一；评分域 1–5；评论年份 1997–2012；用户 889,176 个。
- 电影作品 `dim_movie`：8,903 部（IMDb ID 全部有值，上映年份全部有值，`release_precision='year'`，`release_date` 全为空）。
- 人物 `dim_person`：12,647 人；导演关系 9,642 对、演员（cast）关系 9,162 对、类型关系 19,595 对。
- 商品-作品映射 `bridge_product_movie`：只装载 `match_status='confirmed'` 的 8,983 对（对应 8,983 个商品、8,903 部作品）。
- 电影关联评论：`fact_review.movie_id IS NOT NULL` 的 252,525 条（经商品→作品确认映射解析），覆盖 8,903 部作品；其余 7,659,159 条评论保留在事实表中但 `movie_id` 为空（TV、合集、演唱会、非电影或未确认商品）。

**过滤 TV/非电影（任务 3）**

| 商品分类（`dim_product.classification`） | 商品数 | 含义 |
|---|---:|---|
| movie | 10,232 | 明确为电影商品 |
| series | 2,858 | 剧集（TV）→ 非电影 |
| concert_other | 1,450 | 演唱会/音乐视频等 → 非电影 |
| collection | 826 | 合集（未验证内容）→ 非电影 |
| non_movie | 81 | 明确非电影（书籍、游戏等） |
| uncertain | 237,612 | 证据不足，待确认，不计入电影 |

显式非电影商品 **5,215** 个，对应评论 **107,986** 条；待确认商品 237,612 个（评论 7,523,569 条）。电影作品实体不直接使用商品分类，而是经 `product_movie` 确认映射得到（更严格，宁缺毋滥）。

## 2. 三种存储模型

### 2.1 关系型数据仓库（SQLite 星型模型）

- 文件：`data/relational/dw_relational.sqlite`（2.16 GB，构建 634.6 s，脚本 `scripts/build_relational.py`）
- 维度：`dim_movie`(8,903) `dim_person`(12,647) `dim_genre`(22) `dim_product`(253,059) `dim_date`(6,209)
- 桥表：`bridge_movie_genre`(19,595) `bridge_movie_person`(18,804) `bridge_product_movie`(8,983)
- 事实：`fact_review`(7,911,684；其中 `movie_id` 非空 252,525)
- 索引：`fact_review(movie_id)`、`(product_id)`、`(review_date_key)`、`(review_year, review_quarter)`、`(score)` 等 11 个二级索引；已执行 `ANALYZE`。

```sql
-- 事实表（粒度：一条评论）
fact_review(review_id PK, product_id, movie_id NULL, reviewer_id, score, review_date_key,
            helpful_votes, total_votes, review_year, review_quarter, review_month, weekday)
```

### 2.2 分布式文件型数据仓库（Parquet + Spark SQL）

- 文件：`data/file_dw/warehouse/`，Hive 风格目录，24 个 Parquet 文件，636 MB（压缩 snappy）；导出脚本 `scripts/build_file_dw.py`（PyArrow，133 s）。
- `fact_review` 按 `review_year` 分区（16 个年份目录，`year=1997 … year=2012`），维表/桥表为单文件数据集。
- Spark：3.5.5，`local[4]`，driver 4 GB，`spark.sql.shuffle.partitions=16`；运行时从 ASCII 镜像 `D:/datasets/dw_parquet/warehouse` 读取（Windows 下 Spark 对含中文的本地路径不友好），并加载 `winutils.exe`/`hadoop.dll`。
- 查询脚本 `scripts/spark_check.py` 验证 22 条查询全部返回与关系库一致的结果。

### 2.3 图数据库（Neo4j 4.4.40 Community）

- 服务：`bolt://127.0.0.1:7687`（`tools/neo4j/neo4j-community-4.4.40`，本地关闭认证，heap 2 GB）；装载脚本 `scripts/load_graph.py`，耗时 61.7 s。

| 节点 | 数量 | 关系 | 数量 |
|---|---:|---|---:|
| Movie | 8,903 | (:Movie)-[:HAS_REVIEW]->(:Review) | 252,525 |
| Person | 12,647 | (:Movie)-[:HAS_GENRE]->(:Genre) | 19,595 |
| Genre | 22 | (:Person)-[:DIRECTED]->(:Movie) | 9,642 |
| Product | 253,059 | (:Person)-[:ACTED_IN]->(:Movie) | 9,162 |
| Review | 252,525 | (:Product)-[:EDITION_OF]->(:Movie) | 8,983 |

Movie 节点带 `review_count`、`avg_score` 预聚合属性；Review 节点带 `score/review_year/review_quarter/review_month/weekday`。

## 3. 统一查询目录（22 条，`dwlib/queries.py`）

每条查询定义一次，三种方言（SQLite SQL / Spark SQL / Cypher）实现，默认参数可复现：

| 类别 | 查询 |
|---|---|
| 时间 | Q01 某年上映电影数；Q12 各年电影评论数；Q13 某年各季度评论数；Q14 某年某月评论数；Q15 某星期几评论数；Q22 各上映年份电影数 |
| 名称 | Q02 片名关键字 → 电影及版本数（默认 Harry Potter） |
| 导演/演员 | Q03 某导演执导数；Q04 某演员参演数；Q06 执导最多导演 Top10；Q07 参演最多演员 Top10 |
| 合作关系 | Q08 导演-演员合作 Top10；Q09 演员-演员合作 Top10 |
| 类型 | Q05 某类型电影数；Q18 各类型电影数排行 |
| 用户评价 | Q10 平均分≥3 且评论数≥5 的电影 Top10；Q11 评论最多电影 Top10；Q16 正面评价（≥4 分）最多 Top10；Q21 评分分布 |
| 组合 | Q17 类型 + 年份区间统计（电影数/评论数/平均分） |
| 溯源 | Q19 商品分类分布（非电影识别）；Q20 哈利波特系列及版本数 |

**三端一致性**：22/22 条查询三后端结果一致（排序后逐行比较，数值容差 0.001）。

## 4. 性能对比（`data/benchmarks/benchmark_results.{json,csv}`）

方法：SQLite 单进程、Spark `local[4]`、Neo4j 4.4 服务端；每条查询每后端先预热 1 次（丢弃），再计时 3 次取中位数（ms）。

| 指标 | SQLite | Spark + Parquet | Neo4j |
|---|---:|---:|---:|
| 22 条查询中位耗时之和 (ms) | 21,489.2 | 14,964.2 | **3,052.8** |
| 各查询中位数的中位数 (ms) | **41.9** | 565.2 | 96.2 |
| 最快查询数（22 条中） | **14** | 0 | 8 |

- SQLite 在点查/小聚合（Q01–Q07、Q18、Q20、Q22）上最快（0.08–27 ms）。
- Neo4j 在跨 252,525 条评论的聚合（Q12–Q17、Q21）上最快（92–535 ms），整体总耗时最低。
- Spark 本地伪分布式有 JVM/任务调度固定开销（每条查询 138–3,013 ms），在单机 local[4] 上没有优势；其价值在于分区裁剪与可横向扩展，大数据量/多节点时才会体现。
- 最慢的 SQLite 查询是 Q12（10.5 s，7.9M 行按年分组，走 `review_year` 索引再过滤 `movie_id IS NOT NULL`）和 Q21（5.1 s）。

图表：`reports/figures/benchmark_all_queries.png`、`reports/figures/benchmark_category_avg.png`。

> 可随仓库分发的数据：`data/samples/` 提供全量维表/桥表 CSV、完整的电影关联评论事实 `fact_movie_review.csv`（252,525 行）以及全量评论事实的 10 万行随机抽样（详见 `data/samples/README.md`）。完整 2.16 GB SQLite、636 MB Parquet 与 Neo4j 存储不进入 Git，按第 7 节脚本重建。

## 5. 数据治理体系（`data/governance/`）

- **质量规则** `quality_report.json`：22 条规则全部通过（完整性、唯一性、参照完整性、有效性、一致性），包括官方统计对账（评论 7,911,684 / 用户 889,176）、主键唯一、0 孤儿外键、评分/年份/星期取值域、上映日期精度治理（8,903 部全部 `release_precision='year'`、`release_date` 为空，不虚构月日）、映射仅 confirmed、人物姓名缺失兜底、同名人物独立 ID（71 组同名）、待确认分类单列、演员覆盖有限告警。
- **元数据目录** `metadata_catalog.json`：9 张 DW 表的层、粒度、行数、说明。
- **数据血缘** `lineage.json`：21 个节点、34 条边，覆盖 ODS → DWD/DWS → Parquet/Neo4j → 查询目录 → Web。
- **问题台账（治理发现）**：
  1. `release_date` 全空 → 月度/季度上映统计不可做，改用评论时间口径并在界面注明；
  2. cast 名单稀疏：8,856/8,903 部电影只有 1 名 cast，导致演员-演员合作对（Q09）覆盖很窄，结果只能作示例；
  3. 71 组人物同名（不同 person_id），Q09 出现同名组合，按 person_id 区分不做姓名合并；
  4. 106 个 source 人物无 canonical_name，维度以 person_id 兜底；
  5. `uncertain` 商品 237,612 个（占 93.9%），未计入电影，电影作品只取经证据确认的映射。

### 溯源查询答案（`provenance.json`）

- **非电影数据**：显式非电影商品 **5,215** 个（series 2,858 + concert_other 1,450 + collection 826 + non_movie 81），对应评论 **107,986** 条；另有 uncertain 237,612 个商品、7,523,569 条评论保留待确认。
- **哈利波特系列**：已确认电影实体 **4 部**（Prisoner of Azkaban 2004、Order of the Phoenix 2007、Half-Blood Prince 2009、Deathly Hallows Part 1 2010）；确认映射商品版本 **5 个**（B00005JMAH、B00005JPI2、B000ZECQ08、B001UV4XI8、B004P9FAK2），评论 3,152 条，UCSD 2018 元数据记录 7 条；这些商品的实时页面快照 `sup_page_product`/`sup_reader_product` 均为 **0**。
- **页面快照中标题含 Harry Potter 的商品 4 个**：`0790767325`（魔法石 VHS）、`079076735X`（魔法石 DVD 宽屏特别版）、`5550130718`（魔法石 VHS USA）为第一部《魔法石》的 **3 个不同网页**，以及 `B0009PRU6S`（火焰杯）。这 4 个商品均没有 `product_movie` 确认映射（0 行），因此**未合并进电影实体**，只作为页面证据保留。

## 6. Web 展现界面（`web/app.py` + `web/templates/index.html`）

- 启动（需使用带 pyspark/flask/neo4j 的 ASCII 路径环境）：

```powershell
$env:DW_WEB_PORT = '5050'
D:\datasets\dw_venv\Scripts\python.exe -B -u dw_project\web\app.py
# 浏览器打开 http://127.0.0.1:5050
```

- 页面：**概览**（KPI + 架构）；**查询工作台**（选查询/参数/后端 → 三端执行，显示毫秒数值、SVG 柱状图、结果表、历史）；**性能对比**（22 条基准柱状图对数刻度 + 类别平均 + 明细表）；**数据治理**（质量规则/元数据目录/血缘）；**溯源查询**（非电影统计、哈利波特）。
- API：`GET /api/overview`、`GET /api/queries`、`POST /api/run`、`GET /api/benchmark`、`GET /api/governance`、`GET /api/history`。

## 7. 复现步骤

```powershell
# 1) 关系型星型模型（主环境 Python 3.13 的 sqlite3 可用；约 10 分钟）
.\.venv\Scripts\python.exe -B -u dw_project\scripts\build_relational.py

# 2) Parquet 文件仓库（约 2 分钟）
dw_project\.venv\Scripts\python.exe -B -u dw_project\scripts\build_file_dw.py

# 3) 启动 Neo4j（JAVA_HOME 指向 Temurin 11 JRE），然后装载图
$env:JAVA_HOME = 'D:\tools\amazon-etl\java\temurin-11.0.32.1\jdk-11.0.32.1+1-jre'
Start-Process dw_project\tools\neo4j\neo4j-community-4.4.40\bin\neo4j.bat -ArgumentList 'console' -WindowStyle Hidden
dw_project\.venv\Scripts\python.exe -B -u dw_project\scripts\load_graph.py

# 4) 验证查询（三端）
dw_project\.venv\Scripts\python.exe -B -u dw_project\scripts\check_queries.py
dw_project\.venv\Scripts\python.exe -B -u dw_project\scripts\check_cypher.py
D:\datasets\dw_venv\Scripts\python.exe -B -u dw_project\scripts\spark_check.py

# 5) 基准测试（约 5 分钟）与图表
D:\datasets\dw_venv\Scripts\python.exe -B -u dw_project\scripts\benchmark.py --repeats 3 --warmups 1
dw_project\.venv\Scripts\python.exe -B -u dw_project\scripts\make_charts.py

# 6) 数据治理产物（用主环境 Python 3.13，其 sqlite3 可打开 WAL 模式的 25GB ODS 库）
.\.venv\Scripts\python.exe -B -u dw_project\scripts\governance.py

# 7) Web 界面
D:\datasets\dw_venv\Scripts\python.exe -B -u dw_project\web\app.py
```

环境要点（Windows 单机）：

- `dw_project\.venv`（Python 3.12）：duckdb/flask/matplotlib/neo4j/pandas/pyarrow/pyspark 3.5.5（pyspark 需 `--no-cache-dir`，镜像源用清华）。
- Spark 运行环境必须在纯 ASCII 路径：`D:\datasets\dw_venv`（复制 pyspark/py4j，安装 flask/neo4j）；`JAVA_HOME` 用已有的 Temurin 11 JRE；`HADOOP_HOME=D:\datasets\dw_hadoop` 放 `winutils.exe`、`hadoop.dll`；`TEMP/TMP=D:\datasets\dw_tmp`；Parquet 镜像 `D:\datasets\dw_parquet\warehouse`。
- SQLite 在 `TEMP` 目录受限时会报 `unable to open database file`：连接后执行 `PRAGMA temp_store=MEMORY` 即可（`dwlib/runtime.py` 已设置）。
- 打开 25 GB ODS（WAL 模式）请用主环境 `.venv` 的 Python 3.13；dw 的 3.12 uv 版 sqlite3 无法打开该库。
- 所有大文件（数据库、Parquet、Neo4j 数据、虚拟环境）都在工作区/`D:\datasets` 内，未上传 Git。

## 8. 目录结构

```
dw_project/
  dwlib/queries.py        22 条查询的三方言目录
  dwlib/runtime.py        SQLite/Spark/Neo4j 运行封装
  scripts/build_relational.py, build_file_dw.py, load_graph.py
  scripts/check_queries.py, check_cypher.py, spark_check.py
  scripts/benchmark.py, make_charts.py, governance.py
  web/app.py, web/templates/index.html
  data/relational/        dw_relational.sqlite + build_report.json
  data/file_dw/           warehouse/**.parquet + build_report.json
  data/graph/load_report.json
  data/benchmarks/        benchmark_results.json/.csv, web_history.jsonl
  data/governance/        quality_report.json, metadata_catalog.json, lineage.json, provenance.json
  reports/figures/        benchmark_all_queries.png, benchmark_category_avg.png
  docs/                   期末大作业报告（Word）
```

## 9. 限制与说明

- Spark 为单机 `local[4]` 伪分布式，不是多节点集群；基准结果反映"同机同数据量"下的引擎特性，不代表集群扩展性。
- 电影上映信息只有年份精度（`release_precision='year'`）；季度/月度/星期统计均按评论时间口径。
- 数据源的演员名单只覆盖部分 cast（每片多为 1 人），演员合作类查询结果有限，仅作示例。
- 事实表 `fact_review` 不存评论文本 `review_text`（保留在 ODS），文本仅用于来源证据与血缘。
- 图数据库仅装载电影关联评论（252,525 条）为 Review 节点；全部 7.9M 评论保留在关系型与 Parquet 事实表中。
