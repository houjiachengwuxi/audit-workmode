#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""模板版核对报告：三张表（核对结论 / 差异明细 / 口径说明）。

版式固定，与《流水文件筛查输出文档》模板一致：

  Sheet1「核对结论」
      一、流水识别与真伪辨别（文件级）  10 列：文件名/账户名/账号/开户行/
          文件作者/最后修改者/最后一次修改日期/真实度评级/异常说明/文件识别
      二、流水文件重叠一致性            10 列：账户名/账号/基准文件/比对文件/
          重叠时段起/重叠时段止/比对笔数/一致性/核对结论/备注
      三、资料库同源样本（授权后可下载）  仅当资料库开启时出现
      四、回单核验                      仅当本批含回单时出现
  Sheet2「差异明细」：重叠时段逐笔比对结果（16 列）
  Sheet3「口径说明」：键值对

三条硬口径：
  1. 真实度评级只有「高 / 中 / 低」三档，单元格分别标绿 / 黄 / 红；
  2. 异常说明不超过 40 字（超出截断加省略号）；
  3. 重叠一致性只出现在「同一账户、相邻两份文件确有重叠」的行上，
     无重叠的相邻文件不体现；差异明细全部落到 Sheet2。
"""
from __future__ import annotations

import math
import os
import re
from datetime import datetime

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

# ---------------------------------------------------------------- 样式常量

HDR_FILL = PatternFill("solid", fgColor="1F4E79")
HDR_FONT = Font(color="FFFFFF", bold=True, size=10)
TITLE_FONT = Font(bold=True, size=13)
BAND_FILL = PatternFill("solid", fgColor="2E75B6")
BAND_FONT = Font(bold=True, size=11, color="FFFFFF")
SUB_FONT = Font(size=9, color="7F7F7F")
BODY = Font(size=10)
BODY_S = Font(size=9)

GRADE_STYLE = {
    "高": ("C6EFCE", "006100"),
    "中": ("FFEB9C", "9C6500"),
    "低": ("FFC7CE", "9C0006"),
}
RED_F, RED_T = PatternFill("solid", fgColor="FCE4E4"), Font(bold=True, color="C00000", size=10)
ORG_F, ORG_T = PatternFill("solid", fgColor="FCE4D6"), Font(bold=True, color="C55A11", size=10)
GRN_F, GRN_T = PatternFill("solid", fgColor="E2EFDA"), Font(bold=True, color="375623", size=10)
THIN = Side(style="thin", color="BFBFBF")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)

W1 = {1: 30, 2: 26, 3: 28, 4: 26, 5: 16, 6: 16, 7: 17, 8: 12, 9: 40, 10: 40}
W2 = {1: 24, 2: 28, 3: 26, 4: 12, 5: 26, 6: 12, 7: 10, 8: 28,
      9: 20, 10: 10, 11: 10, 12: 10, 13: 18, 14: 24, 15: 24, 16: 30}
W3 = {1: 20.875, 2: 100}

ANOMALY_LIMIT = 40

# 银行简称（用于「文件为 X 银行 …」句式）
_BANK_DISP = [
    ("农村商业", "农商银行"), ("农商", "农商银行"), ("农村信用", "农村信用社"),
    ("建设银行", "建设银行"), ("建行", "建设银行"),
    ("中国银行", "中国银行"), ("中行", "中国银行"),
    ("工商银行", "工商银行"), ("工行", "工商银行"),
    ("农业银行", "农业银行"), ("农行", "农业银行"),
    ("招商银行", "招商银行"), ("招行", "招商银行"),
    ("交通银行", "交通银行"), ("交行", "交通银行"),
    ("浦发", "浦发银行"), ("兴业", "兴业银行"), ("民生", "民生银行"),
    ("中信", "中信银行"), ("平安", "平安银行"), ("光大", "光大银行"),
    ("华夏", "华夏银行"), ("邮政储蓄", "邮储银行"), ("邮储", "邮储银行"),
    ("北京银行", "北京银行"), ("长沙银行", "长沙银行"), ("湖南银行", "湖南银行"),
]


# ---------------------------------------------------------------- 基础工具

def dwidth(s) -> int:
    """显示宽度：CJK 记 2。"""
    return sum(2 if ord(ch) > 0x2E7F else 1 for ch in str(s))


def rows_needed(texts, widths) -> int:
    lines = 1
    for txt, w in zip(texts, widths):
        if not txt:
            continue
        avail = max(4, int(w * 0.92))
        lines = max(lines, sum(max(1, int(math.ceil(dwidth(seg) / avail)))
                               for seg in str(txt).split("\n")))
    return lines


def fmt_day(x) -> str:
    if x is None:
        return ""
    if isinstance(x, str):
        s = x.strip()
        if len(s) == 8 and s.isdigit():
            return f"{s[:4]}-{s[4:6]}-{s[6:]}"
        return s
    try:
        return x.strftime("%Y-%m-%d")
    except Exception:
        return ""


def bank_display(f) -> str:
    """文件所属银行的简称：互转识别的开户行 > 真伪模块取到的银行 > 标题银行。"""
    cands = [
        ((f.get("ident") or {}).get("开户行") or ""),
        ((f.get("auth") or {}).get("银行") or ""),
        ((f.get("own") or {}).get("开户行") or {}).get("值", "") or "",
        ((f.get("title") or {}).get("银行") or ""),
    ]
    raw = next((c for c in cands if c), "") or ""
    if not raw:
        # 正文/抬头都取不到银行时，退到文件名（仅取银行名，不取账号）
        raw = os.path.basename(str(f.get("path") or "") or str(f.get("name") or ""))
    raw = re.sub(r"\s+", "", raw)
    for kw, disp in _BANK_DISP:
        if kw in raw:
            return disp
    # 未命中：截掉「股份有限公司 / 有限公司 / 分行 / 支行」等后缀
    out = re.split(r"股份有限公司|有限责任公司|有限公司|营业部|分行|支行", raw)[0]
    return "" if out == raw and not out.endswith(("银行", "信用社")) else out


# ---------------------------------------------------------------- 真实度评级

def _signals(f) -> list:
    au = f.get("auth") or {}
    sigs = list(au.get("信号") or [])
    for k in ("公式信号", "关联信号"):
        if au.get(k):
            sigs.append(au[k])
    if au.get("库差异") and au.get("库对比"):
        pass          # 资料库差异只作比对照据，不进真伪信号
    return sigs


def auth_grade(f) -> str:
    """真实度评级：高 / 中 / 低 三档（不再输出「高可信 / 一般 / 存疑」等）。"""
    au = f.get("auth") or {}
    kind = au.get("类别") or ""
    if str(au.get("真伪判定") or "").startswith("不判定"):
        return "中"          # 程序生成表格：电子章 / 属性时间已丢失，无法电子验真
    sigs = _signals(f)
    if any(s.startswith("【高】") for s in sigs):
        return "低"
    # 拍照件、截图：没有电子章与属性时间可验，取中性
    if kind == "PDF照片类" and not str(f.get("path", "")).lower().endswith(".pdf"):
        return "中"
    if any(s.startswith("【中】") for s in sigs):
        return "中"
    if (f.get("valid") or {}).get("状态") == "不一致":
        return "中"
    return "高"


# ---------------------------------------------------------------- 异常说明（≤40 字）

_ANOM_RULES = [
    (r"公式", "表格含公式，疑人工改写"),
    (r"黑白章|重新排版", "矢量文字配黑白章，疑重排版"),
    (r"相差\s*\d+\s*天", "PDF属性时间与截止日偏差过大"),
    (r"无任何一笔|零往来", "与同批其他账户零互转"),
    (r"账户身份未识别", "账户身份未识别"),
    (r"扫描图片|整页为扫描", "扫描件，印章不作判据"),
]


def anomaly_brief(f, limit: int = ANOMALY_LIMIT) -> str:
    """把各条信号压成不超过 limit 字的短语，多条以「；」连接。"""
    au = f.get("auth") or {}
    sigs = []
    for s in _signals(f):
        # 同一信号可能在多个字段重复登记（信号[] 与 公式信号 同文），先去重再压缩
        if s.startswith(("【高】", "【中】")) and s not in sigs:
            sigs.append(s)
    parts = []
    for s in sigs:
        for pat, short in _ANOM_RULES:
            if re.search(pat, s) and short not in parts:
                parts.append(short)
                break
        else:
            txt = re.sub(r"^【[高初中低提示]+】", "", s).strip()
            txt = re.split(r"[，,。；;：:]", txt)[0]
            if txt and txt not in parts:
                parts.append(txt[:14])
    if str(au.get("真伪判定") or "").startswith("不判定") and "程序生成表格，真伪需核原件" not in parts:
        parts.append("程序生成表格，真伪需核原件")
    if (f.get("valid") or {}).get("状态") == "不一致":
        parts.append("账户信息与抬头不一致")
    if (f.get("auth") or {}).get("类别") == "PDF照片类" and \
            not str(f.get("path", "")).lower().endswith(".pdf") and not parts:
        parts.append("拍照件，无电子章可验")
    if not parts:
        return "未见异常"
    txt = "；".join(parts)
    if len(txt) > limit:
        txt = txt[:limit - 1] + "…"
    return txt


# ---------------------------------------------------------------- 文件识别句式

def ident_sentence(f, is_receipt: bool = False) -> str:
    """「文件为 + 银行 + 资料类型 + 来源 + 文件格式，章的类型」。"""
    bank = bank_display(f)
    au = f.get("auth") or {}
    kind = au.get("类别") or ""
    role = au.get("文件角色") or ""
    ext = os.path.splitext(str(f.get("path", "")))[1].lower()
    doc = "流水回单" if is_receipt else "流水明细"

    if kind == "表格类":
        if role == "内部转表件":
            return f"文件为{bank}客户系统导出的{doc}电子表格，无章"
        word = {".xlsx": "excel", ".xlsm": "excel", ".xls": "excel", ".csv": "csv"}.get(ext, "电子")
        return f"文件为{bank}{word}电子档{doc}，无章"

    info = au.get("pdf_info") or {}
    if info:
        text_form = info.get("文字形态") or ""
        seal = info.get("印章判断") or ""
        red = "红" in seal
        black = ("黑白" in seal) or ("黑章" in seal)
        if "矢量文字" in text_form:
            tail = "红章" if red else ("黑章" if black else "无章")
            if is_receipt:
                return f"文件为{bank}{doc}电子档原件，{tail}"
            return f"文件为{bank}网银下载的{doc}原文件，{tail}"
        if "扫描" in text_form:
            if red:
                return f"文件为{bank}现场打印的{doc}的扫描件，红章"
            if black:
                return f"文件为{bank}网银下载的{doc}打印后的扫描件，黑章"
            return f"文件为{bank}现场打印的{doc}的扫描件，无章"

    if kind == "PDF照片类":
        tail = "红章" if au.get("图片红章") else "无章"
        return f"文件为{bank}{doc}打印版拍照件，{tail}"

    return f"文件为{bank}{doc}，格式未能识别"



# ---------------------------------------------------------------- 资料库同源样本

def _norm_txt(s) -> str:
    return re.sub(r"\s+", "", str(s or ""))


def _rec_period(rec) -> str:
    return str(rec.get("起止日期") or "")


def _period_overlap(rec, f) -> str:
    """样本期间与当前文件期间是否重叠。"""
    raw = _rec_period(rec)
    if "~" not in raw:
        return ""
    a, b = [x.strip() for x in raw.split("~", 1)]
    s0, s1 = fmt_day(f.get("txn_start") or f.get("start")), fmt_day(f.get("txn_end") or f.get("end"))
    if not (a and b and s0 and s1):
        return ""
    return "重叠" if max(a, s0) <= min(b, s1) else "不重叠"


def same_source_rows(files, cur_user="", cur_tenant="", lib_links=None) -> list:
    """列出资料库里与当前文件同源的样本（同银行 + 同账户 + 同格式 + 同账户性质）。

    返回 [{file, sample, perm, period, link, note}]
    """
    import library as lib_mod
    lib_links = lib_links or {}
    rows = []
    for f in files:
        au = f.get("auth") or {}
        samples = au.get("库样本") or []
        if not samples:
            continue
        acct = (f.get("ident") or {}).get("账户名") or f.get("account") or ""
        bk = lib_mod.bank_key(au.get("银行") or "")
        try:
            from auth_pipeline import _acct_type
            atype = _acct_type(acct)
        except Exception:
            atype = ""
        try:
            fp = lib_mod.build_fingerprint(f["path"])
        except Exception:
            fp = {}
        for s in samples:
            if bk and lib_mod.bank_key(s.get("银行") or "") != bk:
                continue
            sacct = s.get("账户") or ""
            if acct and sacct and _norm_txt(acct) != _norm_txt(sacct):
                continue
            if s.get("格式类") and au.get("类别") and s["格式类"] != au["类别"]:
                continue
            sat = s.get("账户类型") or ""
            if atype and sat and atype != sat:
                continue
            perm = lib_mod.permission_level(
                s.get("归属用户", ""), s.get("归属租户", ""), cur_user, cur_tenant)
            sha = s.get("sha1", "")
            link = lib_links.get(sha, "")
            if perm.startswith("同一用户"):
                link_txt = link or "未提供（可将库内副本上传云盘后填入下载地址）"
            elif perm.startswith("同租户"):
                link_txt = link or "需向归属用户取得授权后提供"
            else:
                link_txt = "不提供（" + perm + "）"
                link = ""
            try:
                cmp = lib_mod.Library.compare_fingerprint(fp, [s])
                note = "；".join(cmp[0].get("差异") or []) if cmp else ""
            except Exception:
                note = ""
            rows.append({
                "file": f, "sample": s, "perm": perm,
                "period": _rec_period(s), "overlap": _period_overlap(s, f),
                "link": link_txt, "note": note or "结构一致，未见差异",
            })
    return rows


# ---------------------------------------------------------------- 报告主体

def write(path, files, pairs, tags_note="", auth_res=None, receipt_res=None,
          transfers=None, ident_meta=None, lib_links=None):
    """按模板生成三张表。"""
    lib_links = lib_links or (auth_res or {}).get("lib_links") or {}
    cur_user = (auth_res or {}).get("cur_user", "")
    cur_tenant = (auth_res or {}).get("cur_tenant", "")
    receipts = {id(f) for f in ((auth_res or {}).get("receipts") or [])}

    wb = Workbook()
    ws = wb.active
    ws.title = "核对结论"
    NC = 10

    def put(row, col, val, font=BODY, fill=None, align="left", wrap=True, fmt=None):
        c = ws.cell(row=row, column=col, value=val)
        c.font = font
        if fill is not None:
            c.fill = fill
        c.alignment = Alignment(horizontal=align, vertical="center", wrap_text=wrap)
        c.border = BORDER
        if fmt:
            c.number_format = fmt
        return c

    def merge_row(row, c1, c2, val, font=BODY, fill=None, align="left", height=None):
        put(row, c1, val, font=font, fill=fill, align=align)
        for c in range(c1 + 1, c2 + 1):
            cc = ws.cell(row=row, column=c)
            cc.border = BORDER
            if fill is not None:
                cc.fill = fill
        if c2 > c1:
            ws.merge_cells(start_row=row, start_column=c1, end_row=row, end_column=c2)
        if height:
            ws.row_dimensions[row].height = height
        return row

    def band(row, text):
        merge_row(row, 1, NC, text, font=BAND_FONT, fill=BAND_FILL, height=22)

    def header(row, cols):
        for c, h in enumerate(cols, 1):
            put(row, c, h, font=HDR_FONT, fill=HDR_FILL, align="center")
        ws.row_dimensions[row].height = 38

    # ---------------- 标题 + 一、文件级 ----------------
    merge_row(1, 1, NC, "银行流水回单核验报告", font=TITLE_FONT, align="center", height=32)
    band(2, "一、流水识别与真伪辨别（文件级）")
    header(3, ["文件名", "账户名", "账号", "开户行", "文件作者", "最后修改者",
               "最后一次修改日期", "真实度评级", "异常说明", "文件识别"])

    r = 4
    for f in files:
        au = f.get("auth") or {}
        ident = f.get("ident") or {}
        meta = f.get("meta") or {}
        grade = auth_grade(f)
        put(r, 1, f["name"], font=BODY)
        put(r, 2, ident.get("账户名") or f.get("account") or "未识别", font=BODY)
        put(r, 3, ident.get("账号") or f.get("account") or "未识别", font=BODY, align="center")
        put(r, 4, ident.get("开户行") or bank_display(f) or "未识别", font=BODY)
        put(r, 5, meta.get("文件作者") or "无记录", font=BODY_S)
        put(r, 6, meta.get("最后修改者") or "无记录", font=BODY_S)
        put(r, 7, meta.get("最后一次修改日期") or "无记录", font=BODY_S, align="center")
        fill_c, font_c = GRADE_STYLE[grade]
        put(r, 8, grade, font=Font(bold=True, size=11, color=font_c),
            fill=PatternFill("solid", fgColor=fill_c), align="center")
        put(r, 9, anomaly_brief(f), font=BODY_S)
        put(r, 10, ident_sentence(f, is_receipt=id(f) in receipts), font=BODY_S)
        ws.row_dimensions[r].height = max(30, min(rows_needed(
            [ws.cell(row=r, column=c).value for c in (2, 4, 9, 10)],
            [W1[2], W1[4], W1[9], W1[10]]), 6) * 14 + 8)
        r += 1

    # ---------------- 二、账户级重叠一致性 ----------------
    r += 1
    band(r, "二、流水文件重叠一致性")
    r += 1
    header(r, ["账户名", "账号", "基准文件", "比对文件", "重叠时段起", "重叠时段止",
               "比对笔数", "一致性", "核对结论", "备注"])
    hdr2 = r
    r += 1

    def acct_of(p):
        for f in (p["a"], p["b"]):
            d = f.get("ident") or {}
            if d.get("账号"):
                return d.get("账户名") or "未识别", d.get("账号")
        grp = str(p.get("group") or "")
        if grp and grp not in ("未识别账户", "未识别", "未指定"):
            return "未识别", grp
        return "未识别账户", "未识别"

    if not pairs:
        merge_row(r, 1, NC, "本批无「同一账户且期间有重叠」的文件对，不做逐笔比对",
                  font=BODY_S, align="center", height=24)
        r += 1
    for p in pairs:
        res = p["res"]
        nm, ac = acct_of(p)
        put(r, 1, nm, font=BODY)
        put(r, 2, ac, font=BODY, align="center")
        put(r, 3, p["a"]["name"], font=BODY_S)
        put(r, 4, p["b"]["name"], font=BODY_S)
        put(r, 5, fmt_day(res["start"]), font=BODY_S, align="center")
        put(r, 6, fmt_day(res["end"]), font=BODY_S, align="center")
        put(r, 7, res["matched"], font=BODY_S, align="center", fmt="0")

        rate = res.get("rate")
        if rate is None:
            put(r, 8, None, align="center")
        else:
            put(r, 8, round(rate / 100.0, 4), font=BODY_S, align="center", fmt="0.00%")

        ninc, nmiss = res["inconsistent"], res["missing"]
        if ninc and nmiss:
            concl, cf, ct = f"{ninc} 处字段不一致，{nmiss} 处【缺失】", RED_F, RED_T
        elif ninc:
            concl, cf, ct = f"{ninc} 处字段不一致", RED_F, RED_T
        elif nmiss:
            concl, cf, ct = f"{nmiss} 处【缺失】", ORG_F, ORG_T
        elif res["matched"]:
            concl, cf, ct = "完全一致", GRN_F, GRN_T
        else:
            concl, cf, ct = "无可配对交易", None, BODY_S
        put(r, 9, concl, font=ct or BODY_S, fill=cf, align="center")

        notes = []
        if res.get("tier_used"):
            top = max(res["tier_used"].items(), key=lambda kv: kv[1])
            notes.append(f"主匹配层级 {top[0]}")
        if res["missing_a"] or res["missing_b"]:
            notes.append(f"缺失 A有B无 {res['missing_a']} / B有A无 {res['missing_b']}")
        if not res["matched"]:
            notes.append("重叠时段内无同笔交易")
        put(r, 10, "；".join(notes), font=BODY_S)
        ws.row_dimensions[r].height = max(28, min(rows_needed(
            [nm, p["a"]["name"], p["b"]["name"], concl, "；".join(notes)],
            [W1[1], W1[3], W1[4], W1[9], W1[10]]), 6) * 14 + 8)
        r += 1



    # ---------------- 三、资料库同源样本 ----------------
    src_rows = same_source_rows(files, cur_user, cur_tenant, lib_links) \
        if (auth_res and auth_res.get("library") is not None) else []
    if src_rows:
        # 同一文件最多列 2 条样本：期间重叠的优先，其余按原名排序
        kept, cnt = [], {}
        for row in sorted(src_rows, key=lambda x: (x["overlap"] != "重叠", x["file"]["name"])):
            k = row["file"]["name"]
            if cnt.get(k, 0) >= 2:
                continue
            cnt[k] = cnt.get(k, 0) + 1
            kept.append(row)
        src_rows = kept
    lib_on = bool(auth_res and auth_res.get("library") is not None)
    if lib_on:
        r += 1
        band(r, "三、资料库同源样本（同银行、同账户、同格式；授权后可下载比对）")
        r += 1
        put(r, 1, "文件名", font=HDR_FONT, fill=HDR_FILL, align="center")
        put(r, 2, "同源样本", font=HDR_FONT, fill=HDR_FILL, align="center")
        put(r, 3, "归属与授权", font=HDR_FONT, fill=HDR_FILL, align="center")
        put(r, 4, "样本期间", font=HDR_FONT, fill=HDR_FILL, align="center")
        for c in range(5, 10):
            put(r, c, None, font=HDR_FONT, fill=HDR_FILL, align="center")
        put(r, 5, "下载地址", font=HDR_FONT, fill=HDR_FILL, align="center")
        ws.merge_cells(start_row=r, start_column=5, end_row=r, end_column=9)
        put(r, 10, "比对结论", font=HDR_FONT, fill=HDR_FILL, align="center")
        ws.row_dimensions[r].height = 30
        r += 1
        if not src_rows:
            merge_row(r, 1, NC,
                      "资料库未检出同源流水（只比同银行、同账户、同格式、同账户性质的文件）",
                      font=BODY_S, align="center", height=22)
            r += 1
        for row in src_rows:
            put(r, 1, row["file"]["name"], font=BODY_S)
            put(r, 2, row["sample"].get("原文件名") or "—", font=BODY_S)
            put(r, 3, row["perm"], font=BODY_S)
            put(r, 4, (row["period"] + ("（" + row["overlap"] + "）" if row["overlap"] else "")),
                font=BODY_S, align="center")
            put(r, 5, row["link"], font=BODY_S, align="left")
            for c in range(6, 10):
                put(r, c, None)
            ws.merge_cells(start_row=r, start_column=5, end_row=r, end_column=9)
            put(r, 10, row["note"], font=BODY_S)
            period_txt = row["period"] + ("（" + row["overlap"] + "）" if row["overlap"] else "")
            ws.row_dimensions[r].height = max(30, min(rows_needed(
                [row["file"]["name"], row["sample"].get("原文件名", ""), row["perm"],
                 period_txt, row["link"], row["note"]],
                [W1[1], W1[2], W1[3], W1[4], sum(W1[c] for c in range(5, 10)), W1[10]]), 6) * 14 + 8)
            r += 1

    # ---------------- 四、回单核验 ----------------
    if receipt_res and receipt_res.get("rows"):
        r += 1
        band(r, "四、回单核验")
        r += 1
        put(r, 1, "回单文件", font=HDR_FONT, fill=HDR_FILL, align="center")
        put(r, 2, "印章形态", font=HDR_FONT, fill=HDR_FILL, align="center")
        put(r, 3, "同批结构对比", font=HDR_FONT, fill=HDR_FILL, align="center")
        put(r, 4, None, font=HDR_FONT, fill=HDR_FILL)
        ws.merge_cells(start_row=r, start_column=3, end_row=r, end_column=4)
        for c in range(5, 11):
            put(r, c, None, font=HDR_FONT, fill=HDR_FILL)
        put(r, 5, "建议", font=HDR_FONT, fill=HDR_FILL, align="center")
        ws.merge_cells(start_row=r, start_column=5, end_row=r, end_column=10)
        ws.row_dimensions[r].height = 26
        r += 1
        sig = receipt_res.get("same_batch", {}).get("信号") or []
        for row in receipt_res["rows"]:
            put(r, 1, row["file"]["name"], font=BODY_S)
            put(r, 2, row["指纹"].get("印章形态") or "—", font=BODY_S, align="center")
            put(r, 3, "\n".join(sig) if sig else "同批模板一致", font=BODY_S)
            put(r, 4, None)
            ws.merge_cells(start_row=r, start_column=3, end_row=r, end_column=4)
            put(r, 5, (row.get("补充流水建议") or {}).get("建议", "—"), font=BODY_S)
            for c in range(6, 11):
                put(r, c, None)
            ws.merge_cells(start_row=r, start_column=5, end_row=r, end_column=10)
            ws.row_dimensions[r].height = max(30, min(rows_needed(
                [row["file"]["name"], "\n".join(sig), (row.get("补充流水建议") or {}).get("建议", "")],
                [W1[1], W1[3] + W1[4], sum(W1[c] for c in range(5, 11))]), 6) * 14 + 8)
            r += 1

    # ---------------- 脚注 ----------------
    r += 1
    foot_row = r
    grades = [auth_grade(f) for f in files]
    cnt = {g: grades.count(g) for g in ("高", "中", "低")}
    banks = {bank_display(f) for f in files}
    n_acct = len({(f.get("ident") or {}).get("账号") or f.get("group") for f in files})
    foot = (f"本批 {len(files)} 份文件、{len(banks)} 家银行、{n_acct} 个账户；"
            f"真实度评级 高 {cnt['高']} / 中 {cnt['中']} / 低 {cnt['低']}"
            "（高=未检出异常信号，中=存疑点或无法电子验真，低=检出高等级异常信号）；"
            "字段不一致与缺失逐笔见「差异明细」页；"
            f"生成时间 {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    if tags_note:
        foot += f"；来源标注：{tags_note}"
    if (auth_res or {}).get("归属参数缺失"):
        foot += "；注意：未传 --owner/--tenant，资料库归属未登记、权限判为「归属不明」，须补传后重跑"
    merge_row(foot_row, 1, NC, foot, font=SUB_FONT, height=max(16, rows_needed(
        [foot], [sum(W1.values())]) * 13 + 4))

    for c, w in W1.items():
        ws.column_dimensions[get_column_letter(c)].width = w
    ws.freeze_panes = ws.cell(row=4, column=1)

    # ---------------- Sheet2 差异明细 ----------------
    ws2 = wb.create_sheet("差异明细")
    NC2 = 16
    ws2.cell(row=1, column=1, value="差异明细（重叠时段逐笔比对结果）")
    ws2.cell(row=1, column=1).font = TITLE_FONT
    ws2.cell(row=1, column=1).alignment = Alignment(horizontal="center", vertical="center")
    ws2.merge_cells(start_row=1, start_column=1, end_row=1, end_column=NC2)
    ws2.row_dimensions[1].height = 30
    sub = ("「字段不一致」（红底）逐字段列示 A 值 / B 值；「缺失（A有B无）/（B有A无）」（橙底）"
           "标明该笔只出现在哪份文件，多因分次下载后手工合并遗漏，不计入一致性分母")
    ws2.cell(row=2, column=1, value=sub)
    ws2.cell(row=2, column=1).font = SUB_FONT
    ws2.cell(row=2, column=1).alignment = Alignment(wrap_text=True, vertical="center")
    ws2.merge_cells(start_row=2, start_column=1, end_row=2, end_column=NC2)
    ws2.row_dimensions[2].height = max(24, min(rows_needed([sub], [sum(W2.values())]), 3) * 12 + 10)

    h2 = ["账户", "比对文件A", "比对文件B", "差异类型", "匹配层级", "交易日期", "交易时间",
          "对方户名", "对方账号", "汇出金额", "汇入金额", "余额", "差异字段", "A值", "B值", "备注"]
    for c, h in enumerate(h2, 1):
        cc = ws2.cell(row=3, column=c, value=h)
        cc.font, cc.fill = HDR_FONT, HDR_FILL
        cc.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cc.border = BORDER
    ws2.row_dimensions[3].height = 30

    def amt(v):
        s = str(v).replace(",", "").strip()
        if not s or s in ("-", "—", "None", "nan", "NaN"):
            return None          # 空缺不写 0，避免把「无此方向金额」误读成 0 元
        try:
            return float(s)
        except Exception:
            return None

    r2 = 4
    n_field_rows = n_miss_rows = 0
    for p in pairs:
        res = p["res"]
        nm, _ac = acct_of(p)
        gname = nm if nm and not str(nm).startswith("未识别") else p["group"]
        for d in res["diffs"]:
            src = d["a"] or d["b"]
            base = [gname, p["a"]["name"], p["b"]["name"], d["type"], d["tier"],
                    fmt_day(src["交易日期"]), str(src.get("交易时间") or ""),
                    src.get("对方户名") or "", src.get("对方账号") or "",
                    amt(src.get("汇出金额")), amt(src.get("汇入金额")), amt(src.get("余额"))]
            if d["fields"]:
                for fld, va, vb in d["fields"]:
                    vals = base + [fld, va, vb, "同一笔交易，两份文件取值不同"]
                    for c, v in enumerate(vals, 1):
                        cc = ws2.cell(row=r2, column=c, value=v)
                        cc.font = BODY_S
                        cc.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
                        cc.border = BORDER
                        if c in (10, 11, 12):
                            cc.number_format = "#,##0.00"
                    ws2.cell(row=r2, column=4).fill = RED_F
                    n_field_rows += 1
                    r2 += 1
            else:
                tip = ("该笔仅出现在 A（B 无对应记录）" if d["a"] else "该笔仅出现在 B（A 无对应记录）")
                vals = base + ["", "", "", tip]
                for c, v in enumerate(vals, 1):
                    cc = ws2.cell(row=r2, column=c, value=v)
                    cc.font = BODY_S
                    cc.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
                    cc.border = BORDER
                    if c in (10, 11, 12):
                        cc.number_format = "#,##0.00"
                ws2.cell(row=r2, column=4).fill = ORG_F
                n_miss_rows += 1
                r2 += 1
    # 数据行按内容实算行高：wrap_text 下 Excel 不会自动撑高，9pt 中文会被压成一行半
    for rr in range(4, r2):
        vals = [ws2.cell(row=rr, column=c).value for c in range(1, NC2 + 1)]
        ws2.row_dimensions[rr].height = max(
            20, min(rows_needed(vals, [W2[c] for c in range(1, NC2 + 1)]), 4) * 13 + 6)

    if r2 == 4:
        ws2.cell(row=4, column=1, value="本批重叠时段内未检出字段不一致或缺失")
        ws2.cell(row=4, column=1).font = BODY_S
        ws2.merge_cells(start_row=4, start_column=1, end_row=4, end_column=NC2)
    else:
        ws2.cell(row=r2 + 1, column=1,
                 value=f"差异合计：字段不一致 {n_field_rows} 条、缺失 {n_miss_rows} 条")
        ws2.cell(row=r2 + 1, column=1).font = Font(bold=True, size=10, color="1F4E79")
        ws2.merge_cells(start_row=r2 + 1, start_column=1, end_row=r2 + 1, end_column=NC2)
    for c, w in W2.items():
        ws2.column_dimensions[get_column_letter(c)].width = w
    ws2.freeze_panes = ws2.cell(row=4, column=1)



    # ---------------- Sheet3 口径说明 ----------------
    ws3 = wb.create_sheet("口径说明")
    ws3.cell(row=1, column=1, value="口径说明")
    ws3.cell(row=1, column=1).font = TITLE_FONT
    ws3.cell(row=1, column=1).alignment = Alignment(horizontal="center", vertical="center")
    ws3.merge_cells(start_row=1, start_column=1, end_row=1, end_column=2)
    ws3.row_dimensions[1].height = 28
    ws3.cell(row=2, column=1,
             value="账户分组、重叠配对、匹配层级、一致性算法、真伪评级与字段比对口径")
    ws3.cell(row=2, column=1).font = SUB_FONT
    ws3.cell(row=2, column=1).alignment = Alignment(horizontal="center", vertical="center")
    ws3.merge_cells(start_row=2, start_column=1, end_row=2, end_column=2)

    notes = [
        ("核对对象", "同一账户下多份流水文件在「重叠时段」内的逐笔比对"),
        ("账户识别", "账户名 / 账号 / 开户行三要素一律由跨文件「互转记录」推导，不采信文件名与抬头位置的账号线索；识别结果展示在「核对结论」前 3 列"),
        ("互转判定", "X 的汇出记录与 Y 的汇入记录「同日期 + 同金额」→ 互转候选；X 记录里的对方账号 / 对方户名 / 对方开户行即 Y 的三要素，反之亦然"),
        ("自校验剔除", "若被认领的账号出现在该文件自己的「对方账号」集合中，说明它只是本行的普通对手方（同账户的两个版本极易撞出同日同额），此类候选一律剔除"),
        ("投票与置信", "逐票累加（强票权重 ×2：双方均有时间且相差 ≤10 分钟），按「强票×2+票 → 交叉支持文件数 → 对手文件数」排序取第一；票 ≥2 且有交叉支持或与本方账号一致 → 置信高，票 ≥2 → 中，票 =1 → 低，0 → 未识别"),
        ("闭环校验", "互转双方各自推导出的账号必须彼此印证（甲认领乙 = 乙认领甲）；闭环不符的配对计入统计但不改变投票结果"),
        ("交叉校验", "推导出的三要素与文件抬头块 / 文件标题逐项比对；任一要素不一致 → 该文件「异常说明」标注「账户信息与抬头不一致」"),
        ("无参考值规则", "抬头或标题对某一要素没有可参考的值（如无抬头、标题只含银行不含账号）→ 记「无参考值」，不计入不一致"),
        ("账号比对", "标题中只有账号尾号时按尾号匹配；标题数字先剔除日期串后提取，避免把文件名日期误当账号"),
        ("账户分组", "分组优先级：--account-map 人工指定 > 互转记录识别的账号 > 工作表名 / 文件名线索（仅兜底）"),
        ("重叠配对", "同一账户的多份文件按交易起始日排序，只有「相邻两份文件期间确有重叠」才成对一行（A-B、B-C 各一行）；相邻两份无重叠则不体现该对，也不跳到更远的文件硬凑；单个文件不单独成行"),
        ("重叠时段", "同账户两文件区间交集：起 = max(两者起始日)，止 = min(两者结束日)"),
        ("匹配层级", "A=日期+时间+对方账号+金额；B=日期+对方账号+金额；C=日期+金额+时间；D=日期+时间+金额绝对值；E=日期+时间+对方账号+对方户名（忽略金额，用于捕捉金额变动）。逐层放宽，直到配平"),
        ("一致性算法", "可对上号的交易数记为「比对笔数」；其中字段取值完全相同的记为一致，取值不同的记为字段不一致；一致性 = 一致笔数 ÷ 比对笔数。单边缺失属「缺失」，不计入一致性分母、不拉低比例"),
        ("缺失与不一致", "【字段不一致】红底：同一笔交易双方字段取值不同，指同一事实的数据冲突；【缺失】橙底：该笔交易只出现在一份文件中，可能是下载不完整或手工合并遗漏，本身不构成造假定性，但属异常形态，逐条列出供人工核实"),
        ("差异类型", "字段不一致 = 同一笔交易存在字段取值不同（红底）；缺失（A有B无）/ 缺失（B有A无）= 该笔交易在重叠时段只出现在一份文件中（橙底）"),
        ("判据与证据来源", "真伪识别拆成两条腿、各看各的证据：印章颜色、矢量文字形态、PDF 属性时间、生成工具、表格公式属于「视觉与文件逻辑」层，只对原件（PDF / 银行系统直出表格）判定——转表件（文件作者为 openpyxl、pandas、xlsxwriter 等）在转表时已丢失这些特征，一律标「不判定」，不评分"),
        ("真伪辨别·公式", "表格类（.xlsx/.xlsm/.csv）流水不应含任何公式——银行导出件是数据快照。检出公式判为「低」评级（文件被人工编辑或拼接过）；.xls 为老版二进制格式，xlrd 读不到公式本身，一律记「不可检测」并提示转 .xlsx 复检，不假装干净"),
        ("真伪辨别·PDF属性", "读 PDF 内嵌属性（创建 / 修改时间、生成工具）与流水截止日比对，偏差超过 30 天记为「中」评级（导出后被改动或以旧件改期）"),
        ("真伪辨别·矢量文字与印章", "银行系统直出件应为「矢量文字 + 鲜红电子章」。若正文为矢量文字（有文本对象）而印章区域只有黑白灰像素、无红色像素，说明是扫描后重新排版——伪造可能性高，判「低」评级；若整页本身是扫描图（无文本对象），印章颜色不具判据，只作提示、不降级"),
        ("真实度评级", "只输出「高 / 中 / 低」三档，单元格分别标绿（C6EFCE）/ 黄（FFEB9C）/ 红（FFC7CE）：高 = 未检出高 / 中等级异常信号（表格类原件还需无公式）；中 = 检出中等级信号、或文件无法电子验真（程序生成表格、拍照件、账户与抬头不一致）；低 = 检出高等级信号（含公式、矢量文字配黑白章）"),
        ("异常说明", "取该文件全部高 / 中等级信号压缩成短语，多条以「；」连接，全长不超过 40 字，超出截断并加省略号；无异常写「未见异常」"),
        ("文件识别", "句式「文件为 + 银行 + 资料类型 + 来源 + 文件格式，章的类型」，例：文件为工商银行excel电子档流水明细，无章；文件为交通银行网银下载的流水明细原文件，红章；文件为交通银行现场打印的流水的扫描件，红章；文件为交通银行网银下载的流水明细打印后的扫描件，黑章；文件为浦发银行流水回单电子档原件，红章；文件为建设银行流水回单打印版拍照件，无章"),
        ("账户关联度", "同一批流水覆盖 ≥3 个账户时，与其它账户零往来的账户属异常，账户数越多零往来越可疑，列入「异常说明」"),
        ("资料库", "全部经手文件（流水、银行回单）按内容寻址入库，同一文件不重复建档，并记录真实性信号与真实度评级（高 / 中 / 低，与「核对结论」页一致）；文件真伪存疑时，与资料库中同银行、同格式类的历史样本比对结构指纹（表头字段、是否含公式、生成工具、页数、纸张尺寸、文字形态）"),
        ("资料库同源样本", "同源 = 同银行（按银行族归一）+ 同账户名 + 同格式类 + 同账户性质（公账/私账）；命中即列在「核对结论」第三块，通过权限校验后给出该样本的下载地址，供人工点击下载自行比对；无同源样本时该块只写一行说明"),
        ("资料库权限", "同一用户上传的文件可直接提供给当前用户；资料库文件归属用户与当前用户不同但同属本租户时，必须先通过飞书 IM 向归属用户征询同意，取得授权后方可提供下载地址；归属用户不在本组织（跨租户）则不代劳，请归属用户自行转发；归属用户已离职或无法联系时，请示授权其上级，逐级上溯"),
        ("核对结论·上表列", "上表为文件级真伪辨别，固定 10 列：文件名 / 账户名 / 账号 / 开户行 / 文件作者 / 最后修改者 / 最后一次修改日期 / 真实度评级 / 异常说明 / 文件识别。文件作者等三列取自文件内嵌属性，无属性记「无记录」"),
        ("核对结论·下表列", "下表为账户级比对一致性，固定 10 列：账户名 / 账号 / 基准文件 / 比对文件 / 重叠时段起 / 重叠时段止 / 比对笔数 / 一致性 / 核对结论 / 备注。缺失与字段不一致的笔数直接写进「核对结论」，逐笔明细在「差异明细」页"),
        ("银行验真路径", "按开户行名称匹配各行官方验真入口（电子印章查验 / 电子回单验证 / 业务验证 / 微信银行公众号 / 柜面核验），引擎不代为提交；需登录或线下柜面的路径由核查人自行操作"),
        ("回单核验", "收到银行回单时：① 提示补充同账户同期间流水做「回单 ↔ 流水」逐笔交叉核验；② 同一家银行的多笔回单两两比对结构（页数 / 纸张 / 生成工具 / 文字形态 / 印章形态 / 要素字段），模板不一致提示拼接或分批伪造；③ 与资料库同银行回单样本比对，区分企业用户与个人用户（同类型才具可比性），并按同一套权限口径提供"),
        ("文件作者等", "「文件作者」「最后修改者」「最后一次修改日期」取自流水文件自身的内嵌文档属性（.xlsx 读 docProps/core.xml 的 dc:creator / cp:lastModifiedBy / dcterms:modified；.xls 读 OLE SummaryInformation；PDF 读 Info 字典），与内容无关，仅作辅助线索"),
        ("字段一致性", "对方户名 / 对方账号 / 汇出金额 / 汇入金额 / 余额 / 用途 / 摘要 / 对方银行名称 / 凭证 / 流水号 逐字段比对"),
        ("空值处理", "所有单元格先归一化为字符串（NaN / None / 'nan' 一律视为空），避免 float NaN 自身不相等造成的假差异"),
        ("流水号说明", "流水号在同一账户内可能重复（批量扣息等场景），故不作为唯一主键，采用多重集配对，杜绝 merge 笛卡尔积"),
        ("列序差异", "不同来源的流水文件列顺序不同，按表头别名映射到标准字段，不按列位置取值"),
        ("金额格式", "数值型字段按 #,##0.00 存储，Excel 内可直接求和"),
        ("生成时间", datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
    ]
    for i, (k, v) in enumerate(notes, 3):
        a = ws3.cell(row=i, column=1, value=k)
        a.font = Font(bold=True, size=10)
        a.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        a.border = BORDER
        b = ws3.cell(row=i, column=2, value=v)
        b.font = Font(size=9)
        b.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        b.border = BORDER
        ws3.row_dimensions[i].height = max(20, min(rows_needed([v], [W3[2]]), 12) * 13 + 6)
    for c, w in W3.items():
        ws3.column_dimensions[get_column_letter(c)].width = w

    # ---------------- 打印版面 ----------------
    for s in wb.worksheets:
        s.page_setup.orientation = "landscape"
        s.page_setup.fitToPage = True
        s.sheet_properties.pageSetUpPr.fitToPage = True
        s.page_setup.fitToWidth = 1
        s.page_setup.fitToHeight = 0
    ws2.print_title_rows = "3:3"
    ws3.print_title_rows = "1:2"

    wb.save(path)
    return path
