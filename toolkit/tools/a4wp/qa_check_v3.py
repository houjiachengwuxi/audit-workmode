#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""QA checks on v3 final PDF: A4/sizes, footers, running headers, bookmarks, amount/CJK coverage."""
import json, os, re, sys, time, warnings
warnings.filterwarnings("ignore")
sys.stdout.reconfigure(encoding="utf-8")
ROOT = os.environ.get("A4WP_ROOT") or os.path.join(os.path.expanduser("~"), "a4wp")
sys.path.insert(0, os.path.join(ROOT, "tools"))
import openpyxl
import fitz
import textable_report_v3 as tt

AMOUNT_RE = re.compile(r"\d{1,3}(?:,\d{3})+\.\d{2}")
inv = json.load(open(os.path.join(ROOT, "build", "inventory_full.json"), encoding="utf-8"))
inv_by = {s["name"]: s for s in inv["sheets"]}
pr = json.load(open(os.path.join(ROOT, "build_v3", "page_ranges.json"), encoding="utf-8"))
items_all = json.load(open(os.path.join(ROOT, "build_v3", "items_v3.json"), encoding="utf-8"))
items = {x["name"]: x for x in items_all}
stats = {x["code"]: x for x in json.load(open(os.path.join(ROOT, "build_v3", "compile_stats.json"), encoding="utf-8"))}
doc = fitz.open(pr["final"])
pages_text = [p.get_text() for p in doc]
print("final pages", doc.page_count, "toc entries", len(doc.get_toc()))

# ---------------------------------------------------------------- global checks
sizes = {}
for i, p in enumerate(doc, 1):
    key = (round(p.rect.width), round(p.rect.height))
    sizes[key] = sizes.get(key, 0) + 1
a4_ok = all(k in ((595, 842), (842, 595)) for k in sizes)
N = doc.page_count
footer_missing = []
footer_stray = []
header_missing = []
for s in pr["sheets"]:
    a, b = s["start"], s["end"]
    n = b - a + 1
    for i in range(a, b + 1):
        t = pages_text[i - 1]
        nt = re.sub(r"\s+", "", t)
        k = i - a + 1
        if ("工作表：" not in t and "工作表:" not in t) or ("本表第%d/%d页" % (k, n)) not in nt:
            footer_missing.append(i)
        if re.search(r"第\s*\d+\s*页\s*/\s*共\s*\d+\s*页", t):
            footer_stray.append(i)
        if i == a:
            if "无锡东林会计师事务所" not in t:
                header_missing.append((i, "first"))
        else:
            if "续" not in t:
                header_missing.append((i, "cont"))
toc = doc.get_toc()
toc_map = {t[1]: t[2] for t in toc}
toc_bad = []
for s in pr["sheets"]:
    title = "%03d %s" % (s["seq"], s["name"])
    if toc_map.get(title) != s["start"]:
        toc_bad.append((title, s["start"], toc_map.get(title)))
order_ok = [t[1] for t in toc] == ["%03d %s" % (s["seq"], s["name"]) for s in pr["sheets"]]

# "待签" must never be printed (replaced by a 3cm signature rule); no global page counter anywhere
wait_sign_pages = [i for i, t in enumerate(pages_text, 1) if "待签" in t]
global_counter = [i for i, t in enumerate(pages_text, 1) if re.search(r"第\s*\d+\s*页\s*/\s*共\s*\d+\s*页", t)]
print("sizes", sizes, "A4 ok", a4_ok)
print("footer missing", len(footer_missing), footer_missing[:10], "| stray global page counter", len(footer_stray), footer_stray[:5])
print("header missing", len(header_missing), header_missing[:10], "| toc mismatch", len(toc_bad), toc_bad[:5], "| toc order", order_ok)
print("待签 printed on pages:", len(wait_sign_pages), wait_sign_pages[:5], "| pages with 第N页/共M页:", len(global_counter))

wb = openpyxl.load_workbook(os.path.join(ROOT, "src", "workbook.xlsx"), data_only=True)
per = []
tot_amt = tot_miss_amt = tot_cjk = tot_miss_cjk = 0
for s in pr["sheets"]:
    name = s["name"]
    ws = wb[name]
    iv = inv_by[name]
    it = items[name]
    r1, c1, r2, c2 = iv["effective_area"]
    hr = {r for r, d in ws.row_dimensions.items() if d.hidden}
    hr |= set(it.get("hidden_zero_rows") or [])
    hc = set()
    for k, d in ws.column_dimensions.items():
        if d.hidden:
            try:
                a = d.min or openpyxl.utils.column_index_from_string(k); b = d.max or a
            except Exception:
                a = b = openpyxl.utils.column_index_from_string(k)
            hc.update(range(a, b + 1))
    amt = set()
    cjk = set()
    for r in range(r1, r2 + 1):
        if r in hr:
            continue
        for c in range(c1, c2 + 1):
            if c in hc:
                continue
            cell = ws.cell(r, c)
            if cell.value is None:
                continue
            t = tt.fmt_value(cell.value, cell.number_format, bool(getattr(ws.sheet_view, "showZeros", True)))
            if not t:
                continue
            amt.update(AMOUNT_RE.findall(t))
            for ch in t:
                if "\u4e00" <= ch <= "\u9fff":
                    cjk.add(ch)
    txt = "\n".join(pages_text[s["start"] - 1:s["end"]])
    norm = re.sub(r"\s+", "", txt)
    # the literal placeholder 待签 is intentionally never printed (rendered as a 3cm rule)
    miss_a = sorted(a for a in amt if a not in norm)
    miss_c = sorted(ch for ch in cjk if ch not in txt and ch not in "待签")
    # characters of omitted empty column headers / omitted empty rows are expected to be absent
    omitted_headers = "".join(oc.get("header", "") for oc in it.get("omitted_empty_cols", []))
    omitted_row_set = set(it.get("omitted_rows_detail", []))
    omitted_text = omitted_headers
    if omitted_row_set:
        for rr in omitted_row_set:
            if rr < r1 or rr > r2 or rr in hr:
                continue
            for cc in range(c1, c2 + 1):
                if cc in hc:
                    continue
                val = ws.cell(rr, cc).value
                if isinstance(val, str):
                    omitted_text += val
    # first-page header meta (client / index / title) repeats characters of consumed header rows
    meta_text = "".join(str(x or "") for x in (it.get("title"), it.get("index")))
    # rows consumed as the sheet header block: part of their text goes to the header meta only
    for rr in it.get("header_rows_consumed", []) or []:
        if rr < r1 or rr > r2 or rr in hr:
            continue
        for cc in range(c1, c2 + 1):
            if cc in hc:
                continue
            val = ws.cell(rr, cc).value
            if isinstance(val, str):
                meta_text += val
    explained_c = sorted(ch for ch in miss_c if ch in omitted_text or ch in meta_text)
    unexplained_c = sorted(ch for ch in miss_c if ch not in explained_c)
    tot_amt += len(amt); tot_miss_amt += len(miss_a)
    tot_cjk += len(cjk); tot_miss_cjk += len(miss_c)
    st = stats.get(s["code"], {})
    per.append({"seq": s["seq"], "code": s["code"], "name": name, "pages": s["pages"], "start": s["start"], "end": s["end"],
                "orientation": s.get("orientation"), "family": s.get("family"),
                "amounts": len(amt), "missing_amounts": miss_a[:30], "missing_amounts_n": len(miss_a),
                "cjk_missing_n": len(miss_c), "cjk_missing": "".join(miss_c[:40]),
                "cjk_explained_by_omitted": "".join(explained_c),
                "cjk_unexplained": "".join(unexplained_c),
                "overfull": st.get("overfull", 0), "missing_glyphs": st.get("missing_n", 0),
                "rc": st.get("rc")})
miss_sheets = [x for x in per if x["missing_amounts_n"]]
cjk_sheets = [x for x in per if x["cjk_missing_n"]]
unexp_sheets = [x for x in per if x["cjk_unexplained"]]
ov = [x for x in per if x["overfull"]]
mg = [x for x in per if x["missing_glyphs"]]
skipped = [{"seq": x["seq"], "code": x["code"], "name": x["name"], "family": x["family"],
            "reason": x.get("skip_reason")} for x in items_all if x.get("state") == "skipped"]
print("amounts total unique/tokens %d missing %d; sheets with missing amounts: %d" % (tot_amt, tot_miss_amt, len(miss_sheets)))
for x in miss_sheets[:30]:
    print("  MISS AMT", x["name"], x["missing_amounts_n"], x["missing_amounts"][:6])
print("CJK chars total %d missing %d; sheets with missing CJK: %d; explained: %d; unexplained: %d" % (
    tot_cjk, tot_miss_cjk, len(cjk_sheets), len(cjk_sheets) - len(unexp_sheets), len(unexp_sheets)))
for x in unexp_sheets[:30]:
    print("  MISS CJK", x["name"], x["cjk_missing_n"], x["cjk_unexplained"], "explained:", x["cjk_explained_by_omitted"])
nhz = sum(len(items[x["name"]].get("hidden_zero_rows") or []) for x in per)
nsz = sum(len(items[x["name"]].get("hidden_zero_sections") or []) for x in per)
nsz_sheets = sum(1 for x in per if items[x["name"]].get("hidden_zero_sections"))
print("hidden zero-value sub-sections: %d sections in %d sheets, %d source rows not printed (零值隐藏)" % (nsz, nsz_sheets, nhz))
print("overfull sheets", len(ov), "total", sum(x["overfull"] for x in ov), [(x["name"], x["overfull"]) for x in ov[:30]])
print("missing glyph sheets", len(mg), [(x["name"], x["missing_glyphs"]) for x in mg[:20]])
print("compile failures", [x["name"] for x in per if x["rc"] != 0])
print("excluded (未填写底稿，不打印):", len(skipped), "| total workbook visible sheets =", len(items_all))
json.dump({"pages": N, "sizes": {str(k): v for k, v in sizes.items()}, "a4_ok": a4_ok,
           "footer_missing": footer_missing, "footer_stray_global_counter": footer_stray,
           "header_missing": header_missing,
           "toc_entries": len(toc), "toc_bad": toc_bad, "toc_order_ok": order_ok,
           "daizhen_pages": wait_sign_pages, "pages_with_global_counter": global_counter,
           "amounts_total": tot_amt, "amounts_missing": tot_miss_amt, "amounts_sheets_missing": len(miss_sheets),
           "cjk_total": tot_cjk, "cjk_missing": tot_miss_cjk,
           "sheets_missing_amounts": len(miss_sheets), "sheets_cjk_missing": len(cjk_sheets),
           "sheets_cjk_unexplained": len(unexp_sheets),
           "overfull_sheets": [(x["name"], x["overfull"]) for x in ov],
           "missing_glyph_sheets": [(x["name"], x["missing_glyphs"]) for x in mg],
           "skipped_sheets": skipped,
           "hidden_zero_sections_total": nsz, "hidden_zero_sections_sheets": nsz_sheets,
           "hidden_zero_rows_total": nhz,
           "visible_sheets_total": len(items_all), "printed_sheets": len(per),
           "per_sheet": per}, open(os.path.join(ROOT, "build_v3", "qa_results.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
