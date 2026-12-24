# -*- coding: utf-8 -*-
"""`datahelper` 宿主对象的 Python 语义层（eCPA 30 个成员的**可判定子集**）。

背景
----
eCPA 的生成脚本（``eXLWorkPaperGen.eVBCode``）通过宿主注入的全局 ``datahelper`` 取数。
30 个成员里，一部分是**纯语义**（可在工作台实现），另一部分是**宿主/UI 专用**（弹窗、进度、Spread 控件），
后者工作台不需要也不该模拟。

本模块只实现**有明确语义、可测**的部分，其余在 ``UNSUPPORTED`` 里登记，避免"看起来支持其实没做"。

已实现（对应 eCPA 成员）
------------------------
* ``GetAccountTotalLen(level)`` → :func:`account_total_len`：科目级次 → 科目码长度
* ``IsValidAccountCode(code)`` → :func:`is_valid_account_code`
* ``HasFAData`` / ``HasIAData`` → :func:`has_module_data`（按科目前缀判断是否启用固定资产/无形资产）
* ``GetDefaultAge QC,QM,vAdd,vMinus,Y1..Y4`` → :func:`default_age_buckets`
  （**已按宿主 P-code 完整重构复刻**：期初偿还 FIFO 两桶法，只产出 Y1/Y2，Y3/Y4 恒 0；
  多年桶来自查证系统 ``ex_aging``。证据：`var/_yn20261201/pcode-mine/U3-aging-math.md`）
* ``AuditItemName`` → :func:`audit_item_name`（由科目名反查审计事项）

未实现（登记，不模拟）
----------------------
``ShowSpread`` / ``CreateSpread`` / ``ShowRecordset`` / ``ShowMsg`` / ``ShowWaitMsg`` /
``ShowUserMenu`` / ``EvalFormula`` / ``QueryRs`` / ``QueryAdjust`` /
``CreateSpreadByRelation`` / ``GenerateSingleKM`` / ``GenerateMultiKM_Profit`` /
``GetFABalance`` 等取数族 / ``FindAgeFromCZRs`` / ``GetAgeResultFromCZ`` / ``FindAdjustAge``

> 其中 ``GenerateSingleKM``（126 处）是"按科目取明细"的宿主原语；工作台等价能力在
> ``wp_generate._detail_rows``，不需要在此重复。``GetDefaultAge`` 的真正**分桶数学在宿主编译层**
> （脚本只传收参），本模块给出的是**可解释的净额倒推**，并标注 ``source``。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Optional, Sequence

__all__ = [
    "AgeBuckets",
    "account_total_len",
    "is_valid_account_code",
    "has_module_data",
    "default_age_buckets",
    "audit_item_name",
    "UNSUPPORTED",
    "SUPPORTED",
]

#: eCPA ``datahelper`` 中被工作台**实现**的成员
SUPPORTED: tuple[str, ...] = (
    "GetAccountTotalLen",
    "IsValidAccountCode",
    "HasFAData",
    "HasIAData",
    "GetDefaultAge",
    "AuditItemName",
)

#: 登记为**不实现**的成员（宿主/UI 专用，工作台不模拟）
UNSUPPORTED: dict[str, str] = {
    "ShowSpread": "Spread 控件弹窗；工作台直接写 xlsx",
    "CreateSpread": "同上",
    "CreateSpreadByRelation": "同上",
    "ShowRecordset": "记录集选窗；工作台按条件直接过滤",
    "ShowMsg": "UI 提示；工作台走 warnings",
    "ShowWaitMsg": "UI 进度；工作台走日志",
    "ShowUserMenu": "菜单交互（账龄三年/五年选择）；工作台用参数表达",
    "EvalFormula": "宿主公式求值器（BBQ*/MXBData）；工作台走 wp_formula_catalog",
    "QueryRs": "宿主 SQL 直查底稿表；工作台无 Spread 表",
    "QueryAdjust": "调整分录查询；工作台走 labels.adjustments",
    "GenerateSingleKM": "按科目取明细的宿主原语；等价于 wp_generate._detail_rows",
    "GenerateMultiKM_Profit": "多科目损益；等价于 wp_generate 的损益分支",
    "GetFABalance": "固定资产模块余额；工作台按 1501/1502 推导并标注",
    "GetFAItemBalance": "同上（单项）",
    "GetFALedger": "固定资产台账；无明细数据源",
    "GetIALedger": "无形资产台账；无明细数据源",
    "GetIAItemBalance": "同上（单项）",
    "GetPrevData": "上年数据取数；工作台用 ledger 的上年期初",
    "GetPrevDataMonth": "同上（月）",
    "GetSLBalance": "数量金额账余额；工作台无该模块",
    "GetSLMonthBalance": "同上（月）",
    "FindAgeFromCZRs": "由查证记录集算账龄；工作台走辅助账账龄",
    "GetAgeResultFromCZ": "同上",
    "FindAdjustAge": "调整账龄；工作台按调整分录重算并标注",
}

#: 科目级次 → 每段位数（eCPA 默认 4-2-2-2 结构，逐级**增量**）
_DEFAULT_LEVEL_LEN: tuple[int, ...] = (4, 2, 2, 2)


def account_total_len(level: int, pattern: Sequence[int] = _DEFAULT_LEVEL_LEN) -> int:
    """``GetAccountTotalLen(级次)``：返回该级次的科目码总长度。

    eCPA 的科目码默认 ``4-2-2-2``（一级 4 位，其后每级 2 位）。
    级次越界时按最后一段延伸，不抛错（与宿主行为一致：宿主不校验）。
    """
    try:
        lv = int(level)
    except (TypeError, ValueError):
        return 0
    if lv <= 0:
        return 0
    pat = list(pattern) or list(_DEFAULT_LEVEL_LEN)
    if lv <= len(pat):
        return int(sum(pat[:lv]))
    return int(sum(pat) + (lv - len(pat)) * pat[-1])


def is_valid_account_code(code: Any, pattern: Sequence[int] = _DEFAULT_LEVEL_LEN) -> bool:
    """``IsValidAccountCode``：科目码是否匹配「前 N 位为某合法级次长度」。"""
    text = str(code or "").strip()
    if not text or not text.isdigit():
        return False
    pat = list(pattern) or list(_DEFAULT_LEVEL_LEN)
    valid_lens = set()
    acc = 0
    for seg in pat:
        acc += seg
        valid_lens.add(acc)
    return len(text) in valid_lens


def has_module_data(codes: Iterable[Any], prefixes: Sequence[str]) -> bool:
    """``HasFAData`` / ``HasIAData``：账套里是否存在指定前缀的科目。"""
    heads = tuple(str(p) for p in prefixes if str(p))
    if not heads:
        return False
    for code in codes:
        text = str(code or "").strip()
        if text.startswith(heads):
            return True
    return False


@dataclass(frozen=True)
class AgeBuckets:
    """账龄四桶。``source`` 说明数据来源，便于审计追溯。"""

    y1: float = 0.0            # 1 年以内
    y2: float = 0.0            # 1–2 年
    y3: float = 0.0            # 2–3 年
    y4: float = 0.0            # 3 年以上
    source: str = "derived"    # derived=净额倒推 / ledger=辅助账实测
    note: str = ""

    @property
    def total(self) -> float:
        return self.y1 + self.y2 + self.y3 + self.y4

    def as_tuple(self) -> tuple[float, float, float, float]:
        return (self.y1, self.y2, self.y3, self.y4)


def default_age_buckets(qc: float, qm: float, v_add: float, v_minus: float,
                        tolerance: float = 0.001) -> AgeBuckets:
    """``GetDefaultAge QC,QM,vAdd,vMinus,Y1..Y4`` 的**忠实复刻**（已验证算法）。

    数学来源：`clsDataGenHelper.GetDefaultAge` 的 P-code 完整重构
    （`eCPAWorkpaper.pcode.v4.md` L160645–L160779，121 条指令、未知=0、
    10 个分支目标逐一落界；证据链见 `var/_yn20261201/pcode-mine/U3-aging-math.md` §1）。
    4.09.0028 新版二进制中方法名字符串仍在（字符串级确认可迁移）。

    算法 = **期初偿还 FIFO 两桶法**：把期初余额 QC 视为最早欠款，用本期反方向发生额
    ``v_minus``（借方向科目=贷方发生，方向换算在调用方完成）先冲期初；冲不完的
    ``QC − v_minus`` 落 **Y2（1 年以上）**，期末其余部分落 **Y1（1 年以内）**。

    重要语义（与直觉不同，勿改）：
    * **只产出 Y1/Y2 两桶；Y3/Y4 恒为 0**——「2-3 年 / 3 年以上 / 3-5 年」多年桶
      只能来自查证系统账龄（``ex_aging`` 表 F1..F6，经 ``FindAgeFromCZRs`` 回填）；
    * 本期无发生（``v_add`` 与 ``v_minus`` 均为 0）→ 期初全额入 Y2；
    * ``|QC| < tolerance``（0.001）→ 期末全额入 Y1；
    * QC<0（借科目贷余）→ 期末全额入 Y1；
    * 尾处理：Y1<0 且 Y2>0 时用 Y2 冲抵；冲抵不足时 ``Y2=QM`` 兜底。
    """
    qc_f = float(qc or 0.0)
    qm_f = float(qm or 0.0)
    add_f = float(v_add or 0.0)
    minus_f = float(v_minus or 0.0)
    tol = abs(float(tolerance))

    y1 = y2 = 0.0

    if add_f == 0 and minus_f == 0:
        # 本期无发生：期初全额视为 1 年以上
        y2 += qc_f
    elif abs(qc_f) < tol:
        # 无期初：期末全部在 1 年以内
        y1 += qm_f
    elif qc_f < 0 and qm_f > qc_f:
        y1 += qm_f
    elif qc_f >= 0:
        if qc_f <= minus_f:
            # 期初已被本期反方向发生额冲完
            y1 += qm_f
        else:
            # FIFO 核心：1 年内 = 期末 − 未被冲回的期初；1 年以上 = 期初未冲回部分
            y1 += qm_f - qc_f + minus_f
            y2 += qc_f - minus_f
    else:
        # QC < 0 且 QM <= QC
        y1 += qm_f

    # 尾处理：负 Y1 用 Y2 冲抵
    if y1 < 0 and y2 > 0:
        if abs(y1) >= y2:
            y1 = 0.0
            y2 = qm_f
        else:
            y1 += y2
            y2 = 0.0

    note = "宿主算法只产出 Y1/Y2 两桶；多年桶需查证系统 ex_aging"
    return AgeBuckets(y1=round(y1, 2), y2=round(y2, 2), source="ecpa-fifo", note=note)


def audit_item_name(account_name: str, relation: Mapping[str, str] | Sequence[tuple[str, str]]) -> Optional[str]:
    """``datahelper.AuditItemName``：由会计科目名反查审计事项名。

    ``relation`` 是 ``AuditItemRelation``（科目 → 事项）的映射或键值对序列。
    """
    target = str(account_name or "").strip()
    if not target:
        return None
    pairs = relation.items() if isinstance(relation, Mapping) else relation
    for key, value in pairs:
        if str(key).strip() == target:
            return str(value).strip()
    return None