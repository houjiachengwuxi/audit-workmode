#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""中登网登记（背调查询 xlsx）→ 与征信 / 科目余额表勾稽，输出负债线索与需用户确认清单。

数据来源优先级（负债余额取数，从高到低）：
    1. 征信报告（PBOC，ground truth）
    2. 用户填写
    3. 科目余额表

用法：
  python3 cd_reconcile.py \
    --survey in/XWPH-XXXXXXXX-XXX-背调查询.xlsx \
    --pdfs data/a.pdf data/b.pdf \
    --names 丙公司 丁公司 \
    --tb-files data/tb_c_202512.xls data/tb_d_202609.xlsx \
    --subject-map out/subject_map.json \
    --out-json out/cd_recon.json --out-md out/cd_recon.md

  # 只有背调查询、没有征信/TB 时也能单独跑（全部记录都会落到 uncovered）
  python3 cd_reconcile.py --survey xxx.xlsx --out-md out/cd_recon.md
"""
import argparse
import io
import json
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import openpyxl

sys.path.insert(0, str(Path(__file__).resolve().parent))

# 负债余额取数来源优先级（高 → 低）
SOURCE_PRIORITY = ["征信报告", "用户填写", "科目余额表"]

LEASE_BIZ_TYPES = {"融资租赁", "融资性租赁", "融资型租赁", "融资租赁（含售后回租）"}
# 中登登记日 ↔ 征信开立日 容许偏差（实测：中登登记日 = 征信开立日 + 1 天）
DATE_TOLERANCE_DAYS = 3
# 「只取初始登记」：其余登记类型一律视为对同一笔登记的后续动作，不重复计负债
SKIP_REG_TYPES = ("变更登记", "展期", "注销", "异议", "转移登记", "补登")

HEADER_KEYS = {
    "seq": ("序号",),
    "subject": ("主体名称",),
    "role": ("主体角色",),
    "counter_party": ("资金融出方名称",),
    "counter_party_type": ("资金融出方类型",),
    "reg_type": ("登记类型",),
    "reg_biz": ("登记业务类型",),
    "reg_due": ("登记到期日",),
    "reg_date": ("登记日期",),
    "rent_total": ("租金总额",),
    "main_amount": ("主合同金额",),
    "collateral": ("标的物描述",),
    "is_latest": ("是否最新",),
}


def _norm(v) -> str:
    if v is None:
        return ""
    return re.sub(r"\s+", "", str(v)).replace("\u3000", "")


def parse_amount(text) -> float | None:
    """把中登的金额文本转成元。实测样本三种写法：
    '  289,000.00  ' / '人民币188,000.00元' / 空。
    """
    if text is None:
        return None
    s = str(text)
    if not s.strip():
        return None
    s = s.replace("人民币", "").replace("元", "").replace("，", ",").replace(" ", "").strip()
    s = s.replace(",", "")
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    if not m:
        return None
    try:
        return float(m.group(0))
    except ValueError:
        return None


def parse_dt(text) -> date | None:
    """登记日期形如 '2024-12-07 12:00:46'，登记到期日形如 '2027-12-06'。"""
    if text is None:
        return None
    s = str(text).strip()
    if not s:
        return None
    m = re.search(r"(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})", s)
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def find_sheet(wb, keyword="中登"):
    for ws in wb.worksheets:
        if keyword in (ws.title or ""):
            return ws
    return None


def _map_header(row_vals) -> dict | None:
    norm = [_norm(v) for v in row_vals]
    if not any("主体名称" in c for c in norm):
        return None
    if not any("登记类型" in c for c in norm):
        return None
    out = {}
    for i, c in enumerate(norm):
        if not c:
            continue
        for key, keys in HEADER_KEYS.items():
            if key in out:
                continue
            if key == "reg_date":
                # 「登记到期日日期」也含「登记日期」，必须先排除
                if "登记到期日" in c:
                    continue
            if any(k in c for k in keys):
                out[key] = i
    return out


def parse_survey(path: Path) -> dict:
    """解析背调查询 xlsx 的中登登记页，返回 {file, records[], history_count, warnings[]}"""
    wb = openpyxl.load_workbook(io.BytesIO(path.read_bytes()), data_only=True)
    ws = find_sheet(wb, "中登")
    warnings = []
    if ws is None:
        warnings.append(f"{path.name} 内未找到名称含「中登」的工作表，已跳过")
        return {"file": path.name, "records": [], "warnings": warnings}

    records = []
    block = None
    colmap = None
    for r in ws.iter_rows(min_row=1, max_row=ws.max_row, max_col=ws.max_column):
        vals = [c.value for c in r]
        joined = _norm("".join(str(v) for v in vals if v is not None))
        if not joined:
            colmap = None
            continue
        if "历史中登登记" in joined:
            block, colmap = "history", None
            continue
        if "续存" in joined and "中登" in joined:
            block, colmap = "active", None
            continue
        m = _map_header(vals)
        if m:
            colmap = m
            continue
        if not colmap:
            continue

        def cell(key):
            i = colmap.get(key)
            if i is None or i >= len(vals):
                return None
            return vals[i]

        subject = _norm(cell("subject"))
        if not subject:
            continue
        reg_type = _norm(cell("reg_type"))
        rec = {
            "block": block or "active",
            "row": r[0].row,
            "seq": cell("seq"),
            "subject": subject,
            "role": _norm(cell("role")),
            "counter_party": _norm(cell("counter_party")),
            "counter_party_type": _norm(cell("counter_party_type")),
            "reg_type": reg_type,
            "reg_biz": _norm(cell("reg_biz")),
            "reg_date": parse_dt(cell("reg_date")),
            "reg_due": parse_dt(cell("reg_due")),
            "rent_total": parse_amount(cell("rent_total")),
            "main_amount": parse_amount(cell("main_amount")),
            "collateral": _norm(cell("collateral")),
            "is_latest": _norm(cell("is_latest")),
        }
        rec["reg_date"] = rec["reg_date"].isoformat() if rec["reg_date"] else None
        rec["reg_due"] = rec["reg_due"].isoformat() if rec["reg_due"] else None
        # 登记证明编号从标的物描述里抽取（原文形如「登记证明编号： 5000 0338 2203 0000 0161第 1 页」）
        m = re.search(r"登记证明编号[:：]?\s*(\d{16,24})", rec["collateral"] or "")
        rec["reg_no"] = m.group(1) if m else None
        rec["initial"] = (reg_type == "初始登记")
        records.append(rec)

    kept = [x for x in records if x["initial"]]
    dropped = [x for x in records if not x["initial"]]
    if dropped:
        names = "、".join(sorted({f"{x['subject']}·{x['reg_type']}" for x in dropped}))
        warnings.append(f"已按「只取初始登记」丢弃 {len(dropped)} 条非初始登记记录：{names}")
    if not kept:
        warnings.append(f"{path.name} 的中登页没有初始登记记录")
    return {"file": path.name, "sheet": ws.title, "records": kept,
            "dropped": dropped, "warnings": warnings}


def _core_name(s: str) -> str:
    s = _norm(s)
    s = s.replace("股份有限公司", "").replace("有限责任公司", "").replace("有限公司", "")
    return s


def load_cr_accounts(pdfs, names) -> dict:
    """复用 analyze_debt 的解析：{主体: [账户 dict]}"""
    if not pdfs:
        return {}
    import analyze_debt as ad
    out = {}
    for i, p in enumerate(pdfs):
        nm = names[i] if i < len(names) and names[i] else Path(p).stem
        try:
            accs = ad.analyze_one_pdf(Path(p))[0]
        except Exception as e:  # noqa: BLE001
            print(f"[!] 征信解析失败 {p}: {e}")
            continue
        out[nm] = accs
    return out


def load_tb_items(tb_files, subject_map) -> dict:
    """复用 tb_audit：{主体: [科目 dict]}"""
    if not tb_files:
        return {}
    import tb_audit as ta
    smap = {}
    if subject_map:
        p = Path(subject_map)
        if p.exists():
            smap = json.loads(p.read_text(encoding="utf-8"))
    out = {}
    for f in tb_files:
        p = Path(f)
        try:
            res = ta.audit_one(p, None, None)
        except Exception as e:  # noqa: BLE001
            print(f"[!] 科目余额表解析失败 {f}: {e}")
            continue
        items = res.get("items") or []
        subj = res.get("subject")
        if not subj:
            subj = smap.get(p.name) or smap.get(res.get("subject_hint") or "")
        for it in items:
            it["_file"] = p.name
            it["_period"] = res.get("period")
        out.setdefault(subj or "__UNKNOWN__", []).extend(items)
    return out


def match_cr(rec, cr_accs) -> list:
    """按「登记业务类型=融资租赁类 + 开立日期在登记日 ±N 天」匹配征信账户。

    机构名在授信机构版征信里常被脱敏成 B/I 代码，不能按名称匹配，只能靠日期 + 业务种类。
    """
    if not cr_accs:
        return []
    d = parse_dt(rec["reg_date"])
    if not d:
        return []
    hits = []
    for a in cr_accs:
        bt = _norm(a.get("biz_type"))
        if rec["reg_biz"] and rec["reg_biz"] not in LEASE_BIZ_TYPES:
            continue
        if bt not in LEASE_BIZ_TYPES:
            continue
        od = parse_dt(a.get("open_date"))
        if not od:
            continue
        if abs((od - d).days) <= DATE_TOLERANCE_DAYS:
            hits.append({
                "inst": a.get("inst"), "account": a.get("account"),
                "open_date": a.get("open_date"), "due_date": a.get("due_date"),
                "amount_wan": a.get("amount"), "biz_type": bt,
                "date_gap_days": (od - d).days,
            })
    return hits


def match_tb(rec, tb_items) -> list:
    """科目余额表里按「资金融出方名称」核心字匹配子科目；负债科目以贷方余额为正。"""
    if not tb_items:
        return []
    core = _core_name(rec["counter_party"])
    if not core:
        return []
    hits = []
    for it in tb_items:
        full = _norm(it.get("full") or it.get("name") or "")
        if core not in _core_name(full):
            continue
        hits.append({
            "file": it.get("_file"), "period": it.get("_period"),
            "code": it.get("code"), "name": it.get("name"),
            "full": it.get("full"),
            "begin_balance": it.get("begin_balance"),
            "end_balance": it.get("end_balance"),
            "debit": it.get("debit"), "credit": it.get("credit"),
        })
    return hits


def verdict_of(cr_hits, tb_hits, rec) -> tuple:
    if cr_hits and tb_hits:
        return ("both",
                "征信与科目余额表都有记录 → 定性为同一笔，取数按「征信 > 用户填写 > 科目余额表」，"
                "科目余额表只作补充差额，避免重复统计")
    if cr_hits:
        return ("covered_cr",
                "已体现在征信 → 忽略，中登只作负债线索补充，不重复计入")
    if tb_hits:
        end = tb_hits[0].get("end_balance")
        if end is not None and float(end) < 0:
            return ("tb_debit",
                    f"科目余额表期末 {float(end):,.2f} 为借方余额（实质资产/预付），不计入负债")
        return ("covered_tb",
                "征信无、科目余额表有 → 由科目余额表口径计入；中登登记日用于校正放款日")
    amt = rec.get("rent_total") or rec.get("main_amount")
    tip = "征信与科目余额表都没有 → 需提示用户是否增加该笔有息负债"
    if amt is None:
        tip += "；登记金额缺失，须请用户填放款金额与当前余额"
    else:
        tip += f"；登记金额 {amt:,.2f} 仅为租金/合同总额，须请用户填放款金额与当前余额"
    return ("uncovered", tip)


def build_report(survey: dict, cr_accounts: dict, tb_items: dict) -> dict:
    out_recs = []
    hints = []
    inferred_subjects = {}
    for rec in survey["records"]:
        cr_accs = cr_accounts.get(rec["subject"])
        cr_hits = match_cr(rec, cr_accs) if cr_accs is not None else []
        tb = tb_items.get(rec["subject"])
        if tb is None:
            # 主体不明时：用「资金融出方」在全部未归属科目里找
            merged = [x for k, v in tb_items.items() if k == "__UNKNOWN__" for x in v]
            tb_hits = match_tb(rec, merged)
            if tb_hits:
                inferred_subjects.setdefault(rec["subject"], []).append(rec)
        else:
            tb_hits = match_tb(rec, tb)
        code, text = verdict_of(cr_hits, tb_hits, rec)
        rec = dict(rec)
        rec["cr_hits"] = cr_hits
        rec["tb_hits"] = tb_hits
        rec["verdict"] = code
        rec["verdict_text"] = text
        rec["source"] = ("征信报告" if cr_hits else
                         ("科目余额表" if tb_hits else None))
        out_recs.append(rec)
        if code in ("covered_tb", "both") and rec.get("reg_date"):
            hints.append({"subject": rec["subject"], "counter_party": rec["counter_party"],
                          "reg_date": rec["reg_date"],
                          "note": "放款日取中登初始登记日期，登记到期日不得当作负债到期日"})

    return {"file": survey.get("file"), "sheet": survey.get("sheet"),
            "source_priority": SOURCE_PRIORITY,
            "records": out_recs, "drawdown_hints": hints,
            "subject_inference": {k: [r["counter_party"] for r in v]
                                  for k, v in inferred_subjects.items()},
            "warnings": survey.get("warnings", [])}


VERDICT_TXT = {
    "covered_cr": "忽略（已在征信）",
    "covered_tb": "计（据科目余额表）",
    "both": "待选口径（两边都有）",
    "tb_debit": "不计（借方余额）",
    "uncovered": "待确认（新增有息负债）",
}


def render_md(report: dict) -> str:
    L = []
    L.append("# 中登网登记 · 负债线索勾稽表")
    L.append("")
    L.append(f"- 背调查询文件：`{report.get('file')}`　工作表：`{report.get('sheet')}`")
    L.append("- 只取**初始登记**；登记到期日是登记有效期，**不是**负债到期日；放款日默认取初始登记日期。")
    L.append(f"- 负债余额取数来源优先级：{' > '.join(report['source_priority'])}")
    L.append("")
    L.append("| # | 主体 | 资金融出方 | 业务 | 登记日 | 登记到期日 | 登记金额(元) | 征信 | 科目余额表 | 判定 |")
    L.append("|---|------|-----------|------|--------|-----------|--------------|------|-----------|------|")
    for i, r in enumerate(report["records"], 1):
        amt = r.get("rent_total") if r.get("rent_total") is not None else r.get("main_amount")
        amt_s = f"{amt:,.2f}" if isinstance(amt, (int, float)) else "缺失"
        cr = "、".join(f"{h['inst']}/{h['account']}({h['open_date']})" for h in r["cr_hits"]) or "无"
        tb = "、".join(f"{h['name']}({h['period']}期末{h['end_balance']:,.2f})" for h in r["tb_hits"]) or "无"
        L.append(f"| {i} | {r['subject']} | {r['counter_party']} | {r['reg_biz']} | "
                 f"{r['reg_date']} | {r['reg_due']} | {amt_s} | {cr} | {tb} | "
                 f"**{VERDICT_TXT.get(r['verdict'], r['verdict'])}** |")
    L.append("")
    L.append("## 判定说明")
    L.append("")
    for i, r in enumerate(report["records"], 1):
        L.append(f"{i}. **{r['subject']}·{r['counter_party']}（{r['reg_date']}）**：{r['verdict_text']}")
        if r["verdict"] == "uncovered":
            _amt = r.get("rent_total") if r.get("rent_total") is not None else r.get("main_amount")
            _amt_s = f"{_amt:,.2f}" if isinstance(_amt, (int, float)) else "缺失"
            L.append(f"   - 待用户填：放款金额 / 当前余额（登记金额 {_amt_s} 不作余额使用）")
    if report.get("subject_inference"):
        L.append("")
        L.append("## 主体归属推断（需用户确认）")
        for k, v in report["subject_inference"].items():
            L.append(f"- 未识别主体名的科目余额表，其中含 **{'、'.join(sorted(set(v)))}** 的子科目，"
                     + f"且中登显示该资金融出方对应主体为 **{k}** → 建议确认该表属于「{k}」")
    if report.get("warnings"):
        L.append("")
        L.append("## 提示")
        for w in report["warnings"]:
            L.append(f"- {w}")
    L.append("")
    L.append("_中登登记仅为负债线索补充：已在征信或科目余额表体现的不再重复计入。_")
    return "\n".join(L) + "\n"


def main():
    ap = argparse.ArgumentParser(description="中登网登记（背调查询）与征信/科目余额表勾稽")
    ap.add_argument("--survey", required=True, help="背调查询 xlsx（含「中登登记」工作表）")
    ap.add_argument("--pdfs", nargs="*", default=[], help="征信报告 PDF（用于勾稽）")
    ap.add_argument("--names", nargs="*", default=[], help="与 --pdfs 一一对应的主体名")
    ap.add_argument("--tb-files", nargs="*", default=[], help="科目余额表 .xls/.xlsx（用于勾稽）")
    ap.add_argument("--subject-map", default=None, help="TB 文件名/关键词 → 主体名 的 JSON")
    ap.add_argument("--out-json", default=None)
    ap.add_argument("--out-md", default=None)
    args = ap.parse_args()

    survey = parse_survey(Path(args.survey))
    cr = load_cr_accounts(args.pdfs, args.names)
    tb = load_tb_items(args.tb_files, args.subject_map)
    report = build_report(survey, cr, tb)

    md = render_md(report)
    if args.out_md:
        Path(args.out_md).write_text(md, encoding="utf-8")
    if args.out_json:
        Path(args.out_json).write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                       encoding="utf-8")
    print(md)
    for w in report.get("warnings", []):
        print(f"[!] {w}")


if __name__ == "__main__":
    main()
