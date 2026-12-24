#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""隐藏判定：复现《东林操作系统_项目名称_精简.xlsm》的 RunAuditCheck_KJ → BlankSheetHide_KJ 口径。

对 索引_KJ / 索引_SW 的 A/E/I 三列（每个索引块：标记列、基线列、表名列、标题列）重算：
    NumX = CountBlank(全表) − CountIf(全表, "<>0")      # 本实现等价为 cur = 非空且非零单元格数
    stored − Tx <> NumX  → ◆ 应显示；否则 □ 默认不显示   # 等价 cur ≠ Tx − base
    Tx = 5（非 S 类）/ 0（S 类）；S704-1/S704-2/S50-6/S50-7 四个特别条件不成立直接 □
判为 □ 者按 BlankSheetHide_KJ 隐藏（不打印）。人工名单（config.manual_hide）与强制显示
（config.keep_visible）可覆盖。

输出：build_v3/hide_decision.json、build_v3/excluded.json
"""
import json, os, re, sys, warnings
warnings.filterwarnings("ignore")
import openpyxl

sys.stdout.reconfigure(encoding="utf-8")
ROOT = os.environ.get("A4WP_ROOT") or os.path.join(os.path.expanduser("~"), "a4wp")
SRC = os.path.join(ROOT, "src", "workbook.xlsx")
OUTDIR = os.path.join(ROOT, "build_v3")
CFG = {}
_cfgp = os.path.join(ROOT, "a4wp.json")
if os.path.exists(_cfgp):
    CFG = json.load(open(_cfgp, encoding="utf-8"))
INDEX_SHEETS = CFG.get("index_sheets") or ["索引_KJ", "索引_SW"]
MARKER_COLS = ("A", "E", "I")
MANUAL = CFG.get("manual_hide") or {}
KEEP = set(CFG.get("keep_visible") or [])
DEFAULT_SPECIAL = {
    "S704-1": {"sheet": "G704-1", "cells": ["B15"], "mode": "nonempty"},
    "S704-2": {"sheet": "G704-2", "cells": ["D8"], "mode": "nonempty"},
    "S50-6": {"sheet": "S50-6", "cells": ["C4", "C11", "C16"], "mode": "nonzero"},
    "S50-7": {"sheet": "S50-7", "cells": ["C12", "D12", "I12"], "mode": "nonzero"},
}
SPECIAL = CFG.get("special_checks") or DEFAULT_SPECIAL

os.makedirs(OUTDIR, exist_ok=True)
print("loading workbook ...", flush=True)
wbv = openpyxl.load_workbook(SRC, data_only=True)
wbf = openpyxl.load_workbook(SRC, data_only=False)
names = set(wbv.sheetnames)
_CACHE = {}


def count_nz(name):
    """CountIf(Cells, "<>0") 等价：非空且非零（公式结果为空串按非零计，数值 0 不计）。"""
    if name in _CACHE:
        return _CACHE[name]
    wsv, wsf = wbv[name], wbf[name]
    n = 0
    for rowv, rowf in zip(wsv.iter_rows(), wsf.iter_rows()):
        for cv, cf in zip(rowv, rowf):
            v = cv.value
            isf = isinstance(cf.value, str) and cf.value.startswith("=")
            if isf:
                if v is None:
                    n += 1
                elif isinstance(v, (int, float)) and not isinstance(v, bool) and v == 0:
                    pass
                else:
                    n += 1
            else:
                if v is None:
                    continue
                if isinstance(v, (int, float)) and not isinstance(v, bool) and v == 0:
                    continue
                n += 1
    _CACHE[name] = n
    return n


def special_ok(name):
    spec = SPECIAL.get(name)
    if not spec:
        return True
    sh = spec.get("sheet")
    if sh not in names:
        return True
    ws = wbv[sh]
    for c in spec.get("cells", []):
        v = ws[c].value
        if spec.get("mode") == "nonzero":
            # 与 VBA 口径一致：非空且非数值 0（非空文本如「是」也算有内容）
            if v in (None, ""):
                continue
            if isinstance(v, (int, float)) and not isinstance(v, bool) and v == 0:
                continue
            return True
        else:
            if v not in (None, ""):
                return True
    return False


def entries(idx):
    ws = wbv[idx]
    out = []
    if ws is None:
        return out
    for bc in MARKER_COLS:
        ci = openpyxl.utils.column_index_from_string(bc)
        for r in range(3, ws.max_row + 1):
            mk = ws.cell(r, ci).value
            if mk not in ("□", "◆", "■"):
                continue
            nm = ws.cell(r, ci + 2).value
            if nm is None:
                continue
            out.append({"row": r, "marker": str(mk).strip(), "name": str(nm).strip(),
                        "base": ws.cell(r, ci + 1).value})
    return out


res = {}
for idx in INDEX_SHEETS:
    if idx not in names:
        print("  index sheet missing, skipped:", idx)
        continue
    es = entries(idx)
    miss = sorted(set(e["name"] for e in es if e["name"] not in names))
    print("  %s: entries %d, names not in workbook %d %s" % (idx, len(es), len(miss), miss[:6]))
    for e in es:
        nm = e["name"]
        if nm not in names:
            continue
        d = res.setdefault(nm, {"marks": [], "base": None, "cur": None, "idxs": [], "spec": None})
        if e["marker"] == "■":
            d["marks"].append("■")
            continue
        base = e["base"] if isinstance(e["base"], (int, float)) else 0
        cur = count_nz(nm)
        # 实测：未填模板满足 cur + base = 5，S 类也不例外（原 VBA 的 S 类 0 分支不成立）；
        # 四个特别条件单独处理。config 可用 "tx" 覆盖。
        pt_ = int(CFG.get("tx", 5))
        sp = special_ok(nm)
        comp = "◆" if (cur != pt_ - base and sp) else "□"
        d["marks"].append(comp)
        d["base"] = base
        d["cur"] = cur
        d["idxs"].append(idx)
        if not sp:
            d["spec"] = nm

hide, show, conflict = [], [], []
for nm, d in res.items():
    ms = d["marks"]
    if "■" in ms or "◆" in ms:
        if "□" in ms and "■" not in ms:
            conflict.append(nm)
        show.append(nm)
    else:
        hide.append(nm)

visible = [n for n in wbv.sheetnames if wbv[n].sheet_state == "visible"]
vis_set = set(visible)
idx_hide = set(hide)
manual = {k: str(v) for k, v in MANUAL.items() if k in names}
# 只有「簿内可见表」才需要列进 excluded（簿内已隐藏/不存在的名字本就不打印，不写进清单）
not_visible = sorted((idx_hide | set(manual)) - vis_set)
final = sorted(((idx_hide | set(manual)) & vis_set) - KEEP)
print("indexed=%d hide=%d show=%d conflict=%d | manual=%d | not-visible(skip)=%d | FINAL hide=%d printed=%d" % (
    len(res), len(hide), len(show), len(conflict), len(manual), len(not_visible), len(final), len(visible) - len(final)))

ex = {}
for nm in final:
    srcs = []
    reasons = []
    if nm in idx_hide:
        d = res[nm]
        srcs.append("index")
        if d.get("spec"):
            reasons.append("索引口径：特别条件不成立（%s）→ □ 默认不显示（BlankSheetHide_KJ 口径）" % d["spec"])
        else:
            reasons.append("索引口径（RunAuditCheck_KJ 重算）：非空且非零单元格数 %s 与模板基线 %s＋5（Tx）不等，判为未填写 → □ 不打印"
                           % (d.get("cur"), d.get("base")))
    if nm in manual:
        srcs.append("manual")
        reasons.append("人工/表体核查：" + manual[nm])
    ex[nm] = {"source": "+".join(srcs), "reason": "；".join(reasons)}

json.dump({"index_hide": sorted(idx_hide), "index_show": sorted(show), "conflict": sorted(conflict),
           "manual_extra": sorted(set(manual) - idx_hide), "final_hide": final,
           "detail": {k: {"marks": v["marks"], "base": v["base"], "cur": v["cur"], "idxs": v["idxs"]} for k, v in res.items()}},
          open(os.path.join(OUTDIR, "hide_decision.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
json.dump({"count": len(ex),
           "rule": "① 索引_KJ/索引_SW 按 RunAuditCheck_KJ 口径重算后判为 □ 的表（BlankSheetHide_KJ 隐藏）；② 配置 manual_hide 列出的空表。",
           "sheets": ex}, open(os.path.join(OUTDIR, "excluded.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("wrote hide_decision.json / excluded.json ->", OUTDIR)
