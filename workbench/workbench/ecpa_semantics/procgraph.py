"""过程图谱（SPEC F-09）。

数据源：``workbench/rules/ecpa_re/proc_names.json``。

命名来源两条互不重叠的路径：
- ``kind="member"``：``tObject.aProcTable[k] ↔ aProcNamesArray[k]``
- ``kind="event"``：控件事件表 ``aEventTable`` → 20 字节 thunk → 事件接口第 k 个成员
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional

from . import artifacts

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ProcInfo:
    """一个已命名的过程。"""

    va: int
    name: str
    obj: str
    member: str
    kind: str = "member"  # "member" | "event"
    form: str = ""

    @property
    def va_hex(self) -> str:
        return format(self.va, "#x")

    def as_dict(self) -> dict:
        return {
            "va": self.va,
            "va_hex": self.va_hex,
            "name": self.name,
            "obj": self.obj,
            "member": self.member,
            "kind": self.kind,
            "form": self.form or None,
        }


def _parse_va(value) -> Optional[int]:
    """接受十进制 int / ``"0x..."`` / 十进制字符串。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    text = str(value or "").strip().lower()
    if not text:
        return None
    try:
        return int(text, 16) if text.startswith("0x") else int(text)
    except ValueError:
        return None


class _Index:
    _by_va: Optional[dict[int, ProcInfo]] = None
    _by_obj: Optional[dict[str, list[ProcInfo]]] = None

    @classmethod
    def get(cls) -> tuple[dict[int, ProcInfo], dict[str, list[ProcInfo]]]:
        if cls._by_va is None:
            payload = artifacts.load_json("proc_names.json", {}) or {}
            by_va: dict[int, ProcInfo] = {}
            by_obj: dict[str, list[ProcInfo]] = {}
            for row in payload.get("items", []) or []:
                try:
                    va = int(row.get("va"))
                except (TypeError, ValueError):
                    continue
                info = ProcInfo(
                    va=va,
                    name=str(row.get("name") or ""),
                    obj=str(row.get("obj") or ""),
                    member=str(row.get("member") or ""),
                    kind=str(row.get("kind") or "member"),
                    form=str(row.get("form") or ""),
                )
                by_va[va] = info
                by_obj.setdefault(info.obj, []).append(info)
            for bucket in by_obj.values():
                bucket.sort(key=lambda x: x.va)
            cls._by_va = by_va
            cls._by_obj = by_obj
            if not by_va:
                logger.warning("[ecpa_semantics] 过程名表为空（数据包缺失或损坏）")
        return cls._by_va, cls._by_obj


def lookup(va) -> Optional[ProcInfo]:
    """按 descriptor VA 查询（支持 ``0x...`` 字符串）。"""
    key = _parse_va(va)
    if key is None:
        return None
    return _Index.get()[0].get(key)


def by_name(name: str, *, limit: int = 50) -> list[ProcInfo]:
    """按过程名/成员名做包含匹配（大小写不敏感）。"""
    needle = str(name or "").strip().casefold()
    if not needle:
        return []
    hits = [p for p in _Index.get()[0].values() if needle in p.name.casefold()]
    hits.sort(key=lambda x: x.name)
    return hits[: max(0, int(limit))]


def by_object(obj: str) -> list[ProcInfo]:
    """某对象下的全部已命名过程（升序）。"""
    return list(_Index.get()[1].get(str(obj or ""), []))


def search(query: str = "", *, kind: str = "", limit: int = 400) -> list[ProcInfo]:
    """组合检索：名称/对象/VA 关键字 + 类型过滤。"""
    q = str(query or "").strip().casefold()
    want = str(kind or "").strip()
    items = list(_Index.get()[0].values())
    if want and want != "all":
        items = [p for p in items if p.kind == want]
    if q:
        def _hit(p: ProcInfo) -> bool:
            return (q in p.name.casefold()
                    or q in p.obj.casefold()
                    or q in p.va_hex)

        items = [p for p in items if _hit(p)]
    items.sort(key=lambda x: x.va)
    return items[: max(0, int(limit))]


def stats() -> dict:
    by_va, by_obj = _Index.get()
    events = sum(1 for p in by_va.values() if p.kind == "event")
    return {
        "total": len(by_va),
        "member": len(by_va) - events,
        "event": events,
        "objects": len(by_obj),
    }


def children(name: str) -> list[ProcInfo]:
    """调用图子节点。

    本次**不新增**调用关系提取（SPEC F-09）：``proc_calls.json`` 未生成时
    返回空列表并告警一次。保留接口以支持后续离线补充。
    """
    path = artifacts.data_dir() / "proc_calls.json"
    if not path.exists():
        logger.warning("[ecpa_semantics] 未生成 proc_calls.json，children() 返回空")
        return []
    payload = artifacts.load_json("proc_calls.json", {}) or {}
    edge = payload.get(str(name or "")) or []
    out: list[ProcInfo] = []
    for va in edge:
        info = lookup(va)
        if info is not None:
            out.append(info)
    return out


def describe(va) -> dict:
    """给 UI/API 用的详情（未命中返回 ``{"item": None}``）。"""
    info = lookup(va)
    return {
        "query": {"va": str(va)},
        "item": info.as_dict() if info else None,
        "children": [],
        "stats": stats(),
    }
