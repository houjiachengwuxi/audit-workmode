#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Generate v3 report-style LaTeX body files for visible sheets (clean report typography)."""
import json, os, shutil, sys, time, warnings, traceback
warnings.filterwarnings("ignore")
sys.stdout.reconfigure(encoding="utf-8")
ROOT = os.environ.get("A4WP_ROOT") or os.path.join(os.path.expanduser("~"), "a4wp")
sys.path.insert(0, os.path.join(ROOT, "tools"))
import openpyxl
import textable_report_v3 as tr

STAGE = os.path.join(ROOT, "out_stage_v3")
SHEETS_DIR = os.path.join(STAGE, "sheets")
STYLES_DIR = os.path.join(STAGE, "styles")
WRAP_DIR = os.path.join(ROOT, "build_v3", "wrappers")
AUX_DIR = os.path.join(ROOT, "build_v3", "pdf_aux")
for d in (SHEETS_DIR, STYLES_DIR, WRAP_DIR, AUX_DIR):
    os.makedirs(d, exist_ok=True)
shutil.copyfile(os.path.join(ROOT, "tools", "auditwp_v3.sty"), os.path.join(STYLES_DIR, "auditwp.sty"))

SRC = os.path.join(ROOT, "src", "workbook.xlsx")
inv = json.load(open(os.path.join(ROOT, "build", "inventory_full.json"), encoding="utf-8"))
inv_by = {s["name"]: s for s in inv["sheets"]}
ONLY = set(sys.argv[1:]) if len(sys.argv) > 1 else None

t0 = time.time()
wb = openpyxl.load_workbook(SRC, data_only=True)
print("loaded in %.1fs" % (time.time() - t0), flush=True)
items = []
seq = 0
for ws in wb.worksheets:
    if ws.sheet_state != "visible":
        continue
    seq += 1
    name = ws.title
    code = "s%03d" % seq
    if ONLY and code not in ONLY and name not in ONLY:
        continue
    t1 = time.time()
    err = None
    try:
        grid, model = tr.build_model(ws, name, inv_by[name])
        if model.get("skip"):
            body = "\\par\\noindent 本表为未填写底稿模板，已按要求不打印。\\par\n"
        else:
            body = tr.render_sheet_latex(grid, model, model["orientation"])
    except Exception as e:
        err = traceback.format_exc()
        print("GEN ERROR", name, repr(e))
        print(err[:1500])
        model = {"sheet": name, "index": name, "family": "error", "orientation": "portrait", "title": name}
        body = "\\par error\\par\n"
    open(os.path.join(SHEETS_DIR, code + ".tex"), "w", encoding="utf-8").write(body + "\n")
    land = bool(model.get("orientation") == "landscape")
    if land:
        geo = "a4paper,landscape,left=12mm,right=12mm,top=18mm,bottom=15mm,headheight=14pt,headsep=5mm,footskip=7mm"
    else:
        geo = "a4paper,portrait,left=18mm,right=18mm,top=21mm,bottom=17mm,headheight=14pt,headsep=5mm,footskip=8mm"
    open(os.path.join(WRAP_DIR, code + ".tex"), "w", encoding="utf-8").write(
        "\\documentclass[UTF8,a4paper,10pt]{ctexart}\n\\usepackage{auditwp}\n\\geometry{%s}\n\\begin{document}\n\\thispagestyle{firstpage}\n\\input{sheets/%s.tex}\n\\end{document}\n" % (geo, code))

    def block_summary(blocks):
        res = []
        for b in blocks or []:
            if b.get("type") == "table":
                res.append({"type": "table", "rows": len(b["rows"]), "cols": len(b["cols"]),
                            "header_rows": b.get("header_rows", 0)})
            else:
                res.append({"type": b.get("type"), "text": str(b.get("text", ""))[:120]})
        return res

    iv = inv_by.get(name, {})
    items.append({
        "seq": seq, "code": code, "name": name, "state": "skipped" if model.get("skip") else "visible",
        "skip_reason": model.get("skip_reason"),
        "index_in_workbook": iv.get("index"),
        "source_area": iv.get("effective_area"), "print_area_declared": iv.get("print_area"),
        "print_titles": iv.get("print_titles"),
        "formula_count": iv.get("formula_count", 0),
        "cached_missing_count": iv.get("cached_missing_count", 0),
        "error_count": iv.get("error_count", 0), "errors_sample": iv.get("errors", [])[:8],
        "hidden_rows": iv.get("hidden_rows", 0), "hidden_cols": len(iv.get("hidden_cols", [])),
        "blank_rows_count": iv.get("blank_rows_count", 0),
        "family": model.get("family"), "orientation": model.get("orientation"),
        "title": model.get("title"), "index": model.get("index"),
        "has_procedure": bool(model.get("has_procedure")),
        "procedure_source": model.get("procedure_source"),
        "has_notes": bool(model.get("has_notes")),
        "note_title": model.get("note_title"),
        "adjustment_empty": model.get("adjustment_empty"),
        "omitted_blank_rows": len(model.get("_omitted_rows_all", [])),
        "omitted_zero_rows": len(model.get("omitted_zero_rows", [])),
        "omitted_empty_cols": model.get("omitted_empty_cols", []),
        "header_rows_consumed": model.get("_header_used_rows", []),
        "hidden_zero_rows": model.get("hidden_zero_rows", []),
        "hidden_zero_sections": model.get("hidden_zero_sections", []),
        "omitted_adjustment_rows": len(model.get("omitted_adjustment_rows", [])),
        "omitted_rows_detail": sorted(set(model.get("_omitted_rows_all", [])) | set(model.get("omitted_zero_rows", [])) | set(model.get("omitted_adjustment_rows", []))),
        "procedure_blocks": block_summary(model.get("procedure")),
        "workspace_blocks": block_summary(model.get("workspace")),
        "notes_blocks": block_summary(model.get("notes")),
        "gen_error": err, "gen_s": round(time.time() - t1, 2),
    })
items_path = os.path.join(ROOT, "build_v3", "items_v3.json")
if ONLY and os.path.exists(items_path):
    old = {x["code"]: x for x in json.load(open(items_path, encoding="utf-8"))}
    for x in items:
        old[x["code"]] = x
    items = sorted(old.values(), key=lambda x: x["code"])
json.dump(items, open(items_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("generated %d sheets in %.1fs; errors=%d; skipped=%d" % (
    len(items), time.time() - t0, sum(1 for x in items if x["gen_error"]), sum(1 for x in items if x["state"] == "skipped")))
if ONLY:
    for x in items:
        if x["code"] in ONLY or x["name"] in ONLY:
            print(x["code"], x["name"], x["family"], x["orientation"], "proc", x["has_procedure"], "notes", x["has_notes"],
                  "work", [(b["type"], b.get("rows"), b.get("cols")) for b in x["workspace_blocks"]][:6])
