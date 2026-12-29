# 剩余待确认商品证据化复核与缺口采集（2026-12-29）

## 一、本地证据化复核

- 输入：`movie_catalog_final_sweep/remaining_pending.csv`，137,905 个待确认商品。
- 规则版本：`residual-evidence-v1.2.0`，脚本 `scripts/resolve_residual_catalog.py`。
- 新确认电影 **1,096** 个商品，去重 **884** 部 IMDb movie 作品（其中 701 部不在现有 release 的 dim_movie 中）。
- 明确非电影：non_movie 2,485、concert_other 1,753、collection 858、series 754。
- 仍待确认 130,959 个（1,460,308 条评论），每个都有原因。

### 规则与数量

- `insufficient_evidence`: 130,959
- `explicit_non_film_title`: 1,683
- `explicit_concert_title`: 1,651
- `explicit_multi_work_title`: 858
- `explicit_non_film_category`: 802
- `explicit_series_title`: 580
- `imdb_exact_title_review_context_and_year`: 546
- `imdb_exact_title_credit_and_review_context`: 282
- `tv_category_with_series_title`: 174
- `imdb_exact_title_and_parent_credits`: 120
- `explicit_concert_category`: 102
- `imdb_exact_title_with_year_and_review_context`: 76
- `structured_parent_director_cast_and_title`: 72

### 规则说明

- 电影规则：去除版本词后的精确片名在 IMDb `movie` 表中唯一命中，且至少一项佐证——父级元数据导演/演员匹配；评论正文出现片名并含电影语境且出现该片年份；或片名自带该年份且评论含电影语境。
- 非电影规则：明确类目（Exercise & Fitness / Exercise Videos / Instructional / Music Videos & Concerts 等）或明确标题用语（workout、yoga、pilates、instructional、training video、in concert、live at…、season/series 编号、double feature/trilogy/collection 等）。
- 每条判定在 `evidence.jsonl` 中保存目录记录、父级元数据与定位。

## 二、缺口商品实时采集

- 目标：审计口径下无任何目录来源的 34,901 个商品；经本地代理 `127.0.0.1:7897` 续跑 `acquire_locale_pool.py`（三主站，4 worker，2s 间隔）。
- 本轮结果：processed 721，success 557，not_found 63，parse_failed 13，blocked 88；连续拦截达阈值自动收工。
- 已整合入库：`sup_page_product` 7,390 条；有来源证据商品 218,575 / 253,059（86.37%），缺口 34,484。

## 三、产物

- `reports/course_requirements_audit/residual_evidence_resolution/decisions.csv`：137,905 行逐商品分类与规则
- `reports/course_requirements_audit/residual_evidence_resolution/evidence.jsonl`：逐商品原始证据
- `reports/course_requirements_audit/residual_evidence_resolution/summary.json`：汇总与守恒校验
- `reports/course_requirements_audit/residual_evidence_resolution/REPORT.md`：本报告
- `reports/page_acquisition_20261225/locale_pool/outcomes.jsonl`：采集结果流
- `reports/page_acquisition_20261225/locale_pool/integration_20261229.json`：整合报告
- `reports/page_acquisition_20261224/coverage.json`：覆盖审计
- `scripts/resolve_residual_catalog.py`、`tests/test_residual_catalog.py`：复核脚本与测试
