#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""交付：把 out_stage_v3 的成品包复制到项目交付目录（旧版先改名备份），附 _源码 与 复跑.cmd。"""
import hashlib, json, os, shutil, sys
sys.stdout.reconfigure(encoding="utf-8")
ROOT = os.environ.get("A4WP_ROOT") or os.path.join(os.path.expanduser("~"), "a4wp")
STAGE = os.path.join(ROOT, "out_stage_v3")
TARGET = os.environ.get("A4WP_TARGET")
BASE = os.environ.get("A4WP_BASE") or os.path.dirname(TARGET or "")
SRC = os.environ.get("A4WP_SRC")
FINAL = os.environ.get("A4WP_PDF_NAME") or "东林操作系统_A4_报告式LaTeX.pdf"
KIT = os.environ.get("A4WP_KIT") or os.path.dirname(os.path.abspath(__file__))
CFG_PATH = os.path.join(ROOT, "a4wp.json")
CFG = json.load(open(CFG_PATH, encoding="utf-8")) if os.path.exists(CFG_PATH) else {}
BAK_SUFFIX = CFG.get("deliver_backup_suffix") or os.environ.get("A4WP_BAK_SUFFIX") or "旧版报告式导出备份"
if not TARGET:
    raise SystemExit("A4WP_TARGET not set (run through a4wp.py)")
os.makedirs(TARGET, exist_ok=True)
if os.path.exists(TARGET) and os.listdir(TARGET):
    bak = os.path.join(BASE, "_" + BAK_SUFFIX)
    if os.path.exists(bak):
        shutil.rmtree(bak)
    os.rename(TARGET, bak)
    os.makedirs(TARGET)
    print("previous delivery backed up ->", bak)

root_files = ["main.tex", "工作簿盘点报告.md", "转换检查报告.md", "转换清单.json", "转换日志.txt", "隐藏未填写底稿清单.md"]
for f in root_files:
    p = os.path.join(STAGE, f)
    if os.path.exists(p):
        shutil.copyfile(p, os.path.join(TARGET, f))
    else:
        print("warn: missing stage file", f)
shutil.copyfile(os.path.join(STAGE, FINAL), os.path.join(TARGET, FINAL))
for d in ["sheets", "styles", "pdf_sheets", "样张"]:
    s = os.path.join(STAGE, d)
    if os.path.isdir(s):
        shutil.copytree(s, os.path.join(TARGET, d))
kit = os.path.join(TARGET, "_源码")
os.makedirs(kit, exist_ok=True)
for f in os.listdir(KIT):
    if f.endswith((".py", ".sty", ".md", ".json")) and f not in ("hide_decision.json",):
        p = os.path.join(KIT, f)
        if os.path.isfile(p):
            shutil.copyfile(p, os.path.join(kit, f))
for f in ["excluded.json", "hide_decision.json", "qa_results.json", "compile_stats.json", "page_ranges.json"]:
    p = os.path.join(ROOT, "build_v3", f)
    if os.path.exists(p):
        shutil.copyfile(p, os.path.join(kit, f))
if os.path.exists(CFG_PATH):
    shutil.copyfile(CFG_PATH, os.path.join(kit, "a4wp.json"))
# one-click rerun helper
try:
    proj = CFG.get("_project_root") or os.environ.get("A4WP_PROJECT") or ""
    open(os.path.join(TARGET, "复跑.cmd"), "w", encoding="gbk").write(
        "@echo off\r\nrem 重新生成本项目的 A4 报告式 PDF：调用共享 toolkit a4wp\r\n"
        'call "a4wp.cmd" --project "%s" --stage all\r\n' % proj)
except Exception as e:
    print("warn: rerun.cmd not written", e)
open(os.path.join(kit, "README.txt"), "w", encoding="utf-8").write(
    "a4wp · 东林底稿 → A4 报告式 LaTeX/PDF 导出（v3.2）\n"
    "共享工具链：toolkit/tools/a4wp ；入口：bin\a4wp.cmd --project <项目根> --stage all\n"
    "流程：inventory_full.py → hide_index.py → gen_all_v3.py → compile_all_v3.py → assemble_v3.py\n"
    "      → qa_check_v3.py（门槛，失败返回 5）→ write_reports_v3.py → make_samples_v3.py → deliver_v3.py\n"
    "项目差异只在 a4wp.json（工作簿、客户名、输出目录、manual_hide、样张清单等）。\n"
    "本目录 _源码 = 出本次 PDF 时的工具快照 + excluded.json/hide_decision.json/qa_results.json。\n")
print("target files:", sorted(os.listdir(TARGET)))
print("pdf size: %.2f MB" % (os.path.getsize(os.path.join(TARGET, FINAL)) / 1048576))
try:
    print("sheets:", len(os.listdir(os.path.join(TARGET, "sheets"))),
          "pdf_sheets:", len(os.listdir(os.path.join(TARGET, "pdf_sheets"))),
          "samples:", len(os.listdir(os.path.join(TARGET, "样张", "PDF"))))
except Exception:
    pass
for p in [SRC, os.path.join(ROOT, "src", "workbook.xlsx")]:
    if p and os.path.exists(p):
        print(os.path.basename(p), os.path.getsize(p), hashlib.sha256(open(p, "rb").read()).hexdigest().upper())
