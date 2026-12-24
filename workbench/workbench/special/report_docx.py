"""专项报告 .docx 导出（下一轮建议 #3，2026-11-20）。

复用 python-docx 将 Markdown 报告草稿转为 Word 文档（标题/粗体/表格/列表）；
与 Markdown 版共用同一 data_refs 源——改动底稿 → 重跑 assemble_report → 重出 docx。
"""
from __future__ import annotations

import re
from pathlib import Path


def markdown_to_docx(md_text: str, out_path: Path, *, title: str = "") -> dict:
    """Markdown 报告 → .docx（标题/粗体/表格逐段转换）。"""
    from docx import Document

    doc = Document()
    if title:
        doc.add_heading(title, level=0)
    lines = md_text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        # 表格块
        if line.startswith("|"):
            table_lines = []
            while i < len(lines) and lines[i].startswith("|"):
                table_lines.append(lines[i])
                i += 1
            i -= 1  # 外层 +1
            _add_table(doc, table_lines)
        # 标题
        elif line.startswith("#"):
            level = len(line) - len(line.lstrip("#"))
            doc.add_heading(line.lstrip("#").strip(), level=min(level, 4))
        # 列表
        elif line.strip().startswith("- ") or line.strip().startswith("* "):
            text = line.strip()[2:].strip()
            _add_rich_paragraph(doc, text, style="List Bullet")
        # 普通段落
        elif line.strip():
            _add_rich_paragraph(doc, line.strip())
        i += 1
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out_path))
    return {"path": str(out_path), "paragraphs": len(doc.paragraphs),
            "tables": len(doc.tables)}


def _add_table(doc, table_lines: list[str]) -> None:
    """把 Markdown 表格行转为 docx 表格。"""
    parsed = []
    for line in table_lines:
        cells = [c.strip() for c in line.strip("|").split("|")]
        if all(set(c) <= {"-", ":", " "} for c in cells if c):
            continue  # 跳过分隔行
        parsed.append(cells)
    if not parsed:
        return
    ncols = max(len(r) for r in parsed)
    table = doc.add_table(rows=len(parsed), cols=ncols, style="Table Grid")
    for ri, row in enumerate(parsed):
        for ci, cell in enumerate(row):
            if ci < ncols:
                table.rows[ri].cells[ci].text = cell
    if len(parsed) > 1:
        for cell in table.rows[0].cells:
            for run in cell.paragraphs[0].runs:
                run.bold = True


def _add_rich_paragraph(doc, text: str, style: str = "") -> None:
    """处理 **粗体** 与普通文本混合的段落。"""
    p = doc.add_paragraph(style=style or None)
    parts = re.split(r"(\*\*[^*]+\*\*)", text)
    for part in parts:
        if part.startswith("**") and part.endswith("**"):
            p.add_run(part[2:-2]).bold = True
        elif part:
            p.add_run(part)
