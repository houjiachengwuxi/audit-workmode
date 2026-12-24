# -*- coding: utf-8 -*-
"""底稿目录分类：把 eCPA 底稿注册表映射为 9 个审计习惯分类。

一级分类固定（按 X → Y → Z → F → A → B → C → D 排列）：
X 计划阶段 / Y 风险评估阶段 / Z 报告阶段 / F 未审财务数据 / A 资产类 / B 负债类 /
C 权益类 / D 损益类 / 模板库（非审计阶段，排在最后）。

其中 ``F 未审财务数据`` 汇总调整前口径的账套取数（未审报表、科目余额、凭证序数等），
``模板库`` 是空白模板文件、不属于任何审计阶段，单列以免污染 X 计划阶段。

判定顺序（确定性，不含模型）：
1. 文件夹 ``ParentZC/FZ/QY/LR`` → A/B/C/D；
2. 文件夹 ``ParentXMCSH`` / ``未审会计报表`` 或名称以「未审」开头 → F 未审财务数据；
3. 文件夹 ``Template`` / ``FixTemplate`` → 模板库；
4. 索引号 4xxx 区段 → A/B/C/D；
5. 索引号 1xxx / 2xxx / 3xxx / 6xxx / 7xxx / EN / FL → X/Y/Z；
6. 索引号 5xxx 专题 → X/Y/Z（逐项映射）；
7. 文件夹/名称关键词 → X/Y/Z；
8. 兜底 X（并在 ``classification_basis`` 写明）。

分类结果用于界面目录与筛选，**不改变底稿注册表本身**。
"""

from __future__ import annotations

import re
from typing import Any, Optional

__all__ = [
    "CATEGORIES",
    "CATEGORY_ORDER",
    "CATEGORY_LABELS",
    "classify_workpaper",
    "category_order",
]

#: 一级分类顺序与标签（X → Y → Z → F 未审数据 → A/B/C/D 科目 → 模板库）
CATEGORIES: tuple[tuple[str, str], ...] = (
    ("X", "X计划阶段工作底稿"),
    ("Y", "Y风险评估阶段工作底稿"),
    ("Z", "Z报告阶段工作底稿"),
    ("F", "F未审财务数据"),
    ("A", "A资产类"),
    ("B", "B负债类"),
    ("C", "C权益类"),
    ("D", "D损益类"),
    ("TPL", "模板库（非审计阶段）"),
)
CATEGORY_ORDER = {key: index + 1 for index, (key, _label) in enumerate(CATEGORIES)}
CATEGORY_LABELS = dict(CATEGORIES)

#: 文件夹精确映射（大小写不敏感；Parent 系列）
_FOLDER_CATEGORY = {
    "parentzc": "A",
    "parentfz": "B",
    "parentqy": "C",
    "parentlr": "D",
}

#: 原文件夹名 → 可读二级分类
_FOLDER_ALIAS = {
    "ljbsjdwhj(bbknbkz)": "了解被审计单位及其环境",
    "ljbsjdwnbkz": "了解被审计单位内部控制",
    "wbfxpgyyd": "舞弊风险评估与应对",
    "template": "模板库",
    "fixtemplate": "模板库",
    "parentzhdg": "报表与试算平衡",
    "parentxmcsh": "项目基础数据",
    "parentreport": "报表附注",
    "parentzc": "资产类",
    "parentfz": "负债类",
    "parentqy": "权益类",
    "parentlr": "损益类",
}

#: 5xxx 专题索引 → (一级, 二级)
_TOPIC_5XXX = {
    "5010": ("Y", "对法律法规的考虑"),
    "5020": ("X", "接受委托后与前任注册会计师的沟通"),
    "5030": ("Y", "关联方及关联方交易"),
    "5040": ("Y", "持续经营"),
    "5050": ("X", "首次接受委托时对期初余额的审计"),
    "5060": ("Y", "会计估计"),
    "5070": ("Z", "对应数据"),
    "5080": ("Y", "诉讼和索赔"),
    "5090": ("Z", "期后事项"),
    "5100": ("Y", "利用专家的工作"),
    "5110": ("Z", "现金流量"),
}
#: 5xxx 前缀（兼容 5021/5031 等子编号）
_TOPIC_5XXX_PREFIX = {key[:3]: value for key, value in _TOPIC_5XXX.items()}

#: 未审财务数据文件夹（调整前口径，归 F 而非计划/报告阶段）
_BASIC_DATA_FOLDERS = {"parentxmcsh", "未审会计报表"}

#: 名称以「未审」开头即为调整前口径
_BASIC_DATA_NAME_RE = re.compile(r"^未审")

#: 模板库文件夹（空白模板文件，不属于任何审计阶段）
_TEMPLATE_FOLDERS = {"template", "fixtemplate"}

#: 名称前缀即 5xxx 专题编号（eCPA 中部分专题底稿索引号为空，编号写在名称里）
_NAME_TOPIC_RE = re.compile(r"^(5\d{3})")

#: 关键词 → 一级（按顺序匹配，先匹配者优先）
_STAGE_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("X", ("初步业务", "业务承接", "业务保持", "业务项目委派", "审计计划",
           "计划审计", "独立性", "约定书", "底稿索引", "永久性档案",
           "坏账准备明细")),
    ("Y", ("风险评估", "了解", "控制测试", "舞弊", "内部控制", "评价业务流程",
           "分析程序（用做风险评估", "分析程序(用做风险评估", "认定层次",
           "比率趋势分析", "趋势分析")),
    ("Z", ("业务完成", "审计报告", "报表", "试算平衡", "审计差异", "错报",
           "附注", "管理层声明", "期后事项", "对应数据", "现金流量", "会计估计",
           "诉讼", "专家", "复核", "归档", "签发", "治理层")),
)

_ACCOUNT_SUFFIX_RE = re.compile(
    r"(审定表|明细表|凭证抽查表|凭证检查|检查表|函证.*|替代测试.*|分析表|测试表|"
    r"汇总表|调节表|监盘表|询证函|调查表|程序表|核对表|清单|表)$"
)


def _text(value: Any) -> str:
    if value is None:
        return ""
    try:
        if value != value:  # NaN
            return ""
    except (TypeError, ValueError):
        pass
    return str(value).strip()


def _index_code(index_no: str) -> str:
    """取索引号的前 4 位数字（兼容 4101-1、EN-1、5021）。"""
    match = re.match(r"^(\d{4})", index_no or "")
    return match.group(1) if match else ""


def _index_prefix(index_no: str) -> str:
    match = re.match(r"^(\d)", index_no or "")
    return match.group(1) if match else ""


def _sub_for_account(code: str, name: str, audit_item: str) -> str:
    """A/B/C/D 的二级分类：4 位编码 + 科目名。"""
    account = _text(audit_item)
    if not account:
        candidate = _ACCOUNT_SUFFIX_RE.sub("", _text(name))
        account = candidate if candidate and candidate != _text(name) else ""
    return f"{code} {account}".strip() if code else (account or "未分科目")


def _sub_for_folder(folder: str, name: str) -> str:
    raw = _text(folder)
    if not raw:
        return "未分文件夹"
    alias = _FOLDER_ALIAS.get(raw.lower())
    if alias:
        return alias
    # 去掉 eCPA 文件夹名里的临时标记（如 !!@~#）
    cleaned = re.sub(r"[!@~#].*$", "", raw).strip(" _")
    return cleaned or raw


def classify_workpaper(
    folder: Any = "",
    index_no: Any = "",
    name: Any = "",
    audit_item: Any = "",
) -> dict[str, Any]:
    """返回 ``{category, category_label, category_order, subcategory, classification_basis}``。"""
    folder_text = _text(folder)
    index_text = _text(index_no)
    name_text = _text(name)
    audit_text = _text(audit_item)
    code = _index_code(index_text)
    prefix = _index_prefix(index_text)
    lower_folder = folder_text.lower()

    # 1) Parent 系列文件夹
    if lower_folder in _FOLDER_CATEGORY:
        category = _FOLDER_CATEGORY[lower_folder]
        return _result(category, _sub_for_account(code, name_text, audit_text),
                       f"文件夹 {folder_text} → {CATEGORY_LABELS[category]}")

    # 1b) 未审财务数据（调整前口径：账套取数、未审报表）
    if lower_folder in _BASIC_DATA_FOLDERS or _BASIC_DATA_NAME_RE.match(name_text):
        return _result("F", _sub_for_folder(folder_text, name_text),
                       f"文件夹 {folder_text} / 名称未审 → F未审财务数据（调整前口径）")

    # 1c) 空白模板库（不属于任何审计阶段，单列便于检索）
    if lower_folder in _TEMPLATE_FOLDERS:
        return _result("TPL", "空白模板",
                       f"文件夹 {folder_text} → 模板库（非审计阶段）")

    # 2) 4xxx 科目区段
    if code and 4101 <= int(code) <= 4499:
        if int(code) < 4201:
            category = "A"
        elif int(code) < 4301:
            category = "B"
        elif int(code) < 4401:
            category = "C"
        else:
            category = "D"
        return _result(category, _sub_for_account(code, name_text, audit_text),
                       f"索引号 {index_text} → {CATEGORY_LABELS[category]}")

    # 3) 1xxx / 2xxx / 3xxx / 6xxx / 7xxx / EN / FL
    if prefix == "1":
        return _result("X", _sub_for_folder(folder_text, name_text),
                       f"索引号 {index_text} → 计划阶段")
    if prefix == "2":
        if code == "2600":
            return _result("X", "审计计划", "索引号 2600 审计计划 → 计划阶段")
        return _result("Y", _sub_for_folder(folder_text, name_text),
                       f"索引号 {index_text} → 风险评估阶段")
    if prefix == "3":
        return _result("Y", _sub_for_folder(folder_text, name_text),
                       f"索引号 {index_text} → 控制测试（风险评估阶段）")
    if prefix in ("6", "7"):
        return _result("Z", _sub_for_folder(folder_text, name_text),
                       f"索引号 {index_text} → 报告阶段")
    if index_text.upper().startswith("EN") or index_text.upper().startswith("FL"):
        sub = "审计报告" if index_text.upper().startswith("EN") else "项目管理"
        return _result("Z", sub, f"索引号 {index_text} → 报告阶段")

    # 4) 5xxx 专题（索引号优先，索引号为空时取名称前缀编号）
    topic_code = code
    if not topic_code:
        match = _NAME_TOPIC_RE.match(name_text)
        topic_code = match.group(1) if match else ""
    topic = (_TOPIC_5XXX.get(topic_code)
             or _TOPIC_5XXX_PREFIX.get(topic_code[:3]))
    if topic:
        category, sub = topic
        return _result(category, sub, f"专题 {topic_code} → {CATEGORY_LABELS[category]}")

    # 5) 文件夹/名称关键词
    haystack = f"{folder_text} {name_text}"
    for category, keywords in _STAGE_KEYWORDS:
        if any(keyword in haystack for keyword in keywords):
            return _result(category, _sub_for_folder(folder_text, name_text),
                           f"关键词匹配 → {CATEGORY_LABELS[category]}")

    # 6) 兜底
    return _result("X", _sub_for_folder(folder_text, name_text),
                   "未命中分类规则，兜底归入计划阶段（可人工复核）")


def _result(category: str, subcategory: str, basis: str) -> dict[str, Any]:
    return {
        "category": category,
        "category_label": CATEGORY_LABELS[category],
        "category_order": CATEGORY_ORDER[category],
        "subcategory": subcategory or "未分类",
        "classification_basis": basis,
    }


def category_order(category: str) -> int:
    return CATEGORY_ORDER.get(str(category or ""), 99)
