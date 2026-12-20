#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""银行流水 / 回单资料库。

用途：把经手过的每一份流水、回单归档，并记录「真实性信号 + 真实度评分」，
供后续判断可疑文件时与**同银行、同格式类**的历史样本做结构对比。

目录结构（默认 ~/.aily/workspace/library/bank-docs/）：
    index.jsonl        每行一条记录（一行一个文件）
    files/<sha1>.<ext> 文件副本（内容寻址，天然去重）

记录字段：
    id / sha1 / 原文件名 / 存储路径 / 归属用户(user_id) / 归属人邮箱 / 归属租户
    银行 / 账户 / 文件类型(流水|回单) / 格式类(表格类|PDF照片类|其他)
    起止日期 / 笔数 / 结构指纹 / 真实性信号 / 真实度评分 / 真实度等级 / 入库时间

权限口径（跨用户共享资料库时必须遵守）：
    * 同一用户上传的文件 → 直接给当前用户
    * 资料库文件归属用户与当前用户不同、但同属产业金融租户 → 必须先通过飞书 IM
      向归属用户征询同意，拿到明确同意后才可提供
    * 归属用户不在产业金融组织内（跨租户）→ 不代劳，请归属用户自行转发给当前用户
    * 归属用户已离职/无法联系 → 请示授权其上级，逐级上溯
"""
from __future__ import annotations

import json
import os
import shutil
from datetime import datetime

import auth_check

DEFAULT_ROOT = os.path.expanduser("~/.aily/workspace/library/bank-docs")

# 真实度等级门槛
LEVELS = [(85, "高可信"), (60, "一般"), (0, "存疑")]

# 银行「族」归一：同一银行的抬头/标题写法差异很大（某农商银行某支行
# vs 某农商银行某支行），做同源样本检索时必须先归一，否则样本永远配不上。
BANK_FAMILIES = [
    ("农商", "农商行"), ("农村商业", "农商行"), ("农村信用", "农信"),
    ("建设银行", "建行"), ("建行", "建行"),
    ("中国银行", "中行"), ("中行", "中行"),
    ("工商银行", "工行"), ("工行", "工行"),
    ("农业银行", "农行"), ("农行", "农行"),
    ("招商银行", "招行"), ("招行", "招行"),
    ("交通银行", "交行"), ("交行", "交行"),
    ("浦发", "浦发"), ("兴业", "兴业"), ("民生", "民生"),
    ("中信", "中信"), ("平安", "平安"), ("光大", "光大"), ("华夏", "华夏"),
    ("邮政储蓄", "邮储"), ("邮储", "邮储"), ("农村信用社", "农信"), ("信用社", "农信"),
]


def bank_key(bank: str) -> str:
    """银行名归一为「族」键，用于同源样本检索。"""
    b = (bank or "").replace(" ", "")
    if not b:
        return ""
    for kw, fam in BANK_FAMILIES:
        if kw in b:
            return fam
    return b


def permission_level(owner_user: str, owner_tenant: str,
                     cur_user: str, cur_tenant: str) -> str:
    """按归属关系判定资料库文件的提供方式。"""
    if not owner_user:
        return "归属不明-需人工确认"
    if owner_user == cur_user:
        return "同一用户-可直接提供"
    if owner_tenant and cur_tenant and owner_tenant == cur_tenant:
        return "同租户-需向归属用户征询授权"
    return "跨租户-不可代劳，请归属用户自行转发"


def escalation_target(owner_user: str, owner_tenant: str,
                      cur_user: str, cur_tenant: str, owner_reachable: bool = True) -> str:
    """归属用户不可联系时的上报路径（逐级上溯）。"""
    if owner_reachable:
        return "联系归属用户本人征询授权"
    return "归属用户无法联系 → 请示授权其上级（企业微信/飞书通讯录向上逐级确认）"


class Library:
    def __init__(self, root: str = DEFAULT_ROOT):
        self.root = root
        self.files_dir = os.path.join(root, "files")
        self.index_path = os.path.join(root, "index.jsonl")
        os.makedirs(self.files_dir, exist_ok=True)

    # ------------------------------------------------------------ 索引读写
    def records(self) -> list:
        if not os.path.exists(self.index_path):
            return []
        out = []
        with open(self.index_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    out.append(json.loads(line))
                except Exception:
                    continue
        return out

    def _append(self, rec: dict):
        with open(self.index_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def find_by_sha1(self, sha1: str):
        for r in self.records():
            if r.get("sha1") == sha1:
                return r
        return None

    # ------------------------------------------------------------ 入库
    def add_file(self, path: str, meta: dict) -> dict:
        """把一份文件纳入资料库（同内容不重复入库）。返回该文件的记录。"""
        sha1 = auth_check.file_sha1(path)
        ext = os.path.splitext(path)[1].lower()
        dest = os.path.join(self.files_dir, f"{sha1}{ext}")
        if not os.path.exists(dest):
            shutil.copy2(path, dest)
        rec = dict(meta)
        rec.update({
            "id": sha1[:16],
            "sha1": sha1,
            "原文件名": os.path.basename(path),
            "存储路径": dest,
            "格式类": auth_check.file_kind(path),
            "入库时间": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        })
        rec.setdefault("真实性信号", [])
        rec.setdefault("结构指纹", {})
        score, level = self.score(rec["真实性信号"])
        rec["真实度评分"] = score
        rec["真实度等级"] = level
        old = self.find_by_sha1(sha1)
        if old:
            # 已有同内容文件：只更新归属与信号，不重复建档
            # 注意：records() 每次都从索引文件重新读，改内存里的临时副本再 _rewrite()
            # 会把改动丢掉（归属/起止日期/笔数因此永远更新不了）。
            # 这里直接在索引记录上改并落盘。
            updatable = ("归属用户", "归属人邮箱", "归属租户", "真实性信号",
                         "真实度评分", "真实度等级", "入库时间", "银行", "账户",
                         "文件类型", "账户类型", "起止日期", "笔数")
            recs = self.records()
            for r in recs:
                if r.get("sha1") != sha1:
                    continue
                upd = {k: v for k, v in rec.items() if k in updatable}
                # 归属只补空、不覆盖：内容寻址去重后同一份文件可能由不同用户提交，
                # 先入库者的归属不得被后来者改写；历史样本缺归属的，由本次提交人补齐。
                if (r.get("归属用户") and upd.get("归属用户")
                        and r.get("归属用户") != upd.get("归属用户")):
                    upd.pop("归属用户", None)
                    upd.pop("归属人邮箱", None)
                if (r.get("归属租户") and upd.get("归属租户")
                        and r.get("归属租户") != upd.get("归属租户")):
                    upd.pop("归属租户", None)
                r.update(upd)
                self._rewrite(recs)
                return r
            return old
        self._append(rec)
        return rec

    def _rewrite(self, recs=None):
        # recs 允许调用方传入已修改的记录集；不传则从索引文件重读
        if recs is None:
            recs = self.records()
        with open(self.index_path, "w", encoding="utf-8") as f:
            for r in recs:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")

    # ------------------------------------------------------------ 评分
    @staticmethod
    def score(signals: list) -> tuple:
        """按信号等级打分：红 -30 / 橙 -10 / 中 -6 / 低 -3 / 提示 0。"""
        pen = {"高": 30, "中": 10, "低": 3}
        s = 100
        for sig in signals or []:
            for k, v in pen.items():
                if sig.startswith(f"【{k}】"):
                    s -= v
                    break
        s = max(0, min(100, s))
        level = next(lv for th, lv in LEVELS if s >= th)
        return s, level

    # ------------------------------------------------------------ 检索与对比
    def find(self, bank: str = "", kind: str = "", doc_type: str = "",
             exclude_sha1: str = "", acct_type: str = "") -> list:
        """按银行 / 格式类 / 文件类型 / 账户性质检索历史样本（银行名按「族」归一后匹配）。

        可比性三同：同银行、同账户性质（公账/私账）、同格式（表格 / PDF）；
        任一不同都没有可比性，不做结构对比。"""

        bk = bank_key(bank)
        out = []
        for r in self.records():
            if exclude_sha1 and r.get("sha1") == exclude_sha1:
                continue
            if kind and r.get("格式类") != kind:
                continue
            if doc_type and r.get("文件类型") != doc_type:
                continue
            if acct_type and (r.get("账户类型") or "") != acct_type:
                continue
            if bk:
                rk = bank_key(r.get("银行") or "")
                if rk and rk != bk:
                    continue
            out.append(r)
        return out

    @staticmethod
    def compare_fingerprint(fp: dict, samples: list) -> list:
        """把当前文件的结构指纹与历史样本逐项比，返回差异描述列表。"""
        diffs = []
        for s in samples:
            sfp = s.get("结构指纹") or {}
            notes = []
            if fp.get("表头字段") and sfp.get("表头字段"):
                a, b = set(fp["表头字段"]), set(sfp["表头字段"])
                if a != b:
                    only_a = sorted(a - b)[:6]
                    only_b = sorted(b - a)[:6]
                    notes.append("表头字段不同" +
                                 (f"（本件多：{'、'.join(only_a)}）" if only_a else "") +
                                 (f"（样本多：{'、'.join(only_b)}）" if only_b else ""))
            if fp.get("含公式") is not None and sfp.get("含公式") is not None:
                if fp["含公式"] != sfp["含公式"]:
                    notes.append("含公式状态不同"
                                 f"（本件={'含公式' if fp['含公式'] else '无公式'}"
                                 f" / 样本={'含公式' if sfp['含公式'] else '无公式'}）")
            if fp.get("生成工具") and sfp.get("生成工具") and fp["生成工具"] != sfp["生成工具"]:
                notes.append(f"生成工具不同（本件 {fp['生成工具']} / 样本 {sfp['生成工具']}）")
            if fp.get("页数") and sfp.get("页数") and fp["页数"] != sfp["页数"]:
                notes.append(f"页数不同（本件 {fp['页数']} / 样本 {sfp['页数']}）")
            if fp.get("纸张尺寸") and sfp.get("纸张尺寸") and fp["纸张尺寸"] != sfp["纸张尺寸"]:
                notes.append(f"纸张尺寸不同（本件 {fp['纸张尺寸']} / 样本 {sfp['纸张尺寸']}）")
            if fp.get("文字形态") and sfp.get("文字形态") and fp["文字形态"] != sfp["文字形态"]:
                notes.append(f"文字形态不同（本件 {fp['文字形态']} / 样本 {sfp['文字形态']}）")
            diffs.append({"样本": s.get("原文件名", ""),
                           "归属": s.get("归属人邮箱") or s.get("归属用户", ""),
                           "归属用户": s.get("归属用户", ""),
                           "归属租户": s.get("归属租户", ""),
                           "等级": s.get("真实度等级", "未评估"),
                           "评分": s.get("真实度评分", ""),
                           "差异": notes or ["结构一致，未见差异"]})
        return diffs


# ------------------------------------------------------------ 结构指纹

def table_fingerprint(path: str) -> dict:
    """表格类文件的结构指纹：表头字段集合、列数、含公式、生成程序。"""
    fp = {"表头字段": [], "列数": 0, "含公式": False, "生成工具": ""}
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext in (".xlsx", ".xlsm"):
            from openpyxl import load_workbook
            wb = load_workbook(path, read_only=True, data_only=False)
            try:
                ws = wb.worksheets[0]
                rows = ws.iter_rows(max_row=3, values_only=True)
                for r in rows:
                    vals = [str(v).strip() for v in r if v not in (None, "")]
                    if len(vals) >= 3:
                        fp["表头字段"] = vals
                        break
                fp["列数"] = ws.max_column or 0
            finally:
                wb.close()
        elif ext == ".csv":
            import csv
            with open(path, "r", encoding="utf-8-sig", errors="ignore") as f:
                for r in csv.reader(f):
                    vals = [str(v).strip() for v in r if v not in (None, "")]
                    if len(vals) >= 3:
                        fp["表头字段"] = vals
                        break
        else:
            try:
                import xlrd
                bk = xlrd.open_workbook(path)
                sh = bk.sheet_by_index(0)
                fp["表头字段"] = [str(sh.cell_value(0, c)).strip()
                                  for c in range(sh.ncols)][:20]
                fp["列数"] = sh.ncols
            except Exception:
                pass
    except Exception:
        pass
    try:
        props = auth_check.scan_formulas(path)
        fp["含公式"] = props.get("公式数", 0) > 0
    except Exception:
        fp["含公式"] = None
    try:
        core = auth_check  # 复用 recon.py 的属性读取
        import recon  # 延迟导入，避免循环依赖
        meta = recon.read_doc_props(path)
        fp["生成工具"] = meta.get("文件作者", "") or ""
        fp["最后修改日期"] = meta.get("最后一次修改日期", "")
    except Exception:
        pass
    return fp


def pdf_fingerprint(path: str) -> dict:
    """PDF / 图片类文件的结构指纹。"""
    fp = {"页数": 0, "纸张尺寸": "", "文字形态": "", "生成工具": "", "含公式": False}
    try:
        import fitz
        doc = fitz.open(path)
        try:
            fp["页数"] = doc.page_count
            r = doc[0].rect if doc.page_count else None
            if r:
                fp["纸张尺寸"] = f"{r.width:.0f}×{r.height:.0f}"
            info = analyze = auth_check.analyze_pdf(path)
            fp["文字形态"] = info.get("文字形态", "")
            fp["生成工具"] = info.get("生成工具", "")
        finally:
            doc.close()
    except Exception:
        pass
    return fp


def build_fingerprint(path: str) -> dict:
    ext = os.path.splitext(path)[1].lower()
    if ext in (".xlsx", ".xlsm", ".csv", ".xls"):
        return table_fingerprint(path)
    if ext == ".pdf":
        return pdf_fingerprint(path)
    return {"含公式": False}


if __name__ == "__main__":
    import sys
    lib = Library()
    print(json.dumps(lib.records(), ensure_ascii=False, indent=2))
