# Amazon 电影评论 ETL 与字段血缘

原始评论、商品版本、电影作品及人物分别建模。缺乏证据的实体映射保留待确认；评论不会因电影未识别而删除。

正式交付文档位于 `docs/`（Word）。真实运行报告位于 `reports/production/`，试跑与合成验收分别位于 `reports/pilot/`、`reports/offline/`。

## 环境和命令

在仓库根目录打开 PowerShell：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.lock.txt
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m amazon_etl demo --output reports/offline
.\.venv\Scripts\python.exe -m amazon_etl run --config config/local.example.json
```

大数据默认保存在 `D:/datasets/amazon-movie-etl-entity-lineage`，不会上传至 Git。按本机磁盘情况复制配置模板为 `config/local.json` 后修改路径；使用该文件时改传 `--config config/local.json`。

```powershell
.\.venv\Scripts\python.exe -m amazon_etl quality --db D:/datasets/amazon-movie-etl-entity-lineage/warehouse.sqlite --output reports/production/quality.json --source-audit reports/production/source_audit.json --require-full
.\.venv\Scripts\python.exe -m amazon_etl lineage --db PATH --entity-type movie --entity-id ID --field title
.\.venv\Scripts\python.exe -m amazon_etl export --db PATH --output reports/export
```

只有全量评论校验通过才能运行 `release` 命令生成版本快照。评论发布通过不表示电影、人物实体通过人工评价；集成实体的人工评价另行验收。请依据实际生成的 `quality.json` 和发布 `manifest.json` 判断可用范围。

## PDI

`pdi/` 提供 J00–J03 和 T01–T12 及 PowerShell 调用适配器。使用 `python pdi/validate_artifacts.py` 做结构检查；该检查不能证明 Kitchen/Pan 已执行。目标 PDI 9.4，运行状态详见 `pdi/manifest.json`。本地命令入口独立组织下载、抽取、集成、质量检查与失败退出。

## 数据来源

- [Stanford SNAP 历史评论](https://snap.stanford.edu/data/web-Movies.html)
- [UCSD 2018 商品元数据](https://cseweb.ucsd.edu/~jmcauley/datasets/amazon_v2/)
- [IMDb 非商业数据](https://data.imdb.com/non-commercial-datasets/)

历史评论、2018 元数据与当前 IMDb 的采集时间不同。ASIN 相同只确立商品证据关联，不自动证明历史版本、作品或人物身份。原始文件、响应快照、下载校验值和定位信息均保留。

## 当前正式文档

已按此前授权同步生成 docs/项目技术文档_V1.4.0.docx 与 docs/Amazon电影评论ETL项目报告_V1.4.0.docx，新增独立留出评价、PDI生产验收、采集延期证据和D盘交接；历史版本保留。

## AI 初评与人工复核

双击打开 `evaluation/index.html` 即可在浏览器中标注。选择电影或人物，核对左右证据，填写标注人、是否同一实体和依据，点击保存。每次结束前导出 JSONL 备份；浏览器进度不是正式交付文件。将导出的 `movie_pairs.jsonl` / `person_pairs.jsonl` 放在 `evaluation/` 后执行下方命令。页面可通过 `python scripts/build_annotation_page.py` 从原候选队列重新生成，不会覆盖已导出的标签。

用户已声明完成人工复核、接受本轮全部初评并授权批量代录。现已记录电影 101 对（24正77负）、人物 107 对（24正83负），98 对存疑项无真值，49 对开发实例排除。电影 Precision/Recall/F1 为100.00%/95.83%/97.87%，人物三项均为100.00%。确认原文、代录方式、时间与哈希见 `reports/review/batch_approval.json`，结果见 `reports/evaluation_report.md`。这是 AI 辅助人工复核的样本评价，非盲评、全量准确率或已认证的独立留出评价。详见 `evaluation/README.md`。

```powershell
.\.venv\Scripts\python.exe -m amazon_etl evaluate --input evaluation/movie_pairs.jsonl --entity-type movie
.\.venv\Scripts\python.exe -m amazon_etl evaluate --input evaluation/person_pairs.jsonl --entity-type person
```

未标注队列不能生成正式指标；便利抽样的评价结果不能直接视作全量准确率。跨版本实例见 `reports/catalog_evidence/agent_verified_examples.json`，人物真实姓名变体见 `reports/real_evidence/agent_verified_examples.json` 中的 `person_alias_merge_pairs`。这些是保留原始行、哈希和同片人物角色的程序核验实例，不是人工标签。

旧脚本曾将程序生成的标签写成 human；旧文件及旧指标已经完整备份，本轮不沿用。当前评价要求显式的 manual_evidence_review、human_review_confirmed=true 和带时区时间。用户逐对界面确认或明确授权批量接受时，均须保留真实确认方式；本轮采用 explicit_batch_acceptance，代理只代录明确结论，不为存疑项猜标签。

## 大数据交接

执行 `.\.venv\Scripts\python.exe scripts/build_coverage_report.py --config config/local.example.json` 可生成 `reports/production/coverage.json`。该报告以当前已确认映射中的不同作品统计逐字段覆盖率，并以全部产品为分母统计作品识别率；缺失、来源支持、推断和无血缘值分开计数。来源支持不能替代独立人工核验，年份不当作完整日期，零分母比例保留为空。

作业允许完整数据过大时提供校验值、保存位置和恢复方法。完成生产验证后，运行 python scripts/build_data_handoff.py --config config/local.example.json，生成 reports/production/data_handoff.json，记录数据库及原始源文件的实际 SHA256、字节数和恢复步骤。该清单绑定当前文件状态；数据库变化后须重新验证并生成。

## 本轮原始作业审查

审查依据为根目录 `数据存储与管理_ETL作业说明.docx`。历史审查结果保存在 `reports/review/assignment_review.json`，本轮人工复核增量状态以 `reports/review/batch_approval.json` 为准；原始评论独立回读结果见同目录 `raw_roundtrip.json`。生产整合、质量、查询、幂等和发布状态以 `reports/production/` 中各阶段报告为准。历史报告保留原样；本轮PDI完整生产语料续跑的最新证据见reports/closure_20261107/。

人工评价仍需覆盖翻拍、合集、人物缩写/别名等难例。已补齐 11 组不同署名的真实人物实例，其中 8 组商品位于评论库存内，包括 Kare/Kåre Hedebrant、Yuko/Yûko Kotegawa、Juzo/Jūzō Itami、Ciaran/Ciarán Hinds、Zhou Xun/Xun Zhou 和 Carl Payne/Carl Anthony Payne II；其余 3 组（Harry Connick Jr.、Zoe Saldaña、Thandiwe Newton）明确保留为补充来源范围。同片演员角色、唯一人物编号与保守姓名关系共同约束身份。不同 IMDb ID 可能存在上游重复，需核实现实身份后标注，不可直接判为不同人物。

## 目录证据与覆盖率扩展

原先 23 / 253,059（约 0.0091%）衡量商品到作品的映射覆盖范围，不是准确率。目录匹配在完整 UCSD 与 IMDb 数据上要求精确单片标题、同片人物全名及角色、所有同名作品排歧，并拒绝年份晚于首次评论的候选。`brand` 只有经 IMDb 独立确认同片演员身份后才可辅助判断，不能单独当作演员字段。合集、剧集和无法排歧的商品保持待确认。结果以最新 `coverage.json` 为准。

本批确认商品数提高到 8,983 / 253,059（3.5498%，约为原先的 391 倍），对应 8,903 部作品；整体覆盖仍有限。`scripts/verify_production_examples.py` 已在只读生产库核对 36 对跨版本商品（33 部作品）以及 8 组库存内别名，结果见 `reports/production/example_verification.json`。这些检查证明实例已落库，不证明全量匹配准确率。

```powershell
.\.venv\Scripts\python.exe scripts/build_real_evidence.py
.\.venv\Scripts\python.exe scripts/build_catalog_evidence.py
.\.venv\Scripts\python.exe scripts/finalize_production.py supplement --config config/local.example.json
.\.venv\Scripts\python.exe scripts/finalize_production.py verify --config config/local.example.json
.\.venv\Scripts\python.exe scripts/build_data_handoff.py --config config/local.example.json
.\.venv\Scripts\python.exe scripts/review_assignment.py --config config/local.example.json --reuse-verified-quality
```

运行前须在 D 盘 `raw/` 放齐 UCSD 元数据及 IMDb 的 `title.basics`、`title.crew`、`name.basics`、`title.principals` 四个 gzip 文件；各源文件完整扫描并验证 CRC、UTF8 和表头，版本由 SHA256 固定。`supplemental_evidence` 同时指定显式链接与目录证据两份 JSONL。生产补入前检查每个来源快照哈希，补入后重跑验证幂等，再重新验收变化后的数据库。

## 2026年11月07日收尾交付

当前验收汇总为 `reports/closure_20261107/completion.md`，实际验收库由 `config/acceptance_20261107.json` 指向。完整7,911,684条评论参与PDI J00幂等续跑及质量验收；本轮并非从空库重建。原始库和旧报告保留为历史基线。

新增电影134对、人物120对均已按用户明确授权代录；抽样前固定规则、实体排除清单、原始AI初评及正式人工确认分别保存。有来源身份编号的主指标均为100%；去编号诊断两类正例召回均为0，不能据此宣称纯文本匹配或总体准确率为100%。见 `evaluation/final_holdout/README.md`。

全253,059条产品清单已有状态和原因；252,947条网络请求仍延期，域名暂停证据不能当作逐条访问过。逐条清单和真实请求日志见 `reports/closure_20261107/production/acquisition/`。数据库、评论源、元数据与IMDb文件的实际哈希和恢复入口见同目录上级 `data_handoff.json`。

## 期末大作业：三存储模型数据仓库（dw_project）

`dw_project/` 为课程期末大作业的完整实现，复用本仓库的 ODS 数据（`D:/datasets/amazon-movie-etl-entity-lineage/warehouse.sqlite`）：

- 关系型星型模型（SQLite，`fact_review` 7,911,684 行，其中电影关联评论 252,525 条）；
- 基于 Spark 的分布式文件型仓库（Parquet，按 `review_year` 分区，Spark 3.5.5 local[4]）；
- 图数据库（Neo4j 4.4.40，Movie/Person/Genre/Product/Review 节点与 HAS_REVIEW/DIRECTED/ACTED_IN/HAS_GENRE/EDITION_OF 关系）；
- 统一 22 条查询（时间/名称/导演/演员/合作/类型/评分/组合/溯源），三后端结果 22/22 一致；
- 性能基准、数据治理（22 条质量规则全部通过、元数据目录、血缘、溯源答案）与 Flask Web 展现界面（`http://127.0.0.1:5050`）。

详见 [dw_project/README.md](dw_project/README.md) 与 `dw_project/docs/Amazon电影数据仓库_项目报告与技术文档_V1.0.0.docx`。大文件（数据库、Parquet、Neo4j 运行时、虚拟环境、交付压缩包、原始证据 JSONL/CSV）不纳入 Git，已在 `.gitignore` 中排除。
