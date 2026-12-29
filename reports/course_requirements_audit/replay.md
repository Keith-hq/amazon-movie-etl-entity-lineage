# Amazon 电影数据仓库复现步骤

从工作区根目录运行。提交包中的代码以「项目代码」为根目录。源数据、历史数据库、第三方补充包和地址按下列路径挂载。大文件继续留在本地。

## 输入和运行环境

| 输入 | 本机路径 |
|---|---|
| SNAP 原始 gzip 与 IMDb 基础表 | `D:/datasets/amazon-movie-etl-entity-lineage/raw` |
| 早期全量 ETL 原始层数据库 | `D:/datasets/amazon-movie-etl-entity-lineage/warehouse.sqlite` |
| 同学的电影、人物与商品证据 SQLite | `dw_project/data/supplement/classmate_20261226/classmate_supplement_20261226.sqlite` |
| 同学的字段断言、选择等导出 | `D:/datasets/classmate_bundle_20261226/data/exports/full_exports` |
| 期末修正前的关系仓库 | `dw_project/data/relational_v2/dw_relational.sqlite` |

旧层可按主仓库 README 的 SNAP 流式导入和 Pentaho J00 流程恢复。原始输入的版本、校验值和旧层的全量续跑见 `reports/closure_20261107`。PDI 9.4 实际执行证据和合成夹具的边界见 `pdi_runtime.json`。复核快照沿用旧关系维表和原始评论 ID。

Python 运行环境应具备 SQLite 支持。Parquet、Spark 和图加载使用 ASCII 路径 Python 环境及 Java 11。本机环境为 `D:/datasets/dw_venv`，安装 PySpark 3.5.5、PyArrow 19.0.1、Neo4j Python Driver 和 Flask。Spark 在本机使用 `local[4]` 及 `D:/datasets/dw_hadoop` 的 Windows Hadoop 辅助组件。图数据库使用 Neo4j 4.4.40 Community 的专用实例，Bolt 只绑定回环地址。

## 执行修正链与核验

```powershell
$release = 'dw_project/data/course_v3/verified'
$dataStage = 'dw_project/data/course_v3'
$dwPython = 'D:/datasets/dw_venv/Scripts/python.exe'

# 如旧关系快照缺失，先用旧层和补充包构建。该命令针对原先的 v2 目录。
./.venv/Scripts/python.exe dw_project/scripts/build_relational_v2.py

# 目录分类、版本交叉核对、第一部哈利波特三个快照复核。
./.venv/Scripts/python.exe dw_project/scripts/reconcile_catalog.py --output "$dataStage/catalog.sqlite"
./.venv/Scripts/python.exe dw_project/scripts/reconcile_review_editions.py --catalog "$dataStage/catalog.sqlite" --output "$dataStage/catalog_all_eligible.sqlite" --limit 253059
./.venv/Scripts/python.exe dw_project/scripts/verify_first_film_provenance.py --catalog "$dataStage/catalog_all_eligible.sqlite" --output "$dataStage/catalog_final.sqlite"
./.venv/Scripts/python.exe dw_project/scripts/build_course_snapshot.py --catalog "$dataStage/catalog_final.sqlite" --output "$release/dw_relational.sqlite"

# 从同一核验快照派生两端。图装载拒绝向已有数据的实例写入。
& $dwPython dw_project/scripts/build_file_dw.py --rel "$release/dw_relational.sqlite" --out 'D:/datasets/dw_parquet_course_v3/warehouse' --report "$release/file_build.json"
& $dwPython dw_project/scripts/load_graph.py --rel "$release/dw_relational.sqlite" --uri 'bolt://127.0.0.1:17687' --report "$release/graph_build.json"
./.venv/Scripts/python.exe dw_project/scripts/governance.py --rel "$release/dw_relational.sqlite" --out "$release/governance"

# 三端的连接全部指向本轮快照。
$env:DW_REL_DB = (Resolve-Path "$release/dw_relational.sqlite").Path
$env:DW_PARQUET = 'D:/datasets/dw_parquet_course_v3/warehouse'
$env:DW_NEO4J_URI = 'bolt://127.0.0.1:17687'
& $dwPython dw_project/scripts/benchmark.py --repeats 3 --warmups 1 --out "$release/benchmarks" --figures "$release/figures"
& $dwPython dw_project/scripts/benchmark_optimizations.py --out "$release/benchmarks/optimization_ablation.json"
& $dwPython dw_project/web/app.py
```

大文件构建在独立的新路径上进行。若要重跑，指定新的快照目录和空图实例。网址 `http://127.0.0.1:5000/#prov` 的证据查询通过 ASIN 与稳定评论 ID 回查原始层。发布前核对 SQLite、Parquet、Neo4j 行数和逐题对比结果，再把 `dw_project/data/active_release.json` 指向这一组审计通过的路径。
