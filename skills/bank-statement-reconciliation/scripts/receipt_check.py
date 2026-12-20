#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""银行回单（交易回单 / 电子回单）核验。

与流水核对不同，回单是**单笔凭证**，核验关注三件事：

1. **有没有对应的流水** —— 回单只证明「这一笔」，没有流水就无法验证「这一笔是否
   出现在账上、金额与日期是否对得上」。引擎据此给出「建议补充同账户同期间流水」的提示。
2. **同一批回单之间有没有结构异常** —— 同一家银行的回单应当模板一致（页数、纸张、
   字段位置、印章形态、生成工具）。同批回单出现结构差异，是拼接/伪造的典型信号。
3. **与资料库中同银行回单样本的结构比对** —— 用于判断伪造可能性；
   资料库样本按「企业用户 / 个人用户」区分口径。
"""
from __future__ import annotations

import os
import re

import auth_check

RECEIPT_KEYWORDS = ["回单", "交易凭证", "电子回单", "收款凭证", "付款凭证",
                    "记账凭证", "回单凭证", "交易回单", "进账凭证"]
RECEIPT_CONTENT_KEYWORDS = ["回单", "付款人", "收款人", "交易金额", "交易流水号",
                            "记账日期", "电子印章", "业务办理日期", "凭证编号"]


def looks_like_receipt(path: str) -> bool:
    """判断是否银行回单：先看文件名，再看 PDF/文本内容里的回单要素。"""
    stem = os.path.splitext(os.path.basename(path))[0]
    if any(k in stem for k in RECEIPT_KEYWORDS):
        return True
    ext = os.path.splitext(path)[1].lower()
    text = ""
    if ext == ".pdf":
        try:
            import fitz
            doc = fitz.open(path)
            try:
                text = "\n".join(page.get_text("text") for page in doc)
            finally:
                doc.close()
        except Exception:
            return False
    elif ext in (".txt",):
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                text = f.read()
        except Exception:
            return False
    else:
        return False
    hit = sum(1 for k in RECEIPT_CONTENT_KEYWORDS if k in text)
    return hit >= 3


def receipt_fingerprint(path: str) -> dict:
    """回单结构指纹：页数 / 纸张 / 文字形态 / 生成工具 / 要素字段 / 印章形态 / 文本块数。"""
    fp = {"类型": "回单", "页数": 0, "纸张尺寸": "", "文字形态": "", "生成工具": "",
          "要素字段": [], "印章形态": "", "文本块数": 0}
    ext = os.path.splitext(path)[1].lower()
    if ext != ".pdf":
        fp["类型"] = "回单（非PDF）"
        return fp
    try:
        import fitz
        doc = fitz.open(path)
        try:
            fp["页数"] = doc.page_count
            if doc.page_count:
                r = doc[0].rect
                fp["纸张尺寸"] = f"{r.width:.0f}×{r.height:.0f}"
            text = ""
            blocks = 0
            for page in doc:
                text += page.get_text("text")
                blocks += len(page.get_text("blocks"))
            fp["文本块数"] = blocks
            meta = doc.metadata or {}
            fp["生成工具"] = (meta.get("producer") or meta.get("creator") or "").strip()
            fp["要素字段"] = [k for k in RECEIPT_CONTENT_KEYWORDS if k in text]
        finally:
            doc.close()
    except Exception:
        return fp
    info = auth_check.analyze_pdf(path)
    fp["文字形态"] = info.get("文字形态", "")
    fp["印章形态"] = info.get("印章判断", "")
    return fp


def compare_receipts(paths: list) -> dict:
    """同批次多笔回单之间的结构对比（同银行优先，跨银行只提示）。"""
    fps = [(os.path.basename(p), receipt_fingerprint(p)) for p in paths]
    result = {"份数": len(fps), "两两对比": [], "结论": "", "信号": []}
    if len(fps) < 2:
        result["结论"] = "仅 1 份回单，无同批结构可比对"
        return result
    for i in range(len(fps)):
        for j in range(i + 1, len(fps)):
            n1, f1 = fps[i]
            n2, f2 = fps[j]
            diffs = []
            for key, label in (("页数", "页数"), ("纸张尺寸", "纸张尺寸"),
                                ("生成工具", "生成工具"), ("文字形态", "文字形态"),
                                ("印章形态", "印章形态")):
                if f1.get(key) and f2.get(key) and f1[key] != f2[key]:
                    diffs.append(f"{label}不同（本件 {f1[key]} / 另一件 {f2[key]}）")
            e1, e2 = set(f1.get("要素字段") or []), set(f2.get("要素字段") or [])
            if e1 != e2:
                diffs.append("要素字段不同"
                             (f"（多出：{'、'.join(sorted(e1 - e2))}）" if e1 - e2 else "")
                             + (f"（缺少：{'、'.join(sorted(e2 - e1))}）" if e2 - e1 else ""))
            result["两两对比"].append({"A": n1, "B": n2, "差异": diffs or ["结构一致，未见差异"]})
            if diffs:
                result["信号"].append(
                    f"【中】{n1} 与 {n2} 结构存在差异：" + "；".join(diffs)
                    + "（同一家银行的回单通常模板一致，结构差异常见于拼接或分批伪造）")
    if not result["信号"]:
        result["结论"] = f"{len(fps)} 份回单结构一致，未见异常"
    else:
        result["结论"] = f"{len(fps)} 份回单存在 {len(result['信号'])} 处结构差异"
    return result


def cross_check_hint(receipt_period: str = "") -> dict:
    """提示是否需要配套流水做交叉核验。"""
    return {
        "建议": "建议补充同账户、同期间（覆盖回单交易日期）的银行流水文件，做「回单 ↔ 流水」逐笔交叉核验",
        "回单期间": receipt_period or "未取得",
        "缺口": "仅凭回单无法确认该笔是否真实入账、金额与日期是否与账务一致",
    }


def extract_period(text: str) -> str:
    """从回单文本里抽取交易/办理日期区间（形如 2026-01-04 ~ 2026-11-03）。"""
    ds = re.findall(r"(20\d{2})[-/年.](\d{1,2})[-/月.](\d{1,2})", text or "")
    dates = []
    for y, m, d in ds:
        try:
            dates.append(f"{int(y):04d}-{int(m):02d}-{int(d):02d}")
        except Exception:
            continue
    if not dates:
        return ""
    return f"{min(dates)} ~ {max(dates)}"


# ---------------------------------------------------------------- 主体判定 / 取文本

ENTERPRISE_TAGS = ["企业网银", "对公", "单位", "公司", "企业账户", "财务", "结算账户",
                   "一般户", "基本户", "开户许可证", "法定代表人"]
PERSONAL_TAGS = ["个人", "借记卡", "信用卡", "储蓄卡", "身份证", "零钱", "个人账户",
                 "存折", "活期一本通", "卡号"]


def read_text(path: str) -> str:
    """取出 PDF / txt 的纯文本（用于关键词与要素判定）。"""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        try:
            import fitz
            doc = fitz.open(path)
            try:
                return "\n".join(page.get_text("text") for page in doc)
            finally:
                doc.close()
        except Exception:
            return ""
    if ext in (".txt", ".csv"):
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                return f.read()
        except Exception:
            return ""
    return ""


def detect_subject(path: str) -> str:
    """区分企业用户 / 个人用户（回单样本比对时同类型才可比）。"""
    text = read_text(path)
    if not text:
        return "未判定"
    e = sum(1 for k in ENTERPRISE_TAGS if k in text)
    p = sum(1 for k in PERSONAL_TAGS if k in text)
    if e > p and e > 0:
        return "企业用户"
    if p > e and p > 0:
        return "个人用户"
    return "未判定"
