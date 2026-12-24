"""窗体控件映射（SPEC F-10）。

数据源：``workbench/rules/ecpa_re/control_map.json``。

反解公式（E12）：``实例偏移 = 760 + index × 4``
→ ``index = (偏移 − 760) / 4``，用于把 ``VCallAd`` 的操作数还原为控件名。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional

from . import artifacts

logger = logging.getLogger(__name__)

CONTROL_BASE = 760


@dataclass(frozen=True, slots=True)
class ControlInfo:
    """一个控件。"""

    form: str
    name: str
    index: int = -1
    offset: str = ""  # 小写十六进制，不带 0x

    def as_dict(self) -> dict:
        return {"form": self.form, "name": self.name, "index": self.index, "offset": self.offset}


class _Index:
    _forms: Optional[dict[str, list[ControlInfo]]] = None
    _by_offset: Optional[dict[tuple[str, str], ControlInfo]] = None

    @classmethod
    def get(cls) -> tuple[dict[str, list[ControlInfo]], dict[tuple[str, str], ControlInfo]]:
        if cls._forms is None:
            payload = artifacts.load_json("control_map.json", {}) or {}
            forms: dict[str, list[ControlInfo]] = {}
            by_offset: dict[tuple[str, str], ControlInfo] = {}
            for form, entries in (payload.get("forms") or {}).items():
                items: list[ControlInfo] = []
                for row in entries or []:
                    name = str(row.get("name") or "").strip()
                    if not name:
                        continue
                    try:
                        index = int(row.get("index", -1))
                    except (TypeError, ValueError):
                        index = -1
                    offset = str(row.get("offset") or "").strip().lower()
                    if not offset and index >= 0:
                        offset = format(CONTROL_BASE + index * 4, "x")
                    info = ControlInfo(form=form, name=name, index=index, offset=offset)
                    items.append(info)
                    if offset:
                        by_offset[(form.casefold(), offset)] = info
                items.sort(key=lambda x: (x.index, x.name))
                if items:
                    forms[form] = items
            cls._forms = forms
            cls._by_offset = by_offset
            if not forms:
                logger.warning("[ecpa_semantics] 控件映射为空（数据包缺失或损坏）")
        return cls._forms, cls._by_offset


def forms() -> list[str]:
    """有真实控件的窗体名（按控件数降序）。"""
    table, _ = _Index.get()
    return sorted(table, key=lambda f: (-len(table[f]), f))


def by_form(form: str) -> list[ControlInfo]:
    """某窗体的全部控件（按 index 升序）。"""
    return list(_Index.get()[0].get(str(form or ""), []))


def by_offset(form: str, offset) -> Optional[ControlInfo]:
    """按 (窗体, 实例偏移) 精确查控件；偏移接受 int 或十六进制字符串。"""
    text = str(offset or "").strip().lower()
    if text.startswith("0x"):
        text = text[2:]
    if text and _is_int(text):
        text = format(int(text, 10), "x")
    return _Index.get()[1].get((str(form or "").casefold(), text))


def _is_int(text: str) -> bool:
    return text.isdigit()


def describe(form: str) -> dict:
    """某窗体的控件清单（供 API）。"""
    items = by_form(form)
    return {
        "form": form,
        "count": len(items),
        "items": [c.as_dict() for c in items],
    }


def stats() -> dict:
    table, _ = _Index.get()
    return {
        "forms": len(table),
        "controls": sum(len(v) for v in table.values()),
    }


def find(name: str, *, form: str = "") -> list[ControlInfo]:
    """按控件名检索（可限定窗体）。"""
    needle = str(name or "").strip().casefold()
    if not needle:
        return []
    table, _ = _Index.get()
    pool = [table[form]] if form and form in table else list(table.values())
    out: list[ControlInfo] = []
    for bucket in pool:
        for ctl in bucket:
            if needle in ctl.name.casefold():
                out.append(ctl)
    out.sort(key=lambda x: (x.form, x.index))
    return out
