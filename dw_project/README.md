# Amazon 电影数据仓库大项目（v2：同学补充数据升级版）

## 课程复核发布 v3

当前工作台通过 `data/active_release.json` 读取已核对的 v3 快照。电影维度仅收录 IMDb 的 `movie` 类型，电视电影、剧集、视频类和冲突映射从电影统计范围移出。电影评论 **1,514,882** 条，电影作品 **14,284** 部，待确认 **206,156** 个商品。仓库仍保留 SNAP 的 **7,911,684** 条原始评论。三端的 25 条默认业务查询和四项新增治理检查均通过。

大文件输入和构建、Pentaho 运行证据及复现命令见 [课程验收复现步骤](../reports/course_requirements_audit/replay.md)。当前基准、分类报告、按评论量排序的待确认 ASIN 和哈利波特溯源见 `data/course_v3/verified/`。以下各节保留 v2 作为历史基线。

---

本目录是期末大作业「数据仓库大项目」的实现。**v2 在 v1 基础上并入同学数据包的 IMDb 锚定实体模型与全量目录元数据**（见 `data/supplement/classmate_20261226/README.md`），以同一份数据构建关系型星型模型、Parquet 文件仓库与 Neo4j 属性图，提供 25 条统一查询、三端基准、数据治理与 Web 界面。

## 1. 数据来源（v2）

| 来源 | 内容 | 用途 |
|---|---|---|
| Stanford SNAP `movies.txt.gz` | 7,911,684 评论 / 253,059 商品 / 889,176 用户（1997-08 至 2012-10） | 评论事实表唯一来源 |
| 同学补充导出 `cm_*`（IMDb 锚定） | 电影 18,619（title/release_year 全有）、人物 103,729、电影-人物 204,233（actor 169,529 / director 24,739 / other 9,965）、电影-类型 40,090（28 类）、movie_release 18,625、商品-作品确认映射 19,038（single_film_edition 18,230 / film_series_member 808）、商品版本分类 253,059、人物别名 103,905、外部 ID 122,348 | 维度与桥表的实体层 |
| 同学 `field_assertion`/`field_selection` 导出 | 电影 title/original_title/title_type、人物 name_raw | 维度名称字段 |
| Kaggle 三个 Video 评论表（9,427,621 行 / 540,227 ASIN） | product_title 等 | 目录证据：ODS `sup_kaggle_product`（清单内 206,331） |
| UCSD/SNAP 全量元数据 metadata.json.gz（9,430,088 行） | title/description/brand/price/categories | 目录证据：ODS `sup_ucsd_all_product`（126,171） |
| 本项目 v1 采集 | 商品页面快照 sup_page_product 6,833 + sup_reader_product 1,520 | 页面级证据（同学无） |

**覆盖**：有来源证据的商品 218,158 / 253,059（86.21%），缺失 34,901（v1 为 203,888 / 80.57% / 49,171）。

**分类词表统一**（同学原词表 → 本项目词表）：pending→uncertain、television_series→series、compilation→collection、concert_or_other→concert_other。

| classification（统一） | 商品数 | 原词表 |
|---|---:|---|
| movie | 18,536 | movie |
| series | 3,145 | television_series |
| non_movie | 2,035 | non_movie |
| collection | 992 | compilation |
| concert_other | 67 | concert_or_other |
| uncertain | 228,284 | pending |

显式非电影商品 6,239 个，对应评论 149,267 条；uncertain 228,284 个保留待确认，不计入电影。

## 2. 三种存储模型（v2）

### 2.1 关系型数据仓库（SQLite 星型模型）

- `data/relational_v2/dw_relational.sqlite`（2.20 GB，构建 592 s，`scripts/build_relational_v2.py`）
- 维度：`dim_movie`(18,619；movie_id=imdb:tt…；title/original_title/release_year/title_type 全有，release_date 全空、precision=year)、`dim_person`(103,729；person_id=imdb:nm…，姓名全有)、`dim_genre`(28)、`dim_product`(253,059；classification + classification_raw)、`dim_date`(6,209)
- 桥表：`bridge_movie_genre`(40,076)、`bridge_movie_person`(198,065；cast=actor 映射)、`bridge_product_movie`(19,038；confirmed)
- 事实：`fact_review`(7,911,684；其中 `movie_id` 非空 **456,129**，v1 为 252,525；覆盖电影 18,619 部中的绝大多数)

### 2.2 分布式文件型（Parquet + Spark SQL）

- `data/file_dw_v2/warehouse/`：24 个 Parquet 文件，640 MB（snappy），`fact_review` 按 `review_year` 分区（1997–2012，16 个目录）；导出 433 s（`scripts/build_file_dw.py`）。
- Spark 3.5.5 `local[4]`，driver 4 GB，shuffle 16；运行时读 ASCII 镜像 `D:/datasets/dw_parquet_v2/warehouse`（winutils 见第 7 节）。

### 2.3 图数据库（Neo4j 4.4.40 Community）

- `scripts/load_graph.py` 重新装载，耗时 138.5 s；`data/graph_v2/load_report.json`。
- 节点：Movie 18,619、Person 103,729、Genre 28、Product 253,059、Review **456,129**。
- 关系：HAS_REVIEW 456,129、DIRECTED 24,739、ACTED_IN 163,647、HAS_GENRE 40,076、EDITION_OF 19,038。

## 3. 统一查询目录（25 条，`dwlib/queries.py`）

三方言（SQLite / Spark SQL / Cypher）实现，v2 对涉及人物/作品身份的查询增加 `person_id`、`movie_id` 列（避免同名人物/同名电影被合并），排序加入 ID 作为稳定次序。25/25 条查询三后端结果一致（排序后逐行比较，数值容差 0.001）。

| 类别 | 查询 |
|---|---|
| 时间 | Q01 某年上映电影数（2008→869）；Q12 各年电影评论数；Q13 某年各季度；Q14 某年某月；Q15 某星期几；Q22 各上映年份电影数 |
| 名称 | Q02 片名关键字 → 电影及版本数（Harry Potter→5 部） |
| 导演与演员 | Q03 导演执导数、Q04 演员参演数、Q06 导演执导排行、Q07 演员参演排行、Q25 演员首位署名作品数（作为主演的近似口径） |
| 合作关系 | Q08 导演与演员合作排行、Q09 演员合作排行、Q23 与 Q24 指定类型下按共同作品评论量排序的两人和三人演员组合 |
| 类型 | Q05 某类型电影数（Action→2,819）；Q18 各类型排行（Drama 9,315、Comedy 5,228） |
| 用户评价 | Q10 平均分≥3 且评论数≥5 Top10（Looking for Ms. Locklear 5.0/32）；Q11 评论最多 Top10（Planet of the Apes 1,888/4.394）；Q16 正面评价最多 Top10（Planet of the Apes 1,612）；Q21 评分分布（1 星 43,531 …） |
| 组合 | Q17 类型+年份区间（Drama 2000–2010：3,390 部 / 108,128 评论 / 3.895） |
| 溯源 | Q19 商品分类分布；Q20 哈利波特系列及版本数 |

## 4. 性能对比（`data/benchmarks/benchmark_results.{json,csv}`，v1 保留为 `*_v1.json`）

方法：SQLite 单进程、Spark `local[4]`、Neo4j 4.4；每查询每后端预热 1 次 + 计时 3 次取中位数（ms）。

| 指标 | SQLite | Spark + Parquet | Neo4j |
|---|---:|---:|---:|
| v2 中位耗时之和 (ms) | **20,935.9** | 23,253.0 | 25,396.4 |
| v2 中位数的中位数 (ms) | 295.88 | 565.00 | **211.48** |
| v2 最快查询数（25 条） | **18** | 2 | 5 |
| v1 对照：中位耗时之和 (ms) | 21,489.2 | 14,964.2 | 3,052.8 |
| v1 对照：最快查询数 | 14 | 0 | 8 |

- 本轮 SQLite 在多项点查和维度聚合中最快。Spark 在按月统计评论与正面评价排行（Q14、Q16）中最快，Neo4j 在按年统计评论（Q12）中最快。v1 和 v2 的数据与题目集合不同。受控优化对照见 `data/benchmarks/optimization_ablation.json`，记录同一 v2 快照下的覆盖索引、分区裁剪和唯一键定位实测。
- 图表：`reports/figures/benchmark_all_queries.png`、`benchmark_category_avg.png`（由 `scripts/make_charts.py` 重绘）。

## 5. 数据治理（`data/governance/`，v2）

- `quality_report.json`：24 项记录，包括 21 项可执行规则和 3 项覆盖与映射观察。
- `metadata_catalog.json`：9 张 DW 表（层/粒度/行数/说明）。
- `lineage.json`：19 个节点、34 条边，从 SNAP 和补充证据经数据仓库与查询目录连到 Web。
- **溯源答案**（`provenance.json`）：
  - 非电影数据：显式非电影商品 **6,239** 个（series 3,145 + non_movie 2,035 + collection 992 + concert_other 67），对应评论 **149,267** 条；uncertain 228,284 个商品保留待确认。
  - 哈利波特系列：v2 找到 **5 部**电影（Prisoner of Azkaban 2004、Goblet of Fire 2005、Order of the Phoenix 2007、Half-Blood Prince 2009、Deathly Hallows Part 1 2010），确认映射商品版本 **6 个**（B00005JMAH、B000E6EK3S、B00005JPI2、B000ZECQ08、B004P9FAK2、B001UV4XI8），评论 3,710 条，UCSD 2018 元数据 8 条；这些商品的实时页面快照 sup_page_product / sup_reader_product 仍为 0 / 0。
  - 页面快照中标题含 Harry Potter 的商品有 4 个。其中《魔法石》有 3 个候选网页（0790767325、079076735X、5550130718），确认归并到对应电影的网页数为 0。

## 6. Web 展现界面

```powershell
$env:DW_WEB_PORT = '5050'
D:\datasets\dw_venv\Scripts\python.exe -B -u dw_project\web\app.py   # http://127.0.0.1:5050
```

页面：概览（KPI 读 v2 行数）、查询工作台（三后端执行 + 毫秒数值 + SVG 柱状图 + 结果表 + 历史）、性能对比（v2 基准图/类别平均/明细）、数据治理（24 条规则/元数据目录/血缘）、溯源查询。已实测 Q01/Q07/Q11 三端一致（如 Q07 首行 Eric Roberts 49 部）。

## 7. 复现步骤（v2）

```powershell
# 0) 同学数据已解压/导入：D:\datasets\classmate_bundle_20261226、classmate_supplement_20261226.sqlite
# 1) 关系型 v2（主环境 Python 3.13；约 10 分钟）
.\.venv\Scripts\python.exe -B -u dw_project\scripts\build_relational_v2.py
# 2) Parquet v2（约 7 分钟）+ 镜像
dw_project\.venv\Scripts\python.exe -B -u dw_project\scripts\build_file_dw.py
Copy-Item -Recurse -Force dw_project\data\file_dw_v2\warehouse D:\datasets\dw_parquet_v2\warehouse
# 3) Neo4j v2（需 Neo4j 服务在 bolt://127.0.0.1:7687，JAVA_HOME 指向 Temurin 11）
dw_project\.venv\Scripts\python.exe -B -u dw_project\scripts\load_graph.py
# 4) 校验
dw_project\.venv\Scripts\python.exe -B -u dw_project\scripts\check_queries.py
dw_project\.venv\Scripts\python.exe -B -u dw_project\scripts\check_cypher.py
D:\datasets\dw_venv\Scripts\python.exe -B -u dw_project\scripts\spark_check.py
# 5) 基准（约 8 分钟）与图表
D:\datasets\dw_venv\Scripts\python.exe -B -u dw_project\scripts\benchmark.py --repeats 3 --warmups 1
D:\datasets\dw_venv\Scripts\python.exe -B -u dw_project\scripts\benchmark_optimizations.py
dw_project\.venv\Scripts\python.exe -B -u dw_project\scripts\make_charts.py
# 6) 治理（主环境 Python 3.13，可打开 25GB ODS）
.\.venv\Scripts\python.exe -B -u dw_project\scripts\governance.py
# 7) Web
D:\datasets\dw_venv\Scripts\python.exe -B -u dw_project\web\app.py
```

环境要点：Spark 需 ASCII 路径 venv（`D:\datasets\dw_venv`）、Java 11、`HADOOP_HOME=D:\datasets\dw_hadoop`（winutils/hadoop.dll）、`TEMP=D:\datasets\dw_tmp`；SQLite 连接后 `PRAGMA temp_store=MEMORY`；25 GB ODS（WAL）用主环境 Python 3.13 打开。

## 8. 目录结构

```
dw_project/
  dwlib/queries.py, runtime.py        # 25 条查询三方言 + 运行时（v2 路径）
  scripts/build_relational_v2.py      # v2 关系型星型模型
  scripts/build_file_dw.py, load_graph.py, check_*.py, spark_check.py
  scripts/benchmark.py, make_charts.py, governance.py, export_samples.py, make_report_docx.py
  web/app.py, web/templates/index.html
  data/relational_v2/                 # dw_relational.sqlite (2.20 GB) + build_report.json
  data/file_dw_v2/warehouse/          # Parquet v2 (640 MB) + build_report.json
  data/graph_v2/load_report.json      # Neo4j v2 计数
  data/benchmarks/                    # benchmark_results.json/.csv（v2），*_v1.json 对照
  data/governance/                    # quality_report / metadata_catalog / lineage / provenance（v2）
  data/supplement/classmate_20261226/ # 同学补充库 440.7 MB + 对比报告
  data/samples/                       # 可分发 CSV（v1 抽样；v2 可用 export_samples.py 重导）
  data/relational/ data/file_dw/ data/graph/  # v1 基线（保留）
  reports/figures/                    # v2 基准图
  docs/                               # Word 报告（V2.0.0）
```

## 9. 限制与说明

- 同学 `cm_*` 实体用 IMDb 锚定 ID，已直接作为 v2 维度主键；v1 的 `mov_`/`per_` 内部 ID 保留在 v1 仓库，两者经 `imdb_id`/`external_id` 可映射。
- 电影上映日期仍只有年份精度（`release_date` 全空）；季度/月度/星期统计按评论时间口径。
- 演员为 IMDb principal cast（含少量非人物条目，如 Q09 出现的 "Trigger"），仅作来源事实展示。
- Spark 为单机 `local[4]` 伪分布式，基准反映同机同数据量下的引擎特性。
- 事实表不存评论文本（保留在 ODS）。
