#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Compile v2 standalone per-sheet PDFs in parallel."""
import concurrent.futures as cf
import json, os, re, subprocess, sys, time, threading
sys.stdout.reconfigure(encoding="utf-8")
ROOT = os.environ.get("A4WP_ROOT") or os.path.join(os.path.expanduser("~"), "a4wp")
STAGE = os.path.join(ROOT, "out_stage_v3")
WRAP_DIR = os.path.join(ROOT, "build_v3", "wrappers")
AUX_DIR = os.path.join(ROOT, "build_v3", "pdf_aux")
PDF_DIR = os.path.join(ROOT, "build_v3", "pdf")
os.makedirs(PDF_DIR, exist_ok=True)
os.makedirs(AUX_DIR, exist_ok=True)
BIN = os.environ.get("A4WP_TEX_BIN") or ""
env = dict(os.environ)
env["PATH"] = ((BIN + os.pathsep) if BIN else "") + env.get("PATH", "")
env["TEXINPUTS"] = STAGE + "//;" + env.get("TEXINPUTS", "")

items = json.load(open(os.path.join(ROOT, "build_v3", "items_v3.json"), encoding="utf-8"))
WORKERS = int(sys.argv[1]) if len(sys.argv) > 1 else 10
ONLY = set(sys.argv[2:]) if len(sys.argv) > 2 else None
lock = threading.Lock()
done = [0]
t0 = time.time()


def weight(x):
    wb = x.get("workspace_blocks", [])
    w = sum((b.get("rows", 0) or 1) * (b.get("cols", 1) or 1) for b in wb if b.get("type") == "table")
    return w + 50


todo = [x for x in items if x.get("state") != "skipped" and (ONLY is None or x["code"] in ONLY or x["name"] in ONLY)]
todo.sort(key=lambda x: -weight(x))
print("compiling %d sheets, workers %d" % (len(todo), WORKERS), flush=True)


def run_one(it):
    code = it["code"]; name = it["name"]; t1 = time.time()
    wrap = os.path.join(WRAP_DIR, code + ".tex")
    pdf = os.path.join(AUX_DIR, code + ".pdf")
    for f in (pdf,):
        if os.path.exists(f):
            try: os.remove(f)
            except Exception: pass
    try:
        r = subprocess.run([(os.path.join(BIN, "xelatex.exe") if BIN else "xelatex"), "-interaction=nonstopmode", "-halt-on-error",
                            "-output-directory=" + AUX_DIR, wrap],
                           cwd=STAGE, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=1800)
        rc = r.returncode
        out = r.stdout.decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        rc = -9; out = "TIMEOUT"
    tcomp = time.time() - t1
    logp = os.path.join(AUX_DIR, code + ".log")
    log = open(logp, encoding="utf-8", errors="replace").read() if os.path.exists(logp) else ""
    miss = re.findall(r"Missing character: There is no (.+?) in font ([^/]+)", log)
    miss_summary = {}
    for ch, fnt in miss:
        k = "%s|%s" % (ch, fnt.strip())
        miss_summary[k] = miss_summary.get(k, 0) + 1
    pages = -1
    if rc == 0 and os.path.exists(pdf):
        try:
            import fitz
            pages = fitz.open(pdf).page_count
            os.replace(pdf, os.path.join(PDF_DIR, code + ".pdf"))
        except Exception:
            rc = -2
    errs = [l for l in out.splitlines() if l.startswith("!") or l.startswith("l.")][:8] if rc != 0 else []
    over = re.findall(r"Overfull \\hbox \(([0-9.]+)pt too wide\)", log)
    rec = {"code": code, "name": name, "rc": rc, "pages": pages, "compile_s": round(tcomp, 1),
           "overfull": log.count("Overfull \\hbox"), "overfull_pt": sum(float(x) for x in over),
           "missing_n": sum(miss_summary.values()),
           "missing": dict(sorted(miss_summary.items(), key=lambda kv: -kv[1])[:10]),
           "errors": errs, "log": "build_v3/pdf_aux/%s.log" % code}
    with lock:
        done[0] += 1
        if rc != 0 or pages > 1 or done[0] % 20 == 0:
            print("[%d/%d %.0fs] %s %s rc=%d pages=%d comp=%.1fs over=%d miss=%d errs=%s" % (
                done[0], len(todo), time.time() - t0, code, name, rc, pages, tcomp, rec["overfull"], rec["missing_n"], errs[:1]), flush=True)
    return rec


results = []
with cf.ThreadPoolExecutor(max_workers=WORKERS) as ex:
    futs = {ex.submit(run_one, it): it for it in todo}
    for fut in cf.as_completed(futs):
        try:
            results.append(fut.result())
        except Exception as e:
            it = futs[fut]
            results.append({"code": it["code"], "name": it["name"], "rc": -3, "pages": -1, "compile_s": 0,
                            "overfull": 0, "overfull_pt": 0, "missing_n": 0, "missing": {}, "errors": [repr(e)], "log": ""})
            print("WORKER EXC", it["name"], repr(e), flush=True)

old = {}
p = os.path.join(ROOT, "build_v3", "compile_stats.json")
if ONLY and os.path.exists(p):
    old = {x["code"]: x for x in json.load(open(p, encoding="utf-8"))}
for r in results:
    old[r["code"]] = r
json.dump(list(old.values()), open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
bad = [r for r in results if r["rc"] != 0]
print("DONE %d sheets in %.0fs; failed=%d; total pages=%d" % (len(results), time.time() - t0, len(bad), sum(r["pages"] for r in results if r["pages"] > 0)), flush=True)
for r in bad:
    print("FAILED", r["code"], r["name"], r["rc"], r["errors"], r["log"], flush=True)
