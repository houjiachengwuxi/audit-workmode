"""P-01 往来函证全流程。

可信链口径：

* 发函范围、期末余额、本期发生凭证数全部取自账套（辅助核算余额表 / 余额表 / 凭证明细）；
* 回函金额只来自 ``inputs["回函登记"]``，未提供时一律留空并置 ``partial``，
  **不以 0 冒充已回函**；
* 未回函部分的替代程序只列出「可执行什么」，凭证侧能算的照算，
  期后回款因账套不含次年数据而明确标注未执行。
"""

from __future__ import annotations

import re
from typing import Any

import pandas as pd

from workbench.programs.common import (
    PAYABLE_PREFIXES,
    RECEIVABLE_PREFIXES,
    ProgramInputError,
    ProgramResult,
    STATUS_COMPUTED,
    STATUS_NOT_APPLICABLE,
    STATUS_PARTIAL,
    account_name,
    aux,
    balances,
    money,
    pct,
    read_input,
    require_columns,
    text,
    vouchers,
)

#: 往来科目（资产侧 + 负债侧）
CONFIRM_PREFIXES = RECEIVABLE_PREFIXES + PAYABLE_PREFIXES

TOP_N = 10          # 大额必查户数
MAX_N = 80          # 单科目最多纳入户数（覆盖面优先；可用输入「单科目最多发函数」覆盖）
TARGET_RATIO = 0.70  # 目标覆盖率

MISSING_REPLY = "回函登记（客户回函或函证结果汇总表）"

LIST_COLUMNS = [
    "索引号", "科目编码", "科目名称", "往来户", "期末余额", "选样方法",
    "发函金额", "占往来户余额比", "询证函编号（待填）", "函证方式（待填）",
    "发函日期（待填）", "回函金额", "回函日期", "差异", "是否回函", "替代程序",
]
STAT_COLUMNS = [
    "科目编码", "科目名称", "往来户数", "应发函数", "发函金额", "往来户余额合计（绝对值）",
    "发函覆盖率", "已回函数", "回函金额", "回函覆盖率", "差异笔数", "差异金额",
]
DIFF_COLUMNS = [
    "科目编码", "往来户", "账面金额", "回函金额", "差异", "差异原因",
    "调节事项", "调节后余额", "结论",
]
NO_REPLY_COLUMNS = ["科目编码", "往来户", "账面金额", "已发函日期", "拟执行替代程序"]
ALTERNATIVE_COLUMNS = [
    "科目编码", "往来户", "账面余额", "可执行替代程序", "本期发生凭证数",
    "最近一笔日期", "最近一笔金额", "期后回款（未取得次年账套）",
]


def _norm_name(value: Any) -> str:
    """往来户名称归一：去全部空白（含全角空格），用于回函匹配。"""
    return re.sub(r"[\s\u3000]+", "", str(value or ""))


def _scope(ledger: Any) -> pd.DataFrame:
    """范围内往来户：维度为客户/供应商、科目前缀命中、期末余额非零。"""
    frame = aux(ledger)
    if frame.empty:
        return frame
    mask = (frame["维度"].isin(("客户", "供应商"))
            & frame["科目编码"].str.startswith(CONFIRM_PREFIXES))
    out = frame.loc[mask].copy()
    out = out.loc[out["期末余额"].abs() > 0.005]
    if out.empty:
        return out

    def holder(row: pd.Series) -> str:
        name = text(row.get("项目名称"))
        return name if name and name.lower() != "nan" else text(row.get("项目编码"))

    out["往来户"] = out.apply(holder, axis=1)
    out = out.loc[out["往来户"].astype(str).str.strip() != ""]

    # 账套辅助核算可能同时给出上级科目与明细科目的行（实测 1122/112203 完全重复），
    # 只取叶子科目录数，避免同一往来户被计两次。
    codes = sorted(set(out["科目编码"]))
    leaves = [code for code in codes
              if not any(other != code and other.startswith(code) for other in codes)]
    out = out.loc[out["科目编码"].isin(leaves)]
    out = (out.groupby(["科目编码", "科目名称", "往来户"], as_index=False)["期末余额"].sum())
    out = out.loc[out["期末余额"].abs() > 0.005].reset_index(drop=True)
    out.attrs["去重上级科目"] = sorted(set(codes) - set(leaves))
    return out


def _account_total(ledger: Any, code: str, aux_sum: float) -> tuple[float, str]:
    """科目余额（绝对值）及其来源说明：优先余额表，缺失时用辅助核算合计并留痕。"""
    frame = balances(ledger)
    if len(frame):
        hit = frame.loc[frame["AccountCode"] == code]
        if hit.empty:
            hit = frame.loc[frame["AccountCode"].str.startswith(code)]
        if len(hit):
            return abs(float(hit["QMYE"].sum())), "账套余额表期末余额"
    return abs(float(aux_sum)), "辅助核算期末余额合计（余额表无该科目）"


def _select(rows: list[dict[str, Any]], total: float,
            max_n: int = MAX_N) -> list[tuple[dict[str, Any], str]]:
    """按 |期末余额| 降序选样：前 10 户必查，再按覆盖率补足至 70% 或 ``max_n`` 户。"""
    ordered = sorted(rows, key=lambda item: abs(float(item["期末余额"])), reverse=True)
    picked: list[tuple[dict[str, Any], str]] = []
    amount = 0.0
    for index, row in enumerate(ordered):
        if index < TOP_N:
            picked.append((row, "大额必查（前10户）"))
            amount += abs(float(row["期末余额"]))
            continue
        if len(picked) >= max(TOP_N, int(max_n)):
            break
        if total > 0 and amount / total >= TARGET_RATIO:
            break
        picked.append((row, "覆盖率补足（降序）"))
        amount += abs(float(row["期末余额"]))
    return picked


def _voucher_stats(frame: pd.DataFrame, code: str, holder: str) -> tuple[int, str, float | None]:
    """该往来户本期凭证张数、最近一笔日期与金额（真实凭证；无则 0/空/None）。"""
    if frame.empty:
        return 0, "", None
    mask = frame["_Account"] == code
    if "WLHName" in frame.columns:
        mask &= frame["WLHName"].astype(str).str.strip() == holder
    elif "XMName" in frame.columns:
        mask &= frame["XMName"].astype(str).str.strip() == holder
    else:
        return 0, "", None
    hit = frame.loc[mask & frame["Date"].notna()]
    if hit.empty:
        return 0, "", None
    grouped = hit.groupby("_Vch", as_index=False).agg(
        日期=("Date", "max"), 借方=("JF", "sum"), 贷方=("DF", "sum"))
    grouped = grouped.sort_values("日期")
    latest = grouped.iloc[-1]
    return int(len(grouped)), latest["日期"].strftime("%Y-%m-%d"), float(
        latest["借方"] + latest["贷方"])


def _read_replies(source: Any) -> pd.DataFrame:
    frame = read_input(source)
    require_columns(frame, ["科目编码", "回函金额"], what="回函登记")
    if "单位名称" not in frame.columns and "项目名称" not in frame.columns:
        raise ProgramInputError(
            "回函登记 缺少列：单位名称（或项目名称）；实际列："
            + "、".join(map(str, frame.columns)))
    return frame


def _empty_result(status: str, notes: list[str], missing: list[str] | None = None) -> ProgramResult:
    return ProgramResult(
        program_id="P-01", name="往来函证全流程", status=status,
        tables={
            "发函清单": pd.DataFrame(columns=LIST_COLUMNS),
            "发函统计": pd.DataFrame(columns=STAT_COLUMNS),
            "差异调节": pd.DataFrame(columns=DIFF_COLUMNS),
            "未回函清单": pd.DataFrame(columns=NO_REPLY_COLUMNS),
            "替代程序": pd.DataFrame(columns=ALTERNATIVE_COLUMNS),
        },
        summary={}, missing_inputs=missing or [], notes=notes,
    )


def run(ledger: Any, *, inputs: dict | None = None) -> ProgramResult:
    inputs = dict(inputs or {})
    try:
        max_n = int(inputs.get("单科目最多发函数") or MAX_N)
    except (TypeError, ValueError):
        max_n = MAX_N
    scope = _scope(ledger)
    if aux(ledger).empty:
        return _empty_result(STATUS_NOT_APPLICABLE, notes=[
            "不适用：账套未提供辅助核算余额（.ecpa 的 aux_balances / .eadt 的 wp_aux_balances 均无数据），"
            "无法按客户/供应商确定函证范围。"])
    if scope.empty:
        return _empty_result(STATUS_NOT_APPLICABLE, notes=[
            "不适用：往来科目（1121/1122/…/2202/…）下没有维度为「客户」或「供应商」且期末余额非零的辅助核算记录，"
            "无发函对象。"])

    voucher_frame = vouchers(ledger)
    list_rows: list[dict[str, Any]] = []
    stat_rows: list[dict[str, Any]] = []
    alternative_rows: list[dict[str, Any]] = []
    totals = {"户数": 0, "发函": 0.0, "科目余额": 0.0, "回函": 0.0, "差异": 0.0}
    balance_notes: list[str] = []
    dropped = scope.attrs.get("去重上级科目") or []
    dedupe_note = (
        f"辅助核算同时含上级科目与明细科目行（{'、'.join(dropped)}），"
        "已只取明细科目（叶子科目）取数，避免同一往来户重复计入。") if dropped else ""

    for code, group in scope.groupby("科目编码", sort=True):
        code = str(code)
        name = text(group["科目名称"].iloc[0]) or account_name(ledger, code)
        records = group.to_dict("records")
        # 覆盖率分母取「往来户口径合计（Σ|期末余额|）」：同一科目下反向余额户不会被净额抵消，
        # 覆盖率始终 ≤100%，并与发函金额同口径。总账净额另列备注供核对。
        total = float(sum(abs(float(r["期末余额"])) for r in records))
        gl_total, gl_source = _account_total(ledger, code, total)
        if abs(gl_total - total) > 0.005:
            balance_notes.append(
                f"{code} 科目余额按往来户口径 {money(total)} 元；账套余额表净额 "
                f"{money(gl_total)} 元（{gl_source}），二者差异 {money(total - gl_total)} 元，"
                "系反向余额户或明细科目合计范围不同，函证覆盖率以往来户口径为分母。")
        picked = _select(records, total, max_n)
        seq = 0
        for record, method in picked:
            seq += 1
            book = round(float(record["期末余额"]), 2)
            amount = round(abs(book), 2)
            list_rows.append({
                "索引号": f"P01-{code}-{seq:02d}",
                "科目编码": code,
                "科目名称": name,
                "往来户": record["往来户"],
                "期末余额": book,
                "选样方法": method,
                "发函金额": amount,
                "占往来户余额比": round(amount / total, 4) if total else None,
                "询证函编号（待填）": "",
                "函证方式（待填）": "",
                "发函日期（待填）": "",
                "回函金额": None,
                "回函日期": "",
                "差异": None,
                "是否回函": "未回函",
                "替代程序": "待执行（见「替代程序」表）",
            })
        stat_rows.append({
            "科目编码": code, "科目名称": name, "往来户数": len(records),
            "应发函数": len(picked),
            "发函金额": round(sum(abs(float(r["期末余额"])) for r, _ in picked), 2),
            "往来户余额合计（绝对值）": round(total, 2),
            "发函覆盖率": round(
                sum(abs(float(r["期末余额"])) for r, _ in picked) / total, 4) if total else None,
            "已回函数": None, "回函金额": None, "回函覆盖率": None,
            "差异笔数": None, "差异金额": None,
        })
        totals["户数"] += len(records)
        totals["发函"] += sum(abs(float(r["期末余额"])) for r, _ in picked)
        totals["科目余额"] += total
        for record, _ in picked:
            count, last_date, last_amount = _voucher_stats(
                voucher_frame, code, str(record["往来户"]))
            executable = ("本期发生额检查（可执行）；合同发票核对（待取得）；"
                          "期后回款（未取得次年账套）") if count else (
                "本期无发生额凭证，发生额检查不可执行；合同发票核对（待取得）；"
                "期后回款（未取得次年账套）")
            alternative_rows.append({
                "科目编码": code,
                "往来户": record["往来户"],
                "账面余额": round(float(record["期末余额"]), 2),
                "可执行替代程序": executable,
                "本期发生凭证数": count,
                "最近一笔日期": last_date,
                "最近一笔金额": None if last_amount is None else round(last_amount, 2),
                "期后回款（未取得次年账套）": "未取得次年账套，未执行",
            })

    listing = pd.DataFrame(list_rows, columns=LIST_COLUMNS)
    statistics = pd.DataFrame(stat_rows, columns=STAT_COLUMNS)
    differences: list[dict[str, Any]] = []
    no_reply: list[dict[str, Any]] = []
    unmatched: list[dict[str, Any]] = []

    reply_source = inputs.get("回函登记")
    reply_frame: pd.DataFrame | None = None
    if reply_source is not None:
        reply_frame = _read_replies(reply_source)

    if reply_frame is None or reply_frame.empty:
        no_reply = [
            {"科目编码": row["科目编码"], "往来户": row["往来户"],
             "账面金额": row["期末余额"],
             "已发函日期": "未登记（账套无发函记录）",
             "拟执行替代程序": "本期发生额检查；合同发票核对；期后回款（未取得次年账套）"}
            for row in listing.to_dict("records")
        ]
        notes = [
            "选样规则：每科目按 |期末余额| 降序取前 10 户（大额必查）；"
            f"覆盖率不足 {TARGET_RATIO:.0%} 时继续降序纳入，单科目至多 {max_n} 户。",
            f"发函数 {len(listing)} 户，发函金额 {money(totals['发函'])} 元，"
            f"发函金额覆盖率 {pct(totals['发函'] / totals['科目余额']) if totals['科目余额'] else '不可计算（往来户余额合计为 0）'}"
            "（分母为 Σ|往来户期末余额|，非总账净额）。",
            "未提供回函登记（客户回函或函证结果汇总表），回函金额、回函日期与差异均未填列，"
            "未以 0 代替；回函覆盖率与差异金额尚不可计算。",
            "未回函部分尚未执行替代程序，不得据此定案。",
        ]
        if reply_frame is not None:
            notes.insert(2, "已提供回函登记但表内无数据行，按未取得回函处理。")
        for item in reversed(balance_notes):
            notes.insert(1, item)
        if dedupe_note:
            notes.insert(1, dedupe_note)
        summary = {
            "选样规则": f"前 {TOP_N} 户必查，补足至覆盖率 {TARGET_RATIO:.0%} 或 {max_n} 户",
            "往来户数": totals["户数"],
            "发函数": len(listing),
            "发函金额": money(totals["发函"]),
            "往来户余额合计（绝对值）": money(totals["科目余额"]),
            "发函金额覆盖率": pct(totals["发函"] / totals["科目余额"]) if totals["科目余额"] else "不可计算",
            "回函覆盖率": "不可计算（未取得回函登记）",
            "未回函数": len(listing),
            "差异金额": "不可计算（未取得回函登记）",
        }
        return ProgramResult(
            program_id="P-01", name="往来函证全流程", status=STATUS_PARTIAL,
            tables={"发函清单": listing, "发函统计": statistics,
                    "差异调节": pd.DataFrame(columns=DIFF_COLUMNS),
                    "未回函清单": pd.DataFrame(no_reply, columns=NO_REPLY_COLUMNS),
                    "替代程序": pd.DataFrame(alternative_rows, columns=ALTERNATIVE_COLUMNS)},
            summary=summary, missing_inputs=[MISSING_REPLY], notes=notes,
        )

    # ---- 回函登记匹配（科目编码 + 往来户名称，去空格后完全一致）----
    replies: dict[tuple[str, str], dict[str, Any]] = {}
    for row in reply_frame.to_dict("records"):
        code = text(row.get("科目编码"))
        holder = text(row.get("单位名称")) or text(row.get("项目名称"))
        key = (code, _norm_name(holder))
        amount = pd.to_numeric(row.get("回函金额"), errors="coerce")
        amount = 0.0 if pd.isna(amount) else float(amount)
        item = replies.setdefault(key, {"金额": 0.0, "日期": "", "编号": "", "方式": "",
                                        "名称": holder, "科目编码": code})
        item["金额"] += amount
        item["日期"] = text(row.get("回函日期")) or item["日期"]
        item["编号"] = text(row.get("询证函编号")) or item["编号"]
        item["方式"] = text(row.get("函证方式")) or item["方式"]

    used: set[tuple[str, str]] = set()
    for row in listing.to_dict("records"):
        key = (row["科目编码"], _norm_name(row["往来户"]))
        reply = replies.get(key)
        if reply is None:
            no_reply.append({
                "科目编码": row["科目编码"], "往来户": row["往来户"],
                "账面金额": row["期末余额"],
                "已发函日期": "未登记（账套无发函记录）",
                "拟执行替代程序": "本期发生额检查；合同发票核对；期后回款（未取得次年账套）",
            })
            continue
        used.add(key)
        index = listing.index[listing["索引号"] == row["索引号"]][0]
        amount = round(reply["金额"], 2)
        diff = round(float(row["期末余额"]) - amount, 2)
        listing.at[index, "回函金额"] = amount
        listing.at[index, "回函日期"] = reply["日期"]
        listing.at[index, "差异"] = diff
        listing.at[index, "是否回函"] = "是"
        listing.at[index, "替代程序"] = "已回函"
        if reply["编号"]:
            listing.at[index, "询证函编号（待填）"] = reply["编号"]
        if reply["方式"]:
            listing.at[index, "函证方式（待填）"] = reply["方式"]
        if abs(diff) > 0.005:
            differences.append({
                "科目编码": row["科目编码"], "往来户": row["往来户"],
                "账面金额": row["期末余额"], "回函金额": amount, "差异": diff,
                "差异原因": "回函金额与账面金额不一致（原因待客户说明）",
                "调节事项": "待取得差异说明与调节表（尚未调节）",
                "调节后余额": None,
                "结论": "差异待查，不得据此定案",
            })

    for key, reply in replies.items():
        if key in used:
            continue
        unmatched.append({
            "科目编码": reply["科目编码"] or key[0],
            "往来户": reply["名称"],
            "账面金额": None,
            "回函金额": round(reply["金额"], 2),
            "差异": None,
            "差异原因": "回函未匹配到发函清单",
            "调节事项": "核对回函抬头与科目编码后重新匹配",
            "调节后余额": None,
            "结论": "未纳入统计，需人工核对",
        })
    differences.extend(unmatched)

    # ---- 按科目重算统计口径（只使用已匹配回函）----
    for index, row in statistics.iterrows():
        code = row["科目编码"]
        parts = listing.loc[listing["科目编码"] == code]
        replied = parts.loc[parts["是否回函"] == "是"]
        reply_amount = float(pd.to_numeric(replied["回函金额"], errors="coerce").fillna(0).sum())
        diff_rows = replied.loc[pd.to_numeric(replied["差异"], errors="coerce").abs() > 0.005]
        diff_amount = float(pd.to_numeric(diff_rows["差异"], errors="coerce").abs().sum())
        statistics.at[index, "已回函数"] = int(len(replied))
        statistics.at[index, "回函金额"] = round(reply_amount, 2)
        statistics.at[index, "回函覆盖率"] = (
            round(reply_amount / float(row["往来户余额合计（绝对值）"]), 4)
            if float(row["往来户余额合计（绝对值）"]) else None)
        statistics.at[index, "差异笔数"] = int(len(diff_rows))
        statistics.at[index, "差异金额"] = round(diff_amount, 2)
        totals["回函"] += reply_amount
        totals["差异"] += diff_amount

    replied_count = int((listing["是否回函"] == "是").sum())
    reply_ratio = (totals["回函"] / totals["科目余额"]) if totals["科目余额"] else None
    notes = [
        "选样规则：每科目按 |期末余额| 降序取前 10 户（大额必查）；"
        f"覆盖率不足 {TARGET_RATIO:.0%} 时继续降序纳入，单科目至多 {max_n} 户。",
        f"发函数 {len(listing)} 户，发函金额 {money(totals['发函'])} 元，"
        f"发函金额覆盖率 {pct(totals['发函'] / totals['科目余额']) if totals['科目余额'] else '不可计算（往来户余额合计为 0）'}"
        "（分母为 Σ|往来户期末余额|，非总账净额）。",
        f"回函 {replied_count} 户，回函金额 {money(totals['回函'])} 元，"
        f"回函覆盖率 {pct(reply_ratio) if reply_ratio is not None else '不可计算（往来户余额合计为 0）'}；"
        f"未回函 {len(listing) - replied_count} 户，差异 {int((pd.to_numeric(listing['差异'], errors='coerce').abs() > 0.005).sum())} 笔、"
        f"金额 {money(totals['差异'])} 元。",
        "未回函部分尚未执行替代程序，不得据此定案。",
    ]
    if unmatched:
        notes.insert(3, f"有 {len(unmatched)} 行回函未匹配到发函清单（名称或科目编码不一致），"
                        "已单列于「差异调节」，未纳入统计。")
    for item in reversed(balance_notes):
        notes.insert(1, item)
    if dedupe_note:
        notes.insert(1, dedupe_note)
    summary = {
        "选样规则": f"前 {TOP_N} 户必查，补足至覆盖率 {TARGET_RATIO:.0%} 或 {max_n} 户",
        "往来户数": totals["户数"],
        "发函数": len(listing),
        "发函金额": money(totals["发函"]),
        "往来户余额合计（绝对值）": money(totals["科目余额"]),
        "发函金额覆盖率": pct(totals["发函"] / totals["科目余额"]) if totals["科目余额"] else "不可计算",
        "已回函数": replied_count,
        "回函金额": money(totals["回函"]),
        "回函覆盖率": pct(reply_ratio) if reply_ratio is not None else "不可计算",
        "未回函数": len(listing) - replied_count,
        "差异笔数": int((pd.to_numeric(listing["差异"], errors="coerce").abs() > 0.005).sum()),
        "差异金额": money(totals["差异"]),
    }
    return ProgramResult(
        program_id="P-01", name="往来函证全流程", status=STATUS_COMPUTED,
        tables={"发函清单": listing, "发函统计": statistics,
                "差异调节": pd.DataFrame(differences, columns=DIFF_COLUMNS),
                "未回函清单": pd.DataFrame(no_reply, columns=NO_REPLY_COLUMNS),
                "替代程序": pd.DataFrame(alternative_rows, columns=ALTERNATIVE_COLUMNS)},
        summary=summary, notes=notes,
    )
