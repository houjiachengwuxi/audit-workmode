#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Assemble v2 per-sheet PDFs -> main.tex(pdfpages) -> footer stamp + bookmarks -> final PDF."""
import json, os, shutil, subprocess, sys, time
sys.stdout.reconfigure(encoding="utf-8")
ROOT = os.environ.get("A4WP_ROOT") or os.path.join(os.path.expanduser("~"), "a4wp")
STAGE = os.path.join(ROOT, "out_stage_v3")
PDFS_DIR = os.path.join(STAGE, "pdf_sheets")
MAIN_AUX = os.path.join(ROOT, "build_v3", "main_aux")
BIN = os.environ.get("A4WP_TEX_BIN") or ""
os.makedirs(PDFS_DIR, exist_ok=True)
os.makedirs(MAIN_AUX, exist_ok=True)
for _f in os.listdir(PDFS_DIR):
    os.remove(os.path.join(PDFS_DIR, _f))
FINAL_NAME = os.environ.get("A4WP_PDF_NAME") or "东林操作系统_示例被审计单位2025年审_A4_报告式LaTeX.pdf"
FINAL_LOCAL = os.path.join(STAGE, FINAL_NAME)
import fitz

items = json.load(open(os.path.join(ROOT, "build_v3", "items_v3.json"), encoding="utf-8"))
stats = {x["code"]: x for x in json.load(open(os.path.join(ROOT, "build_v3", "compile_stats.json"), encoding="utf-8"))}
items = sorted(items, key=lambda x: x["seq"])
ok = []
missing = []
skipped = [it["name"] for it in items if it.get("state") == "skipped"]
items = [it for it in items if it.get("state") != "skipped"]
for it in items:
    st = stats.get(it["code"], {})
    p = os.path.join(ROOT, "build_v3", "pdf", it["code"] + ".pdf")
    if st.get("rc") == 0 and st.get("pages", -1) > 0 and os.path.exists(p):
        it["pages"] = st["pages"]
        ok.append(it)
        shutil.copyfile(p, os.path.join(PDFS_DIR, it["code"] + ".pdf"))
    else:
        missing.append(it["name"])
print("assembling %d/%d sheets; missing=%s" % (len(ok), len(items), missing), flush=True)


def esc_title(s):
    return s.replace("\\", "").replace("{", "(").replace("}", ")").replace("|", "｜").replace("%", "％").replace("#", "＃").replace("&", "＆").replace("_", "＿")


lines = [r"\documentclass[UTF8,a4paper,10pt]{ctexart}",
         r"\usepackage{pdfpages}",
         r"\usepackage[hidelinks,bookmarksnumbered,bookmarksopen=true]{hyperref}",
         r"\usepackage[a4paper,margin=0pt]{geometry}",
         r"\pagestyle{empty}",
         r"\begin{document}"]
for k, it in enumerate(ok, 1):
    title = "%03d %s" % (it["seq"], it["name"])
    lines.append(r"\includepdf[pages=-,noautoscale,fitpaper=true,addtotoc={1,section,1,{%s},sec%d}]{pdf_sheets/%s.pdf}" % (
        esc_title(title), k, it["code"]))
lines.append(r"\end{document}")
main_tex = os.path.join(STAGE, "main.tex")
open(main_tex, "w", encoding="utf-8").write("\n".join(lines) + "\n")

total_pages = sum(it["pages"] for it in ok)
# Direct PyMuPDF merge keeps each sheet's A4 portrait/landscape page size exactly.
# (main.tex is kept as a reproducible pdfpages source, but xelatex+pdfpages fitpaper
# would flatten every page to the document paper size, losing landscape sheets.)
doc = fitz.open()
for it in ok:
    src = fitz.open(os.path.join(PDFS_DIR, it["code"] + ".pdf"))
    doc.insert_pdf(src)
    src.close()
source = "direct PyMuPDF merge (main.tex retained as source manifest)"
print("assembled pages:", doc.page_count, "expected:", total_pages, "via", source, flush=True)

# ranges
ranges = []
cur = 1
for it in ok:
    ranges.append((cur, cur + it["pages"] - 1, it))
    cur += it["pages"]
toc = []
for (a, b, it) in ranges:
    toc.append([1, "%03d %s" % (it["seq"], it["name"]), a])

# stamp footers: single left running line only (no global "第 N 页 / 共 M 页")
for pi, page in enumerate(doc, 1):
    a, b, it = next(r for r in ranges if r[0] <= pi <= r[1])
    W, H = page.rect.width, page.rect.height
    left = "东林操作系统 2025 年审 ｜ 工作表：%s（本表第 %d/%d 页）" % (it["name"], pi - a + 1, b - a + 1)
    page.insert_textbox(fitz.Rect(30, H - 19, W - 30, H - 4), left, fontsize=6.2, fontname="china-s",
                        align=fitz.TEXT_ALIGN_LEFT, color=(0.36, 0.36, 0.36))
doc.set_toc(toc)
doc.set_metadata({
    "title": "东林操作系统_示例被审计单位2025年审（A4 报告式 LaTeX / v3）",
    "author": "示例被审计单位 2025 年审项目组",
    "subject": "审计工作底稿 A4 报告式 LaTeX/PDF 导出 v3",
    "keywords": "审计底稿, 东林操作系统, LaTeX, XeLaTeX, 报告式, v3",
    "creator": "textable_report_v3.py + XeLaTeX + PyMuPDF",
    "producer": "XeLaTeX (MiKTeX) + PyMuPDF",
})
doc.save(FINAL_LOCAL, garbage=3, deflate=True)
n = doc.page_count
doc.close()
sz = os.path.getsize(FINAL_LOCAL)
print("final PDF:", FINAL_LOCAL, "pages", n, "size %.2f MB" % (sz / 1048576))
json.dump({"final": FINAL_LOCAL, "source": source, "pages": total_pages, "missing_sheets": missing,
           "skipped_sheets": skipped,
           "sheets": [{"seq": it["seq"], "code": it["code"], "name": it["name"], "start": a, "end": b, "pages": it["pages"],
                       "orientation": it.get("orientation"), "family": it.get("family")} for (a, b, it) in ranges]},
          open(os.path.join(ROOT, "build_v3", "page_ranges.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
