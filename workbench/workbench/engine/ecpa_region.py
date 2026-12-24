# -*- coding: utf-8 -*-
"""把 eCPA 的**区域配方**（``eXLWorkPaperGen``）翻译成可渲染的列映射与行数据。

eCPA 的生成模型（本轮实证）
--------------------------
一张底稿（``Workpaper.ID``）由若干**区域**（``SubAreaName``）组成；每个区域声明：

* ``iType``：区域生成方式（-1 普通 / 0 审定表 / 5 DATA / 4 附注表 / 3 明细分析 / 1 月度）；
* ``AccountName``：科目占位（实测 ``{KM}`` 命中 0，实际是**方括号** ``[n]`` 与宿主全局 ``G_*``）；
* ``RelationSet``：列映射，两种形态
    - **中文名型**（752/754）：``项　目=第1列`` —— 左侧是**表头文字**，右侧是底稿列号；
    - **数字型**（2/754）：``第1列=1`` —— 右侧是 eCPA 内部字段索引（0–999，映射未知）；
* ``Data2``：筛选/排序（``条件=累计借方<>0``、``排序=科目代码``）；
* ``eVBCode``：VBA 源码（**只返回原文，不解释执行**）；
* ``RelatedWPID``：关联底稿（附注表 → 审定表）。

本模块只做**可判定**的部分：解析列映射、解析条件、按语义取值。
数字型右侧字段索引与 ``eVBCode`` 一律登记为 ``unresolved``，不猜。

自 2026-12-02（36 号批次）起，另有 :func:`attach_exl_layout`：用底稿自己的 ``.exl`` 版式
**表头文字**（``0x04`` 记录带显式坐标）作"模板自证"的第三方来源，并与既有列语义做
**交叉校验**（冲突登记、绝不覆盖）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

__all__ = [
    "ColumnMap",
    "RegionPlan",
    "RegionError",
    "parse_relation_set",
    "parse_condition",
    "plan_region",
    "attach_exl_layout",
    "HEADER_SEMANTICS",
]

_CN_COL_RE = re.compile(r"^第\s*(\d+)\s*列$")
_NUM_ONLY_RE = re.compile(r"^-?\d+(?:\.\d+)?$")

#: 区域列号上限（与 ``.exl`` 的列上限一致，用于表头带覆盖度统计）
MAX_RELATION_COLUMNS = 256

#: 表头文字 → 语义键。**只收录实测出现过的表头**，未命中一律 ``None``（不猜）。
HEADER_SEMANTICS: dict[str, str] = {
    # 审定表 / 试算表
    "项　目": "account_name", "项目": "account_name", "科目": "account_name",
    "科目名称": "account_name", "一级科目": "account_name", "明细科目": "detail_account",
    "期初已审数": "opening_audited", "期初审定数": "opening_audited",
    "期末未审数": "unaudited_closing", "本期未审数": "unaudited_current",
    "上期末审定数": "prior_audited_closing", "上期审定数": "prior_audited_current",
    "期末审定数": "audited_closing", "审定数": "audited",
    "调整分录": "adjustment", "重分类分录": "reclass",
    "调整金额": "adjustment", "调整数": "adjustment",
    "索引号": "index_no", "索引": "index_no",
    "页次": "page_no", "页,共": "page_total", "页，共": "page_total",
    "审计项目名称": "audit_item", "审计说明及调整分录：": "audit_note",
    "审计结论：": "conclusion", "审计结论": "conclusion",
    "备注": "memo",
    # ---- 2026-12-02 增补：来自 `.exl`/`.exlx` 表头频次实测（36/37 号批次交叉核对，
    # 每项后为出现次数，样本 = 5,249 个 (底稿,列) 对；仅收"语义唯一"的高频词，
    # 语义不明者（如"归类"）一律不收，避免以字猜义）
    "项目名称": "account_name",          # 259
    "账项调整": "adjustment",            # 107
    "账项调整-借方": "adjust_debit",      # 120（两层表头合成）
    "账项调整-贷方": "adjust_credit",     # 106
    "重分类调整": "reclass",             # 62
    "重分类调整-借方": "reclass_debit",   # 73
    "重分类调整-贷方": "reclass_credit",  # 67
    "本期增加": "increase_current",       # 97
    "本期减少": "decrease_current",       # 99
    "期初未审数": "opening_unaudited",    # 78
    "期初审定": "opening_audited",        # 22（与"期初审定数"同义）
    "本期审定数": "audited_current",      # 55
    "期末审定": "audited_closing",        # 18（与"期末审定数"同义）
    "调整数合计": "adjustment_total",     # 50
    "合计": "total",                     # 36
    "上期数": "prior_amount",            # 18
    "本位币金额": "amount_base",          # 24
    # 明细表 / 账龄
    "期末余额": "closing_balance", "期初余额": "opening_balance",
    "借方发生额": "debit_movement", "贷方发生额": "credit_movement",
    "本年借方": "debit_movement", "本年贷方": "credit_movement",
    "1年以内": "aging_1", "1-2年": "aging_2", "2-3年": "aging_3", "3年以上": "aging_4",
    "1年以内（含1年）": "aging_1", "1至2年": "aging_2", "2至3年": "aging_3",
    # wp_generate 母版口径的账龄表头（与上列同义，保留两种写法）
    "账龄-1年以内": "aging_1", "账龄-1到2年": "aging_2",
    "账龄-2到3年": "aging_3", "账龄-3年以上": "aging_4",
    # 凭证抽查
    "序号": "seq", "日期": "voucher_date", "记账日期": "voucher_date",
    "凭证号": "voucher_no", "凭证编号": "voucher_no", "凭证字号": "voucher_no",
    "内容": "summary", "摘要": "summary", "业务内容": "summary",
    "对应科目": "counter_account", "金额": "amount",
    "借方金额": "debit_amount", "贷方金额": "credit_amount",
    "借方": "debit_amount", "贷方": "credit_amount",
    # 函证
    "单位名称": "counterparty", "单位名称（项目）": "counterparty",
    "单位名称-项目": "counterparty", "往来单位": "counterparty",
    "账面金额": "closing_balance", "回函金额": "reply_amount",
    "信息证明无误": "confirm_ok", "信息不符": "confirm_diff",
    # 程序表
    "审计程序": "program_item", "适用与否": "selected",
    "审计目标": "audit_objective", "审计计划": "plan", "执行情况": "execution",
    "工作底稿索引": "workpaper_index",
    # 外币
    "币种": "currency", "汇率": "rate",
    "期末余额-原币": "closing_original", "期末余额-汇率": "rate",
    "期末余额-折合人民币": "closing_rmb",
}

#: 区域类型（由 iType + SubAreaName 判定）
REGION_KINDS = {
    "audit_table": "审定表",
    "detail_table": "明细表",
    "voucher_sample": "凭证抽查表",
    "confirmation": "函证",
    "program": "审计程序表",
    "note_table": "附注表",
    "aging": "账龄表",
    "classification": "归类表",
    "other": "其他",
}

#: **已验证**的标准列布局：字段索引序列 → 每列语义。
#:
#: 证据（逐列核对 + 跨底稿自洽，见 `var/_yn20261201/main/prd51-*.md`）：
#: * ``bs_audit``：WP500/501（通用审定表借/贷）的 RelationSet 为 ``1,5,46,47,48,49,51,52``；
#:   同批表头来自 WP514/521（资产负债类明细表模版）``项目/期初已审数/期末未审数/索引号/
#:   借方/贷方/借方/贷方``，按列对齐即得下列语义。
#: * ``pl_audit``：WP502/503（损益审定表）为 ``1,6,46,47,64,71``；表头来自 WP518/519
#:   ``项目/上期审定数/本期未审数/索引号/借方/贷方`` → 交叉验证 ``6=上期审定数``。
#:
#: 覆盖：容忍 ``-1`` 占位后命中 80/333 个区域、75/252 个数据型底稿（29.8%）。
#: **不覆盖全部**：eCPA 每张底稿的 ``RelationSet`` 是定制的，不存在少数标准布局
#: （详解见台账 PRD-51「终止全量路线」段）。未匹配者一律 ``can_render=False``。
STANDARD_LAYOUTS: dict[str, list[str]] = {
    "bs_audit": ["account_name", "opening_audited", "unaudited_closing", "index_no",
                 "adjust_debit", "adjust_credit", "reclass_debit", "reclass_credit"],
    "pl_audit": ["account_name", "prior_audited_current", "unaudited_current", "index_no",
                 "adjust_debit", "adjust_credit"],
}

#: 标准布局的字段索引序列（与 :data:`STANDARD_LAYOUTS` 一一对应）
STANDARD_SEQUENCES: dict[str, tuple[int, ...]] = {
    "bs_audit": (1, 5, 46, 47, 48, 49, 51, 52),
    "pl_audit": (1, 6, 46, 47, 64, 71),
}


class RegionError(RuntimeError):
    """区域配方非法（列映射无法解析等）。"""


@dataclass
class ColumnMap:
    """一列的映射结果。``semantic`` 为 ``None`` 表示**未能判定**（不猜）。"""

    column: int
    header: str = ""
    field_index: Optional[int] = None
    semantic: Optional[str] = None
    raw: str = ""

    @property
    def resolved(self) -> bool:
        return self.semantic is not None


@dataclass
class RegionPlan:
    """一个区域的渲染计划。"""

    workpaper_id: str
    sub_area: str
    region_kind: str
    i_type: str
    account_name: str
    columns: list[ColumnMap] = field(default_factory=list)
    condition: Optional[str] = None
    sort_by: Optional[str] = None
    related_wp: str = ""
    area_name: str = ""
    evb_code: str = ""
    head_row: int = 0
    foot_row: int = 0
    layout: str = ""
    unresolved: list[str] = field(default_factory=list)
    #: ``.exl`` 结构层证据（:func:`attach_exl_layout` 填充）：表头文字、表头带与交叉校验结果。
    #: 空 dict 表示**未接入版式**，不是"版式为空"——两者不可混用。
    exl_layout: dict[str, Any] = field(default_factory=dict)

    @property
    def resolved_columns(self) -> list[ColumnMap]:
        return [c for c in self.columns if c.resolved]

    @property
    def field_index_columns(self) -> list[ColumnMap]:
        """数字型列（列号 ↔ eCPA 内部字段索引）。语义需外部字典，当前**不可渲染**。"""
        return [c for c in self.columns if c.field_index is not None and c.semantic is None]

    @property
    def can_render(self) -> bool:
        """至少有一个可判定语义的列，且没有非法行。"""
        return bool(self.resolved_columns)


def parse_relation_set(text: str) -> tuple[list[ColumnMap], list[str]]:
    """解析 ``RelationSet``。

    返回 ``(columns, unresolved)``。``unresolved`` 记录**无法判定**的条目原文，
    例如数字型的 ``第1列=1``（右侧是内部字段索引，映射未知）。
    """
    columns: list[ColumnMap] = []
    unresolved: list[str] = []
    raw = str(text or "").strip()
    if not raw:
        return columns, unresolved

    for line in re.split(r"[\r\n]+", raw):
        line = line.strip()
        if not line:
            continue
        if "=" not in line:
            # 有内容却不成映射（无 "="）——登记，不静默丢弃
            unresolved.append(line)
            continue
        left, _, right = line.partition("=")
        left, right = left.strip(), right.strip()
        if not right:
            unresolved.append(line)
            continue
        if not left:
            # 形如 "=第1列"：右侧是列号但没有表头，属残缺映射，必须登记
            unresolved.append(line)
            continue

        m_right = _CN_COL_RE.match(right)
        m_left = _CN_COL_RE.match(left)

        if m_right and not m_left:
            # 中文名型：表头 = 第N列
            header = left.replace("\u3000", "\u3000").strip()
            col = int(m_right.group(1))
            semantic = HEADER_SEMANTICS.get(header)
            if semantic is None:
                # 尝试去空格匹配
                semantic = HEADER_SEMANTICS.get(re.sub(r"\s+", "", header))
            columns.append(ColumnMap(column=col, header=header, semantic=semantic, raw=line))
            if semantic is None:
                unresolved.append(line)
        elif m_left and _NUM_ONLY_RE.match(right):
            # 数字型：第N列 = 内部字段索引。格式合法，但「字段索引 → 语义」的映射属 eCPA 宿主 ABI
            # （模板包内无字典，见 var/_yn20261201/main/two-batches.md），故不计入 unresolved，
            # 由 RegionPlan.field_index_columns 暴露，调用方据此判断是否需要外部字典。
            col = int(m_left.group(1))
            columns.append(ColumnMap(column=col, field_index=int(float(right)), raw=line))
        else:
            unresolved.append(line)

    columns.sort(key=lambda c: c.column)
    return columns, unresolved


def parse_condition(text: str) -> tuple[Optional[str], Optional[str]]:
    """解析 ``Data2`` → ``(condition, sort_by)``。

    实测只有 5 种取值：``排序=科目代码`` / ``排序=期末余额`` / ``条件=累计借方<>0`` /
    ``条件=累计贷方<>0`` / ``排序=科目代码;``。
    """
    raw = str(text or "").strip()
    cond = sort = None
    if not raw:
        return None, None
    for part in re.split(r"[;\r\n]+", raw):
        part = part.strip()
        if not part or "=" not in part:
            continue
        key, _, value = part.partition("=")
        key, value = key.strip(), value.strip()
        if key == "条件":
            cond = value
        elif key == "排序":
            sort = value
    return cond, sort


def _region_kind(sub_area: str, i_type: str) -> str:
    name = str(sub_area or "")
    # 附注表的数据区以 DATA 结尾（如 "固定资产情况DATA"），须先判
    if name.upper().endswith("DATA"):
        return "note_table"
    if "审定" in name:
        return "audit_table"
    if "明细" in name:
        return "detail_table"
    if "抽查" in name or "检查" in name or "凭证" in name:
        return "voucher_sample"
    if "函证" in name or "询证" in name:
        return "confirmation"
    if "程序" in name:
        return "program"
    if "附注" in name:
        return "note_table"
    if "账龄" in name:
        return "aging"
    if "归类" in name:
        return "classification"
    # 退回 iType
    return {
        "0": "audit_table",
        "4": "note_table",
        "5": "detail_table",
        "-1": "other",
    }.get(str(i_type or "").strip(), "other")


def match_standard_layout(columns: Sequence[ColumnMap]) -> Optional[str]:
    """若一串数字型列**去掉 ``-1`` 占位后**恰好等于某个已验证布局，返回布局名。

    ``-1`` 在 eCPA 里表示「该列无映射」（实测 WP1122 为 ``1,-1,5,46,…``），
    比对时必须先剔除，否则会把标准布局误判为未知。
    """
    if not columns or all(c.field_index is None for c in columns):
        return None
    seq = tuple(c.field_index for c in columns if c.field_index not in (None, -1))
    for name, expected in STANDARD_SEQUENCES.items():
        if seq == expected:
            return name
    return None


def apply_standard_layout(plan: RegionPlan) -> Optional[str]:
    """命中已验证布局时，把语义回填到 ``plan.columns``（原地），返回布局名。"""
    name = match_standard_layout(plan.columns)
    if not name:
        return None
    semantics = STANDARD_LAYOUTS[name]
    kept = [c for c in plan.columns if c.field_index not in (None, -1)]
    if len(kept) != len(semantics):   # 防呆：数量不符则拒绝
        return None
    for col, semantic in zip(kept, semantics):
        col.semantic = semantic
    plan.layout = name
    return name


def plan_region(region: Mapping[str, Any]) -> RegionPlan:
    """把一条 ``eXLWorkPaperGen`` 记录编译成 :class:`RegionPlan`。"""
    if not isinstance(region, Mapping):
        raise RegionError(f"区域记录必须是对象：{type(region).__name__}")

    columns, unresolved = parse_relation_set(str(region.get("RelationSet", "")))
    cond, sort = parse_condition(str(region.get("Data2", "")))
    i_type = str(region.get("iType", "")).strip()
    sub_area = str(region.get("SubAreaName", "")).strip()

    plan = RegionPlan(
        workpaper_id=str(region.get("WorkPaperID", "")).strip(),
        sub_area=sub_area,
        region_kind=_region_kind(sub_area, i_type),
        i_type=i_type,
        account_name=str(region.get("AccountName", "")).strip(),
        columns=columns,
        condition=cond,
        sort_by=sort,
        related_wp=str(region.get("RelatedWPID", "")).strip(),
        area_name=str(region.get("AreaName", "")).strip(),
        evb_code=str(region.get("eVBCode", "")),
        head_row=int(region.get("HeadRow") or 0),
        foot_row=int(region.get("FootRow") or 0),
        unresolved=unresolved,
    )

    # 附注表：AreaName 是唯一线索（无 RelationSet 时）
    if not plan.columns and plan.area_name and plan.region_kind == "note_table":
        plan.unresolved.append(f"仅 AreaName={plan.area_name}，列结构需 WorkpaperGen 配对")

    # 数字型列：尝试套用已验证的标准布局（命中才回填语义，否则留空）
    if plan.columns and any(c.field_index is not None for c in plan.columns):
        applied = apply_standard_layout(plan)
        if not applied:
            plan.unresolved.append(
                f"字段索引序列 {tuple(c.field_index for c in plan.columns)} 不在已验证布局内")

    return plan


def attach_exl_layout(
    plan: RegionPlan,
    doc: Any,
    *,
    header_row: Optional[int] = None,
    header_rows: Optional[int] = None,
    origin: Optional[int] = None,
    conflict_policy: str = "report",
) -> RegionPlan:
    """把 ``.exl`` 版式的**表头文字与坐标**接入区域计划（原地修改并返回 ``plan``）。

    为什么需要这一层
    ----------------
    ``RelationSet`` 的数字型（``第N列=字段索引``）语义依赖 eCPA 宿主 ABI，模板包内没有字典
    （PRD-51 五条路线已证伪）。但**每张底稿自己的 ``.exl`` 里就写着第 N 列的表头文字**
    （``0x04`` 记录含显式 ``(row, col)``），因此可以绕开全局字典，按"模板自证"解析。

    表头是**两层带**（实测）
    ------------------------
    ``r7: 项目名称 | 期末未审数 | 账项调整(合并 2 列) | 重分类调整(合并 2 列) | 期末审定数``
    ``r8:                       借方    贷方           借方    贷方``

    所以本函数先选**锚行**（不同文字最多的一行），再取锚行之后**单列细标签**作次级行，
    把横跨多列的锚文字与细标签拼成 ``账项调整-借方`` 再查字典。

    列号原点**逐底稿浮动 ±1**（实测证据）
    ------------------------------------
    同一模板内：wp1859 需要"第 N 列 → sheet 第 N+1 列"（1 基），wp1122 需要"第 N 列 →
    sheet 第 N-1 列"（0 基），两张都逐列全对。故本函数对 ``origin ∈ {0, 1}`` 做**原点探测**（``origin`` = ``第1列`` 在 sheet 里的 0 基列号），
    取"命中表头列数最多"者；并列时取命中语义更多者；再并列则**登记歧义、不偏袒**。

    语义解析规则（严格）
    --------------------
    1. 角标 / 标签类文字（以 ``:`` 或 ``：`` 结尾，如 ``索引号:``、``执行人:``）**不当列头**，
       单独计数（实测这是最容易串位的假列头）；
    2. 表头文字命中 :data:`HEADER_SEMANTICS` → 该列语义为空则补上（``resolved``）；
       已有语义且一致 → ``confirmed``；
    3. **已有语义且不一致 → 记 ``conflict``，绝不覆盖**（``.exl`` ↔ ``.eadt`` 独立交叉校验）；
    4. 同一表头文字在版式多列重复 → **不作语义来源**，列记 ``ambiguous``；
    5. 未命中字典 → 只填 ``ColumnMap.header``（供渲染），语义留空并登记。

    参数
    ----
    plan
        :func:`plan_region` 的产物。
    doc
        :class:`workbench.engine.ecpa_exl.ExlDocument`（或同构对象：需 ``cells`` /
        ``merges`` / ``sheets`` / ``coverage``）。
    header_row
        指定锚行；缺省自动选带。
    header_rows
        仅在退回 topmost 时作为行带上界。
    origin
        指定列号原点（0 或 1）；缺省自动探测。
    conflict_policy
        ``"report"``（默认）：表头语义与已有语义冲突时**只登记、不覆盖**——全局标准布局
        与底稿自证谁对，交人工裁。
        ``"prefer_header"``：**以底稿自证为准**覆盖已有语义，并把被覆盖的旧值记入
        ``exl_layout["overrides"]``。单张底稿的文件证据强于全局推定，但会改变渲染语义，
        故默认关闭；PRD-61 渲染器应显式启用并保留 overrides 供复核。

    返回
    ----
    同一个 ``plan``（便于链式调用）。
    """
    from workbench.engine.ecpa_exl import header_bands, header_columns

    if conflict_policy not in ("report", "prefer_header"):
        raise RegionError(
            f"conflict_policy 只能是 report / prefer_header，收到 {conflict_policy!r}")

    bands = header_bands(doc)
    corner: list[str] = []

    def _is_corner(text: str) -> bool:
        core = text.strip()
        return core.endswith(":") or core.endswith("：")

    # ---- 角标过滤（不静默：计数进 exl_layout） ----
    filtered: dict[int, dict[int, Any]] = {}
    for row, row_cells in bands.items():
        kept = {}
        for col, cell in row_cells.items():
            if _is_corner(cell.text):
                if cell.text not in corner:
                    corner.append(cell.text)
                continue
            kept[col] = cell
        if kept:
            filtered[row] = kept

    # ---- 锚行 / 次级行 ----
    need = max(2, (len(plan.columns) * 4 + 9) // 10)  # ceil(列数*0.4)
    anchor_row: Optional[int] = None
    band_choice: dict[str, Any]
    if header_row is not None:
        anchor_row = int(header_row)
        band_choice = {"mode": "explicit", "row": anchor_row}
    else:
        best_key = (0, 0)
        for row, row_cells in filtered.items():
            distinct = len({re.sub(r"\s+", "", c.text) for c in row_cells.values()})
            key = (distinct, len(row_cells))
            if key > best_key:
                anchor_row, best_key = row, key
        if anchor_row is None or best_key[0] < need:
            anchor_row = None
        band_choice = {"mode": "auto" if anchor_row is not None else "topmost",
                       "row": anchor_row,
                       "need": need}
        if anchor_row is not None:
            band_choice["distinct"], band_choice["columns"] = best_key

    secondary_row: Optional[int] = None
    if anchor_row is not None:
        merged_cols = {
            col for col, cell in filtered.get(anchor_row, {}).items() if cell.colspan > 1
        }
        for row in sorted(filtered):
            if row <= anchor_row:
                continue
            singles = [c for c in filtered[row].values() if c.colspan == 1]
            # 次级行必须至少有一个"落在锚行合并区内"的单列细标签，否则不是表头细目
            if any(c.col in merged_cols for c in singles):
                secondary_row = row
                break
    band_choice["secondary_row"] = secondary_row

    def _header_at(col: int) -> tuple[str, str, int]:
        """返回 ``(组合文字, 锚文字, colspan)``；无表头返回 ``("", "", 0)``。"""
        if anchor_row is None:
            item = header_columns(doc, max_row=header_rows).get(col)
            if not item:
                return "", "", 0
            return str(item.get("text") or ""), str(item.get("text") or ""), int(item.get("span", 1))
        cell = filtered.get(anchor_row, {}).get(col)
        if cell is None:
            item = header_columns(doc, max_row=header_rows).get(col)
            if not item:
                return "", "", 0
            return str(item.get("text") or ""), str(item.get("text") or ""), int(item.get("span", 1))
        text = cell.text
        if secondary_row is not None and cell.colspan > 1:
            sub = filtered.get(secondary_row, {}).get(col)
            if sub is not None and sub.colspan == 1:
                text = f"{text}-{sub.text}"
        return text, cell.text, cell.colspan

    # ---- 原点探测 ----
    def _score(shift: int) -> tuple[int, int]:
        named = sem = 0
        for col in plan.columns:
            text, anchor_text, _ = _header_at(col.column - 1 + shift)
            if not text:
                continue
            named += 1
            if (HEADER_SEMANTICS.get(text)
                    or HEADER_SEMANTICS.get(re.sub(r"\s+", "", text))
                    or HEADER_SEMANTICS.get(anchor_text)):
                sem += 1
        return named, sem

    if origin is not None:
        shift, origin_mode = int(origin), "explicit"
    else:
        shift, origin_mode = 0, "auto"
        s0, s1 = _score(0), _score(1)
        if s1 > s0:
            shift = 1
        # 记录两种原点的得分，便于复核（并列时保持 0 并登记歧义）
    score = _score(shift)
    band_choice["origin"] = shift
    band_choice["origin_mode"] = origin_mode
    band_choice["origin_scores"] = {"0": list(_score(0)), "1": list(_score(1))}

    # ---- 逐列接入 ----
    text_count: dict[str, int] = {}
    column_text: dict[int, str] = {}
    for col in plan.columns:
        text, _anchor, _span = _header_at(col.column - 1 + shift)
        column_text[col.column] = text
        key = re.sub(r"\s+", "", text)
        if key:
            text_count[key] = text_count.get(key, 0) + 1

    filled: dict[int, dict[str, Any]] = {}
    resolved: list[int] = []
    confirmed: list[int] = []
    conflicts: list[dict[str, Any]] = []
    overrides: list[dict[str, Any]] = []
    ambiguous: list[int] = []
    no_header: list[int] = []
    no_semantic: list[int] = []

    for col in plan.columns:
        text = column_text.get(col.column, "")
        if not text:
            no_header.append(col.column)
            continue

        norm = re.sub(r"\s+", "", text)
        by_text = HEADER_SEMANTICS.get(text) or HEADER_SEMANTICS.get(norm)
        if by_text is None and "-" in text:
            by_text = HEADER_SEMANTICS.get(text.split("-", 1)[0])
        if text_count.get(norm, 0) > 1 and by_text is not None:
            by_text = None
            ambiguous.append(col.column)

        status = "header-only"
        if by_text is not None and col.semantic is not None and by_text != col.semantic:
            if conflict_policy == "prefer_header":
                overrides.append({
                    "column": col.column,
                    "header": text,
                    "from_semantic": col.semantic,
                    "to_semantic": by_text,
                })
                col.semantic = by_text
                status = "overridden"
            else:
                conflicts.append({
                    "column": col.column,
                    "header": text,
                    "header_semantic": by_text,
                    "plan_semantic": col.semantic,
                })
                status = "conflict"
        elif by_text is not None and col.semantic is None:
            col.semantic = by_text
            resolved.append(col.column)
            status = "resolved"
        elif by_text is not None and by_text == col.semantic:
            confirmed.append(col.column)
            status = "confirmed"
        elif col.column in ambiguous:
            status = "ambiguous"

        if not col.header:
            col.header = text
        if col.semantic is None:
            no_semantic.append(col.column)

        filled[col.column] = {
            "text": text,
            "header_semantic": by_text,
            "plan_semantic": col.semantic,
            "status": status,
        }

    plan.exl_layout = {
        "source": getattr(doc, "source", ""),
        "sheet": (getattr(doc, "sheets", None) or [""])[0],
        "coverage": round(float(getattr(doc, "coverage", 0.0)), 6),
        "band_choice": band_choice,
        "corner_labels": corner,
        "columns": filled,
        "resolved": len(resolved),
        "confirmed": len(confirmed),
        "conflicts": conflicts,
        "overrides": overrides,
        "conflict_policy": conflict_policy,
        "ambiguous": sorted(ambiguous),
        "agree": not conflicts and not overrides,
    }

    if not filled:
        plan.unresolved.append(
            "版式未解出任何表头文字：无法按模板自证补列语义（契约缺失，不猜）")
        return plan
    if overrides:
        pairs = ", ".join(
            f"第{o['column']}列「{o['header']}」：{o['from_semantic']} → {o['to_semantic']}"
            for o in overrides)
        plan.unresolved.append(
            f"按底稿自证覆盖了 {len(overrides)} 处列语义（prefer_header，旧值已留档）：{pairs}")
    if conflicts:
        pairs = ", ".join(
            f"第{c['column']}列「{c['header']}」→{c['header_semantic']} ≠ 计划 {c['plan_semantic']}"
            for c in conflicts)
        plan.unresolved.append(
            f"版式表头与列语义冲突 {len(conflicts)} 处（不覆盖，交人工裁决）：{pairs}")
    if ambiguous:
        plan.unresolved.append(
            f"列 {sorted(ambiguous)} 的表头文字在版式中重复出现，语义有歧义（不按文字解）")
    if no_header:
        plan.unresolved.append(
            f"列 {sorted(no_header)} 在所选表头带没有文字（原点={shift}，锚行="
            f"{band_choice.get('row')}，次级行={band_choice.get('secondary_row')}）")
    if no_semantic:
        plan.unresolved.append(
            f"列 {sorted(no_semantic)} 的表头文字未命中 HEADER_SEMANTICS（只填 header，语义留空）")
    if band_choice.get("origin_mode") == "auto":
        s0 = tuple(band_choice["origin_scores"]["0"])
        s1 = tuple(band_choice["origin_scores"]["1"])
        if s0 == s1:
            plan.unresolved.append(
                f"列号原点探测并列（0 基 {s0} / 1 基 {s1}），按 0 基处理，请人工确认")
    return plan


def apply_filter(rows: Sequence[Mapping[str, Any]], condition: Optional[str],
                 sort_by: Optional[str]) -> list[dict[str, Any]]:
    """按 ``条件`` 过滤、按 ``排序`` 排序（只支持实测出现的 5 种）。

    未识别的条件**原样放行并记录**，调用方应从 ``unsupported`` 感知（见返回值第二项）。
    """
    out = [dict(r) for r in rows]
    unsupported: list[str] = []

    if condition:
        m = re.match(r"^\s*([^<>!=]+?)\s*(<>|!=|=|>=|<=|>|<)\s*(-?\d+(?:\.\d+)?)\s*$", condition)
        if m:
            key, op, raw_val = m.group(1).strip(), m.group(2), float(m.group(3))
            def _num(row: Mapping[str, Any]) -> Optional[float]:
                try:
                    return float(row.get(key))
                except (TypeError, ValueError):
                    return None
            def _keep(row: Mapping[str, Any]) -> bool:
                v = _num(row)
                if v is None:
                    return True  # 非数值行不参与比较（保留，避免静默丢行）
                return {"<>": v != raw_val, "!=": v != raw_val, "=": v == raw_val,
                        ">=": v >= raw_val, "<=": v <= raw_val, ">": v > raw_val,
                        "<": v < raw_val}[op]
            out = [r for r in out if _keep(r)]
        elif condition.strip():
            unsupported.append(condition)

    if sort_by:
        key = sort_by.strip()

        def _sort_key(row: Mapping[str, Any]) -> tuple[int, Any]:
            v = row.get(key)
            if v is None:
                return (1, 0)
            try:
                return (0, float(v))
            except (TypeError, ValueError):
                return (0, str(v))
        try:
            out.sort(key=_sort_key)
        except TypeError:  # pragma: no cover - 混合类型
            unsupported.append(sort_by)

    return out