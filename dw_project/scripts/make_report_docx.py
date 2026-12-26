"""Generate the Word project report / technical documentation for the final DW project."""
import json
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / 'docs'
DOCS.mkdir(parents=True, exist_ok=True)
OUT = DOCS / 'Amazon电影数据仓库_项目报告与技术文档_V1.0.0.docx'

bench = json.loads((ROOT / 'data' / 'benchmarks' / 'benchmark_results.json').read_text(encoding='utf-8'))
gov = json.loads((ROOT / 'data' / 'governance' / 'quality_report.json').read_text(encoding='utf-8'))
prov = json.loads((ROOT / 'data' / 'governance' / 'provenance.json').read_text(encoding='utf-8'))
graph = json.loads((ROOT / 'data' / 'graph' / 'load_report.json').read_text(encoding='utf-8'))
rel = json.loads((ROOT / 'data' / 'relational' / 'build_report.json').read_text(encoding='utf-8'))
fdw = json.loads((ROOT / 'data' / 'file_dw' / 'build_report.json').read_text(encoding='utf-8'))


def set_cell_font(cell, size=9, bold=False):
    for p in cell.paragraphs:
        for r in p.runs:
            r.font.size = Pt(size)
            r.font.bold = bold
            r.font.name = '微软雅黑'
            r._element.rPr.rFonts.set(qn('w:eastAsia'), '微软雅黑')


def shade(paragraph, color='F2F2F2'):
    pPr = paragraph._p.get_or_add_pPr()
    shd = OxmlElement('w:shd')
    shd.set(qn('w:val'), 'clear'); shd.set(qn('w:color'), 'auto'); shd.set(qn('w:fill'), color)
    pPr.append(shd)


def add_code(doc, text):
    for line in text.strip('\n').splitlines():
        p = doc.add_paragraph()
        p.paragraph_format.space_after = Pt(0)
        p.paragraph_format.left_indent = Inches(0.2)
        r = p.add_run(line if line else ' ')
        r.font.name = 'Consolas'; r._element.rPr.rFonts.set(qn('w:eastAsia'), 'Consolas'); r.font.size = Pt(8.5)
        shade(p)


def add_table(doc, headers, rows, widths=None, caption=None):
    if caption:
        p = doc.add_paragraph(); r = p.add_run(caption); r.bold = True; r.font.size = Pt(10)
    t = doc.add_table(rows=1, cols=len(headers)); t.style = 'Table Grid'
    for i, h in enumerate(headers):
        t.rows[0].cells[i].text = str(h); set_cell_font(t.rows[0].cells[i], 9, True)
    for row in rows:
        cells = t.add_row().cells
        for i, v in enumerate(row):
            cells[i].text = str(v); set_cell_font(cells[i], 9)
    doc.add_paragraph()
    return t


def add_field(paragraph, instr):
    r = paragraph.add_run()
    fld = OxmlElement('w:fldChar'); fld.set(qn('w:fldCharType'), 'begin'); r._r.append(fld)
    it = OxmlElement('w:instrText'); it.set(qn('xml:space'), 'preserve'); it.text = instr; r._r.append(it)
    fld2 = OxmlElement('w:fldChar'); fld2.set(qn('w:fldCharType'), 'end'); r._r.append(fld2)


doc = Document()
style = doc.styles['Normal']; style.font.name = '微软雅黑'; style.font.size = Pt(11)
style.element.rPr.rFonts.set(qn('w:eastAsia'), '微软雅黑')
for s in ['Heading 1', 'Heading 2', 'Heading 3']:
    doc.styles[s].font.name = '微软雅黑'
    doc.styles[s].element.rPr.rFonts.set(qn('w:eastAsia'), '微软雅黑')

# cover
for _ in range(6):
    doc.add_paragraph()
p = doc.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.CENTER
r = p.add_run('Amazon 电影数据仓库大项目'); r.bold = True; r.font.size = Pt(26); r.font.color.rgb = RGBColor(0x1E, 0x3A, 0x8A)
p = doc.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.CENTER
r = p.add_run('项目报告与技术文档'); r.font.size = Pt(20)
p = doc.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.CENTER
r = p.add_run('关系型 · Spark 分布式文件型 · 图数据库 三存储模型与性能对比'); r.font.size = Pt(13)
for _ in range(6):
    doc.add_paragraph()
add_table(doc, ['项目', '内容'], [
    ['项目/Agent 名称', 'Amazon 电影评论与多源电影信息数据仓库（dw_project）'],
    ['文档名称', '项目报告与技术文档'], ['版本号', 'V1.0.0'],
    ['编制人', '黄奇（学号 2451914）'], ['编制日期', '2026-12-26'], ['所属团队', '数据存储与管理课程'],
])
doc.add_page_break()
doc.add_heading('文档修订记录', level=1)
add_table(doc, ['版本号', '修订日期', '修订内容摘要', '修订人', '审核人'], [
    ['V1.0.0', '2026-12-26', '首次发布：三存储模型、22 条查询、基准对比、数据治理、Web 界面', '黄奇', '—'],
])
doc.add_heading('目录', level=1)
p = doc.add_paragraph(); add_field(p, r'TOC \o "1-3" \h \z \u')
doc.add_paragraph('（在 Word 中右键目录选择“更新域”可刷新页码）')
doc.add_page_break()

doc.add_heading('1 项目概述', level=1)
doc.add_paragraph('本项目以 Stanford SNAP 的 Amazon movie reviews（movies.txt.gz，7,911,684 条评论、253,059 个商品、889,176 个用户，时间范围 1997-08 至 2012-10）为事实数据源，结合 UCSD 2018 Movies & TV 元数据、SNAP 2014/2006 元数据、IMDb 公开基础表以及商品页面采集快照，建立关系型数据仓库、基于 Spark 的分布式文件型数据仓库和图数据库三套存储模型；过滤 TV 类与非电影评价，抽取电影、人物、类型、版本等信息，统一 22 条数据应用查询并在三种模型上执行计时，配套数据治理体系与 Web 数据展现界面。')
doc.add_paragraph('项目复用工作区已有的 ODS 仓库（warehouse.sqlite，25.7 GB）：其中评论、商品、电影作品、人物、类型、商品-作品确认映射与第三方补充证据均已完成实体消歧与血缘登记；本项目在其上构建 DWD/DWS 星型模型，并派生 Parquet 文件仓库与 Neo4j 属性图。')

doc.add_heading('2 数据来源与数据预处理', level=1)
doc.add_heading('2.1 数据来源', level=2)
add_table(doc, ['来源', '内容', '用途'], [
    ['SNAP movies.txt.gz', '评论 7,911,684 条；商品 253,059；用户 889,176', '事实表唯一来源'],
    ['UCSD 2018 Movies & TV 元数据', '标题、年份、类型、导演、演员、版本、IMDb ID', '维度与映射证据'],
    ['SNAP 2014 / 2006 元数据、IMDb 基础表', '历史商品信息、作品标识', '补充与交叉验证'],
    ['商品页面快照 sup_page_product 6,833 条、sup_reader_product 1,520 条', '页面标题与详情', '商品维度与映射证据'],
])
doc.add_heading('2.2 预处理与实体化结果', level=2)
doc.add_paragraph('评论全量流式解析、按字段前缀抽取、保留原始文本与定位信息；评论事实表 7,911,684 行全部装载，主键唯一、评分域 1–5、年份 1997–2012。电影作品经标题、年份、导演、IMDb ID 等证据合并为 8,903 部（movie_id 独立于 ASIN）；人物 12,647 人；导演关系 9,642 对、演员关系 9,162 对、类型关系 19,595 对；商品到作品的确认映射 8,983 对（仅 match_status=confirmed）。')
doc.add_paragraph('电影关联评论：通过确认映射解析出 252,525 条评论（覆盖 8,903 部作品）的 movie_id；其余 7,659,159 条评论的 movie_id 为空（剧集、合集、演唱会、非电影或未确认商品），评论本身仍完整保留在事实表中。')
doc.add_heading('2.3 TV 与非电影过滤', level=2)
add_table(doc, ['classification', '商品数', '含义'], [
    ['movie', '10,232', '明确电影商品'], ['series', '2,858', '剧集（TV）→ 非电影'], ['concert_other', '1,450', '演唱会/音乐视频 → 非电影'],
    ['collection', '826', '合集（未验证内容）→ 非电影'], ['non_movie', '81', '书籍/游戏等非电影'], ['uncertain', '237,612', '证据不足，保留待确认，不计入电影'],
])
doc.add_paragraph('显式非电影商品 5,215 个，对应评论 107,986 条；uncertain 商品 237,612 个、评论 7,523,569 条。电影作品实体只取经确认映射的作品，宁缺毋滥。')

doc.add_heading('3 存储模型设计', level=1)
doc.add_heading('3.1 关系型数据仓库（SQLite 星型模型）', level=2)
doc.add_paragraph('文件 data/relational/dw_relational.sqlite（2.16 GB，构建 634.6 s）。维度表 5 张：dim_movie(8,903)、dim_person(12,647)、dim_genre(22)、dim_product(253,059)、dim_date(6,209)；桥表 3 张：bridge_movie_genre(19,595)、bridge_movie_person(18,804)、bridge_product_movie(8,983)；事实表 fact_review(7,911,684)。二级索引 11 个并执行 ANALYZE。')
add_code(doc, '''fact_review(review_id PK, product_id, movie_id NULL, reviewer_id, score, review_date_key,
            helpful_votes, total_votes, review_year, review_quarter, review_month, weekday)''')
doc.add_heading('3.2 Spark 分布式文件型数据仓库（Parquet）', level=2)
doc.add_paragraph('Parquet 仓库位于 data/file_dw/warehouse（Hive 风格目录，24 个文件，636 MB，snappy 压缩）。fact_review 按 review_year 分区（1997–2012 共 16 个目录），维表与桥表为单文件数据集。Spark 3.5.5 以 local[4] 运行，driver 4 GB，shuffle 分区 16。')
doc.add_heading('3.3 图数据库（Neo4j 4.4.40 Community）', level=2)
doc.add_paragraph(f"Neo4j 服务 bolt://127.0.0.1:7687，装载耗时 {graph['total_seconds']} s。节点：Movie 8,903、Person 12,647、Genre 22、Product 253,059、Review 252,525。关系：HAS_REVIEW 252,525、DIRECTED 9,642、ACTED_IN 9,162、HAS_GENRE 19,595、EDITION_OF 8,983。")
add_table(doc, ['图模式', '说明'], [
    ['(:Movie)-[:HAS_REVIEW]->(:Review)', '每部电影的评论节点（score/review_year/review_quarter/review_month/weekday）'],
    ['(:Person)-[:DIRECTED]->(:Movie)', '导演关系'], ['(:Person)-[:ACTED_IN]->(:Movie)', '演员（cast）关系'],
    ['(:Movie)-[:HAS_GENRE]->(:Genre)', '类型关系'], ['(:Product)-[:EDITION_OF]->(:Movie)', '商品版本映射（confirmed）'],
])

doc.add_heading('4 查询目录与数据应用', level=1)
doc.add_paragraph('统一查询目录 dwlib/queries.py 定义 22 条查询，每条给出 SQLite SQL、Spark SQL、Cypher 三种实现与参数默认值；三端结果按排序逐行比较（数值容差 0.001），22/22 完全一致。')
add_table(doc, ['类别', '查询'], [
    ['时间', 'Q01 某年上映电影数；Q12 各年电影评论数；Q13 某年各季度评论数；Q14 某年某月评论数；Q15 某星期几评论数；Q22 各上映年份电影数'],
    ['名称', 'Q02 片名关键字查电影及版本数'], ['导演/演员', 'Q03 某导演执导数；Q04 某演员参演数；Q06 执导最多导演 Top10；Q07 参演最多演员 Top10'],
    ['合作关系', 'Q08 导演-演员合作 Top10；Q09 演员-演员合作 Top10'], ['类型', 'Q05 某类型电影数；Q18 各类型电影数排行'],
    ['用户评价', 'Q10 平均分≥3 且评论数≥5 Top10；Q11 评论最多 Top10；Q16 正面评价（≥4）最多 Top10；Q21 评分分布'],
    ['组合', 'Q17 类型 + 年份区间统计'], ['溯源', 'Q19 商品分类分布；Q20 哈利波特系列及版本数'],
])

doc.add_heading('5 三存储模型性能对比', level=1)
doc.add_paragraph(f"方法：每条查询在每个后端先预热 {bench['warmups']} 次（丢弃），再计时 {bench['repeats']} 次取中位数（毫秒）。环境：SQLite 单进程星型模型；Spark 3.5.5 local[4] + Parquet；Neo4j 4.4.40 Community（heap 2 GB）。")
rows = []
for e in bench['results']:
    rows.append([e['id'], e['title'], e['category'], e['backends']['sqlite']['median_ms'], e['backends']['spark']['median_ms'], e['backends']['neo4j']['median_ms'], e['backends']['sqlite']['rows'], '✔' if e['consistent'] else '✘'])
add_table(doc, ['ID', '查询', '类别', 'SQLite(ms)', 'Spark(ms)', 'Neo4j(ms)', '行数', '一致'], rows, caption='表 5-1 各查询三后端中位耗时')
import statistics
tot = {b: round(sum(e['backends'][b]['median_ms'] for e in bench['results']), 1) for b in ('sqlite', 'spark', 'neo4j')}
med = {b: round(statistics.median([e['backends'][b]['median_ms'] for e in bench['results']]), 2) for b in ('sqlite', 'spark', 'neo4j')}
add_table(doc, ['指标', 'SQLite', 'Spark + Parquet', 'Neo4j'], [
    ['22 条查询中位耗时之和 (ms)', tot['sqlite'], tot['spark'], tot['neo4j']],
    ['中位数的中位数 (ms)', med['sqlite'], med['spark'], med['neo4j']],
    ['最快查询数', sum(1 for e in bench['results'] if e['backends']['sqlite']['median_ms'] == min(e['backends'][b]['median_ms'] for b in ('sqlite', 'spark', 'neo4j'))),
     sum(1 for e in bench['results'] if e['backends']['spark']['median_ms'] == min(e['backends'][b]['median_ms'] for b in ('sqlite', 'spark', 'neo4j'))),
     sum(1 for e in bench['results'] if e['backends']['neo4j']['median_ms'] == min(e['backends'][b]['median_ms'] for b in ('sqlite', 'spark', 'neo4j')))],
], caption='表 5-2 汇总')
doc.add_paragraph('结论：SQLite 在点查与小聚合上最快（0.08–27 ms，14 条最快）；Neo4j 在跨 252,525 条评论的聚合查询上最快（92–535 ms，8 条最快），总耗时最低；Spark 本地伪分布式有 JVM/调度固定开销（138–3,013 ms），单机下无优势，其优势需在多节点/更大数据量时体现。SQLite 最慢的 Q12（约 10.5 s）是 7.9M 行按年分组过滤 movie_id 所致，Q21 约 5.1 s。')
doc.add_picture(str(ROOT / 'reports' / 'figures' / 'benchmark_all_queries.png'), width=Inches(6.4))
doc.add_paragraph('图 5-1 22 条查询三后端中位耗时（对数刻度）')
doc.add_picture(str(ROOT / 'reports' / 'figures' / 'benchmark_category_avg.png'), width=Inches(5.6))
doc.add_paragraph('图 5-2 按类别平均耗时')

doc.add_heading('6 数据治理体系', level=1)
doc.add_paragraph(f"质量规则 {gov['checks_total']} 条，通过 {gov['checks_passed']} 条：完整性（评论数/用户数与官方统计对账、姓名非空兜底）、唯一性（主键唯一、71 组同名人物保留独立 ID）、参照完整性（事实与桥表 0 孤儿）、有效性（评分 1–5、年份 1997–2012、星期 0–6、日期键范围）、一致性（上映日期仅年份精度、映射仅 confirmed）。")
add_table(doc, ['编号', '规则', '维度', '实际', '结果'], [[c['id'], c['name'], c['dimension'], c['actual'], 'PASS' if c['passed'] else 'FAIL'] for c in gov['checks']], caption='表 6-1 质量规则执行结果')
doc.add_paragraph('元数据目录（9 张 DW 表的层、粒度、行数、说明）与数据血缘（21 个节点、34 条边：ODS → DWD/DWS → Parquet/Neo4j → 查询目录 → Web）分别见 data/governance/metadata_catalog.json 与 lineage.json。')
doc.add_heading('6.1 治理发现的问题', level=2)
doc.add_paragraph('（1）release_date 全空：上映日期仅年份精度，月度/季度/星期统计改用评论时间口径，不虚构月日；（2）演员名单稀疏：8,856/8,903 部电影只有 1 名 cast，演员-演员合作对（Q09）覆盖很窄；（3）71 组同名人物，按 person_id 区分，不做姓名合并；（4）106 个人物缺少 canonical_name，维度以 person_id 兜底；（5）uncertain 商品 237,612 个（93.9%）未计入电影。')
doc.add_heading('6.2 溯源查询答案', level=2)
nm = prov['non_movie']; hp = prov['harry_potter']
doc.add_paragraph(f"非电影数据：显式非电影商品 {nm['explicit_non_movie_products']:,} 个，对应评论 {nm['explicit_non_movie_reviews']:,} 条；另有 uncertain 237,612 个商品、7,523,569 条评论保留待确认。")
doc.add_paragraph(f"哈利波特系列：在已确认电影实体中找到 {hp['movie_count']} 部（Prisoner of Azkaban 2004、Order of the Phoenix 2007、Half-Blood Prince 2009、Deathly Hallows Part 1 2010），确认映射商品版本 {hp['product_count']} 个，评论 {hp['reviews']:,} 条，UCSD 2018 元数据记录 {hp['metadata_product_rows']} 条；这些商品的实时页面快照 sup_page_product / sup_reader_product 均为 {hp['page_snapshots_for_mapped_products']} / {hp['reader_snapshots_for_mapped_products']}。")
doc.add_paragraph('页面快照中标题含 Harry Potter 的商品有 4 个：0790767325（魔法石 VHS）、079076735X（魔法石 DVD 宽屏特别版）、5550130718（魔法石 VHS USA）为第一部《魔法石》的 3 个不同网页，以及 B0009PRU6S（火焰杯）。这 4 个商品均无 product_movie 确认映射（0 行），因此未合并进电影实体，仅作为页面证据保留。')

doc.add_heading('7 Web 数据展现界面', level=1)
doc.add_paragraph('Flask 应用 web/app.py，模板 web/templates/index.html。启动后访问 http://127.0.0.1:5050。页面包含：概览（KPI 与架构）、查询工作台（选查询/参数/后端 → 三端执行，显示毫秒数值、SVG 柱状图、结果表、历史）、性能对比（22 条基准对数柱状图、类别平均、明细表）、数据治理（质量规则/元数据目录/血缘）、溯源查询。')
doc.add_paragraph('API：GET /api/overview、GET /api/queries、POST /api/run、GET /api/benchmark、GET /api/governance、GET /api/history。实测 Q01：SQLite 0.26 ms、Neo4j 29.89 ms、Spark 3,137 ms，三端均返回 507；Q11 三端首行均为 Harry Potter and the Half-Blood Prince（1484 条，平均 3.737）。')

doc.add_heading('8 技术选型论证', level=1)
add_table(doc, ['领域', '选择', '备选', '理由'], [
    ['关系型 DW', 'SQLite 星型模型', 'openGauss / MySQL / PostgreSQL', '单机零运维、文件即库，已有 ODS 为 SQLite；openGauss 需独立服务端安装，本机未部署。'],
    ['分布式文件型', 'Spark 3.5.5 + Parquet', 'Hive on HDFS / DuckDB', 'Spark SQL 与 Parquet 生态成熟、单机可运行；Hive 需 Hadoop 集群，单机课程环境过重。'],
    ['图数据库', 'Neo4j 4.4 Community', 'Kuzu / NetworkX', 'Cypher 声明式查询、属性图模型标准；Kuzu 生态较小；NetworkX 非数据库。'],
    ['图查询驱动', 'neo4j Python 6.4.1', 'HTTP API', '官方驱动连接 Bolt，兼容 4.4 服务端，参数化查询安全。'],
    ['Web 框架', 'Flask 3.1', 'FastAPI / Streamlit', '轻量、模板与 API 同进程，前端零构建、图表用内联 SVG 不依赖外网 CDN。'],
])

doc.add_heading('9 常见问题与解决方案', level=1)
doc.add_paragraph('Q1 Spark 启动报 ClassNotFoundException SparkSubmit：venv 位于含中文的路径，JVM 参数编码错乱；解决：在纯 ASCII 路径 D:\\datasets\\dw_venv 建立运行环境（复制 pyspark/py4j，安装 flask/neo4j），TEMP 指向 D:\\datasets\\dw_tmp。')
doc.add_paragraph('Q2 Spark 读 Parquet 报 UnsatisfiedLinkError NativeIO.Windows.access0：缺少 Hadoop winutils；解决：下载 winutils.exe/hadoop.dll 到 D:\\datasets\\dw_hadoop\\bin，设置 HADOOP_HOME 与 -Dhadoop.home.dir（正斜杠）。')
doc.add_paragraph('Q3 Spark 读含中文路径失败：将 Parquet 镜像到 D:\\datasets\\dw_parquet\\warehouse 后读取。')
doc.add_paragraph('Q4 SQLite 报 unable to open database file：TEMP 目录受限导致临时文件失败；连接后执行 PRAGMA temp_store=MEMORY。')
doc.add_paragraph('Q5 25GB ODS（WAL 模式）在 Python 3.12 uv 环境打不开：改用主环境 Python 3.13 的 sqlite3。')
doc.add_paragraph('Q6 PySpark 安装失败（构建 wheel 写缓存被拒）：使用 --no-cache-dir 与清华镜像。')
doc.add_paragraph('Q7 Neo4j 4.4 需要 Java 11：使用已有 Temurin 11 JRE，设置 JAVA_HOME；本地关闭认证便于基准。')

doc.add_heading('10 人工操作步骤', level=1)
for i, s in enumerate([
    '准备 Python 3.12（uv）与主环境 Python 3.13；创建 dw_project\\.venv 并安装 duckdb、flask、matplotlib、neo4j、pandas、pyarrow、pyspark==3.5.5（--no-cache-dir，清华镜像）。',
    '在 D:\\datasets\\dw_venv 创建 ASCII 路径环境，复制 pyspark、py4j，安装 flask、neo4j。',
    '设置 JAVA_HOME 为 Temurin 11 JRE；下载 winutils.exe、hadoop.dll 到 D:\\datasets\\dw_hadoop\\bin；创建 D:\\datasets\\dw_tmp。',
    '运行 dw_project\\scripts\\build_relational.py 生成关系型星型模型（约 10 分钟）。',
    '运行 dw_project\\scripts\\build_file_dw.py 导出 Parquet，并镜像到 D:\\datasets\\dw_parquet\\warehouse。',
    '解压 Neo4j 到 dw_project\\tools\\neo4j，修改 conf/neo4j.conf（heap 1–2 GB、auth_enabled=false），用 JAVA_HOME 启动 console 模式，运行 load_graph.py。',
    '运行 check_queries.py、check_cypher.py、spark_check.py 验证 22 条查询三端一致。',
    '运行 benchmark.py 与 make_charts.py 生成性能数据与图表。',
    '用主环境 Python 运行 governance.py 生成质量报告、元数据目录、血缘与溯源答案。',
    '启动 web/app.py，在浏览器 http://127.0.0.1:5050 查看并执行查询。',
], 1):
    doc.add_paragraph(f'{i}. {s}')

doc.add_heading('11 初学者补充知识', level=1)
doc.add_paragraph('数据仓库分层：ODS 贴源层保留原始数据；DWD 明细层做清洗与维度建模；DWS 汇总层存事实与聚合；ADS 应用层服务查询与展示。星型模型由事实表（度量+外键）与维度表组成；桥表解决多对多关系。')
doc.add_paragraph('Parquet 是列式存储格式，压缩率高、按列扫描快，常配合分区（如按年份目录）实现分区裁剪；Spark SQL 是分布式内存计算引擎，适合大数据的批处理与即席查询。')
doc.add_paragraph('Neo4j 是原生图数据库，用节点与关系建模多跳查询（如“经常合作的导演与演员”），Cypher 是它的声明式查询语言。数据治理包括质量规则、元数据管理、血缘追踪与问题台账，是保证数据可信与可追溯的基础。')
doc.add_paragraph('推荐资料：SNAP Amazon reviews 数据集页面；UCSD Amazon Review Data 页面；IMDb Non-Commercial Datasets；Spark SQL 官方文档；Neo4j Cypher 手册；《数据仓库工具箱》（Kimball）。建议学习路线：SQL 基础 → 维度建模 → Spark SQL → Cypher → 数据治理，约 3–4 周。')

doc.add_heading('附录 A 术语表', level=1)
add_table(doc, ['术语', '解释'], [['ASIN', 'Amazon 商品唯一标识'], ['movie_id', '本项目为电影作品分配的实体 ID，不等同于 ASIN'],
                                     ['fact_review', '评论事实表，粒度一条评论'], ['confirmed 映射', '经标题/年份/导演/IMDb 等证据确认的商品-作品关系'],
                                     ['review_quarter', '评论时间的季度，由 review_time_utc 派生'], ['HAS_REVIEW', 'Neo4j 中电影到评论节点的关系']])

doc.save(OUT)
print('saved', OUT, OUT.stat().st_size)
