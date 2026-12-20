#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""科目余额表 ↔ 人行征信 勾稽（debt-trend-analysis v2.8）

目的：解决"科目余额表认列的非标负债"与"征信已体现的同一笔负债"**重复统计**问题。

输入
----
  1) tb_audit.py 输出的 JSON（科目余额表审计结果）
  2) 同批征信 PDF（复用 analyze_debt 的解析）

输出
----
  · JSON：每条候选的勾稽结论
  · Markdown：给用户勾选确认的对比表

勾稽判定（按优先级）
--------------------
  A. 机构名可读（含中文）→ 名称包含匹配（如「某融资租赁公司」↔ 征信中的全称）
  B. 机构名被打码（B1884 / I8151 这类代码）→ 只能按**业务种类 + 同期余额**比对，
     结论降级为「疑似对应」，必须用户确认
  C. 无任何对应 → 「征信未见」，即真正的表外非标负债

注意：近年人行报告把授信机构名做了打码（如「信托公司"BI"」「商业银行"VS"」），
名称匹配会失效，这正是 B 分支存在的原因——不要因为匹配不上就断言"征信没有"。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import analyze_debt as A  # noqa: E402

# 名称归一化时要去掉的噪音词
NOISE = [
    "国际", "股份有限公司", "有限责任公司", "有限公司", "公司",
    "融资租赁", "融资型租赁", "金融租赁", "租赁", "融资担保", "保理", "信托",
    "（", "）", "(", ")", "上海", "北京", "深圳",
]

LEASE_BIZ_TYPES = ("融资型租赁", "融资租赁", "金融租赁", "经营租赁")


def core_name(name: str) -> str:
    n = name or ""
    for w in NOISE:
        n = n.replace(w, "")
    return n.strip()


def month_end(period: str):
    """'2026-09' → date(2026,9,30)"""
    y, m = int(period[:4]), int(period[5:7])
    return A.last_day_of_month(y, m)


def balance_at(acc: dict, snaps: dict, hist: dict, point) -> float:
    return A.compute_balance_at(acc, snaps.get(acc.get("account")), point,
                                hist.get(acc.get("account")))


def load_pdf_subjects(pdfs, names):
    per_pdf = {}
    for p, n in zip(pdfs, names):
        r = A.analyze_one_pdf(Path(p))
        accs, snap, rdate, lc_accs, hist = r[0], r[1], r[2], r[3], r[4]
        per_pdf[n] = {"accs": accs, "snaps": snap, "rdate": rdate, "hist": hist}
    return per_pdf


def match_item(item: dict, subject_data: dict) -> dict:
    """对一条科目余额表候选做勾稽，返回结论字典。"""
    period = item.get("period")
    tb_end = float(item.get("end_balance") or 0.0) / 10000.0  # 万元
    point = month_end(period) if period else None
    accs = subject_data["accs"]
    snaps = subject_data["snaps"]
    hist = subject_data["hist"]

    core = core_name(item["name"])
    result = {
        "tb_inst": item["name"],
        "core": core,
        "tb_end_wan": round(tb_end, 2),
        "period": period,
        "match_mode": "none",
        "cr_insts": [],
        "cr_accounts": 0,
        "cr_balance_wan": 0.0,
        "diff_wan": None,
    }

    # A. 名称匹配（机构名含中文时才有意义）
    name_hits = []
    if core:
        for acc in accs:
            inst = acc.get("inst") or ""
            if re.search(r"[\u4e00-\u9fff]", inst) and core in inst:
                name_hits.append(acc)
    if name_hits:
        result["match_mode"] = "name"
        bal = sum(balance_at(a, snaps, hist, point) for a in name_hits)
        result["cr_accounts"] = len(name_hits)
        result["cr_insts"] = sorted({a["inst"] for a in name_hits})
        result["cr_balance_wan"] = round(bal, 2)
        result["diff_wan"] = round(tb_end - bal, 2)
        return result

    # B. 机构名被打码 → 按业务种类（融资租赁类）+ 余额比对
    lease_accs = [a for a in accs if (a.get("biz_type") in LEASE_BIZ_TYPES)]
    if item.get("is_lease_candidate") and lease_accs:
        bal = sum(balance_at(a, snaps, hist, point) for a in lease_accs)
        result["match_mode"] = "biz_type"
        result["cr_accounts"] = len(lease_accs)
        result["cr_insts"] = sorted({a["inst"] for a in lease_accs})
        result["cr_balance_wan"] = round(bal, 2)
        result["diff_wan"] = round(tb_end - bal, 2)
        return result

    # C. 无对应
    return result


def verdict_of(m: dict, item: dict) -> tuple[str, str]:
    """返回 (结论代码, 结论文字)"""
    if float(item.get("end_balance") or 0.0) < 0:
        return "debit_balance", "期末为**借方余额**（实质是资产/预付），不是负债 → 不计入"
    mode = m["match_mode"]
    if mode == "name":
        tb, cr = m["tb_end_wan"], m["cr_balance_wan"]
        if cr <= 0:
            return "cr_zero", "征信有该机构但同期余额为 0（已结清/未提款），科目余额表仍有余额 → 需核实是否同一笔"
        rel = abs(m["diff_wan"]) / max(cr, 0.01)
        if rel <= 0.02:
            return "matched", "征信已体现且金额基本一致 → 建议**不重复计入**（取征信数）"
        return "matched_diff", f"征信已体现但金额差 {m['diff_wan']:+.2f} 万 → 需用户选定口径"
    if mode == "biz_type":
        tb, cr = m["tb_end_wan"], m["cr_balance_wan"]
        if cr <= 0:
            return "biz_zero", "征信同类业务同期余额为 0 → 疑似表外负债，需用户确认"
        rel = abs(m["diff_wan"]) / max(cr, 0.01)
        note = f"征信机构名已打码，按「融资租赁类业务 + 同期余额」比对：科目余额表 {tb:,.2f} 万 vs 征信 {cr:,.2f} 万（差 {m['diff_wan']:+.2f} 万）"
        if rel <= 0.02:
            return "biz_matched", note + " → 高度疑似同一笔，**建议不重复计入**"
        return "biz_diff", note + " → 疑似同一笔但金额有差，需用户确认口径"
    if item.get("is_person"):
        return "person", "自然人往来（股东/关联方借款），征信企业报告不体现 → 是否计入需用户判断"
    return "absent", "征信未见对应负债 → **建议纳入**负债统计"


def main():
    ap = argparse.ArgumentParser(description="科目余额表 ↔ 征信 勾稽")
    ap.add_argument("--tb-json", required=True, help="tb_audit.py 输出的 JSON")
    ap.add_argument("--pdfs", nargs="+", required=True, help="征信 PDF")
    ap.add_argument("--names", nargs="+", required=True, help="PDF 对应主体名（与 --pdfs 同序）")
    ap.add_argument("--subject-map", default=None,
                    help="JSON：{科目余额表文件名或 hint: 真实主体名}，用于补正未识别主体")
    ap.add_argument("--json", default=None, help="输出勾稽 JSON")
    ap.add_argument("--md", default=None, help="输出 Markdown 对比表")
    ap.add_argument("--only-primary", action="store_true",
                    help="只勾稽 其他应付款/长期应付款 下的科目")
    args = ap.parse_args()

    tb = json.loads(Path(args.tb_json).read_text(encoding="utf-8"))
    subject_map = json.loads(Path(args.subject_map).read_text(encoding="utf-8")) if args.subject_map else {}
    per_pdf = load_pdf_subjects(args.pdfs, args.names)

    rows = []
    for f in tb["files"]:
        subj = f.get("subject")
        if not subj:
            hint = f.get("subject_hint")
            subj = subject_map.get(str(Path(f["file"]).name)) or subject_map.get(hint or "")
        if subj not in per_pdf:
            print(f"[跳过] {Path(f['file']).name}：主体未确定或不在本次征信主体里（{subj}）", file=sys.stderr)
            continue
        for item in f["items"]:
            if args.only_primary and not item.get("is_primary"):
                continue
            m = match_item(item, per_pdf[subj])
            code, text = verdict_of(m, item)
            rows.append({
                "subject": subj,
                "file": Path(f["file"]).name,
                "sheet": item["sheet"],
                "code": item["code"],
                "name": item["name"],
                "period": item["period"],
                "begin_balance": item["begin_balance"],
                "end_balance": item["end_balance"],
                "debit": item["debit"],
                "is_lease_candidate": item["is_lease_candidate"],
                "is_person": item["is_person"],
                "match_mode": m["match_mode"],
                "cr_insts": m["cr_insts"],
                "cr_accounts": m["cr_accounts"],
                "cr_balance_wan": m["cr_balance_wan"],
                "tb_end_wan": m["tb_end_wan"],
                "diff_wan": m["diff_wan"],
                "verdict": code,
                "verdict_text": text,
                "is_new_in_period": (item["begin_balance"] == 0 and item["end_balance"] != 0),
            })

    # 按 主体 → 科目 排序
    rows.sort(key=lambda r: (r["subject"], r["sheet"], r["code"]))

    if args.json:
        Path(args.json).write_text(json.dumps({"rows": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"✅ 输出勾稽 JSON：{args.json}")

    # Markdown
    md = render_md(rows)
    if args.md:
        Path(args.md).write_text(md, encoding="utf-8")
        print(f"✅ 输出对比表：{args.md}")
    print(md)


def render_md(rows: list) -> str:
    """按 (主体, 科目) 聚合，一个科目一行；多期数据在单元格里依次列出。"""
    groups = {}
    for r in rows:
        groups.setdefault((r["subject"], r["code"], r["name"]), []).append(r)

    # 总体结论以**最新一期**为准（科目可能在期内由贷方余额翻成借方余额），
    # PRIO 仅用于同一期内的兜底排序。
    PRIO = ["debit_balance", "matched_diff", "biz_diff", "biz_zero", "cr_zero",
            "person", "absent", "matched", "biz_matched"]
    REC = {"matched": "排除（取征信）", "biz_matched": "排除（取征信）",
           "matched_diff": "待选口径", "biz_diff": "待选口径",
           "cr_zero": "待核实", "biz_zero": "待确认",
           "person": "待确认", "absent": "建议纳入", "debit_balance": "不计入"}

    lines = []
    lines.append("| # | 主体 | 科目（子科目） | 期末余额（按期间） | 本期新增 | 征信对应 | 征信同期余额 | 勾稽结论 | 勾选建议 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for i, ((subj, code, name), items) in enumerate(sorted(groups.items()), 1):
        items.sort(key=lambda r: r["period"] or "")
        tb_txt = "；".join(f"{r['period']}: {r['end_balance']:,.2f}" for r in items)
        newf = "是" if any(r["is_new_in_period"] for r in items) else ""
        cr_inst = ""
        for r in items:
            if r["cr_accounts"]:
                cr_inst = f"{r['cr_accounts']} 笔 / {'、'.join(r['cr_insts'])}（机构名已打码）"
                break
        crbal = "；".join(f"{r['period']}: {r['cr_balance_wan'] * 10000:,.2f}"
                          for r in items if r["cr_accounts"])
        codes = [r["verdict"] for r in items]
        latest = max(items, key=lambda r: r["period"] or "")
        code_best = latest["verdict"]
        text = latest["verdict_text"]
        # 期内结论发生变化（如 2025-12 贷方余额、2026-09 变借方余额）时补充说明
        changed = [r for r in items
                   if r["period"] != latest["period"] and r["verdict"] != code_best]
        if changed:
            notes = []
            for r in changed:
                notes.append(f"{r['period']} 期末 {r['end_balance']:,.2f}（{REC.get(r['verdict'], '待确认')}）")
            text += "；期内变化：" + "、".join(notes)
        lines.append(
            f"| {i} | {subj} | {code}-{name} | {tb_txt} | {newf} | {cr_inst or '未见'} | "
            f"{crbal or '—'} | {text} | {REC.get(code_best, '待确认')} |"
        )
    return "\n".join(lines)


if __name__ == "__main__":
    main()
