# -*- coding: utf-8 -*-
"""内嵌**底稿模板原型库**的只读检索与版式解析。

背景
----
底稿库（``WorkPaperDataName`` / ``.exl``）只登记**账套里实际存过值**的区域；
账套未开展或未存值的底稿只剩一句「未命中」。为让这类底稿仍能看到**模板原型**，
本模块读取随软件分发的模板语料（``workbench/rules/wp_corpus``）：

* ``ecpa`` —— eCPA 模板全集（按准则 / 阶段 / 类别分层，含 ``.exl/.xls/.xlsx/.exlx``）；
* ``dxn``  —— 鼎信诺 ``xls_demo`` 原型（多工作表工作簿，按工作表名切分）；
* ``donglin`` —— 东林《企业底稿模板（20251009）》（本所定制底稿，按阶段目录归档）。

只读边界
--------
* 语料目录由 :mod:`scripts.build_wp_corpus` 一次性导入，运行期**只读**；
* 不写账套、不写覆盖层、不补 0；版式中的数值样例**不进入模板文本**，
  公式单元格保留公式串但不展示缓存值（避免把旧账套数字当成模板内容）。

版式口径
--------
``layout`` 与 ``wp_library`` 母版一致：``cells[{row,col,text}]`` 为 0 基坐标，
``merges`` 为 ``[r1, r2, c1, c2]``（右开区间），``col_widths`` / ``row_heights``
为 Excel 语义（字符宽 / 磅），``header_row`` 为 0 基表头行。
"""

from __future__ import annotations

import io
import json
import re
import xml.etree.ElementTree as ET
import zipfile
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional

__all__ = [
    "CORPUS_ROOT",
    "INDEX_PATH",
    "LIBRARY_LABELS",
    "load_index",
    "find_template",
    "alternatives",
    "related_by_containment",
    "layout_of",
    "regions_of",
    "programs_of",
    "normalize_name",
    "index_no_of",
]

#: 语料根目录（``03_workbench/workbench/rules/wp_corpus``）
CORPUS_ROOT = Path(__file__).resolve().parent.parent / "rules" / "wp_corpus"

#: 索引文件
INDEX_PATH = CORPUS_ROOT / "index.json"

#: 来源显示名
LIBRARY_LABELS = {"ecpa": "eCPA 模板库", "dxn": "鼎信诺模板库", "donglin": "东林模板库"}

#: 版式读取上限（防止个别模板把整张空表带进来）
MAX_ROWS = 300
MAX_COLS = 60

#: 参与版式解析的扩展名
LAYOUT_EXTS = frozenset({".xls", ".xlsx", ".exlx", ".xlsm"})

#: 鼎信诺工作簿里的目录占位工作表，不是底稿
_SKIP_SHEETS = frozenset({"dxnsjtempsheet"})

#: 鼎信诺工作簿首行的内部标记（``---表名---``），不进入模板文案
_SHEET_MARKER = "---表名---"

#: ``T03074_5010对法律法规的考虑.xlsx`` → ``5010对法律法规的考虑``
_TPL_ID_RE = re.compile(r"^T\d+_")
#: ``xxx.xls.0.xls`` → ``xxx``
_DUP_SUFFIX_RE = re.compile(r"(\.\d+)+(?=\.[A-Za-z0-9]+$)")
#: 名称归一化：去掉空白、标点与扩展名残留
_NORM_RE = re.compile(r"[\s\u3000（）()【】\[\]“”\"'·、,，。.\-—_/\\]+")
#: 索引号：名称开头的 3-4 位数字
_INDEX_RE = re.compile(r"^(\d{3,4})")


# --------------------------------------------------------------------------- #
# 名称与索引
# --------------------------------------------------------------------------- #
def normalize_name(value: Any) -> str:
    """模板名归一化：去模板编号前缀、去标点空白，保留数字与汉字。"""
    text = str(value or "").strip()
    if not text:
        return ""
    text = _TPL_ID_RE.sub("", text)
    text = Path(text).name
    text = re.sub(r"\.(xls|xlsx|exlx|xlsm|exl|ss6)$", "", text, flags=re.I)
    text = _DUP_SUFFIX_RE.sub("", text)
    return _NORM_RE.sub("", text)


#: 名称尾部的版本/格式描述（不改变模板语义）
_DESCRIPTOR_PATTERNS = (
    r"[-—－]?(?:19|20)\d{2}\s*中注协格式$",
    r"[-—－]?(?:19|20)\d{2}$",
    r"[-—－]?(?:中注协格式|格式\d*|新格式|旧格式|新版|旧版|新|旧)$",
    r"[（(](?:企业准则|小企业准则|企业会计准则|事业单位准则|新|旧|"
    r"19\d{2}|20\d{2}|中注协格式)[）)]$",
)
#: 允许作为“模板名前后缀差异”的字符（仅编号/格式，不含语义词）
_SAFE_EXT = re.compile(r"^[\d.．\-—_A-Za-z]{1,8}$")

#: 受控同义名（只登记语义等价、可人工复核的底稿名 → 模板名）
#:
#: * 沟通函：底稿用“事务所/CPA”，模板用“注册会计师”；
#: * 报表类：底稿的“未审/试算平衡/审定”与模板的报表版式一一对应；
#: * 声明书附件：模板库只有声明书主表。
NAME_ALIASES: dict[str, str] = {
    "2与前任事务所的沟通函": "与前任注册会计师的沟通函",
    "3前任事务所回复函": "前任注册会计师对后任注册会计师关于沟通函的复函",
    "前后任CPA沟通函": "前后任注册会计师的沟通",
    "管理层声明书附件": "管理层声明书",
    "分析程序表（用做完成阶段复核性程序）": "分析程序表",
    "未审资产负债表": "资产负债表",
    "未审利润表及利润分配表": "利润表",
    "未审现金流量表": "现金流量表",
    "利润表及利润分配表": "利润表",
    "试算平衡资产": "资产负债试算平衡表",
    "试算平衡资产(期初)": "资产负债试算平衡表",
    "试算平衡权益": "资产负债试算平衡表",
    "试算平衡权益(期初)": "资产负债试算平衡表",
    "试算平衡利润": "利润试算平衡表",
    "试算平衡利润(期初)": "利润试算平衡表",
    "试算平衡现金流量表": "现金流量试算平衡表",
    "审定资产负债表项目": "审定-资产负债表",
    "审定利润表项目": "利润表",
    # 契约回归任务 2026-11-19：名称变体补录（模板抬头逐一经 layout 核验，证据见
    # 06_test/11_底稿模板复核_2026-11-19/alias_evidence.md；未调整不符事项汇总表
    # 与纳税调整事项汇总表语义不符，不收别名、入缺口清单）
    "调整分录汇总表（期初）": "调整分录汇总(期初)",   # dxn 版式抬头「调整分录汇总(期初)」
    "调整分录汇总表": "调整分录汇总表(期末)",         # dxn 抬头「(期末)」；期初另有专名模板
    "重分类分录汇总表": "重分类分录汇总表(期末)",     # dxn 抬头「(期末)」
    "审定表借方": "通用审定表-借方",                 # eCPA「审定表」抬头；账套名为去前缀变体
    "审定表贷方": "通用审定表-贷方",
    "(往来函证及结果汇总表-借方)": "往来函证及结果汇总表",
    "(往来函证及结果汇总表-贷方)": "往来函证及结果汇总表",
    # 工作实质等价：底稿与模板名称不同，但记录的是同一项工作（可人工复核）
    "业务流程层面控制测试结果编制说明": "3270业务流程层面控制测试结果-……",
    "1与被审计单位沟通函": "5021沟通函（企业）",
    "审计差异汇总表": "审计差异调整表－调整分录汇总表",
    "审定主要财务指标": "分析程序表2(主要财务指标)",
    "坏账准备明细": "坏账准备检查情况表",
    "比率趋势分析": "2120分析程序表",
    "审定会计报表": "审定报表",
    "Excel版报表附注": "小企业（适用企业准则）excel报表附注",
    "6200试算平衡表": "6210资产负债表试算平衡表",
}

#: 工作类型（同一循环的“了解 / 评价 / 测试”是不同底稿，不能互串）
_KIND_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("了解", ("了解和评价", "了解")),
    ("评价", ("评价", "设计和执行情况")),
    ("测试", ("控制测试", "测试")),
    ("附注", ("附注",)),
    ("报告", ("审计报告",)),
    ("试算平衡", ("试算平衡",)),
    ("差异", ("差异", "错报")),
    ("分析", ("分析程序", "分析性程序", "比率", "趋势")),
    ("审定", ("审定",)),
)

#: 业务循环别名（同一循环在不同事务所的写法）
_OBJECT_ALIASES: dict[str, tuple[str, ...]] = {
    "销售与收款": ("销售与收款", "销售收款", "收入循环"),
    "采购与付款": ("采购与付款", "采购付款", "采购循环", "付款循环"),
    "生产与仓储": ("生产与仓储", "仓储与生产", "生产循环", "存货循环"),
    "工薪与人事": ("工薪与人事", "工薪", "职工薪酬", "人事", "薪酬循环"),
    "货币资金": ("货币资金", "资金循环"),
    "费用": ("费用循环", "费用管理"),
    "财务报告编制": ("财务报告编制", "财务报表编制", "财务报告流程", "财务报告过程"),
}


def _kind_of(norm: str) -> str:
    for label, words in _KIND_PATTERNS:
        if any(word in norm for word in words):
            return label
    return ""


@lru_cache(maxsize=20000)
def _substance(name: Any, stem: Any = "") -> tuple[str, str]:
    """底稿/模板的「工作实质」：工作类型 + 业务循环。

    例：``了解销售与收款循环`` 与 ``销售与收款循环(了解)`` 同为
    ``(了解, 销售与收款)``；``评价设计和执行情况-3`` 与
    ``评价业务流程层面内部控制设计和执行情况.3`` 同为 ``(评价, "")``，
    后者由 2220 编号族补齐循环。

    工作类型只从 ``name`` 判定；业务循环可参考 ``stem``（鼎信诺把循环名
    放在文件名、工作表名只写「了解和评价业务流程层面内部控制」）。
    """
    norm_name = normalize_name(name)
    norm_all = normalize_name(f"{name or ''} {stem or ''}")
    if not norm_all:
        return "", ""
    kind = _kind_of(norm_name) or _kind_of(normalize_name(stem))
    obj = ""
    for key, words in _OBJECT_ALIASES.items():
        if any(word in norm_all for word in words):
            obj = key
            break
    return kind, obj


def _match_variants(name: Any) -> set[str]:
    """名称匹配变体：去括号、去年份/格式描述、去前导序号。"""
    raw = str(name or "").strip()
    if not raw:
        return set()
    variants = {normalize_name(raw)}
    stripped = re.sub(r"^[（(](.*)[）)]$", r"\1", raw)
    variants.add(normalize_name(stripped))
    for pattern in _DESCRIPTOR_PATTERNS:
        variants.add(normalize_name(re.sub(pattern, "", stripped)))
    variants.add(normalize_name(re.sub(r"^\d+", "", stripped)))
    return {value for value in variants if value}


def index_no_of(value: Any) -> str:
    """从模板名 / 索引号中取前 3-4 位数字（取不到返回空串）。"""
    text = str(value or "").strip()
    matched = _INDEX_RE.match(text)
    return matched.group(1) if matched else ""


def _text(value: Any) -> str:
    if value is None:
        return ""
    try:
        if value != value:  # NaN
            return ""
    except (TypeError, ValueError):
        pass
    return str(value).strip()


# --------------------------------------------------------------------------- #
# 索引
# --------------------------------------------------------------------------- #
@lru_cache(maxsize=1)
def load_index() -> dict[str, Any]:
    """读取语料索引；缺失/损坏时返回空索引（不抛异常，界面退化为旧行为）。"""
    empty = {"schema": "wp-corpus/1", "entry_count": 0, "entries": []}
    try:
        payload = json.loads(INDEX_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return empty
    if not isinstance(payload, dict):
        return empty
    entries = [item for item in payload.get("entries") or [] if isinstance(item, dict)]
    return {
        "schema": _text(payload.get("schema")) or "wp-corpus/1",
        "built_at": _text(payload.get("built_at")),
        "sources": payload.get("sources") if isinstance(payload.get("sources"), list) else [],
        "entry_count": len(entries),
        "entries": entries,
    }


class _Lookup:
    """按归一化名 / 索引号建立的多键索引（构建一次，后续 O(1) 取候选）。"""

    __slots__ = ("by_stem", "by_name", "by_index", "by_substance", "by_2220", "entries")

    def __init__(self, entries: Iterable[Mapping[str, Any]]) -> None:
        self.by_stem: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
        self.by_name: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
        self.by_index: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
        self.by_substance: dict[tuple[str, str], list[Mapping[str, Any]]] = defaultdict(list)
        self.by_2220: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
        self.entries: list[Mapping[str, Any]] = []
        for entry in entries:
            stem = _text(entry.get("norm_stem")) or normalize_name(entry.get("stem"))
            name = _text(entry.get("norm_name")) or normalize_name(entry.get("name"))
            if not stem and not name:
                continue
            self.entries.append(entry)
            if stem:
                self.by_stem[stem].append(entry)
            if name:
                self.by_name[name].append(entry)
            kind, obj = _substance(entry.get("name"), entry.get("stem"))
            if kind and obj:
                self.by_substance[(kind, obj)].append(entry)
            matched = re.search(
                r"评价业务流程层面内部控制设计和执行情况\.(\d)$", _text(entry.get("name")))
            if matched:
                self.by_2220[matched.group(1)].append(entry)
            index_no = _text(entry.get("index_no"))
            if index_no:
                self.by_index[index_no].append(entry)


@lru_cache(maxsize=1)
def _lookup() -> _Lookup:
    return _Lookup(load_index().get("entries") or [])


def _is_layout_entry(entry: Mapping[str, Any]) -> bool:
    return bool(entry.get("has_layout"))


#: 未指定账套准则时的标准优先级（软件已验证准则族在前）
_STANDARD_PRIORITY = {
    "企业会计准则": 4,
    "小企业会计准则": 3,
    "民间非营利组织会计制度": 2,
    "通用_未标注": 1,
}


#: 多工作表工作簿里的封面/目录页（不应作为底稿原型首屏）
_GENERIC_SHEETS = frozenset({
    "startup", "start up", "cover", "封面", "目录", "底稿目录", "说明",
    "sheet1", "sheet2", "sheet3", "index",
})

#: 报表类工作表优先级（一个工作簿含多张报表时，优先主表）
_SHEET_PRIORITY = {
    "资产负债表": 5,
    "利润表": 4,
    "现金流量表": 3,
    "所有者权益变动表": 2,
}


def _sheet_score(entry: Mapping[str, Any], target: str = "") -> int:
    """封面/目录降权；报表主表升权；工作表名命中底稿名时最高。"""
    sheet = _text(entry.get("sheet"))
    if not sheet:
        return 0
    norm_sheet = normalize_name(sheet)
    if target and norm_sheet and (norm_sheet in target or target in norm_sheet):
        return 20
    if sheet.lower() in _GENERIC_SHEETS or sheet in _GENERIC_SHEETS:
        return -10
    if "使用限制" in sheet or "说明" in sheet:
        return 0
    # 了解阶段的“业务流程/控制流程”比“汇总表”更接近明细底稿
    if "了解业务流程" in sheet or "控制流程" in sheet or "流程图" in sheet:
        return 4
    if "汇总表" in sheet or "调查表" in sheet:
        return 2
    if any(token in sheet for token in ("沟通函", "复函", "声明书", "程序表", "审计报告", "附注")):
        return 3
    return _SHEET_PRIORITY.get(sheet, 1)


def _rank(entry: Mapping[str, Any], standard: str = "", target: str = "") -> tuple:
    """候选排序：准则命中 > 版式可用 > eCPA 优先 > 工作表 > 标准优先级 > 名称更短。"""
    stem = _text(entry.get("norm_stem"))
    return (
        1 if standard and _text(entry.get("standard")) == standard else 0,
        1 if _is_layout_entry(entry) else 0,
        1 if _text(entry.get("library")) == "ecpa" else 0,
        _sheet_score(entry, target),
        _STANDARD_PRIORITY.get(_text(entry.get("standard")), 0),
        -len(stem),
    )


def find_template(name: str, index_no: str = "", stem: str = "",
                  standard: str = "") -> Optional[dict[str, Any]]:
    """为底稿名 / ``.exl`` 文件名 stem 找**唯一**模板条目。

    匹配严格按序，不做关键词模糊绑定：

    1. ``stem``（``.exl`` 已命中文件名）归一化后**完全相等**；
    2. 底稿名归一化后与模板名 / 模板 stem **完全相等**；
    3. 索引号相等且名称互为后缀（``思考`` / ``考虑`` 这类同音异形**不会**命中，
       只有名称本身互为后缀才通过）；
    4. 索引号相等且该索引号下**仅有一个**模板名（重复副本 / 不同准则）；
    5. 名称互为**至少 6 字**的前后缀、长度差 ≤ 8 且候选唯一。

    都未命中返回 ``None``；命中时返回索引条目（含 ``library/rel/sheet/name``）。
    """
    look = _lookup()
    norm_name = normalize_name(name)
    norm_stem = normalize_name(stem)
    name_variants = _match_variants(name)
    alias = NAME_ALIASES.get(str(name or "").strip())
    if alias:
        name_variants.add(normalize_name(alias))
    stem_variants = _match_variants(stem) if stem else set()
    idx = _text(index_no) or index_no_of(norm_stem) or index_no_of(norm_name)
    target = norm_name or norm_stem

    def _best(candidates: Iterable[Mapping[str, Any]]) -> Optional[dict[str, Any]]:
        items = [item for item in candidates if isinstance(item, dict)]
        if not items:
            return None
        return max(items, key=lambda item: _rank(item, standard, target))

    # 1. `.exl` 文件名 stem 精确（含去年份/格式后的变体）
    for variant in sorted(stem_variants, key=len, reverse=True):
        hit = _best(look.by_stem.get(variant, []))
        if hit:
            return hit
    # 2. 底稿名与**文件 stem** 同名（工作表名不同）
    for variant in sorted(name_variants, key=len, reverse=True):
        if len(variant) >= 4:
            hit = _best(look.by_stem.get(variant, []))
            if hit:
                return hit
    # 3. 底稿名与模板名/工作表名精确
    for variant in sorted(name_variants, key=len, reverse=True):
        hit = _best(look.by_name.get(variant, []))
        if hit:
            return hit

    pool: list[Mapping[str, Any]] = []
    if idx:
        pool = list(look.by_index.get(idx, []))
        related = []
        for entry in pool:
            en = _text(entry.get("norm_stem"))
            if any(en.endswith(v) or v.endswith(en) for v in name_variants if v):
                related.append(entry)
        hit = _best(related)
        if hit:
            return hit
        # 同一索引号下所有模板名一致时才可按索引号兜底（重复副本/不同标准）
        names = {_text(entry.get("norm_stem")) for entry in pool}
        if len(names) == 1:
            hit = _best(pool)
            if hit:
                return hit

    # 4. 名称前后缀差异仅允许编号/格式（5010、6230、.1…），避免"审计报告→审阅记录"
    related = []
    for entry in look.entries:
        stem = _text(entry.get("norm_stem"))
        if len(stem) < 6:
            continue
        for variant in name_variants:
            if len(variant) < 6:
                continue
            if stem == variant:
                related.append(entry)
                break
            if stem.endswith(variant):
                ext = stem[:-len(variant)]
            elif stem.startswith(variant):
                ext = stem[len(variant):]
            elif variant.endswith(stem):
                ext = variant[:-len(stem)]
            elif variant.startswith(stem):
                ext = variant[len(stem):]
            else:
                continue
            if _SAFE_EXT.match(ext):
                related.append(entry)
                break
    stems = {_text(entry.get("norm_stem")) for entry in related}
    if len(stems) == 1:
        hit = _best(related)
        if hit:
            return hit

    # 5. 编号族：底稿 2220-N / 2220-N- ↔ eCPA「…设计和执行情况.N」
    #    同一底稿的两种格式（普通版 / 2013 中注协格式），索引号一一对应。
    matched = re.match(r"^2220-(\d)(?:-|$)", _text(index_no))
    if matched:
        hit = _best(look.by_2220.get(matched.group(1), []))
        if hit:
            return hit

    # 6. 工作实质等价：同一循环的「了解 / 评价」底稿，名称允许词序倒置或
    #    插入限定语（了解销售与收款循环 ↔ 销售与收款循环(了解)）。
    #    工作类型必须相同，避免“了解”串到“控制测试”。
    kind, obj = _substance(name, stem)
    if kind and obj:
        hit = _best(look.by_substance.get((kind, obj), []))
        if hit:
            return hit
    return None


def related_by_containment(text: str, min_len: int = 6) -> list[dict[str, Any]]:
    """名称互为包含关系且长度差 ≤ 8 的模板（用于换库补位）。

    例：底稿名 ``2211了解整体层面内部控制结论汇总表`` 的 eCPA 只有不可读 ``.exl``，
    鼎信诺有 ``了解整体层面内部控制结论汇总表``（名称被底稿名包含），可据此补位。
    只返回**唯一 stem** 的候选，避免把近义模板混进来。
    """
    targets = _match_variants(text)
    if not targets or max(len(value) for value in targets) < min_len:
        return []
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for entry in _lookup().entries:
        stem = _text(entry.get("norm_stem"))
        name = _text(entry.get("norm_name"))
        for value in {stem, name} - {""}:
            if len(value) < min_len:
                continue
            if not any(abs(len(value) - len(target)) <= 8
                       and (value in target or target in value)
                       for target in targets):
                continue
            grouped[stem or name].append(entry)
            break
    if len(grouped) != 1:
        return []
    return sorted(next(iter(grouped.values())), key=_rank, reverse=True)


def alternatives(entry: Mapping[str, Any]) -> list[dict[str, Any]]:
    """同名/同 stem 的其它来源（用于某个模板文件损坏时换一份可读副本）。"""
    look = _lookup()
    keys = {_text(entry.get("norm_stem")), _text(entry.get("norm_name"))} - {""}
    seen: set[tuple[str, str]] = set()
    out: list[dict[str, Any]] = []
    for key in keys:
        for item in (*look.by_stem.get(key, []), *look.by_name.get(key, [])):
            if not isinstance(item, dict):
                continue
            ident = (_text(item.get("rel")), _text(item.get("sheet")))
            if ident in seen:
                continue
            seen.add(ident)
            out.append(item)
    out.sort(key=lambda item: _rank(item), reverse=True)
    return out


# --------------------------------------------------------------------------- #
# 路径与区域
# --------------------------------------------------------------------------- #
def entry_path(entry: Mapping[str, Any]) -> Optional[Path]:
    rel = _text(entry.get("rel"))
    if not rel:
        return None
    path = (CORPUS_ROOT / rel).resolve()
    try:
        path.relative_to(CORPUS_ROOT.resolve())
    except ValueError:
        return None
    return path if path.is_file() else None


def _parse_exl_regions(raw: bytes, source: str) -> list[dict[str, Any]]:
    from workbench.engine.wp_template import parse_exl_bytes  # 惰性：避免循环导入

    try:
        scan = parse_exl_bytes(raw, source=source)
    except Exception:  # noqa: BLE001 - 语料损坏时退化为无区域
        return []
    return [
        {"name": _text(item.get("name")), "row": int(item.get("row")),
         "col": int(item.get("col"))}
        for item in scan.regions or []
        if _text(item.get("name"))
    ]


def _xls_regions(book: Any) -> list[dict[str, Any]]:
    """从 ``xlrd`` 名称表提取单格命名区域（``FHR`` → ``1-000-2!$H$5``）。"""
    out: list[dict[str, Any]] = []
    for obj in getattr(book, "name_obj_list", []) or []:
        name = _text(getattr(obj, "name", ""))
        if not name or name.startswith(("Print_", "DG_")):
            continue
        result = getattr(obj, "result", None)
        text = _text(getattr(result, "text", ""))
        matched = re.search(r"!\$?([A-Z]{1,3})\$?(\d+)$", text)
        if not matched:
            continue
        col_letters, row_text = matched.group(1), matched.group(2)
        col = 0
        for char in col_letters:
            col = col * 26 + (ord(char) - 64)
        out.append({"name": name, "row": int(row_text) - 1, "col": col - 1})
    return out


def regions_of(entry: Mapping[str, Any]) -> list[dict[str, Any]]:
    """读取模板条目的命名区域（``.exl`` / ``.xls``）；``.xlsx`` 只读单元格版式。"""
    cached = entry.get("regions")
    if isinstance(cached, list) and cached:
        return [
            {"name": _text(item.get("name")), "row": int(item.get("row")),
             "col": int(item.get("col"))}
            for item in cached if isinstance(item, Mapping)
        ]
    path = entry_path(entry)
    if path is None:
        return []
    ext = path.suffix.lower()
    try:
        if ext == ".exl":
            return _parse_exl_regions(path.read_bytes(), str(path))
        if ext == ".xls" and _text(entry.get("sheet")):
            import xlrd

            book = xlrd.open_workbook(str(path), formatting_info=False)
            return _xls_regions(book)
    except Exception:  # noqa: BLE001 - 损坏模板不阻断底稿视图
        return []
    return []


# --------------------------------------------------------------------------- #
# 版式
# --------------------------------------------------------------------------- #
def _clean_text(value: Any) -> str:
    return re.sub(r"[\s\u3000]+", " ", str(value or "")).strip()


def _header_labels(sheet_cells: Mapping[tuple[int, int], str], merges: list[list[int]],
                   header_row: int, ncols: int) -> list[str]:
    """按列生成表头标签（父表头 + 子表头；合并区取左上角）。"""
    def merged_value(row: int, col: int) -> str:
        for r1, r2, c1, c2 in merges:
            if r1 <= row < r2 and c1 <= col < c2:
                return sheet_cells.get((r1, c1), "")
        return sheet_cells.get((row, col), "")

    labels: list[str] = []
    parent_carry = ""
    for col in range(ncols):
        parent = _clean_text(merged_value(header_row, col))
        child = _clean_text(merged_value(header_row + 1, col))
        if parent:
            parent_carry = parent
        if child and child != parent:
            labels.append(f"{parent or parent_carry}-{child}" if (parent or parent_carry) else child)
        else:
            labels.append(parent)
    return labels


def _pick_header_row(rows_with_text: Mapping[int, int], nrows: int) -> int:
    header_row = 0
    best = -1
    for row in range(min(12, nrows)):
        count = rows_with_text.get(row, 0)
        if count > best:
            best, header_row = count, row
    return header_row


_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_RNS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def _col_index(letters: str) -> int:
    """``A`` → 0，``AB`` → 27。"""
    value = 0
    for char in letters:
        if not char.isalpha():
            continue
        value = value * 26 + (ord(char.upper()) - 64)
    return value - 1


def _cell_coord(ref: str) -> tuple[int, int]:
    matched = re.fullmatch(r"\$?([A-Za-z]{1,3})\$?(\d+)", str(ref or "").strip())
    if not matched:
        return -1, -1
    return int(matched.group(2)) - 1, _col_index(matched.group(1))


def _range_coord(ref: str) -> Optional[list[int]]:
    """``A1:B2`` → ``[r1, r2, c1, c2]``（0 基、右开区间）。"""
    parts = str(ref or "").split(":")
    if len(parts) != 2:
        return None
    r1, c1 = _cell_coord(parts[0])
    r2, c2 = _cell_coord(parts[1])
    if min(r1, r2, c1, c2) < 0:
        return None
    return [min(r1, r2), max(r1, r2) + 1, min(c1, c2), max(c1, c2) + 1]


def _shared_strings(archive: zipfile.ZipFile) -> list[str]:
    try:
        root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
    except (KeyError, ET.ParseError):
        return []
    out: list[str] = []
    for item in root.findall(f"{{{_NS}}}si"):
        out.append("".join(node.text or "" for node in item.iter(f"{{{_NS}}}t")))
    return out


def _workbook_sheets(archive: zipfile.ZipFile) -> list[tuple[str, str]]:
    """返回 ``[(工作表名, sheet 包内路径)]``。"""
    try:
        workbook = ET.fromstring(archive.read("xl/workbook.xml"))
        rel_root = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
    except (KeyError, ET.ParseError):
        return []
    rels = {node.get("Id"): node.get("Target") for node in rel_root}
    out: list[tuple[str, str]] = []
    for node in workbook.iter(f"{{{_NS}}}sheet"):
        rid = node.get(f"{{{_RNS}}}id")
        target = _text(rels.get(rid))
        if not target:
            continue
        path = target.lstrip("/") if target.startswith("/") else f"xl/{target}"
        out.append((_text(node.get("name")), path.replace("\\", "/")))
    return out


def _layout_from_xlsx(raw: bytes, sheet: str) -> Optional[dict[str, Any]]:
    """读取 OOXML（``.xlsx/.xlsm/.exlx``）版式。

    不用 openpyxl：eCPA 导出的工作簿常带**缺 ``ref`` 的共享公式**，openpyxl 会抛
    ``TypeError``；这里直接解 zip + XML，只取文本、合并区与列宽，口径更可控。
    """
    try:
        archive = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile:
        return None
    with archive:
        sheets = _workbook_sheets(archive)
        if not sheets:
            return None
        target = next(((name, path) for name, path in sheets if name == sheet), sheets[0])
        sheet_name, sheet_path = target
        try:
            root = ET.fromstring(archive.read(sheet_path))
        except (KeyError, ET.ParseError):
            return None
        shared = _shared_strings(archive)

        cells: list[dict[str, Any]] = []
        by_row: dict[int, int] = defaultdict(int)
        values: dict[tuple[int, int], str] = {}
        formulas = 0
        max_row = max_col = 0
        row_cursor = -1
        for row_node in root.iter(f"{{{_NS}}}row"):
            row_attr = _text(row_node.get("r"))
            if row_attr.isdigit():
                row_index = int(row_attr) - 1
            else:
                # SpreadsheetML 允许省略 r：省略时按上一行 +1
                row_index = row_cursor + 1
            row_cursor = row_index
            col_cursor = -1
            for cell_node in row_node.findall(f"{{{_NS}}}c"):
                ref = _text(cell_node.get("r"))
                if ref:
                    cell_row, col_index = _cell_coord(ref)
                    if cell_row >= 0:
                        row_index_cell = cell_row
                    else:
                        row_index_cell = row_index
                else:
                    # 省略 r：按上一格右侧一格
                    row_index_cell = row_index
                    col_index = col_cursor + 1
                col_cursor = col_index
                if row_index_cell < 0 or col_index < 0:
                    continue
                row_index = row_index_cell
                max_row = max(max_row, row_index + 1)
                max_col = max(max_col, col_index + 1)
                if cell_node.find(f"{{{_NS}}}f") is not None:
                    formulas += 1
                    continue  # 公式单元格不展示缓存值（避免旧账套数字冒充模板）
                kind = _text(cell_node.get("t"))
                if kind in ("e", "b"):
                    continue
                if kind == "s":
                    node = cell_node.find(f"{{{_NS}}}v")
                    try:
                        text = shared[int(_text(node.text) if node is not None else "")]
                    except (IndexError, TypeError, ValueError):
                        continue
                elif kind == "inlineStr":
                    text = "".join(node.text or ""
                                   for node in cell_node.iter(f"{{{_NS}}}t"))
                elif kind == "str":
                    node = cell_node.find(f"{{{_NS}}}v")
                    text = _text(node.text) if node is not None else ""
                else:
                    continue  # 数值样例不进模板
                text = _clean_text(text)
                if not text or text.startswith(_SHEET_MARKER):
                    continue
                values[(row_index, col_index)] = text
                by_row[row_index] += 1
                cells.append({"row": row_index, "col": col_index, "text": text})

        merges: list[list[int]] = []
        for node in root.iter(f"{{{_NS}}}mergeCell"):
            coord = _range_coord(node.get("ref"))
            if coord:
                merges.append(coord)
                max_row = max(max_row, coord[1])
                max_col = max(max_col, coord[3])

        col_widths: dict[int, float] = {}
        for node in root.iter(f"{{{_NS}}}col"):
            try:
                first = int(node.get("min")) - 1
                last = int(node.get("max"))
                width = float(node.get("width"))
            except (TypeError, ValueError):
                continue
            for col in range(max(0, first), min(last, MAX_COLS)):
                col_widths[col] = round(width, 2)

        row_heights: dict[int, float] = {}
        for node in root.iter(f"{{{_NS}}}row"):
            try:
                row = int(node.get("r")) - 1
                height = float(node.get("ht"))
            except (TypeError, ValueError):
                continue
            if 0 <= row < MAX_ROWS:
                row_heights[row] = round(height, 2)

        # 尺寸上限：以实际单元格/合并区为准，避免个别模板声明整列
        nrows = min(max(max_row, 1), MAX_ROWS)
        ncols = min(max(max_col, 1), MAX_COLS)
        cells = [cell for cell in cells
                 if cell["row"] < nrows and cell["col"] < ncols]
        merges = [item for item in merges
                  if item[0] < nrows and item[2] < ncols]
        header_row = _pick_header_row(by_row, nrows)
        return {
            "sheet": sheet_name,
            "nrows": nrows,
            "ncols": ncols,
            "cells": cells,
            "merges": merges,
            "col_widths": col_widths,
            "row_heights": row_heights,
            "header_row": header_row,
            "header_labels": _header_labels(values, merges, header_row, ncols),
            "formula_cells": formulas,
        }


def read_ooxml_layout(raw: bytes, sheet: str = "") -> Optional[dict[str, Any]]:
    """**公开入口**：读取 OOXML（``.xlsx/.xlsm/.exlx``）版式。

    供 :mod:`workbench.engine.ecpa_exl` 等外部模块复用，避免重复实现 SpreadsheetML 解析
    （缺 ``ref`` 的共享公式会让 openpyxl 抛错，必须走 zip+XML）。

    返回 ``{"sheet","nrows","ncols","cells","merges","col_widths","row_heights",
    "header_row","header_labels","formula_cells"}``；无法解析返回 ``None``。
    ``merges`` 为**右开区间** ``[r1, r2, c1, c2]``。
    """
    return _layout_from_xlsx(raw, sheet)


def _layout_from_xls(path: Path, sheet: str) -> Optional[dict[str, Any]]:
    import xlrd

    try:
        book = xlrd.open_workbook(str(path), formatting_info=True)
    except Exception:  # noqa: BLE001 - 少数 NAME 公式 xlrd 不支持
        book = xlrd.open_workbook(str(path), formatting_info=False)
    try:
        if sheet and sheet in book.sheet_names():
            ws = book.sheet_by_name(sheet)
        else:
            ws = book.sheet_by_index(0)
            sheet = ws.name
        nrows = min(int(ws.nrows), MAX_ROWS)
        ncols = min(int(ws.ncols), MAX_COLS)
        cells: list[dict[str, Any]] = []
        by_row: dict[int, int] = defaultdict(int)
        values: dict[tuple[int, int], str] = {}
        for row in range(nrows):
            for col in range(ncols):
                value = ws.cell_value(row, col)
                if value in ("", None):
                    continue
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    continue  # 数值样例不进模板
                text = _clean_text(value)
                if not text or text.startswith(_SHEET_MARKER):
                    continue
                values[(row, col)] = text
                by_row[row] += 1
                cells.append({"row": row, "col": col, "text": text})
        merges = [[int(r1), int(r2), int(c1), int(c2)]
                  for (r1, r2, c1, c2) in getattr(ws, "merged_cells", [])]
        col_widths = {
            int(col): round(float(info.width) / 256.0, 2)
            for col, info in getattr(ws, "colinfo_map", {}).items()
            if getattr(info, "width", 0)
        }
        row_heights = {
            int(row): round(float(info.height) / 20.0, 2)
            for row, info in getattr(ws, "rowinfo_map", {}).items()
            if getattr(info, "height", 0)
        }
        header_row = _pick_header_row(by_row, nrows)
        return {
            "sheet": sheet,
            "nrows": nrows,
            "ncols": ncols,
            "cells": cells,
            "merges": merges,
            "col_widths": col_widths,
            "row_heights": row_heights,
            "header_row": header_row,
            "header_labels": _header_labels(values, merges, header_row, ncols),
        }
    finally:
        try:
            book.release_resources()
        except Exception:  # noqa: BLE001
            pass


#: 最近一次「无法解析版式」的原因（``rel`` → reason）。供自检/排障查询，不参与业务判断。
#: 之所以单独留档而不是直接 ``return None``：静默降级会让「有版式但解析失败」与
#: 「本就没有版式」无法区分（AGENTS 硬约束 16）。
_UNPARSED_REASONS: dict[str, str] = {}


def _record_unparsed(rel: str, reason: str) -> None:
    """登记一条版式解析失败的原因（同一 ``rel`` 只留首次，避免被后续覆盖）。"""
    _UNPARSED_REASONS.setdefault(rel, reason)


def unparsed_reasons() -> dict[str, str]:
    """当前进程内登记过的版式解析失败原因（只读快照）。"""
    return dict(_UNPARSED_REASONS)


@lru_cache(maxsize=64)
def _layout_cached(rel: str, sheet: str) -> Optional[dict[str, Any]]:
    if sheet in _SKIP_SHEETS:
        return None
    path = (CORPUS_ROOT / rel).resolve()
    try:
        path.relative_to(CORPUS_ROOT.resolve())
    except ValueError:
        return None
    if not path.is_file():
        return None
    ext = path.suffix.lower()
    try:
        if ext == ".xls":
            return _layout_from_xls(path, sheet)
        if ext in (".xlsx", ".xlsm", ".exlx"):
            raw = path.read_bytes()
            # ``.exlx`` 有两种容器（实测 2026VIP 包 1,298 个中 1,285 OOXML + 13 CFB/BIFF8）：
            # OOXML 以 ``PK`` 开头，旧 ``.xls`` 仅改扩展名者以 ``D0 CF 11 E0`` 开头。
            # 按**魔数**分派，避免 CFB 被当作 OOXML 解析后静默降级为「无版式」。
            if raw[:4] == b"\xd0\xcf\x11\xe0":
                return _layout_from_xls(path, sheet)
            if raw[:2] != b"PK":
                _record_unparsed(rel, "魔数既非 OOXML(PK) 也非 CFB(D0CF11E0)")
                return None
            return _layout_from_xlsx(raw, sheet)
    except Exception as exc:  # noqa: BLE001 - 模板损坏不应中断整批
        _record_unparsed(rel, f"{type(exc).__name__}: {exc}")
        return None
    _record_unparsed(rel, f"未支持的扩展名：{ext}")
    return None


def layout_of(entry: Mapping[str, Any]) -> Optional[dict[str, Any]]:
    """读取条目对应工作表的版式；``.exl``（F1Book）无网格版式，返回 ``None``。"""
    rel = _text(entry.get("rel"))
    if not rel:
        return None
    return _layout_cached(rel, _text(entry.get("sheet")))


# --------------------------------------------------------------------------- #
# 审计程序
# --------------------------------------------------------------------------- #
_PROGRAM_HEADER = "审计程序"
_PROGRAM_STOP = ("三、", "四、", "五、", "六、", "审计说明", "审计结论", "结论：", "风险评估结论")


def programs_of(layout: Optional[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """从模板版式提取「可供选择的审计程序」行（只读文案，不生成示例程序）。

    识别规则：表头行某个单元格文本包含「审计程序」且该列下方存在连续文本；
    遇到新的章节标题（``三、`` 等）或「审计说明/审计结论」即停止。
    返回 ``build_workpaper_sheet`` 的程序行结构（``匹配方式="template"``）。
    """
    if not isinstance(layout, Mapping):
        return []
    cells = layout.get("cells") or []
    by_pos = {(int(cell["row"]), int(cell["col"])): _text(cell.get("text"))
              for cell in cells if isinstance(cell, Mapping)}
    if not by_pos:
        return []
    header_row = None
    program_cols: list[int] = []
    for (row, col), text in sorted(by_pos.items()):
        if row > 12:
            break
        if _PROGRAM_HEADER in text:
            header_row = row
            program_cols.append(col)
    if header_row is None or not program_cols:
        return []
    col = min(program_cols)
    # 索引号/执行人列：同一表头行内、位于程序列右侧的「索引号」「执行人」
    index_col = None
    for (row, c), text in by_pos.items():
        if row == header_row and c > col and "索引" in text:
            index_col = c
            break
    nrows = int(layout.get("nrows") or 0)
    out: list[dict[str, Any]] = []
    blank_streak = 0
    for row in range(header_row + 1, nrows):
        text = by_pos.get((row, col), "")
        if not text:
            blank_streak += 1
            if blank_streak >= 3 and out:
                break
            continue
        blank_streak = 0
        if text.startswith(_PROGRAM_STOP):
            break
        # 新表头（「可供选择的审计程序」）即结束本段；正文里出现「审计程序」不算
        if _PROGRAM_HEADER in text and len(text) <= 12:
            break
        if len(text) < 4:
            continue
        out.append({
            "序号": len(out) + 1,
            "索引号": by_pos.get((row, index_col), "") if index_col is not None else "",
            "审计程序": text,
            "已计划": False,
            "执行标记": "未执行",
            "执行人": "",
            "认定": "",
            "审计目标": "",
            "匹配方式": "template",
        })
        if len(out) >= 200:
            break
    return out
