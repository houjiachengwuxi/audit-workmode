#!/usr/bin/env python3
"""
人行征信报告（授信机构版）月度负债余额分析工具。

输入：N 份 PDF（每个 PDF 对应一个企业主体），可选 N 个主体名称。
输出：合并图 PNG（明细表 + 堆积柱形图）+ 可选 CSV 明细。

默认时间窗口：分析时点 = 今天（可用 --analysis-date 回溯），结束月 = 上个月月底，
起始月 = 结束月再往前推 24 个月。例：2026/10/05 发起 → 2024/09 ~ 2026/09。
可通过 --start / --end 显式覆盖。

用法：
    python3 analyze_debt.py \
        --pdfs a.pdf b.pdf \
        --names "庚公司" "辛公司" \
        --output result.png [--csv result.csv]
"""
from __future__ import annotations
import argparse
import calendar
import json
import re
import sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

import pymupdf
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import gridspec
import matplotlib.ticker as mtick

# ============================================================================
# 1. PDF 文本提取
# ============================================================================

def extract_text_plain(pdf_path: Path) -> str:
    """按页提取 PDF 文本，不做 sort（保持一列一行，供表格版个人征信解析）。"""
    parts = []
    with pymupdf.open(pdf_path) as doc:
        for i in range(doc.page_count):
            parts.append(doc[i].get_text("text"))
    return "\n".join(parts)


def extract_text(pdf_path: Path) -> str:
    """按页提取 PDF 文本，便于按段解析。"""
    parts = []
    with pymupdf.open(pdf_path) as doc:
        for i in range(doc.page_count):
            parts.append(f"===== Page {i+1} =====\n{doc[i].get_text('text', sort=True)}")
    return "\n".join(parts)


# 出具日期正则：「报告时间：2026-09-22T10:53:19」 或「报告日期：2026-08-07」
REPORT_DATE_RE = re.compile(
    r"报告时间[：:]\s*(\d{4}-\d{2}-\d{2})(?:T\d{2}:\d{2}:\d{2})?"
)


def extract_report_date(text: str) -> str | None:
    """从 PDF 头部抽取征信报告出具日期（报告时间字段）。"""
    m = REPORT_DATE_RE.search(text)
    return m.group(1) if m else None


# ============================================================================
# 2. 文本解析：信贷记录 + 附件1 快照
# ============================================================================

# 业务种类过滤
# 关键：EXCLUDED 用「精确匹配」而非子串包含，避免 "贷款担保项下融资租赁" 等复合表述被误剔
# v2.7.4 改造：从 EXCLUDED_BIZ_FULL 移除"信用证"——信用证不再剔除，而是作为单独主体纳入统计
#   * 信用证 section 位于 "（六）银行承兑汇票和信用证的信贷明细"，不在"信贷记录明细"内
#   * 提取逻辑在 extract_lc_accounts() 中实现
EXCLUDED_BIZ_FULL = {"贷款担保", "保函", "保理", "贴现", "银行承兑汇票"}
# 业务名以这些前缀开头 → 剔除（如"贷款担保业务"、"对外担保项"）
# 注意优先级低于 LOAN 关键词（"贷款担保项下融资租赁" 因含"融资租赁"而纳入）
EXCLUDED_BIZ_PREFIX = ("贷款担保", "对外担保", "对内担保")
# 兼容旧字段名（子串版，用于在过渡期做兜底；新代码全部走精确匹配）
EXCLUDED_BIZ_KEYWORDS = tuple(EXCLUDED_BIZ_FULL)
LOAN_BIZ = {
    "流动资金贷款", "其他贷款", "固定资产贷款",
    "个人住房贷款", "个人消费贷款", "个人经营性贷款",
    "其他个人消费贷款", "助学贷款", "商用房贷款", "汽车贷款",
    "小额贷款", "委托贷款", "融资租赁", "融资性租赁", "融资型租赁",
}
# 业务种类子串包含关键词 —— 当业务名是变体（"融资租赁业务"、"为本人融资租赁担保"等）时,
# 只要含其中任一关键词就纳入。避免漏记融资租赁类负债。
LOAN_KEYWORDS_SUBSTR = {
    "流动资金贷款", "固定资产贷款", "个人住房贷款", "个人消费贷款",
    "个人经营性贷款", "其他个人消费贷款", "助学贷款", "商用房贷款",
    "汽车贷款", "小额贷款", "委托贷款",
    "融资租赁", "融资性租赁", "融资型租赁", "经营性租赁", "售后回租",
}
ACCEPTANCE_BIZ = "银行承兑汇票"
# v2.7.4 新增：信用证业务种类标识
LC_BIZ = "信用证"
# v2.7.4 新增：信用证合并呈现的虚拟主体名
LC_VIRTUAL_NAME = "信用证"
# v2.7.6 新增：银行承兑汇票合并呈现的虚拟主体名（按风险敞口口径）
ACCEPTANCE_VIRTUAL_NAME = "银行承兑汇票敞口"


# ============================================================================
# 2.b 个人征信报告解析（叙述式 + 跨行 + 循环授信）
# ============================================================================
# 个人版 PDF 的"贷款"section 用自然语言描述每条账户，且常跨行。
# 信用卡 / 相关还款责任 / 个人住房 < 100万 / 汽车消费 ≤ 5 笔 在 filter_personal_loans
# 中排除。银行授信式账户 → revolving=True，compute_balance_at 按当前余额保持。

PERSONAL_HOUSING_LIMIT_WAN = 100  # 100 万元 = 100（万元，因个人版 amount 已在提取时 ÷10000 转换为万元）
PERSONAL_AUTO_THRESHOLD = 5       # 汽车消费贷款 ≤ 5 笔全部跳过


def is_personal_report(text: str) -> bool:
    """通过 PDF 首部特征识别个人征信报告。"""
    head = text[:2000]
    return "个人信用报告" in head or ("姓名：" in head and "证件号码" in head)


def _normalize_biz_personal(biz: str) -> str:
    if "个人住房" in biz:
        return "个人住房商业贷款"
    if "个人汽车消费" in biz:
        return "个人汽车消费贷款"
    if "个人经营性" in biz:
        return "个人经营性贷款"
    if "个人消费" in biz:
        return "其他个人消费贷款"
    if "融资租赁" in biz:
        return "融资租赁"
    return biz


def extract_personal_loans(text: str):
    """解析个人版 PDF 的"贷款"+"其他业务"两个 section，返回
       (accounts, snaps, report_date)，accounts 结构与企业版兼容：
         account = f"{inst}|{open_date}|{amount:.0f}"（个人版无账户编号）
         is_closed / revolving / due_date / close_date 等字段补充到位。
    """
    m = re.search(r"报告时间[：:]\s*(\d{4}-\d{2}-\d{2})", text)
    report_date = m.group(1) if m else None

    lines = text.split("\n")
    state = "info"
    section_lines = []
    for line in lines:
        s = line.strip()
        if s == "信用卡":
            state = "credit_card"; continue
        if s == "贷款":
            state = "loan"; continue
        if s == "其他业务":
            state = "other_biz"; continue
        if "相关还款责任信息" in s:
            state = "related_resp"; continue
        if s.startswith("非信贷交易") or s.startswith("查询记录") or s.startswith("公共记录"):
            state = "end"; continue
        if state in ("loan", "other_biz"):
            section_lines.append(line)
    section_text = "\n".join(section_lines)

    # 按 "N. YYYY年" 切分条目（lookahead 不消耗字符）
    parts = re.split(r"(?=\n\s*\d+\.\s+\d{4}年)", section_text)

    accounts = []
    snaps = {}

    def _pamt(s):
        try:
            return float(s.replace(",", ""))
        except (ValueError, AttributeError):
            return None

    for raw in parts:
        item = raw.strip()
        if not item:
            continue
        m = re.match(r"^\s*(\d+)\.\s+(\d{4})年(\d{2})月(\d{2})日(.+)$", item, re.DOTALL)
        if not m:
            continue
        _, y, mo, d, rest = m.groups()
        try:
            open_date = date(int(y), int(mo), int(d))
        except ValueError:
            continue
        rest = rest.strip()
        rest_compact = re.sub(r"\s+", "", rest)  # 去空白后用于跨行余额 / 已结清正则

        biz_type = amount = inst = due_date = None
        is_closed = False
        close_date = None
        is_revolving = False
        balance = balance_date = None

        if "发放的" in rest:
            m1 = re.match(r"^(.*?)发放的([\d,]+\.?\d*)元（人民币）(.+)$", rest, re.DOTALL)
            if m1:
                inst = m1.group(1).strip()
                amount = _pamt(m1.group(2)) / 10000  # 元 → 万元（与企业版口径一致）
                after = m1.group(3).strip()
                biz_type = after.split("，")[0].strip()
                m_due = re.search(r"(\d{4})年(\d{2})月(\d{2})日到期", after)
                if m_due:
                    try:
                        due_date = date(int(m_due.group(1)), int(m_due.group(2)), int(m_due.group(3)))
                    except ValueError:
                        due_date = None
                m_close = re.search(r"(\d{4})年(\d{2})月已结清", rest_compact)
                if m_close:
                    is_closed = True
                    cy, cm = int(m_close.group(1)), int(m_close.group(2))
                    close_date = date(cy, cm, calendar.monthrange(cy, cm)[1])
                m_bal = re.search(
                    r"截至(\d{4})年(\d{2})月，余额(?:为)?([\d,]+\.?\d*)",
                    rest_compact
                )
                if m_bal:
                    balance = _pamt(m_bal.group(3)) / 10000  # 元 → 万元
                    try:
                        balance_date = date(
                            int(m_bal.group(1)), int(m_bal.group(2)),
                            calendar.monthrange(int(m_bal.group(1)), int(m_bal.group(2)))[1],
                        )
                    except ValueError:
                        balance_date = None
        elif "授信" in rest:
            m2 = re.match(r"^(.*?)为(.+?)授信", rest, re.DOTALL)
            if m2:
                inst = m2.group(1).strip()
                biz_type = m2.group(2).strip()
                is_revolving = True
                m_bal = re.search(
                    r"截至(\d{4})年(\d{2})月，信用额度[\d,]+\.?\d*元（人民币），余额(?:为)?([\d,]+\.?\d*)",
                    rest_compact,
                )
                if m_bal:
                    balance = _pamt(m_bal.group(3)) / 10000  # 元 → 万元
                    try:
                        balance_date = date(
                            int(m_bal.group(1)), int(m_bal.group(2)),
                            calendar.monthrange(int(m_bal.group(1)), int(m_bal.group(2)))[1],
                        )
                    except ValueError:
                        balance_date = None
                m_exp = re.search(r"额度有效期至(\d{4})年(\d{2})月(\d{2})日", rest)
                if m_exp:
                    try:
                        due_date = date(int(m_exp.group(1)), int(m_exp.group(2)), int(m_exp.group(3)))
                    except ValueError:
                        due_date = None
                amount = balance if balance is not None else 0
                m_close = re.search(r"(\d{4})年(\d{2})月已结清", rest_compact)
                if m_close:
                    is_closed = True
                    cy, cm = int(m_close.group(1)), int(m_close.group(2))
                    close_date = date(cy, cm, calendar.monthrange(cy, cm)[1])
        elif "办理" in rest:
            m3 = re.match(r"^(.*?)办理(?:的)?([\d,]+\.?\d*)元（人民币）(.+)$", rest, re.DOTALL)
            if m3:
                inst = m3.group(1).strip()
                if inst.endswith("办理"):
                    inst = inst[:-2]
                amount = _pamt(m3.group(2)) / 10000  # 元 → 万元
                after = m3.group(3).strip()
                biz_type = after.split("，")[0].strip()
                m_close = re.search(r"(\d{4})年(\d{2})月已结清", rest_compact)
                if m_close:
                    is_closed = True
                    cy, cm = int(m_close.group(1)), int(m_close.group(2))
                    close_date = date(cy, cm, calendar.monthrange(cy, cm)[1])
        else:
            continue

        if biz_type is None or inst is None or amount is None:
            continue

        biz_norm = _normalize_biz_personal(biz_type)
        snap_key = f"{inst}|{open_date.isoformat()}|{amount:.0f}"
        accounts.append({
            "account": snap_key,
            "inst": inst,
            "biz_type": biz_norm,
            "open_date": open_date.isoformat(),
            "due_date": due_date.isoformat() if due_date else None,
            "amount": amount,
            "is_closed": is_closed,
            "revolving": is_revolving,
            "close_date": close_date.isoformat() if close_date else None,
        })
        snap = {}
        if balance is not None:
            snap["balance"] = balance
            snap["balance_date"] = balance_date.isoformat() if balance_date else None
        if close_date:
            snap["last_repay_date"] = close_date.isoformat()
        snaps[snap_key] = snap

    return accounts, snaps, report_date


def filter_personal_loans_explained(accounts: list[dict]):
    """个人版业务过滤（返回 kept, dropped），并给每条剔除项写 `_drop_reason`。

    规则（v2.10 沿用既有口径）：
       1. 个人住房商业贷款 且 发放金额 < 100 万元 → 剔除
       2. 个人汽车消费贷款：累计笔数 ≤ 5 → 全部剔除；> 5 笔 → 全部纳入
       3. 信用卡/贷记卡/准贷记卡：在「（四）贷记卡账户」section，不参与贷款解析
       4. 担保负债（「（五）相关还款责任信息」）：属或有负债，不参与贷款解析
    """
    dropped = []
    for a in accounts:
        if a.get("biz_type") == "个人住房商业贷款" and (a.get("amount") or 0) < PERSONAL_HOUSING_LIMIT_WAN:
            a["_drop_reason"] = f"个人住房商业贷款 < {PERSONAL_HOUSING_LIMIT_WAN} 万元（既有规则剔除）"
            dropped.append(a)
    drop_ids = {id(x) for x in dropped}
    kept = [a for a in accounts if id(a) not in drop_ids]
    auto = [a for a in kept if a.get("biz_type") == "个人汽车消费贷款"]
    if 0 < len(auto) <= PERSONAL_AUTO_THRESHOLD:
        for a in auto:
            a["_drop_reason"] = f"个人汽车消费贷款累计 {len(auto)} 笔 ≤ {PERSONAL_AUTO_THRESHOLD}（既有规则剔除）"
            dropped.append(a)
    drop_ids = {id(x) for x in dropped}
    kept = [a for a in accounts if id(a) not in drop_ids]
    return kept, dropped


# ============================================================================
# 2.c 表格版个人征信（授信机构版）解析 —— v2.9.1
# ----------------------------------------------------------------------------
# 新版个人征信（授信机构版）不再是叙述式（"X银行发放的X元（人民币）"），而是表格式：
#   （一）非循环贷账户 /（二）循环额度下分账户 /（三）循环贷账户
# 每个账户由若干「标题行组 → 值行组」构成（标题数 = 值数），PDF 分页会拆开标题组。
# 本解析按「标题组/值组」配对还原字段，并先合并被换行拆开的复合标题。
#
# 口径：
#   * 非循环贷 / 循环额度下分账户 → 开立日(借款额) 线性到「截至日」余额，之后水平保持
#     （对应规则 3.5：只按征信已披露的最近余额外推，不再预测未来）
#   * 循环贷账户（循环授信）→ revolving=True，自开立日起按当前余额保持（规则 12）
#   * 已结清账户 → 开立日线性到「账户关闭日期」归零
#   * 贷记卡 / 相关还款责任信息 / 授信协议信息 三个 section 不纳入
# ============================================================================

PERSONAL_TABLE_HEADERS = {
    "管理机构", "账户标识", "开立日期", "到期日期", "借款金额", "账户授信额度",
    "账户币种", "业务种类", "担保方式", "还款期数", "还款频率", "还款方式",
    "共同借款标志", "账户状态", "五级分类", "余额", "剩余还款期数", "本月应还款",
    "应还款日", "本月实还款", "最近一次还款日期", "当前逾期期数", "当前逾期总额",
    "逾期31—60天未还本金", "逾期61－90天未还本金", "逾期91－180天未还本金",
    "逾期180天以上未还本金", "账户关闭日期", "销户日期", "共享授信额度",
    "授信额度", "授信限额", "授信限额编号", "已用额度", "币种",
}
PERSONAL_TABLE_PARTIAL = ("最近一次", "逾期31—60天", "逾期61－90天",
                          "逾期91－180天", "逾期180天以上", "未出单的大额")
PERSONAL_GUAR_VALUES = {"抵押", "保证", "信用/无担保", "信用/担保", "质押", "信用", "--"}


def _pt_lines(text: str) -> list:
    """切行 → 去空行/分页 → 合并被换行拆开的复合标题。"""
    out = []
    for ln in text.split("\n"):
        s = ln.strip()
        if not s:
            continue
        if s.startswith("===== Page"):
            continue
        if re.match(r"^第\s*\d+\s*页[，,／/]?\s*共\s*\d+\s*页$", s):
            continue
        out.append(s)
    merged = []
    for s in out:
        if merged and merged[-1] in PERSONAL_TABLE_PARTIAL:
            merged[-1] += s
        else:
            merged.append(s)
    return merged


def _pt_is_hdr(s: str) -> bool:
    return s in PERSONAL_TABLE_HEADERS or s.startswith("截至")


def _pt_pairs(lines):
    """按「标题组 → 值组」配对。

    「截至YYYY年MM月DD日」是组标签而非字段名：若把它计入标题组，整组会错位一格
    （实证：余额被读成下一个字段「剩余还款期数」，166,667 变成 25 → 0.0025 万）。
    """
    pairs, i, n = [], 0, len(lines)
    while i < n:
        if _pt_is_hdr(lines[i]):
            hdr = []
            while i < n and _pt_is_hdr(lines[i]):
                s = lines[i]
                i += 1
                if s.startswith("截至"):
                    continue          # 组标签，不占值位
                hdr.append(s)
            vals = []
            while i < n and not _pt_is_hdr(lines[i]):
                vals.append(lines[i])
                i += 1
            if hdr:
                pairs.append((hdr, vals))
        else:
            i += 1
    return pairs


def _pt_val(hdr, vals, name):
    if name in hdr:
        idx = hdr.index(name)
        if idx < len(vals):
            return vals[idx]
    return None


def _pt_date(s):
    if not s:
        return None
    m = re.fullmatch(r"(\d{4})\.(\d{2})\.(\d{2})", s.strip())
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def _pt_num(s):
    if not s:
        return None
    s = s.replace(",", "").strip()
    if not re.fullmatch(r"\d+(\.\d+)?", s):
        return None
    return float(s)


def _pt_biz_from_group(hdr, vals):
    """从「业务种类…」组取业务种类：值可折行，遇担保方式/纯数字字段即止。"""
    if "业务种类" not in hdr:
        return None
    idx = hdr.index("业务种类")
    acc = ""
    for v in vals[idx:]:
        if v in PERSONAL_GUAR_VALUES:
            break
        m = re.search(r"[0-9]", v)
        if m:
            acc += v[:m.start()]
            break
        acc += v
    return acc or None


def extract_personal_table_accounts(text: str):
    """解析表格版个人征信，返回 (accounts, snaps, report_date)。"""
    m = (re.search(r"报告时间[：:]\s*(\d{4})\.(\d{2})\.(\d{2})", text)
         or re.search(r"报告时间[：:]\s*(\d{4})-(\d{2})-(\d{2})", text))
    report_date = f"{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else None
    fallback_asof = date.fromisoformat(report_date) if report_date else None

    lines = _pt_lines(text)
    sec = None
    blocks = []
    for s in lines:
        if s.startswith("（一）") and "非循环贷" in s:
            sec = "nonrev"
            continue
        if s.startswith("（二）") and "循环额度下分账户" in s:
            sec = "sub"
            continue
        if s.startswith("（三）") and "循环贷" in s:
            sec = "revolve"
            continue
        if re.match(r"^（[四五六七]）", s) or re.match(r"^[三四五六七]\s", s):
            sec = None
            continue
        if sec is None:
            continue
        if s == "账户" or re.match(r"^账户\s*\d+", s) or s.startswith("账户（授信"):
            blocks.append({"sec": sec, "lines": []})
            continue
        if blocks and blocks[-1]["sec"] == sec:
            blocks[-1]["lines"].append(s)

    accounts, snaps = [], {}
    for b in blocks:
        pairs = _pt_pairs(b["lines"])
        inst = biz = open_s = due_s = amt_s = bal_s = asof_s = status = close_s = None
        for hdr, vals in pairs:
            if inst is None:
                inst = _pt_val(hdr, vals, "管理机构")
            if open_s is None:
                open_s = _pt_val(hdr, vals, "开立日期")
            if due_s is None:
                due_s = _pt_val(hdr, vals, "到期日期")
            if amt_s is None:
                amt_s = _pt_val(hdr, vals, "借款金额") or _pt_val(hdr, vals, "账户授信额度")
            if status is None:
                status = _pt_val(hdr, vals, "账户状态")
            if close_s is None:
                close_s = _pt_val(hdr, vals, "账户关闭日期") or _pt_val(hdr, vals, "销户日期")
            if bal_s is None and "余额" in hdr:
                bal_s = _pt_val(hdr, vals, "余额")
            if asof_s is None:
                for h in hdr:
                    if h.startswith("截至"):
                        asof_s = h
                        break
            if not biz and "业务种类" in hdr:
                acc = ""
                for v in vals:
                    if v in PERSONAL_GUAR_VALUES:
                        break
                    acc += v
                biz = acc

        open_d = _pt_date(open_s)
        if open_d is None or not biz:
            continue
        m_as = re.search(r"截至\s*(\d{4})年(\d{2})月(\d{2})日", asof_s) if asof_s else None
        asof_d = None
        if m_as:
            try:
                asof_d = date(int(m_as.group(1)), int(m_as.group(2)), int(m_as.group(3)))
            except ValueError:
                asof_d = None
        close_d = _pt_date(close_s)
        is_closed = close_d is not None or (status is not None and ("结清" in status or "销户" in status))
        amt_wan = (_pt_num(amt_s) or 0.0) / 10000.0
        bal_raw = _pt_num(bal_s)
        bal_wan = bal_raw / 10000.0 if bal_raw is not None else None
        biz_norm = _normalize_biz_personal(biz)
        key = f"{inst or '未知机构'}|{open_d.isoformat()}|{amt_wan:.0f}"

        acct = {
            "account": key,
            "inst": inst or "未知机构",
            "biz_type": biz_norm,
            "open_date": open_d.isoformat(),
            "due_date": None,
            "amount": amt_wan,
            "is_closed": is_closed,
            "revolving": (b["sec"] == "revolve" and not is_closed),
            "close_date": close_d.isoformat() if close_d else None,
        }
        snap = {}
        if is_closed:
            end_d = close_d or asof_d or fallback_asof
            if end_d is not None:
                acct["due_date"] = end_d.isoformat()
            if close_d is not None:
                snap["last_repay_date"] = close_d.isoformat()
        else:
            anchor = asof_d or fallback_asof
            if bal_wan is not None and anchor is not None:
                snap["balance"] = bal_wan
                snap["balance_change_date"] = anchor.isoformat()
        accounts.append(acct)
        snaps[key] = snap

    return accounts, snaps, report_date


def filter_personal_loans(accounts: list[dict]) -> list[dict]:
    """向后兼容：只返回保留项。"""
    kept, _ = filter_personal_loans_explained(accounts)
    return kept


# ---------------------------------------------------------------------------
# 2.c 授信机构版（表格型）个人征信解析 —— v2.10
# ---------------------------------------------------------------------------
# 真实的人行「个人信用报告（授信机构版）」不是叙述式，而是表格型：
#   「三 信贷交易信息明细」
#     （一）非循环贷账户 / （二）循环额度下分账户 / （三）循环贷账户  ← 逐「账户N」分块
#        管理机构|账户标识|开立日期|到期日期|借款金额|账户币种
#        业务种类|担保方式|还款期数|还款频率|还款方式|共同借款标志
#        截至YYYY年MM月DD日       → 「正常 正常 余额 …」行（结清块则为「结清 关闭日期」）
#     （四）贷记卡账户 / （五）相关还款责任信息 / （六）授信协议信息      ← 不计入
# 旧 extract_personal_loans 只认叙述式（「N. YYYY年…发放的…」），在表格型报告上解析出 0 条，
# 这是「三份个人征信完全没统计」的直接原因。本解析器按表格型结构重写。

PERSONAL_SECS = ["（一）非循环贷账户", "（二）循环额度下分账户", "（三）循环贷账户",
                 "（四）贷记卡账户", "（五）相关还款责任信息", "（六）授信协议信息"]
PERSONAL_LOAN_KIND = {"（一）非循环贷账户": "非循环", "（二）循环额度下分账户": "循环额度下分账户",
                      "（三）循环贷账户": "循环"}
PERSONAL_PAGE_NOISE_RE = re.compile(r"^\s*(第\s*\d+\s*页[，,]\s*共\s*\d+\s*页|=====\s*Page\s*\d+\s*=====|Page\s*\d+)\s*$")
PERSONAL_ACCT_SPLIT_RE = re.compile(r"\n[ \t]*账户(?:\d+)?[ \t]*(?:（授信协议标识：[^）]*）)?[ \t]*\n")
PERSONAL_STATUS_RE = re.compile(
    r"^(正常|关注|次级|可疑|损失|结清|逾期|已结清)\s+(正常|关注|次级|可疑|损失|结清|逾期|--)\s+"
    r"([\d,]+(?:\.\d+)?|--)\s+")


def _clean_personal_text(text: str) -> str:
    """去掉分页噪声行（第 x 页，共 y 页 / ===== Page n =====），否则会把「结清」行
    与「业务种类」折行判错（实证：结清行被页脚截断 → 账户被当作未结清）。"""
    out = []
    for ln in text.split("\n"):
        if PERSONAL_PAGE_NOISE_RE.match(ln):
            continue
        out.append(ln)
    return "\n".join(out)


def _personal_sections(text: str) -> dict:
    idx = []
    for kw in PERSONAL_SECS:
        i = text.find(kw)
        if i >= 0:
            idx.append((i, kw))
    idx.sort()
    out = {}
    for k, (i, kw) in enumerate(idx):
        j = idx[k + 1][0] if k + 1 < len(idx) else len(text)
        out[kw] = text[i:j]
    return out


def _personal_biz_type(lines: list) -> str:
    """取「业务种类」列：表头行之后逐行拼接（可折行），遇状态字段停止；
    再在首个数字或担保方式关键词处截断（列宽把「还款期数」等挤到同一行）。"""
    start = None
    for i, l in enumerate(lines):
        if "业务种类" in l and "担保方式" in l:
            start = i
            break
    if start is None:
        return ""
    chunk = []
    for l in lines[start + 1:]:
        s = l.strip()
        if not s:
            continue
        if s.startswith("截至") or "账户状态" in s or "账户关闭日期" in s:
            break
        chunk.append(s)
    s = re.sub(r"\s+", "", "".join(chunk))
    cut = len(s)
    for kw in ("抵押", "质押", "保证", "信用", "--", "无担保"):
        k = s.find(kw)
        if k >= 3 and k < cut:
            cut = k
    m = re.search(r"[0-9]", s)
    if m and m.start() >= 3 and m.start() < cut:
        cut = m.start()
    return s[:cut]


def _parse_personal_block(block: str, kind: str) -> dict | None:
    """解析单个账户块（plain 文本：一行一个单元格）。

    标题组/值组配对还原因 PDF 分页拆行；「截至」组标签已由 _pt_pairs 剔除。
    """
    lines = _pt_lines(block)
    if not lines:
        return None
    pairs = _pt_pairs(lines)
    asof_s = next((x for x in lines if x.startswith("截至")), None)
    inst = open_s = due_s = amt_s = status = close_s = bal_s = biz = None
    for hdr, vals in pairs:
        if inst is None:
            inst = _pt_val(hdr, vals, "管理机构")
        if open_s is None:
            open_s = _pt_val(hdr, vals, "开立日期")
        if due_s is None:
            due_s = _pt_val(hdr, vals, "到期日期")
        if amt_s is None:
            amt_s = _pt_val(hdr, vals, "借款金额") or _pt_val(hdr, vals, "账户授信额度")
        if status is None:
            status = _pt_val(hdr, vals, "账户状态")
        if close_s is None:
            close_s = _pt_val(hdr, vals, "账户关闭日期") or _pt_val(hdr, vals, "销户日期")
        if bal_s is None and "余额" in hdr:
            bal_s = _pt_val(hdr, vals, "余额")
        if not biz:
            biz = _pt_biz_from_group(hdr, vals)

    open_d = _pt_date(open_s)
    if not open_d or not inst:
        return None

    bal_date = None
    if asof_s:
        m = re.search(r"截至\s*(\d{4})年(\d{2})月(\d{2})日", asof_s)
        if m:
            bal_date = f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    close_d = _pt_date(close_s)
    closed = close_d is not None or (status is not None and ("结清" in status or "销户" in status))

    amount = _pt_num(amt_s)
    balance = _pt_num(bal_s)
    return dict(
        inst=inst,
        open_date=open_d.isoformat(),
        due_date=_pt_date(due_s).isoformat() if _pt_date(due_s) else None,
        amount=(amount or 0.0) / 10000.0,
        biz_type=biz or "",
        balance=(balance / 10000.0) if balance is not None else None,
        balance_date=bal_date,
        is_closed=closed,
        close_date=(close_d.isoformat() if close_d else (bal_date if closed else None)),
        kind=kind,
    )


def _inst_type(inst: str) -> str:
    """机构名的「类型」部分：商业银行"FY" → 商业银行。个人征信机构名带掩码代码。"""
    m = re.match(r'^(.*?)(?=["“]|$)', inst or "")
    return (m.group(1) if m else (inst or "")).strip() or "其他"


def extract_personal_accounts(text: str):
    """解析表格型（授信机构版）个人征信 → (accounts, snaps, report_date)。

    与企业版 account 结构兼容，并带 `personal_model=True`（走个人版两点线性余额模型）：
      * 未结清：开立日 → 余额报告日，由放款金额线性摊到上报余额；报告日之后保持该余额
      * 已结清：开立日 → 关闭日，由放款金额线性归零
    机构按「类型」归集（个人-商业银行 / 个人-信托公司 / …），避免图例被几十个掩码代码撑爆。
    """
    m = re.search(r"报告时间[：:]\s*(\d{4})[.\-](\d{2})[.\-](\d{2})", text)
    report_date = f"{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else None

    clean = _clean_personal_text(text)
    secs = _personal_sections(clean)
    accounts, snaps = [], {}
    for kw, kind in PERSONAL_LOAN_KIND.items():
        sec = secs.get(kw)
        if not sec:
            continue
        for blk in PERSONAL_ACCT_SPLIT_RE.split("\n" + sec)[1:]:
            r = _parse_personal_block(blk, kind)
            if not r:
                continue
            biz_norm = _normalize_biz_personal(r["biz_type"])
            key = f"{r['inst']}|{r['open_date']}|{r['amount']:.2f}|{len(accounts)}"
            accounts.append({
                "account": key,
                "inst": f"个人-{_inst_type(r['inst'])}",
                "inst_raw": r["inst"],
                "biz_type": biz_norm,
                "open_date": r["open_date"],
                "due_date": r["due_date"],
                "amount": r["amount"],
                "is_closed": r["is_closed"],
                "close_date": r["close_date"],
                "balance": r["balance"],
                "balance_date": r["balance_date"],
                "revolving": r["kind"] != "非循环",
                "personal_model": True,
            })
            snaps[key] = {}
    return accounts, snaps, report_date


def extract_personal_loans_auto(text: str):
    """个人征信入口：先按表格型解析，解析不出账户再退回叙述式解析器。"""
    accounts, snaps, rdate = extract_personal_accounts(text)
    if accounts:
        return accounts, snaps, rdate
    return extract_personal_loans(text)

DETAIL_ROW_RE = re.compile(
    r"^\s*(?:([LSR]\d{4}-\d)\s+)?([A-Z]\d{3,4})\s+"
    # 业务种类字段允许内部含空格（PDF 排版断行 / OCR 误差常见，如 "融 资 租 赁"）
    r"([\u4e00-\u9fa5A-Za-z·（）/\(\)\s]+?)\s+"
    r"(\d{4}-\d{2}-\d{2})\s+(\d{4}-\d{2}-\d{2})\s+"
    r"人民币元\s+([\d,]+\.?\d*)\s*(?:(\S.*?))?\s*$"
)
ACCOUNT_RE = re.compile(r"^\s*([LSR]\d{4}-\d)\b")
BROKEN_ACCT_PREFIX_RE = re.compile(r"^\s*([LSR]\d{4})-\s*$")


def find_account_number(lines, i, n):
    """查找账户编号：先同行捕获，否则向下查（支持折行 L4785-\\n   0）。"""
    for k in range(i + 1, min(i + 8, n)):
        t = lines[k]
        if not t.strip():
            continue
        m_acc = ACCOUNT_RE.match(t)
        if m_acc:
            return m_acc.group(1)
        m_brk = BROKEN_ACCT_PREFIX_RE.match(t)
        if m_brk:
            prefix = m_brk.group(1)
            for j in range(k + 1, min(k + 5, n)):
                t2 = lines[j].strip()
                m2 = re.match(r"^(\d)\s*$", t2)
                if m2:
                    return f"{prefix}-{m2.group(1)}"
            return None
        break
    return None


def parse_date(s):
    if not s:
        return None
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", s.strip())
    if m:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    return None


def parse_amount(s: str) -> float:
    return float(s.strip().replace(",", ""))


def extract_credit_accounts(text: str):
    """从征信报告中解析所有信贷账户（含已结清/未结清）。"""
    lines = text.split("\n")
    n = len(lines)
    results, seen_keys = [], set()
    state = "pre"
    in_credit_section = False

    for i in range(n):
        s = lines[i].strip()
        if s == "信贷记录明细":
            in_credit_section = True; state = "pre"; continue
        if s in ("公共记录明细", "获得许可记录", "查询记录明细") or s.startswith("附件1"):
            in_credit_section = False; continue
        if not in_credit_section:
            continue
        if s == "未结清信贷":
            state = "open"; continue
        if s == "已结清信贷":
            state = "closed"; continue
        if s.startswith("银行承兑汇票") or s.startswith("银行保函") or s == "授信信息" or s.startswith("非循环信用"):
            state = "pre"; continue
        if state not in ("open", "closed"):
            continue

        m = DETAIL_ROW_RE.match(lines[i])
        if not m:
            continue
        inline_acc, inst, biz_type = m.group(1), m.group(2), m.group(3).strip()
        open_d, due_d, amt = m.group(4), m.group(5), m.group(6)

        account = inline_acc or find_account_number(lines, i, n)

        key = f"{account or (inst + '-' + open_d + '-' + amt)}|{state}"
        if key in seen_keys:
            continue
        seen_keys.add(key)

        results.append({
            "account": account,
            "inst": inst,
            "biz_type": biz_type,
            "open_date": parse_date(open_d).isoformat() if parse_date(open_d) else None,
            "due_date": parse_date(due_d).isoformat() if parse_date(due_d) else None,
            "amount": parse_amount(amt),
            "is_closed": state == "closed",
        })
    return results


# ============================================================================
# 2.a 信用证账户提取（v2.7.4 新增）
# ============================================================================
# 信用证 section 位于"（六）银行承兑汇票和信用证的信贷明细"，不在"信贷记录明细"内
# 两种表格格式：
#   * 未结清：账户编号 | 开立日期 | 到期日 | 币种 | 金额 | 反担保方式 | 保证金比例 | 余额 | 风险敞口 | 授信协议编号 | 信息报告日期
#   * 已结清：账户编号 | 开立日期 | 到期日 | 币种 | 金额 | 关闭日期 | 垫款标志
# 风险敞口优先：若 PDF 中"风险敞口"字段非空且非 -- → 用该值；否则按 金额 × (1 - 保证金比例) 计算
# 金额单位：人民币元（脚本中转换为万元以与企业版对齐）

# 未结清账户是 3 行/账户结构：
#   第 1 行：<开立日期> <到期日> 人民币元 <金额> <反担保方式>
#   第 2 行：<账户编号>
#   第 3 行：<保证金比例>% <余额> <风险敞口> <授信协议> <信息报告日期>
# 已结清账户是单行结构：
#   <账户编号> <开立日期> <到期日> 人民币元 <金额> <关闭日期> <垫款标志>
LC_HDR_RE = re.compile(r"^\s*\d+\.(未结清|已结清)业务")
LC_INST_RE = re.compile(r"授信机构[:：]\s*([A-Z]\d{3,4})")
LC_BIZ_HDR_RE = re.compile(r"业务种类[:：]\s*信用证")
# 未结清 第 1 行（日期行）: 2026-08-06 2027-08-06 人民币元 800 抵押
# v2.7.6：账户编号可能与日期行同行（如 "A4544-0 2026-06-10 2026-12-10 人民币元 50 ..."），
#          也可能单独成行（如 "A1607-0"），两种都支持
LC_OPEN_LINE1_RE = re.compile(
    r"^(?:([A-Z]\d{4}-\d)\s+)?(\d{4}-\d{2}-\d{2})\s+(\d{4}-\d{2}-\d{2})\s+人民币元\s+"
    r"([\d,.]+)\s*(.*?)\s*$"
)
# 未结清 第 2 行（账号行）: F9698-0
LC_OPEN_LINE2_RE = re.compile(r"^\s*([A-Z]\d{4}-\d)\s*$")
# 未结清 第 3 行（敞口行）: 0% 800 -- -- 2026-08-06
# token 序列：保证金比例% | 余额 | 风险敞口 | 授信协议编号 | 信息报告日期
# 授信协议编号字段可能为空（"--"），但 split 后仍是 5 个 token（日期在最末）
LC_OPEN_LINE3_RE = re.compile(
    r"^\s*(\d+(?:\.\d+)?)\s*%\s+([\d,.]+|--)\s+([\d,.]+|--)\s+(\S*)\s+(\d{4}-\d{2}-\d{2})"
)
# 已结清 单行: F3867-0 2014-12-05 2015-12-05 人民币元 775 2015-12-07 否
LC_ACCT_CLOSED_RE = re.compile(
    r"^([A-Z]\d{4}-\d)\s+(\d{4}-\d{2}-\d{2})\s+(\d{4}-\d{2}-\d{2})\s+人民币元\s+"
    r"([\d,.]+)\s+(\d{4}-\d{2}-\d{2}|--)\s+(是|否|--)\s*$"
)
# 识别 11 列未结清 LC 表头（用于跳过表头）
LC_OPEN_HDR_KEYWORDS = ("开立日期", "到期日", "币种", "金额", "反担保方式",
                        "账户编号", "保证金比例", "余额", "风险敞口", "授信协议编号",
                        "信息报告日期")
# 识别 7 列已结清 LC 表头
LC_CLOSED_HDR_KEYWORDS = ("账户编号", "开立日期", "到期日", "币种",
                          "金额", "关闭日期", "垫款标志")


def _parse_pct(s: str) -> float:
    """'0%' / '50.5%' → 0.0 / 0.505"""
    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*%\s*$", s)
    return float(m.group(1)) / 100.0 if m else 0.0


def extract_lc_accounts(text: str):
    """从"（X）银行承兑汇票和信用证的信贷明细"section 解析**信用证 / 银行承兑汇票**账户。

    v2.7.6：两类业务同构（同一张表），统一用一个解析器处理。

    返回 list of dict，每条字段：
        account, inst, biz_type("信用证"/"银行承兑汇票"), open_date, due_date,
        amount(万元), is_closed, close_date, deposit_ratio(0~1), risk_exposure(万元),
        is_lc=True

    未结清表（3 行/账户）：
        第 1 行：<开立日期> <到期日> 人民币元 <金额> <反担保方式>   （账户编号可能同行）
        第 2 行：<账户编号>                                        （也可能单独成行）
        第 3 行：<保证金比例>% <余额> <风险敞口> <授信协议编号> <信息报告日期>
    已结清表（单行/账户）：
        <账户编号> <开立日期> <到期日> 人民币元 <金额> <关闭日期> <垫款标志>

    敞口计算优先级：风险敞口字段(若非空且非 "--") → 否则 余额(若非空且非 "--")
                  → 否则 名义金额 × (1 - 保证金比例)。
    """
    lines = text.split("\n")
    n = len(lines)

    # ---- 定位所有子 section 头："N.未结清业务 / N.已结清业务  授信机构：X  业务种类：Y" ----
    hdr_idx = []
    for i, line in enumerate(lines):
        if "业务种类" not in line:
            continue
        if LC_BIZ not in line and ACCEPTANCE_BIZ not in line:
            continue
        m = LC_HDR_RE.match(line.strip())
        if not m:
            continue
        hdr_idx.append((i, m.group(1) == "已结清"))

    results = []
    for k, (i, is_closed_section) in enumerate(hdr_idx):
        biz = LC_BIZ if LC_BIZ in lines[i] else ACCEPTANCE_BIZ
        inst = None
        m_inst = LC_INST_RE.search(lines[i])
        if m_inst:
            inst = m_inst.group(1)
        else:  # 机构号可能被排版拆到上一行
            for j in range(i - 1, max(0, i - 5), -1):
                m_i2 = LC_INST_RE.search(lines[j])
                if m_i2:
                    inst = m_i2.group(1)
                    break
        end = hdr_idx[k + 1][0] if k + 1 < len(hdr_idx) else n
        # 章节边界
        for j in range(i + 1, end):
            s_j = lines[j].strip()
            if (s_j.startswith("附件") or s_j.startswith("公共记录")
                    or s_j.startswith("查询记录") or s_j.startswith("历史表现")
                    or s_j.startswith("财务报表")
                    or (s_j.startswith("（") and "银行承兑" in s_j)):
                end = j
                break

        if is_closed_section:
            for j in range(i + 1, end):
                m_acc = LC_ACCT_CLOSED_RE.match(lines[j].strip())
                if not m_acc:
                    continue
                account, open_d, due_d, amt_s, close_d, _flag = m_acc.groups()
                results.append({
                    "account": account,
                    "inst": inst,
                    "biz_type": biz,
                    "open_date": open_d,
                    "due_date": due_d,
                    "amount": float(amt_s.replace(",", "")),  # "人民币元" 实为人行口径的"万元"
                    "is_closed": True,
                    "close_date": close_d if close_d and close_d != "--" else None,
                    "deposit_ratio": 0.0,
                    "risk_exposure": 0.0,   # 已结清的敞口在下面按机构比例回填
                    "is_lc": True,
                })
            continue

        # ---- 未结清：以"敞口行"为锚点，向前找日期行与账户编号 ----
        for j in range(i + 1, end):
            m3 = LC_OPEN_LINE3_RE.match(lines[j].strip())
            if not m3:
                continue
            pct_s, bal_s, risk_s, _proto, _report = m3.groups()
            open_d = due_d = account = None
            amt_wan = None
            for jj in range(j - 1, max(i, j - 8), -1):
                s_jj = lines[jj].strip()
                m1 = LC_OPEN_LINE1_RE.match(s_jj)
                if m1 and open_d is None:
                    open_d, due_d, amt_s = m1.group(2), m1.group(3), m1.group(4)
                    amt_wan = float(amt_s.replace(",", ""))
                    if m1.group(1):
                        account = m1.group(1)
                    continue
                m2 = LC_OPEN_LINE2_RE.match(s_jj)
                if m2 and account is None:
                    account = m2.group(1)
            if not open_d or not account:
                continue
            deposit_ratio = _parse_pct(pct_s)
            if risk_s and risk_s != "--":
                risk_exposure_wan = float(risk_s.replace(",", ""))   # PDF 已给敞口（万元）
            elif bal_s and bal_s != "--":
                risk_exposure_wan = float(bal_s.replace(",", ""))     # 退而用余额（万元）
            else:
                risk_exposure_wan = amt_wan * (1.0 - deposit_ratio)
            results.append({
                "account": account,
                "inst": inst,
                "biz_type": biz,
                "open_date": open_d,
                "due_date": due_d,
                "amount": amt_wan,
                "is_closed": False,
                "close_date": None,
                "deposit_ratio": deposit_ratio,
                "risk_exposure": risk_exposure_wan,
                "is_lc": True,
            })
    return results


def apply_deposit_ratio_to_closed(accounts: list) -> list:
    """已结清的信用证/银承账户在 PDF 中没有"保证金比例"字段，按**同机构未结清账户的
    常见保证金比例**折算历史敞口（ratio_assumed=True 表示这是推算值，不是报表原值）。"""
    by_inst = defaultdict(list)
    for a in accounts:
        if not a.get("is_closed"):
            by_inst[a.get("inst")].append(a.get("deposit_ratio") or 0.0)
    modal = {}
    for inst, rs in by_inst.items():
        if rs:
            modal[inst] = max(set(rs), key=rs.count)
    for a in accounts:
        if a.get("is_closed"):
            r = modal.get(a.get("inst"), 0.0)
            a["deposit_ratio"] = r
            a["ratio_assumed"] = True
            a["risk_exposure"] = float(a.get("amount") or 0.0) * (1.0 - r)
    return accounts


def compute_lc_balance(account: dict, point: date) -> float:
    """计算信用证账户在 point 时点的有效敞口（万元）。

    规则：
      * point < open_d → 0（信用证未开立）
      * 已结清账户：point >= close_date → 0；否则按风险敞口保持
      * 未结清账户：point < due_d → 风险敞口；point >= due_d → 0
    """
    open_d = parse_date(account.get("open_date"))
    due_d = parse_date(account.get("due_date"))
    risk_exposure = float(account.get("risk_exposure", account.get("amount", 0.0)))
    if not open_d or point < open_d:
        return 0.0
    if account.get("is_closed"):
        close_d = parse_date(account.get("close_date"))
        if close_d and point >= close_d:
            return 0.0
        # 已结清但 close_date 缺失：按到期日兜底
        if due_d and point >= due_d:
            return 0.0
        return risk_exposure
    # 未结清
    if due_d and point >= due_d:
        return 0.0
    return risk_exposure


SNAPSHOT_HDR_RE = re.compile(
    r"^\s*(\d+)\.\s*(未结清|已结清)账户编号[:：]\s*([LSR]\d{4}-\d)\s*"
    r"授信机构[:：]\s*([A-Z]\d{3,4})\s*业务种类[:：]\s*([\u4e00-\u9fa5A-Za-z·（）/\(\)]+?)\s*$"
)


def extract_snapshot_latest(text: str):
    """附件1 中每个账户取**第一个 3-line 块**（最近一次）的快照。

    字段：报告日 / 余额 / 余额变化日 / 最近一次实际还款日 / 最近一次实还总额 / 还款形式
    """
    out = {}
    lines = text.split("\n")
    n = len(lines)
    blocks, block_ends = [], []
    for i, line in enumerate(lines):
        m = SNAPSHOT_HDR_RE.match(line)
        if m:
            blocks.append({"start": i, "header": m})
            block_ends.append(i)
    for bi, blk in enumerate(blocks):
        start = blk["start"]
        end = block_ends[bi + 1] if bi + 1 < len(block_ends) else n
        account = blk["header"].group(3)
        biz_type = blk["header"].group(5).strip()
        # 加固：EXCLUDED 改为「精确匹配 + 去空白」，避免 "贷款担保项下融资租赁" 等复合表述被误剔
        biz_type_compact = biz_type.replace(" ", "").replace("\u3000", "")
        if biz_type_compact in EXCLUDED_BIZ_FULL:
            continue
        i = start + 1
        snap = {}
        found = False
        while i < end:
            line_i = lines[i].strip()
            m_dt = re.match(r"^(\d{4}-\d{2}-\d{2})\s*$", line_i)
            if not m_dt:
                i += 1; continue
            if not found:
                # v2.7.2 关键修正：根据用户的反馈，3 层标题对应 3 层数字的表结构里：
                #   * 倒数第二行 (middle value row) 的日期 = "最近一次还款日期"（决定账户是否已结清）
                #   * 最下面 (bottom value row) 的日期 = "信息报告日期"（不重要，金融机构上报 PBOC 的时间）
                # PDF 抽取后，"倒数第二行" 是一个独立的日期-only 行（如 "    2024-12-04"），
                # 所以第一个 date-only 行就是"最近一次还款日期"，命名为 last_repay_date。
                snap["last_repay_date"] = m_dt.group(1)
                # 信息报告日期暂存为 info_report_date（与最近一次实际还款日期位置不同，
                # 在最下面行的最右列；目前 PDF 抽取中常与最近一次实际还款日期合并或
                # 出现在下一个 token；保留以备后续分析需要）
                snap["info_report_date"] = None
                if i - 1 >= start + 1:
                    prev = lines[i - 1].strip()
                    tokens = re.findall(r"\S+", prev)
                    bal_val = bal_dt = classification = None
                    for tk in tokens:
                        if re.match(r"^[\d,]+\.?\d*$", tk) and bal_val is None:
                            bal_val = parse_amount(tk); continue
                        if re.match(r"^\d{4}-\d{2}-\d{2}$", tk) and bal_dt is None:
                            bal_dt = tk; continue
                        if tk in ("正常","关注","不良","次级","可疑","损失","违约","未分类") and classification is None:
                            classification = tk
                    snap["balance"] = bal_val
                    snap["balance_change_date"] = bal_dt
                    snap["classification"] = classification
                if i + 1 < end:
                    nxt = lines[i + 1].strip()
                    tks = re.findall(r"\S+", nxt)
                    idx = 1
                    if idx < len(tks) and re.match(r"^\d{4}-\d{2}-\d{2}$", tks[idx]): idx += 1
                    if idx < len(tks) and re.match(r"^[\d,]+\.?\d*$", tks[idx]): idx += 1
                    if idx < len(tks) and re.match(r"^\d{4}-\d{2}-\d{2}$", tks[idx]):
                        # 最下面行的"最近一次实际还款日期"（与最近一次还款日期通常一致，
                        # 但若不同则表示银行实际结算与征信快照日有 1 天偏差）
                        snap["actual_repay_date"] = tks[idx]; idx += 1
                    if idx < len(tks) and re.match(r"^[\d,]+\.?\d*$", tks[idx]):
                        snap["last_repay_amt"] = parse_amount(tks[idx]); idx += 1
                    if idx < len(tks):
                        snap["last_repay_form"] = tks[idx]
                    # 最下面行的最后一列"信息报告日期"是另一个独立日期
                    # （在 PDF 抽取中常与最近一次实际还款日期同行，单独再寻找一次 date-only 行）
                    for k in range(i + 2, min(i + 6, end)):
                        lk = lines[k].strip()
                        if re.match(r"^\d{4}-\d{2}-\d{2}$", lk) and lk != snap["last_repay_date"]:
                            snap["info_report_date"] = lk
                            break
                found = True
            i += 3
        if snap:
            snap.setdefault("balance", 0)
            snap.setdefault("last_repay_date", None)
            snap.setdefault("last_repay_amt", None)
            out[account] = snap
    return out


# ============================================================================
# 3. 时点余额计算（规则 3-5）
# ============================================================================

# v2.7.5：附件1 的月度快照行 / 信息报告日期行
#   余额行： <余额> <余额变化日期> <五级分类> <五级分类认定日期> <逾期总额> <逾期本金> <逾期月数>
#   报告日行： <信息报告日期>（纯日期行）
SNAP_VAL_RE = re.compile(
    r"^\s*([\d,]+(?:\.\d+)?)\s+(\d{4}-\d{2}-\d{2})\s+"
    r"(正常|关注|次级|可疑|损失|不良|违约|未分类)\b"
)
SNAP_DATE_ONLY_RE = re.compile(r"^\s*(\d{4}-\d{2}-\d{2})\s*$")


def extract_snapshot_history(text: str) -> dict:
    """附件1 的**逐月余额历史**：{账户编号: [{report_date, balance, balance_change_date}, ...]}。

    v2.7.5 新增。附件1 中每个账户都带有一串「余额 / 余额变化日期 / 信息报告日期」的月度
    快照，这是金融机构逐月上报给征信中心的**实际余额**。它比"放款金额 → 当前余额"的线性
    插值更准，直接作为时点余额的 ground truth：

      * 时点 t 的余额 = 报告日 ≤ t 的最近一条快照余额（阶梯函数，征信上报口径）
      * 早于该账户首条快照的时点 → 回落原有启发式逻辑

    R5108-0 实测：放款 325 万、当前余额 150 万（余额变化日 2026-04-30），旧逻辑按"活动期内
    维持放款金额"算成 325 万，与《负债信息》Excel 的借款余额 150 万、以及征信「借贷交易
    余额 1121 万」都对不上；改用月度快照后两者一致。
    """
    lines = text.split("\n")
    n = len(lines)
    hdr_idx = [i for i, l in enumerate(lines) if SNAPSHOT_HDR_RE.match(l)]
    if not hdr_idx:
        return {}
    out = {}
    for k, start in enumerate(hdr_idx):
        m = SNAPSHOT_HDR_RE.match(lines[start])
        account = m.group(3)
        biz_type = m.group(5).strip()
        bt_compact = biz_type.replace(" ", "").replace("\u3000", "")
        if bt_compact in EXCLUDED_BIZ_FULL:
            continue
        end = hdr_idx[k + 1] if k + 1 < len(hdr_idx) else n
        # 附件1 章节边界：附件2 / 公共记录 / 查询记录 之后不再解析
        for j in range(start + 1, end):
            s = lines[j].strip()
            if (s.startswith("附件2") or s.startswith("附件3")
                    or s.startswith("公共记录明细") or s.startswith("查询记录明细")
                    or s.startswith("企业资产负债表")):
                end = j
                break
        hist = []
        j = start + 1
        while j < end:
            mv = SNAP_VAL_RE.match(lines[j])
            if not mv:
                j += 1
                continue
            balance = parse_amount(mv.group(1))
            bcd = mv.group(2)
            # 其后最近的"纯日期行" = 信息报告日期（可能跨页，中间夹页眉/空行）
            rd = None
            kk = j + 1
            while kk < min(j + 6, end):
                md = SNAP_DATE_ONLY_RE.match(lines[kk].strip())
                if md:
                    rd = md.group(1)
                    break
                kk += 1
            if rd:
                hist.append({"report_date": rd, "balance": balance,
                             "balance_change_date": bcd})
                j = kk + 1
                continue
            j += 1
        if hist:
            hist.sort(key=lambda x: x["report_date"])
            out[account] = hist
    return out


def compute_personal_balance(a: dict, point: date) -> float:
    """个人征信账户余额模型（v2.10）。

    个人征信只有一个余额快照（「截至YYYY年MM月DD日」），没有附件1 逐月历史。因此：
      * 未结清：开立日放款金额 → 余额报告日上报余额，两点线性；报告日之后保持该余额
        （用户口径：到期日已过但仍有余额，截止报告日仍按这个余额）
      * 已结清：开立日放款金额 → 关闭日归零，两点线性
    """
    open_d = parse_date(a.get("open_date"))
    amount = float(a.get("amount") or 0.0)
    if not open_d or point < open_d:
        return 0.0
    if a.get("is_closed"):
        close_d = parse_date(a.get("close_date")) or parse_date(a.get("due_date"))
        if not close_d:
            return 0.0
        if point >= close_d:
            return 0.0
        days = (close_d - open_d).days
        if days <= 0:
            return 0.0
        r = max(0.0, min(1.0, (point - open_d).days / days))
        return max(0.0, amount * (1.0 - r))
    bal = a.get("balance")
    if a.get("revolving"):
        # 循环额度类账户：上报余额即当前占用，自开立起按该余额保持（不按放款额线性摊还）
        return max(0.0, 0.0 if bal is None else float(bal))
    bal = amount if bal is None else float(bal)
    bd = parse_date(a.get("balance_date"))
    if bd is None or bd <= open_d:
        return max(0.0, bal if (bd and point >= bd) else amount)
    if point <= bd:
        days = (bd - open_d).days
        if days <= 0:
            return max(0.0, amount)
        r = max(0.0, min(1.0, (point - open_d).days / days))
        return max(0.0, amount + (bal - amount) * r)
    return max(0.0, bal)


def compute_balance_at(account: dict, snap: dict | None, point: date,
                        hist: list | None = None) -> float:
    # v2.10：个人征信账户走两点线性模型
    if account.get("personal_model"):
        return compute_personal_balance(account, point)
    # v2.7.4 改造：信用证 / 银行承兑汇票账户走专用计算（按风险敞口）
    if account.get("is_lc") or account.get("biz_type") in (LC_BIZ, ACCEPTANCE_BIZ):
        return compute_lc_balance(account, point)
    open_d = parse_date(account["open_date"]) if account.get("open_date") else None
    due_d = parse_date(account["due_date"]) if account.get("due_date") else None
    amt = float(account["amount"])

    if not open_d or point < open_d:
        return 0.0

    # ---- v2.7.5 关键修正：附件1「逐月余额历史」= 征信上报的实际余额，作为 ground truth ----
    # 取"报告日 ≤ 时点"的最近一条快照余额（阶梯函数）。早于首条快照的时点回落启发式逻辑。
    if hist:
        best = None
        for h in hist:
            rd = parse_date(h["report_date"])
            if rd and rd <= point and (best is None or rd > best[0]):
                best = (rd, float(h["balance"]))
        if best is not None:
            return max(0.0, best[1])

    # ---- v2.7 关键修复 ----
    # 关键认识：account["is_closed"] 是 PDF 报告日(≈现在)的账户状态，≠ 分析时点的状态。
    # 一笔账户在 point 时点的真实状态，只看「最后一次实际还款日」是否已到来：
    #   * 实际结算日 = snap.last_repay_date（缺失则回退到 due_d）
    #   * point >= 实际结算日 → 真的已结清，余额=0
    #   * point <  实际结算日 → 还在活动期，按未结清逻辑处理
    # 不论账户出现在 PDF 哪个 section（未结清 / 已结清），结论都一致。
    #
    # v2.7.1 加固：last_repay_amt = 0 视为"无还本续贷占位"，不是真结清
    #   * S8664-0 案例：open=2025-09-30, last_repay_date=2025-09-30, last_repay_amt=0,
    #     snap.balance=1000, is_closed=False → "还款日=发放日 + 还款额=0 + 余额仍为 amt"
    #     = 典型的"无还本续贷"占位，账户当前未结清，不能用 last_repay_date 当结算日
    #
    # v2.7.3 关键修正：settlement_date 必须满足"最后一笔 ≈ 放款金额"才是真结算。
    #   * v2.7.1 用 last_repay_amt > 0.01 判断太宽松——会把 5.97 万元的利息还款当成
    #     "已结清"，导致 18 笔账户（S0115-0、S9329-0、L5240-0 等）在最近一次还款日
    #     之后被错误归零 8000+ 万。
    #   * 真结算的特征：最后一笔本金还款 ≈ 放款金额（相对误差 < 5%），即一次性还本
    #     /到期还本；或提前结清（lra/amt > 0.5 且 lrd < due_d）。
    #   * 用户的明确要求："如果负债到期日已经过了但仍然有余额，不要默认已结清，
    #     默认截止到报告日这个余额仍然有这么多" → 用 snap.balance 作为 ground truth，
    #     只在最后一笔 ≈ 放款金额时才视为已结清。
    settlement_date = None
    if snap:
        lrd_raw = snap.get("last_repay_date")
        lra_raw = snap.get("last_repay_amt")
        if lrd_raw and lra_raw is not None and lra_raw > 0.01 and amt > 0:
            lrd_parsed = parse_date(lrd_raw)
            # 情况 A: 一次性还本 / 到期还本（最后一笔 ≈ 放款金额，相对误差 < 5%）
            if abs(lra_raw - amt) / amt < 0.05:
                settlement_date = lrd_parsed
            # 情况 B: 提前结清（lrd < due_d 且最后一笔至少还了 50% 本金）
            elif due_d and lrd_parsed < due_d and lra_raw / amt > 0.5:
                settlement_date = lrd_parsed
            # 情况 C: 仅利息还款（lra 极小）或分期还本中（lra 中等且 lrd 接近 due_d）
            #   → 不算结算，账户仍在活动期，余额用 snap.balance 锚定

    if settlement_date is None and account["is_closed"] and due_d:
        # is_closed 且无有效的 last_repay_date（极少情况）→ 退回到到期日视为结算日
        settlement_date = due_d

    if settlement_date is not None and point >= settlement_date:
        return 0.0

    # is_closed 但 snap 既无 last_repay_date 也无 due_d → 没法判断，保守按 0
    if settlement_date is None and account["is_closed"]:
        return 0.0

    # ---- 以下：账户在 point 时点仍处于活动期 ----

    # 个人版循环授信账户：自开立日起按当前余额保持（保守口径）
    if account.get("revolving"):
        if snap and snap.get("balance") is not None:
            return snap["balance"]
        return 0.0

    # ---- 还本方式启发 ----
    # 区分「一次性还本 / 到期还本」与「分期还本」，二者余额曲线完全不同：
    #   * 一次性还本：最后一笔实还 ≈ 放款金额（最后一笔把整笔本金一次性结清）
    #     → 余额应保持放款金额直到结算日
    #   * 提前结清：last_repay_date < due_d（最后一次还款日早于到期日）
    #     → 在结算日之前也是一直保持放款金额
    #   * 分期还本：最后一笔实还 < 放款金额，且 last_repay_date ≈ due_d
    #     → 余额从放款金额线性/阶梯下降到结算日
    last_repay_amt = snap.get("last_repay_amt") if snap else None

    # 一次性/到期还本判定（v2.7.3 收紧）：用相对误差 + 提前结清的金额下限
    #   * |last_repay_amt - amt| / amt < 5%（最后一笔本金+可能利息 ≈ 放款金额）
    #   * 或 提前结清：last_repay_date < due_d 且 last_repay_amt / amt > 0.5
    #     （v2.7.1 用 settlement_date < due_d 判断过宽，会把 5.62% 的分期还本
    #     当成"提前结清"；v2.7.3 加 50% 本金门槛，要求最后一笔至少还了一半本金）
    is_lump_sum = False
    if last_repay_amt is not None and amt > 0 and abs(last_repay_amt - amt) / amt < 0.05:
        is_lump_sum = True
    elif (
        last_repay_amt is not None
        and amt > 0
        and settlement_date is not None
        and due_d
        and settlement_date < due_d
        and last_repay_amt / amt > 0.5
    ):
        is_lump_sum = True

    # 一次性还本 / 提前结清 → 在结算日之前保持放款金额（无论账户出现在 PDF 哪个 section）
    # 必须在优先级 A 之前：否则会被「snap.balance=0 + bcd=未来」误判为线性归零。
    if settlement_date is not None and is_lump_sum:
        return amt

    # ---- v2.7.4 关键修复：活动期内按 amt 保持（与 PBOC「负债历史·全部负债」口径对齐）----
    # 原 v2.7.3 在 settlement_date 为 None 的情况下，会走到「优先级 A」按 amt → snap.balance
    # 线性推算（或按 snap.balance=0 直接归零），导致 20 笔「无还本续贷占位」/「分期还本中」账户
    # 在 2025/03 时点共漏算约 7,529 万元。
    # PBOC 算法：账户在 [open_d, due_d] 区间内，余额一律 = 放款金额 (amt)；
    #           只有到期/结清后归零。所以这里只要 point 还在期内、且没识别出真结清日，就按 amt。
    if open_d and due_d and open_d <= point < due_d and settlement_date is None:
        return amt

    # 优先级 A: 有快照余额 + 余额变化日 → 以快照为锚点（最准的口径）
    if (
        snap
        and snap.get("balance") is not None
        and snap.get("balance_change_date")
    ):
        bcd = parse_date(snap["balance_change_date"])
        sb = float(snap["balance"])
        if bcd:
            if point >= bcd:
                # 报告日/最近余额变化日已过 → 保持当前快照余额
                return max(0.0, sb)
            # point 还在 open_d → bcd 之间 → 按 amt → sb 线性
            days = (bcd - open_d).days
            if days <= 0:
                return amt if point <= open_d else max(0.0, sb)
            ratio = max(0.0, min(1.0, (point - open_d).days / days))
            return max(0.0, amt + (sb - amt) * ratio)

    # 优先级 B: 有快照余额但无 balance_change_date，且 ≈ amt → 按放款金额保持
    if snap and snap.get("balance") is not None and abs(snap["balance"] - amt) < 0.01:
        end_d = settlement_date if settlement_date is not None else due_d
        if end_d is None:
            return amt
        return amt if point < end_d else 0.0

    # 优先级 C: 无 snap 或 snap 不准 → 用 open_d → 实际结算日/到期日 线性
    end_d = settlement_date if settlement_date is not None else due_d
    if end_d is None or point >= end_d:
        return 0.0
    days = (end_d - open_d).days
    if days <= 0:
        return 0.0
    ratio = max(0.0, min(1.0, (point - open_d).days / days))
    return amt * (1 - ratio)


def last_day_of_month(year: int, month: int) -> date:
    if month == 12:
        return date(year, 12, 31)
    return date.fromordinal(date(year, month + 1, 1).toordinal() - 1)


def compute_monthly_balances(accounts: list[dict], snaps: dict, start: date, end: date):
    months = []
    y, m = start.year, start.month
    while True:
        me = last_day_of_month(y, m)
        if me > end:
            break
        months.append(me)
        m = 1 if m == 12 else m + 1
        if m == 1:
            y += 1
    out = []
    for me in months:
        total = 0.0
        for acc in accounts:
            bal = compute_balance_at(acc, snaps.get(acc["account"]), me)
            total += bal
        out.append({"month_end": me.isoformat(), "balance": total})
    return out, months


# ============================================================================
# 4. 银行承兑敞口（保证金比例扣减）
# ============================================================================

def find_deposit_ratio_for_acceptance(text: str) -> dict[str, float]:
    """从附件1 / 信贷记录中查找每张银承的保证金比例；找不到默认 0（=全额敞口）。"""
    # TODO: 实际 PDF 中保证金比例字段格式未明，需要时再扩展。
    return {}


# ============================================================================
# 5. 单个主体的全流程
# ============================================================================

def analyze_one_pdf(pdf_path: Path):
    text = extract_text(pdf_path)
    # 自动 detect：个人版 vs 企业版（授信机构版）
    if is_personal_report(text):
        # 表格版个人征信的「标题组/值组」只在非 sort 文本里保持一行一格；
        # sort=True 会把整行表格压成一行，标题与值无法对齐（实证：0 账户）。
        accounts, snaps, report_date = extract_personal_loans_auto(extract_text_plain(pdf_path))
        kept, dropped = filter_personal_loans_explained(accounts)
        live = [a for a in accounts if not a.get("is_closed")]
        print(f"[个人征信] 解析账户 {len(accounts)} 条（未结清 {len(live)} 条）；"
              f"保留 {len(kept)} 条，按既有规则剔除 {len(dropped)} 条")
        for d in dropped:
            print(f"[个人剔除] {d.get('inst_raw') or d.get('inst')} / {d.get('biz_type')} / "
                  f"发放 {d.get('amount') or 0:,.2f} 万 / 上报余额 {(d.get('balance') if d.get('balance') is not None else 0):,.2f} 万"
                  f" → {d.get('_drop_reason')}")
        return kept, snaps, report_date, [], {}  # 个人版不涉及信用证/银承，也无附件1

    accounts = extract_credit_accounts(text)
    snaps = extract_snapshot_latest(text)
    history = extract_snapshot_history(text)   # v2.7.5：附件1 逐月余额历史
    report_date = extract_report_date(text)

    # 业务过滤（规则 2 —— 加固版，避免漏记融资租赁类负债）
    # 关键修复：
    #   a) EXCLUDED 改为「精确匹配」+「去空白后精确匹配」，避免子串误伤
    #      （如 "贷款担保项下融资租赁" 中 "贷款担保" 子串触发误剔）
    #   b) EXCLUDED 前缀匹配：以 "贷款担保"/"对外担保"/"对内担保" 开头 → 剔除
    #      （如 "贷款担保业务" 这类无 LOAN 关键词的复合表述）
    #   c) 业务名包含任一 LOAN 关键词 → 优先纳入（覆盖融资租赁变体）
    #   d) 兼容旧路径：精确匹配 LOAN_BIZ 或含 "贷款" 字样 → 纳入
    filtered = []
    for a in accounts:
        bt = a["biz_type"]
        bt_compact = bt.replace(" ", "").replace("\u3000", "")  # 去半角/全角空格
        # 银行承兑 → 暂时跳过（保证金比例解析待扩展）
        if bt_compact == ACCEPTANCE_BIZ:
            continue
        # 优先级 1: 业务名含 LOAN 关键词（如"融资租赁"变体、"售后回租"等）→ 优先纳入
        if any(k in bt_compact for k in LOAN_KEYWORDS_SUBSTR):
            filtered.append(a)
            continue
        # 优先级 2: 业务名精确等于 EXCLUDED_FULL → 剔除
        if bt_compact in EXCLUDED_BIZ_FULL:
            continue
        # 优先级 3: 业务名以 EXCLUDED 前缀开头（如"贷款担保业务"） → 剔除
        if any(bt_compact.startswith(p) for p in EXCLUDED_BIZ_PREFIX):
            continue
        # 优先级 4: 兼容：精确匹配 LOAN_BIZ 或含 "贷款" 字样 → 纳入
        if bt in LOAN_BIZ or "贷款" in bt:
            filtered.append(a)
            continue
    # v2.7.4 新增：提取信用证 / 银行承兑汇票账户（独立 section，单独返回）
    # v2.7.6：银承一并纳入（敞口 = 名义 × (1 - 保证金比例)，PDF 直接给了风险敞口字段）
    lc_accounts = apply_deposit_ratio_to_closed(extract_lc_accounts(text))
    return filtered, snaps, report_date, lc_accounts, history


# ============================================================================
# 6. 主体合计 + 机构汇总 + 可视化
# ============================================================================

def aggregate_by_subject_and_inst(per_pdf: dict, start: date, end: date):
    """per_pdf: {subject_name: (accounts, snapshots, report_date)}。
    返回：
       - subject_monthly: {(subject_name, month_end_iso): balance}
       - inst_monthly: {(subject_name, inst_code, month_end_iso): balance}
       - report_dates: {subject_name: report_date_str}
    """
    subject_monthly = {}
    inst_monthly = {}
    report_dates = {}
    months = []
    y, m = start.year, start.month
    while True:
        me = last_day_of_month(y, m)
        if me > end:
            break
        months.append(me)
        m = 1 if m == 12 else m + 1
        if m == 1:
            y += 1
    for subject, val in per_pdf.items():
        accs, snaps, rdate = accs_snapshots_report_date(val)
        report_dates[subject] = rdate
    for me in months:
        for subject, val in per_pdf.items():
            accs, snaps, _ = accs_snapshots_report_date(val)
            hist_all = history_of(val)
            total_subj = 0.0
            for acc in accs:
                bal = compute_balance_at(acc, snaps.get(acc["account"]), me,
                                         hist_all.get(acc["account"]))
                total_subj += bal
                inst_key = (subject, acc["inst"])
                inst_monthly[(inst_key, me.isoformat())] = (
                    inst_monthly.get((inst_key, me.isoformat()), 0.0) + bal
                )
            subject_monthly[(subject, me.isoformat())] = total_subj
    return subject_monthly, inst_monthly, months, report_dates


def accs_snapshots_report_date(val):
    """兼容多种 per_pdf value 形态：(accs, snaps) / (accs, snaps, rdate) / (accs, snaps, rdate, hist)。"""
    if len(val) >= 3:
        return val[0], val[1], val[2]
    return val[0], val[1], None


def history_of(val):
    """取 per_pdf value 里的附件1 逐月余额历史（没有则空 dict）。"""
    if len(val) >= 4 and isinstance(val[3], dict):
        return val[3]
    return {}


# ============================================================================
# 6b. 科目余额表（非标负债）注入（v2.8）
# ============================================================================
# 背景：融资租赁、保理、信托、股东借款等非标负债经常不在人行征信里体现，
# 但一定在科目余额表（其他应付款 / 长期应付款 的明细科目）里有账。
# 本模块把用户在勾稽环节确认过的科目余额表负债，按「期内线性」的口径
# 折算成逐月余额，并叠加到对应主体的负债序列上。
#
# 口径（按用户 v2.8 需求）：
#   · 当期期初、期末都有余额 → 在该年度内从期初线性变化到期末；
#   · 期初为 0（当期新增）→ 放款日（默认当年 1 月 1 日）一次性计入放款金额，
#     放款金额默认 = 期末余额 + 当期累计借方发生额，再线性回落到期末余额；
#   · 各期之间首尾相接，最后一期期末之后保持水平不变；
#   · mode=delta 时只计入「科目余额表余额 − 征信同期余额」的差额，
#     用于同一笔负债两边都有、但科目余额表金额更大的场景，避免重复统计。

TB_UNIT_WAN = 10000.0


def _month_ends_of(start: date, end: date) -> list[date]:
    months = []
    y, m = start.year, start.month
    while True:
        me = last_day_of_month(y, m)
        if me > end:
            break
        months.append(me)
        m = 1 if m == 12 else m + 1
        if m == 1:
            y += 1
    return months


def _flex_date(s):
    """接受 YYYY-MM-DD 或 YYYY-MM（后者取该月最后一日）。"""
    if not s:
        return None
    s = str(s).strip()
    m = re.match(r"^(\d{4})-(\d{2})$", s)
    if m:
        return last_day_of_month(int(m.group(1)), int(m.group(2)))
    return parse_date(s)


def _cd_anchor_points(item: dict, warn: list[str]) -> list[tuple[date, float]]:
    """中登网登记补充负债的锚点：放款日 + 放款金额 → 当前余额（用户填写）。

    登记到期日只作登记有效期，不参与负债到期判断，因此不产生第三个锚点。
    """
    dd = item.get("drawdown_date")
    cd = item.get("current_date")
    cb = item.get("current_balance")
    da = item.get("drawdown_amount")
    d_date = _flex_date(dd)
    c_date = _flex_date(cd)
    if d_date is None:
        warn.append(f"中登负债「{item.get('name')}」缺少放款日，已跳过（放款日应取初始登记日期）")
        return []
    if c_date is None:
        c_date = d_date
    if cb is None:
        warn.append(f"中登负债「{item.get('name')}」缺少当前余额，已跳过（须由用户填写，登记金额不可作余额）")
        return []
    amt = float(cb) if da in (None, "") else float(da)
    return [(d_date, amt), (c_date, float(cb))]


def _tb_anchor_points(item: dict, warn: list[str]) -> list[tuple[date, float]]:
    """把一条科目余额表科目折成锚点 [(日期, 余额元)]。

    item['periods'] 每项：{"period": "2025-12", "begin": .., "end": .., "debit": ..,
                          "drawdown_date": "2025-03-15"?, "drawdown_amount": ..?}
    中登来源（source=cd）没有 periods，改走 _cd_anchor_points。
    """
    if not item.get("periods") and item.get("current_balance") is not None:
        return _cd_anchor_points(item, warn)
    anchors: list[tuple[date, float]] = []
    prev_end_val = None
    for p in sorted(item.get("periods") or [], key=lambda x: str(x.get("period"))):
        period = str(p.get("period") or "")
        if not re.match(r"^\d{4}-\d{2}$", period):
            warn.append(f"科目「{item.get('name')}」期间格式异常：{period!r}（应为 YYYY-MM），已跳过")
            continue
        y = int(period[:4])
        pend = last_day_of_month(int(period[:4]), int(period[5:7]))
        begin = float(p.get("begin") or 0.0)
        end = float(p.get("end") or 0.0)
        debit = float(p.get("debit") or 0.0)
        if end == 0 and begin == 0:
            continue
        if begin == 0 and end != 0:
            # 当期新增：放款日 / 放款金额
            dd = p.get("drawdown_date")
            if dd:
                try:
                    d_date = parse_date(dd)
                except Exception:
                    warn.append(f"科目「{item.get('name')}」放款日 {dd!r} 无法解析，已按当年 1 月 1 日处理")
                    d_date = date(y, 1, 1)
            else:
                d_date = date(y, 1, 1)
            d_amt = p.get("drawdown_amount")
            d_amt = float(d_amt) if d_amt not in (None, "") else (end + debit)
            if d_amt < end:
                warn.append(f"科目「{item.get('name')}」{period} 放款金额 {d_amt:,.2f} 小于期末 {end:,.2f}，"
                            f"按「期末+累计借方」应为 {end + debit:,.2f}，请复核")
            anchors.append((d_date, d_amt))
            anchors.append((pend, end))
        else:
            if prev_end_val is not None and abs(begin - prev_end_val) > 1.0:
                warn.append(f"科目「{item.get('name')}」{period} 期初 {begin:,.2f} 与上一期期末 "
                            f"{prev_end_val:,.2f} 不一致（差 {begin - prev_end_val:+,.2f}），按期初为准")
            anchors.append((date(y, 1, 1), begin))
            anchors.append((pend, end))
        prev_end_val = end
    return anchors


def _value_at_anchors(anchors: list[tuple[date, float]], point: date) -> float:
    """在锚点之间线性插值；首锚之前为 0，末锚之后保持末值。"""
    if not anchors:
        return 0.0
    if point <= anchors[0][0]:
        return anchors[0][1] if point == anchors[0][0] else 0.0
    if point >= anchors[-1][0]:
        return anchors[-1][1]
    for i in range(len(anchors) - 1):
        d0, v0 = anchors[i]
        d1, v1 = anchors[i + 1]
        if d0 <= point <= d1:
            if d1 == d0:
                return v1
            r = (point - d0).days / (d1 - d0).days
            return v0 + (v1 - v0) * r
    return anchors[-1][1]


def _cr_counterpart_series(item: dict, subject: str, months: list[date], per_pdf: dict) -> dict:
    """按 cr_match 指定的机构代码/业务种类，算出该主体征信侧的逐月余额（万元）。"""
    m = item.get("cr_match") or {}
    inst = m.get("inst")
    biz = m.get("biz_type")
    out = {}
    val = per_pdf.get(subject)
    if not val:
        return out
    accs, snaps, _rd = accs_snapshots_report_date(val)
    hist_all = history_of(val)
    pick = [a for a in accs if (inst is None or a.get("inst") == inst)
            and (biz is None or a.get("biz_type") == biz)]
    for me in months:
        tot = 0.0
        for a in pick:
            tot += compute_balance_at(a, snaps.get(a.get("account")), me,
                                      hist_all.get(a.get("account")))
        out[me.isoformat()] = tot
    return out


def build_tb_series(cfg: dict, months: list[date], per_pdf: dict | None = None) -> dict:
    """把 --tb-config 折算成逐月序列（万元）。返回 list[dict]，每项含 label/subject/series。"""
    warn: list[str] = []
    out = []
    for item in (cfg.get("items") or []):
        subject = item.get("subject")
        mode = (item.get("mode") or "full").lower()
        label = item.get("label") or f"科目余额表-{item.get('name') or item.get('code') or '未标'}"
        anchors = _tb_anchor_points(item, warn)
        series = {}
        cr_series = _cr_counterpart_series(item, subject, months, per_pdf) if (per_pdf and mode == "delta") else {}
        for me in months:
            v = _value_at_anchors(anchors, me) / TB_UNIT_WAN
            if mode == "delta":
                v = max(0.0, v - cr_series.get(me.isoformat(), 0.0))
            series[me.isoformat()] = round(v, 6)
        out.append({
            "subject": subject, "label": label, "mode": mode,
            "source": item.get("source") or "tb",
            "reg_no": item.get("reg_no"),
            "name": item.get("name"), "sheet": item.get("sheet"),
            "periods": item.get("periods") or [],
            "anchors": [(d.isoformat(), v) for d, v in anchors],
            "series": series,
            "warn": [],
        })
        if warn:
            out[-1]["warn"] = list(warn)
            warn.clear()
    return out


def apply_tb_to_monthly(subject_monthly: dict, inst_monthly: dict, tb_series: list[dict]) -> list[dict]:
    """把科目余额表序列叠加到主体合计与机构序列（同机构同色涂成独立色块）。"""
    applied = []
    for it in tb_series:
        subj = it["subject"]
        if it["mode"] == "exclude":
            continue
        if not subj:
            it["warn"].append("未指定所属主体，已跳过（不会画进任何主体）")
            continue
        vals = it["series"]
        if sum(vals.values()) == 0:
            continue
        for iso, v in vals.items():
            subject_monthly[(subj, iso)] = subject_monthly.get((subj, iso), 0.0) + v
            inst_monthly[((subj, it["label"]), iso)] = inst_monthly.get(((subj, it["label"]), iso), 0.0) + v
        applied.append(it)
    return applied


def write_tb_detail_csv(path: str, tb_series: list[dict], months: list[date]):
    import csv
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["主体", "科目", "来源", "来源科目", "计入方式"] + [m.strftime("%Y/%m") for m in months])
        for it in tb_series:
            src = "中登" if it.get("source") == "cd" else "科目余额表"
            w.writerow([it["subject"] or "（未指定）", it["label"], src, it["name"] or "", it["mode"]]
                       + [f"{it['series'].get(m.isoformat(), 0.0):.2f}" for m in months])
    print(f"✅ 输出科目余额表逐月明细：{path}")


def write_detail_xlsx(path: str, subject_monthly: dict, tb_series: list, months: list,
                      subjects: list, report_dates: dict, cd_query_date: str | None = None):
    """按用户模板（负债余额明细表.xlsx）输出明细表：
    每主体 1~3 行 = 征信报告（必显）/ 科目余额表 / 中登网（该来源全期无数据则整行不显示）；
    主体列纵向合并，末行「合计」（A:B 合并）。
    数值口径：征信行 = 主体合计 − 科目余额表行 − 中登网行（下限 0）；全 0 行渲染为「—」。
    """
    from openpyxl import Workbook
    from openpyxl.styles import Font, Border, Side, Alignment, PatternFill
    from openpyxl.utils import get_column_letter

    # 汇总各来源序列
    tb_sum, cd_sum, tb_periods = {}, {}, {}
    for it in (tb_series or []):
        if it.get("mode") == "exclude" or not it.get("subject"):
            continue
        subj = it["subject"]
        tgt = cd_sum if it.get("source") == "cd" else tb_sum
        d = tgt.setdefault(subj, {})
        for k, v in (it.get("series") or {}).items():
            d[k] = d.get(k, 0.0) + float(v or 0.0)
        if it.get("source") != "cd":
            for pn in sorted({p.get("period") for p in (it.get("periods") or []) if p.get("period")}):
                lst = tb_periods.setdefault(subj, [])
                if pn not in lst:
                    lst.append(pn)

    wb = Workbook()
    ws = wb.active
    ws.title = "Sheet1"

    thin = Side(style="thin")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    head_fill = PatternFill("solid", fgColor="D9E2F3")
    base_font = Font(name="等线", size=11)
    head_font = Font(name="等线", size=11, bold=True)
    center = Alignment(horizontal="center", vertical="center")
    center_wrap = Alignment(horizontal="center", vertical="center", wrap_text=True)

    n_months = len(months)
    n_cols = n_months + 2
    last_col = get_column_letter(n_cols)

    # 表头
    ws.cell(1, 1, "主体"); ws.cell(1, 2, "来源")
    for j, m in enumerate(months):
        ws.cell(1, 3 + j, m.strftime("%Y/%m"))
    for j in range(1, n_cols + 1):
        c = ws.cell(1, j)
        c.font = head_font; c.fill = head_fill; c.alignment = center; c.border = border

    def _put_row(r, a_val, b_val, values, bold=False):
        ws.cell(r, 1, a_val); ws.cell(r, 2, b_val)
        for j, v in enumerate(values):
            cell = ws.cell(r, 3 + j, v)
            cell.number_format = "#,##0.00" if isinstance(v, (int, float)) else "General"
        for j in range(1, n_cols + 1):
            c = ws.cell(r, j)
            c.font = Font(name="等线", size=11, bold=bold)
            c.alignment = center_wrap if j <= 2 else center
            c.border = border

    def _render(values):
        """全 0 行整行显示为「—」；否则逐格数值。"""
        if all(abs(v) < 0.005 for v in values):
            return ["—" for _ in values]
        return list(values)

    r = 2
    block_ranges = []  # (块首行, 行数)
    for subj in subjects:
        vals_cr, vals_tb, vals_cd = [], [], []
        for m in months:
            k = m.isoformat()
            tot = subject_monthly.get((subj, k), 0.0)
            tbv = tb_sum.get(subj, {}).get(k, 0.0)
            cdv = cd_sum.get(subj, {}).get(k, 0.0)
            vals_cr.append(max(0.0, round(tot - tbv - cdv, 2)))
            vals_tb.append(round(tbv, 2))
            vals_cd.append(round(cdv, 2))

        rdate = report_dates.get(subj) or "未识别"
        tb_tag = " · ".join(tb_periods.get(subj, [])) or "未上传"
        cd_tag = cd_query_date or "未上传"
        # v2.11.1：某来源在该主体全期都没有数（全 0）→ 整行不显示
        srcs = [("征信报告", f"报告日：{rdate}", vals_cr)]
        if any(abs(v) > 0.005 for v in vals_tb):
            srcs.append(("科目余额表", f"时点：{tb_tag}", vals_tb))
        if any(abs(v) > 0.005 for v in vals_cd):
            srcs.append(("中登网", f"查询日：{cd_tag}", vals_cd))

        start = r
        for k, (sname, stag, vals) in enumerate(srcs):
            _put_row(r, subj if k == 0 else None, f"{sname}\n{stag}", _render(vals))
            r += 1
        block_ranges.append((start, len(srcs)))

    # 主体列：同一主体的多来源行纵向合并为一格
    for start, span in block_ranges:
        if span > 1:
            ws.merge_cells(start_row=start, start_column=1, end_row=start + span - 1, end_column=1)
        ws.cell(start, 1).alignment = center_wrap
        ws.cell(start, 1).font = Font(name="等线", size=11, bold=True)

    # 合计行（A:B 合并）
    totals = [round(sum(subject_monthly.get((s, m.isoformat()), 0.0) for s in subjects), 2) for m in months]
    _put_row(r, "合计", None, totals, bold=True)
    ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=2)
    ws.cell(r, 1).alignment = center
    ws.cell(r, 1).font = Font(name="等线", size=11, bold=True)

    # 脚注（口径说明）：紧贴合计行下方，跨列合并
    note = ("金额单位：万元；时点取各月最后一日。征信行 = 主体合计 − 科目余额表行 − 中登网行（下限 0），"
            "各来源行相加即为该主体当月负债合计；无数据的来源行不显示，「—」表示该来源在当月无余额。"
            "取数优先级：征信报告 > 用户填写 > 科目余额表；中登网登记只作线索补充，征信/科目余额表已覆盖的不重复计入。")
    nr = r + 1
    ws.merge_cells(start_row=nr, start_column=1, end_row=nr, end_column=n_cols)
    nc = ws.cell(nr, 1, note)
    nc.font = Font(name="等线", size=9)
    nc.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
    ws.row_dimensions[nr].height = 42

    # 列宽/行高/边框补足
    ws.column_dimensions["A"].width = 26
    ws.column_dimensions["B"].width = 25
    for j in range(3, n_cols + 1):
        ws.column_dimensions[get_column_letter(j)].width = 9.0
    for rr in range(2, r + 1):
        ws.row_dimensions[rr].height = 38
    ws.row_dimensions[1].height = 23.25
    # 主体列纵向合并后，合并区内其余单元格的边框需补足（合并只保留左上角样式）
    for rrr in range(2, r + 1):
        for cc in range(1, n_cols + 1):
            ws.cell(rrr, cc).border = border

    ws.freeze_panes = "C2"
    ws.sheet_view.showGridLines = True
    # 打印版面：横向、按宽度压一页、每页重复表头
    ws.page_setup.orientation = "landscape"
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.print_title_rows = "1:1"
    wb.save(path)
    print(f"✅ 输出明细表 XLSX（模板结构）：{path}")


# 省份/直辖市前缀（用于把机构全称压成简称）
_PROV_PREFIXES = [
    "北京", "天津", "上海", "重庆", "河北", "山西", "辽宁", "吉林", "黑龙江",
    "江苏", "浙江", "安徽", "福建", "江西", "山东", "河南", "湖北", "湖南",
    "广东", "广西", "海南", "四川", "贵州", "云南", "陕西", "甘肃", "青海",
    "内蒙古", "新疆", "西藏", "宁夏",
]


def short_inst_label(name: str) -> str:
    """把授信机构全称压成图例用的短名（仅用于显示，不影响任何计算）。

    规则：去公司后缀 → 业务后缀缩写（消费金融→消金、金融租赁→金租、农村商业银行→农商银行）
    → 去省份前缀 → 支行/分行后缀精简。同名冲突时由调用方回退到全称。
    """
    s = (name or "").strip()
    if not s:
        return s
    if not re.search(r"[\u4e00-\u9fff]", s):
        return s  # 机构代码（B1302 之类），原样保留
    s = s.replace("股份有限公司", "").replace("有限责任公司", "").replace("有限公司", "")
    s = s.replace("农村商业银行", "农商银行")
    s = s.replace("消费金融", "消金").replace("金融租赁", "金租")
    for p in _PROV_PREFIXES:
        if s.startswith(p) and len(s) > len(p) + 2:
            s = s[len(p):]
            break
    s = s.replace("小微综合支行", "小微")
    s = re.sub(r"分行$", "", s)
    return s


def build_inst_legend_labels(all_insts: list) -> dict:
    """生成 {原名: 简称} 映射；若简称发生冲突，则冲突项回退为全称，保证可区分。"""
    short = {i: short_inst_label(i) for i in all_insts}
    counts = defaultdict(int)
    for v in short.values():
        counts[v] += 1
    out = {}
    for k, v in short.items():
        out[k] = v if counts[v] == 1 else k
    return out


def render_combined(subject_monthly, inst_monthly, months, subjects, output_png,
                    report_dates=None, subtitle=None, footnote=None,
                    tb_items=None, cd_query_date=None):
    """明细表 + 两张堆积柱形图。

    v2.11.1：明细表「主体」列按主体合并单元格——同一主体的多来源行共用一个跨行单元格，
    名称垂直居中；科目余额表 / 中登网在该主体全期都没有数时整行不显示（行数随主体变化）。
    表格改为手工绘制（matplotlib 自带 Table 的 visible_edges 会画对角线伪影，且行高与行数脱钩）。
    """
    import textwrap
    from matplotlib.patches import Rectangle

    n_months = len(months)
    labels = [m.strftime("%Y/%m") for m in months]
    report_dates = report_dates or {}

    # 收集所有机构编号（保证配色一致）—— inst_monthly 的 key 是 ((subject, inst), date)，inst 在索引 1
    all_insts = sorted({key[0][1] for key in inst_monthly.keys()})
    color_map = {inst: plt.cm.tab20(i % 20) for i, inst in enumerate(all_insts)}
    inst_label = build_inst_legend_labels(all_insts)

    # ===== 明细表：主体 × 来源（征信必显；科目余额表 / 中登网无数据则整行不显示）× 时点 =====
    tb_sum, cd_sum, tb_periods = {}, {}, {}
    for it in (tb_items or []):
        if it.get("mode") == "exclude" or not it.get("subject"):
            continue
        subj = it["subject"]
        tgt = cd_sum if it.get("source") == "cd" else tb_sum
        d = tgt.setdefault(subj, {})
        for k, v in (it.get("series") or {}).items():
            d[k] = d.get(k, 0.0) + float(v or 0.0)
        if it.get("source") != "cd":
            for pn in sorted({p.get("period") for p in (it.get("periods") or []) if p.get("period")}):
                lst = tb_periods.setdefault(subj, [])
                if pn not in lst:
                    lst.append(pn)

    def _fmt(v):
        return "—" if abs(v) < 1e-9 else f"{v:,.2f}"

    body = []       # 每行：(来源标签, [逐月数值字符串])
    blocks = []     # (主体序号, 块首行下标, 行数)
    for bi, subj in enumerate(subjects):
        cr, tb_vals, cd_vals = [], [], []
        for m in months:
            k = m.isoformat()
            tot = subject_monthly.get((subj, k), 0.0)
            tbv = tb_sum.get(subj, {}).get(k, 0.0)
            cdv = cd_sum.get(subj, {}).get(k, 0.0)
            cr.append(max(0.0, tot - tbv - cdv))
            tb_vals.append(tbv)
            cd_vals.append(cdv)
        rdate = report_dates.get(subj) or "未识别"
        tb_tag = " · ".join(tb_periods.get(subj, [])) or "未上传"
        cd_tag = cd_query_date or "未上传"
        srcs = [("征信报告", f"报告日：{rdate}", cr)]
        if any(abs(v) > 0.005 for v in tb_vals):
            srcs.append(("科目余额表", f"时点：{tb_tag}", tb_vals))
        if any(abs(v) > 0.005 for v in cd_vals):
            srcs.append(("中登网", f"查询日：{cd_tag}", cd_vals))
        start = len(body)
        for sname, stag, vals in srcs:
            body.append((f"{sname}\n{stag}", [_fmt(v) for v in vals]))
        blocks.append((bi, start, len(srcs)))
    n_data = len(body)
    total_strs = [_fmt(sum(subject_monthly.get((s, m.isoformat()), 0.0) for s in subjects))
                  for m in months]

    # ===== 版面（英寸，手工排布，避免 tight_layout 打乱表格行高） =====
    FIG_W = 24.0
    TBL_L, TBL_W = 0.55, 22.30
    W_SUBJ, W_SRC = 2.05, 1.95
    W_M = (TBL_W - W_SUBJ - W_SRC) / n_months
    HDR_H, ROW_H = 0.46, 0.40
    TBL_H = HDR_H + (n_data + 1) * ROW_H
    BAR_H, GAP = 3.95, 0.85
    HEAD_H, FOOT_H = 1.55, 1.60
    fig_h = HEAD_H + TBL_H + GAP + BAR_H + GAP + BAR_H + FOOT_H

    fig = plt.figure(figsize=(FIG_W, fig_h), dpi=110)
    tab_top = fig_h - HEAD_H
    tab_bot = tab_top - TBL_H
    bar1_top = tab_bot - GAP
    bar1_bot = bar1_top - BAR_H
    bar2_top = bar1_bot - GAP
    bar2_bot = bar2_top - BAR_H

    ax_tab = fig.add_axes([TBL_L / FIG_W, tab_bot / fig_h, TBL_W / FIG_W, TBL_H / fig_h])
    ax_bar = fig.add_axes([1.75 / FIG_W, bar1_bot / fig_h, 18.30 / FIG_W, BAR_H / fig_h])
    ax_subj = fig.add_axes([1.75 / FIG_W, bar2_bot / fig_h, 18.30 / FIG_W, BAR_H / fig_h])
    ax_tab.set_xlim(0, TBL_W)
    ax_tab.set_ylim(0, TBL_H)
    ax_tab.axis("off")

    col_x = [0.0, W_SUBJ, W_SUBJ + W_SRC] + [W_SUBJ + W_SRC + W_M * (k + 1) for k in range(n_months)]

    def _rect(x, y, w, h, fc, lw=0.7, ec="#8c8c8c"):
        ax_tab.add_patch(Rectangle((x, y), w, h, facecolor=fc, edgecolor=ec,
                                   linewidth=lw, zorder=1))

    def _txt(x, y, s, **kw):
        kw.setdefault("ha", "center")
        kw.setdefault("va", "center")
        kw.setdefault("zorder", 3)
        ax_tab.text(x, y, s, **kw)

    # 表头
    y_hdr = TBL_H - HDR_H
    for j, htxt in enumerate(["主体", "来源"] + labels):
        _rect(col_x[j], y_hdr, col_x[j + 1] - col_x[j], HDR_H, "#1f77b4", lw=0.8, ec="#ffffff")
        _txt(col_x[j] + (col_x[j + 1] - col_x[j]) / 2, y_hdr + HDR_H / 2, htxt,
             fontsize=8.6, color="white", weight="bold")

    # 数据行（来源列 + 逐月数值）
    for i, (src_label, vals) in enumerate(body):
        yb = y_hdr - (i + 1) * ROW_H
        _rect(col_x[1], yb, W_SRC, ROW_H, "#F2F2F2")
        _txt(col_x[1] + W_SRC / 2, yb + ROW_H / 2, src_label, fontsize=7.6, linespacing=1.45)
        for k, v in enumerate(vals):
            _rect(col_x[2 + k], yb, W_M, ROW_H, "#FFFFFF")
            _txt(col_x[2 + k] + W_M / 2, yb + ROW_H / 2, v, fontsize=8.0)

    # 主体列：按主体合并单元格（一个跨行矩形 + 垂直居中名称）
    palette = ["#D6E6F4", "#F4D6D4", "#D8F0D8", "#E8DCF2", "#FCEFC7", "#D9F0F2"]
    for bi, start, span in blocks:
        yt = y_hdr - start * ROW_H
        yb = yt - span * ROW_H
        _rect(0, yb, W_SUBJ, span * ROW_H, palette[bi % len(palette)])
        _name = subjects[bi] + ("\n（万元）" if span > 1 else "")
        _txt(W_SUBJ / 2, yb + span * ROW_H / 2, _name,
             fontsize=9.6, weight="bold", linespacing=1.55)

    # 合计行（「主体 + 来源」两列合并为一个单元格）
    yb = y_hdr - (n_data + 1) * ROW_H
    _rect(0, yb, W_SUBJ + W_SRC, ROW_H, "#FFE4B5")
    _txt((W_SUBJ + W_SRC) / 2, yb + ROW_H / 2, "合计", fontsize=9.6, weight="bold")
    for k, v in enumerate(total_strs):
        _rect(col_x[2 + k], yb, W_M, ROW_H, "#FFF6E5")
        _txt(col_x[2 + k] + W_M / 2, yb + ROW_H / 2, v, fontsize=8.0, weight="bold")

    # 标题（总标题 / 副标题 / 表格小标题）
    fig.text(0.018, (fig_h - 0.22) / fig_h, "负债走势分析（多主体并表）",
             fontsize=17, weight="bold", va="top", ha="left")
    if subtitle:
        sub_txt = "\n".join(textwrap.fill(s, 155) for s in subtitle.split("\n"))
        fig.text(0.018, (fig_h - 0.78) / fig_h, sub_txt, fontsize=9.5, color="#333",
                 va="top", ha="left", linespacing=1.55)
    fig.text(TBL_L / FIG_W, (tab_top + 0.10) / fig_h,
             "一、主体 × 时点 负债余额明细表（单位：万元）",
             fontsize=12, weight="bold", va="bottom", ha="left")

    # ===== 下：堆积柱形图（按机构） =====
    x_idx = list(range(n_months))
    bottoms = [0.0] * n_months
    totals = [0.0] * n_months
    # 每月按机构聚合（跨主体，同机构同色）
    inst_series = {inst: [0.0] * n_months for inst in all_insts}
    for ((subj, inst), date_iso), bal in inst_monthly.items():
        if bal <= 0 or inst not in inst_series:
            continue
        idx = next((j for j, m in enumerate(months) if m.isoformat() == date_iso), None)
        if idx is not None:
            inst_series[inst][idx] += bal
    # 画堆叠条（按机构编号累加，颜色一致）
    for inst in all_insts:
        vals = inst_series[inst]
        ax_bar.bar(x_idx, vals, bottom=bottoms, width=0.85,
                   color=color_map[inst], label=inst_label.get(inst, inst),
                   edgecolor="white", linewidth=0.4)
        bottoms = [b + v for b, v in zip(bottoms, vals)]
        totals = [t + v for t, v in zip(totals, vals)]

    for j, total in enumerate(totals):
        if total > 0:
            ax_bar.text(j, total + max(totals) * 0.012, f"{total:,.0f}",
                        ha="center", va="bottom", fontsize=6, color="#333")

    tick_idx = list(range(0, n_months, 3))
    if tick_idx[-1] != n_months - 1:
        tick_idx.append(n_months - 1)
    ax_bar.set_xticks(tick_idx)
    ax_bar.set_xticklabels([labels[i] for i in tick_idx], rotation=45, ha="right", fontsize=9)
    ax_bar.set_ylabel("负债余额（万元）", fontsize=11)
    ax_bar.set_xlabel("时点（yyyy/mm）", fontsize=11)
    ax_bar.grid(True, axis="y", alpha=0.3, linestyle="--")
    ax_bar.legend(loc="upper left", bbox_to_anchor=(1.005, 1.0), fontsize=7.5, ncol=2,
                  title="机构 / 科目余额表项目（简称 / 代码）", labelspacing=0.35,
                  columnspacing=1.4, handlelength=1.4, handletextpad=0.6,
                  borderpad=0.4, frameon=True)
    ax_bar.set_ylim(bottom=0, top=max(totals) * 1.10)
    fmt = mtick.FuncFormatter(lambda x, p: f"{x:,.0f}")
    ax_bar.yaxis.set_major_formatter(fmt)
    ax_bar.set_title("二、负债余额按机构堆积柱形图（含科目余额表/中登网负债；同机构同色，单位：万元）",
                     fontsize=12, weight="bold", pad=10, loc="left")

    # ===== 下：堆积柱形图（按主体） =====
    subj_color_map = {subj: plt.cm.tab10(i % 10) for i, subj in enumerate(subjects)}
    bottoms = [0.0] * n_months
    totals = [0.0] * n_months
    subj_series = {subj: [0.0] * n_months for subj in subjects}
    for subj in subjects:
        for j, m in enumerate(months):
            subj_series[subj][j] = subject_monthly.get((subj, m.isoformat()), 0.0)
    for subj in subjects:
        vals = subj_series[subj]
        ax_subj.bar(x_idx, vals, bottom=bottoms, width=0.85,
                    color=subj_color_map[subj], label=subj,
                    edgecolor="white", linewidth=0.4)
        bottoms = [b + v for b, v in zip(bottoms, vals)]
        totals = [t + v for t, v in zip(totals, vals)]

    # 数字标注：紧贴柱顶上方
    label_offset = max(totals) * 0.008 if max(totals) > 0 else 20.0
    for j, total in enumerate(totals):
        if total > 0:
            ax_subj.text(j, total + label_offset, f"{total:,.0f}",
                         ha="center", va="bottom", fontsize=7, color="#222", weight="bold")

    tick_idx = list(range(0, n_months, 3))
    if tick_idx[-1] != n_months - 1:
        tick_idx.append(n_months - 1)
    ax_subj.set_xticks(tick_idx)
    ax_subj.set_xticklabels([labels[i] for i in tick_idx], rotation=45, ha="right", fontsize=9)
    ax_subj.set_ylabel("负债余额（万元）", fontsize=11)
    ax_subj.set_xlabel("时点（yyyy/mm）", fontsize=11)
    ax_subj.grid(True, axis="y", alpha=0.3, linestyle="--")
    ax_subj.legend(loc="upper left", bbox_to_anchor=(1.005, 1.0), fontsize=8.5, ncol=1,
                   title="查询主体", labelspacing=0.4, handlelength=1.6,
                   handletextpad=0.6, borderpad=0.4, frameon=True)
    ax_subj.set_ylim(bottom=0, top=max(totals) * 1.06)
    fmt2 = mtick.FuncFormatter(lambda x, p: f"{x:,.0f}")
    ax_subj.yaxis.set_major_formatter(fmt2)
    ax_subj.set_title("三、各查询主体负债余额堆积柱形图（按主体堆积，单位：万元）",
                      fontsize=12, weight="bold", pad=10, loc="left")

    # 脚注
    if footnote:
        foot_txt = "\n".join(textwrap.fill(s, 205) for s in footnote.split("\n"))
        fig.text(0.018, 0.22 / fig_h, foot_txt, fontsize=8.5, color="#444",
                 va="bottom", ha="left", linespacing=1.6)

    fig.savefig(output_png, dpi=110, bbox_inches="tight", pad_inches=0.18)
    plt.close(fig)


# ============================================================================
# 7. 时间窗口（动态默认：上一个月月底 ~ 往前 24 个月）
# ============================================================================

def last_day_of_month(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def previous_month(year: int, month: int) -> tuple[int, int]:
    if month == 1:
        return (year - 1, 12)
    return (year, month - 1)


def subtract_months(year: int, month: int, delta: int) -> tuple[int, int]:
    """从 (year, month) 往回退 delta 个月，返回新的 (year, month)。"""
    total = year * 12 + (month - 1) - delta
    return (total // 12, total % 12 + 1)


def default_window(analysis_date: date) -> tuple[date, date]:
    """根据分析发起日推算默认时间窗口：end = 上月月底，start = end 往前 24 个月。
    例如 analysis_date = 2026-10-05 → end = 2026-09-30，start = 2024-09-30（共 25 个月时点）。
    """
    end_y, end_m = previous_month(analysis_date.year, analysis_date.month)
    end = last_day_of_month(end_y, end_m)
    start_y, start_m = subtract_months(end_y, end_m, 24)  # 共 25 个时点（含起止两端）
    start = last_day_of_month(start_y, start_m)
    return start, end


def derive_window_from_pdfs(per_pdf: dict) -> tuple[date, date] | tuple[None, None]:
    """v2.7.3 新增：根据 per_pdf 中各 PDF 的报告日（report_date）推算默认时间窗口。
    取几份征信报告日中的**最早**一天为锚点，end = 锚点月份的上一个月月底，
    start = end 往前 24 个月，共 25 个月时点。
    例：6 份 PDF 报告日都是 2026-09-16 → earliest = 2026-09-16
        → end = 2026-08-31, start = 2024-08-31（共 25 个月时点）。
    """
    report_dates = []
    for name, val in per_pdf.items():
        _, _, rdate = accs_snapshots_report_date(val)
        if rdate:
            try:
                rd = parse_date(rdate)
                if rd:
                    report_dates.append(rd)
            except Exception:
                pass
    if not report_dates:
        return None, None
    earliest = min(report_dates)
    end_y, end_m = previous_month(earliest.year, earliest.month)
    end = last_day_of_month(end_y, end_m)
    start_y, start_m = subtract_months(end_y, end_m, 24)
    start = last_day_of_month(start_y, start_m)
    return start, end


# ============================================================================
# 8. 主入口
# ============================================================================

def main():
    ap = argparse.ArgumentParser(description="负债走势分析（人行征信 PDF → 表格+堆积柱形图）")
    ap.add_argument("--pdfs", nargs="+", required=True, help="人行征信 PDF 路径列表")
    ap.add_argument("--names", nargs="+", default=None, help="每个 PDF 对应的主体名称（与 --pdfs 同序）")
    ap.add_argument("--analysis-date", default=None,
                    help="分析发起日（YYYY-MM-DD）；默认 = 今天。仅影响默认时间窗口；指定 --start/--end 时忽略。")
    ap.add_argument("--start", default=None, help="起始日期 (YYYY-MM-DD)；不传则按默认窗口自动推算")
    ap.add_argument("--end", default=None, help="结束日期 (YYYY-MM-DD)；不传则按默认窗口自动推算")
    ap.add_argument("--output", default="debt_trend.png", help="输出 PNG 路径")
    ap.add_argument("--csv", default=None, help="可选：同时输出 CSV 明细")
    ap.add_argument("--note", action="append", default=[],
                    help="写入图下方的补充脚注（可重复指定）")
    ap.add_argument("--tb-config", default=None,
                    help="科目余额表负债配置 JSON（用户勾稽确认后的结果），格式见 SKILL.md 第六节")
    ap.add_argument("--cd-config", default=None,
                    help="中登网登记补充负债配置 JSON（用户填放款金额/当前余额后），格式见 SKILL.md 第九节")
    ap.add_argument("--detail-xlsx", default=None,
                    help="按用户模板（主体 × 来源 × 时点 + 合计）输出明细表 xlsx 的路径")
    ap.add_argument("--cd-query-date", default=None,
                    help="中登网背调查询日期（YYYY/MM/DD 或 YYYY-MM-DD），用于明细表「中登网」行标注；"
                         "缺省时自动从 --cd-config 内的 query_date / file 字段或文件名 XWPH-YYYYMMDD 推导")
    ap.add_argument("--tb-csv", default=None, help="可选：输出科目余额表逐月计入明细 CSV")
    args = ap.parse_args()

    pdfs = [Path(p) for p in args.pdfs]
    names = args.names or [p.stem for p in pdfs]
    assert len(pdfs) == len(names), "pdfs 与 names 数量必须一致"

    # 先解析所有 PDF（拿到 report_date），再用最早报告日推算默认窗口
    # v2.7.3 修正：默认窗口不再用 --analysis-date（分析发起日），而是用几份
    # 征信的**最早报告日**作为锚点 —— "几份征信报告日期都是在 2026 年 9 月期间的，
    # 那负债数据就抓取 2024 年 8 月底-2026 年 8 月底"
    per_pdf = {}
    lc_hit = 0           # 信用证 / 银行承兑汇票账户计数（v2.10：并入所属主体，不再单列虚拟主体）
    for p, n in zip(pdfs, names):
        accs, snap, rdate, lc_accs, hist = analyze_one_pdf(p)
        # v2.10：信用证 / 银行承兑汇票按风险敞口并入**本笔征信所属主体**，不再另立虚拟主体行
        if lc_accs:
            accs = list(accs) + list(lc_accs)
            lc_hit += len(lc_accs)
        per_pdf[n] = (accs, snap, rdate, hist)
        print(f"[{n}] 提取账户 {len(accs)} 条（含信用证/银承 {len(lc_accs)} 笔），"
              f"已结清 {sum(1 for a in accs if a['is_closed'])} 条；"
              f"附件1 余额历史 {len(hist)} 个账户；征信报告出具日 {rdate or '未识别'}")
    personal_subjects = [n for n, v in per_pdf.items()
                         if any(a.get("personal_model") for a in (v[0] or []))]
    if personal_subjects:
        print(f"[个人征信主体] {len(personal_subjects)} 个：" + "、".join(personal_subjects))

    # 默认窗口优先级：
    #   1) 显式 --start/--end  → 用用户给的
    #   2) 几份 PDF 的最早报告日 → 推算 [earliest 上一月底 - 24 个月, earliest 上一月底]
    #   3) --analysis-date  → 退回 v2.7 的"分析发起日"语义
    if args.start and args.end:
        start = parse_date(args.start)
        end = parse_date(args.end)
    else:
        # 优先用最早报告日
        start, end = derive_window_from_pdfs(per_pdf)
        if start is None or end is None:
            anchor = parse_date(args.analysis_date) if args.analysis_date else date.today()
            assert anchor, "--analysis-date 格式 YYYY-MM-DD"
            start, end = default_window(anchor)
        if args.start: start = parse_date(args.start) or start
        if args.end: end = parse_date(args.end) or end
    assert start and end, "日期格式 YYYY-MM-DD"
    assert start <= end, f"--start ({start}) 需早于等于 --end ({end})"
    print(f"[窗口] 起始 {start.isoformat()} → 结束 {end.isoformat()}（共 {((end.year - start.year) * 12 + end.month - start.month) + 1} 个月）")

    subject_monthly, inst_monthly, months, report_dates = aggregate_by_subject_and_inst(per_pdf, start, end)

    # ===== v2.8：科目余额表（非标负债）叠加 =====
    tb_applied = []
    tb_all = []
    tb_cfg = None
    if args.tb_config:
        tb_cfg = json.loads(Path(args.tb_config).read_text(encoding="utf-8"))
    cd_cfg = None
    if args.cd_config:
        cd_cfg = json.loads(Path(args.cd_config).read_text(encoding="utf-8"))

    # 中登查询日：显式参数 > 配置内 query_date > 配置内 file 名 > 配置文件名（无配置则为空）
    cd_query_date = None
    _cand = [args.cd_query_date] + ([cd_cfg.get("query_date"), cd_cfg.get("file"), args.cd_config] if cd_cfg else [])
    for _c in _cand:
        if not _c:
            continue
        import re as _re
        m = _re.search(r"(\d{4})[^0-9]?(\d{2})[^0-9]?(\d{2})", str(_c))
        if m:
            cd_query_date = f"{m.group(1)}/{m.group(2)}/{m.group(3)}"
            break
    if cd_cfg:
        for it in (cd_cfg.get("items") or []):
            it.setdefault("source", "cd")
            it.setdefault("label", "中登-" + str(it.get("name") or it.get("counter_party") or "未标"))
        if tb_cfg is None:
            tb_cfg = {"items": []}
        tb_cfg["items"] = list(tb_cfg.get("items") or []) + list(cd_cfg.get("items") or [])
    if tb_cfg and tb_cfg.get("items"):
        tb_all = build_tb_series(tb_cfg, months, per_pdf if tb_cfg.get("items") else None)
        tb_applied = apply_tb_to_monthly(subject_monthly, inst_monthly, tb_all)
        for it in tb_all:
            for w in it.get("warn") or []:
                print(f"[科目余额表告警] {w}", file=sys.stderr)
            if it["mode"] != "exclude" and it["subject"]:
                print(f"[科目余额表] {it['subject']} / {it['label']}："
                      f"{it['series'][months[0].isoformat()]:,.2f} → "
                      f"{it['series'][months[-1].isoformat()]:,.2f} 万元"
                      f"（{months[0]:%Y/%m} → {months[-1]:%Y/%m}，mode={it['mode']}）")
        if args.tb_csv:
            write_tb_detail_csv(args.tb_csv, tb_all, months)

    # ===== 口径说明（写入图上副标题 + 图下脚注）=====
    parts = ["口径：主体「借贷交易余额」取征信「附件1 信用记录补充信息」的逐月上报余额"]
    if lc_hit:
        parts.append("信用证 / 银行承兑汇票按风险敞口（票面×(1−保证金比例)）计入其所属主体，不再单列为虚拟主体")
    parts.append("对外担保属或有负债，不计入负债余额")
    if any(personal_subjects):
        parts.append("个人征信按「开立日放款额 → 上报余额日余额」两点线性、之后保持；循环额度类按上报余额恒定")
    if tb_applied:
        n_tb = sum(1 for it in tb_applied if it.get("source") != "cd")
        n_cd = sum(1 for it in tb_applied if it.get("source") == "cd")
        if n_tb:
            parts.append(f"科目余额表非标负债 {n_tb} 项已按用户确认口径计入（期内线性推演，图例以「科目余额表-」标识）")
        if n_cd:
            parts.append(f"中登网登记补充负债 {n_cd} 笔已按用户确认的放款金额/当前余额计入"
                         f"（放款日取初始登记日期，图例以「中登-」标识）")
    subtitle = "；".join(parts) + "。"

    notes = list(args.note)
    notes.append("金额单位：万元；时点取各月最后一日，余额取该月最近一次征信上报值。")
    if tb_applied:
        MODE_TXT = {"full": "全额计入", "delta": "仅计差额（超出征信部分）"}
        lines = []
        for it in tb_applied:
            last = months[-1].isoformat()
            src = "中登" if it.get("source") == "cd" else "科目余额表"
            lines.append(f"[{src}] {it['subject']}·{it['label']} {it['series'][last]:,.2f} 万"
                         f"（{MODE_TXT.get(it['mode'], it['mode'])}）")
        notes.append("补充负债计入明细（期末值）：" + "；".join(lines) + "。")
        notes.append("取数优先级：征信报告 > 用户填写 > 科目余额表；中登登记仅作线索补充，已覆盖的不重复计入。")
    footnote = "\n".join(notes)

    if args.detail_xlsx:
        write_detail_xlsx(args.detail_xlsx, subject_monthly, tb_all, months, names,
                          report_dates, cd_query_date)

    render_combined(subject_monthly, inst_monthly, months, names, args.output,
                    report_dates=report_dates, subtitle=subtitle, footnote=footnote,
                    tb_items=tb_all, cd_query_date=cd_query_date)
    print(f"✅ 输出图：{args.output}")

    if args.csv:
        import csv
        with open(args.csv, "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            # v2.10：最右列「合计」已按用户模板要求删除（仅保留逐月时点值）
            header = ["主体 \\ yyyy/mm"] + [m.strftime("%Y/%m") for m in months]
            w.writerow(header)
            for s in names:
                row = [s] + [f"{subject_monthly.get((s, m.isoformat()), 0.0):.2f}" for m in months]
                w.writerow(row)
            row = ["全部合计"] + [f"{sum(subject_monthly.get((s, m.isoformat()), 0.0) for s in names):.2f}" for m in months]
            w.writerow(row)
        print(f"✅ 输出 CSV：{args.csv}")


if __name__ == "__main__":
    main()