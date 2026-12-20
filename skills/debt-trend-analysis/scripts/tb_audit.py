#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""科目余额表审计（debt-trend-analysis v2.8）

用途：把用友 / 金蝶导出的「科目余额表 / 往来户余额表」读成结构化数据，
识别所属主体与所属期间，重点审计「其他应付款 / 长期应付款」下的子科目，
并标出融资租赁 / 租赁 / 融资租赁类业务等**非标负债**候选（这类负债常常不进人行征信）。

设计原则
--------
1. `.xls` 很可能是 OOXML（用友导出常见），openpyxl 会按扩展名拒绝，
   所以一律读字节流 `io.BytesIO` 交给 openpyxl，绕开扩展名判断。
2. 主体 / 期间**能自动识别就识别**；识别不到返回 None 并给出 `warnings`，
   由调用方（Agent）向用户确认——绝不猜。
3. 只输出审计结果，不做任何"纳入 / 不纳入"的决定：纳入需用户勾选确认。

用法
----
  python3 tb_audit.py --tb a.xls --tb b.xlsx --json out/tb_audit.json
  python3 tb_audit.py --tb a.xls --subject 丙公司 --period 2025-12

输出 JSON
--------
{
  "files": [
    {"file": "...", "subject": "...", "subject_source": "footer|override|unknown",
     "period": "2025-12", "period_source": "header|override|unknown",
     "warnings": [...],
     "items": [ {...}, ... ]}
  ]
}
"""
from __future__ import annotations

import argparse
import io
import json
import re
from pathlib import Path

import openpyxl

# ---------------------------------------------------------------- 常量

# 用户点名要重点审的科目
PRIMARY_SHEETS = ["其他应付款", "长期应付款"]
# 顺带看一眼的负债类科目（勾稽时同样可能与非标负债有关）
SECONDARY_SHEETS = [
    "长期借款", "应付债券", "一年内到期的非流动负债",
    "其他流动负债", "专项应付款", "预计负债", "短期借款",
]
ALL_SHEETS = PRIMARY_SHEETS + SECONDARY_SHEETS

# 非标负债关键词：融资租赁 / 租赁 / 保理 / 信托 等
LEASE_KEYWORDS = [
    "融资租赁", "融资型租赁", "金融租赁", "租赁", "金租",
    "保理", "融资担保", "信托",
]

# 公司/组织后缀（用于判断"是不是个人名"）
ORG_SUFFIX = (
    "公司", "厂", "中心", "经营部", "事务所", "合伙", "银行", "支行", "分行",
    "集团", "商城", "商店", "门市部", "合作社", "研究院", "医院", "学校",
    "个体工商户", "部", "店", "行", "社",
)

PERIOD_RE = re.compile(
    r"(\d{4})\s*(?:会计)?年\s*[份]?\s*第\s*([0-9]+)\s*期\s*到\s*第?\s*([0-9]+)\s*期"
)
PERIOD_RE_ALT = re.compile(r"(\d{4})\s*年?\s*(\d{1,2})\s*月")


# ---------------------------------------------------------------- 工具

def _norm(s) -> str:
    if s is None:
        return ""
    return str(s).replace("\u3000", " ").replace("\xa0", " ").strip()


def _num(v) -> float | None:
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).replace(",", "").replace("，", "").strip()
    if s in ("", "-", "--"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def load_workbook_any(path: Path):
    """读任意 .xls / .xlsx；用字节流规避 openpyxl 的扩展名校验。"""
    data = path.read_bytes()
    return openpyxl.load_workbook(io.BytesIO(data), data_only=True)


def detect_period_from_text(text: str) -> tuple[str | None, str]:
    """从"余额表日期:2025会计年份 第1期 到 第12期"识别期末年月 -> '2025-12'。"""
    m = PERIOD_RE.search(text)
    if m:
        year, _p1, p2 = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1 <= p2 <= 12:
            return f"{year}-{p2:02d}", "header"
    m = PERIOD_RE_ALT.search(text)
    if m:
        year, mon = int(m.group(1)), int(m.group(2))
        if 1 <= mon <= 12:
            return f"{year}-{mon:02d}", "header"
    return None, "unknown"


ORG_ALT = "股份有限公司|有限责任公司|有限公司|合伙企业|个体工商户"
ORG_FULL_RE = re.compile(rf"^.{{4,40}}?({ORG_ALT})$")
ORG_OP_RE = re.compile(rf"^(.{{4,40}}?({ORG_ALT}))\s*[\s　]+操作员")


def detect_subject_from_sheet(ws) -> tuple[str | None, str]:
    """在页面里找「公司名 + 操作员」尾行，或在标题区找公司全称。

    收紧判据（避免把末行的子科目名当成主体）：
      · 尾行：必须带「操作员：」字样，或该行**只有这一个非空单元格**且是公司全称；
      · 标题区：只有前 3 行、且该行非空单元格 ≤ 2 个时才认。
    """
    # --- 尾行（最后 4 行）：只认「公司名 操作员」或独占一行的公司全称
    for r in range(max(1, ws.max_row - 3), ws.max_row + 1):
        row_vals = [(_norm(ws.cell(r, c).value), c)
                    for c in range(1, min(ws.max_column, 10) + 1)]
        nonempty = [v for v, _ in row_vals if v]
        if not nonempty:
            continue
        # (a) 带「操作员」的尾行：取第一个非空单元格
        if any("操作员" in v for v in nonempty):
            first = nonempty[0]
            m = ORG_OP_RE.match(first) or re.match(rf"^(.{{4,40}}?{ORG_RE})", first)
            if m:
                return m.group(1).strip(), "footer"
        # (b) 整行只有一个非空单元格，且是公司全称（排除带科目编号的）
        if len(nonempty) == 1 and "操作员" not in nonempty[0]:
            v = nonempty[0]
            if ORG_FULL_RE.match(v) and not re.match(r"^\d", v):
                return v.strip(), "footer"
    # --- 标题区（前 3 行）：非空单元格 ≤ 2 且是公司全称
    for r in range(1, min(3, ws.max_row) + 1):
        nonempty = [_norm(ws.cell(r, c).value) for c in range(1, min(ws.max_column, 10) + 1)]
        nonempty = [v for v in nonempty if v]
        if 1 <= len(nonempty) <= 2:
            for v in nonempty:
                if ORG_FULL_RE.match(v) and "科目" not in v and not re.match(r"^\d", v):
                    return v.strip(), "title"
    return None, "unknown"


def detect_subject_from_workbook(wb) -> tuple[str | None, str]:
    """全簿扫描主体：任何一张表识别到即采用；多张表给出不同主体则判为歧义。"""
    found = {}
    for ws in wb.worksheets:
        s, src = detect_subject_from_sheet(ws)
        if s:
            found.setdefault(s, src)
    if len(found) == 1:
        s, src = next(iter(found.items()))
        return s, src
    if len(found) > 1:
        return None, "ambiguous:" + "、".join(found)
    return None, "unknown"


def subject_hint_from_filename(path: Path) -> str | None:
    """从文件名抽取主体提示（如「科目余额明细表202512 XX公司.xls」→「XX公司」）。"""
    stem = path.stem
    stem = re.sub(r"[（(].*?[）)]", "", stem)
    stem = re.sub(r"科目余额\S*?\d{4,8}", "", stem)
    stem = re.sub(r"\d{4,8}", "", stem)
    tokens = [t for t in re.split(r"[\s_\-－]+", stem) if t.strip()]
    cand = [t for t in tokens if t.strip() and t.strip() not in ("科目余额明细表", "科目余额表", "明细表")]
    return cand[-1].strip() if cand else None


def _is_person_name(name: str) -> bool:
    n = _norm(name)
    if not n or " " in n:
        return False
    if any(k in n for k in ORG_SUFFIX):
        return False
    return bool(re.fullmatch(r"[\u4e00-\u9fff]{2,4}", n))


# ---------------------------------------------------------------- 单表解析

def parse_balance_sheet(ws) -> dict:
    """解析一张「科目余额表 / 往来户余额表」。

    返回 {"period", "subject", "warnings", "items", "total_row"}
    """
    out = {"period": None, "period_source": "unknown",
           "subject": None, "subject_source": "unknown",
           "warnings": [], "items": [], "total_row": None}

    # --- 期间：整张 sheet 前 6 行任一格
    for r in range(1, min(6, ws.max_row) + 1):
        for c in range(1, min(ws.max_column, 8) + 1):
            v = _norm(ws.cell(r, c).value)
            if "余额表日期" in v or "会计年份" in v:
                p, src = detect_period_from_text(v)
                if p:
                    out["period"], out["period_source"] = p, src
                    break
        if out["period"]:
            break
    if not out["period"]:
        out["warnings"].append("未识别到余额表期间（找不到「余额表日期:YYYY年 第N期 到 第M期」）")

    # --- 主体（单表级仅作提示，最终以全簿扫描结果为准）
    subj, src = detect_subject_from_sheet(ws)
    if subj:
        out["subject"], out["subject_source"] = subj, src

    # --- 表头：找同时含「期初余额」与「期末余额」的行，下一行是 借方/贷方
    hdr_r = None
    for r in range(1, min(12, ws.max_row) + 1):
        row_vals = [_norm(ws.cell(r, c).value) for c in range(1, min(ws.max_column, 10) + 1)]
        if "期初余额" in row_vals and "期末余额" in row_vals:
            hdr_r = r
            break
    if hdr_r is None:
        out["warnings"].append("未找到表头（期初余额 / 期末余额），跳过该表")
        return out

    sub_r = hdr_r + 1
    sub_vals = [_norm(ws.cell(sub_r, c).value) for c in range(1, min(ws.max_column, 10) + 1)]

    # 定位列：表头行的 期初/发生/期末 起始列，子表头行的 借方/贷方 细分
    def _col_of(label: str) -> int | None:
        for c in range(1, min(ws.max_column, 10) + 1):
            if _norm(ws.cell(hdr_r, c).value) == label:
                return c
        return None

    c_begin = _col_of("期初余额")
    c_occur = _col_of("发生额")
    c_end = _col_of("期末余额")
    if c_begin is None or c_end is None:
        out["warnings"].append("表头缺少「期初余额」或「期末余额」列，跳过该表")
        return out

    # 子表头 借方/贷方：在 c_begin..c_begin+1 、c_occur..+1 、c_end..+1
    def _has(label: str, idx: int) -> bool:
        return idx <= ws.max_column and _norm(ws.cell(sub_r, idx).value) == label

    col_begin_d = c_begin
    col_begin_c = c_begin + 1 if _has("贷方", c_begin + 1) else None
    col_occur_d = c_occur
    col_occur_c = c_occur + 1 if c_occur and _has("贷方", c_occur + 1) else None
    col_end_d = c_end
    col_end_c = c_end + 1 if _has("贷方", c_end + 1) else None

    if col_begin_c is None:
        out["warnings"].append("期初余额未区分借贷方（可能是单列净额表），按净额读取")

    # --- 逐行读科目
    cur_parent = None
    for r in range(sub_r + 1, ws.max_row + 1):
        raw = _norm(ws.cell(r, 1).value)
        if not raw:
            continue
        if raw.startswith("合计") or raw.startswith("总计"):
            out["total_row"] = r
            break
        # 层级：原始字符串前导空格数（用友/金蝶惯例）
        raw_cell = ws.cell(r, 1).value
        raw_str = "" if raw_cell is None else str(raw_cell)
        lead = len(raw_str) - len(raw_str.lstrip(" \u3000"))
        level = 1 if lead > 0 else 0

        m = re.match(r"^(\d{2,6})\s*[-－]\s*(.+)$", raw)
        code, name = (m.group(1), m.group(2).strip()) if m else ("", raw)

        bd = _num(ws.cell(r, col_begin_d).value) if col_begin_d else None
        bc = _num(ws.cell(r, col_begin_c).value) if col_begin_c else None
        dd = _num(ws.cell(r, col_occur_d).value) if col_occur_d else None
        dc = _num(ws.cell(r, col_occur_c).value) if col_occur_c else None
        ed = _num(ws.cell(r, col_end_d).value) if col_end_d else None
        ec = _num(ws.cell(r, col_end_c).value) if col_end_c else None

        if col_begin_c is None:
            # 单列净额表：正数=借，负数=贷
            bb = bd
            begin_bal = (bb or 0.0)
            begin_side = "借" if (bb or 0) > 0 else ("贷" if (bb or 0) < 0 else "")
            begin_bal = abs(bb) if bb else 0.0
            ee = ed
            end_bal = abs(ee) if ee else 0.0
            end_side = "借" if (ee or 0) > 0 else ("贷" if (ee or 0) < 0 else "")
            begin_debit, begin_credit = (begin_bal, 0.0) if begin_side == "借" else (0.0, begin_bal)
            end_debit, end_credit = (end_bal, 0.0) if end_side == "借" else (0.0, end_bal)
            debit_occ, credit_occ = (dd or 0.0), (dc or 0.0)
        else:
            begin_debit, begin_credit = (bd or 0.0), (bc or 0.0)
            debit_occ, credit_occ = (dd or 0.0), (dc or 0.0)
            end_debit, end_credit = (ed or 0.0), (ec or 0.0)

        if level == 0:
            cur_parent = f"{code}-{name}" if code else name

        # 净额：贷方为正 = 负债
        begin_net = begin_credit - begin_debit
        end_net = end_credit - end_debit

        low = name.lower()
        hit = [k for k in LEASE_KEYWORDS if k in name]
        is_lease = bool(hit)

        out["items"].append({
            "row": r,
            "level": level,
            "parent": cur_parent,
            "code": code,
            "name": name,
            "full": raw,
            "begin_debit": round(begin_debit, 2),
            "begin_credit": round(begin_credit, 2),
            "debit": round(debit_occ, 2),
            "credit": round(credit_occ, 2),
            "end_debit": round(end_debit, 2),
            "end_credit": round(end_credit, 2),
            "begin_balance": round(begin_net, 2),
            "end_balance": round(end_net, 2),
            "is_lease_candidate": is_lease,
            "lease_keyword": hit[0] if hit else "",
            "is_person": _is_person_name(name),
        })

    # --- 自检：子科目期末之和 ≈ 父科目期末（仅同一父级下）
    _selfcheck_subtotals(out)
    return out


def _selfcheck_subtotals(out: dict) -> None:
    parents = {}
    children = {}
    for it in out["items"]:
        if it["level"] == 0:
            parents[it["full"]] = it
        else:
            children.setdefault(it["parent"], []).append(it)
    for pfull, pitems in children.items():
        p = parents.get(pfull)
        if not p:
            continue
        s_end = sum(c["end_balance"] for c in pitems)
        s_beg = sum(c["begin_balance"] for c in pitems)
        if abs(s_end - p["end_balance"]) > 1.0:
            out["warnings"].append(
                f"子科目期末合计 {s_end:,.2f} 与父科目「{pfull}」期末 {p['end_balance']:,.2f} 差 "
                f"{s_end - p['end_balance']:,.2f} 元（可能还有未列出的子科目或存在汇总差异）"
            )
        if abs(s_beg - p["begin_balance"]) > 1.0:
            out["warnings"].append(
                f"子科目期初合计 {s_beg:,.2f} 与父科目「{pfull}」期初 {p['begin_balance']:,.2f} 差 "
                f"{s_beg - p['begin_balance']:,.2f} 元"
            )


# ---------------------------------------------------------------- 主流程

def audit_one(path: Path, subject_override: str | None, period_override: str | None) -> dict:
    wb = load_workbook_any(path)
    res = {
        "file": str(path),
        "subject": subject_override,
        "subject_source": "override" if subject_override else "unknown",
        "subject_hint": subject_hint_from_filename(path),
        "period": period_override,
        "period_source": "override" if period_override else "unknown",
        "warnings": [],
        "sheets": {},
    }
    candidates_period = set()

    for ws in wb.worksheets:
        name = _norm(ws.title)
        # 只解析负债类科目表；应收/应付/预付等往来表不参与负债审计
        if name not in ALL_SHEETS:
            continue
        parsed = parse_balance_sheet(ws)
        parsed["sheet"] = name
        parsed["is_primary"] = name in PRIMARY_SHEETS
        res["sheets"][name] = parsed
        if parsed["period"]:
            candidates_period.add(parsed["period"])
        for w in parsed["warnings"]:
            res["warnings"].append(f"[{name}] {w}")

    # 主体：全簿扫描（不限负债表，因为公司名常写在应收账款的页脚里）
    if not subject_override:
        subj, src = detect_subject_from_workbook(wb)
        if subj:
            res["subject"], res["subject_source"] = subj, "auto"
        else:
            res["subject"] = None
            if src.startswith("ambiguous:"):
                res["warnings"].append("同一文件内出现多个主体名：" + src.split(":", 1)[1] + "，需用户确认")
                res["subject_candidates"] = src.split(":", 1)[1].split("、")
            else:
                hint = res["subject_hint"]
                msg = "整份文件未出现主体名（无「公司名 操作员」尾行、无标题公司名），需用户确认所属主体"
                if hint:
                    msg += f"；文件名提示「{hint}」，请与用户核实是否为该主体"
                res["warnings"].append(msg)
                res["subject_candidates"] = [hint] if hint else []
    if not period_override:
        if len(candidates_period) == 1:
            res["period"], res["period_source"] = candidates_period.pop(), "auto"
        elif len(candidates_period) > 1:
            res["warnings"].append("同一文件内出现多个期间：" + "、".join(sorted(candidates_period)) + "，需用户确认")
            res["period_candidates"] = sorted(candidates_period)
        else:
            res["warnings"].append("整份文件未出现期间，需用户确认")
            res["period_candidates"] = []

    # 扁平化候选
    flat = []
    for sn, ps in res["sheets"].items():
        for it in ps["items"]:
            if it["level"] == 0:
                continue  # 只要子科目（父科目只是汇总行）
            item = dict(it)
            item["sheet"] = sn
            item["is_primary"] = ps["is_primary"]
            item["period"] = res["period"]
            item["subject"] = res["subject"]
            flat.append(item)
    res["items"] = flat
    return res


def _fmt(v: float) -> str:
    return f"{v:,.2f}"


def print_report(res: dict) -> None:
    print("=" * 88)
    print(f"文件: {Path(res['file']).name}")
    print(f"主体: {res['subject'] or '【未识别·待确认】'}  (来源={res['subject_source']})")
    print(f"期间: {res['period'] or '【未识别·待确认】'}  (来源={res['period_source']})")
    for w in res["warnings"]:
        print(f"  ⚠️  {w}")

    prim = [i for i in res["items"] if i["is_primary"]]
    if prim:
        print("\n  【重点科目：其他应付款 / 长期应付款 · 子科目】")
        print(f"  {'科目':<34}{'期初':>14}{'借方发生':>14}{'贷方发生':>14}{'期末':>14}  标记")
        for i in prim:
            mark = []
            if i["is_lease_candidate"]:
                mark.append(f"★{i['lease_keyword']}")
            if i["is_person"]:
                mark.append("个人")
            if i["begin_balance"] == 0 and i["end_balance"] != 0:
                mark.append("本期新增")
            print(f"  {i['code']}-{i['name'][:26]:<26}"
                  f"{_fmt(i['begin_balance']):>15}{_fmt(i['debit']):>15}"
                  f"{_fmt(i['credit']):>15}{_fmt(i['end_balance']):>15}  {' '.join(mark)}")

    lease = [i for i in res["items"] if i["is_lease_candidate"]]
    print(f"\n  【非标负债候选（融资租赁/租赁/融资担保 等）共 {len(lease)} 条】")
    for i in lease:
        print(f"    - [{i['sheet']}] {i['code']}-{i['name']}  期末 {_fmt(i['end_balance'])} 元"
              f"（期初 {_fmt(i['begin_balance'])}；本期借方发生 {_fmt(i['debit'])}）")


def main():
    ap = argparse.ArgumentParser(description="科目余额表审计（识别主体/期间 + 审计其他应付款/长期应付款子科目）")
    ap.add_argument("--tb", action="append", required=True, help="科目余额表文件，可重复")
    ap.add_argument("--subject", default=None, help="强制指定主体（覆盖自动识别）")
    ap.add_argument("--period", default=None, help="强制指定期末年月 YYYY-MM（覆盖自动识别）")
    ap.add_argument("--json", default=None, help="输出 JSON 路径")
    args = ap.parse_args()

    all_res = []
    for p in args.tb:
        res = audit_one(Path(p), args.subject, args.period)
        all_res.append(res)
        print_report(res)

    payload = {"files": all_res}
    if args.json:
        Path(args.json).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"\n✅ 输出 JSON：{args.json}")
    print("\n提示：非标负债是否纳入负债统计，需用户在勾稽对比表上勾选确认，本脚本不做决定。")


if __name__ == "__main__":
    main()
