"""Build the course project report with the current acquisition evidence."""
from pathlib import Path

from docx import Document


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'docs/Amazon电影评论ETL项目报告.docx'
OUTPUT = ROOT / 'reports/assignment_completion_20261214/Amazon电影评论ETL项目报告.docx'


def replace_paragraph(paragraph, text):
    paragraph.clear()
    paragraph.add_run(text)


def main():
    document = Document(SOURCE)
    paragraphs = list(document.paragraphs)
    replacements = {
        '本轮已完成独立评价、真实PDI完整生产链和D盘交接；253,059条采集清单已有逐条状态和原因。': (
            '已有独立评价、PDI完整生产语料续跑及数据交接证据。253,059条产品均有采集状态，'
            '最新清单中252,946条尚未实际请求。2023年第三方元数据形成补充候选，'
            '尚未写入生产库或作为已确认的商品作品映射。'),
        '库存共253,059个产品，逐条清单位于reports/closure_20261107/production/acquisition/all_products.csv。': (
            '库存共253,059个产品。最新逐条采集清单位于reports/acquisition_20261214/all_products.csv，'
            '汇总位于同目录summary.json。旧清单与2026年11月PDI验收结果保留为历史记录。'
            'network_attempts只统计真实网络请求，尚未请求的商品不计入网页采集成功。'
            '2026年12月对ASIN 000504846X的响应是验证页面，已记录为blocked并停止访问。'),
        '当前状态分布：blocked 11；not_collected 252,947；not_found 11；parse_failed 90。': (
            '最新状态分布为blocked 12、not_collected 252,946、not_found 11、parse_failed 90。'
            '该统计来自253,059个互斥的商品状态。第三方目录和离线证据单独统计，'
            '不计为实时Amazon页面采集成功。未请求商品不能视为逐页访问失败。'),
        '验收总表：reports/closure_20261107/completion.json及completion.md。': (
            '2026年11月验收总表见reports/closure_20261107/completion.json及completion.md，'
            '作为当时的历史证据。最新采集清单及第三方补充结果见本报告最后一节。'
            '实体标签的人工确认方式和样本评价范围仍以原始确认记录为准。'),
    }
    matched = set()
    for paragraph in paragraphs:
        for prefix, text in replacements.items():
            if paragraph.text.startswith(prefix):
                replace_paragraph(paragraph, text)
                matched.add(prefix)
    if matched != set(replacements):
        raise ValueError(f'Report paragraphs not found: {set(replacements) - matched}')

    cover_updated = historical_table_updated = False
    for table in document.tables:
        for row in table.rows:
            if len(row.cells) >= 2 and row.cells[0].text.strip() == '编制日期':
                row.cells[1].text = '2026年12月14日'
                row.cells[1].paragraphs[0].style = document.styles['Table Text']
            if len(row.cells) >= 2 and row.cells[0].text.strip() == '数据口径':
                row.cells[1].text = 'SNAP Amazon电影评论；UCSD 2018和2023电影与电视元数据；IMDb公开作品和人物数据'
                row.cells[1].paragraphs[0].style = document.styles['Table Text']
            if len(row.cells) >= 2 and row.cells[0].text.strip() == '当前状态':
                row.cells[1].text = (
                    '完整评论已导入并通过数量与关系检查。最新清单覆盖253,059个商品，'
                    '其中252,946个尚未请求。2023年第三方父商品记录和IMDb作品候选已独立保存，'
                    '商品身份与最终作品映射仍需核验。大文件按位置、校验值和恢复方法交接。')
                row.cells[1].paragraphs[0].style = document.styles['Table Text']
                cover_updated = True
            if len(row.cells) >= 3 and row.cells[0].text.strip() == '生产采集状态':
                row.cells[1].text = 'blocked=11；not_collected=252,947；not_found=11；parse_failed=90'
                row.cells[2].text = '2026年11月历史验收状态；最新状态见报告末节与reports/acquisition_20261214/summary.json'
                row.cells[1].paragraphs[0].style = document.styles['Table Text']
                row.cells[2].paragraphs[0].style = document.styles['Table Text']
                historical_table_updated = True
    if not cover_updated or not historical_table_updated:
        raise ValueError('Expected cover or historical status table row not found')

    document.add_heading('补充数据与最新采集状态', level=1)
    document.add_heading('采集清单与访问证据', level=2)
    document.add_paragraph(
        '最新清单以2026年11月253,059条产品清单为基线，仅合并2026年12月14日对'
        'ASIN 000504846X的真实响应。该商品的请求返回HTTP 200，但原始响应包含验证码，'
        '因此标记为blocked。其余252,946个not_collected商品未被本次实际请求。'
        '最新清单及哈希位于reports/acquisition_20261214/，原始响应及采集记录位于'
        'reports/scrapling_20261214/。历史状态及日志保留于reports/closure_20261107/。')
    document.add_heading('2023年第三方商品数据', level=2)
    document.add_paragraph(
        '从UCSD Amazon Reviews 2023的Movies and TV元数据获取748,224条记录，'
        '源文件271,381,871字节，SHA-256为'
        '0afbb248ddb00c012c3e2c1e68505b7cd28b02a2c83fb4421ff0c71ad5a48b8d，'
        '完整读取后gzip CRC校验通过。170,162个parent_asin与历史商品标识字符串相同，'
        '其中162,051个历史商品原无作品映射。该等值关系仅形成父商品数据关联候选，'
        '需要进一步核验具体商品版本，不能据此宣称商品页面已采集或电影身份已确认。')
    document.add_paragraph(
        '独立补充库reports/ucsd2023_20261214/supplement.sqlite保存170,162条父商品候选及'
        '2,652,438个非空字段值，包含标题、描述、类别和details明细。每条候选保留来源地址、'
        '源文件哈希、原始行号、解压偏移和原始行哈希；视图product_parent_field_candidate'
        '可按product_id查询。补充库不覆盖原生产库，也未将父商品字段直接认定为历史商品版本字段。')
    document.add_heading('IMDb作品候选与冲突', level=2)
    document.add_paragraph(
        '使用精确标题、同作品演职员、历史首评年份及作品类型等约束，与IMDb公开数据交叉核验，'
        '生成34,439条待核验作品候选：28,004条对应历史上没有作品映射的商品，'
        '6,432条与已有映射一致，3条与已有映射冲突。'
        '这些结果保存在reports/ucsd2023_20261214/imdb_work_candidates.jsonl，'
        '统计和IMDb源文件校验见同目录imdb_work_candidates_summary.json。'
        '候选不是人工标签或已经确认的最终映射，冲突项保留待复核。')
    document.add_heading('已有作品的演员补充', level=2)
    document.add_paragraph(
        '对已有作品映射，从IMDb提取17,717条新增演员关联，覆盖6,025部作品。'
        '这些来源支持的关联保存在reports/ucsd2023_20261214/imdb_credit_supplement.sqlite，'
        '证据及统计见同目录existing_work_new_credits.jsonl和imdb_credit_supplement_summary.json。'
        '源演出和人物行已回读核验，重跑插入数为零；补充库独立保存，未写入原生产库。'
        '演员关联不等同于已核实主演，也不构成新增人工评价。')
    document.add_heading('验证、复现与限制', level=2)
    document.add_paragraph(
        '2023年源文件和匹配结果记录SHA-256，18条来源记录回读一致；补充库完整性及外键检查、'
        '3项自动测试通过。复现脚本为scripts/audit_ucsd_2023.py、'
        'scripts/build_ucsd2023_supplement.py及scripts/match_ucsd2023_imdb.py。'
        '2026年11月PDI执行为完整语料续跑，2023补充处理尚未纳入该次执行或生产库。'
        '完整采集及新增候选核验尚未全部完成。')
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    document.save(OUTPUT)
    print(OUTPUT)


if __name__ == '__main__':
    main()
