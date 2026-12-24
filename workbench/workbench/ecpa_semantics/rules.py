"""勾稽规则语义：归属查询（F-06）、导入去重（F-07）、报表制度回退（F-08）。

反编译依据：``CheckFormulaDAO`` 的
``Proc7081924``（查询）/ ``Proc6899620``（判重）/ ``Proc6799688``（制度回退）。

本模块只做纯内存计算；``DataFrame`` 与 ``list[dict]`` 均可传入（鸭子类型）。
"""

from __future__ import annotations

import logging
import re
from typing import Any, Iterable, Optional

logger = logging.getLogger(__name__)

DEFAULT_REPORT_BASE = "企业会计制度报表"
_KEY_SEP = "\u0001"
_WS_RE = re.compile(r"[\s\u3000]+")
_INT_RE = re.compile(r"^-?\d+$")

#: 规则表字段（SPEC E3）
RULE_FIELDS: tuple[str, ...] = (
    "CheckFormulaID",
    "CheckType",
    "Formula",
    "Formula2",
    "Relation",
    "Message",
    "Import",
    "WorkPaperID",
    "IsUse",
    "ReportBase",
)


# ---------------------------------------------------------------------------
# 输入归一
# ---------------------------------------------------------------------------
def _records(obj: Any) -> list[dict]:
    """把 ``DataFrame`` / ``list[dict]`` / ``None`` 归一为 ``list[dict]``。"""
    if obj is None:
        return []
    if isinstance(obj, (list, tuple)):
        return [dict(r) for r in obj if isinstance(r, dict)]
    if isinstance(obj, dict):
        return [dict(obj)]
    empty = getattr(obj, "empty", None)
    if empty is True:
        return []
    if empty is False:
        try:
            return [dict(r) for _, r in obj.iterrows()]
        except Exception as exc:  # noqa: BLE001 - 第三方表结构异常不应抛
            logger.warning("[ecpa_semantics] 表转记录失败: %s", exc)
            return []
    return []


def _text(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    return "" if text.lower() in {"nan", "none", "null"} else text


def _as_int(value: Any) -> Optional[int]:
    text = _text(value)
    if not text or not _INT_RE.match(text):
        return None
    try:
        return int(text)
    except ValueError:
        return None


def _truthy(value: Any) -> bool:
    text = _text(value).lower()
    if text in {"1", "true", "yes", "y", "是"}:
        return True
    if text in {"0", "false", "no", "n", "否", ""}:
        return False
    return bool(value)


# ---------------------------------------------------------------------------
# F-06 归属查询
# ---------------------------------------------------------------------------
def resolve_attribution(relate: Any, formula: Any = None) -> dict[str, list[int]]:
    """``CheckFormulaID -> [WorkPaperID, ...]``。

    优先级（SPEC F-06，**不可调换**）：

    1. ``CheckFormulaRelate`` 有该 ID → 用其全部行（权威，E2）
    2. 否则回退 ``CheckFormula.WorkPaperID``（**仅在能解析为正整数时**）
    3. 都没有 → 空列表

    注意：``CheckFormula.WorkPaperID`` 是模板库编号，与项目账套
    ``Workpaper.ID`` 不一致（E1），因此第 2 步只作兜底、不做二次映射。
    """
    out: dict[str, list[int]] = {}

    for rec in _records(relate):
        rid = _text(rec.get("CheckFormulaID"))
        wid = _as_int(rec.get("WorkPaperID"))
        if not rid:
            continue
        if wid is None:
            if _text(rec.get("WorkPaperID")):
                logger.warning("[ecpa_semantics] CheckFormulaRelate.WorkPaperID 非数值，跳过: %r",
                               rec.get("WorkPaperID"))
            continue
        bucket = out.setdefault(rid, [])
        if wid not in bucket:
            bucket.append(wid)

    for rec in _records(formula):
        rid = _text(rec.get("CheckFormulaID"))
        if not rid or rid in out:
            continue
        wid = _as_int(rec.get("WorkPaperID"))
        if wid is None or wid <= 0:
            continue
        out[rid] = [wid]

    for bucket in out.values():
        bucket.sort()
    return out


def attribution_stats(relate: Any, formula: Any = None) -> dict:
    """归属来源统计（用于诊断"归属从哪来"）。"""
    mapping = resolve_attribution(relate, formula)
    relate_ids = {_text(r.get("CheckFormulaID")) for r in _records(relate)}
    from_relate = sum(1 for rid in mapping if rid in relate_ids)
    return {
        "rules": len(mapping),
        "links": sum(len(v) for v in mapping.values()),
        "from_relate": from_relate,
        "from_formula": len(mapping) - from_relate,
    }


# ---------------------------------------------------------------------------
# F-07 导入去重
# ---------------------------------------------------------------------------
def sql_escape(value: Any) -> str:
    """SQL 单引号转义：``'`` → ``''``（与 ``CheckFormulaDAO.Proc6899620`` 同款）。"""
    return str(value if value is not None else "").replace("'", "''")


def normalize_message(value: Any) -> str:
    """判重用的消息归一：转义 → 折叠空白 → casefold。"""
    text = sql_escape(value)
    text = _WS_RE.sub(" ", text).strip()
    return text.casefold()


def dedupe_key(workpaper_id: Any, message: Any) -> str:
    """判重键 = ``WorkPaperID`` + 归一后的 ``Message``（SPEC E9）。"""
    wid = _as_int(workpaper_id)
    if wid is None:
        raise ValueError("workpaper_id must be int")
    return f"{wid}{_KEY_SEP}{normalize_message(message)}"


def _candidate_key(candidate: dict) -> Optional[str]:
    wid = _as_int(candidate.get("WorkPaperID"))
    if wid is None:
        return None
    return dedupe_key(wid, candidate.get("Message"))


def find_duplicate(existing: Iterable[dict] | Any, candidate: dict) -> Optional[dict]:
    """在既有规则中查找与 ``candidate`` 同键的记录；无命中返回 ``None``。"""
    if not isinstance(candidate, dict):
        raise ValueError("candidate must be a dict")
    target = _candidate_key(candidate)
    if target is None:
        raise ValueError("candidate.WorkPaperID must be int")

    for rec in _records(existing):
        key = _candidate_key(rec)
        if key is not None and key == target:
            return rec
    return None


def dedupe_batch(existing: Iterable[dict] | Any, candidates: Iterable[dict]) -> dict:
    """批量判重：返回 ``{"unique": [...], "duplicates": [...]}``。"""
    seen: dict[str, dict] = {}
    for rec in _records(existing):
        key = _candidate_key(rec)
        if key is not None and key not in seen:
            seen[key] = rec

    unique: list[dict] = []
    duplicates: list[dict] = []
    for cand in candidates or []:
        if not isinstance(cand, dict):
            continue
        key = _candidate_key(cand)
        if key is not None and key in seen:
            duplicates.append({"candidate": cand, "existing": seen[key]})
            continue
        if key is not None:
            seen[key] = cand
        unique.append(cand)
    return {"unique": unique, "duplicates": duplicates}


# ---------------------------------------------------------------------------
# F-08 ReportBase 回退链
# ---------------------------------------------------------------------------
def report_base_chain(requested: Optional[str]) -> list[Optional[str]]:
    """报表制度回退链（SPEC F-08 / E8）。

    返回最多 3 项：``[requested, '企业会计制度报表', None]``，已去重。
    ``None`` 表示"不限制制度"。
    """
    first = _text(requested)
    chain: list[Optional[str]] = []
    if first:
        chain.append(first)
    if DEFAULT_REPORT_BASE not in chain:
        chain.append(DEFAULT_REPORT_BASE)
    chain.append(None)
    return chain


def matches_report_base(value: Any, requested: Optional[str]) -> bool:
    """单条规则是否命中某制度档位；``requested is None`` 视为不过滤。"""
    if requested is None:
        return True
    actual = _text(value)
    if not actual:
        return True  # 空制度视为通用规则（对齐 `ReportBase is null` 语义）
    return actual.casefold() == _text(requested).casefold()


def filter_by_report_base(rules: Iterable[dict] | Any, requested: Optional[str]) -> list[dict]:
    """按制度过滤规则集。"""
    return [r for r in _records(rules) if matches_report_base(r.get("ReportBase"), requested)]


def is_enabled(rule: dict) -> bool:
    """``IsUse`` 是否为真（缺省视为启用）。"""
    if "IsUse" not in rule:
        return True
    return _truthy(rule.get("IsUse"))


def active_rules(rules: Iterable[dict] | Any, *, report_base: Optional[str] = None) -> list[dict]:
    """取启用中、且命中制度档位的规则（供对账/执行使用）。"""
    out: list[dict] = []
    for rule in _records(rules):
        if not is_enabled(rule):
            continue
        if not matches_report_base(rule.get("ReportBase"), report_base):
            continue
        out.append(rule)
    return out
