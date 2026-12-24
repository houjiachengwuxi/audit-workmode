# -*- coding: utf-8 -*-
"""归档字段契约（白皮书附录 C 七个 Schema 的工程化版本）。

命名口径（白皮书 C.1 内部存在"英文驼峰"与中文键混用的矛盾，此处显式定契约）：

* **业务数据表**（科目余额表 / 序时账 / 调整 / 审定表 / 结论）→ 中文业务字段，
  与 eCPA 导出口径、审计人员阅读习惯一致；
* **结构状态类**（会话状态、清单 manifest）→ 英文驼峰，便于程序消费。

金额单位统一为 **元**（精确到分），日期统一 ``YYYY-MM-DD``，时间戳为 ISO 8601。
"""

from __future__ import annotations

from typing import Any

__all__ = ["SCHEMA_VERSION", "SCHEMAS", "MANIFEST_FIELDS", "field_of"]

#: 契约版本。字段增删必须升版本，旧归档保持可读。
SCHEMA_VERSION = "1.0.0"

#: 类型名 → 校验语义（num 允许 int/float，但排除 bool）。
TYPES = ("str", "num", "bool", "list", "dict")

#: ``(字段路径, 类型, 是否必填)``。点号表示嵌套对象。
_F = tuple[str, str, bool]


def _fields(*items: _F) -> tuple[_F, ...]:
    return items


SCHEMAS: dict[str, dict[str, Any]] = {
    # ---------------------------------------------------------------- Schema 1
    "trial_balance": {
        "title": "科目余额表（标准化）",
        "path": "data/trial_balance.json",
        "fields": _fields(
            ("metadata.会计期间", "str", True),
            ("metadata.科目数", "num", True),
            ("metadata.有余额科目数", "num", True),
            ("metadata.借贷平衡", "bool", True),
            ("metadata.生成时间", "str", True),
            ("rows", "list", True),
        ),
        "item_fields": _fields(
            ("科目编码", "str", True),
            ("科目名称", "str", True),
            ("方向", "str", False),
            ("年初余额_借方", "num", False),
            ("年初余额_贷方", "num", False),
            ("本期借方", "num", False),
            ("本期贷方", "num", False),
            ("期末余额_借方", "num", False),
            ("期末余额_贷方", "num", False),
            ("审计调整借方", "num", False),
            ("审计调整贷方", "num", False),
            ("审定余额_借方", "num", False),
            ("审定余额_贷方", "num", False),
        ),
    },
    # ---------------------------------------------------------------- Schema 2
    "journal_entries": {
        "title": "序时账（标准化）",
        "path": "data/journal_entries.jsonl",
        "fields": _fields(
            ("凭证日期", "str", True),
            ("凭证号", "str", True),
            ("科目编码", "str", True),
            ("科目名称", "str", True),
        ),
        "item_fields": _fields(
            ("凭证类型", "str", False),
            ("摘要", "str", False),
            ("借方金额", "num", False),
            ("贷方金额", "num", False),
            ("辅助核算_客户", "str", False),
            ("辅助核算_供应商", "str", False),
            ("辅助核算_部门", "str", False),
            ("辅助核算_项目", "str", False),
        ),
    },
    # ---------------------------------------------------------------- Schema 3
    "adjustments": {
        "title": "审计调整汇总（Z6）",
        "path": "data/Z6_adjustments.json",
        "fields": _fields(
            ("adjustments", "list", True),
            ("checks.借方合计", "num", True),
            ("checks.贷方合计", "num", True),
            ("checks.借贷平衡", "bool", True),
            ("metadata.总调整条数", "num", True),
        ),
        "item_fields": _fields(
            ("序号", "num", False),
            ("调整编号", "str", False),
            ("调整科目", "str", False),
            ("科目编码", "str", False),
            ("索引号", "str", False),
            ("借方调整", "num", False),
            ("贷方调整", "num", False),
            ("调整类型", "str", False),
            ("来源循环", "str", False),
            ("用户确认", "bool", False),
            ("备注", "str", False),
        ),
    },
    # ---------------------------------------------------------------- Schema 4
    "audited_schedule": {
        "title": "审定表",
        "path": "working_papers/{索引号}_{科目名称}审定表.json",
        "fields": _fields(
            ("header.科目编码", "str", True),
            ("header.科目名称", "str", True),
            ("balances.期末未审余额", "num", True),
            ("balances.审定数", "num", True),
            ("auditConclusion.结论类型", "str", False),
        ),
        "item_fields": _fields(),
    },
    # ---------------------------------------------------------------- Schema 6
    "audit_conclusion": {
        "title": "审计结论",
        "path": "conclusions.jsonl",
        "fields": _fields(
            ("索引号", "str", True),
            ("底稿名称", "str", False),
            ("conclusionType", "str", True),
            ("auditOpinion", "str", True),
            ("status", "str", False),
            ("preparer", "str", False),
            ("preparedAt", "str", False),
            ("reviewer", "str", False),
            ("reviewedAt", "str", False),
            ("limitations", "list", False),
        ),
        "item_fields": _fields(),
    },
    # ---------------------------------------------------------------- Schema 7
    "session_state": {
        "title": "会话状态",
        "path": "session_state.json",
        "fields": _fields(
            ("schemaVersion", "str", True),
            ("projectInfo.entityName", "str", True),
            ("projectInfo.auditYear", "str", True),
            ("projectInfo.tbStandardized", "bool", True),
            ("materiality.PM", "num", False),
            ("materiality.TE", "num", False),
            ("chapterStatus", "dict", False),
            ("lastUpdated", "str", True),
        ),
        "item_fields": _fields(),
    },
}

#: ``manifest.json`` 的必需字段（结构类，英文驼峰）。
MANIFEST_FIELDS: tuple[_F, ...] = _fields(
    ("schemaVersion", "str", True),
    ("generator", "str", True),
    ("source", "str", True),
    ("fingerprint", "str", True),
    ("generatedAt", "str", True),
    ("files", "list", True),
    ("counts", "dict", True),
    ("checks", "dict", True),
)


def field_of(kind: str) -> tuple[_F, ...]:
    """取某个 Schema 的字段定义（未知 kind 抛 KeyError）。"""
    return tuple(SCHEMAS[kind]["fields"])  # type: ignore[arg-type]
