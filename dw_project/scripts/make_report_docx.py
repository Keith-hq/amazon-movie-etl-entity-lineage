"""Generate the Word project report / technical documentation V2.0.0 (classmate supplement upgrade)."""
import json
import statistics
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / 'docs'
DOCS.mkdir(parents=True, exist_ok=True)
OUT = DOCS / 'Amazon电影数据仓库_项目报告与技术文档_V2.0.0.docx'

bench = json.loads((ROOT / 'data' / 'benchmarks' / 'benchmark_results.json').read_text(encoding='utf-8'))
bench_v1 = json.loads((ROOT / 'data' / 'benchmarks' / 'benchmark_results_v1.json').read_text(encoding='utf-8'))
gov = json.loads((ROOT / 'data' / 'governance' / 'quality_report.json').read_text(encoding='utf-8'))
prov = json.loads((ROOT / 'data' / 'governance' / 'provenance.json').read_text(encoding='utf-8'))
graph = json.loads((ROOT / 'data' / 'graph_v2' / 'load_report.json').read_text(encoding='utf-8'))
rel = json.loads((ROOT / 'data' / 'relational_v2' / 'build_report.json').read_text(encoding='utf-8'))
fdw = json.loads((ROOT / 'data' / 'file_dw_v2' / 'build_report.json').read_text(encoding='utf-8'))
cov = json.loads(Path('D:/数据存储与管理/reports/page_acquisition_20261224/coverage.json').read_text(encoding='utf-8'))


def set_cell_font(cell, size=9, bold=False):
    for p in cell.paragraphs:
        for r in p.runs:
            r.font.size = Pt(size); r.font.bold = bold; r.font.name = '微软雅黑'
            r._element.rPr.rFonts.set(qn('w:eastAsia'), '微软雅黑')


def shade(paragraph, color='F2F2F2'):
    pPr = paragraph._p.get_or_add_pPr()
    shd = OxmlElement('w:shd'); shd.set(qn('w:val'), 'clear'); shd.set(qn('w:color'), 'auto'); shd.set(qn('w:fill'), color)
    pPr.append(shd)


def add_code(doc, text):
    for line in text.strip('\n').splitlines():
        p = doc.add_paragraph(); p.paragraph_format.space_after = Pt(0); p.paragraph_format.left_indent = Inches(0.2)
        r = p.add_run(line if line else ' '); r.font.name = 'Consolas'
        r._element.rPr.rFonts.set(qn('w:eastAsia'), 'Consolas'); r.font.size = Pt(8.5); shade(p)


def add_table(doc, headers, rows, caption=None):
    if caption:
        p = doc.add_paragraph(); r = p.add_run(caption); r.bold = True; r.font.size = Pt(10)
    t = doc.add_table(rows=1, cols=len(headers)); t.style = 'Table Grid'
    for i, h in enumerate(headers):
        t.rows[0].cells[i].text = str(h); set_cell_font(t.rows[0].cells[i], 9, True)
    for row in rows:
        cells = t.add_row().cells
        for i, v in enumerate(row):
            cells[i].text = str(v); set_cell_font(cells[i], 9)
    doc.add_paragraph(); return t


def add_field(paragraph, instr):
    r = paragraph.add_run()
    fld = OxmlElement('w:fldChar'); fld.set(qn('w:fldCharType'), 'begin'); r._r.append(fld)
    it = OxmlElement('w:instrText'); it.set(qn('xml:space'), 'preserve'); it.text = instr; r._r.append(it)
    fld2 = OxmlElement('w:fldChar'); fld2.set(qn('w:fldCharType'), 'end'); r._r.append(fld2)


doc = Document()
style = doc.styles['Normal']; style.font.name = '微软雅黑'; style.font.size = Pt(11)
style.element.rPr.rFonts.set(qn('w:eastAsia'), '微软雅黑')
for s in ['Heading 1', 'Heading 2', 'Heading 3']:
    doc.styles[s].font.name = '微软雅黑'; doc.styles[s].element.rPr.rFonts.set(qn('w:eastAsia'), '微软雅黑')

for _ in range(6):
    doc.add_paragraph()
p = doc.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.CENTER
r = p.add_run('Amazon 电影数据仓库大项目'); r.bold = True; r.font.size = Pt(26); r.font.color.rgb = RGBColor(0x1E, 0x3A, 0x8A)
p = doc.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.CENTER; r = p.add_run('项目报告与技术文档（V2：同学补充数据升级版）'); r.font.size = Pt(16)
p = doc.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.CENTER
r = p.add_run('关系型 · Spark 分布式文件型 · 图数据库 三存储模型与性能对比'); r.font.size = Pt(13)
for _ in range(6):
    doc.add_paragraph()
add_table(doc, ['项目', '内容'], [
    ['项目/Agent 名称', 'Amazon 电影评论与多源电影信息数据仓库（dw_project，v2）'], ['文档名称', '项目报告与技术文档'], ['版本号', 'V2.0.0'],
    ['编制人', '黄奇（学号 2451914）'], ['编制日期', '2026-12-26'], ['所属团队', '数据存储与管理课程']])
doc.add_page_break()
doc.add_heading('文档修订记录', level=1)
add_table(doc, ['版本号', '修订日期', '修订内容摘要', '修订人', '审核人'], [
    ['V1.0.0', '2026-12-26', '首次发布：三存储模型（v1 实体：8,903 电影 / 12,647 人物）、22 条查询、基准、治理、Web', '黄奇', '—'],
    ['V2.0.0', '2026-12-26', '并入同学补充数据（IMDb 锚定实体模型 + Kaggle/UCSD 全量目录证据）：重建三存储模型（18,619 电影 / 103,729 人物 / 456,129 电影评论）、查询增加 ID 列消歧、重跑基准与治理（24 条规则）、覆盖率 86.21%', '黄奇', '—'],
])
doc.add_heading('目录', level=1)
p = doc.add_paragraph(); add_field(p, r'TOC \o "1-3" \h \z \u')
doc.add_paragraph('（在 Word 中右键目录选择“更新域”可刷新页码）')
doc.add_page_break()

doc.add_heading('1 项目概述', level=1)
doc.add_paragraph('本项目以 Stanford SNAP Amazon movie reviews（movies.txt.gz，7,911,684 条评论、253,059 个商品、889,176 个用户，1997-08 至 2012-10）为事实数据源，结合第三方元数据与商品页面证据，建立关系型数据仓库、基于 Spark 的分布式文件型数据仓库和图数据库三套存储模型，统一 22 条数据应用查询并对比执行时间，配套数据治理体系与 Web 展现界面。')
doc.add_paragraph('V2 升级：并入同学数据包（E:\\AmazonMovieETL_full_data_bundle_2026-12-26.zip，44.2 GB）中的 IMDb 锚定实体模型（18,619 部电影、103,729 位人物、204,233 条演职员关系、18,625 条上映信息、28 个类型、19,038 个商品-作品确认映射、253,059 个商品版本分类）、字段断言/选择导出（电影标题、人物姓名），以及 Kaggle 三个 Video 评论表与 UCSD/SNAP 全量商品元数据，重建 v2 三存储模型并重跑全部查询、基准与治理。')

doc.add_heading('2 数据来源与预处理', level=1)
doc.add_heading('2.1 数据来源（v2）', level=2)
add_table(doc, ['来源', '内容', '用途'], [
    ['SNAP movies.txt.gz', '评论 7,911,684；商品 253,059；用户 889,176', '事实表唯一来源（v1/v2 相同）'],
    ['同学 cm_* 导出（IMDb 锚定）', '电影 18,619、人物 103,729、movie_person 204,233、movie_genre 40,090、movie_release 18,625、product_movie 19,038 confirmed、product_edition 253,059、person_alias 103,905、external_entity_id 122,348', 'v2 维度与桥表'],
    ['同学 field_assertion / field_selection', '电影 title/original_title/title_type、人物 name_raw', '维度名称字段'],
    ['Kaggle 三表（Video / Video_DVD / Digital_Video_Download）', '9,427,621 行评论、540,227 个 ASIN、全部带 product_title', '目录证据（ODS sup_kaggle_product，清单内 206,331）'],
    ['UCSD/SNAP 全量 metadata.json.gz', '9,430,088 行；命中清单 126,171（标题 76,543、描述 109,133、类目 119,308、价格 102,921、品牌 27,259）', '目录证据（ODS sup_ucsd_all_product）'],
    ['本项目页面采集（v1）', 'sup_page_product 6,833 + sup_reader_product 1,520', '页面级证据（同学官方页面成功采集为 0）'],
])
doc.add_heading('2.2 预处理与实体化结果（v2）', level=2)
doc.add_paragraph('评论全量 7,911,684 行装载，主键唯一、评分域 1–5、年份 1997–2012、用户 889,176。电影维度改用同学 IMDb 锚定模型：18,619 部（movie_id = imdb:tt…，title/original_title/title_type/release_year 全部有值，release_date 全空、release_precision=year）；人物 103,729 位（imdb:nm…，姓名全部有值）；类型 28 类；电影-类型 40,076 对；电影-人物 198,065 对（actor→cast 163,647、director 24,739、other 9,679）；商品-作品确认映射 19,038 个商品（single_film_edition 18,230、film_series_member 808；每个商品唯一映射一部作品）。')
doc.add_paragraph('电影关联评论：经新映射解析，fact_review 中 movie_id 非空的有 456,129 条（v1 为 252,525 条，+80.6%），其余 7,455,555 条保留在事实表中 movie_id 为空。')
doc.add_heading('2.3 TV 与非电影过滤（统一词表）', level=2)
add_table(doc, ['classification（统一）', '商品数', '同学原词表'], [
    ['movie', '18,536', 'movie'], ['series', '3,145', 'television_series'], ['non_movie', '2,035', 'non_movie'],
    ['collection', '992', 'compilation'], ['concert_other', '67', 'concert_or_other'], ['uncertain', '228,284', 'pending'],
])
doc.add_paragraph('显式非电影商品 6,239 个（series 3,145 + non_movie 2,035 + collection 992 + concert_other 67），对应评论 149,267 条；uncertain 228,284 个商品保留待确认，不计入电影。')
doc.add_heading('2.4 覆盖率（来源证据）', level=2)
doc.add_paragraph(f"新增两张目录证据表后：sup_kaggle_product 206,331（清单内）、sup_ucsd_all_product 126,171；覆盖商品并集 {cov['covered_union']:,} / {cov['total_products']:,}（{cov['covered_union']/cov['total_products']*100:.2f}%），缺失 {cov['uncovered_products']:,}（v1 为 203,888 / 80.57% / 49,171）。其中 Kaggle 为我原缺失商品新增 14,024 个标题，UCSD 全量元数据再补 246 个。")

doc.add_heading('3 存储模型设计（v2）', level=1)
doc.add_heading('3.1 关系型数据仓库（SQLite 星型模型）', level=2)
doc.add_paragraph(f"文件 data/relational_v2/dw_relational.sqlite（{rel['db_bytes']/1e9:.2f} GB，构建 {rel['total_seconds']:.0f} s）。维度：dim_movie(18,619)、dim_person(103,729)、dim_genre(28)、dim_product(253,059)、dim_date(6,209)；桥表：bridge_movie_genre(40,076)、bridge_movie_person(198,065)、bridge_product_movie(19,038)；事实：fact_review(7,911,684，其中 movie_id 非空 456,129)。二级索引 11 个并执行 ANALYZE。")
add_code(doc, '''dim_movie(movie_id PK, title, original_title, release_year, release_date, release_precision, imdb_id, quality_status, title_type)
dim_person(person_id PK, canonical_name, external_id)
dim_product(product_id PK, classification, classification_raw, crawl_status)
bridge_movie_person(movie_id, person_id, role, billing_order)      -- role: cast / director / other
bridge_product_movie(product_id, movie_id, relation_type, match_status)  -- confirmed only
fact_review(review_id PK, product_id, movie_id NULL, reviewer_id, score, review_date_key, helpful_votes, total_votes, review_year, review_quarter, review_month, weekday)''')
doc.add_heading('3.2 Spark 分布式文件型数据仓库（Parquet）', level=2)
doc.add_paragraph(f"data/file_dw_v2/warehouse：Hive 风格目录，{fdw['files']} 个 Parquet 文件、{fdw['bytes']/1e6:.0f} MB（snappy），导出 {fdw['total_seconds']:.0f} s。fact_review 按 review_year 分区（1997–2012 共 16 个目录）。Spark 3.5.5 local[4]，driver 4 GB，shuffle 16；运行时从 ASCII 镜像 D:/datasets/dw_parquet_v2/warehouse 读取。")
doc.add_heading('3.3 图数据库（Neo4j 4.4.40 Community）', level=2)
doc.add_paragraph(f"Neo4j bolt://127.0.0.1:7687，装载 {graph['total_seconds']} s。节点：Movie 18,619、Person 103,729、Genre 28、Product 253,059、Review 456,129；关系：HAS_REVIEW 456,129、DIRECTED 24,739、ACTED_IN 163,647、HAS_GENRE 40,076、EDITION_OF 19,038。")
add_table(doc, ['图模式', '说明'], [
    ['(:Movie)-[:HAS_REVIEW]->(:Review)', '每部电影的评论节点（score/review_year/review_quarter/review_month/weekday）；Movie 节点带 review_count、avg_score 预聚合'],
    ['(:Person)-[:DIRECTED]->(:Movie)', '导演关系 24,739'], ['(:Person)-[:ACTED_IN]->(:Movie)', '演员关系 163,647'],
    ['(:Movie)-[:HAS_GENRE]->(:Genre)', '类型关系 40,076'], ['(:Product)-[:EDITION_OF]->(:Movie)', '商品版本映射 19,038'],
])

doc.add_heading('4 查询目录与数据应用', level=1)
doc.add_paragraph('统一查询目录 dwlib/queries.py 定义 22 条查询，每条给出 SQLite SQL、Spark SQL、Cypher 三种实现与默认参数。v2 对涉及人物/作品身份的查询（Q02、Q06–Q11、Q16、Q20）在结果中增加 movie_id / person_id 列并把 ID 加入排序稳定键，避免同名人物（如两位同名演员）或同名电影被错误合并；三端结果按排序逐行比较（数值容差 0.001），22/22 完全一致。')
add_table(doc, ['类别', '查询（v2 默认参数示例结果）'], [
    ['时间', 'Q01 某年上映电影数（2008→869）；Q12 各年电影评论数；Q13 某年各季度评论数（2008 Q1→11,002）；Q14 某年某月（2008-06→3,198）；Q15 某星期几（周二→67,055）；Q22 各上映年份电影数'],
    ['名称', 'Q02 片名关键字查电影及版本数（Harry Potter→5 部）'],
    ['导演/演员', 'Q03 某导演执导数（Sam Newfield→24）；Q04 某演员参演数（Amitabh Bachchan→30）；Q06 执导最多导演 Top10（Joseph Kane 30）；Q07 参演最多演员 Top10（Eric Roberts 49、Christopher Lee 47）'],
    ['合作关系', 'Q08 导演-演员合作 Top10（Joseph Kane–Roy Rogers 15）；Q09 演员-演员合作 Top10（Roy Rogers–Trigger 21）'],
    ['类型', 'Q05 某类型电影数（Action→2,819）；Q18 各类型排行（Drama 9,315、Comedy 5,228）'],
    ['用户评价', 'Q10 平均分≥3 且评论数≥5 Top10（Looking for Ms. Locklear 5.0/32）；Q11 评论最多 Top10（Planet of the Apes 1,888/4.394）；Q16 正面评价（≥4）最多 Top10（Planet of the Apes 1,612）；Q21 评分分布（1 星 43,531、2 星 31,072…）'],
    ['组合', 'Q17 类型 + 年份区间（Drama 2000–2010：3,390 部 / 108,128 条评论 / 3.895）'],
    ['溯源', 'Q19 商品分类分布；Q20 哈利波特系列及版本数'],
])

doc.add_heading('5 三存储模型性能对比（v2）', level=1)
doc.add_paragraph(f"方法：每条查询在每个后端先预热 {bench['warmups']} 次（丢弃），再计时 {bench['repeats']} 次取中位数（毫秒）。环境：SQLite 单进程星型模型（2.20 GB）；Spark 3.5.5 local[4] + Parquet（640 MB）；Neo4j 4.4.40 Community（heap 2 GB）。")
rows = []
for e in bench['results']:
    rows.append([e['id'], e['title'], e['category'], e['backends']['sqlite']['median_ms'], e['backends']['spark']['median_ms'], e['backends']['neo4j']['median_ms'], e['backends']['sqlite']['rows'], '✔' if e['consistent'] else '✘'])
add_table(doc, ['ID', '查询', '类别', 'SQLite(ms)', 'Spark(ms)', 'Neo4j(ms)', '行数', '一致'], rows, caption='表 5-1 v2 各查询三后端中位耗时')

def summary(b):
    res = b['results']
    keys = ('sqlite', 'spark', 'neo4j')
    tot = {k: round(sum(e['backends'][k]['median_ms'] for e in res), 1) for k in keys}
    med = {k: round(statistics.median([e['backends'][k]['median_ms'] for e in res]), 2) for k in keys}
    fast = {k: sum(1 for e in res if e['backends'][k]['median_ms'] == min(e['backends'][j]['median_ms'] for j in keys)) for k in keys}
    return {'tot': tot, 'med': med, 'fast': fast}
s2 = summary(bench); s1 = summary(bench_v1)
add_table(doc, ['指标', 'SQLite', 'Spark + Parquet', 'Neo4j'], [
    ['v2 中位耗时之和 (ms)', s2['tot']['sqlite'], s2['tot']['spark'], s2['tot']['neo4j']],
    ['v2 中位数的中位数 (ms)', s2['med']['sqlite'], s2['med']['spark'], s2['med']['neo4j']],
    ['v2 最快查询数（22 条）', s2['fast']['sqlite'], s2['fast']['spark'], s2['fast']['neo4j']],
    ['v1 对照：中位耗时之和 (ms)', s1['tot']['sqlite'], s1['tot']['spark'], s1['tot']['neo4j']],
    ['v1 对照：最快查询数', s1['fast']['sqlite'], s1['fast']['spark'], s1['fast']['neo4j']],
], caption='表 5-2 v2 汇总与 v1 对照')
doc.add_paragraph('结论：数据量变大（电影 2.1 倍、人物 8.2 倍、电影评论 1.8 倍）后，Neo4j 在跨 45.6 万条评论的聚合（Q12–Q16、Q21）上最快，总耗时最低（12,785.8 ms）；SQLite 在点查/小聚合上最快（0.07–82 ms，13 条最快），但 7.9M 行全表按年聚合 Q12 达 25.2 s、Q16 6.1 s、Q21 5.1 s；Spark 单机 local[4] 本轮在 Q12（359 ms）与 Q14（173 ms）拿到 2 条最快，其余受 JVM/调度固定开销影响。v1→v2 三端耗时均上升，符合数据量与关系复杂度增长。')
doc.add_picture(str(ROOT / 'reports' / 'figures' / 'benchmark_all_queries.png'), width=Inches(6.4))
doc.add_paragraph('图 5-1 v2 22 条查询三后端中位耗时（对数刻度）')
doc.add_picture(str(ROOT / 'reports' / 'figures' / 'benchmark_category_avg.png'), width=Inches(5.6))
doc.add_paragraph('图 5-2 v2 按类别平均耗时')

doc.add_heading('6 数据治理体系（v2）', level=1)
doc.add_paragraph(f"质量规则 {gov['checks_total']} 条，通过 {gov['checks_passed']} 条：完整性（评论/用户官方统计对账、电影标题 18,619/18,619）、唯一性（主键唯一、同名人物保留独立 person_id）、参照完整性（事实与桥表 0 孤儿）、有效性（评分 1–5、年份 1997–2012、星期 0–6、日期键范围）、一致性（上映日期仅年份精度、映射仅 confirmed）。")
add_table(doc, ['编号', '规则', '维度', '实际', '结果'], [[c['id'], c['name'], c['dimension'], c['actual'], 'PASS' if c['passed'] else 'FAIL'] for c in gov['checks']], caption='表 6-1 质量规则执行结果（v2）')
doc.add_paragraph('元数据目录（9 张 DW 表）与数据血缘（21 个节点、36 条边：SNAP / 同学 cm_* / 字段导出 / Kaggle / UCSD-all → DW → Parquet / Neo4j → 查询目录 → Web）见 data/governance/metadata_catalog.json 与 lineage.json。')
doc.add_heading('6.1 治理发现的问题', level=2)
doc.add_paragraph('（1）release_date 全空：18,619 部电影仅有年份精度，季度/月度/星期统计使用评论时间口径，不虚构月日；（2）演员为 IMDb principal cast（含少量非人物条目，Q09 出现 "Trigger"），只作来源事实展示；（3）同名人物存在，v2 查询均带 person_id 避免合并；（4）同学分类词表与我方不同，已统一映射并保留 classification_raw；（5）uncertain 商品 228,284 个（90.2%）保留待确认，不计入电影。')
doc.add_heading('6.2 溯源查询答案（v2）', level=2)
nm = prov['non_movie']; hp = prov['harry_potter']
doc.add_paragraph(f"非电影数据：显式非电影商品 {nm['explicit_non_movie_products']:,} 个（series 3,145 + non_movie 2,035 + collection 992 + concert_other 67），对应评论 {nm['explicit_non_movie_reviews']:,} 条；uncertain 228,284 个商品、7,523,569 条评论保留待确认。")
doc.add_paragraph(f"哈利波特系列：v2 在电影实体中找到 {hp['movie_count']} 部（Prisoner of Azkaban 2004、Goblet of Fire 2005、Order of the Phoenix 2007、Half-Blood Prince 2009、Deathly Hallows Part 1 2010），确认映射商品版本 {hp['product_count']} 个（B00005JMAH、B000E6EK3S、B00005JPI2、B000ZECQ08、B004P9FAK2、B001UV4XI8），评论 {hp['reviews']:,} 条，UCSD 2018 元数据 {hp['metadata_product_rows']} 条；这些商品的实时页面快照 sup_page_product / sup_reader_product 为 {hp['page_snapshots_for_mapped_products']} / {hp['reader_snapshots_for_mapped_products']}。")
doc.add_paragraph('页面快照中标题含 Harry Potter 的商品 4 个：0790767325（魔法石 VHS）、079076735X（魔法石 DVD 宽屏特别版）、5550130718（魔法石 VHS USA）为第一部《魔法石》的 3 个不同网页，以及 B0009PRU6S（火焰杯）；它们仍未确认映射到电影实体，仅作为页面证据保留。')

doc.add_heading('7 Web 数据展现界面', level=1)
doc.add_paragraph('Flask 应用 web/app.py，模板 web/templates/index.html，访问 http://127.0.0.1:5050。页面：概览（v2 KPI）、查询工作台（三后端执行、毫秒数值、SVG 柱状图、结果表、历史）、性能对比（v2 基准对数柱状图、类别平均、明细）、数据治理（24 条规则/元数据目录/血缘）、溯源查询。API：GET /api/overview、GET /api/queries、POST /api/run、GET /api/benchmark、GET /api/governance、GET /api/history。实测 Q01 三端均返回 869；Q07 首行均为 Eric Roberts（imdb:nm0000616）49 部；Q11 首行均为 Planet of the Apes（1,888 条，平均 4.394）。')

doc.add_heading('8 技术选型论证', level=1)
add_table(doc, ['领域', '选择', '备选', '理由'], [
    ['关系型 DW', 'SQLite 星型模型', 'openGauss / MySQL / PostgreSQL', '单机零运维、文件即库，ODS 为 SQLite；openGauss 需独立服务端，本机未部署。'],
    ['分布式文件型', 'Spark 3.5.5 + Parquet', 'Hive on HDFS / DuckDB', 'Spark SQL + Parquet 生态成熟、单机可运行；Hive 需 Hadoop 集群，课程单机环境过重。'],
    ['图数据库', 'Neo4j 4.4 Community', 'Kuzu / NetworkX', 'Cypher 声明式查询、属性图标准；Kuzu 生态较小；NetworkX 非数据库。'],
    ['图查询驱动', 'neo4j Python 6.4.1', 'HTTP API', '官方驱动 Bolt，参数化查询安全。'],
    ['Web 框架', 'Flask 3.1', 'FastAPI / Streamlit', '轻量、API 与模板同进程，前端零构建、图表内联 SVG 不依赖外网。'],
    ['补充数据源', '同学 cm_* 导出 + Kaggle 三表 + UCSD 全量元数据', '仅用原 ODS / 重新爬 Amazon', '同学实体模型以 IMDb 为锚，电影/人物/上映信息更全；Kaggle/UCSD 全量提供目录标题证据；避免重复采集风控。'],
])

doc.add_heading('9 常见问题与解决方案', level=1)
doc.add_paragraph('Q1 Spark 启动报 ClassNotFoundException SparkSubmit：venv 位于含中文路径，JVM 参数编码错乱；在纯 ASCII 路径 D:\\datasets\\dw_venv 建立运行环境（复制 pyspark/py4j，安装 flask/neo4j），TEMP 指向 D:\\datasets\\dw_tmp。')
doc.add_paragraph('Q2 Spark 读 Parquet 报 UnsatisfiedLinkError NativeIO.Windows.access0：缺 Hadoop winutils；下载 winutils.exe/hadoop.dll 到 D:\\datasets\\dw_hadoop\\bin，设置 HADOOP_HOME 与 -Dhadoop.home.dir（正斜杠）。')
doc.add_paragraph('Q3 Spark 读含中文路径失败：将 Parquet 镜像到 D:\\datasets\\dw_parquet_v2\\warehouse 后读取。')
doc.add_paragraph('Q4 SQLite 报 unable to open database file：TEMP 受限导致临时文件失败；连接后执行 PRAGMA temp_store=MEMORY。')
doc.add_paragraph('Q5 25GB ODS（WAL）在 Python 3.12 uv 环境打不开：用主环境 Python 3.13 的 sqlite3。')
doc.add_paragraph('Q6 PySpark 安装失败（构建 wheel 写缓存被拒）：使用 --no-cache-dir 与清华镜像。')
doc.add_paragraph('Q7 同名人物/同名电影导致三端不一致：v2 查询结果增加 person_id / movie_id 列并加入排序键。')
doc.add_paragraph('Q8 同学分类词表不同（pending/television_series/compilation/concert_or_other）：统一映射为 uncertain/series/collection/concert_other，并保留 classification_raw。')

doc.add_heading('10 人工操作步骤', level=1)
for i, s in enumerate([
    '准备 Python 3.12（uv）与主环境 Python 3.13；创建 dw_project\\.venv 并安装 duckdb、flask、matplotlib、neo4j、pandas、pyarrow、pyspark==3.5.5（--no-cache-dir，清华镜像）。',
    '在 D:\\datasets\\dw_venv 创建 ASCII 路径环境，复制 pyspark、py4j，安装 flask、neo4j。',
    '设置 JAVA_HOME 为 Temurin 11 JRE；下载 winutils.exe、hadoop.dll 到 D:\\datasets\\dw_hadoop\\bin；创建 D:\\datasets\\dw_tmp。',
    '解压同学数据包到 D:\\datasets\\classmate_bundle_20261226；运行补充导入（cm_*、ucsd_all_products、kaggle_products）得到 classmate_supplement_20261226.sqlite，并复制到 dw_project/data/supplement/classmate_20261226/。',
    '运行 dw_project\\scripts\\build_relational_v2.py 生成 v2 关系型星型模型（约 10 分钟）。',
    '运行 build_file_dw.py 导出 Parquet v2，并镜像到 D:\\datasets\\dw_parquet_v2\\warehouse。',
    '启动 Neo4j（JAVA_HOME 指向 Temurin 11，conf 中 heap 1–2 GB、auth_enabled=false），运行 load_graph.py 装载 v2 图。',
    '运行 check_queries.py、check_cypher.py、spark_check.py 验证 22 条查询三端一致。',
    '运行 benchmark.py 与 make_charts.py 生成 v2 性能数据与图表（v1 结果保留为 *_v1.json）。',
    '用主环境 Python 运行 governance.py 生成 v2 质量报告、元数据目录、血缘与溯源答案。',
    '启动 web/app.py，在浏览器 http://127.0.0.1:5050 查看并执行查询。',
], 1):
    doc.add_paragraph(f'{i}. {s}')

doc.add_heading('11 初学者补充知识', level=1)
doc.add_paragraph('数据仓库分层：ODS 贴源层保留原始数据；DWD 明细层做清洗与维度建模；DWS 汇总层存事实与聚合；ADS 应用层服务查询与展示。星型模型由事实表（度量+外键）与维度表组成；桥表解决多对多关系。')
doc.add_paragraph('Parquet 是列式存储格式，压缩率高、按列扫描快，配合分区（如按年份目录）实现分区裁剪；Spark SQL 是分布式内存计算引擎，适合大数据的批处理与即席查询。')
doc.add_paragraph('Neo4j 是原生图数据库，用节点与关系建模多跳查询（如“经常合作的导演与演员”），Cypher 是它的声明式查询语言。数据治理包括质量规则、元数据管理、血缘追踪与问题台账，是保证数据可信与可追溯的基础。')
doc.add_paragraph('推荐资料：SNAP Amazon reviews 数据集页面；UCSD Amazon Review Data 页面；IMDb Non-Commercial Datasets；Kaggle Amazon US Customer Reviews；Spark SQL 官方文档；Neo4j Cypher 手册；《数据仓库工具箱》（Kimball）。学习路线：SQL 基础 → 维度建模 → Spark SQL → Cypher → 数据治理，约 3–4 周。')

doc.add_heading('附录 A 术语表', level=1)
add_table(doc, ['术语', '解释'], [['ASIN', 'Amazon 商品唯一标识'], ['movie_id（v2）', 'IMDb 锚定的电影作品 ID（imdb:tt…），不等同于 ASIN'],
                                     ['person_id（v2）', 'IMDb 锚定的人物 ID（imdb:nm…）'], ['fact_review', '评论事实表，粒度一条评论'],
                                     ['confirmed 映射', 'cm_product_movie 中 mapping_status=confirmed 的商品-作品关系（19,038）'],
                                     ['classification_raw', '同学原始商品分类词表（pending/television_series/…）'], ['HAS_REVIEW', 'Neo4j 中电影到评论节点的关系（456,129）']])
doc.save(OUT)
print('saved', OUT, OUT.stat().st_size)
