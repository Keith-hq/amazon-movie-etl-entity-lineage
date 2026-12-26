"""Repair layout defects found in native Word page previews."""
from pathlib import Path
import sys
from docx import Document
from docx.shared import Pt
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from scripts.update_review_delivery_docs import set_paragraph

for path in (ROOT/'docs').glob('*V1.4.0.docx'):
    if path.name.startswith('~'):continue
    doc=Document(path)
    technical=path.name.startswith('项目技术')
    # Disable inherited East Asian line-grid snapping so 1.5 line spacing has
    # its intended height instead of being rounded up to the next grid line.
    for style in doc.styles:
        if style.name=='Normal' or style.name.lower().startswith('toc '):
            props=style.element.get_or_add_pPr()
            snap=props.find(qn('w:snapToGrid'))
            if snap is None:snap=OxmlElement('w:snapToGrid');props.append(snap)
            snap.set(qn('w:val'),'0')
    if technical:
        for p in doc.paragraphs:
            if p.text.startswith('固定离线样本用于程序回归'):
                set_paragraph(p,'固定离线样本为标注的合成数据，仅用于程序回归与恢复测试。真实生产与实体评价证据以本轮验收报告为准。')
            if p.text.startswith('固定离线样本为标注的合成数据') or p.text.startswith('验收总表：'):
                # Both points are already explained in the main chapters and
                # README. Avoid a two-line page before the TOC or at the end.
                p._p.getparent().remove(p._p)
        summaries=[p for p in doc.paragraphs if p.text.startswith('上一批次评价记录：')]
        if summaries:
            set_paragraph(summaries[0],'上一批次已由用户审核确认电影101对、人物107对；98个存疑项保持空值。该批样本非盲评，独立性未获认证，详细指标与授权保留在第11章。本轮新增254对留出样本及PDI完整生产链结论见第12章。')
        for style in doc.styles:
            if style.name.lower().startswith('toc '):
                f=style.paragraph_format
                f.space_before=Pt(0);f.space_after=Pt(0);f.line_spacing=1
        for p in doc.paragraphs:
            if p.style.name.lower().startswith('toc '):
                p.paragraph_format.space_before=Pt(0);p.paragraph_format.space_after=Pt(0)
        tail=False
        for p in doc.paragraphs:
            if p.text=='本轮收尾验收与交接':tail=True
            if tail and p.style.name=='Normal':
                p.paragraph_format.line_spacing=1.5
                p.paragraph_format.space_after=Pt(6)
    for table in doc.tables:
        for row in table.rows:
            label=row.cells[0].text.strip()
            if label=='生产采集状态':
                row.cells[1].text='blocked=11；not_collected=252,947；not_found=11；parse_failed=90'
                row.cells[2].text='本轮逐商品状态；reports/closure_20261107/production/acquisition/summary.json'
            elif label=='生产辅助元数据':
                row.cells[0].text='历史UCSD元数据抽取'
            elif label=='真实证据生产集成':
                row.cells[0].text='历史小批真实证据集成'
    if technical:
        for p in doc.paragraphs:
            if p.text.startswith('本批已将全部 88,660 条规范元数据'):
                set_paragraph(p,'历史基础批次曾将 88,660 条规范元数据按 18 批整合。本轮 T04 实际整合 106,658 条、107 批，详见 reports/closure_20261107/production/atomic_integration_receipt.json；补充证据仅关联评论清单已有商品。不同试采会话只有 ASIN 集合完全相同时才能合并取最新状态，集合不同会拒绝操作。失败阶段保留带唯一名称的诊断日志，并在异常信息中记录路径和 SHA256。')
    doc.save(path)
    print(path)
