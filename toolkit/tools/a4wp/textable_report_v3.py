#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""textable_report.py -- report-style (v2) extraction/renderer for audit workpapers.

Turns an Excel audit workbook sheet into a semantic model:
  header metadata -> title -> procedure -> workspace blocks -> audit note
and renders clean report-style LaTeX (longtblr three-line tables, prose paragraphs).
Source values/formats are preserved; hidden rows/cols and print area are honoured.
"""
import datetime as _dt
import json
import math
import os
import re
import warnings

warnings.filterwarnings("ignore")
import openpyxl
from openpyxl.utils import column_index_from_string, get_column_letter

PORTRAIT_MM = 174.0
LANDSCAPE_MM = 273.0
TBL_FONT_PT = 9.0
TBL_FONT_DENSE = 8.0
TBL_FONT_STMT = 8.5
COLSEP_PT = 4.2

DEFAULT_FIRM = "无锡东林会计师事务所有限公司"
DEFAULT_CLIENT = "示例被审计单位"
DEFAULT_DATE = "2025-12-31"

PUNCT_CJK = "，。：；（）【】《》、“”‘’　＋－…—％"


# ---------------------------------------------------------------- formatting
def tex_escape(s):
    if s is None:
        return ""
    s = str(s)
    reps = {"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#",
            "_": r"\_\allowbreak{}", "/": r"/\allowbreak{}", "+": r"+\allowbreak{}",
            "=": r"=\allowbreak{}", "(": r"(\allowbreak{}", "!": r"!\allowbreak{}", "{": r"\{", "}": r"\}",
            "~": r"\textasciitilde{}", "^": r"\textasciicircum{}",
            # 正文字体（Times/SimSun）缺的数学符号 → 用数学字体排（否则 XeLaTeX 报 Missing character 并吞字）
            "↔": r"\ensuremath{\leftrightarrow}", "⇔": r"\ensuremath{\Leftrightarrow}",
            "→": r"\ensuremath{\rightarrow}", "←": r"\ensuremath{\leftarrow}",
            "⇒": r"\ensuremath{\Rightarrow}", "⇐": r"\ensuremath{\Leftarrow}",
            "≈": r"\ensuremath{\approx}", "≠": r"\ensuremath{\neq}",
            "≤": r"\ensuremath{\leq}", "≥": r"\ensuremath{\geq}", "±": r"\ensuremath{\pm}"}
    return "".join(reps.get(ch, ch) for ch in s)


def tex_inline(s):
    """Escape text while preserving source line breaks inside a paragraph."""
    s = str(s).replace("\r\n", "\n").replace("\r", "\n")
    parts = s.split("\n")
    out = []
    for i, p in enumerate(parts):
        if i:
            out.append(r"\newline{}")
        out.append(tex_escape(p.strip()))
    return "".join(out)


TOKEN_RE = re.compile(r"[A-Za-z0-9,.;:()%/\-]+")


def est_text_mm(txt, sz=TBL_FONT_PT, font_name=""):
    """Approximate rendered single-line width in mm (CJK = 1 em, Latin measured per class)."""
    narrow = 0.80 if (font_name or "").lower().startswith("arial narrow") else 1.0
    w = 0.0
    for ch in txt:
        o = ord(ch)
        if o >= 0x2E80 or ch in PUNCT_CJK:
            w += 1.0
        elif ch.isdigit():
            w += 0.52 * narrow
        elif ch.isupper():
            w += 0.68 * narrow
        elif ch.islower():
            w += 0.50 * narrow
        elif ch == " ":
            w += 0.26 * narrow
        elif ch in ",.:;'":
            w += 0.27 * narrow
        elif ch == "%":
            w += 0.86 * narrow
        elif ch in "()[]-/":
            w += 0.36 * narrow
        else:
            w += 0.52 * narrow
    return w * sz * 0.3528


def fmt_value(v, nf, show_zeros=True):
    """Same display semantics as v1 textable.fmt_value (cached values only)."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (_dt.datetime, _dt.date)):
        if "年" in (nf or ""):
            return "%d年%d月%d日" % (v.year, v.month, v.day)
        return "%04d-%02d-%02d" % (v.year, v.month, v.day)
    if isinstance(v, (int, float)):
        if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
            return str(v)
        f = nf or "General"
        secs = f.split(";")
        if f == "General" or f == "@":
            if v == 0 and not show_zeros:
                return ""
            if float(v).is_integer():
                return str(int(v))
            return "%.10g" % v
        if v == 0:
            third = secs[2] if len(secs) > 2 else ""
            if "-" in third:
                return "-"
            if not show_zeros:
                return ""
        first = secs[0]
        pct = "%" in first
        x = v * 100 if pct else v
        m = re.search(r"\.(0+)", first)
        dec = len(m.group(1)) if m else 0
        neg = x < 0
        s = ("{:,.%df}" % dec).format(abs(x))
        if pct:
            s += "%"
        if neg:
            negsec = secs[1] if len(secs) > 1 else ""
            if "(" in negsec:
                return "(" + s + ")"
            return "-" + s
        return s
    if isinstance(v, str):
        return v
    return str(v)


def norm_space(s):
    return re.sub(r"[\s\u3000]+", "", str(s or ""))


def clean_title(s):
    return re.sub(r"[\s\u3000]+", " ", str(s or "")).strip()


def fmt_date(v):
    if isinstance(v, (_dt.datetime, _dt.date)):
        return "%04d-%02d-%02d" % (v.year, v.month, v.day)
    return str(v or "").strip()


# ---------------------------------------------------------------- sheet grid
class Grid:
    def __init__(self, ws, name, inv):
        self.ws = ws
        self.name = name
        self.inv = inv
        area = inv.get("effective_area") or inv.get("used_bbox") or [1, 1, max(1, ws.max_row), max(1, ws.max_column)]
        self.r1, self.c1, self.r2, self.c2 = map(int, area)
        hr = {r for r, d in ws.row_dimensions.items() if d.hidden}
        hc = set()
        for k, d in ws.column_dimensions.items():
            if d.hidden:
                try:
                    a = d.min or column_index_from_string(k)
                    b = d.max or a
                except Exception:
                    a = b = column_index_from_string(k)
                hc.update(range(a, b + 1))
        self.vrows = [r for r in range(self.r1, self.r2 + 1) if r not in hr]
        self.vcols = [c for c in range(self.c1, self.c2 + 1) if c not in hc]
        self.show_zeros = bool(getattr(ws.sheet_view, "showZeros", True))
        self._cache = {}
        # merges clipped to effective area / visible rows / cols
        self.merges = []
        self.cover = {}       # (r,c) -> merge dict
        self.anchor_of = {}   # anchor (r,c) -> merge dict
        for m in ws.merged_cells.ranges:
            a = max(m.min_row, self.r1)
            b = max(m.min_col, self.c1)
            c = min(m.max_row, self.r2)
            d = min(m.max_col, self.c2)
            if a > c or b > d:
                continue
            vrowset = set(self.vrows)
            vcolset = set(self.vcols)
            vr = [r for r in range(a, c + 1) if r not in hr and r in vrowset]
            if not vr:
                continue
            vc = [cc for cc in range(b, d + 1) if cc in vcolset]
            if not vc:
                continue
            md = {"r1": vr[0], "r2": vr[-1], "c1": vc[0], "c2": vc[-1], "ar": a, "ac": b}
            self.merges.append(md)
            self.anchor_of[(a, b)] = md
            for r in vr:
                for cc in vc:
                    self.cover[(r, cc)] = md

    def cell(self, r, c):
        key = (r, c)
        v = self._cache.get(key)
        if v is not None:
            return v
        cell = self.ws.cell(r, c)
        val = cell.value
        nf = cell.number_format or "General"
        txt = fmt_value(val, nf, self.show_zeros)
        if isinstance(txt, str) and txt.strip() == "":
            txt = ""
        is_num = isinstance(val, (int, float)) and not isinstance(val, bool) and not isinstance(val, (_dt.datetime, _dt.date))
        is_date = isinstance(val, (_dt.datetime, _dt.date))
        d = {
            "r": r, "c": c, "value": val, "nf": nf, "txt": str(txt),
            "is_num": is_num, "is_date": is_date,
            "bold": bool(cell.font and cell.font.b),
            "sz": float(cell.font.sz or 10) if cell.font else 10.0,
            "font": (cell.font.name or "") if cell.font else "",
            "halign": (cell.alignment.horizontal if cell.alignment else None),
            "covered": key in self.cover and self.cover[key]["ar"] != r or (key in self.cover and self.cover[key]["ac"] != c),
        }
        self._cache[key] = d
        return d

    def anchor_txt(self, r, c):
        """Text only for a real (non-covered) cell."""
        md = self.cover.get((r, c))
        if md and not (md["ar"] == r and md["ac"] == c):
            return ""
        return self.cell(r, c)["txt"]

    def row_has_anything(self, r, cols=None):
        cols = cols or self.vcols
        for c in cols:
            md = self.cover.get((r, c))
            if md:
                if self.cell(md["ar"], md["ac"])["txt"].strip():
                    return True
            else:
                if self.cell(r, c)["txt"].strip():
                    return True
        return False


# ---------------------------------------------------------------- model helpers
def hlevel(text):
    s = norm_space(text)
    if re.match(r"^[一二三四五六七八九十]+、", s):
        return 1
    if re.match(r"^（[一二三四五六七八九十]+）", s):
        return 2
    if re.match(r"^\([一二三四五六七八九十]+\)", s):
        return 2
    if re.match(r"^\d+[\.、]", s):
        return 3
    if re.match(r"^[（(]\d+[）)]", s):
        return 3
    return 2


HEAD_PAT = re.compile(r"^(?:[一二三四五六七八九十]+、|（[一二三四五六七八九十]+）|\([一二三四五六七八九十]+\)|[（(]\d+[）)]|\d+[\.、\)]|[①②③④⑤⑥⑦⑧⑨⑩])")
# strong heading = a label-style line that may open a section inside a table run
STRONG_HEAD_RE = re.compile(r"^(?:[一二三四五六七八九十]+、|[（(][一二三四五六七八九十]+[）)])")
# item marker used when merging hard-wrapped source lines into prose paragraphs
ITEM_RE = re.compile(r"^(?:[一二三四五六七八九十]+、|[（(]\d+[）)]|\d+[、．]|\d+\.(?!\d)|\d+[)）]|[①②③④⑤⑥⑦⑧⑨⑩]|[（(][一二三四五六七八九十]+[）)]|注\s*\d*[:：]|其中[:：]|[·•●○■□◆◇※])")
TOTAL_RE = re.compile(
    r"^(?:合\s*计|小\s*计|总\s*计|审核标识)|"
    r"(?:合\s*计|小\s*计|总\s*计)$|"
    r"(?:资产总计|负债和所有者权益总计|流动资产合计|非流动资产合计|流动负债合计|非流动负债合计|负债合计|所有者权益合计|所有者权益变动|营业利润|利润总额|净利润|现金及现金等价物净增加额|经营活动产生的现金流量净额|投资活动产生的现金流量净额|筹资活动产生的现金流量净额|期末现金及现金等价物余额|本年累计|本期累计|本期合计|本月合计|营业收入合计|营业成本合计)"
)
BOLD_RE = re.compile(
    r"(?:资产总计|负债和所有者权益总计|流动资产合计|非流动资产合计|流动负债合计|非流动负债合计|负债合计|所有者权益合计|营业利润|利润总额|净利润|现金及现金等价物净增加额|经营活动产生的现金流量净额|投资活动产生的现金流量净额|筹资活动产生的现金流量净额|期末现金及现金等价物余额|本期期末余额|本期期初余额|上期期末余额|本期增减变动金额|综合收益总额|所有者投入和减少资本|利润分配|所有者权益内部结转)"
)


def row_label_text(grid, r, cols=None):
    """Leftmost non-empty anchor text in row."""
    cols = cols or grid.vcols
    for c in cols:
        t = grid.anchor_txt(r, c)
        if t.strip():
            return t.strip()
    return ""


def make_table_block(grid, rows, header_rows=0, bold_labels=None, forced_total=False):
    """Build a table block structure from original visible rows."""
    rows = list(rows)
    active = []
    for c in grid.vcols:
        found = False
        for r in rows:
            md = grid.cover.get((r, c))
            if md and not (md["ar"] == r and md["ac"] == c):
                continue
            if grid.cell(r, c)["txt"].strip():
                found = True
                break
        if found:
            active.append(c)
    if not active:
        return None
    hdr_n = min(header_rows, len(rows))
    data_rows = rows[hdr_n:]
    omitted_cols = []

    def _has_data(c):
        for r in data_rows:
            md = grid.cover.get((r, c))
            if md and not (md["ar"] == r and md["ac"] == c):
                continue
            cd = grid.cell(r, c)
            if cd["txt"].strip() or (cd["value"] not in (None, "") and not (isinstance(cd["value"], str) and cd["value"].strip() == "")):
                return True
        return False

    # Omit *empty template column groups* only:
    #  - a merged header group (e.g. 影响利润表金额 借方/贷方) whose columns carry no data at all;
    #  - a standalone column with a header label and no data (e.g. 附件), never inside a merged group.
    if data_rows and any(_has_data(c) for c in active):
        # group columns by the widest merged header covering them
        grp = {}
        for md in grid.merges:
            if md["c2"] > md["c1"]:
                for c in active:
                    if md["c1"] <= c <= md["c2"]:
                        key = (md["ar"], md["ac"], md["c1"], md["c2"])
                        grp.setdefault(c, set()).add(key)
        # choose the widest group per column
        gkey = {}
        for c, ks in grp.items():
            gkey[c] = min(ks, key=lambda k: (k[3] - k[2], -k[0]))
        group_members = {}
        for c, k in gkey.items():
            group_members.setdefault(k, []).append(c)
        group_has_data = {k: any(_has_data(c) for c in cs) for k, cs in group_members.items()}
        kept = []
        for c in active:
            if _has_data(c):
                kept.append(c)
                continue
            k = gkey.get(c)
            omit = False
            if k is not None:
                omit = not group_has_data.get(k, True)
            else:
                omit = True
            if not omit:
                kept.append(c)
            else:
                labs = []
                for rr in rows[:hdr_n]:
                    md = grid.cover.get((rr, c))
                    if md and md["ar"] <= rr <= md["r2"] and md["ac"] <= c <= md["c2"]:
                        t = grid.cell(md["ar"], md["ac"])["txt"].strip()
                    elif not md:
                        t = grid.cell(rr, c)["txt"].strip()
                    else:
                        t = ""
                    if t and t not in labs:
                        labs.append(t)
                omitted_cols.append({"col": get_column_letter(c), "header": "／".join(labs)})
        if len(kept) >= 1:
            active = kept
    # column kinds/widths will be computed later; store basic
    blk = {
        "type": "table", "rows": rows, "cols": active, "header_rows": hdr_n,
        "bold_labels": bool(bold_labels), "total_idx": [],
        "ncols_total": len(active), "omitted_cols": omitted_cols,
    }
    # total rows
    for i, r in enumerate(rows):
        if i < blk["header_rows"]:
            continue
        lab = norm_space(row_label_text(grid, r, active))
        is_tot = bool(TOTAL_RE.search(lab)) if lab else False
        if bold_labels and BOLD_RE.search(lab):
            is_tot = True
        # source bold majority (only meaningful for a few templates)
        anchors = []
        for c in active:
            md = grid.cover.get((r, c))
            if md and not (md["ar"] == r and md["ac"] == c):
                continue
            if grid.cell(r, c)["txt"].strip():
                anchors.append(grid.cell(r, c))
        if anchors and sum(1 for a in anchors if a["bold"]) >= max(2, int(0.75 * len(anchors))) and len(anchors) >= 3:
            is_tot = True
        if is_tot:
            blk["total_idx"].append(i)
    return blk


def row_info(grid, r, cols=None):
    cols = cols or grid.vcols
    anchors = []
    for c in cols:
        md = grid.cover.get((r, c))
        if md and not (md["ar"] == r and md["ac"] == c):
            continue
        cd = grid.cell(r, c)
        # structural cell: has a value (even when zero is displayed blank) OR non-empty text
        if cd["txt"].strip() or (cd["value"] is not None and (cd["is_num"] or cd["is_date"] or str(cd["value"]).strip() != "")):
            anchors.append(cd)
    numeric_n = sum(1 for a in anchors if a["is_num"] or a["is_date"])
    covered = any((r, c) in grid.cover for c in cols)
    vcovered = False
    for c in cols:
        md = grid.cover.get((r, c))
        if md and md["r1"] < md["r2"]:
            vcovered = True
            break
    return {"r": r, "anchors": anchors, "n": len(anchors), "numeric_n": numeric_n,
            "covered": covered, "vcovered": vcovered}


def is_table_like(info):
    if info["numeric_n"] > 0:
        return True
    if info["n"] >= 3:
        return True
    return False


# ---------------------------------------------------------------- region parser
def parse_region(grid, rows, mode="workspace", prose_mode=False, zk4=False, cols=None, bold_labels=False):
    """Parse a list of visible source rows into heading / para / table blocks."""
    cols = cols or grid.vcols
    infos = []
    for r in rows:
        if not grid.row_has_anything(r, cols):
            continue
        infos.append(row_info(grid, r, cols))
    blocks = []
    blank_rows = []
    i = 0
    n = len(infos)

    def next_info(j):
        k = j + 1
        while k < n:
            return infos[k]
        return None

    pending_hdr = {"rows": None}

    def ahead_tab(j, span=3):
        """True when a short label row is directly followed by a table-like row
        (skipping a few more short labels) -- e.g. a table whose column captions sit
        in separate source rows above the first numeric row."""
        for k in range(j + 1, min(n, j + 1 + span)):
            nk = infos[k]
            if nk["numeric_n"] >= 1 or nk["n"] >= 3:
                return True
            if nk["n"] == 1:
                tt = nk["anchors"][0]["txt"].strip() if nk["anchors"] else ""
                if len(tt) <= 14 and not tt.endswith(("：", ":")):
                    continue
            return False
        return False

    def flush_table(run, blk_header=None, rows_gap=None):
        if not run:
            return
        run_rows = [x["r"] for x in run]
        hdr = detect_header_rows(grid, run_rows)
        blk = make_table_block(grid, run_rows, header_rows=hdr, bold_labels=bold_labels)
        if blk is None:
            return
        if pending_hdr["rows"]:
            ph = pending_hdr["rows"]
            blk2 = make_table_block(grid, ph + blk["rows"], header_rows=len(ph), bold_labels=bold_labels)
            if blk2 is not None:
                pending_hdr["rows"] = None
                blocks.append(blk2)
                return
        if blk["header_rows"] > 0 and len(blk["rows"]) <= blk["header_rows"]:
            # header row separated from its data by a heading/label row: keep it and
            # attach to the next table (never print a header-only mini table)
            pending_hdr["rows"] = blk["rows"]
            return
        blocks.append(blk)

    def parse_text_items(text):
        """Split a cell text into paragraph lines (keep numbering unit)."""
        text = str(text).replace("\r\n", "\n").replace("\r", "\n")
        lines = [ln.strip() for ln in text.split("\n") if ln.strip()]
        return lines

    table_run = []
    pending_blank = []
    while i < n:
        info = infos[i]
        r = info["r"]
        anchors = info["anchors"]
        t_anchors = [a for a in anchors if a["txt"].strip()]
        tn = len(t_anchors)
        s_join = "".join(a["txt"].strip() for a in t_anchors)
        # ---- classify ----
        kind = "table"
        jnorm = norm_space(s_join)
        strong_head = bool(STRONG_HEAD_RE.match(jnorm)) or (len(s_join.strip()) <= 32 and s_join.strip().endswith(("：", ":")))
        head_pat = bool(HEAD_PAT.match(jnorm))
        NUMONLY_RE = re.compile(r"^(?:\d+[、．.]|[（(]\d+[）)]|[（(][一二三四五六七八九十]+[）)]|[一二三四五六七八九十]+、|[①②③④⑤⑥⑦⑧⑨⑩]|[a-zA-Z][.、）)])$")
        if tn == 0:
            kind = "table"
        elif info.get("vcovered") and tn <= 1 and info["numeric_n"] == 0 and zk4 and not strong_head and not head_pat:
            kind = "table"
        elif info["numeric_n"] >= 1:
            kind = "table"
        elif info["n"] == 1 and tn == 1:
            a = t_anchors[0]
            t = a["txt"].strip()
            if a["is_num"] or a["is_date"]:
                kind = "table"
            elif re.match(r"^(合\s*计|小\s*计|总\s*计)", norm_space(t)):
                kind = "table"
            elif strong_head or head_pat:
                if (len(t) >= 40 or re.search(r"[。；;]", t)) and not t.endswith(("：", ":")):
                    kind = "para"
                else:
                    kind = "heading"
            elif len(t) >= 18 or re.search(r"[。；;]", t):
                kind = "para"
            elif info.get("vcovered"):
                kind = "table"
            else:
                in_run = bool(table_run) and (r - table_run[-1]["r"] <= 1)
                near = in_run or ((not prose_mode) and ahead_tab(i))
                if near and len(t) <= 16 and not t.endswith(("：", ":")):
                    kind = "table"
                elif prose_mode and len(t) < 18:
                    kind = "para"
                else:
                    kind = "heading"
        else:
            txts = [a["txt"].strip() for a in t_anchors]
            a0 = txts[0] if txts else ""
            if len(txts) == 2 and NUMONLY_RE.match(norm_space(a0)):
                long_tail = len(txts[1]) > 26 or bool(re.search(r"[。；;，,]", txts[1]))
                kind = "para" if long_tail else "heading"
            elif (txts and all(("：" in x or ":" in x) and not x.rstrip().endswith(("：", ":")) for x in txts)
                  and len(s_join) <= 90 and not re.search(r"合计|小计", s_join)):
                kind = "meta"
            elif prose_mode and txts and max(len(x) for x in txts) >= 24 and info["n"] <= 3:
                kind = "para"
            elif prose_mode and txts and 8 <= max(len(x) for x in txts) <= 40 and info["n"] <= 3:
                kind = "para"
            elif zk4 and txts and max(len(x) for x in txts) >= 30 and info["n"] <= 2:
                kind = "para"
            else:
                kind = "table"
        # ---- table blank handling / flush ----
        if kind == "table":
            if pending_blank:
                # break if next table starts with header-like row
                if info["numeric_n"] == 0 and info["n"] >= 2:
                    flush_table(table_run)
                    table_run = []
                pending_blank = []
            table_run.append(info)
            i += 1
            continue
        # non-table: flush table first
        if table_run:
            flush_table(table_run)
            table_run = []
        pending_blank = []
        if kind == "meta":
            mtxt = "  ".join(a["txt"].strip() for a in anchors if a["txt"].strip())
            blocks.append({"type": "meta_line", "text": mtxt, "_rows": [r]})
            i += 1
            continue
        if kind == "heading":
            txt = " ".join(a["txt"].strip() for a in anchors if a["txt"].strip())
            if zk4 and info["n"] == 2 and re.match(r"^\d+[\.、]$", anchors[0]["txt"].strip()):
                txt = anchors[0]["txt"].strip() + " " + anchors[1]["txt"].strip()
            elif mode == "note" and re.match(r"^\d+[、\.]", txt) and len(txt) > 55:
                kind = "para"
            if kind == "heading":
                blocks.append({"type": "heading", "level": hlevel(txt), "text": txt, "_rows": [r]})
                i += 1
                continue
        # paragraph
        texts = []
        for a in anchors:
            t = a["txt"].strip()
            if not t:
                continue
            if any(t and t in x for x in texts):
                continue
            if any(x and x in t for x in texts):
                texts = [t if t in x else x for x in texts]
                texts = list(dict.fromkeys(texts))
                texts = [t] + [x for x in texts if x != t]
                continue
            texts.append(t)
        # join numbered index cell (e.g. '1)' + sentence)
        if len(anchors) == 2 and re.match(r"^\d+[\)、\.]$|^[（(]\d+[）)]$", anchors[0]["txt"].strip()):
            joined = anchors[0]["txt"].strip() + " " + anchors[1]["txt"].strip()
            texts = [joined]
        for t in texts:
            if not t:
                continue
            blocks.append({"type": "para", "text": t, "_rows": [r]})
        i += 1
    if table_run:
        flush_table(table_run)
    if pending_hdr["rows"]:
        blk = make_table_block(grid, pending_hdr["rows"], header_rows=len(pending_hdr["rows"]), bold_labels=bold_labels)
        if blk is not None:
            blocks.append(blk)
        pending_hdr["rows"] = None
    return merge_para_blocks(blocks)


def merge_para_blocks(blocks):
    """Join a paragraph continued in the next source row/cell (no sentence end, no new item)."""
    out = []
    for b in blocks:
        if b.get("type") == "para" and out and out[-1].get("type") == "para":
            prev = out[-1]["text"].rstrip()
            cur = b["text"].strip()
            if (cur and prev and not ITEM_RE.match(norm_space(cur))
                    and not prev.endswith(("。", "！", "？", "；", ";", "：", ":", "”", "）"))
                    and not prev.endswith(("元。",))):
                rr = sorted(set(list(out[-1].get("_rows", [])) + list(b.get("_rows", []))))
                out[-1] = {"type": "para", "text": _join_soft(prev, cur), "_rows": rr}
                continue
        out.append(b)
    return out


def _is_node(x):
    return isinstance(x, dict) and ('items' in x)


ZERO_EPS = 0.004
PROMPT_MIN_LEN = 45
TABLE_TEXT_MIN = 20
CAPTION_RE = re.compile(r"^(?:[（(]\d+[）)]|\d+[、．.]\s*|[一二三四五六七八九十]+、|[①②③④⑤⑥⑦⑧⑨⑩]|[（(][一二三四五六七八九十]+[）)])")
PROMPT_RE = re.compile(r"^(?:说明|需说明|还应|应当|应|请|若|如|注|其中|本表|列示|提示|备注|模板)")
PROMPT_ANY_RE = re.compile(r"(有模板|如适用|如有|请列示|按实际情况|逐项披露)")
CAPTION_PAREN_RE = re.compile(r"^[（(]\d+[）)]")


def _block_rows(blk):
    if blk.get("type") == "table":
        return list(blk.get("rows") or [])
    return list(blk.get("_rows") or [])


def _table_substantive(grid, blk):
    """True when the table carries a non-zero number or a real (long) text cell."""
    rows = blk["rows"]
    cols = blk["cols"]
    hdr = int(blk.get("header_rows") or 0)
    for i, r in enumerate(rows):
        for c in cols:
            md = grid.cover.get((r, c))
            if md and not (md["ar"] == r and md["ac"] == c):
                continue
            cd = grid.cell(r, c)
            v = cd["value"]
            if isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) > ZERO_EPS:
                return True
            t = cd["txt"].strip()
            if i >= hdr and t and not cd["is_num"] and not cd["is_date"]:
                if len(t) >= TABLE_TEXT_MIN and not re.match(r"^[×√*\-—\s]+$", t):
                    return True
    return False


def _text_substantive(t):
    """Real sentence (as opposed to a template prompt or a bare caption/label)."""
    t = str(t or "").strip()
    if not t:
        return False
    if PROMPT_RE.match(t):
        return False
    if len(t) <= 45 and PROMPT_ANY_RE.search(t):
        return False
    if len(t) >= PROMPT_MIN_LEN:
        return True
    if len(t) >= 10 and t[-1] in "。；！？：:":
        return True
    return False


def _is_caption(blk):
    if blk.get("type") == "heading":
        return True
    if blk.get("type") in ("para", "center_sub"):
        return bool(CAPTION_RE.match(str(blk.get("text", "")).strip()))
    return False


def hide_zero_sections(blocks, grid):
    """Drop caption-led sub-sections whose tables carry only zero/blank values.

    A section starts at a heading or at an item caption paragraph (（n）/n、/一、/①).
    A section is hidden only when it contains at least one table, none of its tables has
    a non-zero number or a real text cell, and every paragraph / caption inside it is
    only a template prompt or a bare label (never a real sentence).  Parent captions are
    hidden together with all of their children.  Blocks before the first caption (root
    level) are never dropped as a group; only a zero-only table directly at root level is
    dropped, and only when the region has substantive content elsewhere.  When something
    was hidden, bare caption paragraphs left without a following table are pruned too.
    Returns (kept_blocks, hidden_rows sorted, hidden_sections list).
    """
    root = {"lvl": 0, "cap": None, "items": []}
    stack = [root]
    for b in blocks:
        if _is_caption(b):
            lvl = int(b.get("level") or 2) if b.get("type") == "heading" else 2
            node = {"lvl": lvl, "cap": b, "items": []}
            while len(stack) > 1 and stack[-1]["lvl"] >= lvl:
                stack.pop()
            stack[-1]["items"].append(node)
            stack.append(node)
        else:
            stack[-1]["items"].append(b)

    def evaluate(n):
        sub = False
        ntab = 0
        if n.get("cap") is not None and _text_substantive(n["cap"].get("text", "")):
            sub = True
        for it in n["items"]:
            if _is_node(it):
                cs, ct = evaluate(it)
                sub = sub or cs
                ntab += ct
            elif it.get("type") == "table":
                ntab += 1
                if _table_substantive(grid, it):
                    sub = True
            elif it.get("type") == "para":
                if _text_substantive(it.get("text", "")):
                    sub = True
        n["sub"] = sub
        n["ntab"] = ntab
        return sub, ntab

    evaluate(root)
    hidden_rows = set()
    hidden_secs = []

    def hide_all(n):
        if n.get("cap") is not None:
            hidden_rows.update(_block_rows(n["cap"]))
        for it in n["items"]:
            if _is_node(it):
                hide_all(it)
            else:
                hidden_rows.update(_block_rows(it))

    def node_rows(n):
        rows = list(_block_rows(n["cap"])) if n.get("cap") is not None else []
        for it in n["items"]:
            if _is_node(it):
                rows += node_rows(it)
            else:
                rows += _block_rows(it)
        return rows

    def walk(n):
        out = []
        for it in n["items"]:
            if _is_node(it):
                if (not it["sub"]) and it["ntab"] > 0:
                    hidden_secs.append({"heading": str((it["cap"] or {}).get("text", ""))[:80] or "（无标题零值段）",
                                        "rows": sorted(set(node_rows(it))), "tables": it["ntab"]})
                    hide_all(it)
                else:
                    out.append(it["cap"])
                    out.extend(walk(it))
            else:
                if it.get("type") == "table" and root["sub"] and not _table_substantive(grid, it):
                    hidden_rows.update(_block_rows(it))
                    hidden_secs.append({"heading": "（无标题零值表格）", "rows": sorted(set(_block_rows(it))), "tables": 1})
                    continue
                out.append(it)
        return out

    kept = walk(root)
    # captions whose table was hidden: a bare caption paragraph not followed by a table
    if hidden_secs:
        out = []
        for i, b in enumerate(kept):
            if b.get("type") == "para":
                t = str(b.get("text", "")).strip()
                nxt = kept[i + 1] if i + 1 < len(kept) else None
                nxt_bare = (nxt is None) or (nxt.get("type") != "table" and not _text_substantive(nxt.get("text", "")))
                if (CAPTION_PAREN_RE.match(t) and len(t) <= 64
                        and not t.endswith(("。", "；", "！", "？", "：", ":"))
                        and nxt_bare):
                    hidden_rows.update(_block_rows(b))
                    hidden_secs.append({"heading": t[:80], "rows": sorted(set(_block_rows(b))), "tables": 0})
                    continue
            out.append(b)
        kept = out
    return kept, sorted(hidden_rows), hidden_secs


def detect_header_rows(grid, rows):
    """Leading header rows (supports multi-level group headers / tax-form subheader)."""
    rows = list(rows)
    if not rows:
        return 0
    first = row_info(grid, rows[0])
    first_numonly = sum(1 for a in first["anchors"] if a["is_num"])
    if first_numonly > 0:
        return 0
    if first["n"] == 0:
        return 0
    hdr = 1
    for k in range(1, min(4, len(rows))):
        prev = rows[k - 1]
        cur = row_info(grid, rows[k])
        ctexts = [a["txt"].strip() for a in cur["anchors"] if a["txt"].strip()]
        if any(t in ("是", "否", "不适用", "√", "×") or t.startswith("依据") for t in ctexts):
            break
        c_numonly = sum(1 for a in cur["anchors"] if a["is_num"])
        if c_numonly > 0:
            vals = [a["value"] for a in cur["anchors"] if a["is_num"]]
            if len(vals) >= 2 and all(abs(v - round(v)) < 1e-9 for v in vals) and sorted(int(v) for v in vals) == list(range(1, len(vals) + 1)):
                hdr += 1
            break
        if any(len(t) > 40 for t in ctexts):
            break
        prev_info = row_info(grid, prev)
        prev_anchors = prev_info["anchors"]
        has_merge = False
        for md in grid.merges:
            if md["ar"] <= prev <= md["r2"] and (md["c2"] > md["c1"]):
                if any(md["c1"] <= a["c"] <= md["c2"] for a in prev_anchors):
                    has_merge = True
                    break
        fewer = len(prev_anchors) <= 0.72 * max(1, len(cur["anchors"]))
        if (has_merge or fewer) and cur["n"] >= 2:
            hdr += 1
            continue
        break
    return hdr


# ---------------------------------------------------------------- header parsing
LABEL_PATTERNS = {
    "client": re.compile(r"被\s*审\s*计\s*单\s*位|被审计单位"),
    "project": re.compile(r"^项\s*目[:：]?"),
    "base": re.compile(r"项目基准日"),
    "prep": re.compile(r"编\s*制[:：]?"),
    "review": re.compile(r"复\s*核[:：]?"),
    "date": re.compile(r"日\s*期[:：]?"),
    "index": re.compile(r"索\s*引[:：]?"),
}


def split_kv(text):
    m = re.split(r"[:：]", str(text), maxsplit=1)
    return (m[0].strip(), m[1].strip() if len(m) > 1 else "")


def parse_standard_header(grid):
    """Find a standard 5-row audit header near the top; return (meta, consumed_rows)."""
    visible_top = grid.vrows[:30]
    firm_row = None
    firm_text = ""
    for r in visible_top:
        for c in grid.vcols:
            t = grid.anchor_txt(r, c)
            if t and ("会计师事务所" in t or "税务师事务所" in t):
                firm_row = r
                firm_text = t.strip()
                break
        if firm_row is not None:
            break
    if firm_row is None:
        return None, set()
    meta = {"firm": firm_text, "client": "", "project": "", "base": "", "prep": "", "prep_date": "",
            "review": "", "review_date": "", "index": "", "firm_row": firm_row, "extra": []}
    consumed = set()
    # gather up to 7 rows starting firm_row
    end_row = firm_row
    for r in range(firm_row, min(firm_row + 7, grid.r2 + 1)):
        row_txts = [(c, grid.anchor_txt(r, c).strip()) for c in grid.vcols if grid.anchor_txt(r, c).strip()]
        if not row_txts:
            continue
        matched_label = False
        row_extra = []
        for c, t in row_txts:
            tn = norm_space(t)
            if re.match(r"^(被审计单位|项目基准日|编制|复核|索引|项目[:：]|日期[:：]?)", tn):
                matched_label = True
            if re.match(r"^被\s*审\s*计\s*单\s*位", t):
                meta["client"] = split_kv(t)[1] or re.sub(r"^被\s*审\s*计\s*单\s*位\s*[:：]?", "", t).strip()
            elif re.match(r"^项目基准日", t):
                meta["base"] = split_kv(t)[1]
            elif re.match(r"^项\s*目\s*[:：]", t) or re.match(r"^项目[:：]", t):
                meta["project"] = split_kv(t)[1]
            elif re.match(r"^编\s*制\s*[:：]?", t):
                val = ""
                for c2, t2 in row_txts:
                    if c2 > c:
                        val = t2
                        break
                meta["prep"] = val
            elif re.match(r"^复\s*核\s*[:：]?", t):
                val = ""
                for c2, t2 in row_txts:
                    if c2 > c:
                        val = t2
                        break
                meta["review"] = val
            elif re.match(r"^索\s*引\s*[:：]?", t):
                val = ""
                for c2, t2 in row_txts:
                    if c2 > c:
                        val = t2
                        break
                meta["index"] = val
            elif re.match(r"^日\s*期\s*[:：]?", t):
                val = ""
                for c2, t2 in row_txts:
                    if c2 > c:
                        val = t2
                        break
                left = [t2 for c2, t2 in row_txts if c2 < c]
                joined_left = " ".join(left)
                if "复核" in joined_left:
                    meta["review_date"] = val
                elif "编制" in joined_left:
                    meta["prep_date"] = val
                else:
                    if r <= firm_row + 1:
                        if not meta["prep_date"]:
                            meta["prep_date"] = val
                    elif not meta["review_date"]:
                        meta["review_date"] = val
            elif c <= 4 and len(t) >= 10 and not re.match(r"^(无锡东林|东林|会计师事务所)", t):
                # 非标准表头行文字（如 示例企业乙版把「程序：……」写在 被审计单位 行）：先暂存，
                # 只有该行确实是表头行（含标准标签）时才收进 extra；否则该行是标题行，由标题逻辑处理
                row_extra.append(t)
        if matched_label:
            for _t in row_extra:
                if _t not in meta["extra"]:
                    meta["extra"].append(_t)
        if matched_label or (r <= firm_row + 1):
            consumed.add(r)
            end_row = r
        else:
            break
    # normalise: values may be datetimes/strings
    ws = grid.ws
    # find actual date values if label parsing got blanks (e.g. merged)
    for r in consumed:
        vals = []
        for c in grid.vcols:
            cell = ws.cell(r, c)
            if cell.value is not None and grid.anchor_txt(r, c).strip():
                vals.append((c, cell.value, grid.anchor_txt(r, c).strip()))
        for c, raw, txt in vals:
            if isinstance(raw, (_dt.datetime, _dt.date)):
                lefttxt = " ".join(t for cc, _, t in vals if cc < c)
                if "复核" in lefttxt:
                    meta["review_date"] = fmt_date(raw)
                elif "编制" in lefttxt or r <= firm_row + 1:
                    meta["prep_date"] = fmt_date(raw)
    # clean dates/values
    for k in ("prep_date", "review_date"):
        if meta[k]:
            meta[k] = meta[k].strip()
    meta["client"] = meta["client"] or ""
    meta["project"] = meta["project"] or ""
    meta["base"] = meta["base"] or ""
    meta["index"] = meta["index"] or grid.name
    meta["header_rows"] = sorted(consumed)
    meta["header_end"] = max(consumed) if consumed else firm_row + 4
    meta["firm_row"] = firm_row
    return meta, consumed


def find_firm_rows(grid):
    """Locate genuine header blocks (firm name banner with nearby audit-header labels)."""
    rows = []
    for r in grid.vrows:
        hit = False
        for c in grid.vcols:
            t = norm_space(grid.anchor_txt(r, c))
            if t and ("会计师事务所" in t or "税务师事务所" in t) and len(t) <= 26 and t.startswith(("无锡东林", "东林")):
                hit = True
                break
        if not hit:
            continue
        nearby = False
        for rr in grid.vrows:
            if rr < r or rr > r + 7:
                continue
            for c in grid.vcols:
                tt = norm_space(grid.anchor_txt(rr, c))
                if tt and (re.match(r"^被审计单位[:：]", tt) or tt.startswith("项目基准日") or re.match(r"^编制[:：]", tt)):
                    nearby = True
                    break
            if nearby:
                break
        if nearby:
            rows.append(r)
    return rows


# ---------------------------------------------------------------- model build
def build_generic_model(grid, name, inv):
    model = {
        "sheet": name, "index": name, "family": "other", "subtitle": "", "code": "",
        "procedure": [], "workspace": [], "notes": [], "note_title": "",
        "has_procedure": False, "has_notes": False, "procedure_source": "未单独列示",
        "omitted_blank_rows": [], "omitted_empty_cols": [], "omitted_adjustment_rows": [],
        "header_raw": {},
        "blocks_info": [],
    }
    firm_rows = find_firm_rows(grid)
    meta, consumed = parse_standard_header(grid)
    model["header_raw"] = meta or {}
    start_after = 0
    title = ""
    subtitle = ""
    if meta:
        used = set(consumed)
        # title is first non-empty row after header block
        for r in grid.vrows:
            if r <= meta["header_end"]:
                continue
            info = row_info(grid, r)
            if info["n"] == 0:
                continue
            if info["n"] == 1 and not (info["anchors"][0]["is_num"] or info["anchors"][0]["is_date"]):
                title = info["anchors"][0]["txt"].strip()
                used.add(r)
            break
        extra_firm = [r for r in firm_rows if r not in set(range(meta["firm_row"], meta["firm_row"] + 8))]
        model["header_meta"] = meta
        model["title"] = title or meta.get("project") or name
        model["index"] = meta.get("index") or name
        model["client"] = meta.get("client") or DEFAULT_CLIENT
        model["project"] = meta.get("project") or model["title"]
        model["base"] = meta.get("base") or DEFAULT_DATE
        model["prep"] = meta.get("prep") or "—"
        model["prep_date"] = meta.get("prep_date") or "—"
        model["review"] = meta.get("review") or "—"
        model["review_date"] = meta.get("review_date") or "—"
        model["firm"] = meta.get("firm") or DEFAULT_FIRM
        model["_header_used_rows"] = sorted(used)
        body_rows = [r for r in grid.vrows if r not in used]
        # remaining repeated header blocks: keep them as subheadings/compact lines in parser?
        # Our generic parser will treat them as tables/paragraphs; acceptable.
        model["_body_rows"] = body_rows
        model["_extra_firm_rows"] = extra_firm
    else:
        # no standard header: title block from initial single-cell rows
        model["firm"] = DEFAULT_FIRM
        model["client"] = DEFAULT_CLIENT
        model["base"] = DEFAULT_DATE
        model["index"] = name
        model["prep"] = "—"; model["prep_date"] = "—"
        model["review"] = "—"; model["review_date"] = "—"
        used = set()
        lead = []
        for r in grid.vrows[:20]:
            info = row_info(grid, r)
            if info["n"] == 0:
                continue
            if info["numeric_n"] > 0 or info["n"] >= 3:
                break
            for a in info["anchors"]:
                t = a["txt"].strip()
                if t and not (a["is_num"] or a["is_date"]):
                    lead.append((r, t))
        for r, t in lead:
            if norm_space(t) == norm_space(DEFAULT_CLIENT):
                model["client"] = t
                used.add(r)
        kw = ("说明书", "说明", "报告", "函", "声明书", "声明", "记录", "协议", "问卷", "计划", "情况表", "表")
        best = None
        for r, t in lead:
            if r in used:
                continue
            tn = norm_space(t)
            if len(tn) < 6 or len(tn) > 40:
                continue
            if "$" in t or re.match(r"^[A-Z]\d+", tn):
                continue
            if re.match(r"^(附件|关于|单位|日期|项目|地址|电话|被审计)", tn):
                if "说明" not in tn and "报告" not in tn:
                    continue
            sc = 0
            for k in kw:
                if k in tn:
                    sc += len(k)
                    break
            if sc == 0:
                continue
            cand = (sc, len(tn), -r, r, t)
            if best is None or cand > best:
                best = cand
        if best:
            r, t = best[3], best[4]
            used.add(r)
            model["title"] = t
        else:
            model["title"] = name
        model["project"] = model["title"]
        model["_header_used_rows"] = sorted(used)
        body_rows = [r for r in grid.vrows if r not in used]
        model["_body_rows"] = body_rows
    model["subtitle"] = subtitle
    return model


def find_marker_row(grid, rows, pattern):
    for idx, r in enumerate(rows):
        for c in grid.vcols:
            t = grid.anchor_txt(r, c).strip()
            if not t:
                continue
            if pattern(t):
                return idx, r, c, t
    return None


NOTE_RE = re.compile(r"^(审计说明及结论|审核说明及结论|审计说明|审核说明|审计结论|审计意见)\s*[:：]?")
ADJ_RE = re.compile(r"审计过程中识别出的错报事项|审计过程中识别的错报事项|错报事项")
PROC_RE = re.compile(r"^(审计程序|程序说明|审计目标|审计步骤)\s*[:：]?\s*$")
WORKDONE_RE = re.compile(r"^(工作记录|Workdone|审计过程|程序执行|执行情况|审计过程记录)\s*[:：]?", re.I)


def build_standard_body(grid, name, model):
    rows = list(model["_body_rows"])
    extra_firms = sorted(model.get("_extra_firm_rows") or [])
    if extra_firms:
        # multi-block worksheet (e.g. B9-6 with four sub-templates): render sequentially
        bounds = [grid.r1] + extra_firms + [grid.r2 + 1]
        blocks = []
        # first segment rows after title
        seg0 = [r for r in rows if r < extra_firms[0]]
        blocks.extend(parse_region(grid, seg0, mode="note"))
        for i in range(len(extra_firms)):
            f = extra_firms[i]
            seg_end = bounds[i + 2] - 1
            # header block occupies f..f+4; title f+5
            title_r = f + 5
            title_txt = ""
            for c in grid.vcols:
                t = grid.anchor_txt(title_r, c).strip()
                if t:
                    title_txt = t
                    break
            idx_txt = ""
            proj_txt = ""
            for rr in range(f, min(f + 6, seg_end + 1)):
                for c in grid.vcols:
                    t = grid.anchor_txt(rr, c).strip()
                    if not t:
                        continue
                    if re.match(r"^索\s*引\s*[:：]?", t):
                        for c2 in grid.vcols:
                            if c2 > c and grid.anchor_txt(rr, c2).strip():
                                idx_txt = grid.anchor_txt(rr, c2).strip()
                                break
                    elif re.match(r"^项\s*目\s*[:：]", t):
                        proj_txt = split_kv(t)[1]
            head = title_txt or proj_txt or name
            if idx_txt:
                head = "%s（索引 %s）" % (head, idx_txt)
            blocks.append({"type": "heading", "level": 1, "text": head, "_rows": [title_r]})
            model["_header_used_rows"] = sorted(set(list(model.get("_header_used_rows") or []) + list(range(f, title_r + 1))))
            body = [r for r in grid.vrows if title_r < r <= seg_end]
            blocks.extend(parse_region(grid, body, mode="note"))
        model["workspace"] = blocks
        model["procedure"] = []
        model["notes"] = []
        model["has_procedure"] = False
        model["has_notes"] = False
        model["multi_block"] = True
        model["_omitted_rows_all"] = [r for r in rows if not grid.row_has_anything(r)]
        return model
    # drop trailing all-empty rows from consideration
    # find note marker
    nm = find_marker_row(grid, rows, lambda t: bool(NOTE_RE.match(t)))
    # note marker may be a long cell starting with marker + content; still match
    note_idx = nm[0] if nm else None
    note_start_row = nm[1] if nm else None
    note_col = nm[2] if nm else None
    note_marker_text = nm[3] if nm else ""
    pre_rows = rows[:note_idx] if note_idx is not None else rows
    post_rows = rows[note_idx:] if note_idx is not None else []

    # adjustment marker
    am = find_marker_row(grid, pre_rows, lambda t: bool(ADJ_RE.search(t)) and len(t) < 60)
    adj_idx = am[0] if am else None
    work_rows = pre_rows[:adj_idx] if adj_idx is not None else pre_rows
    adj_rows = pre_rows[adj_idx:] if adj_idx is not None else []

    # ---- program detection in work_rows
    prog_marker = None
    for idx, r in enumerate(work_rows):
        for c in grid.vcols:
            t = grid.anchor_txt(r, c).strip()
            if t and PROC_RE.match(norm_space(t)) and len(t) < 30:
                prog_marker = (idx, r)
                break
        if prog_marker:
            break
    procedure_rows = []
    rest_work = list(work_rows)
    if prog_marker:
        pidx = prog_marker[0]
        # find workdone marker after it
        wd = None
        for j in range(pidx + 1, len(work_rows)):
            r = work_rows[j]
            hit = False
            for c in grid.vcols:
                t = grid.anchor_txt(r, c).strip()
                if t and WORKDONE_RE.match(norm_space(t)) and len(t) < 40:
                    hit = True
                    break
            if hit:
                wd = j
                break
        if wd is not None:
            procedure_rows = work_rows[pidx:wd]
            rest_work = work_rows[:pidx] + work_rows[wd:]
        else:
            # collect until first table-like row
            end = pidx
            for j in range(pidx, len(work_rows)):
                info = row_info(grid, work_rows[j])
                if j > pidx and (info["numeric_n"] > 0 or info["n"] >= 3):
                    break
                end = j + 1
            procedure_rows = work_rows[pidx:end]
            # trim trailing heading/caption rows into workspace
            while len(procedure_rows) > 1:
                last = procedure_rows[-1]
                info = row_info(grid, last)
                if info["n"] == 1 and not info["anchors"][0]["is_num"] and HEAD_PAT.match(norm_space(info["anchors"][0]["txt"])):
                    procedure_rows.pop()
                    rest_work = [last] + rest_work[len(rest_work) - (len(rest_work) - 0):]
                    # simpler rebuild below
                    break
                break
            rest_work = [r for r in work_rows if r not in set(procedure_rows)]
    else:
        # leading prose before first table-like row as procedure if it has procedure keywords
        first_tbl = None
        for j, r in enumerate(work_rows):
            info = row_info(grid, r)
            if j > 0 and (info["numeric_n"] > 0 or info["n"] >= 3):
                first_tbl = j
                break
        if first_tbl and first_tbl > 0:
            lead = work_rows[:first_tbl]
            lead_txt = " ".join(grid.anchor_txt(r, c).strip() for r in lead for c in grid.vcols)
            allow_kw = not (name.startswith("Z") or name.startswith("S") or name in ("首页", "KM") or name.startswith("索引"))
            if allow_kw and re.search(r"审计程序|程序|目标|步骤|实施|了解被审计单位|风险评估|控制测试|实质性程序", lead_txt):
                # move trailing heading row that is a table caption (followed by table) to workspace
                while len(lead) > 1:
                    last = lead[-1]
                    info = row_info(grid, last)
                    if info["n"] == 1 and HEAD_PAT.match(norm_space(info["anchors"][0]["txt"])) and len(info["anchors"][0]["txt"]) < 40:
                        # caption if ends with 项目/列示/情况/表 etc. or next row table
                        lead = lead[:-1]
                        break
                    break
                procedure_rows = lead
                rest_work = [r for r in work_rows if r not in set(procedure_rows)]

    # ---- render procedure
    if procedure_rows:
        blocks = parse_region(grid, procedure_rows, mode="procedure", prose_mode=True)
        model["procedure"] = blocks
        model["has_procedure"] = bool(blocks)
        model["procedure_source"] = "源表程序/目标段落" if not prog_marker else "源表审计程序段"

    # ---- omit lone-zero template filler rows for A/B/C/D workpapers
    zero_rows = []
    if re.match(r"^[ABCD]", name):
        filtered = []
        for r in rest_work:
            texts = []
            for c in grid.vcols:
                t = grid.anchor_txt(r, c).strip()
                if t:
                    texts.append(t)
            if texts and all(t == "-" for t in texts):
                zero_rows.append(r)
            else:
                filtered.append(r)
        rest_work = filtered
    model["omitted_zero_rows"] = zero_rows
    # ---- render workspace (rest_work)
    DOC_PROSE = {"ZS4", "ZS2", "ZS3", "ZS10", "ZK5.1", "ZK6", "ZK10", "Z13", "Z7", "Z8", "Z11",
                 "Z1", "Z5", "Z12.2", "Z12.4"}
    work_blocks = parse_region(grid, rest_work, mode="workspace", prose_mode=(name in DOC_PROSE),
                                bold_labels=(name in ("Z9.1", "Z9.2", "ZK3.1", "ZK3.2", "ZK3.3", "ZK3.4", "ZK3.5")))
    # omit fully blank rows tracking
    model["workspace"] = work_blocks
    model["_omitted_rows_all"] = [r for r in rows if not grid.row_has_anything(r)]

    # adjustment block
    if adj_rows:
        # emptiness test
        labels_only = set()
        empty_adj = True
        for r in adj_rows:
            for c in grid.vcols:
                t = grid.anchor_txt(r, c).strip()
                if not t:
                    continue
                tn = norm_space(t)
                if any(k in tn for k in ("错报事项", "错报原因", "调整分录", "报表项目", "明细科目", "借方金额", "贷方金额", "调整金额", "备注")) and len(tn) < 20:
                    continue
                if tn in ("", "1.", "2."):
                    continue
                # any numeric data or other text => not empty
                if grid.cell(r, c)["is_num"] and grid.cell(r, c)["value"] not in (0, None):
                    empty_adj = False
                    break
                if t.strip() not in ("", "无", "0", "0.00"):
                    if not (any(k in tn for k in ("错报", "调整", "报表项目", "明细科目", "借方", "贷方", "备注")) or tn in ("—", "-", "***")):
                        empty_adj = False
                        break
            if not empty_adj:
                break
        if empty_adj:
            model["omitted_adjustment_rows"] = list(adj_rows)
            model["adjustment_empty"] = True
        else:
            model["adjustment_empty"] = False
            adj_blocks = parse_region(grid, adj_rows, mode="workspace")
            model["workspace"].extend([{"type": "subheading", "text": "审计过程中识别出的错报事项"}] + adj_blocks)

    # ---- notes
    if note_idx is not None:
        m = NOTE_RE.match(note_marker_text)
        note_title = m.group(1) if m else "审计说明及结论"
        model["note_title"] = note_title
        model["has_notes"] = True
        rest_txt = note_marker_text[m.end():].strip() if m else ""
        # rows after marker
        after = post_rows[1:]
        note_blocks = []
        if rest_txt:
            note_blocks.extend(parse_region(grid, [note_start_row], mode="note"))  # not used likely
            note_blocks = [b for b in note_blocks if b is not None]
        # remove marker cell value from first row if it also has other content
        # parse post rows; first row may contain other anchors besides marker cell
        if rest_txt:
            # replace cell text virtually: create paragraph first, then parse other cells on same row rare
            note_blocks = [{"type": "para", "text": rest_txt}]
        else:
            note_blocks = []
        # preserve any extra cells on the marker row besides the marker cell itself (e.g. stranded totals)
        extra_cols = [c for c in grid.vcols if c != note_col and grid.anchor_txt(note_start_row, c).strip()]
        if extra_cols:
            note_blocks.append({"type": "table", "rows": [note_start_row], "cols": extra_cols, "header_rows": 0,
                                "bold_labels": False, "total_idx": [], "omitted_cols": []})
        parsed_after = parse_region(grid, after, mode="note", prose_mode=True)
        note_blocks.extend(parsed_after)
        model["notes"] = note_blocks
        # count note structure
    # record left/right content? done
    return model


# ---------------------------------------------------------------- ZK4 notes
def build_zk4_model(grid, name, inv):
    model = {
        "sheet": name, "index": "ZK4", "family": "notes",
        "firm": DEFAULT_FIRM, "client": DEFAULT_CLIENT, "project": "财务报表附注", "base": DEFAULT_DATE,
        "prep": "—", "prep_date": "—", "review": "—", "review_date": "—",
        "title": "2025年度财务报表附注", "subtitle": "", "code": "",
        "procedure": [], "workspace": [], "notes": [], "note_title": "",
        "has_procedure": False, "has_notes": False, "procedure_source": "未单独列示",
        "omitted_blank_rows": [], "omitted_empty_cols": [], "omitted_adjustment_rows": [],
        "blocks_info": [], "header_raw": {},
    }
    # find title in rows: B3 2025年度财务报表附注; B2 client
    title = "2025年度财务报表附注"
    used = set()
    for r in grid.vrows[:8]:
        for c in grid.vcols:
            t = grid.anchor_txt(r, c).strip()
            if not t:
                continue
            if t == grid.ws.title or t == DEFAULT_CLIENT:
                used.add(r)
            elif "财务报表附注" in t or "附注" in t and len(t) < 40:
                title = t
                used.add(r)
    model["title"] = title
    rows = [r for r in grid.vrows if r not in used]
    blocks = parse_region(grid, rows, mode="workspace", zk4=True)
    model["workspace"] = blocks
    model["_omitted_rows_all"] = [r for r in rows if not grid.row_has_anything(r)]
    return model


# ---------------------------------------------------------------- statements
def build_statement_model(grid, name, inv):
    titles = {"ZK3.1": ("资产负债表", "财务报表"), "ZK3.2": ("利润表", "财务报表"), "ZK3.3": ("现金流量表", "财务报表"),
              "ZK3.4": ("所有者权益变动表", "财务报表"), "ZK3.5": ("所有者权益变动表(续)", "财务报表")}
    tname, proj = titles.get(name, (name, "财务报表"))
    model = {
        "sheet": name, "index": name, "family": "statement",
        "firm": DEFAULT_FIRM, "client": DEFAULT_CLIENT, "project": proj, "base": DEFAULT_DATE,
        "prep": "—", "prep_date": "—", "review": "—", "review_date": "—",
        "title": tname, "subtitle": "", "code": "",
        "procedure": [], "workspace": [], "notes": [], "note_title": "",
        "has_procedure": False, "has_notes": False, "procedure_source": "未单独列示",
        "omitted_blank_rows": [], "omitted_empty_cols": [], "omitted_adjustment_rows": [],
        "blocks_info": [], "header_raw": {},
        "statement": True,
    }
    ws = grid.ws
    # discover rows and columns from effective area
    vr = grid.vrows
    if not vr:
        return model
    # title/meta/footer/fixed table row layout per statement
    first = vr[0]
    # collect full-width text lines at top/bottom and table rows
    # Identify title row: contains 资产负债表 / 利润表 / 现金流量表 / 所有者权益变动表
    title_row = None
    pre_title_lines = []
    for r in vr[:5]:
        txt = " ".join(grid.anchor_txt(r, c).strip() for c in grid.vcols if grid.anchor_txt(r, c).strip())
        if any(k in norm_space(txt) for k in ("资产负债表", "利润表", "现金流量表", "所有者权益变动表")) and len(norm_space(txt)) <= 40:
            title_row = r
            model["title"] = clean_title(txt).replace(" ", "") if len(norm_space(txt)) > 0 else tname
            break
        elif txt.strip():
            pre_title_lines.append(txt.strip())
    if title_row is None:
        title_row = first
    model["title"] = {"ZK3.1": "资产负债表", "ZK3.2": "利润表", "ZK3.3": "现金流量表",
                      "ZK3.4": "所有者权益变动表", "ZK3.5": "所有者权益变动表（续）"}.get(name, model["title"])
    # subtitle/date row = next row after title row with a single date/period
    subtitle = ""
    meta_line = ""
    unit_line = ""
    header_row = None
    footer_rows = []
    # inspect rows
    for r in vr:
        vals = [(c, grid.anchor_txt(r, c).strip()) for c in grid.vcols if grid.anchor_txt(r, c).strip()]
        if not vals:
            continue
        joined = " ".join(v for c, v in vals)
        if r > title_row and not subtitle and len(vals) == 1:
            raw = None
            for c in grid.vcols:
                cell = ws.cell(r, c)
                if grid.anchor_txt(r, c).strip():
                    raw = cell.value
                    break
            if isinstance(raw, (_dt.datetime, _dt.date)):
                subtitle = fmt_date(raw) if name in ("ZK3.1",) else ("%d年度" % raw.year if "年度" not in vals[0][1] else vals[0][1])
            else:
                subtitle = vals[0][1]
            continue
        if r > title_row and ("编制单位" in joined or "单位：" in joined or "单位:" in joined):
            if not meta_line or "编制单位" in joined:
                meta_line = joined
            continue
        if any(k in joined for k in ("法定代表人", "后附财务报表附注", "主管会计工作负责人")):
            footer_rows.append(r)
            continue
        # header row detection
        if name not in ("ZK3.4", "ZK3.5") and header_row is None:
            if len(vals) >= 3 and not any(isinstance(ws.cell(r, c).value, (int, float)) and not isinstance(ws.cell(r, c).value, bool) and ws.cell(r, c).value not in (0,) for c in grid.vcols):
                header_row = r
                continue
    # find table extent: from header_row to before footer rows (or last non-empty excluding blank)
    if name in ("ZK3.4", "ZK3.5"):
        header_row = 4
    footer_set = set(footer_rows)
    table_rows = []
    if header_row is not None:
        for r in vr:
            if r < header_row or r in footer_set:
                continue
            # stop after footer start if footer rows are consecutive at end
            if footer_rows and r > min(footer_rows) and r not in footer_set:
                # content after footer? keep? usually none
                if not any(grid.anchor_txt(r, c).strip() for c in grid.vcols):
                    continue
                continue
            if grid.row_has_anything(r, grid.vcols):
                table_rows.append(r)
    # header rows count: ZK3.1 1, ZK3.2 1, ZK3.3 1, ZK3.4/3.5 3
    hdr_n = 3 if name in ("ZK3.4", "ZK3.5") else 1
    if name in ("ZK3.4", "ZK3.5") and (header_row is None or header_row not in table_rows):
        # row 4 is the multi-level header (merged title row on top)
        cand = [r for r in table_rows if r <= 6]
        if cand:
            header_row = min(cand)
            table_rows = table_rows[table_rows.index(header_row):]
    # strip any leading rows before actual header (e.g., title/date/meta rows)
    if header_row in table_rows:
        table_rows = table_rows[table_rows.index(header_row):]
    # special: ZK3.1 row5 header, rows6-37 data, footer 38/39 already excluded
    blocks = []
    for pt in pre_title_lines:
        blocks.append({"type": "center_note", "text": pt})
    if model.get("code"):
        blocks.append({"type": "para", "text": model["code"]})
    if subtitle:
        blocks.append({"type": "center_sub", "text": subtitle})
    if meta_line:
        blocks.append({"type": "meta_line", "text": meta_line})
    if table_rows:
        blk = make_table_block(grid, table_rows, header_rows=hdr_n, bold_labels=True)
        if blk:
            blk["statement"] = True
            blocks.append(blk)
    for r in footer_rows:
        vals = [grid.anchor_txt(r, c).strip() for c in grid.vcols if grid.anchor_txt(r, c).strip()]
        if vals:
            blocks.append({"type": "center_note", "text": "　".join(vals)})
    model["workspace"] = blocks
    return model


# ---------------------------------------------------------------- family classify
def classify_family(name, model, grid):
    if name in ("ZK3.1", "ZK3.2", "ZK3.3", "ZK3.4", "ZK3.5"):
        return "statement"
    if name == "ZK4":
        return "notes"
    if re.match(r"^S(\d|$|S|-|0|1|2|3|4|5|6|7|8|9)", name) or name == "SS":
        return "tax_form"
    if name == "KM" or name.startswith("索引"):
        return "index"
    if name == "首页":
        return "home"
    if re.match(r"^[GHS]", name):
        if re.match(r"^G5|^G7|^G8|^G9|^G[0-9]|^H1", name):
            return "tax_audit"
    if re.match(r"^[XY]", name):
        return "risk_program"
    if re.match(r"^D[0-9]", name):
        return "audit_lead"
    if re.match(r"^[ABC]", name):
        return "audit_workpaper"
    if re.match(r"^(ZS|ZK5|ZK6|ZK10|Z)", name):
        return "report_doc"
    return "other"


# ---------------------------------------------------------------- rendering
FONT_NORMAL = 9.0
FONT_DENSE = 8.0
FONT_STMT = 8.5


def _colsep(pt):
    if pt >= 9.0:
        return 4.2
    if pt >= 8.5:
        return 3.6
    if pt >= 8.0:
        return 3.2
    if pt >= 7.2:
        return 2.8
    if pt >= 6.5:
        return 2.4
    if pt >= 6.0:
        return 2.0
    if pt >= 5.5:
        return 1.4
    return 1.2


LEAD = {9.0: 11.4, 8.5: 10.2, 8.0: 9.6, 7.5: 9.0, 7.2: 8.7, 7.0: 8.4,
        6.5: 7.9, 6.0: 7.3, 5.5: 6.7, 5.0: 6.1}


def _lead(pt):
    return LEAD.get(round(pt, 1), round(pt * 1.22, 1))


def _gap_mm(pt=None):
    cs = COLSEP_PT if pt is None else _colsep(pt)
    return 2 * cs * 0.3528 + 0.35


def _col_profile(grid, blk, pt):
    rows = blk["rows"]
    hdr = blk.get("header_rows", 0)
    cols = blk["cols"]
    prof = {}
    for c in cols:
        p = {"c": c, "num": 0, "txtn": 0, "ndata": 0, "num_w": 0.0, "txt_w": 0.0,
             "hdr_w": 0.0, "long_text": False, "sign": False, "max_len": 0, "maxtok": 0.0, "maxtok_s": 0.0}
        for i, r in enumerate(rows):
            md = grid.cover.get((r, c))
            if md and not (md["ar"] == r and md["ac"] == c):
                continue
            cd = grid.cell(r, c)
            t = cd["txt"].strip()
            if not t:
                continue
            if "待签" in t:
                p["sign"] = True
            if i < hdr:
                span = 1
                if md:
                    span = max(1, sum(1 for cc in cols if md["c1"] <= cc <= md["c2"]))
                w = est_text_mm(t, pt, "") / span
                p["hdr_w"] = max(p["hdr_w"], w * (1.09 if cd.get("bold") else 1.0))
                continue
            p["ndata"] += 1
            w = est_text_mm(t, pt, "")
            if cd["is_num"] or cd["is_date"]:
                p["num"] += 1
                p["num_w"] = max(p["num_w"], w)
            else:
                p["txtn"] += 1
                p["txt_w"] = max(p["txt_w"], w)
                p["max_len"] = max(p["max_len"], len(t))
                for tok in TOKEN_RE.findall(t):
                    w_tok = est_text_mm(tok, pt, "")
                    p["maxtok"] = max(p["maxtok"], w_tok)
                    if len(tok) < 10:
                        p["maxtok_s"] = max(p.get("maxtok_s", 0.0), w_tok)
                if len(t) > 30:
                    p["long_text"] = True
        prof[c] = p
    return prof


def _specs_at(grid, blk, pt):
    """Return (specs, kind) where specs[c] = {kind, w(nat fixed mm), txt_w, hdr_w, sign}."""
    prof = _col_profile(grid, blk, pt)
    cols = blk["cols"]
    specs = {}
    for c in cols:
        p = prof[c]
        hdr = p["hdr_w"]
        pad = 3.6 if pt >= 8.0 else max(2.2, 3.6 - (8.0 - pt) * 0.42)
        if p["sign"]:
            w = max(34.0, p["txt_w"] * 1.05 + pad)
            specs[c] = {"kind": "txt", "w": round(w, 1), "txt_w": p["txt_w"] * 1.05,
                        "hdr_w": hdr, "sign": True, "mintok": 34.0}
        elif p["num"] >= 1 and p["num"] >= 0.5 * max(1, p["ndata"]) and p["max_len"] <= 26:
            w = max(p["num_w"] * 1.05, min(hdr, 26.0), min(p["txt_w"] * 1.05, 30.0)) + pad
            w = max(w, 6.0)
            specs[c] = {"kind": "num", "w": round(w, 1), "txt_w": 0.0, "hdr_w": hdr, "sign": False, "mintok": 0.0}
        else:
            w = max(p["txt_w"] * 1.05, min(p["num_w"] * 1.05, 60.0), min(hdr, 26.0)) + pad
            w = max(w, 6.0)
            specs[c] = {"kind": "txt", "w": round(w, 1), "txt_w": p["txt_w"] * 1.05,
                        "hdr_w": hdr, "sign": p["sign"], "mintok": round(p["maxtok"] * 1.07 + pad, 1),
                        "mintok_s": round(p.get("maxtok_s", 0.0) * 1.07 + pad, 1)}
    return specs, prof


def _pad_mm(pt):
    return 3.6 if pt >= 8.0 else max(2.2, 3.6 - (8.0 - pt) * 0.42)


def _text_min_w(spec, pt, hard=False):
    """Minimum width of a wrapping text column.

    hard=False: comfortable wrap (about 6 CJK characters per line) used first;
    hard=True : absolute minimum (longest short unbreakable token or 2.3 characters).
    """
    ch = pt * 0.3528
    pad = _pad_mm(pt)
    if hard:
        m = max(spec.get("mintok_s", 0.0), 2.3 * ch + pad)
    else:
        m = max(spec.get("mintok_s", 0.0), 7.0 * ch + pad)
    return min(spec["w"], m)


def _num_wrap_min(grid, blk, c, spec, pt):
    """Narrowest width of a numeric column when its values may wrap after , or -."""
    pad = _pad_mm(pt)
    hdr = int(blk.get("header_rows") or 0)
    mx = 0.0
    for r in blk["rows"][hdr:]:
        md = grid.cover.get((r, c))
        if md and not (md["ar"] == r and md["ac"] == c):
            continue
        t = grid.cell(r, c)["txt"].strip()
        if not t:
            continue
        for piece in re.split(r"(?<=[,，\-])", t):
            mx = max(mx, est_text_mm(piece, pt, ""))
    hdr_txt = ""
    if hdr:
        hdr_txt = "".join(grid.cell(r, c)["txt"].strip() for r in blk["rows"][:hdr])
    hmin = min(est_text_mm(hdr_txt, pt, ""), 2.2 * pt * 0.3528) if hdr_txt else 0.0
    w = max(mx, hmin, 1.6 * pt * 0.3528) + pad + 0.5
    return round(min(spec["w"], max(w, 5.0)), 1)


def _shrink_to(widths, mins, budget):
    """Reduce widths towards mins (widest slack first) until their sum <= budget."""
    w = dict(widths)
    excess = sum(w.values()) - budget
    if excess <= 0:
        return w
    order = sorted(w, key=lambda c: (w[c] - mins[c]), reverse=True)
    for c in order:
        if excess <= 0:
            break
        room = w[c] - mins[c]
        if room <= 0:
            continue
        take = min(room, excess)
        w[c] -= take
        excess -= take
    return w


def plan_table(grid, blk, avail, force_pt=None):
    """Content-driven column plan that keeps every table within one page width.

    Pass 1 (comfortable): text columns wrap at ~8 CJK characters per line; numeric columns
    keep natural width, and are shrunk progressively (widest slack first, down to a width
    where values wrap after thousands separators / date hyphens) only as far as needed.
    Pass 2 (tight): text columns may drop to their hard minimum (~2.3 characters).
    Each pass walks the font ladder 9.0 -> 8.0 -> 7.2 -> 6.5 -> 6.0 -> 5.5 -> 5.0 -> 4.6 pt.
    Returns dict(font, specs, flex, weights, numwrap, compact, fits, need, natural, collen, scale).
    """
    cols = blk["cols"]
    is_stmt = bool(blk.get("statement"))
    if force_pt:
        cands = [force_pt]
    elif is_stmt:
        cands = [FONT_STMT, 8.0, 7.5, 7.0, 6.5, 6.0, 5.5, 5.0]
    else:
        cands = [FONT_NORMAL, FONT_DENSE, 7.2, 6.5, 6.0, 5.5, 5.0, 4.6, 4.4]
    best = None
    got = False
    for hard in (False, True):
        for pt in cands:
            gap = _gap_mm(pt)
            specs, prof = _specs_at(grid, blk, pt)
            natural = sum(specs[c]["w"] for c in cols) + gap * len(cols)
            gap_tot = gap * len(cols)
            avail_cols = avail - gap_tot - 0.6
            text_cols = [c for c in cols if specs[c]["kind"] == "txt" and not specs[c]["sign"]]
            num_cols = [c for c in cols if specs[c]["kind"] == "num"]
            sign_cols = [c for c in cols if specs[c]["kind"] == "txt" and specs[c]["sign"]]
            sign_sum = sum(specs[c]["w"] for c in sign_cols)
            t_nat = {c: specs[c]["w"] for c in text_cols}
            tmin = {c: _text_min_w(specs[c], pt, hard=hard) for c in text_cols}
            n_nat = {c: specs[c]["w"] for c in num_cols}
            n_min = {c: _num_wrap_min(grid, blk, c, specs[c], pt) for c in num_cols}
            chosen = None
            txt_sum = sum(tmin.values())
            if sign_sum + txt_sum + sum(n_nat.values()) <= avail_cols:
                chosen = ({c: n_nat[c] for c in num_cols}, {c: n_nat[c] for c in num_cols if n_nat[c] > n_min[c] + 0.3})
            else:
                budget = avail_cols - sign_sum - txt_sum
                if budget >= sum(n_min.values()) - 0.01:
                    nw = _shrink_to(n_nat, n_min, budget)
                    chosen = (nw, {c: nw[c] for c in num_cols if nw[c] < n_nat[c] - 0.3})
            if chosen is None:
                best = {"font": pt, "specs": specs, "flex": list(text_cols),
                        "weights": {c: tmin[c] for c in text_cols}, "numwrap": list(num_cols),
                        "compact": False, "fits": False,
                        "need": sign_sum + txt_sum + sum(n_min.values()) + gap_tot,
                        "natural": natural, "collen": {c: specs[c]["w"] for c in cols}}
                continue
            nw, numwrap = chosen
            fixed_sum = sign_sum + sum(nw.values())
            collen = {}
            for c in cols:
                if c in nw:
                    collen[c] = nw[c]
                elif c in sign_cols:
                    collen[c] = specs[c]["w"]
                else:
                    collen[c] = tmin[c]
            weights = {}
            slack = avail_cols - fixed_sum - sum(tmin.values())
            if text_cols:
                room = {c: max(0.0, t_nat[c] - tmin[c]) for c in text_cols}
                denom = sum(room.values())
                if slack > 0.05:
                    if denom > 1e-6:
                        take = min(slack, denom)
                        for c in text_cols:
                            weights[c] = tmin[c] + take * room[c] / denom
                        slack -= take
                        if slack > 0.05:
                            for c in text_cols:
                                weights[c] += slack * room[c] / denom
                            slack = 0.0
                    else:
                        for c in text_cols:
                            weights[c] = tmin[c] + slack * (tmin[c] / (sum(tmin.values()) or 1.0))
                        slack = 0.0
                else:
                    for c in text_cols:
                        weights[c] = tmin[c]
                for c in text_cols:
                    collen[c] = weights[c]
            best = {"font": pt, "specs": specs, "flex": list(text_cols), "weights": weights,
                    "numwrap": sorted(numwrap.keys()), "compact": False, "fits": True,
                    "need": fixed_sum + sum(tmin.values()) + gap_tot, "natural": natural,
                    "collen": collen, "hard_text": hard,
                    "scale": round(min(1.25, avail_cols / max(fixed_sum, 1.0)), 4) if not text_cols else 1.0}
            got = True
            break
        if got:
            break
    return best


def _flex_weights(plan):
    if plan.get("weights"):
        ws = dict(plan["weights"])
        return ws, (sum(ws.values()) or 1.0)
    specs = plan["specs"]
    ws = {}
    for c in plan["flex"]:
        ws[c] = max(24.0, min(specs[c]["txt_w"] + 3.6, 80.0), specs[c].get("mintok", 0.0))
    tot = sum(ws.values()) or 1.0
    return ws, tot


def _est_flex_widths(plan, avail):
    if not plan["flex"]:
        return {}
    gap = _gap_mm(plan.get("font")) * len(plan["specs"])
    collen = plan.get("collen") or {}
    fixed = sum(collen.get(c, plan["specs"][c]["w"]) for c in plan["specs"] if c not in plan["flex"])
    space = max(24.0, avail - fixed - gap)
    ws, tot = _flex_weights(plan)
    return {c: space * ws[c] / tot for c in plan["flex"]}


def chunk_columns(plan, avail):
    """Split columns into balanced logical chunks when even the dense table cannot fit."""
    cols = list(plan["specs"].keys())
    specs = plan["specs"]
    gap = _gap_mm(plan.get("font"))
    if plan["fits"]:
        return [cols]
    flex = set(plan["flex"])

    def w(c):
        return max(30.0, specs[c]["txt_w"] + 3.6, specs[c].get("mintok", 0.0)) if c in flex else specs[c]["w"]

    def est_width(cl):
        return sum(w(c) for c in cl) + gap * len(cl)

    # sticky identifier prefix: the leading one or two short columns
    sticky = [cols[0]]
    for c in cols[1:2]:
        if c not in flex and specs[c]["w"] <= 16.0 and specs[cols[0]]["w"] + specs[c]["w"] + gap <= 0.16 * avail:
            sticky.append(c)
    rest = [c for c in cols if c not in sticky]
    if not rest:
        return [cols]
    sw = sum(w(c) for c in sticky) + gap * len(sticky)
    cap = avail - sw - 0.6
    chunks = []
    cur = list(sticky)
    curw = 0.0
    for c in rest:
        cw = w(c) + gap
        if curw + cw > cap and len(cur) > len(sticky):
            chunks.append(cur)
            cur = list(sticky)
            curw = 0.0
        cur.append(c)
        curw += cw
    chunks.append(cur)
    out = []
    for ch in chunks:
        out.append([c for c in cols if c in set(ch)])
    return out


def latex_colspec(plan, cols, avail, scale=1.0):
    specs = plan["specs"]
    flex = set(plan["flex"])
    ws, tot = _flex_weights(plan) if flex else ({}, 1.0)
    parts = []
    collen = plan.get("collen") or {}
    for c in cols:
        wmm = collen.get(c, specs[c]["w"])
        if c in flex:
            al = "r" if specs[c]["kind"] == "num" else "l"
            parts.append("X[%.2f,%s]" % (ws[c], al))
        elif specs[c]["kind"] == "num":
            parts.append("Q[r,%.1fmm]" % (wmm * scale))
        else:
            parts.append("Q[l,%.1fmm]" % (wmm * scale))
    return "colspec={%s}" % " ".join(parts)


def _table_preamble(plan, cols, avail, compact=False, scale=1.0):
    keys = []
    if not compact:
        keys.append("width=\\linewidth")
    keys.append(latex_colspec(plan, cols, avail, scale=scale))
    pt = plan["font"]
    lead = _lead(pt)
    fkey = r"cells={valign=m,font=\fontsize{%.1fpt}{%.1fpt}\selectfont}" % (pt, lead)
    keys.append(fkey)
    keys.append("colsep=%.1fpt" % _colsep(pt))
    keys.append("rowsep=%.1fpt" % (0.2 if plan.get("stmt") else 1.0))
    return keys


def render_table_latex(grid, blk, cols, plan, avail, caption_note="", chunk_note="",
                       compact=False, notes_after=None):
    rows = blk["rows"]
    hdr = blk.get("header_rows", 0)
    N = len(rows)
    specs = plan["specs"]
    flex = set(plan["flex"])
    numwrap_set = set(plan.get("numwrap") or [])
    colset = set(cols)
    total_idx = set(blk.get("total_idx", []))
    gap = _gap_mm(plan.get("font"))
    est_flex = _est_flex_widths(plan, avail) if flex else {}
    scale = float(plan.get("scale", 1.0))
    col_w = {}
    collen_plan = plan.get("collen") or {}
    for c in cols:
        if c in flex:
            col_w[c] = est_flex.get(c, collen_plan.get(c, 30.0)) + gap
        else:
            col_w[c] = collen_plan.get(c, specs[c]["w"]) * scale + gap
    if compact and not flex:
        natural = sum(specs[c]["w"] for c in cols) + gap * len(cols)
        target = min(avail, max(natural, 0.55 * avail))
        if natural > 0:
            scale = target / natural
        for c in cols:
            col_w[c] = specs[c]["w"] * scale + gap
    lines = []
    if caption_note:
        lines.append(r"\par\vspace{1.2mm}{\centering{\heiti\fontsize{9.6pt}{12pt}\selectfont %s}\par}\vspace{0.8mm}" % tex_escape(caption_note))
    if chunk_note:
        lines.append(r"\par\noindent{\WPSmall\color{muted}%s\par}\vspace{0.7mm}" % tex_escape(chunk_note))
    keys = _table_preamble(plan, cols, avail, compact=compact, scale=scale)
    pt = plan["font"]
    bf = r"\fontsize{%.1fpt}{%.1fpt}\selectfont\bfseries" % (pt, _lead(pt))
    if hdr > 0 and N > hdr and hdr <= 3:
        keys.append("rowhead=%d" % hdr)
    for i in range(min(hdr, N)):
        keys.append("row{%d}={font=%s}" % (i + 1, bf))
    for i in sorted(total_idx):
        if i >= hdr and i < N and i not in range(min(hdr, N)):
            keys.append("row{%d}={font=%s}" % (i + 1, bf))
    hl = {}
    if hdr > 0:
        hl[1] = "0.8pt"
        if hdr < N:
            hl[hdr + 1] = "0.45pt"
    else:
        hl[1] = "0.8pt"
    for i in sorted(total_idx):
        if hdr <= i < N:
            idx = i + 1
            if idx not in hl:
                hl[idx] = "0.35pt"
    hl[N + 1] = "0.8pt"
    for k in sorted(hl):
        if k <= N + 1:
            keys.append("hline{%d}={%s}" % (k, hl[k]))
    body = []
    for i, r in enumerate(rows):
        toks = []
        for c in cols:
            md = grid.cover.get((r, c))
            anchor_here = True
            if md and not (md["ar"] == r and md["ac"] == c):
                anchor_here = False
            if md and anchor_here:
                rs = sum(1 for rr in rows[i:] if rr <= md["r2"])
                cs = sum(1 for cc in cols if md["c1"] <= cc <= md["c2"])
                cd = grid.cell(r, c)
                txt = cd["txt"]
                content = tex_cell(txt)
                if c in numwrap_set and content:
                    content = _soft_break_num(content)
                elif c in flex and content:
                    content = _soft_break_text(content)
                opts = []
                # vertical spans are kept only inside the header rows: longtblr cannot
                # break a \SetCell[r=] across pages (it hangs/errors on long tables)
                if rs > 1 and i < hdr:
                    opts.append("r=%d" % rs)
                if cs > 1:
                    opts.append("c=%d" % cs)
                if opts:
                    align = "l"
                    if len(txt.strip()) <= 14:
                        align = "c"
                    if cs > 1 and content and (len(txt.strip()) > 7 or "\n" in txt):
                        span_w = sum(col_w[cc] for cc in cols if md["c1"] <= cc <= md["c2"])
                        span_w = max(8.0, span_w - gap - 2.0)
                        inner = r"\centering " if align == "c" else r"\raggedright "
                        content = r"\parbox[t]{%.1fmm}{%s%s}" % (span_w, inner, content)
                    toks.append(r"\SetCell[%s]{%s}%s" % (",".join(opts), align, content))
                else:
                    toks.append(content)
            elif md and not anchor_here:
                toks.append("")
            else:
                cd = grid.cell(r, c)
                _cell = tex_cell(cd["txt"])
                if c in numwrap_set and _cell:
                    _cell = _soft_break_num(_cell)
                elif c in flex and _cell:
                    _cell = _soft_break_text(_cell)
                toks.append(_cell)
        body.append(" & ".join(toks) + r" \\")
    opts_str = ", ".join(keys)
    tex = [r"\begin{longtblr}[label=none,entry=none,presep=0pt,postsep=0pt]{%s}" % opts_str]
    tex.extend(body)
    tex.append(r"\end{longtblr}")
    lines.append("\n".join(tex))
    return "\n".join(lines)



def _soft_break_text(tex):
    """Allow line breaks inside long ASCII runs of a wrapping text column."""
    def rep(m):
        t = m.group(0)
        return r"\allowbreak{}".join(t[i:i + 8] for i in range(0, len(t), 8))
    return re.sub(r"(?<![\\A-Za-z0-9])[A-Za-z0-9]{10,}", rep, tex)


def _soft_break_num(tex):
    """Allow line breaks after thousands separators / date hyphens of a wrapped numeric cell."""
    t = re.sub(r",(?=[0-9])", lambda m: m.group(0) + r"\allowbreak{}", tex)
    t = re.sub(r"(?<=[0-9])-(?=[0-9])", lambda m: m.group(0) + r"\allowbreak{}", t)
    return t


def tex_cell(txt):
    if txt is None:
        return ""
    t = str(txt)
    if t.strip() == "":
        return ""
    t = t.replace("[待签]", SIGN_TOKEN).replace("待签", SIGN_TOKEN)
    m = re.match(r"^([ \u3000\t]+)", t)
    prefix = ""
    if m:
        raw = m.group(1)
        units = sum(2 if ch == "\u3000" else 1 for ch in raw)
        units = min(units, 16)
        if units > 0:
            prefix = r"\hspace*{%.2fem}" % (units * 0.28)
        t = t[len(raw):]
    t = t.rstrip().replace("\r\n", "\n").replace("\r", "\n")
    parts = []
    for i, p in enumerate(t.split("\n")):
        seg = _esc_sign(p.strip())
        parts.append((r"\newline{}" if i else "") + seg)
    return prefix + "".join(parts)


SIGN_TOKEN = "\x01SIGN\x01"


def _esc_sign(s):
    """Escape text for LaTeX; replace the 待签 marker with a 3cm signature rule."""
    if s is None:
        return ""
    s = str(s)
    if "待签" in s:
        s = s.replace("[待签]", SIGN_TOKEN).replace("待签", SIGN_TOKEN)
    if SIGN_TOKEN in s:
        return r"\signblank{}".join(tex_escape(seg) for seg in s.split(SIGN_TOKEN))
    return tex_escape(s)


def _join_soft(prev, cur):
    if not prev:
        return cur
    if not cur:
        return prev
    a, b = prev[-1], cur[0]
    a_ascii = a.isascii() and (a.isalnum() or a in ".,;:)]}%")
    b_ascii = b.isascii() and (b.isalnum() or b in "([{%")
    if a_ascii and b_ascii:
        return prev + " " + cur
    return prev + cur


def split_paragraphs(txt):
    """Merge hard-wrapped source lines into logical paragraphs (numbering starts a new item)."""
    raw = str(txt).replace("\r\n", "\n").replace("\r", "\n")
    lines = [ln.strip() for ln in raw.split("\n") if ln.strip()]
    paras = []
    for ln in lines:
        if not paras:
            paras.append(ln)
            continue
        if ITEM_RE.match(norm_space(ln)):
            paras.append(ln)
        elif paras[-1].rstrip().endswith(("：", ":")) and not re.search(r"[。；;]", ln):
            paras.append(ln)
        else:
            paras[-1] = _join_soft(paras[-1], ln)
    return paras


def render_para(txt):
    out = []
    for p in split_paragraphs(txt):
        body = _esc_sign(p)
        if not body:
            continue
        if ITEM_RE.match(norm_space(p)):
            out.append(r"\wphang{%s}" % body)
        else:
            out.append(r"\wpplain{%s}" % body)
    return "\n".join(out)


def col_letters_range(cols):
    cols = sorted(cols)
    res = []
    start = prev = cols[0]
    for c in cols[1:]:
        if c == prev + 1:
            prev = c
        else:
            res.append(get_column_letter(start) if start == prev else "%s–%s" % (get_column_letter(start), get_column_letter(prev)))
            start = prev = c
    res.append(get_column_letter(start) if start == prev else "%s–%s" % (get_column_letter(start), get_column_letter(prev)))
    return "、".join(res)


def render_table_block(grid, blk, model, avail):
    plan = plan_table(grid, blk, avail)
    plan["stmt"] = bool(blk.get("statement"))
    chunks = chunk_columns(plan, avail)
    out = []
    if len(chunks) == 1:
        out.append(render_table_latex(grid, blk, chunks[0], plan, avail, compact=plan["compact"]))
        return "\n".join(out)
    sticky = [c for c in chunks[0] if all(c in ch for ch in chunks[1:])]
    keys = "、".join(get_column_letter(c) for c in sticky) if sticky else ""
    for k, ch in enumerate(chunks, 1):
        letters = col_letters_range(ch)
        if k == 1:
            note = "列较多，本表分 %d 栏排版；本栏列 %s%s" % (
                len(chunks), letters,
                ("；关键列 %s 在本栏重复" % keys) if keys and len(sticky) < len(ch) else "")
        else:
            note = "（续）分栏 %d/%d｜本栏列 %s%s" % (
                k, len(chunks), letters,
                ("；关键列 %s 在本栏重复" % keys) if keys and len(sticky) < len(ch) else "")
        blk2 = dict(blk)
        blk2["cols"] = ch
        p2 = plan_table(grid, blk2, avail)
        p2["stmt"] = bool(blk.get("statement"))
        if not p2["flex"] and len(ch) >= 2:
            p2["flex"] = [max(ch, key=lambda c: p2["specs"][c]["w"])]
            p2["compact"] = False
        out.append(r"\par\needspace{26mm}" + render_table_latex(grid, blk, ch, p2, avail, chunk_note=note))
        if k < len(chunks):
            out.append(r"\clearpage")
    return "\n".join(out)


def render_blocks(grid, blocks, model, avail):
    out = []
    for _i, blk in enumerate(blocks):
        t = blk.get("type")
        _nxt = blocks[_i + 1] if _i + 1 < len(blocks) else None
        _nxt_t = _nxt.get("type") if _nxt else None
        if t == "heading":
            lvl = blk.get("level", 2)
            txt = str(blk["text"]).strip()
            if not txt:
                continue
            if _nxt_t == "table":
                out.append(r"\needspace{34mm}")
            if lvl == 1:
                out.append(r"\wphA{%s}" % _esc_sign(txt))
            elif lvl == 2:
                out.append(r"\wphB{%s}" % _esc_sign(txt))
            else:
                out.append(r"\wphC{%s}" % _esc_sign(txt))
        elif t == "subheading":
            out.append(r"\wphB{%s}" % _esc_sign(blk["text"]))
        elif t == "para":
            s = render_para(blk["text"])
            if s:
                if _nxt_t == "table" and CAPTION_RE.match(str(blk["text"]).strip()):
                    out.append(r"\needspace{34mm}")
                out.append(s)
        elif t == "center_sub":
            out.append(r"\wpcenter{\heiti\WPHb %s}" % _esc_sign(blk["text"]))
        elif t == "meta_line":
            raw = blk["text"]
            left, right = raw, ""
            mms = list(re.finditer(r"单位[:：]", raw))
            if mms:
                mm = None
                for cand in mms:
                    if cand.start() > 0 and raw[cand.start() - 2:cand.start()] == "编制":
                        continue
                    mm = cand
                if mm is None:
                    mm = mms[-1]
                left = raw[:mm.start()].strip()
                right = raw[mm.start():].strip()
            out.append(r"\par\noindent{\WPMeta %s\hfill %s\par}\vspace{0.9mm}" % (_esc_sign(left), _esc_sign(right)))
        elif t == "center_note":
            out.append(r"\wpcenter{\WPSmall\color{muted}%s}" % _esc_sign(blk["text"]))
        elif t == "table":
            out.append(render_table_block(grid, blk, model, avail))
    return "\n".join(out)


def render_sheet_latex(grid, model, orientation):
    avail = LANDSCAPE_MM if orientation == "landscape" else PORTRAIT_MM
    idx = model.get("index") or model["sheet"]
    title = model.get("title") or model["sheet"]
    fam = model.get("family")
    firm = model.get("firm", DEFAULT_FIRM)
    client = model.get("client", DEFAULT_CLIENT)
    project = model.get("project") or title
    base = model.get("base", DEFAULT_DATE)
    prep = model.get("prep", "—")
    pdate = model.get("prep_date", "—")
    review = model.get("review", "—")
    rdate = model.get("review_date", "—")

    def sigv(v):
        v = str(v or "").strip()
        if v in ("", "—", "-", "–") or "待签" in v:
            return r"\signblank{}"
        return _esc_sign(v)

    L = [r"\begin{firstheader}"]
    L.append(r"\noindent{\heiti\WPKicker %s}\hfill{\WPKickerR\color{muted}审计工作底稿}" % _esc_sign(firm))
    L.append(r"\par\vspace{1.1mm}\noindent{\color{rulegray}\rule{\linewidth}{0.8pt}}\par\vspace{2.8mm}")
    L.append(r"\begin{center}{\WPTitle %s\par}\end{center}" % _esc_sign(title))
    if fam == "statement":
        L.append(r"\vspace{1.2mm}\par\noindent{\color{rulegray}\rule{\linewidth}{0.45pt}}\par\vspace{1.1mm}")
        L.append(r"\noindent{\WPMeta 被审计单位：%s\hfill 底稿索引：\textbf{%s}\hfill 项目基准日：%s\par}" % (
            _esc_sign(client), _esc_sign(idx), _esc_sign(base)))
        L.append(r"\vspace{0.4mm}\noindent{\WPMeta 编\qquad 制：%s\hspace{1.6em}编制日期：%s\hfill 复\qquad 核：%s\hspace{1.6em}复核日期：%s\par}" % (
            sigv(prep), _esc_sign(pdate), sigv(review), _esc_sign(rdate)))
        L.append(r"\par\vspace{1.0mm}\noindent{\color{rulegray}\rule{\linewidth}{0.45pt}}\par\vspace{1.6mm}")
        L.append(r"\end{firstheader}")
        L.append(r"\def\runindex{%s}\def\runtitle{%s}\def\runclient{%s}" % (
            _esc_sign(idx), _esc_sign(title), _esc_sign(client)))
        blocks0 = []
        has_proc = False
        ws = model.get("workspace", [])
        if ws:
            blocks0.append(render_blocks(grid, ws, model, avail))
        return "\n".join(L + blocks0) + "\n"
    L.append(r"\vspace{2.2mm}\par\noindent{\color{rulegray}\rule{\linewidth}{0.45pt}}\par\vspace{1.8mm}")
    L.append(r"\noindent\begin{minipage}[t]{0.58\linewidth}{\WPMeta")
    L.append(r"\begin{tabularx}{\linewidth}{@{}l@{\hspace{0.4em}}X@{}}")
    L.append(r"被审计单位： & %s \\" % _esc_sign(client))
    L.append(r"项\qquad 目： & %s \\" % _esc_sign(project))
    L.append(r"项目基准日： & %s \\" % _esc_sign(base))
    L.append(r"\end{tabularx}}\end{minipage}\hfill")
    L.append(r"\begin{minipage}[t]{0.36\linewidth}{\WPMeta")
    L.append(r"\begin{tabularx}{\linewidth}{@{}l@{\hspace{0.4em}}X@{}}")
    L.append(r"底稿索引： & \textbf{%s} \\" % _esc_sign(idx))
    L.append(r"编\qquad 制： & %s \\" % sigv(prep))
    L.append(r"编制日期： & %s \\" % _esc_sign(pdate))
    L.append(r"复\qquad 核： & %s \\" % sigv(review))
    L.append(r"复核日期： & %s \\" % _esc_sign(rdate))
    L.append(r"\end{tabularx}}\end{minipage}")
    L.append(r"\par\vspace{1.8mm}\noindent{\color{rulegray}\rule{\linewidth}{0.45pt}}\par\vspace{2.8mm}")
    L.append(r"\end{firstheader}")
    L.append(r"\def\runindex{%s}\def\runtitle{%s}\def\runclient{%s}" % (
        _esc_sign(idx), _esc_sign(title), _esc_sign(client)))
    blocks = []
    for _t in ((model.get("header_meta") or {}).get("extra") or []):
        blocks.append(render_para(_t))
    has_proc = bool(model.get("procedure"))
    if has_proc:
        blocks.append(r"\reportsection{程序说明}")
        blocks.append(render_blocks(grid, model["procedure"], model, avail))
    ws = model.get("workspace", [])
    if ws:
        if has_proc or fam in ("audit_workpaper", "audit_lead", "risk_program", "tax_audit") or model.get("has_adjustment"):
            blocks.append(r"\reportsection{程序工作区}")
        blocks.append(render_blocks(grid, ws, model, avail))
    if model.get("has_notes"):
        ntitle = model.get("note_title") or "审计说明及结论"
        blocks.append(r"\reportsection{%s}" % _esc_sign(ntitle))
        nb = model.get("notes", [])
        if nb:
            blocks.append(render_blocks(grid, nb, model, avail))
        elif model.get("notes_was_empty", True):
            blocks.append(r"\par\noindent{\WPSmall\color{muted}源表未填列审计说明内容。}\par")
    return "\n".join(L + blocks) + "\n"


def sheet_orientation(model, grid):
    fam = model["family"]
    if fam == "statement":
        return "landscape" if model["sheet"] in ("ZK3.4", "ZK3.5") else "portrait"
    blocks = list(model.get("workspace") or []) + list(model.get("notes") or []) + list(model.get("procedure") or [])
    for blk in blocks:
        if blk.get("type") != "table":
            continue
        if len(blk["cols"]) >= 10:
            return "landscape"
        plan = plan_table(grid, blk, PORTRAIT_MM)
        if not plan["fits"]:
            return "landscape"
        if plan["natural"] > PORTRAIT_MM * 1.55:
            return "landscape"
    return "portrait"


_EXCLUDED = {}


def _load_excluded():
    global _EXCLUDED
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "build_v3", "excluded.json")
    if os.path.exists(p):
        try:
            d = json.load(open(p, encoding="utf-8"))
            _EXCLUDED = {}
            for k, v in (d.get("sheets") or {}).items():
                _EXCLUDED[k] = v if isinstance(v, str) else (v.get("reason") or "")
        except Exception:
            _EXCLUDED = {}


_load_excluded()


def build_model(ws, name, inv):
    grid = Grid(ws, name, inv)
    if name in ("ZK3.1", "ZK3.2", "ZK3.3", "ZK3.4", "ZK3.5"):
        model = build_statement_model(grid, name, inv)
    elif name == "ZK4":
        model = build_zk4_model(grid, name, inv)
    else:
        model = build_generic_model(grid, name, inv)
        model = build_standard_body(grid, name, model)
    model["family"] = classify_family(name, model, grid)
    # ---- hide sub-sections whose tables carry only zero/blank values (owner 2026-12-18 #3)
    model["hidden_zero_rows"] = []
    model["hidden_zero_sections"] = []
    model["notes_was_empty"] = not bool(model.get("notes"))
    ZERO_HIDE_FAMILIES = ("audit_workpaper", "audit_lead", "tax_audit", "risk_program", "report_doc", "other")
    if model["family"] in ZERO_HIDE_FAMILIES:
        hrows = set()
        hsecs = []
        for sec in ("workspace", "notes"):
            blks = model.get(sec) or []
            if not blks:
                continue
            kept, hr, hs = hide_zero_sections(blks, grid)
            model[sec] = kept
            hrows.update(hr)
            for h in hs:
                h["section"] = sec
                hsecs.append(h)
        model["hidden_zero_rows"] = sorted(hrows)
        model["hidden_zero_sections"] = hsecs
        model["has_notes"] = bool(model.get("notes")) or model["notes_was_empty"]
        if model.get("has_notes") and not model.get("notes") and not model["notes_was_empty"]:
            model["has_notes"] = False
        if not model.get("workspace") and not model.get("notes") and not model.get("procedure"):
            model["skip"] = True
            model["skip_reason"] = model.get("skip_reason") or "内容全部为零值/模板（零值段隐藏后无剩余内容）"
    omitted_cols = []
    for sec in ("procedure", "workspace", "notes"):
        for b in model.get(sec, []) or []:
            if b.get("type") == "table" and b.get("omitted_cols"):
                for oc in b["omitted_cols"]:
                    omitted_cols.append({"section": sec, "col": oc["col"], "header": oc["header"]})
    model["omitted_empty_cols"] = omitted_cols
    model["orientation"] = sheet_orientation(model, grid)
    model["grid"] = grid
    # curated exclusion of unfilled workpaper templates (never printed)
    ex = _EXCLUDED.get(name)
    if ex:
        model["skip"] = True
        model["skip_reason"] = ex
    return grid, model
