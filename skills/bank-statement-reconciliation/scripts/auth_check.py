#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""流水 / 回单真实性辅助检测（供 recon.py 与 receipt_check.py 调用）。

三类检查：

1. **公式扫描（表格类）** —— 银行系统导出的流水是「数据快照」，**不应包含任何公式**。
   一旦出现公式，说明文件被人工二次加工（改数、拼数），属高等级异常（红）。
   覆盖 .xlsx/.xlsm（openpyxl 读 formula）/ .csv（文本扫描）；.xls 二进制老格式
   由 xlrd 只能读到计算结果、读不到公式本身，明确返回「不可检测」而不是假装干净。

2. **PDF 检查** —— 两个判据：
   * **属性时间 vs 流水期间**：PDF 的 ModDate / CreationDate 若与流水截止日相差过大，
     典型是「导出后又改过」，或「拿旧文件改期」，属异常。
   * **矢量文字 + 黑白章**：银行系统直出的 PDF 是矢量文字 + 鲜红电子章；
     若文字仍是矢量、但印章区域只有黑白灰像素（扫描件常见的黑白章），
     说明这份 PDF 是「扫描后重新排版」的伪造件，伪造可能性高。
     反过来，整页就是一张扫描图（无文本对象）时，印章颜色本就不可作为判据，不报此条。

3. **银行流水验真路径** —— 各行官方公开的验真/电子印章查验入口查表，
   按开户行名称模糊匹配，输出 1~2 条可直接使用的路径给核查人。
"""
from __future__ import annotations

import hashlib
import os
import re

TABLE_EXTS = {".xlsx", ".xlsm", ".csv", ".xls"}
PDF_EXTS = {".pdf"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp", ".heic"}

# 银行流水 / 电子回单官方验真路径（人工整理，附访问前提）
# 匹配关键词 → (机构名, 路径类型, URL, 使用说明)
VERIFY_PATHS = [
    ("建设银行", "电子印章查验", "https://ccb.com/cn/home/dzyzcy.html",
     "输入「交易或打印日期」+ 凭证上 12 位电子印章验证码 + 附加码；支持交易发生一年内，对公明细用打印日期查"),
    ("建设银行", "电子回单验证", "https://www1.ccb.cn/chn/gjzwfw/queryItem/eleform.shtml",
     "输入付款/收款账号、交易流水号、交易日期、验证码，验证企业网银电子回单真实性"),
    ("建设银行", "微信银行电子印章查验", "https://snsauth.ccb.com/ccbsns/SNSService?TXCODE=MH1040",
     "微信公众号「中国建设银行」→ 微金融 → 业务办理大厅 → 电子印章查验"),
    ("中国银行", "电子回单验证", "https://ebsnew.boc.cn/boc15/elecbillvalidate.html",
     "输入回单编号、付款/收款账号、交易金额、交易流水号、回单验证码；企业网银客户可自行取得回单号"),
    ("中国银行", "回单验证服务说明", "https://www.boc.cn/ebanking/online/201310/t20131024_2567731.html",
     "企业客户持有中行电子回单时的官方验证口径与要素清单"),
    ("工商银行", "业务验证（凭证/回单验真）", "http://www.icbc.com.cn/ICBC/%E7%BD%91%E9%93%B6%E7%B3%BB%E7%BB%9F/%E4%B8%9A%E5%8A%A1%E9%AA%8C%E8%AF%81/default.htm",
     "官网「网银系统 → 业务验证」入口，按凭证要素验证"),
    ("农业银行", "电子回单（企业网银）", "https://www.abchina.com/cn/ebanking/corporateebanking/servicesandfunctions/ElectronicReceipt/",
     "企业网银「电子回单」栏目下载原始回单；回单验真走农行电子回单查验/客服 95599"),
    ("招商银行", "交易流水验真", "https://checktransactionbill.paas.cmbchina.com/checkTransaction",
     "输入打印日期+验证码，再逐笔核对记账日期、收入/支出金额、余额"),
    ("招商银行", "电子印章凭证验真（企业回单）", "https://fbc-web.paas.cmbchina.com/receipt/print",
     "点击「电子印章凭证验真」，无需登录即可验回单"),
    ("农村商业银行", "业务验证（浙江农信系统，农商行通用）", "https://www.zj96596.com/zj96596/dzyx/ywyz/index.shtml",
     "输入 16 位印章防伪码（注意大小写）+ T/W/S 开头完整流水号 + 交易办理日期；"
     "W 开头仅支持 2024-08-21 之后的数据"),
    ("农村商业银行", "便捷服务（浙江农信系统）", "https://www.zj96596.com/zj96596/dzyx/bjfw/index.shtml",
     "浙江农商联合银行系统（含省内各县市农商行）业务验证说明与入口"),
    ("农村商业银行", "电子印章/业务查验（四川农信，同架构可试）", "https://www.scrcu.com/public/check.html",
     "输入印章验证码 + 验证码查验加盖电子印章的业务真伪；仅支持一年内业务，同一业务每天最多验 3 次"),
    ("农村商业银行", "行内渠道", "",
     "各家法人社农商行普遍在「手机银行 / 微信公众号 → 交易明细验真 / 电子印章查验」提供入口，"
     "或持开户行回单至营业网点由柜面核验电子印章"),
]

# 通用兜底路径（任何银行都适用）
GENERIC_PATHS = [
    ("通用", "手机银行 / 网上银行（本人或企业网银）",
     "", "登录后查询交易明细并调取带电子印章的流水，用「验真/电子印章查验」比对印章与验证码"),
    ("通用", "微信公众号 → 业务办理 → 电子印章查验",
     "", "多数银行微信公众号已开通电子印章查验，需 12 位印章验证码 + 交易日期"),
    ("通用", "开户行营业网点（柜面核验）",
     "", "持原件到开户行核对电子印章与流水要素，跨行核验或超出一年的凭证只能走柜面"),
]


def file_kind(path: str) -> str:
    """文件格式类：表格类 / PDF照片类 / 其他。"""
    ext = os.path.splitext(path)[1].lower()
    if ext in TABLE_EXTS:
        return "表格类"
    if ext in PDF_EXTS or ext in IMAGE_EXTS:
        return "PDF照片类"
    return "其他"


def file_sha1(path: str) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ------------------------------------------------------------------ 公式扫描

def table_creator(path: str) -> str:
    """读表格文件的生成工具（docProps/core.xml 的 dc:creator）。

    openpyxl / pandas / XlsxWriter 等即说明这张表是**程序写出来的**，
    而不是银行系统直出件——原件上的电子章、属性时间、矢量文字在转表时已全部丢失，
    真实性也就无法再用这些特征判定。"""
    ext = os.path.splitext(path)[1].lower()
    if ext not in (".xlsx", ".xlsm"):
        return ""
    try:
        import zipfile
        with zipfile.ZipFile(path) as z:
            xml = z.read("docProps/core.xml").decode("utf-8", "ignore")
        m = re.search(r"<dc:creator[^>]*>([^<]*)</dc:creator>", xml)
        return m.group(1).strip() if m else ""
    except Exception:
        return ""


def scan_formulas(path: str) -> dict:
    """扫描表格类流水是否含公式。银行导出件应 0 公式；>0 即高等级异常。"""
    ext = os.path.splitext(path)[1].lower()
    out = {"结论": "无公式", "公式数": 0, "样例": [], "说明": ""}
    if ext not in TABLE_EXTS:
        out["结论"] = "不适用"
        out["说明"] = "非表格类文件，无公式概念"
        return out
    if ext == ".xls":
        out["结论"] = "不可检测"
        out["说明"] = ".xls 为老版二进制格式，xlrd 只能读到计算结果、读不到公式本身；需转 .xlsx 后用本项复检"
        return out
    hits = []
    try:
        if ext in (".xlsx", ".xlsm"):
            from openpyxl import load_workbook
            wb = load_workbook(path, data_only=False, read_only=True)
            try:
                for ws in wb.worksheets:
                    for row in ws.iter_rows():
                        for cell in row:
                            v = cell.value
                            if v is None:
                                continue
                            if cell.data_type == "f" or (isinstance(v, str) and v.startswith("=")):
                                hits.append(f"{ws.title}!{cell.coordinate}={str(v)[:40]}")
                                if len(hits) >= 20:
                                    break
                        if len(hits) >= 20:
                            break
                    if len(hits) >= 20:
                        break
            finally:
                wb.close()
        else:  # csv
            import csv
            with open(path, "r", encoding="utf-8-sig", errors="ignore") as f:
                for i, row in enumerate(csv.reader(f), 1):
                    for j, cell in enumerate(row, 1):
                        if isinstance(cell, str) and cell.startswith("="):
                            hits.append(f"第{i}行第{j}列={cell[:40]}")
                            if len(hits) >= 20:
                                break
                    if len(hits) >= 20:
                        break
    except Exception as e:
        out["结论"] = "检测失败"
        out["说明"] = f"读取异常：{e}"
        return out
    out["公式数"] = len(hits)
    out["样例"] = hits
    if hits:
        out["结论"] = f"含 {len(hits)} 处公式"
        out["说明"] = ("银行系统导出的流水是数据快照，不应含任何公式；出现公式说明文件被人工编辑/拼接过，"
                       "属高等级异常")
    else:
        out["说明"] = "未检出公式，符合银行导出件的快照特征"
    return out


# ------------------------------------------------------------------ PDF 检查

def _parse_pdf_date(s: str) -> str:
    """PDF 日期串（D:20240101120000+08'00'）→ 'YYYY-MM-DD HH:MM:SS'。"""
    if not s:
        return "无记录"
    m = re.match(r"D:(\d{4})(\d{2})?(\d{2})?(\d{2})?(\d{2})?(\d{2})?", s.strip())
    if not m:
        return s.strip()
    y, mo, d, hh, mm, ss = m.groups()
    return (f"{y}-{mo or '01'}-{d or '01'} {hh or '00'}:{mm or '00'}:{ss or '00'}")


def _days_between(d1: str, d2: str) -> float:
    from datetime import datetime
    try:
        a = datetime.strptime(d1[:10], "%Y-%m-%d")
        b = datetime.strptime(d2[:10], "%Y-%m-%d")
        return abs((a - b).days)
    except Exception:
        return -1.0


PROGRAM_CREATORS = ("openpyxl", "pandas", "xlsxwriter", "xlwt", "pyexcel",
                    "python", "pypdf", "pdfplumber", "camelot")


def is_program_table(creator: str) -> bool:
    """文件作者是否为程序库 → 该表是「内部转表件」，原件真伪特征已丢失。"""
    c = (creator or "").strip().lower()
    if not c:
        return False
    return c.startswith(PROGRAM_CREATORS) or any(k in c for k in PROGRAM_CREATORS)


def _is_red_color(c) -> bool:
    """判定 PDF 绘图对象颜色是否为红（PyMuPDF 返回 0~1 的 float 元组，或灰度/CMYK 元组）。"""
    if not c:
        return False
    try:
        vals = [float(x) for x in c]
    except Exception:
        return False
    if len(vals) == 3:
        r, g, b = vals
    elif len(vals) == 4:                 # CMYK → 近似 RGB
        cy, m, y, k = vals
        r, g, b = 1 - min(1, cy + k), 1 - min(1, m + k), 1 - min(1, y + k)
    else:
        return False
    return r > 0.55 and (r - g) > 0.20 and (r - b) > 0.20


def analyze_pdf(path: str, period_end: str = "") -> dict:
    """PDF 真实性辅助检测。

    period_end: 流水截止日（YYYY-MM-DD），用于比对 PDF 属性时间的偏差。
    """
    out = {
        "页数": 0, "文字形态": "无记录", "PDF创建时间": "无记录", "PDF修改时间": "无记录",
        "生成工具": "无记录", "印章像素": "无记录", "印章判断": "无记录", "时间偏差": "无记录",
        "信号": [],
    }
    try:
        import fitz
    except ImportError:
        out["信号"].append("未安装 PyMuPDF，PDF 检查未执行")
        return out
    try:
        doc = fitz.open(path)
    except Exception as e:
        out["信号"].append(f"PDF 打开失败：{e}")
        return out
    try:
        meta = doc.metadata or {}
        out["页数"] = doc.page_count
        out["PDF创建时间"] = _parse_pdf_date(meta.get("creationDate") or "")
        out["PDF修改时间"] = _parse_pdf_date(meta.get("modDate") or "")
        out["生成工具"] = (meta.get("producer") or meta.get("creator") or "").strip() or "无记录"

        text_pages = 0
        img_pages = 0
        red_px = 0
        ink_px = 0
        black_stamp_regions = 0
        red_stamp_regions = 0
        stamp_regions = 0
        vector_red_objs = 0          # 带红色描边/填充的矢量绘图对象数
        for page in doc:
            txt = page.get_text("text").strip()
            if len(txt) > 20:
                text_pages += 1
            imgs = page.get_images(full=True)
            if imgs:
                img_pages += 1
            # 96dpi：真实的电子章笔画很细，72dpi 下会被抗锯齿冲淡成浅灰，红色判据可能全部落空
            pix = page.get_pixmap(dpi=96)
            # pix.samples 是属性，每次取用都会重新物化整块像素缓冲（约 0.2ms/次）。
            # 逐像素循环里若每次都取 pix.samples，单页要 6~9 秒，几十页的对账单根本跑不完。
            # 这里每页只取一次，后续循环只做索引：采样网格与判定逻辑完全不变。
            samples = pix.samples
            n = pix.width * pix.height
            stride = pix.n
            step = max(1, n // 20000)
            for i in range(0, n, step):
                o = i * stride
                r, g, b = samples[o], samples[o + 1], samples[o + 2]
                if r > 110 and (r - g) > 50 and (r - b) > 50:
                    red_px += 1
                if (r + g + b) / 3 < 200:
                    ink_px += 1
            # 印章区域（嵌入图片）单独判色：区域内有墨无红 → 黑白章
            scale_x = pix.width / max(1e-6, page.rect.width)
            scale_y = pix.height / max(1e-6, page.rect.height)
            for im in imgs:
                xref = im[0]
                for rect in page.get_image_rects(xref):
                    x0, y0 = int(rect.x0 * scale_x), int(rect.y0 * scale_y)
                    x1, y1 = int(rect.x1 * scale_x), int(rect.y1 * scale_y)
                    if x1 <= x0 or y1 <= y0:
                        continue
                    r_red = 0
                    r_ink = 0
                    for yy in range(y0, y1, 2):
                        base = yy * pix.width
                        for xx in range(x0, x1, 2):
                            o = (base + xx) * stride
                            r, g, b = samples[o], samples[o + 1], samples[o + 2]
                            if r > 110 and (r - g) > 50 and (r - b) > 50:
                                r_red += 1
                            if (r + g + b) / 3 < 200:
                                r_ink += 1
                    if r_ink > 300:
                        stamp_regions += 1
                        if r_red > 0:
                            red_stamp_regions += 1
                        else:
                            black_stamp_regions += 1
            # 矢量绘制的印章（圆/椭圆等闭合图形）单独判色：区域内有墨无红 → 黑白章
            # （仅取含曲线段 'c' 的绘图对象；表格线框只有直线段 'l'，不计入，避免误判）
            try:
                for dr in page.get_drawings():
                    if not any(it[0] == "c" for it in (dr.get("items") or [])):
                        continue
                    rect = dr.get("rect")
                    if rect is None:
                        continue
                    x0, y0 = int(rect.x0 * scale_x), int(rect.y0 * scale_y)
                    x1, y1 = int(rect.x1 * scale_x), int(rect.y1 * scale_y)
                    # 电子章的文字笔画常是大量细小的曲线对象（单个 bbox 很小），
                    # 光靠 bbox≥30×30 会把它们漏掉；这里直接读 PDF 绘图对象自带的
                    # 描边色 / 填充色判红，不受分辨率与抗锯齿影响。
                    vec_red = _is_red_color(dr.get("color")) or _is_red_color(dr.get("fill"))
                    if vec_red:
                        vector_red_objs += 1
                    if x1 - x0 < 30 or y1 - y0 < 30:
                        continue
                    r_red = 0
                    r_ink = 0
                    for yy in range(max(0, y0), min(pix.height, y1), 2):
                        base = yy * pix.width
                        for xx in range(max(0, x0), min(pix.width, x1), 2):
                            o = (base + xx) * stride
                            r, g, b = samples[o], samples[o + 1], samples[o + 2]
                            if r > 110 and (r - g) > 50 and (r - b) > 50:
                                r_red += 1
                            if (r + g + b) / 3 < 200:
                                r_ink += 1
                    if r_ink > 60 or vec_red:
                        stamp_regions += 1
                        if r_red > 0 or vec_red:
                            red_stamp_regions += 1
                        else:
                            black_stamp_regions += 1
            except Exception:
                pass

        if text_pages and text_pages >= img_pages:
            out["文字形态"] = f"矢量文字（{text_pages}/{doc.page_count} 页有文本对象）"
        elif img_pages:
            out["文字形态"] = f"扫描图片（{img_pages}/{doc.page_count} 页为整页图像）"
        else:
            out["文字形态"] = "无文本无图片"

        if red_px > 0:
            out["印章像素"] = f"检出红色像素（{red_px}）"
        elif ink_px > 0:
            out["印章像素"] = f"未检出红色像素（有墨迹 {ink_px} 采样）"
        else:
            out["印章像素"] = "页面无墨迹"

        if red_stamp_regions > 0:
            out["印章判断"] = "检出红色印章"
            if black_stamp_regions > 0:
                out["信号"].append(
                    f"【提示】检出 {red_stamp_regions} 个红色印章区域，另有 {black_stamp_regions} 个"
                    "非红图形区域（多为行徽、表头装饰或水印），**不作为黑白章判据**——"
                    "文档内已存在鲜红电子章，不据此定性伪造")
        elif red_px > 0 or vector_red_objs > 0:
            # 文档里确实有红色，只是没定位到 ≥30×30 的印章区域（细笔画 / 分散的章）
            out["印章判断"] = "检出红色印章（区域未定位）"
            out["信号"].append(
                f"【提示】文档检出红色像素 {red_px} 个、红色矢量对象 {vector_red_objs} 个，"
                f"但未定位到≥30×30 的印章区域；另有 {black_stamp_regions} 个非红图形区域"
                "（多为行徽、表头装饰或水印），**不作为黑白章判据**，请人工看图确认印章形态")
        elif black_stamp_regions > 0 and text_pages > 0:
            out["印章判断"] = "疑似黑白章"
            out["信号"].append(
                f"【高】文字为矢量（{text_pages} 页），全文档未检出红色像素、红色矢量对象，"
                f"{black_stamp_regions} 个印章/图形区域只有黑白灰像素："
                "银行系统直出件应为矢量文字 + 鲜红电子章，此形态常见于扫描后重新排版的伪造件，伪造可能性高")
        elif black_stamp_regions > 0:
            out["印章判断"] = "黑白章（但整页为扫描件）"
            out["信号"].append(
                "【低】存在黑白章区域，但整页为扫描图（无文本对象），印章颜色本不可作判据，暂不据此定性")
        elif red_stamp_regions > 0 or red_px > 0:
            out["印章判断"] = "检出红色印章"
        else:
            out["印章判断"] = "未见异常印章"

        if period_end:
            for label, val in (("PDF修改时间", out["PDF修改时间"]),
                               ("PDF创建时间", out["PDF创建时间"])):
                if val == "无记录":
                    continue
                dd = _days_between(val, period_end)
                if dd < 0:
                    continue
                out["时间偏差"] = (f"{label}与流水截止日（{period_end}）相差 {dd:.0f} 天"
                                   if out["时间偏差"] == "无记录" else out["时间偏差"])
                if dd > 30:
                    out["信号"].append(
                        f"【中】{label} {val} 与流水截止日 {period_end} 相差 {dd:.0f} 天，"
                        "远超正常导出间隔，提示文件在导出后被改动或以旧件改期")
                break
        else:
            out["信号"].append("【提示】未取得流水截止日，无法评估属性时间偏差")
    finally:
        try:
            doc.close()
        except Exception:
            pass
    return out


# ------------------------------------------------------------------ 验真路径

def verify_paths_for(bank: str, limit: int = 2) -> list:
    """按开户行名称给出官方验真路径（命中 ≤limit 条 + 通用兜底）。"""
    b = (bank or "").replace(" ", "")
    hits = []
    for kw, name, url, note in VERIFY_PATHS:
        if kw and kw in b:
            hits.append((name, url, note))
    # 农商行/农村商业银行/农信 一律归到「农村商业银行」那组
    if not hits and any(k in b for k in ("农商", "农村商业", "农信")):
        hits = [(n, u, t) for k, n, u, t in VERIFY_PATHS if k == "农村商业银行"][:1]
    out = []
    seen = set()
    for name, url, note in hits:
        if name in seen:
            continue
        seen.add(name)
        out.append(f"{name}：{url}" if url else f"{name}：{note}")
        if len(out) >= limit:
            return out
    for _kw, name, url, note in GENERIC_PATHS:
        if len(out) >= limit:
            break
        out.append(f"{name}：{url}" if url else f"{name}：{note}")
    return out


if __name__ == "__main__":
    import json
    import sys
    for p in sys.argv[1:]:
        ext = os.path.splitext(p)[1].lower()
        if ext in TABLE_EXTS:
            print(p, json.dumps(scan_formulas(p), ensure_ascii=False))
        elif ext in PDF_EXTS:
            print(p, json.dumps(analyze_pdf(p), ensure_ascii=False))
        else:
            print(p, "不适用")
