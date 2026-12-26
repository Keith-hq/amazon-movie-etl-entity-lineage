"""Create an unversioned course report copy.

This removes document-level revision metadata only. Product/edition versions,
software dependency versions, and rule versions remain because they describe
the data and implementation rather than the document identity.
"""
from __future__ import annotations

from pathlib import Path
from docx import Document


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "docs" / "Amazon电影评论ETL项目报告_V1.4.0.docx"
OUTPUT = ROOT / "docs" / "Amazon电影评论ETL项目报告.docx"


def remove_element(element) -> None:
    parent = element.getparent()
    if parent is not None:
        parent.remove(element)


def main() -> None:
    document = Document(SOURCE)

    # Remove the cover row that labels the report with a document version.
    for table in document.tables:
        for row in list(table.rows):
            if row.cells and row.cells[0].text.strip() == "报告版本":
                remove_element(row._tr)

    # Remove the document revision-history section and its static TOC entry.
    for paragraph in list(document.paragraphs):
        if "文档修订记录" in paragraph.text:
            remove_element(paragraph._p)
    for table in list(document.tables):
        header = " | ".join(cell.text.strip() for cell in table.rows[0].cells) if table.rows else ""
        if "版本" in header and "修订内容" in header:
            remove_element(table._element)

    # The footer keeps the page field but drops the document version prefix.
    for section in document.sections:
        for paragraph in list(section.footer.paragraphs):
            for run in list(paragraph.runs):
                if run.text.strip().startswith("V1."):
                    remove_element(run._r)

    # Avoid describing the removed revision history in the closing paragraph.
    for paragraph in document.paragraphs:
        if "文档修订分别保留证据" in paragraph.text:
            for run in paragraph.runs:
                run.text = run.text.replace("生产报告、独立评价和文档修订分别保留证据", "生产报告和独立评价分别保留证据")

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    document.save(OUTPUT)

    check = Document(OUTPUT)
    text = []
    text.extend(paragraph.text for paragraph in check.paragraphs)
    text.extend(cell.text for table in check.tables for row in table.rows for cell in row.cells)
    text.extend(paragraph.text for section in check.sections for paragraph in section.header.paragraphs)
    text.extend(paragraph.text for section in check.sections for paragraph in section.footer.paragraphs)
    joined = "\n".join(text)
    forbidden = ("V1.0.0", "V1.1.0", "V1.2.0", "V1.3.0", "V1.4.0", "报告版本", "文档修订记录")
    remaining = [term for term in forbidden if term in joined]
    if remaining:
        raise RuntimeError("Document-level version markers remain: " + ", ".join(remaining))
    print(OUTPUT)


if __name__ == "__main__":
    main()
