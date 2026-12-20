#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""流水一致性核对引擎。

用途：把多份银行流水（客户提供的 / 现场核验下载的）按账户分组，找出同账户文件之间
的重叠时段，逐笔比对重叠时段内的交易，输出：
  1) 重叠时段流水一致性百分比
  2) 全部不一致交易明细（缺失 / 多出 / 字段差异）
  3) 表格化报告（xlsx）

设计要点（均为踩坑固化，勿删）：
  * **NaN 必须归一**：float('nan') != float('nan')，不归一会让多重集比对全线误判为"全不一致"。
    所有单元格一律先转成字符串再比较。
  * **流水号不唯一**：同一账户内流水号会重复（自动扣息/结息等批量场景），
    不能用流水号做主键，也不能对流水号做 merge（会产生笛卡尔积假差异）。
  * **必须用多重集（Counter）比对**：merge 在非唯一键上会放大行数。
  * **列顺序不固定**：不同来源导出的表头顺序不同，必须按表头名映射，不能按列序。
  * **金额可能只有一列**（交易金额 + 借贷标志），需推导汇出/汇入两列。

用法：
    python3 recon.py probe   --file A.xlsx --file B.xlsx
    python3 recon.py compare --file A.xlsx --file B.xlsx --out-dir ./out \
        --tag "A.xlsx=客户提供" --tag "B.xlsx=现场核验下载"
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

try:
    import pandas as pd
except ImportError:
    sys.exit("[!] 需要 pandas：pip install pandas openpyxl")

# ---------------------------------------------------------------- 表头别名映射

ALIASES = {
    "交易日期": ["交易日期", "日期", "交易日", "记账日期", "交易日", "入账日期", "发生日期"],
    "交易时间": ["交易时间", "时间", "交易时间戳", "交易时刻"],
    "流水号":   ["流水号", "交易流水号", "流水编号", "交易序号", "凭证流水号", "系统流水号"],
    "对方户名": ["对方户名", "对方名称", "对方账户名称", "对方户", "交易对手名称", "对方姓名",
                 "对方账户名", "交易对方名称", "交易对手户名", "收付方名称"],
    "对方账号": ["对方账号", "对方账户", "对方卡号", "交易对手账号", "对方账号卡号", "交易对方账号",
                 "对方帐号", "收付方账号"],
    "汇出金额": ["汇出金额", "支出金额", "转出金额", "支出", "借方发生额", "付款金额", "付出金额",
                 "转出", "支取金额", "借方金额"],
    "汇入金额": ["汇入金额", "收入金额", "转入金额", "收入", "贷方发生额", "收款金额", "存入金额",
                 "转入", "贷方金额"],
    "交易金额": ["交易金额", "发生额", "金额", "交易额", "变动金额"],
    "借贷标志": ["借贷标志", "收付标志", "借贷方向", "资金方向", "借贷标识", "收支标志", "借贷"],
    "余额":     ["余额", "账户余额", "交易后余额", "账面余额", "余额元"],
    "用途":     ["用途", "交易用途", "交易类型", "业务类型", "摘要用途"],
    "摘要":     ["摘要", "附言", "备注", "交易摘要", "交易附言", "款项用途"],
    "对方银行名称": ["对方银行名称", "对方行名", "对方开户行", "对方银行", "对方开户银行",
                     "对方行名称", "对方银行名", "对方开户机构", "对方开户行名称"],
    "凭证":     ["凭证", "凭证号", "交易凭证号", "票据号"],
    # ↓ 本方身份字段：只用于「抬头/标题交叉校验」，不参与逐笔比对，也不用于账户识别
    "本方账号": ["客户账号", "本方账号", "账户账号", "交易账号", "主账号", "查询账号", "卡号"],
    "本方户名": ["账户名称", "本方户名", "账户户名", "开户名称", "客户名称", "本方名称", "户名"],
    "本方开户行": ["开户行", "本方开户行", "开户银行", "开户行名称", "所属行", "开户网点"],
}

# 参与"逐笔一致性"判定的字段（顺序即报告列序）
COMPARE_FIELDS = [
    ("对方户名", "对方户名"),
    ("对方账号", "对方账号"),
    ("汇出金额", "汇出金额"),
    ("汇入金额", "汇入金额"),
    ("余额", "余额"),
    ("用途", "用途"),
    ("摘要", "摘要"),
    ("对方银行名称", "对方银行名称"),
    ("凭证", "凭证"),
    ("流水号", "流水号"),
]

EMPTY_MARK = ""


# ---------------------------------------------------------------- 归一化工具

def norm_cell(x) -> str:
    """任意单元格 → 规范化字符串。NaN / None / 'nan' / '' 一律归为 ''。

    这是整个引擎的地基：比较用字符串，float('nan') 永不等于自身。
    """
    if x is None:
        return EMPTY_MARK
    if isinstance(x, float):
        if math.isnan(x) or math.isinf(x):
            return EMPTY_MARK
        return f"{x:.2f}"
    if isinstance(x, int):
        return f"{x}.00"
    if isinstance(x, datetime):
        return x.strftime("%Y-%m-%d %H:%M:%S")
    s = str(x).strip()
    if s.lower() in ("nan", "none", "null", "nat", "<na>"):
        return EMPTY_MARK
    # 数字文本：统一两位小数，避免 '100' vs '100.00' 被判为差异
    t = s.replace(",", "").replace("，", "")
    if re.fullmatch(r"-?\d+(\.\d+)?", t):
        return f"{float(t):.2f}"
    return s


def norm_id(x) -> str:
    """标识类字段（对方账号 / 流水号 / 凭证）：保持原样，只消除浮点表示的尾巴。

    账号与流水号在源表里是字符串（'88326001501247000127'），若按金额那样补两位小数，
    报告里会出现 '88326001501247000127.00' 这种失真显示。
    """
    if x is None:
        return EMPTY_MARK
    if isinstance(x, bool):
        return str(x)
    if isinstance(x, float):
        if math.isnan(x) or math.isinf(x):
            return EMPTY_MARK
        return str(int(x)) if x == int(x) else f"{x:g}"
    if isinstance(x, int):
        return str(x)
    if isinstance(x, datetime):
        return x.strftime("%Y-%m-%d %H:%M:%S")
    s = str(x).strip()
    if s.lower() in ("nan", "none", "null", "nat", "<na>"):
        return EMPTY_MARK
    t = s.replace(",", "").replace("，", "")
    if re.fullmatch(r"-?\d+\.0+", t):      # '88326001501247000127.00' → 整数串
        return t.split(".")[0]
    return s


def norm_date(x) -> str:
    """交易日期 → 8 位 YYYYMMDD。"""
    if x is None:
        return ""
    if isinstance(x, datetime):
        return x.strftime("%Y%m%d")
    s = norm_cell(x)
    d = re.sub(r"\D", "", s)
    if len(d) >= 8:
        return d[:8]
    return ""


def norm_time(x) -> str:
    """交易时间 → HH:MM:SS。若原值本身含日期（'20260105 16:05:34'），只留时间部分。"""
    if x is None:
        return ""
    if isinstance(x, datetime):
        return x.strftime("%H:%M:%S")
    s = norm_cell(x)
    m = re.search(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", s)
    if m:
        h, mi, se = m.group(1), m.group(2), m.group(3) or "00"
        try:
            return f"{int(h):02d}:{mi}:{se}"
        except ValueError:
            return ""
    return s


def fmt_amt(s: str) -> str:
    """金额字符串 → 千分位可读文本；空串保持空串。"""
    if not s:
        return EMPTY_MARK
    try:
        return f"{float(s):,.2f}"
    except ValueError:
        return s


def fmt_date(s: str) -> str:
    if len(s) == 8:
        return f"{s[:4]}-{s[4:6]}-{s[6:]}"
    return s


# ---------------------------------------------------------------- 列映射

def build_colmap(columns) -> dict:
    """表头名 → 标准字段名。优先精确匹配，再包含匹配，最后去空格匹配。"""
    cols = [str(c).strip() for c in columns]
    result = {}
    used = set()
    for std, names in ALIASES.items():
        hit = None
        for n in names:                                  # 1) 精确
            if n in cols and n not in used:
                hit = n
                break
        if hit is None:
            for n in names:                              # 2) 包含
                for c in cols:
                    if c not in used and (n in c or c in n) and len(c) <= 12:
                        hit = c
                        break
                if hit:
                    break
        if hit is None:
            for c in cols:                              # 3) 去空格/全角
                if c not in used and c.replace(" ", "") in [n.replace(" ", "") for n in names]:
                    hit = c
                    break
        if hit:
            result[std] = hit
            used.add(hit)
    return result


# ---------------------------------------------------------------- 载入

def read_any(path: str) -> pd.DataFrame:
    ext = os.path.splitext(path)[1].lower()
    if ext in (".xlsx", ".xlsm", ".xls"):
        return pd.read_excel(path, dtype=object, sheet_name=0)
    if ext == ".csv":
        for enc in ("utf-8-sig", "gbk", "gb18030", "utf-8"):
            try:
                return pd.read_csv(path, dtype=object, encoding=enc)
            except UnicodeDecodeError:
                continue
        raise ValueError("CSV 编码无法识别")
    raise ValueError(f"不支持的文件类型：{ext}")


def sheet_account_hint(path: str) -> str:
    """从文件名里挖账户号。

    必须先剔除日期串——否则 "农商行2026.1.1-2026.11.3.xlsx" 会把 "2026" 当成账号，
    导致同账户文件被错误分组。文件名中剩余的 4 位以上连续数字才作账号候选。
    """
    stem = os.path.splitext(os.path.basename(path))[0]
    stem = re.sub(r"\d{4}\s*[-./年]\s*\d{1,2}\s*[-./月]\s*\d{1,2}\s*日?", " ", stem)  # 2026.1.1 / 2026年1月1日
    stem = re.sub(r"\d{4}\s*[-./]\s*\d{1,2}\s*[-./]\s*\d{1,2}", " ", stem)            # 2026-1-1
    stem = re.sub(r"\d{8}", " ", stem)                                                 # 20260105
    stem = re.sub(r"\d{6}", " ", stem)                                                 # 202601
    m = re.search(r"(?<!\d)(\d{4,})(?!\d)", stem)
    return m.group(1) if m else ""


def detect_header_row(raw) -> int:
    """在「无表头」原始表里定位表头行：命中标准字段最多的那一行。

    流水文件常在正式表头上方带几行抬头（户名/账号/开户行），必须把它和表头分开，
    否则抬头会被当成数据行读进来。判定标准：命中 ≥3 个不同标准字段的行。
    """
    best, best_score = 0, 0
    for i in range(min(len(raw), 40)):
        cells = set()
        for x in raw.iloc[i].tolist():
            if x is None or (isinstance(x, float) and math.isnan(x)):
                continue
            cells.add(str(x).strip())
        hit = set()
        for std, names in ALIASES.items():
            for n in names:
                if n in cells:
                    hit.add(std)
                    break
        if len(hit) >= 3 and len(hit) > best_score:
            best, best_score = i, len(hit)
    return best


# ---------------------------------------------------------------- 文件内嵌属性（作者 / 最后修改者 / 修改时间）

META_ABSENT = "无记录"


def _fmt_prop_time(dt) -> str:
    """属性时间 → 'YYYY-MM-DD HH:MM:SS'；带时区的先换算到北京时间。"""
    if not dt:
        return META_ABSENT
    try:
        if getattr(dt, "tzinfo", None) is not None:
            dt = dt.astimezone(timezone(timedelta(hours=8))).replace(tzinfo=None)
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return META_ABSENT


def _iso_prop_time(txt: str) -> str:
    """core.xml 里的 W3CDTF 字符串（如 2026-11-20T05:33:07Z）→ 北京时间。"""
    txt = (txt or "").strip()
    if not txt:
        return META_ABSENT
    try:
        dt = datetime.fromisoformat(txt.replace("Z", "+00:00"))
        return _fmt_prop_time(dt)
    except Exception:
        return txt


def read_doc_props(path: str) -> dict:
    """读取文件内嵌的文档属性：文件作者 / 最后修改者 / 最后一次修改日期。

    * .xlsx / .xlsm：docProps/core.xml → dc:creator / cp:lastModifiedBy / dcterms:modified
    * .xls（OLE 复合文档）：\\x05SummaryInformation → author / last_saved_by / last_saved_time

    这三个值来自文件自身，**与「谁把文件传上来 / 云盘 owner」无关**。
    程序批量导出的文件常没有「最后修改者」和「修改时间」，旧模板还会残留早期保存时间，
    取不到或为空一律记「无记录」，绝不用上传人或其他字段顶替。
    """
    ext = os.path.splitext(path)[1].lower()
    out = {"文件作者": META_ABSENT, "最后修改者": META_ABSENT,
           "最后一次修改日期": META_ABSENT, "创建时间": META_ABSENT,
           "属性来源": META_ABSENT}
    try:
        if ext in (".xlsx", ".xlsm"):
            import zipfile
            from xml.etree import ElementTree as ET
            if "docProps/core.xml" not in zipfile.ZipFile(path).namelist():
                return out
            with zipfile.ZipFile(path) as z:
                root = ET.fromstring(z.read("docProps/core.xml"))
            ns = {"cp": "http://schemas.openxmlformats.org/package/2006/metadata/core-properties",
                  "dc": "http://purl.org/dc/elements/1.1/",
                  "dcterms": "http://purl.org/dc/terms/"}
            def _txt(tag):
                el = root.find(tag, ns)
                return (el.text or "").strip() if el is not None else ""
            author = _txt("dc:creator")
            lastby = _txt("cp:lastModifiedBy")
            modified = _iso_prop_time(_txt("dcterms:modified"))
            created = _iso_prop_time(_txt("dcterms:created"))
            out["属性来源"] = "docProps/core.xml"
        elif ext == ".xls":
            import olefile
            ole = olefile.OleFileIO(path)
            try:
                m = ole.get_metadata()
            finally:
                ole.close()
            codec = {936: "gb18030", 1252: "cp1252", 65001: "utf-8"}.get(
                getattr(m, "codepage", 936), "gb18030")
            def _dec(v):
                if isinstance(v, bytes):
                    return v.decode(codec, "ignore").strip()
                return str(v or "").strip()
            author = _dec(getattr(m, "author", b""))
            lastby = _dec(getattr(m, "last_saved_by", b""))
            modified = _fmt_prop_time(getattr(m, "last_saved_time", None))
            created = _fmt_prop_time(getattr(m, "create_time", None))
            out["属性来源"] = "OLE SummaryInformation"
        else:
            return out
    except Exception:
        return out

    out["文件作者"] = author or META_ABSENT
    out["最后修改者"] = lastby or META_ABSENT
    out["创建时间"] = created or META_ABSENT
    if modified and modified != META_ABSENT:
        out["最后一次修改日期"] = modified
    elif created and created != META_ABSENT:
        # 只有创建时间时如实标注是创建时间，不冒充「修改时间」
        out["最后一次修改日期"] = f"无记录（创建 {created}）"
    return out


DOC_EXTS = (".pdf", ".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic", ".bmp",
            ".tif", ".tiff")


def load_doc_file(path: str, tag: str = "") -> dict:
    """载入 PDF / 图片类文件（银行回单、盖章件）。

    这类文件不做逐笔解析：没有可比的交易行，只提取
      ① 文件属性（作者 / 修改者 / 修改时间），
      ② 正文文本里能识别到的户名 / 账号 / 开户行 / 起止日期，
    交由「真伪辨别」与「回单核验」两个模块处理。
    """
    ext = os.path.splitext(path)[1].lower()
    text = ""
    meta_out = {"文件作者": META_ABSENT, "最后修改者": META_ABSENT,
                "最后一次修改日期": META_ABSENT, "创建时间": META_ABSENT,
                "属性来源": META_ABSENT}
    if ext == ".pdf":
        try:
            import fitz
            doc = fitz.open(path)
            try:
                text = "\n".join(p.get_text("text") for p in doc)
                m = doc.metadata or {}
                meta_out["文件作者"] = (m.get("author") or m.get("creator") or "").strip() or META_ABSENT
                meta_out["最后修改者"] = (m.get("producer") or "").strip() or META_ABSENT
                try:
                    import auth_check as _ac
                    cd = _ac._parse_pdf_date(m.get("creationDate") or "")
                    md = _ac._parse_pdf_date(m.get("modDate") or "")
                except Exception:
                    cd = md = META_ABSENT
                meta_out["创建时间"] = cd
                meta_out["最后一次修改日期"] = md
                meta_out["属性来源"] = "PDF 文档属性（docProps 等价信息）"
            finally:
                doc.close()
        except Exception:
            text = ""

    flat = re.sub(r"[ \t]+", " ", text)
    own = {}
    acct = ""
    m = re.search(r"(?:账\s*号|卡\s*号|账户号)\s*[:：]?\s*([0-9Xx][0-9Xx \-]{7,28})", flat)
    if m:
        acct = re.sub(r"[ \-]", "", m.group(1))
    name = ""
    m = re.search(r"(?:户\s*名|账户名称|客户名称|收款人|付款人)\s*[:：]?\s*"
                  r"([^\s，,。;；\n]{2,40})", flat)
    if m:
        name = m.group(1).strip()
    bank = ""
    m = re.search(r"([一-龥]{2,24}?(?:银行|信用社|农商银行|信用联社))", flat)
    if m:
        bank = m.group(1)
    for key, val in (("账号", acct), ("户名", name), ("开户行", bank)):
        own[key] = {"值": val, "来源": "文件正文抽取" if val else "", "多值": []}

    ds = re.findall(r"(20\d{2})[-/年.](\d{1,2})[-/月.](\d{1,2})", flat)
    dates = []
    for y, mo, d in ds:
        try:
            dates.append(f"{int(y):04d}-{int(mo):02d}-{int(d):02d}")
        except Exception:
            continue

    # ---- 逐笔交易日期抽取（对账单类 PDF）----
    # 文件级日期冒充流水期间是常见错源：打印日期通常晚于最后一笔交易，跨年文件会把区间
    # 凭空拉长一年。对账单正文里每笔交易的日期是「独立成行的 8 位紧凑日期」（如 20250928），
    # 与「查询时间段 / 打印日期」的写法不同，据此把逐笔区间单独取出来。
    q_s = q_e = ""
    m = re.search(r"查询时间段[:：]?\s*(\d{4})[-/年.]?(\d{2})[-/月.]?(\d{2})"
                  r"\s*[-–—~至到]+\s*(\d{4})[-/年.]?(\d{2})[-/月.]?(\d{2})", flat)
    if m:
        q_s = f"{m.group(1)}{m.group(2)}{m.group(3)}"
        q_e = f"{m.group(4)}{m.group(5)}{m.group(6)}"
    print_date = ""
    m = re.search(r"打印日期[:：]?\s*(\d{4})[-/年.]?(\d{1,2})[-/月.]?(\d{1,2})", flat)
    if m:
        print_date = f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    txn_dates = []
    for ln in flat.splitlines():
        s = ln.strip()
        if not s:
            continue
        toks = re.findall(r"(?<!\d)(20\d{6})(?!\d)", s)
        if not toks:
            continue
        # 只有「日期独立成行」或「日期 + 时分秒」的行才算交易行，避免把 8 位流水号当日期
        if not (len(s) == 8 or re.search(r"\d{1,2}:\d{2}(:\d{2})?", s)):
            continue
        t = toks[0]
        if q_s and q_e and not (q_s <= t <= q_e):
            continue
        txn_dates.append(t)
    txn_start = min(txn_dates) if txn_dates else ""
    txn_end = max(txn_dates) if txn_dates else ""

    def _dash(s):
        return f"{s[:4]}-{s[4:6]}-{s[6:]}" if len(s) == 8 else s

    # 正文期间：剔除「打印日期」——它是文件生成时间，不是流水期间
    dates_wo = [d for d in dates if d != print_date] if print_date else dates
    doc_period = ""
    if dates_wo:
        doc_period = f"{min(dates_wo)}~{max(dates_wo)}"
    txn_period = f"{_dash(txn_start)}~{_dash(txn_end)}" if txn_start else ""
    query_period = f"{_dash(q_s)}~{_dash(q_e)}" if q_s else ""
    period_note = ""
    if txn_period:
        notes = []
        if query_period and query_period != txn_period:
            notes.append(f"表头查询时间段 {query_period} 与逐笔交易区间 {txn_period} 不一致"
                         f"（区间边界日可能无交易），以逐笔为准")
        if doc_period and doc_period != txn_period:
            notes.append(f"正文抽取期间 {doc_period} 与逐笔交易区间 {txn_period} 不一致，以逐笔为准")
        if not notes and print_date:
            notes.append(f"逐笔交易区间 {txn_period}（正文仅给出打印日期 {print_date}，无对账期间）")
        period_note = "；".join(notes)

    return {
        "path": os.path.abspath(path),
        "name": os.path.basename(path),
        "tag": tag,
        "meta": meta_out,
        "sheets": [],
        "records": [],
        "start": min(dates) if dates else "",
        "end": max(dates) if dates else "",
        "n": 0,
        "txn_start": txn_start,
        "txn_end": txn_end,
        "txn_rows_est": len(txn_dates),
        "query_period": query_period,
        "print_date": print_date,
        "period_note": period_note,
        "account": "",
        "account_src": "不适用（回单/文档类文件）",
        "own": own,
        "title": {"账号候选": [acct] if acct else [], "银行": bank,
                  "户名候选": [name] if name else [], "原文": ""},
        "header_block": {},
        "is_doc": True,
        "doc_kind": "PDF" if ext == ".pdf" else "照片",
    }


def load_file(path: str, tag: str = "") -> dict:
    """载入单个流水文件并归一化成统一记录列表。"""
    ext = os.path.splitext(path)[1].lower()
    if ext in DOC_EXTS:
        return load_doc_file(path, tag)
    frames = []
    header_blocks = {}
    sheet_names = []
    if ext in (".xlsx", ".xlsm", ".xls"):
        xl = pd.ExcelFile(path)
        sheet_names = list(xl.sheet_names)
        for sn in sheet_names:
            df = xl.parse(sn, dtype=object, header=None)
            if df is None or df.empty:
                continue
            df.columns = [f"__c{i}" for i in range(df.shape[1])]
            h = detect_header_row(df)
            hdr = [str(x).strip() for x in df.iloc[h].tolist()]
            # 重名列名会让 df[col] 返回 Series（读出乱码），这里改名去重
            seen = Counter()
            cols = []
            for cv in hdr:
                seen[cv] += 1
                cols.append(cv if seen[cv] == 1 else f"{cv}__{seen[cv]}")
            block = []
            for i in range(h):
                txt = " ".join(str(x).strip() for x in df.iloc[i].tolist()
                               if not (x is None or (isinstance(x, float) and math.isnan(x))))
                if txt.strip():
                    block.append(txt.strip())
            header_blocks[sn] = block
            df = df.iloc[h + 1:].copy()
            df.columns = cols
            df["__sheet"] = sn
            frames.append(df)
        if not frames:
            raise ValueError(f"{path} 没有可用数据行")
    else:
        df = read_any(path)
        df["__sheet"] = ""
        frames = [df]

    out_sheets = []
    all_records = []
    for df in frames:
        df.columns = [str(c).strip() for c in df.columns]
        # 丢掉整行全空的行 + 表头重复行
        df = df.dropna(how="all")
        if len(df) == 0:
            continue
        first = df.iloc[0]
        if all(str(first.get(c, "")).strip() in ("交易日期", "日期", "流水号") for c in df.columns if c in first.index):
            df = df.iloc[1:]
        colmap = build_colmap(df.columns)
        if "交易日期" not in colmap:
            continue
        sheet = str(df["__sheet"].iloc[0]) if "__sheet" in df.columns else ""
        recs = []
        for _, row in df.iterrows():
            g = lambda std: norm_cell(row[colmap[std]]) if std in colmap else EMPTY_MARK
            gid = lambda std: norm_id(row[colmap[std]]) if std in colmap else EMPTY_MARK
            rec = {
                "__sheet": sheet,
                "交易日期": norm_date(row[colmap["交易日期"]]),
                "交易时间": norm_time(row[colmap["交易时间"]]) if "交易时间" in colmap else "",
                "流水号": gid("流水号"),
                "对方户名": g("对方户名"),
                "对方账号": gid("对方账号"),
                "余额": g("余额"),
                "用途": g("用途"),
                "摘要": g("摘要"),
                "对方银行名称": g("对方银行名称"),
                "凭证": gid("凭证"),
                # 本方身份：仅用于「抬头/标题交叉校验」，不参与逐笔比对、不用于账户识别
                "本方账号": gid("本方账号"),
                "本方户名": g("本方户名"),
                "本方开户行": g("本方开户行"),
            }
            # 金额：优先直接用汇出/汇入两列
            if "汇出金额" in colmap or "汇入金额" in colmap:
                rec["汇出金额"] = g("汇出金额")
                rec["汇入金额"] = g("汇入金额")
            elif "交易金额" in colmap:
                amt = g("交易金额")
                flag = g("借贷标志")
                if flag in ("借", "付出", "转出", "支出", "付", "D", "d", "借方"):
                    rec["汇出金额"], rec["汇入金额"] = amt, ""
                else:
                    rec["汇出金额"], rec["汇入金额"] = "", amt
            else:
                rec["汇出金额"], rec["汇入金额"] = "", ""
            # 无"用途"但有"摘要"时，把摘要兼作用途参考（不参与比较的冗余）
            recs.append(rec)
        if recs:
            out_sheets.append({
                "sheet": sheet,
                "rows": len(recs),
                "start": min(r["交易日期"] for r in recs if r["交易日期"]),
                "end": max(r["交易日期"] for r in recs if r["交易日期"]),
                "colmap": colmap,
            })
            all_records.extend(recs)

    dates = [r["交易日期"] for r in all_records if r["交易日期"]]
    if not all_records:
        raise ValueError(f"{path} 未读到任何交易行")

    acc_hint = sheet_account_hint(path)
    sheet_acc = ""
    for s in out_sheets:
        m = re.search(r"(\d{3,})", s["sheet"])
        if m:
            sheet_acc = m.group(1)
            break

    # 本方身份（抬头信息）：只用于与互转识别结果交叉校验
    own = {}
    for std, key in (("本方账号", "账号"), ("本方户名", "户名"), ("本方开户行", "开户行")):
        vals = [r[std] for r in all_records if r.get(std)]
        own[key] = {"值": "", "来源": "", "多值": sorted(set(vals))}
        if vals:
            own[key] = {"值": Counter(vals).most_common(1)[0][0],
                        "来源": f"表头列:{std}", "多值": sorted(set(vals))}
    block_text = " ".join(sum(header_blocks.values(), []))
    for key, pats in HEADER_LABEL_PATTERNS.items():
        if own[key]["值"]:
            continue
        for pat in pats:
            m = re.search(pat, block_text)
            if m:
                own[key] = {"值": m.group(1).strip(), "来源": "抬头块", "多值": []}
                break

    title = extract_title_info(os.path.basename(path), [s["sheet"] for s in out_sheets])

    return {
        "path": os.path.abspath(path),
        "name": os.path.basename(path),
        "tag": tag,
        "meta": read_doc_props(path),
        "sheets": out_sheets,
        "records": all_records,
        "start": min(dates),
        "end": max(dates),
        "n": len(all_records),
        "account": sheet_acc or acc_hint,
        "account_src": "工作表名" if sheet_acc else ("文件名" if acc_hint else "未知"),
        "own": own,
        "title": title,
        "header_block": header_blocks,
    }


# ---------------------------------------------------------------- 账户身份识别（互转法）

# 银行名归一：别名 → 规范名（用于「抬头/标题」里的银行简称与派生开户行比对）
BANK_CANON = {
    "中国建设银行股份有限公司": "建设银行", "中国建设银行": "建设银行", "建设银行": "建设银行", "建行": "建设银行",
    "中国工商银行股份有限公司": "工商银行", "中国工商银行": "工商银行", "工商银行": "工商银行", "工行": "工商银行",
    "中国农业银行股份有限公司": "农业银行", "中国农业银行": "农业银行", "农业银行": "农业银行", "农行": "农业银行",
    "中国银行股份有限公司": "中国银行", "中国银行": "中国银行", "中行": "中国银行",
    "交通银行股份有限公司": "交通银行", "交通银行": "交通银行", "交行": "交通银行",
    "中国邮政储蓄银行股份有限公司": "邮政储蓄银行", "中国邮政储蓄银行": "邮政储蓄银行",
    "邮政储蓄银行": "邮政储蓄银行", "邮储银行": "邮政储蓄银行", "邮储": "邮政储蓄银行",
    "农村商业银行股份有限公司": "农村商业银行", "农村商业银行": "农村商业银行",
    "农商银行": "农村商业银行", "农商行": "农村商业银行",
    "农村信用合作社": "农村信用社", "农村信用社": "农村信用社", "信用社": "农村信用社",
    "招商银行股份有限公司": "招商银行", "招商银行": "招商银行", "招行": "招商银行",
    "宁波银行股份有限公司": "宁波银行", "宁波银行": "宁波银行",
    "上海浦东发展银行股份有限公司": "浦发银行", "上海浦东发展银行": "浦发银行", "浦发银行": "浦发银行",
    "兴业银行股份有限公司": "兴业银行", "兴业银行": "兴业银行", "兴业": "兴业银行",
    "中国民生银行股份有限公司": "民生银行", "中国民生银行": "民生银行", "民生银行": "民生银行",
    "平安银行股份有限公司": "平安银行", "平安银行": "平安银行",
    "杭州联合银行股份有限公司": "联合银行", "杭州联合银行": "联合银行", "联合银行": "联合银行",
    "湖州银行股份有限公司": "湖州银行", "湖州银行": "湖州银行",
}

# 抬头块里的标签写法（表头上方几行）
HEADER_LABEL_PATTERNS = {
    "户名": [r"(?:户\s*名|账户名称|客户名称|开户名称|单位名称)\s*[:：]\s*([^\s,，;；]+)"],
    "账号": [r"(?:账\s*号|卡\s*号|账户账号)\s*[:：]\s*([0-9][0-9\- ]{5,})"],
    "开户行": [r"(?:开户行|开户银行|开户机构|所属行)\s*[:：]\s*([^\s,，;；]+)"],
}

# 标题里的通用词（剔除后剩余部分才可能是账户名）
TITLE_NOISE = ["账户交易明细", "交易明细", "业务明细", "交易清单", "明细表", "明细", "流水",
               "对账单", "对帐单", "交易记录", "历史交易", "查询结果", "查询", "清单", "记录",
               "历史明细", "流水清单", "账户明细"]


def canon_bank(s: str) -> str:
    """银行名（含简称）→ 规范银行名；无法识别时返回空串。"""
    if not s:
        return ""
    for k in sorted(BANK_CANON, key=len, reverse=True):
        if k in s:
            return BANK_CANON[k]
    return ""


def branch_name(s: str) -> str:
    """从开户行全称里取出网点名（去银行/公司后缀），用于同名网点的精确比对。"""
    if not s:
        return ""
    for kw in ("支行营业部", "分理处", "营业部", "支行", "分行"):
        i = s.rfind(kw)
        if i > 0:
            pre = re.sub(r"[^\u4e00-\u9fa5]", "", s[max(0, i - 4):i])
            for suf in ("股份有限公司", "有限公司", "银行", "公司"):
                if pre.endswith(suf):
                    pre = pre[:-len(suf)]
            return pre + kw
    return ""


def norm_acct(s: str) -> str:
    """账号归一：只保留数字（账号是主键，不受金额格式化影响）。

    必须走 norm_id 而不是 norm_cell：norm_cell 会把 20 位账号补成
    '201000240046919.00'，再去掉非数字就变成 '20100024004691900'（凭空多两个 0）。
    """
    s = norm_id(s)
    d = re.sub(r"\D", "", s)
    return d if d else s


def norm_name(s: str) -> str:
    s = norm_cell(s)
    s = re.sub(r"\s+", "", s)
    return s.replace("（", "(").replace("）", ")")


def strip_co_suffix(s: str) -> str:
    for suf in ("股份有限公司", "有限责任公司", "有限公司", "集团有限公司", "集团", "公司"):
        if s.endswith(suf) and len(s) > len(suf):
            return s[:-len(suf)]
    return s


def name_match(a: str, b: str) -> bool:
    """户名是否指向同一主体（含/去公司后缀后相等）。"""
    a, b = norm_name(a), norm_name(b)
    if not a or not b:
        return False
    if a == b:
        return True
    if len(a) >= 4 and len(b) >= 4 and (a in b or b in a):
        return True
    sa, sb = strip_co_suffix(a), strip_co_suffix(b)
    return bool(sa) and sa == sb


def acct_match(derived: str, ref: str):
    """派生账号 vs 参考账号：True=一致 / False=不一致 / None=参考值不可用。

    参考值为短号（如表头 "6919账户交易明细" 里的 4 位尾号）时按尾号匹配。
    """
    d, r = norm_acct(derived), norm_acct(ref)
    if not d or not r:
        return None
    if d == r:
        return True
    if len(d) >= 8 and len(r) >= 8:
        return False
    if len(r) < len(d) and d.endswith(r):
        return True
    if len(d) < len(r) and r.endswith(d):
        return True
    return False


def strip_dates(s: str) -> str:
    """剔除日期串，避免把 2026.11.20 里的数字当成账号。"""
    s = re.sub(r"(?<!\d)\d{4}\s*[-./年]\s*\d{1,2}\s*[-./月]\s*\d{1,2}\s*日?", " ", s)
    s = re.sub(r"(?<!\d)\d{4}\s*[-./]\s*\d{1,2}\s*[-./]\s*\d{1,2}", " ", s)
    s = re.sub(r"(?<!\d)\d{8}(?!\d)", " ", s)
    s = re.sub(r"(?<!\d)\d{6}(?!\d)", " ", s)
    return s


def extract_title_info(name: str, sheets) -> dict:
    """从文件名 + 工作表名里抽「标题信息」：账号候选 / 银行 / 户名候选。

    标题信息只用于与互转识别结果交叉校验；某要素在标题里没有可参考的值时，
    视为「无参考值」，不算不一致。
    """
    text = os.path.splitext(name)[0] + " " + " ".join(sheets)
    clean = strip_dates(text)
    accts = [m.group(1) for m in re.finditer(r"(?<!\d)(\d{4,})(?!\d)", clean)]
    bank = ""
    for k in sorted(BANK_CANON, key=len, reverse=True):
        if k in clean:
            bank = k
            break
    tmp = clean
    for k in BANK_CANON:
        tmp = tmp.replace(k, " ")
    for w in TITLE_NOISE:
        tmp = tmp.replace(w, " ")
    tmp = re.sub(r"\d+", " ", tmp)
    tmp = re.sub(r"[()（）\[\]【】\s\-_·,，。.、]+", " ", tmp)
    names = [x for x in tmp.split(" ") if len(x) >= 4 and re.search(r"[\u4e00-\u9fa5]", x)
             and re.search(r"(公司|集团|有限|厂|中心|社|所|部|店)$", x)]
    return {"账号候选": accts, "银行": bank, "户名候选": names, "原文": text.strip()}


def _amt(x) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def _sec(t: str) -> int:
    m = re.match(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", t or "")
    if not m:
        return -1
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3) or 0)


def find_transfers(files, max_per_key=6):
    """跨文件互转配对。

    判定：X 的汇出记录与 Y 的汇入记录「同日期 + 同金额」→ 互转候选。
    自校验（关键防误判）：若被认领的账号出现在该文件自己的「对方账号」集合里，
    说明它其实是本行的普通对手方（同账户两个版本之间极易撞出同日同额），
    此类候选一律剔除。
    返回 [(i, j, x_rec, y_rec, strong)]：i 为出款文件、j 为收款文件。
    """
    idx_out, idx_in, cp_set = [], [], []
    for f in files:
        o, i = defaultdict(list), defaultdict(list)
        cps = set()
        for r in f["records"]:
            a = norm_acct(r["对方账号"])
            if a:
                cps.add(a)
            d = r["交易日期"]
            if not d:
                continue
            if _amt(r["汇出金额"]) > 0:
                o[(d, r["汇出金额"])].append(r)
            if _amt(r["汇入金额"]) > 0:
                i[(d, r["汇入金额"])].append(r)
        idx_out.append(o)
        idx_in.append(i)
        cp_set.append(cps)

    out = []
    n = len(files)
    for i in range(n):
        for j in range(n):
            if i == j:
                continue
            for k in set(idx_out[i]) & set(idx_in[j]):
                xs = idx_out[i][k][:max_per_key]
                ys = idx_in[j][k][:max_per_key]
                for x in xs:
                    a_j = norm_acct(x["对方账号"])            # 认领：j 的账号
                    if not a_j or a_j in cp_set[j]:
                        continue                              # 自校验不过 → 普通对手方
                    for y in ys:
                        a_i = norm_acct(y["对方账号"])        # 认领：i 的账号
                        if not a_i or a_i in cp_set[i]:
                            continue
                        strong = False
                        if x["交易时间"] and y["交易时间"]:
                            t1, t2 = _sec(x["交易时间"]), _sec(y["交易时间"])
                            strong = t1 >= 0 and t2 >= 0 and abs(t1 - t2) <= 600
                        out.append((i, j, x, y, strong))
    return out


def derive_identities(files, transfers=None):
    """用互转记录识别每个文件所属账户的「账户名 / 账号 / 开户行」。

    原理：A 账户转出 → B 账户转入，A 的记录里「对方账号/对方户名/对方开户行」
          就是 B 的三要素；B 的记录里对应是 A 的三要素。逐票累加后取多数。
    """
    transfers = find_transfers(files) if transfers is None else transfers
    votes = [defaultdict(lambda: {"票": 0, "强票": 0, "对手": Counter(), "名称": Counter(),
                                  "开户行": Counter(), "证据": []}) for _ in files]
    pair_claims = []
    for (i, j, x, y, strong) in transfers:
        for tgt, src, other in ((i, y, j), (j, x, i)):
            e = votes[tgt][norm_acct(src["对方账号"])]
            e["票"] += 1
            if strong:
                e["强票"] += 1
            e["对手"][other] += 1
            if src["对方户名"]:
                e["名称"][norm_name(src["对方户名"])] += 1
            if src["对方银行名称"]:
                e["开户行"][src["对方银行名称"]] += 1
            e["证据"].append({
                "对手文件": files[other]["name"], "日期": src["交易日期"],
                "时间": src["交易时间"], "金额": src["汇入金额"] or src["汇出金额"],
                "对方户名": src["对方户名"], "对方账号": src["对方账号"],
                "对方开户行": src["对方银行名称"],
            })
        pair_claims.append((i, j, norm_acct(y["对方账号"]), norm_acct(x["对方账号"]), strong))

    # 某账号作为「对方账号」出现在几个文件里 → 交叉支持度
    support = defaultdict(set)
    for k, f in enumerate(files):
        for r in f["records"]:
            a = norm_acct(r["对方账号"])
            if a:
                support[a].add(k)

    own_accts = {norm_acct(f["own"]["账号"]["值"]) for f in files if f["own"]["账号"]["值"]}
    ident = {}
    for k, f in enumerate(files):
        best_acc, best_e, best_score = "", None, ()
        for a, e in votes[k].items():
            if not a:
                continue
            score = (e["强票"] * 2 + e["票"], len(support.get(a, ())), len(e["对手"]))
            if score > best_score:
                best_acc, best_e, best_score = a, e, score
        info = {"账户名": "", "账号": "", "开户行": "", "票数": 0, "强票": 0,
                "置信": "未识别", "对手文件": [], "证据": [], "名称备选": [], "开户行备选": []}
        if best_e is not None and best_score[0] > 0:
            info["账号"] = best_acc
            info["票数"] = best_e["票"]
            info["强票"] = best_e["强票"]
            info["对手文件"] = [files[o]["name"] for o, _ in best_e["对手"].most_common()]
            info["证据"] = best_e["证据"]
            info["名称备选"] = [[n_, c_] for n_, c_ in best_e["名称"].most_common(3)]
            info["开户行备选"] = [[b_, c_] for b_, c_ in best_e["开户行"].most_common(3)]
            if best_e["名称"]:
                info["账户名"] = best_e["名称"].most_common(1)[0][0]
            if best_e["开户行"]:
                info["开户行"] = best_e["开户行"].most_common(1)[0][0]
            sup = len(support.get(best_acc, ()))
            if best_score[0] >= 2 and (sup >= 2 or best_acc in own_accts):
                info["置信"] = "高"
            elif best_score[0] >= 2:
                info["置信"] = "中"
            else:
                info["置信"] = "低"
        ident[k] = info

    # 闭环校验：互转双方各自识别出的账号是否互相印证
    closed = broken = 0
    for (i, j, ci, cj, _s) in pair_claims:
        wi = ident[i]["账号"]
        wj = ident[j]["账号"]
        if not wi or not wj:
            continue
        if wi == ci and wj == cj:
            closed += 1
        else:
            broken += 1
    meta = {"互转笔数": len(transfers), "闭环一致": closed, "闭环不符": broken}
    return ident, meta


def bank_match(derived: str, ref: str):
    """开户行比对：True=一致 / False=不一致 / None=参考值不可用。"""
    d, r = norm_cell(derived), norm_cell(ref)
    if not d or not r:
        return None
    cb1, cb2 = canon_bank(d), canon_bank(r)
    br1, br2 = branch_name(d), branch_name(r)
    if cb1 and cb2 and cb1 != cb2:
        return False
    if br1 and br2 and br1 != br2:
        return False
    if cb1 and cb2:
        return True
    if d in r or r in d:
        return True
    return None


def cross_validate(f: dict, ident: dict) -> dict:
    """把互转识别出的三要素与「抬头 / 标题」信息逐项比对。

    规则：
      1. 每一个要素收集全部可参考值（抬头块 + 文件名/工作表名标题）；
      2. 任一参考值与派生值冲突 → 该要素判「不一致」；
      3. 全部参考值都无法用于比对（没有抬头、标题不含该要素）→ 记「无参考值」，不算不一致。
    """
    items = []       # (要素, 派生值, 参考值汇总, 参考来源, 结论)
    own = f.get("own", {})
    title = f.get("title", {})

    def judge(element, derived, refs):
        """refs: [(来源, 参考值, 判定函数)] → (结论, 参考值汇总)"""
        used, bad, ok = [], [], False
        for src, val, fn in refs:
            v = fn(val)
            if v is None:
                continue
            used.append(f"{src}「{val}」")
            if v is False:
                bad.append(f"{src}「{val}」")
            elif v is True:
                ok = True
        if not used:
            return "无参考值", "—"
        if bad:
            return "不一致", "；".join(used) + f"（冲突：{'、'.join(bad)}）"
        return ("一致" if ok else "无参考值"), "；".join(used)

    # —— 账户名
    derived_name = ident.get("账户名", "")
    refs_name = []
    hn = own.get("户名", {}).get("值", "")
    if hn:
        refs_name.append((own.get("户名", {}).get("来源", "抬头"), hn, lambda v: name_match(derived_name, v)))
    for cand in title.get("户名候选", []):
        refs_name.append(("文件标题", cand, lambda v: name_match(derived_name, v)))
    st, txt = judge("账户名", derived_name, refs_name)
    items.append(("账户名", derived_name, txt, "抬头 / 文件标题", st))

    # —— 账号
    derived_acct = ident.get("账号", "")
    refs_acct = []
    ha = own.get("账号", {}).get("值", "")
    if ha:
        refs_acct.append((own.get("账号", {}).get("来源", "抬头"), ha,
                          lambda v: acct_match(derived_acct, v)))
    for cand in title.get("账号候选", []):
        refs_acct.append(("文件标题", cand, lambda v: acct_match(derived_acct, v)))
    st, txt = judge("账号", derived_acct, refs_acct)
    items.append(("账号", derived_acct, txt, "抬头 / 文件标题", st))

    # —— 开户行
    derived_bank = ident.get("开户行", "")
    refs_bank = []
    hb = own.get("开户行", {}).get("值", "")
    if hb:
        refs_bank.append((own.get("开户行", {}).get("来源", "抬头"), hb,
                          lambda v: bank_match(derived_bank, v)))
    tb = title.get("银行", "")
    if tb:
        refs_bank.append(("文件标题", tb, lambda v: bank_match(derived_bank, v)))
    st, txt = judge("开户行", derived_bank, refs_bank)
    items.append(("开户行", derived_bank, txt, "抬头 / 文件标题", st))

    bad = [it for it in items if it[4] == "不一致"]
    if bad:
        status = "不一致"
    elif any(it[4] == "一致" for it in items):
        status = "一致"
    else:
        status = "无参考值"
    detail = "；".join(f"{e}：派生「{d}」与 {v} 冲突"
                       for e, d, v, _src, _st in bad)
    return {"状态": status, "明细": items, "不一致项": bad, "提示": detail}


# ---------------------------------------------------------------- 匹配

def full_sig(r: dict) -> str:
    return "|".join([
        r["交易日期"], r["交易时间"], r["对方户名"], r["对方账号"],
        r["汇出金额"], r["汇入金额"], r["余额"], r["用途"], r["摘要"],
        r["对方银行名称"], r["凭证"], r["流水号"],
    ])


def tier_a(r):  # 日期+时间+对方账号+金额
    return "|".join([r["交易日期"], r["交易时间"], r["对方账号"], r["汇出金额"], r["汇入金额"]])


def tier_b(r):  # 日期+对方账号+金额（容忍时间戳漂移）
    return "|".join([r["交易日期"], r["对方账号"], r["汇出金额"], r["汇入金额"]])


def tier_c(r):  # 日期+金额（容忍对方账号差异）
    return "|".join([r["交易日期"], r["汇出金额"], r["汇入金额"], r["交易时间"]])


def tier_d(r):  # 日期+金额绝对值+时间（金额方向可能记反）
    amt = r["汇出金额"] or r["汇入金额"]
    return "|".join([r["交易日期"], r["交易时间"], amt])


def tier_e(r):  # 日期+时间+对方账号+对方户名（忽略金额）：金额被改时仍能认出"同一笔"
    return "|".join([r["交易日期"], r["交易时间"], r["对方账号"], r["对方户名"]])


def match_tier(ra, rb, keyfn):
    """在剩余集合上按 keyfn 贪心配对。返回 (pairs, rem_a, rem_b)。

    组内按 full_sig 排序，保证完全相同的行先配对，差异行留到最后被标出来。
    """
    ga, gb = defaultdict(list), defaultdict(list)
    for r in ra:
        ga[keyfn(r)].append(r)
    for r in rb:
        gb[keyfn(r)].append(r)
    pairs, used_a, used_b = [], set(), set()
    for k in ga:
        if k not in gb:
            continue
        la = sorted(ga[k], key=full_sig)
        lb = sorted(gb[k], key=full_sig)
        for i in range(min(len(la), len(lb))):
            pairs.append((la[i], lb[i], k))
            used_a.add(id(la[i]))
            used_b.add(id(lb[i]))
    rem_a = [r for r in ra if id(r) not in used_a]
    rem_b = [r for r in rb if id(r) not in used_b]
    return pairs, rem_a, rem_b


def compare_pair(a_records, b_records, ov_start, ov_end):
    """比较同一账户两文件在重叠时段内的每一笔交易。"""
    A = [r for r in a_records if ov_start <= r["交易日期"] <= ov_end]
    B = [r for r in b_records if ov_start <= r["交易日期"] <= ov_end]

    pairs, rem_a, rem_b = [], list(A), list(B)
    tiers = [("A 日期+时间+账号+金额", tier_a),
             ("B 日期+账号+金额", tier_b),
             ("C 日期+金额+时间", tier_c),
             ("D 日期+时间+金额绝对值", tier_d),
             ("E 日期+时间+账号+户名(忽略金额)", tier_e)]
    tier_used = Counter()
    for label, fn in tiers:
        p, rem_a, rem_b = match_tier(rem_a, rem_b, fn)
        for x in p:
            pairs.append((x[0], x[1], label))
        tier_used[label] = len(p)
        if not rem_a and not rem_b:
            break

    diffs = []
    field_diffs = []
    for ra, rb, tier in pairs:
        field_diffs_fields = []
        for std, _ in COMPARE_FIELDS:
            if ra.get(std, "") != rb.get(std, ""):
                field_diffs_fields.append((std, ra.get(std, ""), rb.get(std, "")))
        if field_diffs_fields:
            field_diffs.append({"type": "字段不一致", "a": ra, "b": rb,
                                "fields": field_diffs_fields, "tier": tier})
    # 单边缺失：一份文件有、另一份没有 → 判「缺失」，**不计入一致性分母**
    # （常见成因：对方分次下载后手工合并，漏了几行，属异常但非造假）
    miss_a = [{"type": "缺失（A有B无）", "a": r, "b": None, "fields": [], "tier": "-"}
              for r in rem_a]
    miss_b = [{"type": "缺失（B有A无）", "a": None, "b": r, "fields": [], "tier": "-"}
              for r in rem_b]
    diffs = field_diffs + miss_a + miss_b

    base = max(len(A), len(B))
    matched = len(pairs)
    n_field = len(field_diffs)
    n_missing = len(miss_a) + len(miss_b)
    # 一致性只衡量「两份文件都能对上号」的那些交易里字段完全一致的比例；
    # 单边缺失不拉低该比例（缺失是完整性问题，不是真伪问题）
    consistent = matched - n_field
    rate = (consistent / matched * 100.0) if matched else None
    return {
        "n_a": len(A), "n_b": len(B), "base": base,
        "matched": matched, "consistent": consistent,
        "inconsistent": n_field, "missing": n_missing,
        "missing_a": len(miss_a), "missing_b": len(miss_b),
        "rate": rate,
        "tier_used": dict(tier_used),
        "diffs": diffs,
    }


# ---------------------------------------------------------------- 分组与配对

def group_by_account(files, account_map=None, ident=None):
    """按账户分组。

    分组优先级（互转识别出的账户最可靠）：
      1. --account-map 人工指定
      2. 互转记录识别出的账号（忽略文件名与表头位置的账号线索）
      3. 工作表名 / 文件名里的账号线索（仅无线索时兜底）
    """
    account_map = account_map or {}
    ident = ident or {}
    groups = defaultdict(list)
    for k, f in enumerate(files):
        f["__fid"] = k
        key, src = "", ""
        if f["name"] in account_map or f["path"] in account_map:
            key = account_map.get(f["name"]) or account_map.get(f["path"])
            src = "人工指定"
        else:
            d = ident.get(k) or {}
            if d.get("账号"):
                key = d["账号"]
                src = "互转记录"
            elif f["account"]:
                key = f["account"]
                src = f["account_src"]
            else:
                key = "未识别账户"
                src = "未识别"
        f["group"] = key
        f["group_src"] = src
        f["identified"] = bool(key) and key != "未识别账户"
        # 回单/文档类不是「账户流水」，不进账户分组，避免两份回单被当成流水做逐笔比对
        if not f.get("is_doc"):
            groups[key].append(f)
    return groups


def build_pairs(groups, allow_unknown_pairing=True):
    """同账户内两两配对。

    规则：
      1. 同账户 ≥2 份文件 → 选覆盖区间最长的作基准，其余与它比。
      2. 账户标识识别不出（工作表名和文件名都没有账号）时的兜底：
         2a. 先与同样识别不出的、区间重叠的文件配对；
         2b. 仍剩孤立的，再与「所属分组只有 1 份文件」的已知账户组配对
             （不在多文件账户里瞎猜，避免把不同账户混为一谈）。
         兜底配对的账户列标注为「未识别(按区间重叠推断)」，须人工确认是否同账户。
    """
    pairs = []
    for acc, fs in groups.items():
        # 未识别文件不共用「同账户」语义：只走 2a 的逐对重叠配对，
        # 否则一个公共桶会被当成同一账户、按「基准 vs 全部」铺开，产生重复比对行
        if acc == "未识别账户" or len(fs) < 2:
            continue
        base = max(fs, key=lambda f: (f["end"] >= f["start"], f["n"]))
        for f in fs:
            if f is base:
                continue
            pairs.append((base, f))

    if not allow_unknown_pairing:
        return pairs

    def overlap(f1, f2):
        return max(f1["start"], f2["start"]) <= min(f1["end"], f2["end"])

    all_files = [f for fs in groups.values() for f in fs]
    unknown = [f for f in all_files if not f.get("identified")]
    # 已进入上方「同账户」配对的文件不再重复配对，避免同一对出现两次
    used = {id(x) for pr in pairs for x in pr}

    # 2a 未识别 ↔ 未识别
    for i, fa in enumerate(unknown):
        if id(fa) in used:
            continue
        for fb in unknown[i + 1:]:
            if id(fb) in used or not overlap(fa, fb):
                continue
            fa["group"] = fb["group"] = "未识别(按区间重叠推断)"
            base = fa if (fa["n"], fa["end"]) >= (fb["n"], fb["end"]) else fb
            other = fb if base is fa else fa
            pairs.append((base, other))
            used.update({id(base), id(other)})
            break

    # 2b 仍未配对的未识别文件 ↔ 单文件已知账户组
    for fa in unknown:
        if id(fa) in used:
            continue
        cands = [g for g in all_files
                 if id(g) not in used and g.get("identified")
                 and len(groups[g["group"]]) == 1 and overlap(fa, g)]
        if len(cands) == 1:
            g = cands[0]
            fa["group"] = g["group"] = "未识别(按区间重叠推断)"
            base = fa if (fa["n"], fa["end"]) >= (g["n"], g["end"]) else g
            other = g if base is fa else fa
            pairs.append((base, other))
            used.update({id(base), id(other)})
    return pairs



def build_pairs_chain(groups, allow_unknown_pairing=True):
    """同账户内「相邻两份文件」成对：只有期间确有重叠才成对，逐对连续。

    与 build_pairs 的差别：不拿覆盖最长的文件当基准去比全部文件，而是按交易
    起始日排序后只比相邻两份。一个账户 4 份文件 A/B/C/D，A-B 重叠、B-C 重叠、
    C-D 不重叠 → 只产生 A-B、B-C 两行，C-D 不体现。
    """
    pairs = []
    for acc, fs in groups.items():
        if acc == "未识别账户" or len(fs) < 2:
            continue
        s_ = sorted(fs, key=lambda f: (f["start"], f["end"], -f["n"]))
        used = set()
        for i in range(len(s_) - 1):
            a, b = s_[i], s_[i + 1]
            if max(a["start"], b["start"]) <= min(a["end"], b["end"]):
                pairs.append((a, b))
                used.update({id(a), id(b)})
        # 相邻比对未覆盖到的文件：就近与一份重叠文件补一对（不跨账户）
        for f in s_:
            if id(f) in used:
                continue
            best = None
            for g in s_:
                if g is f or id(g) in used:
                    continue
                if max(f["start"], g["start"]) <= min(f["end"], g["end"]):
                    d = abs((f["start"] - g["start"]).days)
                    if best is None or d < best[0]:
                        best = (d, g)
            if best:
                pair = sorted([f, best[1]], key=lambda x: (x["start"], x["end"]))
                pairs.append((pair[0], pair[1]))
                used.update({id(f), id(best[1])})

    if not allow_unknown_pairing:
        return pairs

    def overlap(f1, f2):
        return max(f1["start"], f2["start"]) <= min(f1["end"], f2["end"])

    all_files = [f for fs in groups.values() for f in fs]
    unknown = [f for f in all_files if not f.get("identified")]
    used2 = {id(x) for pr in pairs for x in pr}

    for i, fa in enumerate(unknown):
        if id(fa) in used2:
            continue
        for fb in unknown[i + 1:]:
            if id(fb) in used2 or not overlap(fa, fb):
                continue
            fa["group"] = fb["group"] = "未识别(按区间重叠推断)"
            base = fa if (fa["n"], fa["end"]) >= (fb["n"], fb["end"]) else fb
            other = fb if base is fa else fa
            pairs.append((base, other))
            used2.update({id(base), id(other)})
            break

    for fa in unknown:
        if id(fa) in used2:
            continue
        cands = [g for g in all_files
                 if id(g) not in used2 and g.get("identified")
                 and len(groups[g["group"]]) == 1 and overlap(fa, g)]
        if len(cands) == 1:
            g = cands[0]
            fa["group"] = g["group"] = "未识别(按区间重叠推断)"
            base = fa if (fa["n"], fa["end"]) >= (g["n"], g["end"]) else g
            other = g if base is fa else fa
            pairs.append((base, other))
            used2.update({id(base), id(other)})
    return pairs


# ---------------------------------------------------------------- 报告

def lib_permission(owner_user, owner_tenant, cur_user, cur_tenant):
    """资料库权限三级判定（同一用户可直接给 / 同租户需征询 / 跨租户不代劳）。"""
    try:
        import library as lib_mod
        return lib_mod.permission_level(owner_user or "", owner_tenant or "",
                                        cur_user or "", cur_tenant or "")
    except Exception:
        return "归属不明-需人工确认"


def write_report_full(path, summary, files, pairs_result, tags_note="",
                auth_res=None, receipt_res=None):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter
    import math

    wb = Workbook()

    HDR_FILL = PatternFill("solid", fgColor="1F4E79")
    HDR_FONT = Font(color="FFFFFF", bold=True, size=10)
    TITLE_FONT = Font(bold=True, size=13, color="1F4E79")
    BOLD_FONT = Font(bold=True, size=10, color="1F4E79")
    SUB_FONT = Font(size=9, color="808080")
    THIN = Side(style="thin", color="BFBFBF")
    BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
    OK_FILL = PatternFill("solid", fgColor="E2EFDA")
    BAD_FILL = PatternFill("solid", fgColor="FCE4E4")
    WARN_FILL = PatternFill("solid", fgColor="FFF2CC")
    # 橙色：单边缺失（非造假，但属异常形态）——与「字段不一致」的红底区分开
    ORANGE_FILL = PatternFill("solid", fgColor="FCE4D6")
    ORANGE_FONT = Font(bold=True, color="C55A11")
    MONEY = "#,##0.00"
    PCT = "0.00%"
    INT = "#,##0"

    # ================= 列宽 / 行高工具（与 aily-xlsx layout-check 同一套公式） =================
    def dwidth(s):
        """显示宽度：中文/全角按 2，其余按 1。"""
        return sum(2 if ord(ch) > 0x2E7F else 1 for ch in str(s))

    def disp_text(cell):
        """按 Excel 实际显示形态还原文本（数值带千位分隔、百分比带 %）。"""
        v = cell.value
        if v is None:
            return ""
        if isinstance(v, bool):
            return str(v)
        if isinstance(v, (int, float)):
            if "%" in (cell.number_format or ""):
                return f"{v * 100:.2f}%"
            return f"{v:,.2f}"
        return str(v)

    def need_width(cell):
        raw = dwidth(disp_text(cell))
        size = cell.font.size or 11.0
        scale = size / 11.0 * (1.15 if cell.font.bold else 1.0)
        return raw * scale + 2

    def style_header(ws, row, ncol):
        for c in range(1, ncol + 1):
            cell = ws.cell(row=row, column=c)
            cell.fill = HDR_FILL
            cell.font = HDR_FONT
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = BORDER

    def put_title(ws, ncol, title, subtitle):
        """第 1 行大标题、第 2 行副标题，均横向合并（合并行不计入列宽计算）。"""
        ws.cell(row=1, column=1, value=title)
        ws.cell(row=1, column=1).font = TITLE_FONT
        ws.cell(row=1, column=1).alignment = Alignment(horizontal="center", vertical="center")
        ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=ncol)
        ws.row_dimensions[1].height = 30
        ws.cell(row=2, column=1, value=subtitle)
        ws.cell(row=2, column=1).font = SUB_FONT
        # 副标题跨整表宽度合并：必须开 wrap（否则被判为单列溢出）+ 按合并宽度实算行高
        ws.cell(row=2, column=1).alignment = Alignment(
            horizontal="left", vertical="center", wrap_text=True)
        ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=ncol)

    def finish(ws, header_row, last_row, wrap_cols=(), wrap_widths=None, min_w=9):
        """wrap_cols 内的列走换行（换行单元格豁免列宽溢出判定），其余列按内容自适应宽度；
        换行列的行高按折行数显式设置（openpyxl 不会自动调整行高）。"""
        wrap_widths = wrap_widths or {}
        wrap_cols = list(wrap_cols)
        for c in range(1, ws.max_column + 1):
            if c in wrap_cols:
                ws.column_dimensions[get_column_letter(c)].width = wrap_widths.get(c, 24)
                continue
            need = 0.0
            for r in range(header_row, last_row + 1):
                cell = ws.cell(row=r, column=c)
                if cell.value is None:
                    continue
                need = max(need, need_width(cell))
            ws.column_dimensions[get_column_letter(c)].width = max(min_w, need)
        for c in wrap_cols:
            for r in range(header_row, last_row + 1):
                cell = ws.cell(row=r, column=c)
                cell.alignment = Alignment(wrap_text=True, vertical="center")
        # 行高：同表数据区统一高度（避免行高跳变），确有超长内容再单独加高
        # 注意：文本里的显式换行（\n）也要各算各的折行数，否则多行证据类文本会被压扁溢出
        need_lines = {}
        for r in range(header_row, last_row + 1):
            lines = 1
            for c in wrap_cols:
                txt = disp_text(ws.cell(row=r, column=c))
                if not txt:
                    continue
                # 有效每行容量：列宽（字符数）打折——中英混排、字号与渲染器差异会让
                # 实际可容纳的显示宽度明显小于列宽，按满宽估算会低估折行数、多行文本溢出行外
                avail = max(4, int(wrap_widths.get(c, 24) * 0.85))
                seg_lines = sum(max(1, int(math.ceil(dwidth(seg) / avail)))
                                for seg in txt.split("\n"))
                lines = max(lines, seg_lines, int(math.ceil(dwidth(txt) / avail)))
            need_lines[r] = lines
        # 逐行按自身折行数定高：同一表内按最大行数统一会给短文本行撑出大片空白，
        # 长表（如口径说明）还会把页数成倍放大
        for r, lines in need_lines.items():
            ws.row_dimensions[r].height = max(18, min(lines, 24) * 15 + 6)

    def fit_subtitle(ws, ncol, row=2):
        """副标题行高按其所在合并区的实际总宽度实算（合并行不参与列宽计算，
        不显式设高会让长副标题被压成一行并裁切/溢出到表头）。须在 finish() 之后调用。"""
        total = sum((ws.column_dimensions[get_column_letter(c)].width or 9.0)
                    for c in range(1, ncol + 1))
        txt = disp_text(ws.cell(row=row, column=1))
        avail = max(20.0, total - 2.0)
        lines = max(1, int(math.ceil(dwidth(txt) / avail)))
        ws.row_dimensions[row].height = max(18, lines * 13 + 5)

    # ================= Sheet 1 核对结论（上：识别与真伪辨别 / 下：比对一致性） =================
    ws = wb.active
    ws.title = "核对结论"
    n1 = 10

    def ident_cols(f):
        """前 3 列：互转识别出的账户名 / 账号 / 开户行。
        回单/文档类没有逐笔交易可做互转识别，改用文件正文抽取值。"""
        d = f.get("ident") or {}
        if d.get("账户名") or d.get("账号") or d.get("开户行"):
            return [d.get("账户名") or "未识别（无互转记录）",
                    d.get("账号") or "未识别（无互转记录）",
                    d.get("开户行") or "未识别（无互转记录）"]
        own = f.get("own") or {}
        if f.get("is_doc"):
            out = []
            for k in ("户名", "账号", "开户行"):
                v = (own.get(k) or {}).get("值") or ""
                out.append(v if v else "未取得（文档正文未提供）")
            return out
        return ["未识别（无互转记录）", "未识别（无互转记录）", "未识别（无互转记录）"]

    def meta_cols(f):
        """文件作者 / 最后修改者 / 最后一次修改日期（取该文件内嵌文档属性）。"""
        m = f.get("meta") or {}
        return [m.get("文件作者") or META_ABSENT,
                m.get("最后修改者") or META_ABSENT,
                m.get("最后一次修改日期") or META_ABSENT]

    def valid_text(fs):
        """把参与比对的所有文件的抬头/标题交叉校验结论合成一句。"""
        bad, ok, none = [], 0, 0
        for f in fs:
            v = f.get("valid") or {}
            st = v.get("状态", "无参考值")
            if st == "不一致":
                bad.append(f"{f['name']}：{v.get('提示', '')}")
            elif st == "一致":
                ok += 1
            else:
                none += 1
        if bad:
            return "不一致：" + "；".join(bad)
        if ok:
            return "一致（抬头/标题与互转识别结果相符）"
        return "无参考值（抬头/标题未提供可比对信息）"

    def band(ws_, row, text):
        """分区带：整行合并、蓝色底、白色粗体。"""
        c = ws_.cell(row=row, column=1, value=text)
        c.font = Font(bold=True, size=11, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="2E75B6")
        c.alignment = Alignment(horizontal="left", vertical="center")
        ws_.merge_cells(start_row=row, start_column=1, end_row=row, end_column=n1)
        ws_.row_dimensions[row].height = 22

    put_title(ws, n1, "银行流水回单核验报告",
              tags_note or "上表＝流水识别与真伪辨别（文件级）；下表＝流水比对一致性（账户级）。"
                           "账户三要素由跨文件互转记录识别，不采信文件名与抬头位置的账号线索")

    # ---------------- 上表：一、流水识别与真伪辨别（文件级） ----------------
    # 列布局（v1.0.6 起）：
    #   · 原「文件类别 / 公式检查（表格类） / 属性与印章检查（PDF类） / 账户关联度」四列已删除，
    #     其中的异常信息并入「真实度评级与异常说明」单元格 —— 只在该文件确有异常时展开，
    #     无异常时该格只留评级本身（不再为「不适用 / 通过」之类占位单独占列）
    #   · 「流水核验路径」列仅在本批含 PDF 文件时出现，且只填 PDF 行的官方验真入口
    #   · 「资料库同源样本对比」列仅在本批存在真实度中等偏低（一般/存疑）的文件时出现
    HDR_A_BASE = ["文件名", "账户名", "账号", "开户行", "文件作者", "最后修改者",
                  "最后一次修改日期", "真实度评级与异常说明"]
    LOW_AUTH = ("一般", "存疑")   # 真实度「中等偏低」的档位

    def is_pdf_file(f):
        return str(f.get("path") or "").lower().endswith(".pdf")

    def rating_cell(au):
        """真实度评级 + 异常说明：公式 / 印章 / 账户关联度 / 转表件提示并入同一单元格。"""
        base = au.get("评级", "—")
        notes = []
        if au.get("公式信号"):
            notes.append(au["公式信号"])
        notes.extend(au.get("印章信号") or [])
        if au.get("转表提示"):
            notes.append(au["转表提示"])
        notes.extend(au.get("关联信号") or [])
        return base + ("\n" + "\n".join(notes) if notes else "")

    has_pdf = any(is_pdf_file(f) for f in files)
    has_low_auth = any((f.get("auth") or {}).get("等级", "") in LOW_AUTH for f in files)
    hdr_a = list(HDR_A_BASE)
    if has_pdf:
        hdr_a.append("流水核验路径")
    if has_low_auth:
        hdr_a.append("资料库同源样本对比")
    col_path = HDR_A_BASE.index("真实度评级与异常说明") + 2 if has_pdf else None
    col_lib = len(hdr_a) if has_low_auth else None
    band(ws, 3, "一、流水识别与真伪辨别（文件级）")
    for i, h in enumerate(hdr_a, 1):
        ws.cell(row=4, column=i, value=h)
    style_header(ws, 4, n1)
    ws.row_dimensions[4].height = 26

    for f in files:
        au = f.get("auth") or {}
        row = [f["name"]] + ident_cols(f) + meta_cols(f) + [rating_cell(au)]
        if has_pdf:
            row.append((au.get("核验路径") or "—") if is_pdf_file(f) else "—")
        if has_low_auth:
            row.append((au.get("库对比") or "—")
                       if au.get("等级") in LOW_AUTH else "—")
        ws.append(row)
    band2_row = ws.max_row + 2

    # ---------------- 下表：二、流水比对一致性（账户级） ----------------
    hdr_b = ["账户名", "账号", "基准文件", "比对文件", "重叠时段起", "重叠时段止",
             "比对笔数", "一致性", "核对结论", "备注"]

    def concl_of(res):
        """核对结论文案：字段不一致用「X 处字段不一致」，单边缺失用「X 处【缺失】」。"""
        parts = []
        if res["inconsistent"]:
            parts.append(f"{res['inconsistent']} 处字段不一致")
        if res["missing"]:
            parts.append(f"{res['missing']} 处【缺失】")
        return "一致" if not parts else "，".join(parts)

    def note_of(res):
        n = []
        if res["missing"]:
            n.append(f"缺失 {res['missing']} 处（A有B无 {res['missing_a']} / B有A无 {res['missing_b']}）："
                     "多因分次下载后手工合并遗漏，非造假定性；按橙色标注，不计入一致性分母")
        if res["inconsistent"]:
            n.append(f"字段不一致 {res['inconsistent']} 处：同一笔交易字段取值不同，按红色标注")
        if not n:
            n.append("重叠时段内逐笔比对字段全部一致")
        if not res["matched"]:
            n.append("无重叠交易可比对，一致性不适用")
        return "；".join(n)

    band(ws, band2_row, "二、流水比对一致性（账户级）")
    hdr2_row = band2_row + 1
    for i, h in enumerate(hdr_b, 1):
        ws.cell(row=hdr2_row, column=i, value=h)
    style_header(ws, hdr2_row, n1)
    ws.row_dimensions[hdr2_row].height = 26

    pair_rows = []
    for p in pairs_result:
        a, b, res = p["a"], p["b"], p["res"]
        vtxt = valid_text([a, b])
        concl = concl_of(res)
        if vtxt.startswith("不一致"):
            concl = "⚠【账户信息与抬头/标题不一致】；" + concl
        rate = res["rate"]
        note = note_of(res)
        if vtxt.startswith("无参考值"):
            note = "身份信息核对无参考值（抬头/标题未提供可比对信息）；" + note
        ws.append(ident_cols(a)[:2]
                  + [a["name"], b["name"], fmt_date(res["start"]), fmt_date(res["end"]),
                     res["n_b"],
                     (rate / 100.0 if rate is not None else "无重叠交易可比对"),
                     concl, note])
        r = ws.max_row
        pair_rows.append(r)
        ws.cell(row=r, column=7).number_format = INT
        if rate is not None:
            ws.cell(row=r, column=8).number_format = PCT

    # 没有可比对对象的文件也要在结论页留痕，避免「静默漏掉」
    paired_ids = set()
    unpaired_rows = []
    for p in pairs_result:
        paired_ids.add(id(p["a"]))
        paired_ids.add(id(p["b"]))
    for f in files:
        if id(f) in paired_ids:
            continue
        if f.get("is_doc"):
            # 回单/文档类不做逐笔比对，其核验结论在「回单核验」页与上表「真伪辨别」列
            continue
        vtxt = valid_text([f])
        concl = "无可比对对象（同账户仅此一份文件 / 无重叠时段）"
        if vtxt.startswith("不一致"):
            concl = "⚠【账户信息与抬头/标题不一致】；" + concl
        note = "同账户仅此一份文件或与其它文件无重叠时段，无法做一致性比对"
        if vtxt.startswith("无参考值"):
            note = "身份信息核对无参考值（抬头/标题未提供可比对信息）；" + note
        ws.append(ident_cols(f)[:2]
                  + [f["name"], "—", "—", "—", "—",
                     "无重叠交易可比对", concl, note])
        unpaired_rows.append(ws.max_row)

    last_row = ws.max_row
    finish(ws, 4, last_row, wrap_cols=list(range(1, n1 + 1)),
           wrap_widths={1: 30, 2: 26, 3: 28, 4: 28, 5: 18, 6: 18, 7: 18, 8: 22,
                        9: 46, 10: 44})
    fit_subtitle(ws, n1)

    # ---------------- 色标 / 对齐（finish 之后统一处理，避免被覆盖） ----------------
    LEFT_COLS = (1, 3, 4, 9, 10)
    # 上表左对齐列：文件级信息多为长文本（左对齐更好读），与下表的数字列对齐规则分开
    UPPER_LEFT = tuple(sorted({1, 2, 3, 4, 5, 6, 8, 9} | ({col_lib} if col_lib else set())))
    for r in range(4, last_row + 1):
        left = UPPER_LEFT if r <= band2_row - 2 else LEFT_COLS
        for c in range(1, n1 + 1):
            cell = ws.cell(row=r, column=c)
            cell.border = BORDER
            cell.alignment = Alignment(
                horizontal="left" if c in left else "center",
                vertical="center", wrap_text=True)

    # 上表（文件级）色标：行号 5 .. band2_row-2
    for r in range(5, band2_row - 1):
        f = files[r - 5]
        au = f.get("auth") or {}
        # 「真实度评级与异常说明」列：异常优先于评级取色（红=高/中异常、黄=低/提示、
        # 无异常时才按评级取红/橙/绿）
        notes = []
        if au.get("公式信号"):
            notes.append(au["公式信号"])
        notes.extend(au.get("印章信号") or [])
        if au.get("转表提示"):
            notes.append(au["转表提示"])
        notes.extend(au.get("关联信号") or [])
        sev = ""
        for tag in ("【高】", "【中】", "【低】", "【提示】"):
            if any(s.startswith(tag) for s in notes):
                sev = tag
                break
        cell = ws.cell(row=r, column=8)
        grade = au.get("等级", "")
        if sev in ("【高】", "【中】"):
            cell.fill = BAD_FILL
            cell.font = Font(bold=True, color="C00000")
        elif sev in ("【低】", "【提示】"):
            cell.fill = WARN_FILL
        elif grade == "存疑":
            cell.fill = BAD_FILL
            cell.font = Font(bold=True, color="C00000")
        elif grade == "一般":
            cell.fill = ORANGE_FILL
            cell.font = ORANGE_FONT
        elif grade == "高可信":
            cell.fill = OK_FILL
        if col_path and is_pdf_file(f) and not au.get("核验路径"):
            ws.cell(row=r, column=col_path).fill = WARN_FILL
        if col_lib and au.get("库差异"):
            ws.cell(row=r, column=col_lib).fill = ORANGE_FILL
            ws.cell(row=r, column=col_lib).font = ORANGE_FONT

    # 下表（账户级）色标：一致性（8 列）与核对结论（9 列）
    for p, r in zip(pairs_result, pair_rows):
        res = p["res"]
        if res["inconsistent"]:
            ws.cell(row=r, column=8).fill = BAD_FILL
            ws.cell(row=r, column=8).font = Font(bold=True, color="C00000")
            ws.cell(row=r, column=9).fill = BAD_FILL
            ws.cell(row=r, column=9).font = Font(bold=True, color="C00000")
        elif res["missing"]:
            ws.cell(row=r, column=8).fill = ORANGE_FILL
            ws.cell(row=r, column=8).font = ORANGE_FONT
            ws.cell(row=r, column=9).fill = ORANGE_FILL
            ws.cell(row=r, column=9).font = ORANGE_FONT
        else:
            ws.cell(row=r, column=8).fill = OK_FILL
            ws.cell(row=r, column=8).font = Font(bold=True, color="375623")
            ws.cell(row=r, column=9).fill = OK_FILL
        # 账户信息与抬头/标题不一致 → 异常已并入结论文案（⚠ 前缀），结论格红底加粗
        c9 = str(ws.cell(row=r, column=9).value or "")
        if c9.startswith("⚠"):
            ws.cell(row=r, column=9).fill = BAD_FILL
            ws.cell(row=r, column=9).font = Font(bold=True, color="C00000")
    # 无可比对对象的行：结论格标黄提示（无重叠时段，不是一致性结论）
    for r in unpaired_rows:
        ws.cell(row=r, column=9).fill = WARN_FILL
        if str(ws.cell(row=r, column=9).value or "").startswith("⚠"):
            ws.cell(row=r, column=9).fill = BAD_FILL
            ws.cell(row=r, column=9).font = Font(bold=True, color="C00000")
    ws.freeze_panes = ws.cell(row=5, column=1)
    ws.row_dimensions[band2_row].height = 22

    # ================= Sheet 2 差异明细 =================
    ws2 = wb.create_sheet("差异明细")
    cols = ["账户", "比对文件A", "比对文件B", "差异类型", "匹配层级", "交易日期", "交易时间",
            "对方户名", "对方账号", "汇出金额", "汇入金额", "余额",
            "差异字段", "A值", "B值", "备注"]
    n2 = len(cols)
    put_title(ws2, n2, "差异明细（重叠时段逐笔比对结果）",
              "「字段不一致」（红底）逐字段列示 A 值 / B 值；「缺失（A有B无）/（B有A无）」（橙底）标明该笔只出现在哪份文件，"
              "多因分次下载后手工合并遗漏，不计入一致性分母")
    for i, h in enumerate(cols, 1):
        ws2.cell(row=3, column=i, value=h)
    style_header(ws2, 3, n2)
    ws2.row_dimensions[3].height = 26
    n_diff = 0
    for p in pairs_result:
        for d in p["res"]["diffs"]:
            a, b = d["a"], d["b"]
            src = a or b
            if d["fields"]:
                for fld, va, vb in d["fields"]:
                    n_diff += 1
                    ws2.append([p["group"], p["a"]["name"], p["b"]["name"], d["type"], d["tier"],
                                fmt_date(src["交易日期"]), src["交易时间"],
                                src["对方户名"], src["对方账号"],
                                float(src["汇出金额"]) if src["汇出金额"] else None,
                                float(src["汇入金额"]) if src["汇入金额"] else None,
                                float(src["余额"]) if src["余额"] else None,
                                fld, va, vb, ""])
            else:
                n_diff += 1
                ws2.append([p["group"], p["a"]["name"], p["b"]["name"], d["type"], d["tier"],
                            fmt_date(src["交易日期"]), src["交易时间"],
                            src["对方户名"], src["对方账号"],
                            float(src["汇出金额"]) if src["汇出金额"] else None,
                            float(src["汇入金额"]) if src["汇入金额"] else None,
                            float(src["余额"]) if src["余额"] else None,
                            "整笔缺失", "有" if a else "无", "有" if b else "无",
                            "仅在" + (p["a"]["name"] if a else p["b"]["name"]) + "中存在；"
                            "单边缺失不计入一致性比例（橙标为异常形态提示，非造假定性）"])
            r = ws2.max_row
            for c in (10, 11, 12):
                ws2.cell(row=r, column=c).number_format = MONEY
            if d["type"] == "字段不一致":
                fill = BAD_FILL
            elif d["type"].startswith("缺失"):
                fill = ORANGE_FILL
            else:
                fill = WARN_FILL
            ws2.cell(row=r, column=4).fill = fill
            if d["type"].startswith("缺失"):
                ws2.cell(row=r, column=4).font = ORANGE_FONT
            for c in range(1, n2 + 1):
                ws2.cell(row=r, column=c).border = BORDER
    if n_diff == 0:
        ws2.append(["全部账户", "—", "—", "无差异", "—", "—", "—", "—", "—",
                    None, None, None, "—", "—", "—", "重叠时段内逐笔比对全部一致，无差异记录"])
        r = ws2.max_row
        for c in range(1, n2 + 1):
            ws2.cell(row=r, column=c).border = BORDER
            ws2.cell(row=r, column=c).alignment = Alignment(horizontal="center", vertical="center")
        ws2.cell(row=r, column=4).fill = OK_FILL
    finish(ws2, 3, ws2.max_row, wrap_cols=[2, 3, 5, 8, 14, 15, 16],
           wrap_widths={2: 28, 3: 28, 5: 26, 8: 28, 14: 24, 15: 24, 16: 30})
    fit_subtitle(ws2, n2)
    ws2.freeze_panes = ws2.cell(row=4, column=1)
    ws2.auto_filter.ref = f"A3:{get_column_letter(n2)}{ws2.max_row}"

    # ================= Sheet 3 文件概览 =================
    ws3 = wb.create_sheet("文件概览")
    cols3 = ["文件名", "账户名", "账号", "开户行", "账户识别来源", "文件作者",
             "最后修改者", "最后一次修改日期", "工作表",
             "起始日", "结束日", "总笔数", "重叠时段笔数", "重叠时段", "备注"]
    n3 = len(cols3)
    put_title(ws3, n3, "文件概览",
              "各文件的账户身份（互转识别）、内嵌文档属性与覆盖区间；属性取自文件自身（非云盘上传人），取不到记「无记录」")
    for i, h in enumerate(cols3, 1):
        ws3.cell(row=3, column=i, value=h)
    style_header(ws3, 3, n3)
    ws3.row_dimensions[3].height = 26
    for f in files:
        ovs = [p for p in pairs_result if p["a"] is f or p["b"] is f]
        if ovs:
            ov_start = min(p["res"]["start"] for p in ovs)
            ov_end = max(p["res"]["end"] for p in ovs)
            ov_n = max(p["res"]["n_a"] if p["a"] is f else p["res"]["n_b"] for p in ovs)
            ov_txt = f"{fmt_date(ov_start)} ~ {fmt_date(ov_end)}"
        else:
            ov_n, ov_txt = 0, "无同账户可比对文件"
        d = f.get("ident") or {}
        nm = d.get("账户名") or "未识别（无互转记录）"
        ac = d.get("账号") or "未识别（无互转记录）"
        bk = d.get("开户行") or "未识别（无互转记录）"
        src = f"互转记录（{d.get('票数', 0)} 笔 / 置信{d.get('置信', '未识别')}）" if d.get("账号") \
            else (f.get("account_src") or "未识别")
        m = f.get("meta") or {}
        base_note = "" if ovs else "该账户仅此一份文件，无重叠时段可核对"
        sheet_rows = []
        if not f["sheets"]:
            # 文档类原件（PDF 对账单 / 回单）没有可逐行解析的工作表，过去在「文件概览」页
            # 整份缺席——原件的覆盖区间与笔数无处可查。补一行：期间以逐笔交易为准，
            # 笔数取正文逐笔日期行计数（参考值，报告注明未做逐字段解析）。
            ts, te = f.get("txn_start") or "", f.get("txn_end") or ""
            note = base_note
            extra = f.get("period_note") or ""
            if not extra:
                extra = (f"正文抽取期间 {fmt_date(f.get('start') or '') or '未取得'}"
                         f"~{fmt_date(f.get('end') or '') or '未取得'}；"
                         "未做逐字段解析，笔数为正文交易日期行计数（参考值）")
            note = (note + "；" if note else "") + extra
            sheet_rows.append(["（文档类·未逐字段解析）", fmt_date(ts), fmt_date(te),
                               f.get("txn_rows_est") or 0, note])
        for s in f["sheets"]:
            sheet_rows.append([s["sheet"], fmt_date(s["start"]), fmt_date(s["end"]),
                               s["rows"], base_note])
        for (sheet_name, st, en, rows_cnt, note) in sheet_rows:
            ws3.append([f["name"], nm, ac, bk, src] + meta_cols(f)
                       + [sheet_name, st, en,
                          rows_cnt, ov_n, ov_txt, note])
            r = ws3.max_row
            for c in range(1, n3 + 1):
                ws3.cell(row=r, column=c).border = BORDER
            ws3.cell(row=r, column=12).number_format = INT
            ws3.cell(row=r, column=13).number_format = INT
            if not ovs:
                ws3.cell(row=r, column=n3).fill = WARN_FILL
            if d.get("账号"):
                for c in (2, 3, 4):
                    ws3.cell(row=r, column=c).font = BOLD_FONT
            for c in (7, 8):
                if (m.get("最后修改者") == META_ABSENT) or (m.get("最后一次修改日期") == META_ABSENT):
                    ws3.cell(row=r, column=c).fill = WARN_FILL
    finish(ws3, 3, ws3.max_row, wrap_cols=[1, 2, 3, 4, 5, 6, 7, 8, 9, 15],
           wrap_widths={1: 30, 2: 26, 3: 22, 4: 26, 5: 26, 6: 16, 7: 16, 8: 22, 9: 18, 15: 30})
    fit_subtitle(ws3, n3)

    # ================= Sheet 4 账户身份核对 =================
    ws_id = wb.create_sheet("账户身份核对")
    cols_id = ["文件名", "账户名（互转识别）", "账号（互转识别）", "开户行（互转识别）",
               "识别来源与置信", "互转票数（强匹配）", "互转对手文件",
               "抬头户名", "抬头账号", "抬头开户行",
               "标题户名", "标题账号", "标题银行",
               "核对结果", "不一致明细", "互转证据（示例）"]
    nid = len(cols_id)
    put_title(ws_id, nid, "账户身份核对",
              "账户三要素完全由跨文件互转记录推导（忽略文件名与抬头位置的账号线索）；"
              "再与抬头块 / 文件标题信息逐项比对；抬头或标题对该要素无可参考值时记「无参考值」，不判为不一致")
    for i, h in enumerate(cols_id, 1):
        ws_id.cell(row=3, column=i, value=h)
    style_header(ws_id, 3, nid)
    ws_id.row_dimensions[3].height = 30
    for f in files:
        d = f.get("ident") or {}
        v = f.get("valid") or {}
        own = f.get("own", {})
        ttl = f.get("title", {})
        nm = d.get("账户名") or "未识别（无互转记录）"
        ac = d.get("账号") or "未识别（无互转记录）"
        bk = d.get("开户行") or "未识别（无互转记录）"
        src = (f"互转记录 · 置信{d.get('置信', '未识别')}" if d.get("账号")
               else (f.get("account_src") or "未识别"))
        cnt = f"{d.get('票数', 0)}（强 {d.get('强票', 0)}）" if d.get("账号") else "0"
        peers = "；".join(d.get("对手文件", [])) if d.get("对手文件") else "—"
        ev = []
        for e in (d.get("证据") or [])[:3]:
            ev.append(f"{fmt_date(e.get('日期', ''))} {e.get('时间', '')} {e.get('金额', '')} ← "
                      f"{e.get('对手文件', '')}（对方户名 {e.get('对方户名', '')} / "
                      f"账号 {e.get('对方账号', '')} / 开户行 {e.get('对方开户行', '')}）")
        ev_txt = "\n".join(ev) if ev else "—"
        st = v.get("状态", "无参考值")
        bad_detail = v.get("提示", "") or "—"
        ws_id.append([
            f["name"], nm, ac, bk, src, cnt, peers,
            own.get("户名", {}).get("值", "") or "—",
            own.get("账号", {}).get("值", "") or "—",
            own.get("开户行", {}).get("值", "") or "—",
            "；".join(ttl.get("户名候选", [])) or "—",
            "；".join(ttl.get("账号候选", [])) or "—",
            ttl.get("银行", "") or "—",
            st, bad_detail, ev_txt])
        r = ws_id.max_row
        for c in range(1, nid + 1):
            ws_id.cell(row=r, column=c).border = BORDER
        if st == "不一致":
            ws_id.cell(row=r, column=14).fill = BAD_FILL
            ws_id.cell(row=r, column=14).font = BOLD_FONT
            ws_id.cell(row=r, column=15).fill = BAD_FILL
            ws_id.cell(row=r, column=15).font = BOLD_FONT
        elif st == "一致":
            ws_id.cell(row=r, column=14).fill = OK_FILL
        else:
            ws_id.cell(row=r, column=14).fill = WARN_FILL
        if d.get("账号"):
            for c in (2, 3, 4):
                ws_id.cell(row=r, column=c).font = BOLD_FONT
    finish(ws_id, 3, ws_id.max_row,
           wrap_cols=[1, 2, 3, 4, 5, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16],
           wrap_widths={1: 30, 2: 24, 3: 21, 4: 24, 5: 20, 7: 26, 8: 22, 9: 20, 10: 22,
                        11: 22, 12: 18, 13: 14, 14: 12, 15: 30, 16: 42})
    fit_subtitle(ws_id, nid)
    wb.move_sheet(ws_id, offset=-2)

    # ================= Sheet 资料库对比 =================
    ws_lib = wb.create_sheet("资料库对比")
    cols_lib = ["本次文件", "原文件名", "归属用户", "归属租户", "银行", "格式类", "文件类型",
                "用户类型", "起止日期", "笔数", "真实度评分", "真实度等级",
                "权限等级", "提供方式", "结构指纹摘要", "真实性信号", "对外可见性"]
    n_lib = len(cols_lib)
    put_title(ws_lib, n_lib, "资料库样本与真实度（供用户自行比对）",
              "全部经手文件按内容寻址入库（同一文件不重复建档）；跨用户提供须先向归属用户征询授权，"
              "跨租户不代劳、归属人离职则逐级请示其上级。"
              "本页含本批以外的历史样本（他案文件名与账号），仅限机构内部留存——"
              "对外提供前须删除非本批行或整页移除")
    for i, h in enumerate(cols_lib, 1):
        ws_lib.cell(row=3, column=i, value=h)
    style_header(ws_lib, 3, n_lib)
    ws_lib.row_dimensions[3].height = 26

    cur_user = (auth_res or {}).get("cur_user", "") or ""
    cur_tenant = (auth_res or {}).get("cur_tenant", "") or ""
    lib_obj = (auth_res or {}).get("library")
    lib_recs = lib_obj.records() if lib_obj is not None else []
    cur_sha = set()
    for f in files:
        rec = (f.get("auth") or {}).get("库记录") or {}
        if rec.get("sha1"):
            cur_sha.add(rec["sha1"])
    if not lib_recs:
        ws_lib.append(["—", "资料库为空（本次未启用入库）", "—", "—", "—", "—", "—", "—",
                       "—", "—", "—", "—", "—", "—", "—", "—"])
    for rec in lib_recs:
        owner = rec.get("归属用户", "") or ""
        otenant = rec.get("归属租户", "") or ""
        perm = lib_permission(owner, otenant, cur_user, cur_tenant)
        if perm.startswith("同一用户"):
            way = "可直接提供"
        elif perm.startswith("同租户"):
            way = f"需先向归属用户（{owner}）征询授权，取得同意后方可提供"
        elif perm.startswith("跨租户"):
            way = "不可代劳，请归属用户自行转发给当前用户"
        else:
            if not cur_user or not cur_tenant:
                way = "归属不明：本次未传 --owner/--tenant，归属无法判定，须补传参数后重跑入库"
            else:
                way = "归属不明：该历史样本入库时未登记归属用户/租户，须人工确认后方可提供"
        fp = rec.get("结构指纹") or {}
        fps = "；".join(f"{k}={fp[k]}" for k in
                        ("表头字段", "含公式", "生成工具", "页数", "纸张尺寸", "文字形态")
                        if fp.get(k)) or "—"
        sigs = rec.get("真实性信号") or []
        in_batch = rec.get("sha1") in cur_sha
        ws_lib.append([
            "是" if in_batch else "否",
            rec.get("原文件名", ""), owner or "—", otenant or "—",
            rec.get("银行", "") or "—", rec.get("格式类", "") or "—",
            rec.get("文件类型", "") or "—", rec.get("用户类型", "未判定") or "未判定",
            rec.get("起止日期", "") or "—", rec.get("笔数", 0),
            rec.get("真实度评分", ""), rec.get("真实度等级", "未评估"),
            perm, way, fps,
            "；".join(sigs) if sigs else "无异常信号",
            "本批文件·可对外" if in_batch
            else "他案样本·仅限内部留存（对外提供前须遮蔽账号或整页移除）"])
    for r in range(4, ws_lib.max_row + 1):
        for c in range(1, n_lib + 1):
            ws_lib.cell(row=r, column=c).border = BORDER
        lv = ws_lib.cell(row=r, column=12).value
        if lv == "存疑":
            ws_lib.cell(row=r, column=12).fill = BAD_FILL
            ws_lib.cell(row=r, column=12).font = Font(bold=True, color="C00000")
        elif lv == "一般":
            ws_lib.cell(row=r, column=12).fill = ORANGE_FILL
            ws_lib.cell(row=r, column=12).font = ORANGE_FONT
        elif lv == "高可信":
            ws_lib.cell(row=r, column=12).fill = OK_FILL
        pm = ws_lib.cell(row=r, column=13).value or ""
        if pm.startswith("跨租户"):
            ws_lib.cell(row=r, column=13).fill = BAD_FILL
        elif pm.startswith("同租户"):
            ws_lib.cell(row=r, column=13).fill = WARN_FILL
        elif pm.startswith("同一用户"):
            ws_lib.cell(row=r, column=13).fill = OK_FILL
    finish(ws_lib, 3, ws_lib.max_row,
           wrap_cols=[2, 3, 4, 5, 6, 7, 8, 13, 14, 15, 16, 17],
           wrap_widths={2: 30, 3: 16, 4: 16, 5: 18, 6: 12, 7: 10, 8: 12,
                        13: 26, 14: 34, 15: 40, 16: 40, 17: 38})
    fit_subtitle(ws_lib, n_lib)
    ws_lib.auto_filter.ref = f"A3:{get_column_letter(n_lib)}{ws_lib.max_row}"

    # ================= Sheet 回单核验 =================
    if receipt_res:
        ws_rc = wb.create_sheet("回单核验")
        cols_rc = ["回单文件", "银行", "用户类型", "页数", "纸张尺寸", "文字形态", "印章形态",
                   "生成工具", "要素字段", "同批结构对比", "资料库同类型样本对比",
                   "资料库跨类型样本对比", "流水核验路径", "补充流水建议"]
        n_rc = len(cols_rc)
        put_title(ws_rc, n_rc, "银行回单核验",
                  "同一家银行的多笔回单应模板一致，结构差异提示拼接或分批伪造；"
                  "与资料库同银行同类型（企业/个人）回单样本比对判断伪造可能性")
        for i, h in enumerate(cols_rc, 1):
            ws_rc.cell(row=3, column=i, value=h)
        style_header(ws_rc, 3, n_rc)
        ws_rc.row_dimensions[3].height = 26
        for row in receipt_res["rows"]:
            fp = row["指纹"]
            batch = []
            for cmp_row in row["同批对比"].get("两两对比", []):
                if row["file"]["name"] not in (cmp_row["A"], cmp_row["B"]):
                    continue
                other = cmp_row["B"] if cmp_row["A"] == row["file"]["name"] else cmp_row["A"]
                batch.append(f"对比《{other}》：" + "；".join(cmp_row["差异"]))
            def _fmt(cmp_list):
                if not cmp_list:
                    return "资料库暂无同类型样本"
                return "\n".join(
                    f"《{d['样本']}》（{d['归属']} / {d['等级']} {d['评分']}分）：" + "；".join(d["差异"])
                    for d in cmp_list[:3])
            ws_rc.append([
                row["file"]["name"], row["银行"] or "—", row["用户类型"],
                fp.get("页数", 0), fp.get("纸张尺寸", "") or "—", fp.get("文字形态", "") or "—",
                fp.get("印章形态", "") or "—", fp.get("生成工具", "") or "—",
                "、".join(fp.get("要素字段") or []) or "—",
                "\n".join(batch) or "仅 1 份回单，无同批结构可比对",
                _fmt(row["库同类型样本"]), _fmt(row["库跨类型样本"]),
                "\n".join(row["核验路径"]) or "—",
                f"{row['补充流水建议']['建议']}（回单期间：{row['补充流水建议']['回单期间']}）"])
            r = ws_rc.max_row
            for c in range(1, n_rc + 1):
                ws_rc.cell(row=r, column=c).border = BORDER
            if row["同批对比"].get("信号"):
                ws_rc.cell(row=r, column=10).fill = ORANGE_FILL
                ws_rc.cell(row=r, column=10).font = ORANGE_FONT
            if row["库同类型样本"]:
                ws_rc.cell(row=r, column=11).fill = WARN_FILL
            if fp.get("印章形态", "").startswith("疑似"):
                ws_rc.cell(row=r, column=7).fill = BAD_FILL
                ws_rc.cell(row=r, column=7).font = Font(bold=True, color="C00000")
        finish(ws_rc, 3, ws_rc.max_row,
               wrap_cols=[1, 2, 6, 7, 8, 9, 10, 11, 12, 13, 14],
               wrap_widths={1: 28, 2: 16, 6: 16, 7: 16, 8: 18, 9: 26,
                            10: 34, 11: 36, 12: 36, 13: 40, 14: 40})
        fit_subtitle(ws_rc, n_rc)

    # ================= Sheet 4 口径说明 =================
    ws4 = wb.create_sheet("口径说明")
    put_title(ws4, 2, "口径说明",
              "账户分组、重叠时段、匹配层级、一致性算法与字段比对口径")
    notes = [
        ("核对对象", "同一账户下多份流水文件在「重叠时段」内的逐笔比对"),
        ("账户识别", "账户名 / 账号 / 开户行三要素一律由跨文件「互转记录」推导，不采信文件名与抬头位置的账号线索；识别结果展示在「核对结论」前 3 列"),
        ("互转判定", "X 的汇出记录与 Y 的汇入记录「同日期 + 同金额」→ 互转候选；X 记录里的对方账号/对方户名/对方开户行即 Y 的三要素，反之亦然"),
        ("自校验剔除", "若被认领的账号出现在该文件自己的「对方账号」集合中，说明它只是本行的普通对手方（同账户的两个版本极易撞出同日同额），此类候选一律剔除"),
        ("投票与置信", "逐票累加（强票权重 ×2：双方均有时间且相差 ≤10 分钟），按「强票×2+票 → 交叉支持文件数 → 对手文件数」排序取第一；票 ≥2 且有交叉支持或与本方账号一致 → 置信高，票 ≥2 → 中，票 =1 → 低，0 → 未识别"),
        ("闭环校验", "互转双方各自推导出的账号必须彼此印证（甲认领乙 = 乙认领甲）；闭环不符的配对计入统计但不改变投票结果"),
        ("交叉校验", "推导出的三要素与文件抬头块 / 文件标题逐项比对；任一要素不一致 → 在「核对结论」页重点提醒（⚠ 标注 + 红底）"),
        ("无参考值规则", "抬头或标题对某一要素没有可参考的值（如无抬头、标题只含银行不含账号）→ 记「无参考值」，不计入不一致"),
        ("账号比对", "标题中只有账号尾号时按尾号匹配；标题数字先剔除日期串后提取，避免把文件名日期误当账号"),
        ("账户分组", "分组优先级：--account-map 人工指定 > 互转记录识别的账号 > 工作表名 / 文件名线索（仅兜底）"),
        ("重叠时段", "同账户两文件区间交集：起 = max(两者起始日)，止 = min(两者结束日)"),
        ("匹配层级", "A=日期+时间+对方账号+金额；B=日期+对方账号+金额；C=日期+金额+时间；D=日期+时间+金额绝对值；E=日期+时间+对方账号+对方户名（忽略金额，用于捕捉金额变动）。逐层放宽，直到配平"),
        ("一致性算法", "可对上号的交易数记为「匹配笔数」；其中字段取值完全相同的记为「一致笔数」，"
                     "字段取值不同的记为「字段不一致笔数」；一致性 = 一致笔数 ÷ 匹配笔数。"
                     "单边缺失（一文件有、另一文件没有）属「缺失」而非「不一致」，常见于分次下载后手工合并遗漏，"
                     "不计入一致性分母、不拉低比例，仅在报告里按橙色标注并在核对结论中计为「X 处【缺失】」；"
                     "匹配笔数为 0 时一致性不适用（显示「无重叠交易可比对」）"),
        ("缺失与不一致", "【字段不一致】红底：同一笔交易双方字段取值不同，指同一事实的数据冲突；"
                     "【缺失】橙底：该笔交易只出现在一份文件中，可能是下载不完整或手工合并遗漏，"
                     "本身不构成造假定性，但属异常形态，报告逐条列出供人工核实"),
        ("差异类型", "字段不一致 = 同一笔交易存在字段取值不同（红底）；"
                     "缺失（A有B无）/ 缺失（B有A无）= 该笔交易在重叠时段只出现在一份文件中（橙底）"),
        ("真伪辨别·公式", "表格类（.xlsx/.xlsm/.csv）流水不应含任何公式——银行导出件是数据快照。"
                       "检出公式判为红级异常（文件被人工编辑或拼接过）；.xls 为老版二进制格式，"
                       "xlrd 读不到公式本身，一律记「不可检测」并提示转 .xlsx 复检，不假装干净"),
        ("真伪辨别·PDF属性", "读 PDF 内嵌属性（创建/修改时间、生成工具）与流水截止日比对，"
                         "偏差超过 30 天判为中等级异常（导出后被改动或以旧件改期）"),
        ("真伪辨别·矢量文字与印章", "银行系统直出件应为「矢量文字 + 鲜红电子章」。"
                             "若正文为矢量文字（有文本对象）而印章区域只有黑白灰像素、无红色像素，"
                             "说明是扫描后重新排版——伪造可能性高，判为高等级异常；"
                             "若整页本身是扫描图（无文本对象），则印章颜色不具判据，只作低等级提示"),
        ("账户关联度", "同一批流水覆盖 ≥3 个账户时，与其它账户零往来的账户属异常，"
                   "账户数越多零往来越可疑（≥5 个账户判高等级，3–4 个判中等级），列入重点警示"),
        ("资料库", "全部经手文件（流水、银行回单）按内容寻址入库，同一文件不重复建档，"
                 "并记录真实性信号与真实度评分（红 -30 / 橙 -10 / 中 -6 / 低 -3；≥85 高可信 / ≥60 一般 / 其余存疑）。"
                 "文件真伪存疑时，与资料库中同银行、同格式类（表格类 / PDF照片类）的历史样本比对结构指纹"
                 "（表头字段、是否含公式、生成工具、页数、纸张尺寸、文字形态），差异即伪造可能性线索"),
        ("资料库权限", "同一用户上传的文件可直接提供给当前用户；资料库文件归属用户与当前用户不同但同属本租户时，"
                   "必须先通过飞书 IM 向归属用户征询同意，取得授权后方可提供；"
                   "归属用户不在本组织（跨租户）则不代劳，请归属用户自行转发；"
                   "归属用户已离职或无法联系时，请示授权其上级，逐级上溯"),
        ("资料库归属", "入库须同时传入 --owner（当前用户ID）与 --tenant（当前租户）；缺任一项，"
                  "本批文件的归属用户与归属租户为空，权限等级判为「归属不明-需人工确认」，"
                  "对外提供前须补传参数重跑入库（补传后同内容文件的历史归属会被补齐）。"
                  "归属只补空不覆盖：内容寻址去重后同一份文件可能由不同用户提交，"
                  "先入库者的归属不得被后来者改写；历史样本若未登记归属，一律按「归属不明」处理，"
                  "不得因同机构内部使用而默认放行"),
        ("资料库对比页·分发限制", "「资料库对比」页除本批文件外还会列出资料库中的历史样本（含他案文件名与账号），"
                          "用于识别账户拼凑与重复提交；该页仅限机构内部留存，"
                          "对外提供（含提交客户或第三方）前必须删除非本批行或整页移除"),
        ("期间口径", "流水期间以逐笔交易日期为准：表格类取逐笔解析出的起止日；"
                 "文档类（PDF 对账单 / 回单）从正文抽取逐笔交易日期行计算区间与笔数"
                 "（笔数为日期行计数，属参考值，未做逐字段解析）。"
                 "表头查询时间段、正文抽取期间与打印日期只作参考——打印日期通常晚于最后一笔交易，"
                 "跨年文件更会把区间凭空拉长；与逐笔区间不一致时在「文件概览」备注注明并以逐笔为准"),
        ("核对结论·上表列", "上表为文件级真伪辨别，固定 8 列：文件名 / 账户名 / 账号 / 开户行 / 文件作者 / "
                      "最后修改者 / 最后一次修改日期 / 真实度评级与异常说明。"
                      "原「文件类别、公式检查、属性与印章检查、账户关联度」四列已并入"
                      "「真实度评级与异常说明」——只在该文件确有异常时展开异常描述，"
                      "无异常时该格只留评级本身。"
                      "「流水核验路径」列仅在本批含 PDF 文件时出现，且只填 PDF 行的入口；"
                      "「资料库同源样本对比」列仅在本批存在真实度「一般/存疑」（中等偏低）的文件时出现，"
                      "且只填这些行的对比结果"),
        ("核对结论·下表列", "下表为账户级比对一致性，固定 10 列：账户名 / 账号 / 基准文件 / 比对文件 / "
                      "重叠时段起 / 重叠时段止 / 比对笔数 / 一致性 / 核对结论 / 备注。"
                      "原「基准笔数、缺失笔数、字段不一致笔数、身份信息核对」四列已删除："
                      "缺失与字段不一致的笔数直接写进「核对结论」（如「3 处字段不一致，10 处【缺失】」），"
                      "账户信息与抬头/标题不一致以结论前缀「⚠【账户信息与抬头/标题不一致】；」揭示并红底加粗，"
                      "抬头/标题无参考值时在「备注」注明「身份信息核对无参考值」。"
                      "逐笔明细仍完整保留在「差异明细」页"),
        ("银行验真路径", "报告「核对结论」页「流水核验路径」列列示该行账户开户行对应的官方验真入口"
                     "（电子印章查验 / 电子回单验证 / 业务验证 / 微信银行公众号 / 柜面核验），"
                     "并注明各路径所需要素与访问前提；部分路径需登录或线下柜面，引擎不代为提交。"
                     "该列仅在本批含 PDF 文件时出现，且只对 PDF 行填列——表格类流水无印章可验"),
        ("回单核验", "收到银行回单时：① 提示补充同账户同期间流水做「回单 ↔ 流水」逐笔交叉核验；"
                 "② 同一家银行的多笔回单两两比对结构（页数 / 纸张 / 生成工具 / 文字形态 / 印章形态 / 要素字段），"
                 "模板不一致提示拼接或分批伪造；③ 与资料库同银行回单样本比对，区分企业用户与个人用户"
                 "（同类型才具可比性），并按同一套权限口径提供样本"),
        ("文件作者等", "「文件作者」「最后修改者」「最后一次修改日期」取自流水文件自身的内嵌文档属性（.xlsx 读 docProps/core.xml 的 dc:creator / cp:lastModifiedBy / dcterms:modified；.xls 读 OLE SummaryInformation 的 author / last_saved_by / last_saved_time）。这与「谁把文件上传到云盘」无关，不拿云盘 owner 顶替作者；属性为空或不存在一律记「无记录」，程序批量导出（如 Apache POI）会把作者写成导出程序名，旧模板还可能残留早年保存时间，均按原值如实呈现"),
        ("字段一致性", "对方户名/对方账号/汇出金额/汇入金额/余额/用途/摘要/对方银行名称/凭证/流水号 逐字段比对"),
        ("空值处理", "所有单元格先归一化为字符串（NaN/None/'nan' 一律视为空），避免 float NaN 自身不相等造成的假差异"),
        ("流水号说明", "流水号在同一账户内可能重复（批量扣息等场景），故不作为唯一主键，采用多重集配对，杜绝 merge 笛卡尔积"),
        ("列序差异", "不同来源的流水文件列顺序不同，按表头别名映射到标准字段，不按列位置取值"),
        ("金额格式", "数值型字段按 #,##0.00 存储，Excel 内可直接求和"),
    ]
    if tags_note:
        notes.append(("来源标注", f"由 --tag 人工指定的文件来源说明：{tags_note}"))
    notes.append(("生成时间", datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
    for k, v in notes:
        ws4.append([k, v])
    for r in range(3, ws4.max_row + 1):
        ws4.cell(row=r, column=1).font = SUB_FONT
        ws4.cell(row=r, column=1).alignment = Alignment(vertical="center")
        ws4.cell(row=r, column=2).alignment = Alignment(wrap_text=True, vertical="center")
    finish(ws4, 3, ws4.max_row, wrap_cols=[2], wrap_widths={2: 100})
    fit_subtitle(ws4, 2)

    for s in wb.worksheets:
        s.page_setup.orientation = "landscape"
        s.page_setup.fitToPage = True
        s.sheet_properties.pageSetUpPr.fitToPage = True
        s.page_setup.fitToWidth = 1
        s.page_setup.fitToHeight = 0
        s.print_title_rows = "1:3"

    wb.save(path)
    return path


def write_report_lean(path, files, pairs_result, tags_note="", auth_res=None,
                      receipt_res=None, transfers=None, ident_meta=None):
    """精简版报告：一页结论，只揭示异常。

    三块内容：一句话结论 → 账户与互转核对表 → 需现场重点核验清单。
    逐笔差异、文件概览、账户识别过程、口径说明一律不铺进报告；
    要看审计底稿请用 --report-style full。
    """
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter
    from collections import Counter
    import math

    wb = Workbook()
    HDR_FILL = PatternFill("solid", fgColor="1F4E79")
    HDR_FONT = Font(color="FFFFFF", bold=True, size=10)
    TITLE_FONT = Font(bold=True, size=15, color="1F4E79")
    BAND_FILL = PatternFill("solid", fgColor="2E75B6")
    BAND_FONT = Font(bold=True, size=11, color="FFFFFF")
    RED_F, RED_T = PatternFill("solid", fgColor="FCE4E4"), Font(bold=True, color="C00000", size=10)
    ORG_F, ORG_T = PatternFill("solid", fgColor="FCE4D6"), Font(bold=True, color="C55A11", size=10)
    YEL_F = PatternFill("solid", fgColor="FFF2CC")
    GRN_F, GRN_T = PatternFill("solid", fgColor="E2EFDA"), Font(bold=True, color="375623", size=10)
    THIN = Side(style="thin", color="BFBFBF")
    BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
    SUB_FONT = Font(size=9, color="7F7F7F")

    def dwidth(s):
        return sum(2 if ord(ch) > 0x2E7F else 1 for ch in str(s))

    def rows_needed(texts, widths):
        lines = 1
        for txt, w in zip(texts, widths):
            if not txt:
                continue
            avail = max(4, int(w * 0.9))
            lines = max(lines, sum(max(1, int(math.ceil(dwidth(seg) / avail)))
                                   for seg in str(txt).split("\n")))
        return lines

    # ---------------- 汇总口径 ----------------
    groups = {}
    for f in files:
        groups.setdefault(f.get("group") or "未识别账户", []).append(f)
    n_groups = len(groups)

    # 互转只按「账户」计：有 / 无，不比笔数多少
    xfer_cnt, xfer_peers = Counter(), {}
    for t in (transfers or []):
        gi, gj = files[t[0]].get("group"), files[t[1]].get("group")
        if gi == gj:
            continue
        for a, b in ((gi, gj), (gj, gi)):
            xfer_cnt[a] += 1
            xfer_peers.setdefault(a, Counter())[b] += 1

    def acct_of(fs):
        for f in fs:
            d = f.get("ident") or {}
            if d.get("账号"):
                return d.get("账户名") or "", d.get("账号") or "", d.get("开户行") or ""
        return "未识别账户", "未识别", "未识别"

    def is_unknown(fs):
        """账户三要素是否没识别出来（含 build_pairs 兜底配对改写的组名）。"""
        _, ac, _ = acct_of(fs)
        return not ac or str(ac).startswith("未识别")

    total_matched = sum(p["res"]["matched"] for p in pairs_result)
    total_inc = sum(p["res"]["inconsistent"] for p in pairs_result)
    total_miss = sum(p["res"]["missing"] for p in pairs_result)

    # ---------------- 需现场重点核验（只列异常） ----------------
    items = []   # (severity, 事项, 依据, 建议核法)

    broken = (ident_meta or {}).get("闭环不符", 0)
    if broken:
        items.append(("高", f"互转记录对不上（{broken} 笔）",
                      "两账户各自认领的对方账号不能互相印证（甲认乙 ≠ 乙认甲）",
                      "至少有一份流水被改过；调这两份原件，核这几笔的对方账号与户名"))

    if n_groups >= 2:
        for g, fs in groups.items():
            if xfer_cnt.get(g, 0):
                continue
            if is_unknown(fs):
                names = "、".join(f["name"] for f in fs[:3]) + ("…" if len(fs) > 3 else "")
                items.append(("中", f"{names}：账户身份未识别，且与同批其他账户零互转",
                              f"本批 {n_groups} 个账户，这 {len(fs)} 份文件之间可互证，"
                              "但与其他账户无任何一笔资金往来，账号也无法由互转记录反查",
                              "现场调该账户完整流水或网银回单；并补齐同账户其他文件，"
                              "让互转记录能反查出账号"))
                continue
            _, ac, _ = acct_of(fs)
            items.append(("中", f"账户 {ac} 与同批其他账户无任何一笔互转",
                          f"本批 {n_groups} 个账户，该账户（{len(fs)} 份文件合并）与其他账户零往来",
                          "现场调该账户完整流水或网银回单，确认是否确有往来未体现在这批文件"))

    for p in pairs_result:
        a, b, res = p["a"]["name"], p["b"]["name"], p["res"]
        if res["inconsistent"]:
            flds = Counter(f for d in res["diffs"] for f, _x, _y in d["fields"])
            ex = []
            for d in res["diffs"][:2]:
                if d["fields"]:
                    src = d["a"] or d["b"]
                    f_, va, vb = d["fields"][0]
                    ex.append(f"{fmt_date(src['交易日期'])} {f_}：A={va}／B={vb}")
            items.append(("中", f"{a} 与 {b}：{res['inconsistent']} 处字段不一致",
                          f"重叠时段 {fmt_date(res['start'])}~{fmt_date(res['end'])}，匹配 {res['matched']} 笔；涉及 "
                          + "、".join(f"{k}（{v} 处）" for k, v in flds.most_common(4))
                          + (f"\n示例：{'；'.join(ex)}" if ex else ""),
                          "两份文件逐笔核对；差异字段以原件为准，必要时调该行流水原件确认"))

    for f in files:
        v = f.get("valid") or {}
        if v.get("状态") == "不一致":
            items.append(("中", f"{f['name']}：账户信息与抬头/标题不一致",
                          v.get("提示", "") or "互转识别出的账号与文件抬头/标题不符",
                          "核对抬头账号是否与流水主体同一账户，防止张冠李戴"))

    for f in files:
        au = f.get("auth") or {}
        if str(au.get("真伪判定") or "").startswith("不判定"):
            continue
        sigs = list(au.get("印章信号") or [])
        if au.get("公式信号"):
            sigs.append(au["公式信号"])
        hi = [s for s in sigs if s.startswith("【高】") or s.startswith("【中】")]
        if not hi:
            continue
        items.append(("高" if any(s.startswith("【高】") for s in hi) else "中",
                      f"{f['name']}：疑似非银行系统直出件",
                      "\n".join(s.replace("【高】", "").replace("【中】", "") for s in hi),
                      (au.get("核验路径") or "").split("\n")[0]
                      or "回原件核对电子章、属性时间与矢量文字形态"))

    rank = {"高": 0, "中": 1, "提示": 2}
    items.sort(key=lambda x: rank.get(x[0], 3))

    wb.active.title = "核对结论"
    ws = wb.active
    NC = 7
    W = {1: 4, 2: 22, 3: 22, 4: 22, 5: 10, 6: 24, 7: 30}

    def merge_fill(row, c1, c2, value, font, fill=None, align="left"):
        ws.cell(row=row, column=c1, value=value)
        if fill is not None:
            for c in range(c1, c2 + 1):
                ws.cell(row=row, column=c).fill = fill
        ws.cell(row=row, column=c1).font = font
        ws.cell(row=row, column=c1).alignment = Alignment(
            horizontal=align, vertical="center", wrap_text=True)
        if c2 > c1:
            ws.merge_cells(start_row=row, start_column=c1, end_row=row, end_column=c2)
        for c in range(c1, c2 + 1):
            ws.cell(row=row, column=c).border = BORDER

    def band(row, text):
        c = ws.cell(row=row, column=1, value=text)
        c.font = BAND_FONT
        for c_ in range(1, NC + 1):
            ws.cell(row=row, column=c_).fill = BAND_FILL
        c.alignment = Alignment(horizontal="left", vertical="center")
        ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=NC)
        ws.row_dimensions[row].height = 22

    # 第 1 行标题 / 第 2 行一句话结论
    merge_fill(1, 1, NC, "银行流水核验结论", TITLE_FONT, align="center")
    ws.row_dimensions[1].height = 32

    if items:
        head = (f"{len(files)} 份文件 / {n_groups} 个账户；重叠时段比对 {total_matched} 笔"
                + (f"，{total_inc} 处字段不一致" if total_inc else "")
                + (f"，{total_miss} 笔单边缺失" if total_miss else "")
                + "。")
        verdict = f"结论：存在需现场核验的异常 {len(items)} 项，逐项见下表。"
    else:
        head = (f"{len(files)} 份文件 / {n_groups} 个账户；重叠时段比对 {total_matched} 笔")
        verdict = "结论：未发现互转对不上、账户零往来或疑似伪造等异常，可采信。"
    merge_fill(2, 1, NC, f"{verdict}（{head}）",
               Font(bold=True, size=11, color="1F4E79" if not items else "C00000"))
    ws.row_dimensions[2].height = 22

    # ---------------- 一、账户与互转核对 ----------------
    band(3, "一、账户与互转核对（同一账户的多份文件合并计算）")
    merge_fill(4, 1, 2, "账户名", HDR_FONT, HDR_FILL, "center")
    for c, h in ((3, "账号"), (4, "开户行"), (5, "文件数"), (6, "与其他账户互转"), (7, "结论")):
        merge_fill(4, c, c, h, HDR_FONT, HDR_FILL, "center")
    ws.row_dimensions[4].height = 26

    r = 5
    for g, fs in groups.items():
        nm, ac, bk = acct_of(fs)
        if is_unknown(fs):
            nm = f"未识别账户（{len(fs)} 份文件）"
        ps = [p for p in pairs_result if p["group"] == g]
        matched = sum(p["res"]["matched"] for p in ps)
        inc = sum(p["res"]["inconsistent"] for p in ps)
        mis = sum(p["res"]["missing"] for p in ps)
        bad_valid = [f for f in fs if (f.get("valid") or {}).get("状态") == "不一致"]
        concl = []
        if inc:
            concl.append(f"{inc} 处字段不一致")
        if mis:
            concl.append(f"{mis} 笔单边缺失")
        if bad_valid:
            concl.append("账户信息与抬头不一致")
        if not ps and len(fs) > 1:
            concl.append("同账户比对无重叠")
        if n_groups >= 2 and not xfer_cnt.get(g, 0):
            concl.append("与其他账户零互转")
        if not concl:
            concl.append("正常")

        if n_groups < 2:
            xf = "—（本批仅 1 个账户）"
        elif xfer_cnt.get(g, 0):
            xf = "有（对方：%s）" % "、".join(
                (k if k != "未识别账户" else "未识别文件") for k, _ in xfer_peers[g].most_common())
        else:
            xf = "无"

        merge_fill(r, 1, 2, nm, Font(size=10))
        merge_fill(r, 3, 3, ac or "未识别", Font(size=10), align="center")
        merge_fill(r, 4, 4, bk or "未识别", Font(size=10))
        merge_fill(r, 5, 5, len(fs), Font(size=10), align="center")
        ws.cell(row=r, column=5).number_format = "0"
        merge_fill(r, 6, 6, xf, Font(size=10))
        merge_fill(r, 7, 7, "；".join(concl), Font(size=10))

        cell7 = ws.cell(row=r, column=7)
        txt7 = str(cell7.value)
        if "不一致" in txt7:
            cell7.fill, cell7.font = RED_F, RED_T
        elif "零互转" in txt7 or "缺失" in txt7:
            cell7.fill, cell7.font = ORG_F, ORG_T
        elif txt7 == "正常":
            cell7.fill, cell7.font = GRN_F, GRN_T
        else:
            cell7.fill = YEL_F
        if str(ws.cell(row=r, column=6).value) == "无":
            ws.cell(row=r, column=6).fill = ORG_F
            ws.cell(row=r, column=6).font = ORG_T
        elif str(ws.cell(row=r, column=6).value).startswith("有"):
            ws.cell(row=r, column=6).fill = GRN_F
            ws.cell(row=r, column=6).font = GRN_T
        r += 1

    # ---------------- 二、需现场重点核验 ----------------
    r += 1
    band(r, "二、需现场重点核验（只列异常项）")
    r += 1
    merge_fill(r, 1, 1, "序号", HDR_FONT, HDR_FILL, "center")
    merge_fill(r, 2, 2, "事项", HDR_FONT, HDR_FILL, "center")
    merge_fill(r, 3, 5, "依据（引擎实测值）", HDR_FONT, HDR_FILL, "center")
    merge_fill(r, 6, 7, "建议核法", HDR_FONT, HDR_FILL, "center")
    ws.row_dimensions[r].height = 26
    hdr2_row = r
    r += 1

    if items:
        for k, (sev, what, why, how) in enumerate(items, 1):
            merge_fill(r, 1, 1, k, Font(size=10), align="center")
            merge_fill(r, 2, 2, what, Font(size=10))
            merge_fill(r, 3, 5, why, Font(size=9))
            merge_fill(r, 6, 7, how, Font(size=9))
            if sev == "高":
                ws.cell(row=r, column=2).fill, ws.cell(row=r, column=2).font = RED_F, RED_T
            elif sev == "中":
                ws.cell(row=r, column=2).fill, ws.cell(row=r, column=2).font = ORG_F, ORG_T
            else:
                ws.cell(row=r, column=2).fill = YEL_F
            r += 1
    else:
        merge_fill(r, 1, 1, 1, Font(size=10), align="center")
        merge_fill(r, 2, 2, "无需现场重点核验", Font(size=10))
        merge_fill(r, 3, 5, "未发现互转对不上、账户零往来、字段不一致或疑似伪造", Font(size=9))
        merge_fill(r, 6, 7, "—", Font(size=9))
        ws.cell(row=r, column=2).fill, ws.cell(row=r, column=2).font = GRN_F, GRN_T
        r += 1

    # ---------------- 脚注 ----------------
    foot_row = r + 1
    foot = (f"本批 {len(files)} 份文件"
            + "；账户三要素由跨文件互转记录识别，不采信文件名与抬头位置的账号线索；"
            + f"生成时间 {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    if tags_note:
        foot += f"；来源标注：{tags_note}"
    if (auth_res or {}).get("归属参数缺失"):
        foot += ("；注意：本次未传 --owner/--tenant，资料库归属未登记、权限判定为「归属不明」，"
                 "须补传参数后重跑入库")
    merge_fill(foot_row, 1, NC, foot, SUB_FONT)

    # ---------------- 列宽 / 行高 ----------------
    for c, w in W.items():
        ws.column_dimensions[get_column_letter(c)].width = w
    ws.row_dimensions[2].height = max(20, rows_needed([str(ws.cell(row=2, column=1).value)],
                                     [sum(W.values())]) * 15 + 6)
    for rr in range(3, foot_row + 1):
        if rr in (3, 1) or rr == hdr2_row:
            continue
        v1 = ws.cell(row=rr, column=1).value
        # 账户行（A:B 合并）与清单行（C:E / F:G 合并）分别算高度
        if rr == foot_row:
            ws.row_dimensions[rr].height = max(16, rows_needed(
                [str(ws.cell(row=rr, column=1).value or "")], [sum(W.values())]) * 13 + 4)
            continue
        if isinstance(v1, int) or (v1 is not None and str(v1).isdigit()):
            need = rows_needed([ws.cell(row=rr, column=2).value, ws.cell(row=rr, column=3).value,
                                ws.cell(row=rr, column=6).value], [W[2], W[3] + W[4] + W[5], W[6] + W[7]])
        else:
            need = rows_needed([ws.cell(row=rr, column=2).value, ws.cell(row=rr, column=4).value,
                                ws.cell(row=rr, column=6).value, ws.cell(row=rr, column=7).value],
                               [W[1] + W[2], W[4], W[6], W[7]])
        ws.row_dimensions[rr].height = max(18, min(need, 10) * 15 + 6)

    ws.freeze_panes = ws.cell(row=5, column=1)

    # ---------------- 回单核验（仅批次含回单时追加） ----------------
    if receipt_res:
        ws2 = wb.create_sheet("回单核验")
        ws2.cell(row=1, column=1, value="银行回单核验")
        ws2.cell(row=1, column=1).font = TITLE_FONT
        ws2.merge_cells(start_row=1, start_column=1, end_row=1, end_column=4)
        ws2.cell(row=2, column=1, value=receipt_res.get("same_batch", {}).get("结论", ""))
        ws2.cell(row=2, column=1).font = Font(size=9, color="7F7F7F")
        ws2.cell(row=2, column=1).alignment = Alignment(wrap_text=True, vertical="center")
        ws2.merge_cells(start_row=2, start_column=1, end_row=2, end_column=4)
        for i, h in enumerate(["回单文件", "印章形态", "同批结构对比", "建议"], 1):
            c = ws2.cell(row=3, column=i, value=h)
            c.fill, c.font = HDR_FILL, HDR_FONT
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            c.border = BORDER
        for row in receipt_res["rows"]:
            sig = receipt_res.get("same_batch", {}).get("信号") or []
            ws2.append([row["file"]["name"],
                        row["指纹"].get("印章形态", "—") or "—",
                        "\n".join(sig) if sig else "同批模板一致",
                        row["补充流水建议"]["建议"]])
        for rr in range(4, ws2.max_row + 1):
            for c in range(1, 5):
                ws2.cell(row=rr, column=c).border = BORDER
                ws2.cell(row=rr, column=c).alignment = Alignment(
                    horizontal="left", vertical="center", wrap_text=True)
            if str(ws2.cell(row=rr, column=2).value or "").startswith("疑似"):
                ws2.cell(row=rr, column=2).fill = RED_F
                ws2.cell(row=rr, column=2).font = RED_T
            ws2.row_dimensions[rr].height = max(18, min(
                rows_needed([ws2.cell(row=rr, column=c).value for c in (1, 3, 4)], [30, 44, 40]), 10) * 15 + 6)
        for c, w in {1: 30, 2: 16, 3: 44, 4: 40}.items():
            ws2.column_dimensions[get_column_letter(c)].width = w

    for s in wb.worksheets:
        s.page_setup.orientation = "landscape"
        s.page_setup.fitToPage = True
        s.sheet_properties.pageSetUpPr.fitToPage = True
        s.page_setup.fitToWidth = 1
        s.page_setup.fitToHeight = 0
        s.print_title_rows = "1:2"

    wb.save(path)
    return path


def write_report(path, summary, files, pairs_result, tags_note="", auth_res=None,
                 receipt_res=None, transfers=None, ident_meta=None, style="lean"):
    """报告入口：tpl（模板三表，默认）/ lean（一页结论）/ full（完整审计版）。"""
    if style == "tpl":
        import report_tpl
        return report_tpl.write(path, files, pairs_result, tags_note,
                                auth_res=auth_res, receipt_res=receipt_res,
                                transfers=transfers, ident_meta=ident_meta,
                                lib_links=(auth_res or {}).get("lib_links"))
    if style == "full":
        return write_report_full(path, summary, files, pairs_result, tags_note,
                                 auth_res=auth_res, receipt_res=receipt_res)
    return write_report_lean(path, files, pairs_result, tags_note,
                             auth_res=auth_res, receipt_res=receipt_res,
                             transfers=transfers, ident_meta=ident_meta)


# ---------------------------------------------------------------- 内部转表件（不进交付物）

_PARSE_NAME_NOISE = ["解析件", "解析表", "解析", "转换件", "转表件"]


def clean_display_name(name: str) -> str:
    """去掉文件名里的内部中间件痕迹（客户没交过这种文件，不该出现在结论里）。"""
    base = str(name or "")
    for w in _PARSE_NAME_NOISE:
        base = base.replace(w, "")
    base = re.sub(r"^[-_—\s]+", "", base)
    base = re.sub(r"[-_—\s]+(?=\.[A-Za-z0-9]+$)", "", base)
    return base or str(name)


def is_internal_parse(f: dict) -> bool:
    """本件是否为引擎/上游为读取 PDF 而生成的内部转表件。"""
    au = f.get("auth") or {}
    role = str(au.get("文件角色") or "")
    return bool(f.get("_parsed")) or role.startswith("内部转表件") \
        or role.startswith("解析件")


def _name_common_len(a: str, b: str) -> int:
    from difflib import SequenceMatcher
    ka = re.sub(r"[^0-9A-Za-z\u4e00-\u9fa5]", "", clean_display_name(a))
    kb = re.sub(r"[^0-9A-Za-z\u4e00-\u9fa5]", "", clean_display_name(b))
    if not ka or not kb:
        return 0
    m = SequenceMatcher(None, ka, kb, autojunk=False).find_longest_match(
        0, len(ka), 0, len(kb))
    return m.size


def flag_internal_tables(files: list) -> list:
    """标记内部转表件（文件作者为 openpyxl / pandas / XlsxWriter 等程序）。"""
    import auth_check
    for f in files:
        try:
            author = (f.get("meta") or {}).get("文件作者", "")
            f["_parsed"] = (auth_check.file_kind(f.get("path", "")) == "表格类"
                            and auth_check.is_program_table(author))
        except Exception:
            f["_parsed"] = False
    return files


def fold_internal_tables(files: list):
    """把内部转表件折回对应的原件：中间件不具名、不单独计数、只作数据来源。

    客户交的是 PDF 原件，为逐笔比对先在内部转成表格——这张中间表不是客户交的文件，
    报告里不该出现它的名字、也不该把它当独立材料计数。原件自己读不出交易行时，
    由中间件的数据补位，但对外仍以原件的名义出现。
    返回 (可见文件, 折掉的中间件数)。
    """
    visible = [f for f in files if not is_internal_parse(f)]
    hidden = 0
    for p in [f for f in files if is_internal_parse(f)]:
        best, best_score = None, 0
        for q in visible:
            # 两边都有日期窗口时必须时段重叠；某一侧没有窗口（如扫描件读不出表体）时
            # 只按文件名相似度归并，避免中间件逃逸成一份独立文件
            if p.get("start") and q.get("start"):
                if not (p["start"] <= q["end"] and q["start"] <= p["end"]):
                    continue
            # 只认两种情形：文件名带中间件痕迹，或归并对象本身是 PDF/图片原件
            # （客户自己用程序导出的业务表不会被误折进另一份文件）
            marked = any(w in str(p.get("name", "")) for w in _PARSE_NAME_NOISE)
            if not marked:
                try:
                    import auth_check
                    qkind = q.get("_kind") or auth_check.file_kind(q.get("path", ""))
                    q["_kind"] = qkind
                except Exception:
                    qkind = ""
                if qkind == "表格类":
                    continue
            sc = _name_common_len(p.get("name", ""), q.get("name", ""))
            if sc > best_score:
                best, best_score = q, sc
        if best is not None and best_score >= 4:
            if not best.get("records"):
                best["records"] = p.get("records") or []
                best["sheets"] = p.get("sheets") or best.get("sheets")
                best["start"], best["end"] = p.get("start"), p.get("end")
                best["n"] = p.get("n", len(best["records"]))
            hidden += 1
            continue
        # 没有对应原件（上游只给了转表结果）：去掉名字里的中间件痕迹后保留
        p["name"] = clean_display_name(p.get("name", ""))
        visible.append(p)
    return visible, hidden


# ---------------------------------------------------------------- 主流程

def run(args):
    files = []
    for i, p in enumerate(args.file):
        tag = ""
        for t in args.tag:
            if "=" in t:
                k, v = t.split("=", 1)
                if k.strip() in (os.path.basename(p), p, os.path.abspath(p)):
                    tag = v.strip()
        try:
            files.append(load_file(p, tag))
        except Exception as e:
            print(f"[!] 读取失败 {os.path.basename(p)}：{e}", file=sys.stderr)
            sys.exit(2)

    # 内部转表件折回原件：交付物里只出现客户提交的文件
    files, n_internal = fold_internal_tables(flag_internal_tables(files))

    account_map = {}
    if args.account_map:
        am = json.loads(args.account_map)
        account_map = {k: str(v) for k, v in am.items()}

    # ---- 互转记录识别账户身份（忽略文件名 / 抬头位置的账号线索）----
    transfers = find_transfers(files)
    ident_map, ident_meta = derive_identities(files, transfers)
    for k, f in enumerate(files):
        f["ident"] = ident_map.get(k) or {}
        f["valid"] = cross_validate(f, f["ident"]) if f["ident"].get("账号") else {
            "状态": "无参考值", "明细": [], "不一致项": [], "提示": "未通过互转记录识别出账户身份"}
        f["account_src"] = "互转记录" if f["ident"].get("账号") else f.get("account_src", "")

    groups = group_by_account(files, account_map, ident_map)

    # ---- 真伪辨别 + 资料库入库（文件级；必须在账户身份识别之后，开户行/账户才准）----
    auth_res = None
    receipt_res = None
    try:
        import auth_pipeline
        auth_res = auth_pipeline.analyze_files(
            files,
            cur_user=args.owner, cur_tenant=args.tenant,
            library_dir=args.library_dir,
            owner_user=args.owner, owner_tenant=args.tenant,
            enable_library=not args.no_library)
        auth_res["cur_user"] = args.owner
        auth_res["cur_tenant"] = args.tenant
        if auth_res.get("receipts"):
            receipt_res = auth_pipeline.analyze_receipts(
                auth_res["receipts"], files,
                cur_user=args.owner, cur_tenant=args.tenant,
                library_dir=args.library_dir,
                owner_user=args.owner, owner_tenant=args.tenant)
    except Exception as e:
        print(f"[!] 真伪辨别模块未执行：{e}", file=sys.stderr)
        auth_res = auth_res or {"receipts": [], "library": None, "library_records": []}

    # 资料库归属闭环：owner/tenant 缺任一项 → 权限判定必然悬空，必须显式告警
    lib_links = {}
    for kv in (getattr(args, "lib_link", None) or []):
        if "=" in kv:
            k, v = kv.split("=", 1)
            lib_links[k.strip()] = v.strip()
    auth_res["lib_links"] = lib_links
    auth_res["归属参数缺失"] = bool(not args.owner or not args.tenant)
    if auth_res["归属参数缺失"]:
        print("[!] 未传 --owner/--tenant：资料库归属无法登记，权限等级将判为「归属不明-需人工确认」，"
              "对外出件前须补传参数后重跑入库", file=sys.stderr)

    if args.mode == "probe":
        out = {"files": [{k: v for k, v in f.items() if k not in ("records", "auth")}
                         for f in files],
               "ident_meta": ident_meta,
               "groups": {k: [f["name"] for f in v] for k, v in groups.items()}}
        print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
        return 0

    pairs_result = []
    if getattr(args, "report_style", "tpl") == "tpl":
        pair_iter = build_pairs_chain(groups, allow_unknown_pairing=args.allow_unknown_pairing)
    else:
        pair_iter = build_pairs(groups, allow_unknown_pairing=args.allow_unknown_pairing)
    for base, other in pair_iter:
        ov_start = max(base["start"], other["start"])
        ov_end = min(base["end"], other["end"])
        if ov_start > ov_end:
            print(f"[!] {base['name']} 与 {other['name']} 无重叠时段，跳过", file=sys.stderr)
            continue
        res = compare_pair(base["records"], other["records"], ov_start, ov_end)
        res["start"], res["end"] = ov_start, ov_end
        pairs_result.append({"group": base["group"], "a": base, "b": other, "res": res})

    os.makedirs(args.out_dir, exist_ok=True)
    report_name = args.report_name
    if not os.path.splitext(report_name)[1]:
        report_name += ".xlsx"          # 漏写扩展名会产出 Excel 打不开的文件
    xlsx_path = os.path.join(args.out_dir, report_name)
    note = " ".join(args.note) if args.note else ""
    write_report(xlsx_path, None, files, pairs_result, note,
                 auth_res=auth_res, receipt_res=receipt_res,
                 transfers=transfers, ident_meta=ident_meta,
                 style=getattr(args, "report_style", "tpl"))
    paired_ids = set()
    for p in pairs_result:
        paired_ids.add(id(p["a"]))
        paired_ids.add(id(p["b"]))
    unpaired = [f for f in files if id(f) not in paired_ids]

    def _rate(r):
        return round(r["rate"], 4) if r.get("rate") is not None else None

    summary = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "ident_meta": ident_meta,
        "files": [{"name": f["name"], "group": f["group"], "tag": f.get("tag", ""),
                   "start": fmt_date(f.get("txn_start") or f["start"]),
                   "end": fmt_date(f.get("txn_end") or f["end"]), "rows": f["n"],
                   "文件作者": (f.get("meta") or {}).get("文件作者", META_ABSENT),
                   "最后修改者": (f.get("meta") or {}).get("最后修改者", META_ABSENT),
                   "最后一次修改日期": (f.get("meta") or {}).get("最后一次修改日期", META_ABSENT),
                   "属性来源": (f.get("meta") or {}).get("属性来源", META_ABSENT),
                   "paired": id(f) in paired_ids,
                   "身份": {"账户名": f["ident"].get("账户名", ""), "账号": f["ident"].get("账号", ""),
                            "开户行": f["ident"].get("开户行", ""), "置信": f["ident"].get("置信", "未识别"),
                            "票数": f["ident"].get("票数", 0), "强票": f["ident"].get("强票", 0)},
                   "身份核对": f.get("valid", {}).get("状态", "无参考值"),
                   "身份核对提示": f.get("valid", {}).get("提示", ""),
                   "真伪辨别": {
                       "文件类别": (f.get("auth") or {}).get("类别", ""),
                       "公式检查": (f.get("auth") or {}).get("公式检查", ""),
                       "属性与印章检查": (f.get("auth") or {}).get("印章检查", ""),
                       "账户关联度": (f.get("auth") or {}).get("关联度", ""),
                       "真实度评分": (f.get("auth") or {}).get("评分", ""),
                       "真实度等级": (f.get("auth") or {}).get("等级", ""),
                       "核验路径": (f.get("auth") or {}).get("核验路径", ""),
                       "资料库对比": (f.get("auth") or {}).get("库对比", ""),
                       "真实性信号": (f.get("auth") or {}).get("信号", []),
                   }}
                  for f in files],
        "unpaired_files": [f["name"] for f in unpaired],
        "pairs": [{
            "group": p["group"], "a": p["a"]["name"], "b": p["b"]["name"],
            "overlap": f"{fmt_date(p['res']['start'])} ~ {fmt_date(p['res']['end'])}",
            "n_a": p["res"]["n_a"], "n_b": p["res"]["n_b"],
            "matched": p["res"]["matched"], "consistent": p["res"]["consistent"],
            "inconsistent": p["res"]["inconsistent"],
            "missing": p["res"]["missing"],
            "missing_a": p["res"]["missing_a"], "missing_b": p["res"]["missing_b"],
            "rate": _rate(p["res"]),
        } for p in pairs_result],
        "total_inconsistent": sum(p["res"]["inconsistent"] for p in pairs_result),
        "total_missing": sum(p["res"]["missing"] for p in pairs_result),
        "report": os.path.abspath(xlsx_path),
    }
    if receipt_res:
        summary["回单核验"] = {
            "份数": receipt_res["same_batch"].get("份数", 0),
            "同批结论": receipt_res["same_batch"].get("结论", ""),
            "信号": receipt_res["same_batch"].get("信号", []),
            "文件": [r["file"]["name"] for r in receipt_res["rows"]],
        }
    if auth_res and auth_res.get("library") is not None:
        lib = auth_res["library"]
        summary["资料库"] = [{
            "原文件名": r.get("原文件名", ""), "归属用户": r.get("归属用户", ""),
            "归属租户": r.get("归属租户", ""), "银行": r.get("银行", ""),
            "格式类": r.get("格式类", ""), "文件类型": r.get("文件类型", ""),
            "用户类型": r.get("用户类型", ""), "真实度评分": r.get("真实度评分", ""),
            "真实度等级": r.get("真实度等级", ""),
            "权限等级": lib_permission(r.get("归属用户", ""), r.get("归属租户", ""),
                                      args.owner, args.tenant),
        } for r in lib.records()]
    json_path = os.path.join(args.out_dir, "summary.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    # ---------------- 控制台摘要
    print("=" * 78)
    print("银行流水回单核验结果")
    print("=" * 78)
    print("【真伪辨别 · 文件级】")
    for f in files:
        au = f.get("auth") or {}
        print(f"  {f['name']}｜{au.get('类别', '—')}｜真实度 {au.get('评级', '—')}")
        print(f"      公式检查：{au.get('公式检查', '—')}")
        print(f"      属性与印章：{au.get('印章检查', '—')}")
        print(f"      账户关联度：{au.get('关联度', '—')}")
        for s in (au.get("信号") or []):
            print(f"      ⚠ {s}")
        if au.get("核验路径"):
            for pth in au["核验路径"].split("\n"):
                print(f"      核验路径：{pth}")
        if au.get("库对比"):
            print(f"      资料库：{au['库对比']}")
    if receipt_res:
        print("-" * 78)
        print("【回单核验】")
        for row in receipt_res["rows"]:
            print(f"  {row['file']['name']}｜{row['银行'] or '银行未识别'}｜{row['用户类型']}"
                  f"｜印章 {row['指纹'].get('印章形态', '—')}")
        print(f"  同批结构：{receipt_res['same_batch'].get('结论', '')}")
        for s in receipt_res["same_batch"].get("信号", []):
            print(f"    ⚠ {s}")
    print("-" * 78)
    print("【互转记录识别的账户身份】（忽略文件名与抬头位置的账号线索）")
    for f in files:
        d = f.get("ident") or {}
        v = f.get("valid") or {}
        flag = "⚠ " if v.get("状态") == "不一致" else ""
        print(f"  {flag}{f['name']}")
        print(f"      账户名：{d.get('账户名') or '未识别'}    账号：{d.get('账号') or '未识别'}"
              f"    开户行：{d.get('开户行') or '未识别'}")
        print(f"      识别依据：互转 {d.get('票数', 0)} 笔（强匹配 {d.get('强票', 0)} 笔），"
              f"置信 {d.get('置信', '未识别')}；与抬头/标题比对：{v.get('状态', '无参考值')}"
              + (f" —— {v.get('提示')}" if v.get("状态") == "不一致" else ""))
        m = f.get("meta") or {}
        print(f"      文件作者：{m.get('文件作者', META_ABSENT)}    "
              f"最后修改者：{m.get('最后修改者', META_ABSENT)}    "
              f"最后一次修改：{m.get('最后一次修改日期', META_ABSENT)}")
    print(f"  互转总计 {ident_meta.get('互转笔数', 0)} 笔；闭环一致 {ident_meta.get('闭环一致', 0)} 笔，"
          f"闭环不符 {ident_meta.get('闭环不符', 0)} 笔")
    print("-" * 78)
    print(f"{'账户':<10}{'比对文件A':<30}{'比对文件B':<30}{'重叠时段':<26}{'一致性'}")
    print("-" * 78)
    for p in pairs_result:
        r = p["res"]
        rate_txt = f"{r['rate']:.2f}%" if r.get("rate") is not None else "无重叠交易可比对"
        print(f"{p['group']:<10}{p['a']['name'][:28]:<30}{p['b']['name'][:28]:<30}"
              f"{fmt_date(r['start'])+'~'+fmt_date(r['end']):<26}{rate_txt}")
    print("-" * 78)
    for p in pairs_result:
        r = p["res"]
        print(f"  {p['group']} / {p['b']['name']}：匹配 {r['matched']} 笔，"
              f"一致 {r['consistent']} 笔，字段不一致 {r['inconsistent']} 笔，"
              f"缺失 {r['missing']} 笔（A有B无 {r['missing_a']} / B有A无 {r['missing_b']}）"
              f"（层级 {r['tier_used']}）")
        for d in r["diffs"][:20]:
            src = d["a"] or d["b"]
            if d["fields"]:
                fl = "；".join(f"{f}: A='{x}' / B='{y}'" for f, x, y in d["fields"])
                print(f"    [{d['type']}] {src['交易日期']} {src['交易时间']} "
                      f"{src['对方户名'][:20]} {src['对方账号']} → {fl}")
            else:
                print(f"    [{d['type']}] {src['交易日期']} {src['交易时间']} "
                      f"{src['对方户名'][:20]} {src['对方账号']} "
                      f"汇出={src['汇出金额']} 汇入={src['汇入金额']}")
    print("=" * 78)
    if unpaired:
        print("[!] 以下文件没有可比对对象（同账户无第二份 / 无重叠时段）：")
        for f in unpaired:
            print(f"    - {f['name']}（账户 {f['group']}，{fmt_date(f['start'])}~{fmt_date(f['end'])}，"
                  f"{f['n']} 笔）→ 需用 --account-map 指定账户后再跑")
        print()
    print(f"报告：{os.path.abspath(xlsx_path)}")
    print(f"摘要：{os.path.abspath(json_path)}")
    return 0


def main():
    ap = argparse.ArgumentParser(description="银行流水回单核验引擎")
    ap.add_argument("--file", action="append", required=True, help="流水/回单文件（可重复）")
    ap.add_argument("--tag", action="append", default=[], help="文件名=来源标签，可重复")
    ap.add_argument("--account-map", default="", help='JSON，如 {"A.xlsx":"6919"}')
    ap.add_argument("--mode", choices=["probe", "compare"], default="compare")
    ap.add_argument("--out-dir", default="./recon_out")
    ap.add_argument("--report-name", default="银行流水回单核验结论.xlsx")
    ap.add_argument("--report-style", choices=["tpl", "lean", "full"], default="tpl",
                    help="tpl（默认，模板三表：核对结论 / 差异明细 / 口径说明）；"
                         "lean：一页结论 + 现场核验清单，只揭示异常；"
                         "full：旧版完整审计（文件概览 / 账户身份核对 / 资料库 / 口径说明）")
    ap.add_argument("--lib-link", action="append", default=[],
                    help="资料库同源样本下载地址，格式 sha1=URL（授权后取得，可重复）")
    ap.add_argument("--note", action="append", default=[], help="报告副标题备注")
    ap.add_argument("--no-unknown-pairing", action="store_true",
                    help="关闭「账户未识别时按区间重叠兜底配对」")
    ap.add_argument("--owner", default="", help="当前用户ID（用于资料库权限判定：同用户可直接给）")
    ap.add_argument("--tenant", default="", help="当前用户所在租户（产业金融等）")
    ap.add_argument("--library-dir", default="",
                    help="资料库根目录（默认 ~/.aily/workspace/library/bank-docs）")
    ap.add_argument("--no-library", action="store_true", help="不入资料库、不做同源样本对比")
    args = ap.parse_args()
    args.allow_unknown_pairing = not args.no_unknown_pairing
    sys.exit(run(args))


if __name__ == "__main__":
    main()
