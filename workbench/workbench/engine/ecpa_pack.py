# -*- coding: utf-8 -*-
"""读取 eCPA 模板包规则（离线 JSON），为底稿生成提供**产品级**母版与区域配方。

为什么用 JSON 而不是直接读 ``.eadt``
-----------------------------------
``.eadt`` 是 Jet/ACE 库，且 2026 版还在前 24 字节套了 CFB 头。工作台是纯 Python 进程，
当前依赖树里没有 ``pyodbc`` / ``win32com`` / ``olefile``，直接读会让工作台绑死 Windows + Office 引擎。
因此规则由 ``var/_yn20261201/scripts/export_ecpa_rules.py`` **离线导出**为：
``workbench/rules/ecpa/<pack>.json``（schema ``ecpa-pack/1``）。

这是**数据**不是代码：可版本化、可审计、可在任何平台加载，且导出脚本本身记录了
"从哪个包的哪个库、用什么连接串、多少行"（``meta``）。

与既有 ``wp_templates/base`` 的关系
----------------------------------
* ``wp_templates/base``：自建 22 母版，列角色由我方标注（``columns[].role``）；
* 本模块：eCPA **产品级 1,714 张底稿 + 1,734 条区域配方 + 9,014 条版式指令**，列语义在
  ``eXLWorkPaperGen.RelationSet`` 里（中文名型 752 / 数字型 2）。

两者并存：既有路径不变，本模块提供"按 eCPA 原始配方生成"的能力。

不猜边界
--------
* ``RelationSet`` 数字型右侧是 eCPA 内部字段索引（0–999），**本模块不猜其映射**，
  只登记 ``unresolved``，交由 `ecpa_region` 决定是否可渲染；
* ``eVBCode`` 是 VBA 源码文本，本模块**只返回原文**，不解释执行。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional

__all__ = [
    "PACK_DIR",
    "DEFAULT_PACK",
    "EcpaPackError",
    "EcpaPack",
    "load_pack",
    "list_packs",
]

PACK_DIR = Path(__file__).resolve().parent.parent / "rules" / "ecpa"
DEFAULT_PACK = "2026vip_guoqi"


class EcpaPackError(RuntimeError):
    """规则包缺失 / 结构非法。"""


@dataclass
class EcpaPack:
    """一份 eCPA 模板包的规则快照（只读）。"""

    name: str
    path: Path
    meta: dict[str, Any] = field(default_factory=dict)
    _index: dict[str, dict[str, Any]] = field(default_factory=dict, repr=False)

    # ---- 原始集合 ----------------------------------------------------------
    @property
    def workpapers(self) -> list[dict[str, Any]]:
        return self._index.get("workpapers", [])

    @property
    def regions(self) -> list[dict[str, Any]]:
        return self._index.get("regions", [])

    @property
    def formats(self) -> list[dict[str, Any]]:
        return self._index.get("formats", [])

    @property
    def settings(self) -> dict[str, str]:
        return {str(r.get("SetID", "")): str(r.get("SetValue", "")) for r in self._index.get("settings", [])}

    @property
    def counts(self) -> dict[str, int]:
        return {k: len(v) for k, v in self._index.items() if isinstance(v, list)}

    # ---- 查询 --------------------------------------------------------------
    def workpaper(self, workpaper_id: Any) -> Optional[dict[str, Any]]:
        """按 ``Workpaper.ID`` 取一条（ID 可能是 int / str / "13.0"）。"""
        key = _norm_id(workpaper_id)
        for wp in self.workpapers:
            if _norm_id(wp.get("ID")) == key:
                return wp
        return None

    def regions_for(self, workpaper_id: Any) -> list[dict[str, Any]]:
        key = _norm_id(workpaper_id)
        return [r for r in self.regions if _norm_id(r.get("WorkPaperID")) == key]

    def formats_for(self, workpaper_id: Any) -> list[dict[str, Any]]:
        key = _norm_id(workpaper_id)
        return [f for f in self.formats if _norm_id(f.get("WorkPaperID")) == key]

    def audit_item(self, name: str) -> Optional[dict[str, Any]]:
        target = str(name or "").strip()
        for it in self._index.get("auditItems", []):
            if str(it.get("AuditItemName", "")).strip() == target:
                return it
        return None

    def audit_note(self, audit_item_name: str, account_name: str = "") -> Optional[dict[str, Any]]:
        """审计说明：优先精确到科目，退到事项级。"""
        item = str(audit_item_name or "").strip()
        acct = str(account_name or "").strip()
        best: Optional[dict[str, Any]] = None
        for note in self._index.get("auditNotes", []):
            if str(note.get("AuditItemName", "")).strip() != item:
                continue
            note_acct = str(note.get("AccountName", "")).strip()
            if acct and note_acct == acct:
                return note
            if not note_acct and best is None:
                best = note
        return best

    def subjects_for_item(self, audit_item_name: str) -> list[str]:
        """审计事项 ↔ 会计科目（``AuditItemRelation``）。"""
        item = str(audit_item_name or "").strip()
        return [str(r.get("AccountName", "")).strip()
                for r in self._index.get("itemRelation", [])
                if str(r.get("AuditItemName", "")).strip() == item]

    def trial_balance(self, item_name: str = "", report_item: str = "") -> list[dict[str, Any]]:
        rows = self._index.get("trialBalance", [])
        if item_name:
            return [r for r in rows if str(r.get("AuditItemName", "")).strip() == item_name]
        if report_item:
            return [r for r in rows if str(r.get("ReportItemName", "")).strip() == report_item]
        return list(rows)

    def check_items(self, index_no: str = "") -> list[dict[str, Any]]:
        """审计程序清单（``CheckListItem``），可按底稿 IndexNo 过滤。"""
        rows = self._index.get("checkListItems", [])
        if not index_no:
            return list(rows)
        target = str(index_no).strip()
        return [r for r in rows if str(r.get("IndexNo", "")).strip() == target]

    def summary(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "schema": self.meta.get("schema"),
            "baseDate": self.meta.get("baseDate"),
            "counts": self.counts,
        }


def _norm_id(value: Any) -> str:
    """把 ``13`` / ``"13"`` / ``"13.0"`` 统一成 ``"13"``（底稿ID 在不同入口类型不一）。"""
    text = str(value if value is not None else "").strip()
    if not text:
        return ""
    if text.endswith(".0") and text[:-2].isdigit():
        return text[:-2]
    return text


def list_packs(directory: Path | None = None) -> list[str]:
    base = Path(directory) if directory else PACK_DIR
    if not base.is_dir():
        return []
    return sorted(p.stem for p in base.glob("*.json"))


def load_pack(name: str = DEFAULT_PACK, directory: Path | None = None) -> EcpaPack:
    """加载规则包。``name`` 可传包名或完整路径。"""
    candidate = Path(name)
    path = candidate if candidate.is_file() else (Path(directory or PACK_DIR) / f"{name}.json")
    if not path.is_file():
        available = ", ".join(list_packs(directory)) or "（无）"
        raise EcpaPackError(f"eCPA 规则包不存在：{path}；可用：{available}")
    try:
        with path.open(encoding="utf-8") as handle:
            payload = json.load(handle)
    except json.JSONDecodeError as exc:  # pragma: no cover - 人为损坏
        raise EcpaPackError(f"规则包 JSON 非法：{path}：{exc}") from exc
    if not isinstance(payload, dict):
        raise EcpaPackError(f"规则包顶层必须是对象：{path}")
    schema = str(payload.get("schema", ""))
    if not schema.startswith("ecpa-pack/"):
        raise EcpaPackError(f"规则包 schema 不受支持：{schema or '（空）'}")
    index: dict[str, list[dict[str, Any]]] = {}
    for key, value in payload.items():
        if isinstance(value, list) and value and isinstance(value[0], dict):
            index[key] = value
    meta = {k: v for k, v in payload.items() if not isinstance(v, list)}
    for required in ("workpapers", "regions"):
        if not index.get(required):
            raise EcpaPackError(f"规则包缺少必需集合：{required}")
    return EcpaPack(name=path.stem, path=path, meta=meta, _index=index)