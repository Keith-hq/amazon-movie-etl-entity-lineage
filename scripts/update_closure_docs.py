"""Update the two previously authorized Word deliverables after PDI finishes."""
from copy import deepcopy
from datetime import datetime
import hashlib
import json
from pathlib import Path
import sys

from docx import Document
from docx.oxml.ns import qn

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from scripts.update_review_delivery_docs import set_paragraph,set_cell,fix_toc_layout

VERSION='V1.4.0'
DATE='2026年11月07日'
REPORTS=ROOT/'reports/closure_20261107'

def read(p):return json.loads(Path(p).read_text(encoding='utf-8-sig'))

def update(path,summary):
    technical=path.name.startswith('项目技术')
    doc=Document(path);target=path.with_name(path.name.replace('V1.3.0',VERSION))
    acquisition=summary['acquisition'];approval=read(REPORTS/'evaluation/approval.json')
    coverage=read(REPORTS/'production/coverage.json');handoff=read(REPORTS/'production/data_handoff.json')
    quality=read(REPORTS/'production/quality.json')
    pdi_status=('PDI 9.4.0.0-343 已执行 J00 完整生产链并通过验收，另有9项隔离样本及失败分支检查。'
                '本轮在完整生产库的隔离副本上幂等续跑，完整评论参与质量检查；并非从空库重建。'
                '全源统计、完整SQLite检查、独立回读、实体血缘、7条查询及真实实例核对通过。'
                '采集请求受域名访问限制，未请求页面单列延期；Spoon图形展示不在命令行验收范围。')
    old_pdi=('PDI 9.4.0.0-343 Pan/Kitchen 在隔离合成样本上完成 9 项运行检查，9 项符合预期，'
             '包括成功路径、缺失 Python 错误传播、部分源拒绝和失败后停止。未通过 PDI 执行全量生产流水线，'
             '未运行 Spoon 图形界面验收，也未在此次 PDI 验证中发起网页采集；'
             '真实全量入仓证据由生产 Python CLI 日志和报告单独提供。')
    status=('本轮已完成独立评价、真实PDI完整生产链和D盘交接；253,059条采集清单已有逐条状态和原因。'
            f"仍有{acquisition['deferred_products']:,}条页面请求因连续受限而延期，不能声明全量网页已采集。")
    substitutions={
        old_pdi:pdi_status,
        '隔离样本 Pan/Kitchen 已验证；非全量 PDI 执行':'隔离样本及完整语料PDI J00续跑均已验收',
        '已完成隔离样本 Pan/Kitchen 引擎验证，非全量 PDI 执行':'已完成 PDI J00 对完整生产语料的续跑与验收，本轮未从空库重建',
        '不改变历史生产验证及尚未完成的全量PDI验收':'历史报告保留原样，本轮PDI完整生产链结论见末章',
        '真实PDI引擎的全量链运行尚未完成。这是独立待办，不因本次人工确认自动通过。':'本轮已实际执行PDI J00完整生产链，并通过全源统计、完整性检查和独立回读；执行模式为完整生产库上的幂等续跑，非空库重建。',
        '本次不调整匹配规则，不修改生产库':'旧评价批次不调整匹配规则、不修改生产库',
        '本次不调整匹配规则，不修改生产库，不改变历史':'旧评价批次不调整匹配规则、不修改生产库；不改变历史',
    }
    for p in doc.paragraphs:
        text=p.text
        if text.strip()=='V1.3.0':text=text.replace('V1.3.0',VERSION)
        if text.startswith('编制日期  '):text='编制日期  '+DATE
        for old,new in substitutions.items():text=text.replace(old,new)
        if text.startswith('本文件沿用用户此前明确授权同步更新两份Word文档的批次'):
            text='本文件按用户此前明确授权同步更新两份Word文档的批次执行，升级为V1.4.0；保留历史版本。新增本轮独立评价、采集限制、PDI生产运行及D盘交接记录。'
        if text.startswith('本轮 AI 初评后人工复核已完成明确结论的批量确认：'):
            text='上一批次评价记录：'+text
        if text!=p.text:set_paragraph(p,text)
    # Keep current status consistent in retained sections and in table cells.
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                for p in cell.paragraphs:
                    text=p.text
                    for old,new in substitutions.items():text=text.replace(old,new)
                    if text!=p.text:set_paragraph(p,text)
    for part in [doc.element,*[s.header._element for s in doc.sections],*[s.footer._element for s in doc.sections]]:
        for node in part.iter(qn('w:t')):
            if node.text:
                if part is not doc.element:node.text=node.text.replace('V1.3.0',VERSION)
                node.text=node.text.replace('C:/Users/34894/OneDrive/桌面/数据存储与管理','D:/数据存储与管理').replace('C:\\Users\\34894\\OneDrive\\桌面\\数据存储与管理','D:\\数据存储与管理')
    revision=None
    for table in doc.tables:
        if '修订内容' in [c.text for c in table.rows[0].cells]:revision=table;continue
        for row in table.rows:
            if len(row.cells)<2:continue
            if row.cells[0].text in ('报告版本','文档版本'):set_cell(row.cells[1],VERSION)
            elif row.cells[0].text=='编制日期':set_cell(row.cells[1],DATE)
            elif row.cells[0].text=='自动回归测试':set_cell(row.cells[1],summary['tests']['summary'])
            elif row.cells[0].text=='当前数据库 SHA256':set_cell(row.cells[1],handoff['database']['sha256'])
            elif row.cells[0].text in ('生产作品','生产人物','生产来源记录','生产字段断言'):
                key={'生产作品':'movie','生产人物':'person','生产来源记录':'source_record','生产字段断言':'field_assertion'}[row.cells[0].text]
                set_cell(row.cells[1],f"{quality['entity'][key]:,}")
                if len(row.cells)>2:set_cell(row.cells[2],'本轮生产quality.json；含历史行，当前有效关系另查视图')
            elif row.cells[0].text=='当前状态':set_cell(row.cells[1],status+'完整原始评论及关系完整性通过；大文件以位置、校验值和恢复方法交接，清单不冻结数据库。')
            elif row.cells[0].text=='PDI运行状态':set_cell(row.cells[1],'已完成完整生产语料的PDI J00幂等续跑与独立验收')
            elif row.cells[0].text=='全部商品作品识别率':
                set_cell(row.cells[1],f"{coverage['products_with_confirmed_work']:,} / {acquisition['inventory_products']:,}")
                if len(row.cells)>2:set_cell(row.cells[2],f"{coverage['product_identification_rate']:.4%}；当前已确认映射的覆盖率")
    if revision is None:raise ValueError('Missing revision table')
    revision._tbl.append(deepcopy(revision.rows[-1]._tr))
    for cell,value in zip(revision.rows[-1].cells,(VERSION,DATE,'四项收尾记录 独立评价 PDI生产运行 采集限制及D盘交接','Codex','文档待审核')):set_cell(cell,value)
    doc.add_heading('本轮收尾验收与交接',1)
    doc.add_paragraph(status)
    doc.add_heading('全量采集清单与受限页面',2)
    doc.add_paragraph(f"库存共{acquisition['inventory_products']:,}个产品，逐条清单位于reports/closure_20261107/production/acquisition/all_products.csv。"
        'network_attempts只统计真实网络请求；政策延期行的network_attempt为0，HTTP状态和页面快照为空，不能计入成功率。'
        '每次运行在连续3个商品出现验证页、传输失败或不可解析结果时暂停，保留可复查证据。')
    doc.add_paragraph('当前状态分布：'+'；'.join(f'{k} {v:,}' for k,v in acquisition['status_distribution'].items())+'。'
        '已有第三方目录和离线证据单独标注，不伪装为实时Amazon采集成功。外部限制消失后可按剩余清单续跑；不会绕过验证码。')
    doc.add_heading('独立留出评价和人工确认',2)
    doc.add_paragraph('匹配器在本轮抽样和初评前固定SHA256；排除已记录开发实例、回归测试及旧评价中出现的实体ID。'
        '电影134对，其中60正74负；人物120对，其中60正60负。包含12对合集与单片、2对有发行方档案支持的翻拍、'
        '7对缩写标点姓名及53对其他姓名变体。用户已明确审核并接受本批全部初评，代理据此代录，未伪造逐条界面操作。')
    doc.add_paragraph('用户确认原文：'+approval['statement'])
    doc.add_paragraph('有来源身份编号时，电影TP=60、TN=74，人物TP=60、TN=60，FP和FN均为0，Precision、Recall和F1均为100%。'
        '这是按证据分层选取的挑战样本；目录正例存在片名和演职员预筛选偏倚，不是随机总体准确率，也不是盲评。')
    doc.add_paragraph('去掉外部编号的敏感性诊断中，两类各60个正例均未自动合并，Recall和F1为0，Precision因没有预测正例而未定义。'
        '这说明高主指标依赖可追溯身份依据；不能据此宣称只靠姓名或标题也达到100%。未根据这批留出结果调规则。'
        '旧208对确认继续有效，旧98对存疑项保持空值。详细分层、错误和诊断见reports/closure_20261107/evaluation/。')
    doc.add_paragraph('本批有编号主评价未观察到误合并或漏合并；不制造错误实例。去编号诊断中的具体漏合并例为The Golem与Der Golem, wie er in die Welt kam，'
        '来源同一tt0011237作品行，但标题文本差异较大，规则未自动合并。原始来源行、人工确认和诊断决定可由movie_holdout_452b9f6026ec1a54d5d89506复查。'
        '旧批次movie_c03a5d01b644d47731f8的人工同一作品与系统review决定也保留为实际漏合并例。')
    doc.add_heading('PDI完整生产链的实际执行',2)
    doc.add_paragraph('使用PDI 9.4.0.0-343和64位Java 11执行J00，编排全源审计、评论导入续跑、完整清单、受限采集、元数据整合、'
        '质量检查以及J03独立验收。7,911,684条评论、253,059个产品、889,176个用户参与全量验收。'
        '验收库由现有完整生产库复制后继续运行，因此评论导入为幂等复跑；本轮不声称从空库重新导入。')
    doc.add_paragraph('电影标准化、人物消歧、冲突处理和血缘生成由同一事务实现。后续逻辑阶段核对输入哈希、匹配器哈希、'
        '数据库及WAL状态后复用成功收据；输入或数据库变化会触发重新计算。T12执行完整SQLite integrity_check、外键、'
        '全量集合及独立源统计核对；J03回读原始字段、审计实体血缘、执行7条查询和固定离线流程。')
    doc.add_paragraph('生产中发现的旧C盘证据路径已在本轮标准化输入中迁移，快照字节和原始校验值保留；库存外的展示商品记录到metadata_membership.json，'
        '不进入评论生产库。失败批次及FAIL分支日志保留，最新成功批次由production_runtime.json指明。')
    examples=read(REPORTS/'production/production_examples.json')
    doc.add_paragraph(f"生产复核通过{examples['cross_version_pairs']}对跨版本商品、{examples['aliases_in_inventory']}组库存内人物别名；"
        f"另对全部{examples['merged_cluster_count']}个多商品作品簇核对各成员的原始身份编号与快照哈希，未发现簇内编号冲突。"
        '这属于实际合并簇的证据一致性检查，不是新增人工标签或总体准确率估计。')
    doc.add_heading('D盘位置与恢复',2)
    doc.add_paragraph('代码目录为D:/数据存储与管理；本轮验收数据库为'+handoff['database']['path']+'。'
        '原始完整库保留为历史基线；日常运行请明确选用config/acceptance_20261107.json。')
    doc.add_paragraph('数据库SHA256：'+handoff['database']['sha256']+'。字节数：'+str(handoff['database']['bytes'])+'。'
        '源文件和其余交接校验值见reports/closure_20261107/production/data_handoff.json；复制后必须比对字节数和SHA256。')
    doc.add_paragraph('当前确认作品覆盖的商品为'+str(coverage['products_with_confirmed_work'])+'，占全库存'+f"{coverage['product_identification_rate']:.4%}"+'。'
        '此为覆盖率，不能等同匹配准确率；作业未规定最低覆盖率。上映完整日期、地区、类型和主演等没有证据的字段继续为空并保留原因。')
    doc.add_paragraph('验收总表：reports/closure_20261107/completion.json及completion.md。生产报告、独立评价和文档修订分别保留证据；'
        '文档审核状态与实体标签审核状态不同，后者已获得用户确认。')
    if technical:fix_toc_layout(doc)
    doc.save(target)
    return dict(path=str(target),sha256=hashlib.sha256(target.read_bytes()).hexdigest(),paragraphs=len(doc.paragraphs),tables=len(doc.tables))

if __name__=='__main__':
    summary=read(REPORTS/'completion.json')
    if summary['pdi']['passed'] is not True:raise ValueError('Do not write a completed-PDI document before verification')
    outputs=[update(ROOT/'docs'/name,summary) for name in ('项目技术文档_V1.3.0.docx','Amazon电影评论ETL项目报告_V1.3.0.docx')]
    (REPORTS/'documents.json').write_text(json.dumps(dict(version=VERSION,outputs=outputs,visual_qa='pending'),ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(outputs,ensure_ascii=False))
