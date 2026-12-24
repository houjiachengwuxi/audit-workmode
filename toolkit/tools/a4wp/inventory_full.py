#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Read-only full inventory for the audit workbook (for 工作簿盘点报告.md)."""
import json
import os
import re
import sys
import time
import warnings
import zipfile
from collections import Counter

warnings.filterwarnings("ignore")
import openpyxl

sys.stdout.reconfigure(encoding="utf-8")
ROOT = os.environ.get("A4WP_ROOT") or os.path.join(os.path.expanduser("~"), "a4wp")
SRC = os.path.join(ROOT, "src", "workbook.xlsx")
OUT = os.path.join(ROOT, "build", "inventory_full.json")

ERR_RE = re.compile(r"^#(REF!|DIV/0!|VALUE!|NAME\?|N/A|NUM!|NULL!|SPILL!|CALC!|GETTING_DATA)$", re.I)


def used_bbox(ws):
    r1 = c1 = 10 ** 9
    r2 = c2 = 0
    for row in ws.iter_rows():
        for c in row:
            if c.value is not None:
                r1 = min(r1, c.row)
                c1 = min(c1, c.column)
                r2 = max(r2, c.row)
                c2 = max(c2, c.column)
    if r2 == 0:
        return None
    return [r1, c1, r2, c2]


def parse_area(p):
    m = re.search(r"\$?([A-Z]+)\$?(\d+):\$?([A-Z]+)\$?(\d+)", str(p))
    if not m:
        return None
    c1, r1, c2, r2 = m.groups()
    return [int(r1), openpyxl.utils.column_index_from_string(c1), int(r2), openpyxl.utils.column_index_from_string(c2)]


t0 = time.time()
# --- formulas pass
wb_f = openpyxl.load_workbook(SRC, data_only=False)
formula_cells = {}
for ws in wb_f.worksheets:
    fs = []
    for row in ws.iter_rows():
        for c in row:
            v = c.value
            if isinstance(v, str) and v.startswith("="):
                fs.append((c.row, c.column, c.coordinate))
    formula_cells[ws.title] = fs
print("formulas pass %.1fs: total %d" % (time.time() - t0, sum(len(v) for v in formula_cells.values())))
# workbook-level metadata from formula pass
wb_meta = {
    "sheet_count": len(wb_f.sheetnames),
    "defined_names": len(list(wb_f.defined_names.keys())) if hasattr(wb_f.defined_names, "keys") else 0,
}
del wb_f

# --- zip package facts
pkg = Counter()
names = []
with zipfile.ZipFile(SRC) as z:
    names = z.namelist()
for n in names:
    if n.startswith("xl/media/") and not n.endswith("/"):
        pkg["media"] += 1
    if n.startswith("xl/activeX/") and n.endswith(".xml"):
        pkg["activeX"] += 1
    if n.startswith("xl/comments") and n.endswith(".xml"):
        pkg["comments_files"] += 1
    if n.startswith("xl/externalLinks/") and n.endswith(".xml"):
        pkg["external_links"] += 1
    if n.startswith("xl/drawings/") and n.endswith(".xml") and "vml" not in n:
        pkg["drawings_xml"] += 1
    if n.startswith("xl/charts/") and n.endswith(".xml"):
        pkg["charts"] += 1
    if n == "xl/calcChain.xml":
        pkg["calcChain"] += 1
    if n == "xl/vbaProject.bin":
        pkg["vba"] += 1
print("package facts", dict(pkg))

# --- values pass
t1 = time.time()
wb = openpyxl.load_workbook(SRC, data_only=True)
print("values pass %.1fs" % (time.time() - t1))

sheets = []
for idx, ws in enumerate(wb.worksheets, 1):
    title = ws.title
    fcells = formula_cells.get(title, [])
    fcoords = {(r, c) for r, c, _ in fcells}
    nonempty = 0
    missing_cache = []
    errors = []
    error_cells = []
    for row in ws.iter_rows():
        for c in row:
            v = c.value
            if v is None:
                if (c.row, c.column) in fcoords:
                    missing_cache.append(c.coordinate)
                continue
            nonempty += 1
            if isinstance(v, str) and ERR_RE.match(v.strip()):
                errors.append((c.coordinate, v.strip()))
    used = used_bbox(ws)
    pa = ws.print_area
    pa_list = pa if isinstance(pa, (list, tuple)) else ([pa] if pa else [])
    areas = [a for a in (parse_area(p) for p in pa_list) if a]
    eff = areas[0] if areas else used
    merged = [str(m) for m in ws.merged_cells.ranges]
    # hidden rows/cols
    hidden_rows = sorted(r for r, d in ws.row_dimensions.items() if d.hidden)
    hc = set()
    for k, d in ws.column_dimensions.items():
        if d.hidden:
            try:
                a = d.min or openpyxl.utils.column_index_from_string(k)
                b = d.max or a
            except Exception:
                a = b = openpyxl.utils.column_index_from_string(k)
            hc.update(range(a, b + 1))
    hidden_cols = sorted(hc)
    # hidden content state + blank rows/cols within effective area
    blank_rows = []
    hidden_nonempty = 0
    if eff:
        r1, c1, r2, c2 = eff
        for r in range(r1, r2 + 1):
            vals = [ws.cell(r, c).value for c in range(c1, c2 + 1)]
            has = any(v is not None for v in vals)
            if r in ws.row_dimensions and ws.row_dimensions[r].hidden and has:
                hidden_nonempty += 1
            if not has and not (r in ws.row_dimensions and ws.row_dimensions[r].hidden):
                blank_rows.append(r)
    # header info
    tr = ws.print_title_rows
    header_rows = None
    if tr:
        m = re.search(r"\$?(\d+):\$?(\d+)", str(tr))
        if m:
            header_rows = [int(m.group(1)), int(m.group(2))]
    top_rows = []
    for r in range(1, min(8, (ws.max_row or 8) + 1)):
        vals = []
        for c in range(1, min(16, (ws.max_column or 16) + 1)):
            v = ws.cell(r, c).value
            if isinstance(v, str) and v.strip():
                vals.append(v.strip())
            elif isinstance(v, (int, float)) and v not in (0,):
                vals.append(str(v))
        if vals:
            top_rows.append([r, " / ".join(vals)[:160]])
    oh = getattr(ws, "oddHeader", None)
    of = getattr(ws, "oddFooter", None)
    hf = {"header": "|".join((getattr(oh, k).text or "") for k in ("left", "center", "right")) if oh else "",
          "footer": "|".join((getattr(of, k).text or "") for k in ("left", "center", "right")) if of else ""}
    comments = 0
    try:
        comments = len(ws._comments) if getattr(ws, "_comments", None) else 0
    except Exception:
        pass
    hyperlinks = 0
    try:
        hyperlinks = len(ws._hyperlinks) if getattr(ws, "_hyperlinks", None) else 0
    except Exception:
        pass
    images = 0
    try:
        images = len(ws._images) if getattr(ws, "_images", None) else 0
    except Exception:
        pass
    tables = len(ws.tables) if hasattr(ws, "tables") else 0
    rec = {
        "index": idx, "name": title, "state": ws.sheet_state,
        "dimension": ws.dimensions, "used_bbox": used,
        "print_area": [str(x) for x in pa_list], "effective_area": eff,
        "nonempty": nonempty, "formula_count": len(fcells),
        "cached_missing": missing_cache[:40], "cached_missing_count": len(missing_cache),
        "error_count": len(errors), "errors": errors[:30],
        "orientation": str(ws.page_setup.orientation), "paper": ws.page_setup.paperSize,
        "scale": ws.page_setup.scale,
        "fit": bool(ws.sheet_properties.pageSetUpPr.fitToPage) if ws.sheet_properties.pageSetUpPr else False,
        "fit_w": ws.page_setup.fitToWidth, "fit_h": ws.page_setup.fitToHeight,
        "row_breaks": [b.id for b in ws.row_breaks.brk] if ws.row_breaks else [],
        "col_breaks": [b.id for b in ws.col_breaks.brk] if ws.col_breaks else [],
        "print_titles": str(tr) if tr else None, "print_title_rows": header_rows,
        "header_footer": hf, "top_rows": top_rows,
        "merged_total": len(merged),
        "hidden_rows": len(hidden_rows), "hidden_rows_range_sample": hidden_rows[:20],
        "hidden_cols": hidden_cols[:30], "hidden_nonempty_rows": hidden_nonempty,
        "blank_rows_count": len(blank_rows), "blank_rows_sample": blank_rows[:15],
        "comments": comments, "hyperlinks": hyperlinks, "images": images, "tables": tables,
        "merged_sample": merged[:12],
    }
    sheets.append(rec)

out = {"source": SRC, "package": dict(pkg), "defined_names": wb_meta["defined_names"], "sheets": sheets}
json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
vis = [s for s in sheets if s["state"] == "visible"]
print("wrote", OUT, "sheets", len(sheets), "visible", len(vis))
print("visible formula", sum(s["formula_count"] for s in vis), "missing cache", sum(s["cached_missing_count"] for s in vis),
      "errors", sum(s["error_count"] for s in vis))
print("sheets with missing cache:", [(s["name"], s["cached_missing_count"]) for s in vis if s["cached_missing_count"]][:20])
print("sheets with errors:", [(s["name"], s["error_count"], s["errors"][:2]) for s in vis if s["error_count"]][:30])
print("visible objects: comments", sum(s["comments"] for s in vis), "hyperlinks", sum(s["hyperlinks"] for s in vis),
      "images", sum(s["images"] for s in vis), "print_titles", sum(1 for s in vis if s["print_titles"]))
print("header/footer non-empty:", [(s["name"], s["header_footer"]) for s in vis if any(s["header_footer"].values())][:10])
