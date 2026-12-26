# 同学数据包对比与补充（2026-12-26）

来源：`E:\AmazonMovieETL_full_data_bundle_2026-12-26.zip`（44.2 GB，解压 46.3 GB，67 个条目）。
已补充到本工作区，并登记进 ODS 仓库的补充证据表；本目录的 SQLite 为可查询的合并补充库。

## 一句话结论

双方评论基础数据完全相同（7,911,684 条评论 / 253,059 商品 / 889,176 用户，同一份 SNAP `movies.txt.gz`）。
同学**多出来**的主要是：Kaggle 三个 Video 类评论表、UCSD/SNAP 全量商品元数据（9.43M 行）、以及一套更深的 IMDb 锚定实体模型（18,619 部电影 / 103,729 人 / 18,625 条上映信息等）。
这些已全部导入本目录补充库；其中 Kaggle 三表 + 全量元数据为我方缺失商品新增了 **14,270** 个商品的目录证据（覆盖率 80.57% → **86.21%**，缺失 49,171 → **34,901**）。
我方独有：8,353 条真实商品页面/Reader 快照（同学官方页面成功采集为 0）、三存储模型仓库与基准体系。

## 逐项对比

| 项目 | 我方（补充前） | 同学数据包 | 结论 |
|---|---:|---:|---|
| 评论 / 商品 / 用户 | 7,911,684 / 253,059 / 889,176 | 7,911,684 / 253,059 / 889,176 | 相同 |
| 电影作品 | 8,903 | 18,619（IMDb 锚定） | 同学多 9,886（重叠 8,733；我方独有 170） |
| 人物 | 12,647（12,455 有 IMDb ID） | 103,729 | 同学多 91,362（重叠 12,367） |
| 电影-人物关系 | 19,066 行（导演 9,831 / 演员 9,235） | 204,233（actor 169,529 / director 24,739 / other 9,965） | 同学多 185,429 行 |
| 电影-类型关系 | 19,595（22 类） | 40,090（28 类） | 同学多 20,495 行、6 类 |
| 上映信息 movie_release | 0 行 | 18,625 行（year 精度） | 新增 |
| 人物别名 | 18,805 | 103,905 | 同学多 85,100 |
| 商品-作品映射 | 18,050 行 / 8,983 对 | 19,040 个商品（confirmed 19,038） | 同学多 10,230 个商品映射；重叠 8,810 |
| 商品版本 product_edition | 53,550 | 253,059（全量，含分类） | 同学多 199,509 行 |
| 外部实体 ID | —（person.external_id / movie.imdb_id） | 122,348 行 external_entity_id | 新增 |
| 商品分类 | movie 10,232 / series 2,858 / concert_other 1,450 / collection 826 / non_movie 81 / uncertain 237,612 | movie 18,536 / television_series 3,145 / concert_or_other 67 / compilation 992 / non_movie 2,035 / pending 228,284 | 词表不同；同学把更多商品判为 movie |
| 合并决策 / 人工标签 | — | 19,061 / 220 | 新增（评价集） |
| 官方商品页面成功采集 | 6,833（sup_page_product）+ 1,520（sup_reader_product） | 0 | **我方独有** |
| 覆盖（有来源证据的商品） | 203,888 / 253,059（80.57%） | 目录证据 212,643（其口径） | 补充后我方 218,158（86.21%） |

## 新扫描的两个来源（详细数字）

### 1. Kaggle 三个 US 评论分表（9,427,621 行，540,227 个 ASIN，全部带 product_title）

| 文件 | 评论行数 | 商品数 |
|---|---:|---:|
| amazon_reviews_us_Video_v1_00.tsv.zip | 380,525 | 77,016 |
| amazon_reviews_us_Video_DVD_v1_00.tsv.zip | 5,048,879 | 297,516 |
| amazon_reviews_us_Digital_Video_Download_v1_00.tsv.zip | 3,998,217 | 166,033 |

- 与我的 253,059 商品清单交集：206,331（其中 192,307 原本已覆盖，**14,024 个原本缺失且现在有标题**）。
- 不在我清单内的新 ASIN：333,896（保存在补充库 `kaggle_products`，未计入本项目覆盖）。
- 聚合表 `kaggle_products(product_id, title, category, reviews, avg_rating, first_date, last_date, verified_reviews, sources)`。

### 2. UCSD/SNAP 全量商品元数据 metadata.json.gz（3.36 GB，9,430,088 行）

- 与我的 253,059 商品精确匹配：126,171 个（其中 76,543 有标题、109,133 有描述、119,308 有类目、102,921 有价格、27,259 有品牌）。
- 比我方原有 UCSD 2018 Movies&TV 元数据（sup_historical_record）多出 60,645 个商品的字段级证据。
- 在我原缺失清单中匹配 2,129 个（1,082 有标题），其中 246 个是 Kaggle 三表之外的新增。

### 合并结果

- 新覆盖 = Kaggle 14,024 ∪ UCSD-all 2,129 = **14,270** 个商品（14,206 个有标题）。
- 覆盖：203,888 → **218,158 / 253,059（86.21%）**；缺失：49,171 → **34,901**。
- ODS 仓库新增证据表：`sup_kaggle_product`（206,331 行，限定在本项目清单内）、`sup_ucsd_all_product`（126,171 行）。
- `scripts/audit_page_coverage.py` 的 `SOURCE_TABLES` 已加入这两张表，`reports/page_acquisition_20261224/coverage.json` 与 `residual_missing.csv` 已刷新。

## 本目录内容

- `classmate_supplement_20261226.sqlite`（440.7 MB）——合并后的补充库，表：
  - `cm_movie` 18,619、`cm_person` 103,729、`cm_movie_person` 204,233、`cm_movie_genre` 40,090、`cm_movie_release` 18,625、`cm_person_alias` 103,905、`cm_product_edition` 253,059、`cm_product_movie` 19,040、`cm_external_entity_id` 122,348、`cm_genre` 28、`cm_merge_decision` 19,061、`cm_human_label` 220、`cm_evaluation_pair` 220
  - `ucsd_all_products` 126,171（asin, title, brand, categories_json, description, price, im_url, sales_rank_json）
  - `kaggle_products` 540,227、`kaggle_source_stats` 3
- `comparison_report.json`——上述全部对比数字（机器可读）。
- 说明：`cm_*` 表保留同学原始字段与 IMDb 锚定 ID（`imdb:tt…`/`imdb:nm…`），未与我的 `mov_`/`per_` 内部 ID 合并（需实体消歧，另行处理）；仅对商品级 ASIN 做了精确匹配补充。

## 未纳入工作区副本的原始大文件（仍在 D:\datasets\classmate_bundle_20261226）

- 解压的 `data/kaggle/*.zip`（2.18 GB）、`data/raw/metadata.json.gz`（3.36 GB）、`data/exports/full_exports/*.jsonl.gz`（约 0.55 GB）、`reports/`、`reference/`、`data/catalog_supplement/`。
- 同学的 `data/normalized/amazon_movies.sqlite`（36.8 GB）未解压；其内容已由 `full_exports` 覆盖导入。
