"""Build the project report from the implementation and recorded run evidence."""
from __future__ import annotations
import json
from pathlib import Path
from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor
from document_evidence import evidence, production_rows, production_summary, processing_rows, verification_rows, coverage_rows, entity_summary, cross_asin_example, human_rows, pdi_summary, pdi_counts, pdi_status, catalogue_summary, alias_rows, version_example_rows, number
import build_technical_doc as manual_styles

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'docs'/'Amazon电影评论ETL项目报告_V1.2.0.docx'
VERSION='V1.2.0'
DATE='2026年11月02日'
FACTS=evidence()

def set_font(style,name='微软雅黑',size=12,bold=False):
    style.font.name=name;style.font.size=Pt(size);style.font.bold=bold;style.font.color.rgb=RGBColor(0,0,0)
    rpr=style.element.get_or_add_rPr(); fonts=rpr.find(qn('w:rFonts'))
    if fonts is None:fonts=OxmlElement('w:rFonts');rpr.append(fonts)
    for x in ('ascii','hAnsi','eastAsia','cs'):fonts.set(qn('w:'+x),name)

def field(run,instruction,placeholder='1'):
    begin=OxmlElement('w:fldChar');begin.set(qn('w:fldCharType'),'begin')
    instr=OxmlElement('w:instrText');instr.set(qn('xml:space'),'preserve');instr.text=instruction
    separate=OxmlElement('w:fldChar');separate.set(qn('w:fldCharType'),'separate')
    text=OxmlElement('w:t');text.text=placeholder
    end=OxmlElement('w:fldChar');end.set(qn('w:fldCharType'),'end')
    for x in (begin,instr,separate,text,end):run._r.append(x)

def styles(doc):
    manual_styles.build_styles(doc)
    doc.styles['Heading 1'].paragraph_format.page_break_before=False
    for name,base in [('Caption','Doc Caption'),('Code','Doc Code'),('Table Text','Doc Table'),('Metadata','Doc Metadata')]:
        if name not in doc.styles:doc.styles.add_style(name,WD_STYLE_TYPE.PARAGRAPH)
        doc.styles[name].base_style=doc.styles[base]
        manual_styles.clear_first_line(doc.styles[name])
        doc.styles[name].font.color.rgb=RGBColor(0,0,0)

def h(doc,text,level=1):
    if level==1 and text.split(' ',1)[0] in tuple('一二三四五六七八九十'):
        text=text.split(' ',1)[1]
    doc.add_heading(text,level=level)
def p(doc,text,style='Normal'):
    doc.add_paragraph(text,style)
def table(doc,title,headers,rows):
    import re
    title=re.sub(r'^表\s*\d+\s*','',title)
    widths={2:[4.0,12.2],3:[3.3,5.4,7.5],4:[3.3,3.7,6.0,3.2],5:[2.0,2.4,6.5,2.7,2.6]}.get(len(headers))
    if len(headers) == 4 and headers[0] == '来源署名':
        widths=[4.1,4.5,3.0,4.6]
    return manual_styles.table(doc,title,headers,rows,widths)

def setup(doc):
    sec=doc.sections[0];sec.page_width=Cm(21);sec.page_height=Cm(29.7);sec.top_margin=Cm(2.3);sec.bottom_margin=Cm(2.3);sec.left_margin=Cm(2.4);sec.right_margin=Cm(2.4)
    header=sec.header.paragraphs[0];header.alignment=WD_ALIGN_PARAGRAPH.CENTER;header.style='Metadata';header.add_run('Amazon 电影评论与多源电影信息集成项目报告')
    footer=sec.footer.paragraphs[0];footer.alignment=WD_ALIGN_PARAGRAPH.LEFT;footer.style='Metadata';footer.paragraph_format.tab_stops.add_tab_stop(Cm(15.5),2);footer.add_run(VERSION+'\t第 ');field(footer.add_run(),'PAGE');footer.add_run(' 页')

def cover(doc):
    doc.add_paragraph('Amazon 电影评论与多源电影信息集成','Title');doc.add_paragraph('项目实施与验收报告','Subtitle')
    doc.add_paragraph('')
    table(doc,'项目基本信息',['项目','内容'],[
        ('课程','数据存储与管理'),('实施主线','Python 流式解析、SQLite 证据仓库、Scrapy 合规试跑、PDI 作业定义'),
        ('报告版本',VERSION),('编制日期',DATE),('编制人','项目开发者与 Codex 辅助编制'),('所属团队','数据存储与管理课程个人项目'),('数据口径','SNAP Amazon movie reviews；UCSD 2018 Movies and TV 元数据；IMDb 作品及导演人物证据'),
        ('当前状态',production_summary(FACTS))])
    revision = doc.add_paragraph('文档修订记录','Title')
    revision.paragraph_format.page_break_before = True
    table(doc,'表 1 文档修订记录',['版本','日期','修订内容','编制人','审核人'],[('V1.0.0','2026年10月26日','首次交付：实现代码、测试、PDI工件、试跑证据与验收门槛','Codex','待人工审核'),('V1.1.0',DATE,'生产贯通、性能与恢复修复、独立评价来源检查','Codex','待人工审核'),(VERSION,DATE,'用户确认更新两份文档；补齐跨版本与人物别名实例，目录联合证据扩展和生产覆盖率重验','Codex','待人工审核')])
    doc.add_page_break();doc.add_paragraph('目录','Title');r=doc.add_paragraph();field(r.add_run(),'TOC \\o "1-3" \\h \\z \\u','更新目录字段')
    doc.add_page_break()

def report(doc):
    h(doc,'一 项目范围与结论')
    p(doc,'本项目实现了从历史 Amazon 评论到可审计数据仓库的 ETL 主线。商品 ASIN、电影作品、人物、评论和来源证据分别建模；同一商品的评论不会因为电影映射失败而删除。数据处理、来源哈希、批次检查点、异常隔离、字段候选、最终选择和影响查询均有代码接口和回归测试。')
    p(doc,production_summary(FACTS))
    p(doc,'本批完成元数据全量整合及补充真实证据入仓，并新增精确片名、同片人员角色和历史年份联合匹配，补齐跨版本电影与人物别名实例。原始评论回读、生产质量、实体结构、查询和幂等证据按独立报告列示；独立人工实体评价仍须验收。旧脚本生成并写成 human 的标签不能证明独立人工判断，本批保留旧文件并禁止程序建议直接进入正式指标。')
    p(doc,'本报告不把合成样本、软件测试或有限网页试跑当作全量事实。当前真实试跑显示 100 个 ASIN 中 93 个被阻断、7 个解析失败、0 个成功页面；这证明失败状态被保留，也说明实时采集不能作为全量电影事实来源。实体评价所需的电影和人物各至少 100 对独立人工标注尚未提交，因此实体层保持待人工验收。')
    h(doc,'二 数据来源和语义边界')
    table(doc,'表 2 来源清单',['来源','用途','完整性与限制'],[
        ('Stanford SNAP movies.txt.gz','1997–2012历史评论、ASIN与用户','独立源盘点通过：7,911,684 评论、253,059 产品、889,176 用户；完整 gzip CRC、SHA256 与异常块计数见 source_audit.json'),
        ('UCSD 2018 meta Movies_and_TV','商品标题、类别和版本线索','ASIN命中只建立商品证据；不是历史评论同期页面；实时抓取与离线元数据分开统计'),
        ('IMDb title.basics / title.crew / name.basics / title.principals','作品、年份、导演及同片演员身份','完整扫描、CRC及哈希固定快照；显式链接或精确片名加同片人员与历史年份联合验证；仅标题相似仍待复核'),
        ('Amazon product page','在允许范围内采集页面快照','必须遵守 robots、限速、并发和失败状态；验证页不能算成功')])
    p(doc,'时间语义必须分开：作品首次上映、地区上映、节展上映和 DVD/Blu-ray 商品发售不是同一字段。只有年份时保存 release_year 与 precision=year；不把年份造为 1 月 1 日，也不把最早评论时间冒充上映日期。合集保持 Product 与 Movie 多对多，评论默认仍属于商品。')
    h(doc,'三 架构和实现')
    p(doc,'原始层记录压缩文件哈希、下载信息、编码判定和源定位；暂存层保存有效评论及隔离记录；集成层生成电影和人物候选、合并决策、字段断言、父子处理关系和字段选择；目标层使用 SQLite 主外键、唯一约束、状态枚举和索引提供查询。所有批次使用事务和检查点，重跑通过唯一键与内容哈希保持幂等。')
    table(doc,'关键字段口径',['字段','含义','保留规则'],[
        ('source_review_id / product_id','原始评论定位 / ASIN商品身份','显示名、作品标题和商品标题均不作为主键'),
        ('logical_review_id','同商品八字段完全一致的逻辑评论身份','全部原始记录保留；不跨商品去重'),
        ('release_year / release_date','作品上映年份 / 有证据的日期','只有年份时日期为空；DVD商品发售另存版本证据'),
        ('source_record_id / snapshot_sha256','来源版本身份 / 内容哈希','URL、源行定位、规则和旧版本均可追踪'),
        ('selected_assertion_id / is_current','被采用字段断言 / 当前选择','保留候选集合、拒绝原因及历史选择')])
    table(doc,'表 3 核心工件',['工件','作用','验证方式'],[
        ('amazon_etl/ingest.py','流式 gzip 解析、编码判定、字段校验、断点恢复、精确去重','全仓库自动回归测试记录于最终验证报告；固定样本吞吐不代表全量'),
        ('amazon_etl/crawler.py','robots合规、限速、缓存、有限重试、页面状态和快照哈希','离线页面测试及100 ASIN真实试跑有完整失败证据'),
        ('amazon_etl/entities.py','保守电影/人物实体处理、字段候选与血缘查询','独立实体审计通过；人工标注状态见本轮证据表'),
        ('amazon_etl/metadata.py','UCSD 元数据严格 gzip JSON 解析和 ASIN 过滤','真实源 203,766 行完整校验；实际入仓数量见本轮证据表'),
        ('amazon_etl/quality.py','数量、约束、映射、状态、发布副本质量门槛','生产检查失败时拒绝 release'),
        ('pdi/J00–J03、AUDIT、T01–T12',pdi_counts(FACTS)+'；Shell 调用版本化 Python 适配器',pdi_summary(FACTS))])
    p(doc,pdi_summary(FACTS))
    figure=ROOT/'docs'/'assets'/'warehouse_er.png'
    if figure.exists():
        pic=doc.add_paragraph();pic.alignment=WD_ALIGN_PARAGRAPH.CENTER;pic.paragraph_format.keep_with_next=True
        shape=pic.add_run().add_picture(str(figure),width=Cm(16.0));shape._inline.docPr.set('descr','原始评论、电影人物实体与字段证据三层关系图')
        caption=doc.add_paragraph('图 1  仓库核心实体与证据关系','Caption');caption.paragraph_format.keep_with_next=False
        p(doc,'图中关系以 sql/raw_schema.sql 与 sql/entity_schema.sql 为准，字段选择和来源历史在数据库中保留。')
    h(doc,'四 真实试跑证据')
    pilot=ROOT/'reports'/'pilot'
    crawl=json.loads((pilot/'crawl.json').read_text(encoding='utf-8')) if (pilot/'crawl.json').exists() else {}
    metadata=json.loads((pilot/'metadata_import.json').read_text(encoding='utf-8')) if (pilot/'metadata_import.json').exists() else {}
    table(doc,'表 4 真实试跑结果',['项目','结果','解释'],[
        ('评论固定样本','1,000有效，0隔离，16产品，982用户，Latin-1可逆判定','仅用于内存/吞吐试测，不代表全量'),
        ('评论试测资源','峰值 RSS 33,484,800 字节；SQLite 2,793,472 字节；约7,135.8条/秒','首批小样本不能线性保证全量耗时或空间'),
        ('页面合规试跑','100 ASIN，101网络请求，93 blocked，7 parse_failed，0 success','5秒延迟、单并发、robots遵守、失败不伪装成功'),
        ('UCSD元数据','203,766行完整gzip；16个试跑产品命中1条，classification=uncertain','标题、类别和版本证据不足以自动创建电影作品'),
        ('IMDb候选','12,893,340行，2012及以前电影493,282条；对试跑产品0候选','模块只写 review 候选，不改作品或人物实体'),
        ('首轮小样本实体审计','1个来源记录、6个字段断言、3个选择；0电影、0人物','仅指首轮16个商品的证据范围；后续真实来源实体验收另列')])
    table(doc,'表 5 本轮生产证据',['项目','值','证据'],production_rows(FACTS))
    table(doc,'本轮生产加工与采集',['项目','值','依据'],processing_rows(FACTS))
    table(doc,'本轮最终校验与发布',['项目','结果','校验范围'],verification_rows(FACTS))
    table(doc,'当前作品字段覆盖率',['对象或字段','非空数与分母','证据状态'],coverage_rows(FACTS))
    p(doc,'作品字段以当前已确认商品映射中的不同作品为分母，全部商品识别率以产品清单为分母。有来源支持不等于已通过独立人工核验。仅有年份时完整上映日期计为缺失；推断值与无血缘值单独统计，零分母比例不定义。')
    p(doc,entity_summary(FACTS))
    p(doc,cross_asin_example(FACTS))
    h(doc,'目录扩展与商品识别率',2)
    p(doc,catalogue_summary(FACTS))
    table(doc,'五部不同作品的跨版本合并实例',['IMDb作品','两个ASIN','来源中的版本差异','原始定位'],version_example_rows(FACTS))
    p(doc,'每侧证据都保留 UCSD 原始行号与哈希、IMDb 作品行和同片人物角色行。不同商品归到同一作品实体，格式、语言、区域和商品发售信息分别保留；示例完整载荷见 reports/catalog_evidence/agent_verified_examples.json。程序核验实例不记作独立人工评价。')
    h(doc,'人物别名实例',2)
    alias_count = len(alias_rows(FACTS))
    total_alias_count = number(FACTS.get('examples', {}).get('person_alias_alignments'))
    table(doc,f'{alias_count}组有同片身份依据的姓名变体（库存内；完整证据共{total_alias_count}组）',['来源署名','IMDb规范名','人物标识','商品'],alias_rows(FACTS))
    p(doc,'对显式链接作品，使用 title.principals 的 actor/actress 角色和唯一 nm 候选约束词序、姓名省略、重音符号及极小拼写差异。两种署名进入同一人物的别名表，保留各自原始名称和来源。不得以编辑距离或同名本身跨作品合并人物；不把演员排序当主演证据。')
    p(doc,'人工评价实际状态：'+'；'.join(f'{name} {value}' for name,value,_ in human_rows(FACTS)))
    p(doc,'真实试跑报告保存在 reports/pilot/。网页采集报告同时记录了首次运行使用系统 Python 3.13.5 和 Scrapy 2.13.4；后续项目环境固定为 .venv、Scrapy 2.19.0，并保留版本差异，不将首次证据改标。')
    h(doc,'五 数据质量和发布门槛')
    table(doc,'表 6 发布检查',['门槛','检查内容','失败处理'],[
        ('源文件','Content-Length、Range/ETag、SHA256、gzip EOF/CRC、源文件未变','中止下载/解析并保留 failed 或 interrupted；不能拼接不同源版本'),
        ('数量','读取=有效+隔离；官方评论、产品、用户基线；独立 line-prefix census','任何不符先排查并报告，不调整结果凑数'),
        ('结构','SQLite integrity、foreign_key_check、主键/唯一键、评分和 helpfulness 范围','质量报告失败，禁止 release'),
        ('映射','每条有效评论有 ReviewMapping；不跨ASIN精确去重；产品清单状态互斥且有原因','质量报告失败，保留原始评论'),
        ('实体','当前来源证据、字段断言和选择理由；日期语义与精度；合集多对多','冲突保留NULL/待确认；人工核验后再发布'),
        ('复现','二次运行不重复；中断从checkpoint继续；规则更新保留历史并定位影响','保留旧版本，另建新发布目录')])
    p(doc,'release 命令复制并重新校验只读发布库，写入 manifest.json、数据库 SHA256、源文件清单和质量报告。实体人工评价未达 100+100 前只能交付 raw review 发布范围，不能对作品或人物准确率作总体结论。')
    p(doc,'作业允许完整数据过大时提交校验值、保存位置和恢复方法。本轮采用 data_handoff.json 记录当前生产数据库和原始源文件的实际路径、字节数、SHA256、质量报告关联和恢复命令。交接清单不会冻结可写生产路径；复制或接收前应停止写入并重新核对哈希。电影和人物数据可用于检查结构与证据，准确率仍待独立人工验收。')
    h(doc,'六 血缘和查询验收')
    p(doc,'FieldAssertion 保存 entity_type、entity_id、field_name、原始值、规范值、source_record_id、字段定位、规则版本、置信度和质量状态。AssertionEdge 重建提取到规范化的父子关系。FieldSelection 保存当前/历史选择、候选集合、选择理由和未采用候选。query_lineage 支持按电影和字段返回最终值、候选、原始 URL/哈希、父断言和采用状态；impact 支持从来源记录反查受影响字段。')
    table(doc,'表 7 现场演示查询',['查询','验收问题'],[
        ('查询作品的商品版本','商品 edition 与作品 movie 是否分开，合集是否多对多'),
        ('查询导演作品及来源','人物角色、署名顺序和来源证据是否可追溯'),
        ('查询缺失/推断上映信息','NULL、year precision、inferred bound 与商品发售是否区分'),
        ('查询字段冲突','被采用与未采用候选、权威分数、规则版本和理由是否可复核'),
        ('按商品统计评论','同一商品精确重复只计一次；原始评论完整保留'),
        ('按作品统计评论','仅确认的 edition_of；合集和多作品歧义排除；相似跨商品文本不删除'),
        ('原始评论回到作品证据','先回商品再查当前映射；无映射评论仍通过 LEFT JOIN 返回')])
    h(doc,'七 风险、限制与后续工作')
    table(doc,'表 8 当前限制',['限制','影响','下一步'],[
        ('实时页面受限','无法把历史 ASIN 访问失败当电影缺失','保持逐 ASIN 状态；使用获准离线证据并分开统计'),
        ('商品元数据缺乏导演/年份','标题候选无法证明作品身份','建设独立人工电影评价集，补充有定位的外部作品证据'),
        ('人物同名和缩写','误合并会污染全部作品','以外部人物 ID、作品、职业和年代联合消歧；不确定保留多个实体'),
        ('PDI运行状态',pdi_status(FACTS),'在固定Java/PDI环境按 manifest 版本与实际日志复核'),
        ('全量生产门槛','以本轮生产质量报告及数据交接清单判定','按 data_handoff.json 复制和核对数据库 SHA256，记录数据版本；清单不冻结生产路径')])
    p(doc,'仍须完成电影和人物各至少 100 对独立人工评价；本批真实跨版本与别名实例及数量已在上述专节和 assignment_review.json 列示。自动生成的候选队列和 agent_verified 例子均不能替代独立人工标签。'+pdi_summary(FACTS))
    h(doc,'附录 A 关键目录和命令')
    code='''# 在仓库根目录运行；PATH 与 ID 替换为真实值\n.\\.venv\\Scripts\\python.exe -m pytest -q\n.\\.venv\\Scripts\\python.exe -m amazon_etl demo --output reports/offline\n.\\.venv\\Scripts\\python.exe -m amazon_etl source-audit --source SOURCE.gz --output reports/production/source_audit.json\n.\\.venv\\Scripts\\python.exe -m amazon_etl quality --db PATH --output reports/production/quality.json --source-audit reports/production/source_audit.json --require-full\n.\\.venv\\Scripts\\python.exe -m amazon_etl lineage --db PATH --entity-type movie --entity-id ID --field title\n.\\.venv\\Scripts\\python.exe -m amazon_etl release --db PATH --output RELEASE_DIRECTORY --source-audit reports/production/source_audit.json'''
    p(doc,code,'Code')
    h(doc,'附录 B 诚信与来源说明')
    p(doc,'本报告只采用可定位文件、命令结果和实际试跑数据。合成 fixture 的用途是测试事务、恢复和血缘接口，不能作为生产数据或人工评价。IMDb、UCSD 与 Stanford 数据均需遵守各自非商业、引用和分享条件；原始大文件不进入代码仓库。')
    p(doc,'AI 辅助范围：Codex 用于阅读计划、编写和审查代码、制作标明用途的测试样本、执行校验及整理文档。电影、人物和日期事实来自保留哈希与定位的原始数据；AI 规则解释不记作独立人工标签。项目负责人负责最终人工评价、课程要求核对和交接审核。')

def main():
    d=Document();styles(d);setup(d);cover(d);report(d);OUT.parent.mkdir(parents=True,exist_ok=True);d.save(OUT)
    print(json.dumps({'output':str(OUT),'paragraphs':len(d.paragraphs),'tables':len(d.tables)},ensure_ascii=False))
if __name__=='__main__':main()
