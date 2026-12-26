"""Apply the user-authorized evaluation batch update to retained V1.2.0 docs.

Run with the bundled document Python, then update fields and render for QA.
Historical source documents and the original AI review remain unchanged.
"""
from copy import deepcopy
from pathlib import Path
import hashlib
import json

from docx import Document
from docx.oxml.ns import qn
from docx.table import _Row
from docx.shared import Cm

ROOT = Path(__file__).resolve().parents[1]
VERSION = 'V1.3.0'
DATE = '2026年11月05日'
APPROVAL = json.loads((ROOT / 'reports/review/batch_approval.json').read_text(encoding='utf-8'))
SUMMARY = ('本轮 AI 初评后人工复核已完成明确结论的批量确认：电影101对（24正77负），'
           '人物107对（24正83负）；电影 Precision 100.00%、Recall 95.83%、F1 97.87%，'
           '人物三项均为100.00%。98对存疑项无真值，49对开发实例排除。'
           '用户在会话中明确声明已完成人工复核、对初评无异议并完全接受，代理据此代录。')
BOUNDARY = ('这属于 AI 辅助人工复核的样本评价，非盲评、总体准确率或已认证的独立留出集。'
            '原队列与开发集的独立性未获认证，新增80对人物生平对照采用便利抽样。'
            '本次不调整匹配规则，不修改生产库，不改变历史生产验证及尚未完成的全量PDI验收。')


def set_paragraph(paragraph, text):
    if paragraph.runs:
        paragraph.runs[0].text = text
        for run in paragraph.runs[1:]:
            run.text = ''
    else:
        paragraph.add_run(text)


def set_cell(cell, text):
    set_paragraph(cell.paragraphs[0], text)
    for paragraph in cell.paragraphs[1:]:
        paragraph._element.getparent().remove(paragraph._element)


def fix_toc_layout(doc):
    """Avoid a redundant blank page and an orphan last TOC entry."""
    from docx.shared import Pt
    paragraphs = doc.paragraphs
    for index, paragraph in enumerate(paragraphs):
        if paragraph.text == '目录':
            previous = paragraphs[index - 1]
            if not previous.text and previous._p.findall('.//' + qn('w:br')):
                previous._p.getparent().remove(previous._p)
            paragraph.paragraph_format.page_break_before = True
            break
    for style in doc.styles:
        if style.name.lower() in ('toc 1', 'toc 2', 'toc 3'):
            style.font.size = Pt(9)
            style.paragraph_format.keep_with_next = False
            style.paragraph_format.keep_together = False
            style.paragraph_format.line_spacing = 1
    for paragraph in doc.paragraphs:
        if paragraph.style.name.lower().startswith('toc '):
            paragraph.paragraph_format.keep_with_next = False
            paragraph.paragraph_format.keep_together = False


def update(source):
    target = source.with_name(source.name.replace('V1.2.0', VERSION))
    if target.exists():
        raise FileExistsError('Refusing to overwrite an existing delivery version: ' + str(target))
    doc = Document(source)
    technical = source.name.startswith('项目技术')
    for p in doc.paragraphs:
        text = p.text
        if text == 'V1.2.0':
            set_paragraph(p, VERSION)
        elif text.startswith('编制日期  '):
            set_paragraph(p, '编制日期  ' + DATE)
        elif text.startswith('电影和人物各不少于 100 对的独立人工标注尚未完成'):
            set_paragraph(p, SUMMARY + BOUNDARY)
        elif text.startswith('人工标签状态：') or text.startswith('人工评价实际状态：'):
            set_paragraph(p, SUMMARY)
        elif text.startswith('当前评价文件尚未达到有效独立人工标注门槛'):
            set_paragraph(p, SUMMARY + '当前正式记录在 evaluation/movie_pairs.jsonl 与 person_pairs.jsonl；'
                          '原始AI初评在 evaluation/ai_review/ 内保持原样。' + BOUNDARY)
        elif text.startswith('电影和人物分别准备不少于 100 对，包含正例'):
            set_paragraph(p, '评价记录必须保留 pair_id、split=evaluation、left/right、布尔label、'
                          '来源证据、标注人、时区时间及显式人工确认。用户可以逐条在页面核对保存，'
                          '也可在完成复核后明确批量采纳；代理代录须注明 explicit_batch_acceptance、'
                          'annotation_entry_method 和授权原文。未获明确人工接受的程序建议不能生成真值；'
                          '本轮时间为批量处理记录时间，不冒充逐对人工操作时间。')
        elif text == '独立人工评价':
            set_paragraph(p, 'AI 初评与人工复核')
        elif text.startswith('本文件为经用户明确确认更新两份 Word 文档的批次更新'):
            set_paragraph(p, '本文件沿用用户此前明确授权同步更新两份Word文档的批次，更新为' + VERSION +
                          '，保留历次修订。新增AI初评后人工批量确认的来源、样本指标、存疑项与限制；'
                          '后续新增开发批次仍按AGENTS.md第6.1节另行确认文档更新。')
        elif text.startswith('本批完成元数据全量整合及补充真实证据入仓'):
            set_paragraph(p, '既有元数据整合、跨版本和人物别名实例保留原证据。本轮新增AI证据初评与'
                          '用户明确人工确认，正式标签及指标已经生成。旧脚本自动写成human的标签已备份，'
                          '本轮不沿用；未经用户确认的程序建议仍不得直接成为人工真值。')
        elif text.startswith('本报告不把合成样本、软件测试或有限网页试跑当作全量事实'):
            set_paragraph(p, text.replace('实体评价所需的电影和人物各至少 100 对独立人工标注尚未提交，因此实体层保持待人工验收。',
                          '电影和人物已分别确认101对、107对明确样本；其样本指标、AI辅助方式和独立性限制另列。'))
        elif text.startswith('仍须完成电影和人物各至少 100 对独立人工评价；'):
            set_paragraph(p, SUMMARY + BOUNDARY + text[text.index('PDI 9.4'):])
        elif text.startswith('原始评论发布合格不等于电影人物实体已批准。'):
            set_paragraph(p, '原始评论发布与实体样本评价分别记录。本轮已生成AI辅助人工确认的样本指标，'
                          '历史生产报告中 production_approved=false 的时点状态保持原样；'
                          '不据样本结果宣称所有实体准确率已经认证。')
        elif text.startswith('release 命令复制并重新校验只读发布库'):
            set_paragraph(p, 'release命令复制并重新校验只读发布库，记录manifest、数据库SHA256与质量报告。'
                          '当前人工复核样本满足两类实体各至少100对且包含正负例的计算门槛，'
                          '但样本指标不扩展生产发布范围，也不证明全部作品或人物的总体准确率。')
    for node in doc.element.iter(qn('w:t')):
        if node.text:
            node.text = node.text.replace('C:/Users/34894/OneDrive/桌面/数据存储与管理', 'D:/数据存储与管理')
            node.text = node.text.replace('C:\\Users\\34894\\OneDrive\\桌面\\数据存储与管理', 'D:\\数据存储与管理')
            node.text = node.text.replace('C:/tools/data-integration', 'D:/tools/amazon-etl/pdi/9.4.0.0-343/data-integration')
    for section in doc.sections:
        for part in (section.header, section.footer):
            for node in part._element.iter(qn('w:t')):
                if node.text:
                    node.text = node.text.replace('V1.2.0', VERSION)
    revision = None
    for table in doc.tables:
        headers = [c.text for c in table.rows[0].cells]
        if '修订内容' in headers:
            revision = table
            continue
        for row in table.rows:
            if row.cells[0].text == '自动回归测试':
                set_cell(row.cells[1], '174 项测试、21 项子测试；通过')
            if len(row.cells) >= 2 and row.cells[0].text in ('报告版本', '文档版本'):
                set_cell(row.cells[1], VERSION)
            elif len(row.cells) >= 2 and row.cells[0].text == '编制日期':
                set_cell(row.cells[1], DATE)
    if revision is None:
        raise ValueError('Revision-history table not found')
    revision._tbl.append(deepcopy(revision.rows[-1]._tr))
    row = revision.rows[-1]
    for cell, value in zip(row.cells, (VERSION, DATE, 'AI初评后人工批量确认；更新208对标签、指标及限制；旧文件备份', 'Codex', '文档待审核')):
        set_cell(cell, value)
    doc.add_heading('本轮人工复核结果与批量确认', level=1)
    doc.add_paragraph(SUMMARY)
    doc.add_paragraph(BOUNDARY)
    doc.add_heading('样本指标与错误定位', level=2)
    caption_style = 'Doc Caption' if technical else 'Caption'
    doc.add_paragraph('表 ' + str(len(doc.tables) + 1) + ' 本轮已确认样本的匹配指标', caption_style)
    table = doc.add_table(rows=1, cols=7)
    table.style = 'Table Grid'
    widths = [1.8, 1.5, 2.4, 2.7, 2.7, 2.5, 2.4]
    for cell, text, width in zip(table.rows[0].cells, ['对象', '已确认', '正例/负例', 'Precision', 'Recall', 'F1', '仍存疑'], widths):
        cell.text = text
        cell.width = Cm(width)
    for kind, title in (('movie', '电影'), ('person', '人物')):
        entry = APPROVAL['entities'][kind]
        m = entry['metrics']
        row = table.add_row()
        values = [title, str(m['pairs']), f"{entry['positive_labels']}/{entry['negative_labels']}",
                  f"{m['precision']:.2%}", f"{m['recall']:.2%}", f"{m['f1']:.2%}", str(m['pending_pairs'])]
        for cell, text, width in zip(row.cells, values, widths):
            cell.text = text
            cell.width = Cm(width)
    for row in table.rows:
        for cell in row.cells:
            for paragraph in cell.paragraphs:
                paragraph.style = 'Doc Table' if technical else 'Table Text'
    doc.add_paragraph('电影混淆矩阵TP=23、FP=0、FN=1、TN=77；人物TP=24、FP=0、FN=0、TN=83。'
                      '电影 movie_c03a5d01b644d47731f8 被系统送至review，用户接受的初评为同一作品。'
                      '仅auto_merge计为预测正类，因此该条计为漏合并，不是错误自动合并。'
                      '不根据这一条评价样本定向调阈值。')
    doc.add_heading('授权来源与复现', level=2)
    doc.add_paragraph('用户确认原文：' + APPROVAL['statement'])
    doc.add_paragraph('授权及结果清单：reports/review/batch_approval.json。逐条记录包含本批授权ID、'
                      'AI初评原文、来源定位、明确采纳方式和处理记录时间；未伪造逐条页面点击。'
                      '正式文件为evaluation/movie_pairs.jsonl及person_pairs.jsonl。'
                      '在D:/数据存储与管理使用项目.venv执行amazon_etl evaluate可复算，'
                      '具体命令见evaluation/README.md。旧标签和旧报告完整备份于' + APPROVAL['backup_directory'] + '。')
    doc.add_paragraph('初评纠正事项：MST3K分卷共享tt0094517指向电视剧，保持存疑，'
                      '不能作为同一电影的跨版本正例。已有36对跨版本展示、11组人物别名展示'
                      '及2对重复身份标题缺陷展示均作为指标外开发实例。')
    doc.add_heading('PDI全量验收与后续范围', level=2)
    doc.add_paragraph('Python已跑完整7,911,684条评论，Pan/Kitchen隔离样本9项检查已有证据；'
                      '真实PDI引擎的全量链运行尚未完成。这是独立待办，不因本次人工确认自动通过。'
                      '无需重复人工审核已确认的208对；98对存疑条目须在有新证据时另行处理。'
                      '详见evaluation/PDI验收说明.md。')
    if technical:
        fix_toc_layout(doc)
    doc.save(target)
    return dict(source=str(source), output=str(target), sha256=hashlib.sha256(target.read_bytes()).hexdigest(),
                paragraphs=len(doc.paragraphs), tables=len(doc.tables))


if __name__ == '__main__':
    outputs = [update(ROOT / 'docs' / name) for name in
               ('项目技术文档_V1.2.0.docx', 'Amazon电影评论ETL项目报告_V1.2.0.docx')]
    (ROOT / 'reports/review/document_update.json').write_text(
        json.dumps({'version': VERSION, 'approval_id': APPROVAL['approval_id'], 'outputs': outputs,
                    'visual_qa': 'pending'}, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(outputs, ensure_ascii=True))
