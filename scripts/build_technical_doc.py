"""Author the first delivery technical manual with real Word styles and fields.

Run only after the document skill operation marker has been recorded. This script
does not update TOC/page caches or render: the delivery workflow must refresh
fields in Word and visually inspect every rendered page before release.
"""
from __future__ import annotations

import json
from pathlib import Path
from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_CELL_VERTICAL_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor
from document_evidence import evidence, production_rows, production_summary, processing_rows, verification_rows, coverage_rows, entity_summary, cross_asin_example, human_rows, pdi_summary, pdi_status, pdi_counts, number, catalogue_summary, alias_rows, version_example_rows

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "项目技术文档_V1.2.0.docx"
TITLE = "Amazon 电影评论与多源电影信息集成技术文档"
VERSION = "V1.2.0"
DATE = "2026年11月02日"
TABLE_NO = 0
FACTS = evidence()


def style_font(style, name="微软雅黑", size=12, bold=False):
    style.font.name = name
    style.font.size = Pt(size)
    style.font.bold = bold
    style.font.italic = False
    style.font.color.rgb = RGBColor(0, 0, 0)
    fonts = style.element.get_or_add_rPr().find(qn("w:rFonts"))
    if fonts is None:
        fonts = OxmlElement("w:rFonts")
        style.element.get_or_add_rPr().append(fonts)
    for attr in list(fonts.attrib):
        if "theme" in attr.lower():
            del fonts.attrib[attr]
    for attr in ("ascii", "hAnsi", "eastAsia", "cs"):
        fonts.set(qn("w:" + attr), name)


def clear_first_line(style):
    """Override Normal's two-character indent for non-body styles."""
    style.paragraph_format.first_line_indent = Pt(0)
    ind = style.element.get_or_add_pPr().find(qn("w:ind"))
    ind.set(qn("w:firstLineChars"), "0")


def build_styles(doc):
    # The bundled template can contain decorative title rules and theme fonts.
    # Remove those inherited decorations; document typography is defined here.
    for style in doc.styles:
        for border in list(style.element.findall(".//" + qn("w:pBdr"))):
            border.getparent().remove(border)
    for name in ("Normal", "Body Text"):
        style = doc.styles[name]
        style_font(style)
        pf = style.paragraph_format
        pf.line_spacing = 1.5
        pf.space_after = Pt(4)
        pf.first_line_indent = Pt(24)
        pf.widow_control = True
        ind = style.element.get_or_add_pPr().find(qn("w:ind"))
        if ind is None:
            ind = OxmlElement("w:ind")
            style.element.get_or_add_pPr().append(ind)
        ind.set(qn("w:firstLineChars"), "200")
    for name, size in [("Title", 25), ("Subtitle", 15), ("Heading 1", 18), ("Heading 2", 15), ("Heading 3", 12)]:
        style = doc.styles[name]
        style_font(style, size=size, bold=name != "Subtitle")
        pf = style.paragraph_format
        clear_first_line(style)
        pf.line_spacing = 1.25
        pf.space_before = Pt(13 if name.startswith("Heading") else 8)
        pf.space_after = Pt(7)
        pf.keep_with_next = True
        pf.widow_control = True
    doc.styles["Heading 1"].paragraph_format.page_break_before = True
    for name in ("Doc Metadata", "Doc Caption", "Doc Table", "Doc Code", "Doc TOC", "Doc Step", "Doc Header", "Doc Footer"):
        if name not in doc.styles:
            doc.styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH)
        style = doc.styles[name]
        style_font(style, size=10.5 if name in ("Doc Table", "Doc Code", "Doc Header", "Doc Footer") else 12)
        pf = style.paragraph_format
        clear_first_line(style)
        pf.space_after = Pt(5)
        pf.line_spacing = 1.2
        pf.widow_control = True
    doc.styles["Doc Caption"].paragraph_format.keep_with_next = True
    doc.styles["Doc Caption"].font.bold = True
    style_font(doc.styles["Doc Code"], name="Consolas", size=10.5)
    code_ppr = doc.styles["Doc Code"].element.get_or_add_pPr()
    shade = OxmlElement("w:shd")
    shade.set(qn("w:fill"), "E6E6E6")
    code_ppr.append(shade)
    doc.styles["Doc Code"].paragraph_format.space_after = Pt(3)
    doc.styles["Doc Code"].paragraph_format.line_spacing = 1.1
    for level in range(1, 4):
        # Lower-case names are Word's built-in names. Upper-case custom names
        # collide on field update and Word silently creates its own TOC styles.
        name = "toc " + str(level)
        if name not in doc.styles:
            doc.styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH, builtin=True)
        doc.styles[name].style_id = "TOC" + str(level)
        style_font(doc.styles[name], size=9.5)
        doc.styles[name].base_style = doc.styles["Normal"]
        pf = doc.styles[name].paragraph_format
        clear_first_line(doc.styles[name])
        pf.left_indent = Cm((level - 1) * 0.4)
        pf.line_spacing = 1.0
        pf.space_before = Pt(0)
        pf.space_after = Pt(0)
        pf.keep_with_next = False
    # A real multilevel list links directly to Word's built-in heading styles.
    numbering = doc.part.numbering_part.element
    abstract = OxmlElement("w:abstractNum")
    abstract.set(qn("w:abstractNumId"), "101")
    multi = OxmlElement("w:multiLevelType")
    multi.set(qn("w:val"), "multilevel")
    abstract.append(multi)
    for index in range(3):
        level = OxmlElement("w:lvl")
        level.set(qn("w:ilvl"), str(index))
        for key, value in [("start", "1"), ("numFmt", "decimal"), ("pStyle", "Heading" + str(index + 1)), ("lvlText", ".".join("%" + str(i) for i in range(1, index + 2))), ("lvlJc", "left"), ("suff", "space")]:
            node = OxmlElement("w:" + key)
            node.set(qn("w:val"), value)
            level.append(node)
        abstract.append(level)
    numbering.append(abstract)
    num = OxmlElement("w:num")
    num.set(qn("w:numId"), "101")
    abstract_id = OxmlElement("w:abstractNumId")
    abstract_id.set(qn("w:val"), "101")
    num.append(abstract_id)
    numbering.append(num)
    for index in range(3):
        ppr = doc.styles["Heading " + str(index + 1)].element.get_or_add_pPr()
        props = OxmlElement("w:numPr")
        for key, value in [("ilvl", index), ("numId", 101)]:
            node = OxmlElement("w:" + key)
            node.set(qn("w:val"), str(value))
            props.append(node)
        ppr.append(props)


def field(paragraph, instruction, cached=""):
    run = paragraph.add_run()
    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = " " + instruction + " "
    sep = OxmlElement("w:fldChar")
    sep.set(qn("w:fldCharType"), "separate")
    text = OxmlElement("w:t")
    text.text = cached
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    for node in (begin, instr, sep, text, end):
        run._r.append(node)


def body(doc, *paragraphs):
    for text in paragraphs:
        doc.add_paragraph(text, "Normal")


def h(doc, text, level=2):
    doc.add_paragraph(text, "Heading " + str(level))


def code(doc, text):
    lines = text.strip("\n").splitlines()
    for index, line in enumerate(lines):
        p = doc.add_paragraph(line, "Doc Code")
        p.paragraph_format.keep_with_next = index < len(lines) - 1


def table(doc, title, headers, rows, widths=None):
    global TABLE_NO
    TABLE_NO += 1
    doc.add_paragraph(f"表 {TABLE_NO}  {title}", "Doc Caption")
    t = doc.add_table(rows=1, cols=len(headers))
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    t.autofit = False
    if widths:
        for col, width in zip(t.columns, widths):
            col.width = Cm(width)
    for i, value in enumerate(headers):
        t.rows[0].cells[i].text = str(value)
    header = OxmlElement("w:tblHeader")
    t.rows[0]._tr.get_or_add_trPr().append(header)
    for values in rows:
        cells = t.add_row().cells
        for i, value in enumerate(values):
            cells[i].text = str(value)
    for ridx, row in enumerate(t.rows):
        cant_split = OxmlElement("w:cantSplit")
        row._tr.get_or_add_trPr().append(cant_split)
        for cidx, cell in enumerate(row.cells):
            if widths:
                cell.width = Cm(widths[cidx])
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            for p in cell.paragraphs:
                p.style = doc.styles["Doc Table"]
                if ridx == 0:
                    p.paragraph_format.keep_with_next = True
                    for run in p.runs:
                        run.bold = True
            props = cell._tc.get_or_add_tcPr()
            margins = OxmlElement("w:tcMar")
            for side in ("top", "left", "bottom", "right"):
                node = OxmlElement("w:" + side)
                node.set(qn("w:w"), "85")
                node.set(qn("w:type"), "dxa")
                margins.append(node)
            props.append(margins)
            borders = OxmlElement("w:tcBorders")
            for side in ("top", "left", "bottom", "right"):
                node = OxmlElement("w:" + side)
                node.set(qn("w:val"), "single")
                node.set(qn("w:sz"), "4")
                node.set(qn("w:color"), "D9D9D9")
                borders.append(node)
            props.append(borders)
            if ridx == 0:
                shade = OxmlElement("w:shd")
                shade.set(qn("w:fill"), "E4EAF0")
                props.append(shade)
    doc.add_paragraph("", "Doc Table")
    return t


def steps(doc, items):
    for index, text in enumerate(items, 1):
        doc.add_paragraph(f"{index}. {text}", "Doc Step")


def setup(doc):
    section = doc.sections[0]
    section.page_width, section.page_height = Cm(21), Cm(29.7)
    section.top_margin = section.bottom_margin = Cm(2.3)
    section.left_margin = section.right_margin = Cm(2.4)
    section.header_distance = section.footer_distance = Cm(1.1)
    p = section.header.paragraphs[0]
    p.style = doc.styles["Doc Header"]
    p.add_run(TITLE)
    p = section.footer.paragraphs[0]
    p.style = doc.styles["Doc Footer"]
    p.paragraph_format.tab_stops.add_tab_stop(Cm(16.2), WD_ALIGN_PARAGRAPH.RIGHT)
    p.add_run(VERSION + "\t")
    field(p, "PAGE", "1")
    settings = doc.settings.element
    update = OxmlElement("w:updateFields")
    update.set(qn("w:val"), "true")
    settings.append(update)
    doc.core_properties.title = TITLE
    doc.core_properties.subject = "初学者可复现的开发运行与维护手册"
    doc.core_properties.author = "项目开发者与 Codex 辅助编制"
    doc.core_properties.version = VERSION


def front(doc):
    for _ in range(3):
        doc.add_paragraph("", "Doc Metadata")
    p = doc.add_paragraph("Amazon 电影评论\n与多源电影信息集成", "Title")
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p = doc.add_paragraph("项目技术文档", "Subtitle")
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for text in (VERSION, "编制人  项目开发者与 Codex 辅助编制", "编制日期  " + DATE, "所属团队  数据存储与管理课程个人项目", "适用读者  具备基本计算机操作能力的初级开发者"):
        p = doc.add_paragraph(text, "Doc Metadata")
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    doc.add_page_break()
    doc.add_paragraph("文档修订记录", "Title")
    table(doc, "文档版本记录", ["版本", "日期", "修订内容", "编制", "审核"], [("V1.0.0", "2026 10 26", "首次开发技术交付；记录已实现组件、复现流程与待验收条件", "开发者及 Codex", "待项目负责人复核"), ("V1.1.0", "2026 11 02", "生产整合、恢复与性能修复、人工评价来源检查", "开发者及 Codex", "待项目负责人复核"), (VERSION, "2026 11 02", "用户确认更新两份文档；补齐跨版本及人物别名实例，新增目录联合证据、提高覆盖率并重验生产库", "开发者及 Codex", "待项目负责人复核")], [2.0, 2.3, 6.5, 3.0, 2.4])
    body(doc, "本文说明如何安装、运行、验证和维护当前项目。正式数据需要同时满足完整性、数量、关系约束和来源可追溯要求；后续作业可使用经复核的发布副本，或按本作业允许的大文件位置、校验值与恢复方法交接。元数据与电影人物实体须经过独立验收，不能因程序运行成功而自动视为事实正确。", "当前已运行的数据库是 SQLite。PostgreSQL 是原计划中的推荐方案，尚未实现并验收。PDI 提交了 " + pdi_counts(FACTS) + "的可审查 XML 工件，当前状态为" + pdi_status(FACTS) + "。", "固定离线样本用于程序回归、幂等与恢复测试；其名称和人物为明确标注的合成数据，不得用于全量统计、真实电影事实或人工匹配准确率。全量运行结果以 reports 中最新生产报告和发布清单为准。")
    doc.add_page_break()
    doc.add_paragraph("目录", "Title")
    p = doc.add_paragraph("", "Doc TOC")
    field(p, 'TOC \\o "1-3" \\h \\z \\u')


def orientation(doc):
    h(doc, "阅读目标与数据语义", 1)
    body(doc, "本项目把 Stanford SNAP 的 Amazon 历史电影评论转为可核对、可恢复、可发布的数据仓库，并把可取得的商品页面和第三方元数据连接到电影及人物。阅读完本文后，你应能够从源文件建立仓库、解释异常和重复、查询字段证据，并判断一个数据版本是否满足后续作业使用条件。", "原始评论覆盖历史时期，商品页面和 UCSD 2018 元数据的采集时期不同。ASIN 相同只证明商品标识相同，不能证明当前名称、版本和影片信息在历史评论发布时完全一致。项目在来源记录中保留时间、定位和说明，避免把后来的事实写成过去的事实。")
    h(doc, "必须先区分的四种对象")
    table(doc, "实体边界", ["对象", "含义", "稳定标识与处理"], [("商品版本", "DVD、Blu ray、语言、地区和发行组合", "product_id 即 ASIN；全部原始 ASIN 保留"), ("电影作品", "同一创作作品，与商品载体分开", "movie_id；跨版本可关联；翻拍和续集分开"), ("原始评论", "源文件中一条有稳定位置的记录", "source_review_id；由文件 SHA256 与记录序号生成"), ("人物", "导演或演员等现实个体", "person_id；同名或缩写相同不足以合并")], [2.5, 6.5, 7.2])
    h(doc, "三种日期")
    body(doc, "review_time 是用户评论的 Unix 秒时间，标准化为 UTC。product_release_date 是某商品版本的发售时间，存入版本字段。release_year 或 release_date 描述作品上映信息，并附 precision、region、type 和 date_semantics；仅有年份时保持日期为空，不能补成当年 1 月 1 日。最早评论只能作为评论统计，当前实现没有把它推断为上映日期。")
    h(doc, "完成状态与使用边界")
    body(doc, production_summary(FACTS), "官方基线不用于修剪或增加记录。若质量报告中的任一数量不符，应检查下载、编码、记录边界、空用户和异常隔离，再记录解释；发布命令会拒绝不满足基线的仓库。", "电影和人物各不少于 100 对的独立人工标注尚未完成，因此不能报告全量实体合并准确率。程序可以对符合格式的人工评价集计算 Precision、Recall 和 F1，也会拒绝把合成数据或未标注模板当作正式评价。")


def stack(doc):
    h(doc, "技术栈与核心概念", 1)
    body(doc, "版本是复现条件的一部分。以下已安装项来自本机实际版本检查，安装定义以 pyproject.toml 为准；PDI 实际执行状态以运行清单为准，目标版本本身不构成运行证据。Python 标准库中的 gzip、hashlib、json、sqlite3、datetime、pathlib、urllib 和 concurrent.futures 共同承担文件完整性、流处理、持久化和并行下载。")
    table(doc, "技术栈版本与职责", ["技术", "版本状态", "职责"], [("Python", "3.13.5 已运行；项目要求至少 3.11", "标准库解析、下载、实体规则和统一 CLI"), ("SQLite", "3.49.1 已运行", "单机仓库、事务、外键、索引与发布快照"), ("Scrapy", "2.19.0 项目环境依赖；首轮真实网页试跑为 2.13.4 系统环境", "受控采集、robots、重试、缓存和请求历史"), ("PDI", number(FACTS["pdi_runtime"].get("pdi_version")) + "；" + pdi_status(FACTS), "J00 至 J03 控制流；T01 至 T12 和 AUDIT 适配转换"), ("Java", number(FACTS["pdi_installation"].get("java", {}).get("version")), "运行 PDI 的 JVM；独立便携 JRE"), ("PowerShell", "7.6.5 实测；PDI 适配器面向 Windows PowerShell 5.1", "Windows 参数传递、退出码与日志"), ("Git", "2.53.0.windows.2 已运行", "代码、规则与工件版本追溯"), ("pytest", "9.1.1 开发依赖", "离线回归与错误注入测试"), ("psutil", "7.2.2", "试跑进程 RSS 资源测量"), ("JSON JSONL SQL XML", "标准文本格式；不另装运行时", "配置、行式元数据、关系查询和 PDI 定义")], [2.8, 6.2, 7.2])
    sections = [
        ("Python 与标准库", "Python 是执行规则和流程的通用语言。解释器读取程序；虚拟环境隔离项目依赖；模块是可导入的代码文件；生成器逐条产生记录；上下文管理器在异常后关闭文件和事务。", "ingest.iter_records 用生成器限定内存，gzip.open 验证压缩流，hashlib.sha256 固定源身份，datetime 明确 UTC，pathlib 处理 Windows 路径。统一入口 python -m amazon_etl 使本地脚本和 PDI 调用同一套实现。", "版本选用已实测的 3.13.5，并锁定第三方依赖。升级解释器前在新的虚拟环境中运行回归和固定验收，不能直接替换正在处理全量数据的环境。"),
        ("SQLite 与 SQL", "SQLite 是嵌入进程的关系数据库，不需要独立服务。表存储记录；主键唯一标识一行；外键限制引用关系；事务保证一组修改全部提交或全部回滚；索引用于加快查找。SQL 是定义与查询关系数据的语言。", "数据库连接开启 foreign_keys、WAL 和同步提交。WAL 是先写预写日志再检查点的机制，它允许读者在批次写入期间继续查询，但仍只有一个写者。review、quarantine 与 checkpoint 在同一批次事务中提交，恢复时只跳过已提交记录。", "使用 Python 内置 sqlite3 所带 SQLite 3.49.1，避免引入独立数据库安装与账号管理。全量数据和大索引的性能需要实测；跨机器多写者或服务化部署可迁移 PostgreSQL，迁移前必须重做约束和幂等验收。"),
        ("Scrapy 与网页解析", "Scrapy 是异步采集框架。Spider 生成请求并解析响应；下载中间件可以记录请求或拦截不允许的访问；robots.txt 说明站点对自动访问路径的规则；重试是失败后有限次再请求；HTTP 缓存复用已有响应。", "crawler 使用并发 1、最小 5 秒间隔、最多 2 次重试的硬限制。robots 无法可靠取得时额外限制后续访问。每次响应在重定向或重试中间件处理前留存快照和审计。parsel 由 Scrapy 依赖提供，通过 CSS 和 XPath 定位主 ASIN、标题、详情以及 schema.org JSON LD。", "Scrapy 2.19.0 固定在依赖中。HTTP 200 仅表示传输成功；验证码、错误页、ASIN 不符和证据不足必须分别记录，不能当作电影元数据成功。"),
        ("PDI 与 XML", "PDI 是可视化 ETL 编排工具。Spoon 用于设计；作业 kjb 表示成功和失败控制流；转换 ktr 表示数据流；Kitchen 执行作业；Pan 执行转换。转换步骤可能并行启动，不能用画布位置保证执行顺序。", "本项目交付 " + pdi_counts(FACTS) + "的 XML 工件，包含独立源审计 AUDIT。GetVariable 生成一个控制行，ExecProcess 用参数数组调用 PowerShell，适配器再调用 Python CLI。业务规则集中在 Python，转换不会把 790 万条评论一次性载入内存。每个可失败作业项有失败跳，ExecProcess 检查非零退出码。", "工件按官方 PDI 9.4 的 XML 元字段组织，完成静态 XML、依赖和失败分支检查。当前清单状态为" + pdi_status(FACTS) + "；具体 Spoon、Pan 和 Kitchen 证据必须与本轮 manifest 一致。"),
        ("Java 运行环境", "Java 是以字节码跨平台运行的语言平台。JVM 是执行字节码的虚拟机；JRE 是 JVM 和运行库；JDK 额外包含编译工具；JAVA_HOME 指定运行环境位置；classpath 决定可加载的类和库。", "项目不使用 Java 编写业务规则，但 PDI 的 Pan 和 Kitchen 需要 Java 启动。本轮使用独立便携 JRE，脚本只为子进程指定运行环境，不修改系统 Java。", "实际版本为 " + number(FACTS["pdi_installation"].get("java", {}).get("version")) + "，与 PDI 9.4 的 Java 11 构建条件一致；升级前先重跑成功路径和失败传播检查。"),
        ("PowerShell 与 Git", "PowerShell 是 Windows 命令与脚本环境。参数数组按独立值传递路径；退出码约定 0 成功和非零失败；重定向把日志写入文件。Git 是分布式版本管理工具，提交保存代码快照，分支隔离改动，远程地址连接 GitHub 仓库。", "run_pdi.ps1 解析绝对路径并把参数传给 Kitchen；invoke_stage.ps1 将 Python 输出写入独立日志，避免 PDI 进程输出管道填满。Git 管理代码、SQL、规则、固定样本和文档；大型数据和仓库数据库存放在外部数据目录。", "当前命令环境 PowerShell 7.6.5，适配器调用 powershell.exe 以保持 Windows PowerShell 5.1 兼容。执行策略 Bypass 只用于明确给定的本地适配脚本，不下载或运行未知命令。Git 已配置 origin；上传代码前应先检查暂存范围。"),
        ("JSON SQL XML 与测试工具", "JSON 用键和值表达配置；JSONL 每行是独立 JSON 对象，适合流式处理；NULL 表示缺失而非空字符串或零；XML 是带标签的结构文本；pytest 自动运行以 test_ 开头的测试。", "配置文件保存路径和规则版本，JSONL 在采集、元数据和实体处理间交接，SQL 定义实体关系，XML 固定 PDI 控制。pytest 覆盖 CRC 损坏、断点、非法字段、重定向、验证码、错误合并和血缘；psutil 记录进程 RSS，RSS 是驻留物理内存。", "pytest 9.1.1 是开发依赖，psutil 7.2.2 固定安装。自动化测试证明已覆盖输入上的软件行为；它不能替代真实影片事实核实或独立人工标注。"),
    ]
    for title, a, b, c in sections:
        h(doc, title)
        body(doc, a, b, c)


def environment(doc):
    h(doc, "从零搭建与版本验证", 1)
    h(doc, "路径和空间准备")
    body(doc, "代码目录是当前仓库。推荐把大文件放在 D:/datasets/amazon-movie-etl-entity-lineage 等专用数据盘，避免 OneDrive 同步大型 WAL、快照和下载分片。完整源文件、数据库、索引、下载分片以及发布副本会同时占用空间；预留量应以实际文件增长为依据。", "reports/pilot/benchmark.json 记录 1,000 条真实评论样本的实测资源。该样本吞吐和索引规模不能代表全量，线性外推只作初步容量规划，不是全量运行承诺。生产质量检查的主库页缓存上限为 2 GiB，临时表文件页缓存上限另为 2 GiB；这两个上限不是进程总内存保证，运行前还须给 Python、操作系统和排序保留余量。低内存机器可以调小缓存，但应预期全量检查显著变慢。运行前记录可用空间，导入期间检查数据库和 WAL 增长，发布前再为副本预留空间。")
    h(doc, "安装 Python 项目")
    body(doc, "如果机器上尚无代码，先安装 Git，再从远程克隆并进入工作目录。已经完成仓库链接的现有文件夹直接从该目录继续，不需要重复克隆。运行和维护期间保留完整仓库，SQL 文件随源码管理；本文不把独立安装 wheel 后脱离源码目录运行作为已验证的部署方式。")
    code(doc, 'git clone https://github.com/Keith-hq/amazon-movie-etl-entity-lineage.git\nSet-Location -LiteralPath amazon-movie-etl-entity-lineage\ngit remote -v')
    h(doc, "创建隔离环境并验证依赖", 3)
    steps(doc, ["在 Python 官方网站取得 64 位 Python 3.13 安装器；预期结果是能够运行 py -3.13。", "在项目根目录打开 PowerShell；预期 Get-Location 显示当前 Git 仓库路径。", "运行下面的虚拟环境命令；预期创建 .venv/Scripts/python.exe。", "运行依赖安装命令；预期 Scrapy、psutil 和 pytest 安装成功。", "执行版本检查；预期输出与版本表一致或记录经测试的新版本。"])
    code(doc, 'py -3.13 -m venv .venv\n.venv/Scripts/python.exe -m pip install -e ".[dev]"\n.venv/Scripts/python.exe -c "import sys,sqlite3,scrapy,pytest,psutil; print(sys.version); print(sqlite3.sqlite_version,scrapy.__version__,pytest.__version__,psutil.__version__)"\ngit --version\n$PSVersionTable.PSVersion')
    h(doc, "配置本地数据路径")
    body(doc, "复制 config/local.example.json 为 config/local.json 后修改路径。JSON 的字符串中优先使用正斜线；Windows 反斜线需要写成双反斜线。配置文件不需要数据库密码或访问令牌。代码模块使用命名参数读路径，禁止把本机用户名硬写进业务规则。")
    code(doc, 'Copy-Item -LiteralPath config/local.example.json -Destination config/local.json\n.venv/Scripts/python.exe -m amazon_etl init --db D:/datasets/amazon-movie-etl-entity-lineage/warehouse.sqlite')
    table(doc, "配置字段", ["字段", "作用", "检查方式"], [("source_url source", "SNAP 下载地址及本地 gzip 文件", "下载清单 URL 大小 SHA256"), ("db", "可写 SQLite 仓库路径", "init 后文件存在；quality 可打开"), ("snapshots", "网页内容寻址快照目录", "响应后路径存在且哈希一致"), ("ucsd_source metadata", "原始辅助文件及规范 JSONL", "metadata 命令输出数量等式"), ("reports", "日志和质量报告目录", "命令完成后保留 JSON"), ("crawl_limit crawl_delay", "试采范围及最小间隔", "limit 不超过 100；delay 至少 5"), ("rule_version", "实体规则版本", "使用三段数字；保留旧审计")], [4.2, 6.0, 6.0])
    h(doc, "PDI 与 Java 的独立安装")
    h(doc, "静态检查与引擎运行的区别", 3)
    body(doc, "PDI 工件目标版本 9.4.0.0-343。厂商 CE 安装指南给出的先决条件为 64 位 Java SE 11 至 18；实际仍须按课程提供的 PDI 包说明选择，不以本机其他 Java 版本推断兼容。当前清单状态为" + pdi_status(FACTS) + "。若运行证据不足，先从课程指定或可信发行渠道取得 PDI，记录发行来源、文件 SHA256、使用许可和 java -version 输出；不要用来源不明的镜像替换。再用 Spoon 打开 T01，检查插件名称、参数和出错跳。若课程指定另一版本，先在副本中迁移并重新验收，不能直接宣称兼容。")
    code(doc, 'java -version\n.venv/Scripts/python.exe pdi/validate_artifacts.py\n./scripts/run_pdi.ps1 -PdiHome C:/tools/data-integration -Job J00 -DbPath D:/datasets/amazon-movie-etl-entity-lineage/warehouse.sqlite -SourcePath D:/datasets/amazon-movie-etl-entity-lineage/raw/movies.txt.gz')
    body(doc, "仅当课程包说明要求时设置 JAVA_HOME；系统 Java 与 PDI 内部启动脚本实际采用的 Java 须分别记录。静态 XML 校验不启动 JVM，只有 Spoon、Pan 和 Kitchen 的真实执行日志才能证明相应组件在当前环境可运行。")
    h(doc, "本轮便携运行环境及复现", 3)
    installation = FACTS["pdi_installation"]
    pdi_install = installation.get("pdi", {})
    java_install = installation.get("java", {})
    table(doc, "本轮 PDI 运行环境来源", ["项目", "实测记录"], [("PDI 发行版本", number(pdi_install.get("version"))), ("PDI 路径", number(pdi_install.get("home"))), ("PDI 压缩包 SHA256", number(pdi_install.get("sha256"))), ("Java 版本", number(java_install.get("version"))), ("Java 路径", number(java_install.get("home"))), ("Java 压缩包 SHA256", number(java_install.get("sha256")))], [4.0, 12.2])
    body(doc, "本轮 PDI 压缩包来自 legacy-pentaho-ce 社区保存发行版。原官方旧下载地址在验证时返回 404；本地 SHA256 和 ZIP CRC 只能固定实际使用文件，不能充当厂商签名或官方真实性认证。Java 来自 Eclipse Adoptium，已核对官方校验值。完整下载地址、大小、哈希、版本清单和证据限制保存在 reports/pdi/installation_provenance.json。", pdi_summary(FACTS))
    steps(doc, ["在 installation_provenance.json 的 download_url 获取指定压缩包；预期文件大小与记录一致。", "运行 Get-FileHash -Algorithm SHA256 核对两个压缩包；预期与来源记录一致。", "用 Expand-Archive 解压到全新版本目录；预期 PDI 下有 Pan.bat 和 Kitchen.bat，JRE 下有 bin/java.exe。", "执行下方隔离运行命令；预期 checks 中全部 passed 为 true，预期失败测试的非零退出码不应改成成功。", "重新生成 PDI manifest；预期清单引用实际 runtime_validation.json。", "执行静态校验；预期 XML 和失败分支检查通过。"])
    code(doc, str(installation.get("reproduction", {}).get("run_sample", "# No recorded runtime reproduction command")) + '\n.venv/Scripts/python.exe pdi/build_artifacts.py\n.venv/Scripts/python.exe pdi/validate_artifacts.py')
    h(doc, "首次启动检查")
    code(doc, '.venv/Scripts/python.exe -m pytest -q\n.venv/Scripts/python.exe -m amazon_etl demo --output reports/offline')
    body(doc, "pytest 必须无失败；demo 应返回 idempotent 为 true、recovery_record_accounting 为 true，并在新建 demo 目录中保存数据库、源 gzip、质量报告和 acceptance.json。命令退出为 0 只是入口条件，仍需检查报告 scope 为 synthetic_fixture_only，不能拿演示库替换生产库。")


def operation(doc):
    h(doc, "组件实操与统一命令", 1)
    h(doc, "Python 和文件处理的常用操作")
    body(doc, "下面的操作依次展示命令帮助、完整下载、流式导入、离线验收和有界中断恢复。导入函数按批次提交；CLI ingest 处理完整文件。开发者通过函数的 stop_after_batches 参数触发受控中断，正式运行不设置该测试参数。")
    code(doc, '.venv/Scripts/python.exe -m amazon_etl --help\n.venv/Scripts/python.exe -m amazon_etl download --url https://snap.stanford.edu/data/movies.txt.gz --output D:/datasets/amazon-movie-etl-entity-lineage/raw/movies.txt.gz\n.venv/Scripts/python.exe -m amazon_etl ingest --source D:/datasets/amazon-movie-etl-entity-lineage/raw/movies.txt.gz --db D:/datasets/amazon-movie-etl-entity-lineage/warehouse.sqlite\n.venv/Scripts/python.exe -m amazon_etl demo --output reports/offline')
    code(doc, "from amazon_etl.ingest import ingest\n# Only in an isolated test database\ningest('sample.txt.gz', 'test.sqlite', batch_size=3, stop_after_batches=1)\ningest('sample.txt.gz', 'test.sqlite', batch_size=3)")
    h(doc, "SQLite 和 SQL 的常用操作")
    body(doc, "四个基础场景是统计原始记录、检查采集状态、追查异常和只读查询发布包。SQL 参数必须通过占位符绑定，不能把来自网页或用户的字符串拼接为 SQL。大结果使用迭代器，不用 fetchall 把全部评论读入内存。")
    code(doc, "import sqlite3\ncon = sqlite3.connect('file:reviews.sqlite?mode=ro', uri=True)\nprint(con.execute('SELECT COUNT(*) FROM review').fetchone()[0])\nfor row in con.execute('SELECT crawl_status,COUNT(*) FROM product GROUP BY crawl_status'):\n    print(row)\nfor row in con.execute('SELECT field_name,issue_code,COUNT(*) FROM quality_issue GROUP BY field_name,issue_code'):\n    print(row)\nrows = con.execute('SELECT source_review_id,summary FROM review WHERE product_id=? LIMIT 5', ('B000000001',))\nfor row in rows:\n    print(row)\ncon.close()")
    h(doc, "Scrapy 的采集解析和导出")
    body(doc, "采集必须先有完整 product 清单。crawl 只选择 not_collected 状态，默认一批最多 100 个；其他状态保留原因。重复运行默认不会自动重采已失败商品。需要重试历史失败时由开发者显式调用 include_failed 参数，并在计划中说明范围。离线快照导入不是实时采集，network_attempt 始终为 0。")
    code(doc, '.venv/Scripts/python.exe -m amazon_etl crawl --db D:/datasets/amazon-movie-etl-entity-lineage/warehouse.sqlite --snapshots D:/datasets/amazon-movie-etl-entity-lineage/snapshots --limit 100 --delay 5')
    code(doc, "from amazon_etl.crawler import parse_product_page, import_snapshot, export_page_metadata\nparsed = parse_product_page(html_bytes, 'B000000001', 'https://www.amazon.com/dp/B000000001')\n# Only import a snapshot whose use has been authorized\nimport_snapshot('warehouse.sqlite', 'B000000001', 'authorized_page.html')\nexport_page_metadata('warehouse.sqlite', 'reports/live_metadata.jsonl')")
    body(doc, "调试时先查 crawl_attempt 的 HTTP 状态、reason、final_url、primary_asins、快照路径和 SHA256，再查看页面解析器。HTTP 200 验证页不能通过增加重试或更换身份绕过。解析器只在主 ASIN 证据匹配时标成功；缺少导演、年份等字段保持 NULL。")
    h(doc, "JSONL 与辅助元数据")
    body(doc, "JSONL 的每一行保留 source_id、source_kind、url、snapshot_sha256、acquired_at、product_id 和 record_locator。普通 JSON 文件不能直接当作多行记录文件处理。第三方文件中未出现在 SNAP 清单的商品只计数，不插入 product。分类可以来自辅助元数据，但不会变成实时页面成功数。")
    code(doc, '.venv/Scripts/python.exe -m amazon_etl metadata --source D:/datasets/amazon-movie-etl-entity-lineage/raw/meta_Movies_and_TV.json.gz --db D:/datasets/amazon-movie-etl-entity-lineage/warehouse.sqlite --output D:/datasets/amazon-movie-etl-entity-lineage/metadata/normalized.jsonl\n.venv/Scripts/python.exe -m amazon_etl integrate --db D:/datasets/amazon-movie-etl-entity-lineage/warehouse.sqlite --input D:/datasets/amazon-movie-etl-entity-lineage/metadata/normalized.jsonl --rule-version 1.0.0')
    h(doc, "PDI PowerShell Git 和测试的常用操作")
    body(doc, "PDI 常用场景为 Spoon 单步查看 T01、Kitchen 编排 J00、单独执行 J02 试采和 J03 验收。PowerShell 常用场景为解析路径、按参数数组调用进程、查看退出码和读取日志。Git 常用场景为检查工作区、查看远程、核对差异和提交审查过的小型文件。")
    code(doc, 'Get-Content -LiteralPath reports/production/quality.json\n$LASTEXITCODE\ngit status --short\ngit remote -v\ngit diff --stat\n.venv/Scripts/python.exe -m pytest tests/test_ingest.py -q\n.venv/Scripts/python.exe -m pytest tests/test_crawler.py -q\n.venv/Scripts/python.exe -m pytest tests/test_entities.py -q')
    body(doc, "psutil 常用场景为读取当前进程 RSS、以独立采样线程测峰值、记录数据库大小以及比较同一固定样本的性能回归。测量要同时报告样本量、批次大小、Python 版本、耗时范围和初始 RSS；只报一个峰值无法判断是否存在增长。")
    code(doc, "import os, psutil\nprint('rss_bytes', psutil.Process().memory_info().rss)\nprint('db_bytes', os.path.getsize('warehouse.sqlite'))")


def architecture(doc):
    h(doc, "数据模型与处理机制", 1)
    h(doc, "本批生产修复与运行方式")
    body(doc, "本批修复了中断后遗留 running 审计状态、重复试采会话阻止导入、逐批扫描整个评论库的性能问题，以及失败日志被删除的问题。相同输入和规则的重跑保留事实并标记已中断旧运行；实体导入与其他写入者共享数据库锁。批处理依靠 SQLite 写入外键约束，最后的生产验收仍执行完整 integrity_check 和 foreign_key_check。", "本批已将全部 88,660 条规范元数据按 18 批完成整合；补充证据仅允许关联评论清单已有商品。不同试采会话只有 ASIN 集合完全相同时才能合并取最新状态，集合不同会拒绝操作。失败阶段保留带唯一名称的诊断日志，并在异常信息中记录路径和 SHA256。")
    body(doc, "目录扩展后发现，类型成员审计对每个 genre 重扫整张 field_selection。修复后按同一 entity_type、entity_id、field_name 约束当前选择，复用 ix_selection_entity 索引，仍逐项验证断言编号、类型值和当前来源。该改动只优化审计查询，不改写事实；回归测试会撤销一个类型的当前选择，确认审计仍拒绝无当前证据的成员。")
    code(doc, '.venv/Scripts/python.exe scripts/finalize_production.py integrate --config config/local.example.json\n.venv/Scripts/python.exe scripts/finalize_production.py verify --config config/local.example.json\n.venv/Scripts/python.exe scripts/review_assignment.py --config config/local.example.json --reuse-verified-quality')
    body(doc, "integrate 完成后查看 metadata_integration.json、real_integration.json 和 idempotence.json。verify 会回读固定源样本、检查全库约束、审计实体、运行七条 SQL 并导出产品清单；完整检查可能持续较长时间，进程仍在执行时不能把未输出报告解释为成功。审查命令只复用与同一数据库绑定且早于任何后续写入的有效质量报告，文件变化或验收失败会拒绝复用。")
    h(doc, "目录与分层")
    table(doc, "目录责任", ["目录", "内容", "维护边界"], [("amazon_etl", "下载、解析、采集、元数据、实体、质量和 CLI", "规则及算法版本必须可追溯"), ("sql", "原始层和实体层 DDL 及演示查询", "主外键和状态约束"), ("pdi", pdi_counts(FACTS) + "；生成器、适配器和 manifest", "编排定义与运行状态分开"), ("config", "本地路径模板", "不提交密码和令牌"), ("data/fixtures tests", "离线样本与回归测试", "合成样本明确标记"), ("reports", "实测、质量、日志和验收证据", "报告 scope 和输入 hash 不得删除"), ("docs", "技术文档和项目报告", "首次交付及批次确认后更新"), ("外部数据盘", "源文件 下载分片 生产数据库 快照 发布副本", "大文件不提交到 Git")], [3.0, 6.5, 6.7])
    h(doc, "关系模型")
    h(doc, "实体关系和历史版本", 3)
    body(doc, "source_file 一对多 review 或 quarantine；review 通过 product_id 属于商品，通过 reviewer_id 属于原始用户。logical_review 通过 review_mapping 对应一条或多条完全重复的原始记录。product 经 product_movie 与 movie 多对多连接，支持合集。movie 经 movie_person 与 person 多对多连接，角色分别保留。source_record 指向网页或第三方原始证据；field_assertion 存候选和规范值，assertion_edge 连接处理父子节点，field_selection 解释最终采用值。", "current_product_movie 和 current_movie_person 等视图表达当前有效来源和当前字段选择。历史表必须保留旧规则、旧快照和被拒绝候选；业务统计使用当前视图并排除待复核映射，不能把所有历史行当成当前事实。")
    table(doc, "核心表字段字典", ["表", "关键字段", "含义和约束"], [("source_file", "file_id sha256 bytes encoding status", "源 gzip 的 SHA256 身份；CRC 和编码检查记录"), ("review", "source_review_id file_id record_number", "原始记录稳定定位；文件内序号唯一"), ("review", "product_id reviewer_id profile_name", "商品和用户分离；显示名不作身份"), ("review", "helpfulness_raw helpful_votes total_votes", "非法票数置 NULL 并留 issue；0/0 不制造比例"), ("review", "score score_raw review_time review_time_utc", "评分 1 至 5；保留原始时间与 UTC"), ("review", "summary review_text raw_start_offset raw_end_offset", "正文不截断；可回到解压源区间"), ("quarantine", "reasons_json raw_bytes raw_start_line", "不可解析记录保留原字节和原因"), ("ingest_checkpoint", "record_number valid_count quarantine_count", "与原始写入同事务提交的恢复点"), ("product", "product_id crawl_status crawl_reason classification", "ASIN 主键；采集和内容分类分开"), ("crawl_attempt", "attempt_id source_type http_status network_attempt", "每个响应重试和重定向独立审计；缓存非新网络尝试"), ("product_page", "attempt_id metadata_json content_sha256", "已验证 ASIN 页面结果与快照哈希"), ("movie person", "movie_id person_id imdb_id external_id", "作品和人物独立；外部标识为辅助证据"), ("source_record", "source_id snapshot_sha256 payload_sha256 is_current", "逻辑来源及其版本；保留载荷和定位"), ("field_assertion", "entity_type entity_id field_name raw_value normalized_value", "字段候选及缺失原因；保留阶段和规则"), ("field_selection", "selected_assertion_id candidate_assertion_ids reason", "采用和拒绝候选都可追踪"), ("etl_run entity_run", "run_id status inserted_count updated_count", "运行级计数；隔离与合并另有计数")], [2.8, 6.0, 7.4])
    figure = ROOT / "docs" / "assets" / "warehouse_er.png"
    if figure.exists():
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.keep_with_next = True
        shape = p.add_run().add_picture(str(figure), width=Cm(16.0))
        shape._inline.docPr.set("descr", "原始评论、商品作品人物及字段血缘三层核心实体关系图")
        caption = doc.add_paragraph("图 1  仓库核心实体与证据关系", "Doc Caption")
        caption.paragraph_format.keep_with_next = False
        body(doc, "图中实体关系对应 sql/raw_schema.sql 与 sql/entity_schema.sql；图只展示主要关系，证据历史和选择状态仍以数据库约束为准。可编辑图源位于 docs/assets/warehouse_er.mmd。")
    h(doc, "评论流式解析和恢复")
    body(doc, "下载完成后先读取整个 gzip 流验证 CRC 和严格 UTF8。若任意位置不是 UTF8，则使用可逆的 Latin1 字节到字符映射，并记录失败偏移和决策；不能用 errors=replace 悄悄丢字符。原文件保持权威证据，后续文本显示是否需要修复须另立规则。", "记录边界用物理空行和随后 product/productId 前缀联合确认；review/text 开始后，类似 review/score 的文本被当作正文。缺字段、字段乱序和非法商品或用户进入 quarantine。合法记录中异常 helpfulness 或时间保留原值并写 quality_issue。每批限制条数和累计原字节，避免全文件载入内存。", "source_review_id 由压缩文件 hash 与记录号生成。逻辑去重键对八个原始字段按长度编码后计算哈希，包含 ASIN，因此不会跨商品无条件删相似评论。所有原始记录保留，逻辑记录只用于明确的统计口径。再次运行相同文件和解析器版本从 checkpoint 恢复；解析器版本变化会拒绝静默复用旧恢复点。")
    body(doc, "源格式允许显示名跨物理行；用户 ID 是不透明来源标识，不能强制按常见的字母数字模式过滤。源审计独立识别边界，解析器与审计都须通过真实边界样本。生产入库采用独占运行锁防止两个写入任务同时覆盖运行状态；恢复时核对原进程已经退出，再处理遗留 running 状态和检查点。")
    h(doc, "电影和人物匹配")
    body(doc, "电影自动合并优先使用可信 IMDb 作品标识；没有标识时使用规范标题、上映年份和外部导演标识的联合证据。单独标题相似、年份相同或缺失年份不足以自动合并。重拍、续集、冲突 IMDb 标识和年份冲突保留不合并或人工复核记录，避免相似链条把不相容对象连在一起。", "人物仅在可信外部 nm 标识一致时自动合并。姓名规范化只能生成候选；同名、缩写和音译不直接构成同人证据。没有外部标识时按来源署名隔离人物，保留原始名称、角色、排序和待复核状态。来源未明确标示主演时，只存演员，不取任意前三名冒充主演。", "导演剪辑、修复版本和语言版本先保留 edition；是否合并为同一作品依外部标识和联合证据决定。合集没有结构化子作品证据时不生成子作品映射；评论始终属于原商品，不向每部包含影片复制。")
    h(doc, "字段选择和血缘")
    body(doc, "每个字段保留 extracted 和 normalized 两阶段候选，以 assertion_edge 连接。来源优先级是在同一字段语义和可靠匹配条件下比较，不能用采集较晚或多数票代替理由。多值字段逐成员取有证据的并集；同权威标量发生不同值时保留冲突，最终值为空。", "日期选择先确定年份，再选择相容日期，精度、地区和语义从所选日期证据取得。作品上映与商品发售不参与同一字段择优。来源或规则变化时保留历史审计，刷新受影响实体的当前选择；重算之前先查询 impact，避免直接删除旧记录。")


def choices(doc):
    h(doc, "技术选型与替代方案", 1)
    body(doc, "选型以本项目单机、个人实施、790 万评论和强审计要求为前提。下表中成本与性能为架构判断，不是未经实测的吞吐数字。数据库或框架切换需要数据迁移和完整回归，不能只比较一次演示的速度。")
    comparisons = [
        ("数据处理语言", [("Python", "流式生成器和标准库足够；生态成熟；学习与维护低；无独立计算服务", "采用；下载解析实体规则共享统一 CLI"), ("Java", "静态类型与 PDI 生态良好；构建和入门成本较高；大规模可优化", "未选业务实现；本阶段无需引入第二套构建链"), ("R", "统计分析成熟；常用表操作易整体载入；通用网页和部署生态较窄", "未选主 ETL；可在发布数据上做后续分析"), ("纯 SQL", "关系约束强且可查询；压缩流解析及网页证据不适合单独实现", "用于模型与校验，不能独立替代全部流程")]),
        ("持久化数据库", [("SQLite", "单机零服务；事务索引成熟；备份可移交；单写者且无用户权限层", "采用已运行实现；外部数据盘存放"), ("PostgreSQL", "多用户并发与 JSON 支持好；安装备份权限维护成本较高", "原计划推荐；服务化扩展候选，尚未验收"), ("MySQL", "关系服务生态广；同样需服务与驱动配置；JSON 和迁移细节不同", "未选；当前规模首先解决可复现单机处理"), ("MongoDB", "文档灵活；关系约束和多对多审计需额外设计；部署成本增加", "未选；本任务核心是可核对关系与字段血缘")]),
        ("采集框架", [("Scrapy", "重试缓存 robots 中间件完整；成熟社区；学习成本中等", "采用；每响应审计可嵌入中间件"), ("requests 加 BeautifulSoup", "简单直观；需自行实现队列限速重试恢复；长期维护较高", "未选主采集，避免重复实现可靠性组件"), ("Playwright", "可执行动态网页；浏览器资源大且会扩大运行复杂度", "未选；当前不需要模拟登录或绕过验证"), ("Selenium", "浏览器生态成熟；驱动与页面等待维护高；吞吐成本较大", "未选；页面受限应记录失败而非自动化绕过")]),
        ("ETL 编排方式", [("PDI", "可视化控制流；课程计划一致；Java 与插件版本须固定", "采用 Python 适配器；" + pdi_status(FACTS)), ("Apache Airflow", "调度依赖成熟；服务部署和运维较重；单人桌面成本高", "未选；当前无需长期调度集群"), ("Apache Hop", "开源管道能力强；需要转换工件与课程工具认可", "备选；未在本机运行，不能宣称等效验收"), ("仅 PowerShell", "调用简单；缺少完整 ETL 图和步骤级设计展示", "作为适配层，不独立冒充 PDI 主干")]),
        ("交换格式与测试", [("JSONL 加 SQL", "逐行可定位；结构灵活；需严格规范字段；关系由 SQL 约束", "采用；源记录与规范值分开"), ("CSV", "工具广泛；多值演员和嵌套版本要另立编码；易混 NULL 和空值", "用于清单导出，不承担嵌套证据交换"), ("Parquet", "列式压缩和分析性能好；引入依赖及复杂类型互操作成本", "可作为后续发布格式；当前未实现"), ("pytest 与 unittest", "测试生态成熟；异常注入和临时目录成本低；可离线自动运行", "采用；人工事实核验仍独立保留")]),
    ]
    for title, rows in comparisons:
        h(doc, title)
        table(doc, title + "比较", ["方案", "功能性能生态与成本", "决定和原因"], rows, [2.8, 7.2, 6.2])
    h(doc, "版本管理与资源观测")
    body(doc, "Git 相比手工复制目录可以准确比较代码、规则和工件；相较集中式版本工具，本地提交和分支不依赖持续联网，因此选用已有 GitHub 仓库。完整数据库放入 Git 会造成仓库膨胀；应保存数据清单、SHA256 和恢复方式。", "psutil 相比任务管理器的人工观察能留下固定样本的可重复测量，Python tracemalloc 只能观察 Python 分配而不能代替进程 RSS，操作系统性能计数器可作补充。pytest 相比手动重复点击能够回归已知错误，unittest 则可在无需 pytest 的最小环境运行部分测试；两者共同使用。")


def gates(doc):
    h(doc, "质量校验恢复与发布", 1)
    h(doc, "分层质量门槛")
    table(doc, "验收检查", ["层次", "必须通过", "失败处理"], [("压缩文件", "传输大小 Range ETag 本地SHA256及gzip CRC", "拒绝混合来源版本；未完成不进入发布"), ("解析", "读取数等于有效加隔离；定位和编码决策可查", "隔离异常；调查数量差异"), ("关系", "主键唯一 外键有效 映射完整且不跨商品去重", "停止发布；修正规则后隔离库重建"), ("清单", "所有产品属于互斥状态；未采集有原因", "保留全量清单，不用空记录冒充成功"), ("实体", "字段有当前证据；日期语义一致；无无依据合并", "保留待复核；未完成人工评价不批准实体"), ("复现", "相同输入重跑幂等；中断从检查点恢复", "检查事务和恢复点；不手改计数"), ("发布", "官方三项数量、独立源审计和数据库副本复核", "release命令失败退出；后续作业不读取生产中间库")], [2.5, 8.2, 5.5])
    table(doc, "本轮生产证据", ["项目", "值", "证据"], production_rows(FACTS), [3.6, 4.0, 8.6])
    table(doc, "本轮生产加工与采集状态", ["项目", "值", "依据"], processing_rows(FACTS), [3.4, 5.7, 7.1])
    table(doc, "本轮最终校验与发布", ["项目", "结果", "校验范围"], verification_rows(FACTS), [3.4, 5.7, 7.1])
    body(doc, entity_summary(FACTS))
    body(doc, cross_asin_example(FACTS))
    h(doc, "目录扩展与跨版本实例")
    body(doc, catalogue_summary(FACTS))
    table(doc, "五部作品的跨版本合并实例", ["IMDb作品", "两个ASIN", "来源中的版本差异", "原始定位"], version_example_rows(FACTS), [3.3, 3.7, 6.0, 3.2])
    body(doc, "完整实例在 reports/catalog_evidence/agent_verified_examples.json；每侧含 UCSD 行号、原始记录及文件 SHA256、IMDb 作品行、姓名行和同片角色行。两个商品映射至同一 movie_id，edition 仍按各自 ASIN 保存。表中仅展示五部不同作品，程序核验不等于独立人工评价。")
    alias_count = len(alias_rows(FACTS))
    total_alias_count = number(FACTS.get('examples', {}).get('person_alias_alignments'))
    h(doc, f"{alias_count}组人物别名实例")
    table(doc, "实际姓名变体与规范人物", ["来源署名", "IMDb规范名", "人物标识", "商品"], alias_rows(FACTS), [4.1, 4.5, 3.0, 4.6])
    body(doc, f"本表列出评论库存内的 {alias_count} 组实例；完整真实来源证据共 {total_alias_count} 组，库存外的补充来源商品单独保留并不写入生产实体。姓名变体来自有显式 IMDb 作品链接的商品演员字段。候选必须在该作品的 title.principals 中为 actor 或 actress，且只有一个 nconst 符合保守姓名关系：词序调整、保留至少两个姓名词的省略、重音符号差异、或仅一个长词的极小拼写差异。来源署名与 IMDb 规范署名均提交同一 nm ID，person_alias 分别保存原始写法。单独近似姓名不允许生成身份；同名不合并候选另保留。")
    h(doc, "复现新增证据通道")
    body(doc, "title.principals.tsv.gz 是 IMDb 官方主要演职员数据集；tconst 为作品编号，nconst 为人物编号，category 区分演员、导演等角色，ordering 只表示数据集排序，不能据此认定主演。这些公开文件均为滚动快照，每个文件的具体版本分别由 source_manifests.json 的 SHA256 固定，不使用不存在的语义版本，也不假定不同日期的快照完全同步。处理完整 gzip 流并验证 CRC、UTF8 和表头后，只在内存保留候选作品与人物的相关行；快照间缺失的关联不强行补造。")
    code(doc, '.venv/Scripts/python.exe scripts/build_real_evidence.py\n.venv/Scripts/python.exe scripts/build_catalog_evidence.py\n.venv/Scripts/python.exe scripts/finalize_production.py supplement --config config/local.example.json\n.venv/Scripts/python.exe scripts/finalize_production.py verify --config config/local.example.json\n.venv/Scripts/python.exe scripts/build_data_handoff.py --config config/local.example.json\n.venv/Scripts/python.exe scripts/review_assignment.py --config config/local.example.json --reuse-verified-quality')
    body(doc, "运行前将四个 IMDb gzip 和 UCSD 元数据置于配置对应的 D 盘 raw 目录；下载入口为 https://datasets.imdbws.com/title.principals.tsv.gz，按官方使用条件取得文件并保留下载信息。build_real_evidence 构建显式链接及人物别名；build_catalog_evidence 对评论清单内商品构建精确片名和同片人员的联合证据。config/local.example.json 的 supplemental_evidence 同时列出两份规范 JSONL。首次完整建仓使用 integrate；已有元数据的仓库使用 supplement 补入证据并立即重跑检验零新增、零更新、零隔离、零合并。任何源快照哈希错误均在写库前失败。最后 verify 对变化后的生产库重新做完整验收，不能复用旧哈希。")
    table(doc, "当前作品字段覆盖率", ["对象或字段", "非空数与分母", "证据状态"], coverage_rows(FACTS))
    body(doc, "作品字段以当前已确认商品映射中的不同作品为分母；全部商品识别率以产品清单为分母。有来源支持不代表已通过独立人工核验。仅知道年份时完整上映日期仍计为缺失；推断值单列，零分母的比例不定义。")
    body(doc, pdi_summary(FACTS), "人工标签状态：" + "；".join(f"{name} {value}" for name, value, _ in human_rows(FACTS)))
    h(doc, "执行质量和字段追查")
    code(doc, '.venv/Scripts/python.exe -m amazon_etl source-audit --source D:/datasets/amazon-movie-etl-entity-lineage/raw/movies.txt.gz --output reports/production/source_audit.json\n.venv/Scripts/python.exe -m amazon_etl quality --db D:/datasets/amazon-movie-etl-entity-lineage/warehouse.sqlite --output reports/production/quality.json --source-audit reports/production/source_audit.json --require-full\n.venv/Scripts/python.exe -m amazon_etl product --db D:/datasets/amazon-movie-etl-entity-lineage/warehouse.sqlite --product-id B000000001\n.venv/Scripts/python.exe -m amazon_etl lineage --db D:/datasets/amazon-movie-etl-entity-lineage/warehouse.sqlite --entity-type movie --entity-id MOVIE_ID --field title\n.venv/Scripts/python.exe -m amazon_etl person --db D:/datasets/amazon-movie-etl-entity-lineage/warehouse.sqlite --person-id PERSON_ID\n.venv/Scripts/python.exe -m amazon_etl impact --db D:/datasets/amazon-movie-etl-entity-lineage/warehouse.sqlite --source-id SOURCE_RECORD_ID')
    body(doc, "MOVIE_ID、PERSON_ID 和 SOURCE_RECORD_ID 是待替换的查询参数，先从真实表中取得标识，不能把示意字符串当作数据。lineage 返回最终值、所有候选、被采用标识、父节点、规则、来源 URL 与快照哈希。impact 返回来源影响的实体和字段，适合规划重算。")
    h(doc, "可恢复运行")
    steps(doc, ["记录中断前 source_file 与 ingest_checkpoint 的状态；预期最后一个已提交批次的序号可查。", "重新执行相同 ingest 命令；预期从已提交序号之后继续写入。", "执行 quality；预期读取等式与映射检查通过。", "再次执行相同 ingest；预期 status 为 noop 且 inserted_count 为 0。", "保存前后计数和运行日志；预期恢复结论有可复查证据。"])
    body(doc, "重启时仍需重扫 gzip 到恢复位置，属于时间换取简单可靠性的实现选择，不能声称按压缩字节随机跳转。中断不等于损坏，禁止为恢复而删除已提交原始记录或修改记录总数。若源文件 hash 或解析器版本变化，先建立新版本或隔离重建，不复用原检查点。")
    h(doc, "只发布经过复核的副本")
    code(doc, '.venv/Scripts/python.exe -m amazon_etl release --db D:/datasets/amazon-movie-etl-entity-lineage/warehouse.sqlite --output D:/datasets/amazon-movie-etl-entity-lineage/releases/raw_v1 --source-audit reports/production/source_audit.json')
    body(doc, "release 首先对源库执行完整检查，再用 SQLite backup 生成一致副本，对副本重新检查并输出 manifest.json、quality.json 和产品清单。发布路径已存在时拒绝覆盖。后续作业按 manifest 的 SHA256 校验只读 reviews.sqlite；不要直接复制仍在写入的数据库主文件而忽略 WAL。", "原始评论发布合格不等于电影人物实体已批准。当前实体 production_approved 保持 false，独立人工评价完成前，后续作业只可把实体映射作为候选。外部数据分发权限亦需单独核对，技术校验不授予内容再分发许可。")
    h(doc, "独立人工评价")
    body(doc, "电影和人物分别准备不少于 100 对，包含正例、负例及同名、翻拍、合集、缩写等难例。每行须有 pair_id、split=evaluation、annotation_origin=human、annotator、含时区的 annotated_at、evidence、布尔 label 及 left/right 对象；新增 annotation_method=manual_evidence_review 和 human_review_confirmed=true 表示本人逐对核对。旧脚本自动写出的 human 字段不能独立证明人工来源，必须重新核验。规则开发样本与评价样本分开；不允许把模型建议复制成真值。")
    body(doc, "当前评价文件尚未达到有效独立人工标注门槛，不能把已有脚本生成的标签当作人工真值。现成队列位于 reports/real_evidence/movie_evaluation_queue.jsonl 和 person_evaluation_queue.jsonl，各含 100 对候选；需要由标注人员在标注页面逐对核对来源并显式确认后导出。队列包含少量不在 SNAP 商品清单中的来源实例，只用于规则评价，不会据此增加生产商品。候选采用便利抽样，评价结果仅适用于所标样本，不能外推总体准确率。")
    body(doc, "推荐直接用浏览器打开 evaluation/index.html。页面使用 evaluation 中的建议队列，包含追加难例；不要用复制原始队列的命令覆盖已导出标签。已有文件先备份，再逐对核对来源、填写本人判断和证据、勾选本人复核确认并保存。分别导出电影和人物 JSONL 到 evaluation/movie_pairs.jsonl 与 person_pairs.jsonl；未核实的候选保持 label=null。")
    steps(doc, ["在编辑器中打开 evaluation/movie_pairs.jsonl；预期每行仍是一个完整 JSON 对象。", "保留 pair_id、split、left、right 和采样层字段；预期原始候选身份与证据未改变。", "打开 left/right 中的来源记录，核对 IMDb 标识、年份、导演和版本；预期形成独立判断。", "逐对本人核实后设置 annotation_origin=human、annotation_method=manual_evidence_review、human_review_confirmed=true，并填写 annotator；预期标注责任人明确。", "把 annotated_at 填为含时区的 ISO 时间，例如 2026-10-26T10:00:00+09:00；预期时间可解析。", "把 label 填为 JSON 布尔值 true 或 false；预期 true 表示同一实体，false 表示不同实体。", "把 evidence 填为核对过的 URL、记录号与判断依据；预期其他人可以复核，存疑项先保持未标注。", "对电影队列和人物队列逐对完成核对；预期各至少 100 对，并同时包含正例和负例。", "运行以下评价命令；预期输出样本分母、混淆矩阵、Precision、Recall、F1 和错误案例。"])
    code(doc, '.venv/Scripts/python.exe -m amazon_etl evaluate --input evaluation/movie_pairs.jsonl --entity-type movie\n.venv/Scripts/python.exe -m amazon_etl evaluate --input evaluation/person_pairs.jsonl --entity-type person')
    body(doc, "Precision 衡量自动合并中正确的比例，Recall 衡量真实应合并对被自动识别的比例，F1 综合二者；分母为零时相应指标为 NULL。评价只说明该样本，不能直接外推全量。还要抽查实际合并簇，确认没有 A 与 B、B 与 C 相似却把冲突的 A 与 C 间接合并。")


def faq(doc):
    h(doc, "常见问题与具体处理", 1)
    questions = [
        ("找不到模块或依赖版本不符", "命令使用了系统 Python、虚拟环境未安装项目或进入错误目录。", "进入仓库根目录，始终调用 .venv/Scripts/python.exe；执行 pip install -e 及开发依赖；不要混用另一个解释器。", "打印 sys.executable 和依赖版本，运行 pytest 后确认无导入错误。"),
        ("JSON 配置解析失败", "Windows 反斜线未转义、尾逗号或文件被另存为其他编码。", "用 UTF8 保存，路径改用正斜线，去掉尾逗号；按模板逐字段检查。", "用 json.loads 读取配置，运行 init 验证 db 路径可写。"),
        ("gzip CRC 或文件尾检查失败", "下载截断、分片内容改变或文件在导入时被覆盖。", "保留错误日志和分片清单；校验 HTTP Range、ETag、大小和分片哈希；在新路径重新取得完整源，不修改 gzip_verified。", "inspect_encoding 完整读到 EOF 通过，source_file 记录 gzip_verified=1。"),
        ("评论数量与官方基线不一致", "缺失数据、记录边界误判、用户异常隔离或实际下载来源版本不同。", "先核对源 hash 与大小，检查 read=valid+quarantine，抽查隔离原字节及相邻定位，再分析用户去重口径。", "官方三项分别有结论；不按目标数删除或复制记录；发布门槛失败时停止使用。"),
        ("中文或特殊字符显示异常", "源文件不是严格 UTF8，或日志终端未按 UTF8显示。", "先读 source_file.encoding_decision；保留 Latin1 可逆原值及源文件。日志用 UTF8 输出，任何修复另建规范字段和版本，不覆写原始文本。", "按原始偏移重取字节，验证编码转换可逆；质量报告未出现替换字符清洗。"),
        ("数据库被锁或写入突然变慢", "同时启动多个写者，磁盘或 OneDrive 同步争用，或者索引增大。", "只保留一个写入任务；把生产库放独立本地数据盘；检查剩余空间与 WAL；等待当前事务结束。", "查询进程和日志；恢复后 checkpoint 单调递增，完整性与外键检查通过。"),
        ("内存增长或质量检查很慢", "样本与全量索引规模不同，批次过大、使用 fetchall，或相关子查询缺少反向索引。", "用 psutil 记录 RSS，改用游标迭代；全量质量检查使用有界缓存、集合差集和一次扫描检查多个字段。assertion_edge 的 child_assertion_id 方向由 ix_assertion_edge_child 索引支持，可执行 init 为已有库补齐。", "用 EXPLAIN QUERY PLAN 确认反查使用索引；运行错误映射和非法字段回归，确认性能修改没有放宽质量门槛。"),
        ("HTTP 200 却没有有效商品数据", "验证码、软404、错误页或跳转到其他 ASIN。", "检查页面标题、验证标记、主 ASIN 和最终 URL；保留快照，状态写 blocked、not_found 或 parse_failed。", "对快照重新运行 parse_product_page，与审计 reason 一致；不增加绕过验证逻辑。"),
        ("大多数网页采集受限", "历史页面失效或站点拒绝自动访问。", "停止扩大试采；保留全部清单和逐项原因；评估允许的第三方和授权离线证据，分别报告来源。", "成功率分母仍是全部产品；离线和第三方不计入实时成功。"),
        ("标题相似的影片没有合并", "缺年份、导演外部标识或外部作品ID时证据不足。", "查看 merge_decision；补充可信来源后重算，或保留人工复核状态。不要为提高覆盖率降低为标题相同即合并。", "lineage 可显示新增证据；同名翻拍和续集回归测试仍通过。"),
        ("同一演员出现多个 person_id", "没有可信外部人物ID，姓名本身不足以消歧。", "核对作品、职业年代和可信人物页；有充分证据时补充 nm ID；无法确认继续隔离。", "别名、角色和来源完整，人工复核有证据，不能仅按缩写合并。"),
        ("上映年份为空但发售日期存在", "版本发售日与电影上映语义不同，不能互补。", "保留 edition.product_release_date；取得上映来源并先确认作品身份，再提交日期候选。", "precision 与日期一致，release_date 缺失原因可查，未人为补日期。"),
        ("重跑出现非零新增或旧事实仍影响结果", "输入载荷、采集时间、规则版本或source_id发生变化；也可能误查历史关系。", "比较 input_sha256、payload_sha256 和 source_id；区分历史版本新增与重复实体；业务统计改查当前有效视图。", "相同输入同规则的实体关系和候选数量不变，新增仅限运行审计；受影响字段能查询。"),
        ("PDI 静态检查通过但 Kitchen 运行失败", "XML 静态正确不证明插件和Java运行环境兼容；路径或参数也可能未设置。", "检查 PDI发行版、Java版本、ExecProcess/GetVariable插件和绝对路径；先Pan单步，再Kitchen子作业；保留真实日志。", "人为把Python参数改成错误路径时主作业必须失败，后续阶段不能运行；恢复参数后重新验收。当前清单状态：" + pdi_status(FACTS) + "。"),
        ("发布命令拒绝样本库", "官方全量基线是硬门槛，样本仅验证软件行为。", "不要修改基线常量；样本走 demo；完整源完成并通过校验后再发布新目录。", "release 对样本非零退出且未生成可用发布包，production报告 scope 正确。"),
    ]
    for title, cause, fix, verify in questions:
        h(doc, title)
        body(doc, "问题描述：" + title + "。", "产生原因：" + cause, "解决方案：" + fix, "验证方法：" + verify)


def manual(doc):
    h(doc, "人工操作与维护交接", 1)
    h(doc, "前置账号权限和资料")
    steps(doc, ["在课程公告中核对最终截止时间；记录公告日期作为排期依据。", "向教师核对 PDI 及当前替代实现的课程工具认可范围；保存确认依据。", "在 GitHub 仓库页面确认自己具有写权限；预期能够查看 origin 仓库而无需把令牌写入配置。", "在数据盘属性中检查可用空间；按源文件、数据库增长及发布副本预留容量。", "在数据提供方页面阅读下载、研究使用和再分发条件；保存访问日期及适用条款。", "确认已取得离线快照使用授权；没有授权时不导入和分发相应页面。"])
    h(doc, "本地配置和启动")
    steps(doc, ["打开仓库根目录 PowerShell；预期 git status 能识别仓库。", "创建并安装 .venv；预期版本检查输出约定依赖。", "复制本地配置模板；预期生成 config/local.json。", "编辑 source 路径；预期指向专用数据盘的 movies.txt.gz。", "编辑 db 路径；预期指向可写且不会同步争用的仓库文件。", "编辑 reports 路径；预期日志目录可创建。", "执行 pytest；预期所有已定义回归通过。", "执行 demo；预期单独演示库验收通过。", "执行正式下载；预期生成文件与带SHA256清单。", "执行正式 ingest；预期 source_file 最终 complete 或有明确失败状态。"])
    h(doc, "发布和回滚")
    body(doc, "大数据位置交接：作业允许完整数据较大时提交校验值、保存位置和恢复方法。完成生产 verify 后执行 scripts/build_data_handoff.py --config config/local.example.json，生成 reports/production/data_handoff.json。清单包含数据库与源文件 SHA256、字节数、实际路径、质量报告关联及恢复命令，不额外复制约22GB数据库。若存在未落盘 WAL、质量报告未通过或文件已变化，生成会失败。接收者停止写入后复制文件，使用 Get-FileHash 核对清单，再以 mode=ro 打开；源文件仍保留，可在新数据库路径重跑。可写路径后续变化时必须重新验证并生成清单。")
    steps(doc, ["运行 quality require full；预期官方数量与完整性通过。", "抽查隔离和质量问题分类；预期异常均有原因和原始定位。", "选择从未使用的新发布目录；预期目录不存在。", "运行 release 命令；预期副本复核后生成 manifest。", "重新计算发布数据库 SHA256；预期与 manifest 一致。", "在后续作业配置中指向只读发布副本；预期查询不能改写。", "记录后续作业使用的数据版本；预期分析结果能回到同一manifest。", "发现发布问题时切回上一份已核验只读版本；预期业务恢复且保留问题版本。", "在隔离路径修正并重建新版本；预期不覆盖已经交接的历史发布。"])
    h(doc, "查询验收中断后的续跑")
    body(doc, "scripts/finalize_production.py verify-queries --config config/local.example.json 可在原始回读、全量质量和实体审计均已通过后继续执行覆盖率、七条查询和交接前导出。入口会重新核对源文件，并拒绝数据库已变化、非空 WAL、报告失败或身份不符的情况。完整首次验收仍运行 verify。评分查询逐条读取原始评论，依据逻辑评论保存的代表记录筛选，避免小缓存下随机读取大文本表。")
    h(doc, "人工实体核验和 PDI 验收")
    steps(doc, ["从独立样本清单选择一个电影对；预期样本不属于规则开发集。", "打开该样本的证据来源；预期能核对作品年份导演与版本差异。", "填写真实标注人与时间；预期 annotation_origin 为 human。", "填写是否同一实体及证据；预期 label 是布尔值而非模型预测文本。", "对人物评价重复证据核实；预期达到独立100对并覆盖同名难例。", "运行评价命令；预期保留分母和错误案例。", "在 Spoon 打开一个转换；预期所有插件可识别且参数完整。", "在 Pan 运行固定最小样本；预期真实日志及非零错误传播符合设计。", "在 Kitchen 运行 J00；预期每个子任务按控制顺序运行。", "保存 PDI 日志与版本证据；预期 manifest 的未验证项有真实依据后才更新。"])
    h(doc, "文档批次更新")
    body(doc, "本文件为经用户明确确认更新两份 Word 文档的批次更新 V1.2.0，保留 V1.0.0、V1.1.0 修订记录。后续单次命令修改不自动更新正式技术文档；相关开发批次结束后由开发者确认是否同步，再按主版本、次版本、修订号升级并追加修订记录。技术栈、架构、部署和人工流程变化必须在确认更新批次中同步说明。来源修订和规则变化不得只改文档而不留代码与数据审计。")


def learning(doc):
    h(doc, "初学者背景与学习路线", 1)
    h(doc, "领域和工程基础")
    body(doc, "ETL 是 Extract、Transform、Load：取得源数据、按明确规则转换、写入可查询目标。原始层保存证据，暂存层结构化并隔离异常，集成层处理身份和冲突，目标层提供关系与血缘。每层保留源标识和批次，才能定位错误而不是仅看到最后表格。", "哈希是对字节内容计算的固定摘要，SHA256 相同可用于检查文件是否变化，但不证明来源事实真实。主键和外键保证结构一致性，也不证明同名人物就是同一个人。数据质量同时包含结构正确、语义正确、范围完整和可追溯，不能只看无报错。", "NULL、0 和空字符串含义不同：NULL 表示未知，0 是确定数字，空字符串是源中存在但没有文本。0/0 helpfulness 的比例未知，不能当作 0% 好评。跨版本相似评论属于不同商品上的原始行为，默认不跨商品去重。")
    h(doc, "建议学习顺序")
    table(doc, "学习路线与时间估算", ["阶段", "内容和练习", "建议时长与达成点"], [("基础命令", "目录 路径 虚拟环境 Git状态 退出码", "半天至1天；能独立安装和启动demo"), ("Python文件", "bytes与str 生成器 gzip 异常 上下文管理器", "1至2天；能解释CRC与流式边界"), ("数据库", "SELECT JOIN GROUP BY 主外键 索引 事务", "1至2天；能写计数与异常查询"), ("采集", "HTTP状态 robots 重定向 DOM JSONLD", "1天；能说明200验证页为何失败"), ("实体与血缘", "作品版本区分 同名消歧 候选及选择", "2至3天；能追查一个字段全部来源"), ("PDI", "作业转换差异 成败跳 参数 日志", "1至2天；能在本机验证单步和失败传播"), ("验收发布", "幂等 恢复 人工评价 发布副本", "1至2天；能独立完成小批次交接")], [3.0, 7.3, 5.9])
    body(doc, "以上是自学估算，不保证每位读者相同。初学者先在小样本理解各状态，再运行全量。面对数量或语义差异时应保留问题并查证，不能为追求表格完整填入猜测值。")
    h(doc, "官方资源与可核对材料")
    refs = [
        ("Stanford SNAP Movies", "https://snap.stanford.edu/data/web-Movies.html", "下载来源、字段与官方规模"),
        ("Python 文档", "https://docs.python.org/3.13/", "venv、sqlite3、gzip、hashlib和datetime"),
        ("SQLite 文档", "https://sqlite.org/docs.html", "事务、WAL、备份和SQL"),
        ("Scrapy 设置", "https://docs.scrapy.org/en/latest/topics/settings.html", "robots、并发、重试、缓存和请求间隔"),
        ("Scrapy AutoThrottle", "https://docs.scrapy.org/en/latest/topics/autothrottle.html", "自动限速与并发目标"),
        ("PDI 官方9.4源码", "https://github.com/pentaho/pentaho-kettle/tree/9.4", "XML步骤字段、Job与Transformation实现"),
        ("PDI CE 厂商安装指南", "https://pentaho.com/wp-content/uploads/2024/04/three-steps-to-install-pentaho-data-integration-ce.pdf", "64位Java先决条件、发行包解压和Windows启动"),
        ("UCSD Amazon 数据", "https://cseweb.ucsd.edu/~jmcauley/datasets/amazon_v2/", "2018辅助元数据范围与引用"),
        ("IMDb 数据集", "https://developer.imdb.com/non-commercial-datasets/", "非商业条件、作品年份和人物标识边界"),
        ("pytest 文档", "https://docs.pytest.org/en/stable/", "用例、临时目录、异常验证"),
        ("Git 文档", "https://git-scm.com/docs", "状态、差异、分支和远程"),
    ]
    for title, url, purpose in refs:
        doc.add_paragraph(title + "  " + url + "  " + purpose, "Doc Step")
    h(doc, "AI 辅助开发与人工责任")
    body(doc, "本次实现使用 Codex 辅助阅读作业计划、编写代码、构造明确标注的回归样本、审查代码并整理文档。模型输出不作为影片、人物和日期事实来源。技术验证来自实际命令、测试日志、可定位源记录和数据库检查，人工标注状态如实保留。", "项目负责人仍需审阅源使用条件、课程工具要求、生产数量差异、独立实体评价和最终发布门槛。没有执行的 PDI 引擎、未下载完成的数据和未核实的实体不能在报告中改写成完成。")


def main():
    doc = Document()
    build_styles(doc)
    setup(doc)
    front(doc)
    for writer in (orientation, stack, environment, operation, architecture, choices, gates, faq, manual, learning):
        writer(doc)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    doc.save(OUT)
    print(json.dumps({"output": str(OUT), "paragraphs": len(doc.paragraphs), "tables": len(doc.tables), "field_update_and_visual_qa_required": True}, ensure_ascii=False))


if __name__ == "__main__":
    main()
