#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Export v3 sample pages (PDF per sheet page + PNG) into out_stage_v3/样张."""
import json, os, sys
sys.stdout.reconfigure(encoding="utf-8")
ROOT = os.environ.get("A4WP_ROOT") or os.path.join(os.path.expanduser("~"), "a4wp")
STAGE = os.path.join(ROOT, "out_stage_v3")
OUT_PDF = os.path.join(STAGE, "样张", "PDF")
OUT_PNG = os.path.join(STAGE, "样张", "PNG")
for d in (OUT_PDF, OUT_PNG):
    os.makedirs(d, exist_ok=True)
import fitz
pr = json.load(open(os.path.join(ROOT, "build_v3", "page_ranges.json"), encoding="utf-8"))
sh = {x["name"]: x for x in pr["sheets"]}
doc = fitz.open(pr["final"])
# (sheet, page-in-sheet, label-suffix)
_envs = os.environ.get("A4WP_SAMPLES")
if _envs:
    WANT = [(x[0], int(x[1]) if len(x) > 1 else 1, x[2] if len(x) > 2 else "") for x in json.loads(_envs)]
else:
    _auto = []
    for _x in pr["sheets"]:
        if len(_auto) >= 40:
            break
        if _x["pages"] >= 3 or len(_auto) < 3:
            _auto.append((_x["name"], 1, ""))
            if _x["pages"] >= 3 and len(_auto) < 40:
                _auto.append((_x["name"], 2, "续页"))
    WANT = _auto
made = []
for name, pg, suffix in WANT:
    s = sh.get(name)
    if not s:
        print("skip (not printed)", name)
        continue
    if pg > s["pages"]:
        print("skip (no page)", name, pg, "pages", s["pages"])
        continue
    pno = s["start"] + pg - 1
    base = "%03d_%s%s" % (s["seq"], name.replace("|", "_"), ("_" + suffix) if suffix else "")
    src = fitz.open()
    src.insert_pdf(doc, from_page=pno - 1, to_page=pno - 1)
    fp = os.path.join(OUT_PDF, base + ".pdf")
    src.save(fp, garbage=3, deflate=True)
    src.close()
    pix = doc[pno - 1].get_pixmap(dpi=110)
    pix.save(os.path.join(OUT_PNG, base + ".png"))
    made.append(base)
# keep only current samples
keep = set(made)
for d, ext in ((OUT_PDF, ".pdf"), (OUT_PNG, ".png")):
    for f in os.listdir(d):
        if not f.endswith(ext):
            continue
        if f[:-len(ext)] not in keep:
            os.remove(os.path.join(d, f))
print("samples:", len(made))
for m in made:
    print("  ", m)
