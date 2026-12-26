"""Update the course report to reflect the verified supplement import."""
from pathlib import Path
from docx import Document

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'reports/assignment_completion_20261214/Amazon电影评论ETL项目报告.docx'
OUTPUT = ROOT / 'reports/edition_audit_20261214/Amazon电影评论ETL项目报告.docx'


def main():
    document = Document(SOURCE)
    replacements = {
        '已有独立评价、PDI完整生产语料续跑及数据交接证据。':
            '已有独立评价、PDI完整生产语料续跑及数据交接证据。253,059条产品均有采集状态，最新清单中252,946条尚未实际请求。第三方父商品候选、历史商品记录与IMDb演员来源证据已并入生产库，候选未作为已确认的商品作品映射。',
        '独立补充库reports/ucsd2023_20261214/supplement.sqlite保存':
            '生产库的sup_parent_record、sup_inventory_candidate和sup_parent_field表保存170,162条父商品候选及2,652,438个字段值。视图sup_product_field_lineage保留来源地址、文件哈希、行号、解压偏移与行哈希。父商品字段并未直接认定为历史商品字段。历史元数据另保存88,660条记录，涉及73,813个不同ASIN，其中9,983个不在父商品候选中。两个来源共涉及180,145个不同商品标识，不能等同于网页采集成功或商品身份全部确认。',
        '对已有作品映射，从IMDb提取17,717条新增演员关联':
            '对已有作品映射，从IMDb提取17,717条来源支持的演员关联，覆盖6,025部作品。生产库的sup_credit_assertion及相关来源表保存这些关联和来源行，sup_credit_lineage提供字段血缘，combined_current_cast联合展示原库当前演员选择和补充演员证据。演员关联不等同于已核实主演，也不构成新增人工评价。',
        '2023年源文件和匹配结果记录SHA-256，18条来源记录回读一致':
            '补充数据输入经SHA-256校验，生产库导入采用事务、外键检查与重复运行检查。PDI新增SUPPLEMENT步骤后，Kitchen单独执行该步骤成功，重复执行新增行数为零。原先全量语料续跑的证据仍仅证明当时的执行范围，尚未重新运行包含补充步骤的整条全量作业。完整采集及商品身份核验尚未全部完成。',
    }
    found = set()
    for p in document.paragraphs:
        for prefix, replacement in replacements.items():
            if p.text.startswith(prefix):
                p.clear()
                p.add_run(replacement)
                found.add(prefix)
    if found != set(replacements):
        raise ValueError(f'Missing expected paragraphs: {set(replacements)-found}')
    for table in document.tables:
        for row in table.rows:
            if len(row.cells) >= 2 and row.cells[0].text.strip() == '当前状态':
                row.cells[1].text = '完整评论已导入。商品清单覆盖253,059个商品，其中252,946个尚未请求。父商品候选、历史商品记录及演员来源证据已并入生产库，商品身份和作品关联仍需核验。'
    document.add_heading('商品身份核验', level=2)
    document.add_paragraph('对34,439条作品候选进行历史商品记录比对。5,457条的历史ASIN和完整标题一致，2,615条标题不同，2,460条有多条历史记录，23,907条没有找到历史记录。三条与既有作品映射冲突。上述对照不证明商品具体形态或版本完全一致，候选仍保留待核验状态。逐条证据见reports/edition_audit_20261214/edition_review.jsonl。')
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    if OUTPUT.exists():
        raise FileExistsError(OUTPUT)
    document.save(OUTPUT)
    print(OUTPUT)


if __name__ == '__main__':
    main()
