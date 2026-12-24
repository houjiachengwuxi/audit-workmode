# -*- coding: utf-8 -*-
"""底稿层取数视图（批次 2）：``WorkpaperView`` 与 ``MXBData`` 的数据底座。

背景
----
eCPA CheckFormula 的「报表↔附注」勾稽规则形如
``BBQCA(货币资金) = MXBData("货币资金","期初余额")``：左半边报表侧
（``BBQC/BBQM/BBQCA/BBQMA``）已实现，右半边底稿区域取数 ``MXBData`` 缺失。
本模块把 **底稿命名区域表**（``WorkPaperDataName``）、**底稿明细外部表**（``K_*.jsonl``）
与 **.exl 导出资产**（兜底）封装为 :class:`WorkpaperView`，供 ``MXBData`` 与批次 3 的
通用 handler 直接调用。

两个必避陷阱（见 ``docs/handover-rules-activation.md`` §三）
-----------------------------------------------------------
1. **``raw.WorkPaperID`` 不可用**：规则里的 ``WorkPaperID`` 是模板库编号，在项目账套
   ``Workpaper`` 表中常常不存在。故本视图**不接收也不使用**该字段，一律用
   ``MXBData`` 的第一个参数（科目名）+ 项目底稿命名规律（``<科目>明细表``）定位。
2. **模糊匹配会误配**：只用「名称包含」匹配会把 ``货币资金/期末余额`` 误配到
   银行存款审定表（124,471.18），而正确合计是 125,126.76。故本视图
   **取值仅用两档匹配**：① ``sName == "<科目>明细表"``（精确）② ``AuditItem == 科目
   且 sName 含"明细表"``；名称包含档仅作诊断，**绝不用于取值**。每次取值都与报表侧
   交叉校验，差异 > :data:`TOL` 时在 provenance 里标 ``suspect=true`` 并给出两侧数值，
   **不得静默采用**。

取值语义
--------
- :meth:`region_value` 命中返回 ``(float, provenance)``；**未命中返回 ``(None, provenance)``**
  （不返回 0、不抛异常——0 是合法数据值，混淆会制造假结论）。
- 别名包 ``workbench/rules/item_alias.json``（批次 1 产出，可能尚未生成）用于把旧准则
  科目名（``待摊费用``）与区域名变体（``期初余额-净额``）归一到项目实际名；**文件缺失时
  按原样匹配并在 provenance 标注 ``alias=off``**，不把别名写死进代码。
- :meth:`detail_total` 三级回退：``WorkPaperDataName`` 区域 → ``K_`` 明细表合计行 →
  ``.exl`` 导出资产（兜底，非合计不入值）。
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Optional

import pandas as pd

logger = logging.getLogger(__name__)

__all__ = ["WorkpaperView", "TOL"]

# 与勾稽引擎数值容差一致
TOL = 0.01

# 别名包路径（规则资产，可能尚未生成）
ALIAS_PATH: Path = Path(__file__).resolve().parents[1] / "rules" / "item_alias.json"

# .exl 底稿导出资产（只读兜底源）：03_workbench 的上级仓库中 02_extracted
EXL_DATA_PATH: Path = (
    Path(__file__).resolve().parents[3] / "corpus/02_extracted" / "huatai" / "workpapers-data.json"
)

_NUM_RE = re.compile(r"^-?\d+(?:\.\d+)?$")

# 华泰「明细表DATA」外部表合计行列约定：第4列=期初余额、第11列=期末未审、第20列=期末审定/合计
# （据华泰实测列值与 TrialBalance 逐项核对，见模块 docstring；非通用模板约定）
_K_TOTAL_COLUMN: dict[tuple[str, bool], str] = {
    ("期初", False): "第4列",
    ("期初", True): "第4列",
    ("期末", False): "第11列",
    ("期末", True): "第20列",
}


def _text(value: Any) -> str:
    """None 安全取字符串并去空白。"""
    if value is None:
        return ""
    return str(value).strip()


def _to_float(value: Any) -> Optional[float]:
    """把底稿区域原值解析为 float；空串/非数值（如纯文本说明）返回 None。"""
    text = _text(value).replace(",", "").replace("，", "")
    if not text or not _NUM_RE.match(text):
        return None
    try:
        return float(text)
    except ValueError:  # pragma: no cover - 防御性
        return None


class WorkpaperView:
    """底稿取数视图：底稿注册表 + 命名区域表 + 底稿明细外部表 + 报表侧交叉校验。

    用 :meth:`from_ledger` 构建；数据源全部来自只读账套（``LedgerData``）。
    """

    def __init__(
        self,
        workpapers: Any = None,
        regions: Any = None,
        trial_balance: Any = None,
        source: str = "",
        alias: Optional[dict] = None,
        alias_path: Optional[str | Path] = None,
        extras: Optional[dict] = None,
        workpaper_data: Any = None,
    ) -> None:
        self.source = str(source or "")
        self._alias = alias if alias is not None else self._load_alias(alias_path)
        self._wps = self._build_workpapers(workpapers)
        self._by_id = {w["id"]: w for w in self._wps}
        self._regions = self._build_regions(regions)
        self._tb_rows = self._build_tb(trial_balance)
        #: 附加实体（``.eadt`` 直连时由 loader 注入）：``ExternalTable`` 注册与
        #: ``K_`` 明细表都在这里，使「K_ 合计」回退在 **.eadt 入口**下同样可用
        #: （此前只支持"导出成 JSONL 目录"的入口）。
        self._extras: dict = extras if isinstance(extras, dict) else {}
        #: ``AuditItemRelation``（审计项目↔科目）反查表：``科目名 -> {审计项目名}``。
        #: 模板库口径规则用**科目名**（``MXBData("银行存款","期末余额")``），而底稿的
        #: ``AuditItem`` 常是**上位审计项目**（``货币资金``）——靠本表把两者接起来。
        self._account_audit: dict[str, set[str]] = self._build_account_audit_map(self._extras)
        #: 底稿单元格：``{WorkPaperID: {Row: [(Col, vData), ...]}}``（供 ``MXBData`` 第三参“行号”）
        self._cells: dict[int, dict[int, list[tuple[int, Any]]]] = self._build_cells(workpaper_data)
        self._k_cache: dict[str, list[dict]] = {}
        self._external_tables: Optional[dict[int, list[str]]] = None
        self._exl_cache: Optional[list[dict]] = None

    # ------------------------------------------------------------------
    # 构建
    # ------------------------------------------------------------------
    @classmethod
    def from_ledger(cls, ledger: Any, alias_path: Optional[str | Path] = None) -> "WorkpaperView":
        """从 :class:`~workbench.data.models.LedgerData` 构建底稿取数视图。"""
        return cls(
            workpapers=getattr(ledger, "workpapers", None),
            regions=getattr(ledger, "workpaper_data_names", None),
            trial_balance=getattr(ledger, "trial_balance", None),
            source=getattr(ledger, "source", "") or "",
            alias_path=alias_path,
            extras=getattr(ledger, "extras", None),
            workpaper_data=getattr(ledger, "workpaper_data", None),
        )

    @staticmethod
    def _load_alias(path: Optional[str | Path] = None) -> dict:
        """加载别名包（``item_alias.json``）；不存在/损坏时降级为"按原样匹配"。"""
        target = Path(path) if path is not None else ALIAS_PATH
        disabled = {"account_alias": {}, "region_alias": {}, "enabled": False, "source": str(target)}
        try:
            if not target.is_file():
                return disabled
            payload = json.loads(target.read_text(encoding="utf-8"))
            return {
                "account_alias": {
                    _text(k): _text(v)
                    for k, v in (payload.get("account_alias") or {}).items()
                    if _text(k) and _text(v)
                },
                "region_alias": {
                    _text(k): _text(v)
                    for k, v in (payload.get("region_alias") or {}).items()
                    if _text(k) and _text(v)
                },
                "enabled": True,
                "source": str(target),
            }
        except Exception as exc:  # pragma: no cover - 防御性
            logger.warning("[WorkpaperView] 别名包加载失败，按原样匹配：%s", exc)
            return disabled

    def _build_workpapers(self, workpapers: Any) -> list[dict]:
        rows: list[dict] = []
        if workpapers is None or len(workpapers) == 0:
            return rows
        for _, row in workpapers.iterrows():
            wid = row.get("ID")
            if wid is None:
                continue
            try:
                wid = int(wid)
            except (TypeError, ValueError):
                continue
            rows.append(
                {
                    "id": wid,
                    "name": _text(row.get("sName")),
                    "audit_item": _text(row.get("AuditItem")),
                    "folder": _text(row.get("Folder")),
                }
            )
        return rows

    def _build_regions(self, regions: Any) -> dict[int, dict[str, Any]]:
        out: dict[int, dict[str, Any]] = {}
        if regions is None or len(regions) == 0:
            return out
        for _, row in regions.iterrows():
            wid = row.get("WorkPaperID")
            if wid is None:
                continue
            try:
                wid = int(wid)
            except (TypeError, ValueError):
                continue
            out.setdefault(wid, {})[_text(row.get("RegionName"))] = row.get("vData")
        return out

    def _build_tb(self, trial_balance: Any) -> list[dict]:
        if trial_balance is None or len(trial_balance) == 0:
            return []
        return [row.to_dict() for _, row in trial_balance.iterrows()]

    @staticmethod
    def _build_account_audit_map(extras: dict) -> dict[str, set[str]]:
        """由底稿库 ``AuditItemRelation``（审计项目↔科目）构建 ``科目名 -> {审计项目名}``。

        表缺失或列不符时返回空表（**降级为"无间接路径"，不报错**——该表并非所有底稿库都有）。
        """
        out: dict[str, set[str]] = {}
        frame = extras.get("edt::AuditItemRelation")
        if not isinstance(frame, pd.DataFrame) or frame.empty:
            return out
        if not {"AuditItemName", "AccountName"} <= set(frame.columns):
            return out
        for rec in frame.to_dict("records"):
            account = _text(rec.get("AccountName"))
            audit_item = _text(rec.get("AuditItemName"))
            if account and audit_item:
                out.setdefault(account, set()).add(audit_item)
        return out

    @staticmethod
    def _build_cells(data: Any) -> dict[int, dict[int, list[tuple[int, Any]]]]:
        """由 ``WorkPaperData`` 构建 ``{WorkPaperID: {Row: [(Col, vData), ...]}}``（按列排序）。

        ``MXBData`` 第三参是**行号**（母本签名 ``MXBData(科目, 区域[, 行号])``）：当底稿只有
        单元格、没有命名区域时（实测 ``坏账准备明细表`` ID 646 即是此形态），按行号定位。
        """
        out: dict[int, dict[int, list[tuple[int, Any]]]] = {}
        if data is None or len(data) == 0:
            return out
        if not {"WorkPaperID", "Row", "vData"} <= set(getattr(data, "columns", [])):
            return out
        for rec in data.to_dict("records"):
            try:
                wid, row = int(rec["WorkPaperID"]), int(rec["Row"])
            except (TypeError, ValueError):
                continue
            try:
                col = int(rec.get("Col"))
            except (TypeError, ValueError):
                col = 0
            out.setdefault(wid, {}).setdefault(row, []).append((col, rec.get("vData")))
        for rows in out.values():
            for cells in rows.values():
                cells.sort(key=lambda pair: pair[0])
        return out

    def _cell_row_value(self, item: str, row_index: int) -> tuple[Optional[float], dict]:
        """按**行号**读底稿单元格数值（``MXBData`` 第三参语义）。

        安全约定：只在**该行恰有一个数值单元格**时取值；出现多个数值单元格说明列语义不明
        （如"期初/期末"两列并存），此时返回 ``None`` 并写明原因，**不猜列**。
        """
        prov: dict[str, Any] = {
            "level": "cell_row", "found": False, "value": None, "row": row_index,
            "candidates": self.resolve_workpaper(item), "alias": self.alias_state,
            "wpid": None, "wpname": None, "via": None, "raw_cells": [],
        }
        for cand in self.resolve_workpaper(item):
            if cand["tier"] > 2:
                continue
            cells = self._cells.get(cand["id"], {}).get(row_index, [])
            if not cells:
                continue
            numbers = [n for n in (_to_float(value) for _col, value in cells) if n is not None]
            prov.update({"wpid": cand["id"], "wpname": cand["name"], "raw_cells":
                         [_text(value) for _col, value in cells]})
            if len(numbers) == 1:
                prov.update({"found": True, "value": numbers[0], "via": "cell-row"})
                return numbers[0], prov
            if len(numbers) > 1:
                prov["note"] = (f"底稿 {cand['name']}(ID {cand['id']}) 第 {row_index} 行有 "
                                f"{len(numbers)} 个数值单元格，列语义不明，不猜")
                return None, prov
        if not prov["wpid"]:
            prov["note"] = f"未找到能按行号定位的底稿（科目 {item!r}）"
        else:
            prov["note"] = (f"底稿 {prov['wpname']}(ID {prov['wpid']}) 第 {row_index} 行"
                            "无数值单元格（模板未填列）")
        return None, prov

    # ------------------------------------------------------------------
    # 属性
    # ------------------------------------------------------------------
    @property
    def alias_state(self) -> str:
        """别名是否生效（'on' / 'off'）。"""
        return "on" if self._alias.get("enabled") else "off"

    # ------------------------------------------------------------------
    # 只读视图（供底稿详情端点使用；不改内部结构）
    # ------------------------------------------------------------------
    def regions_of(self, workpaper_id: int) -> dict[str, Any]:
        """返回指定底稿的命名区域 ``{RegionName: vData}``；无则 ``{}``。"""
        try:
            wid = int(workpaper_id)
        except (TypeError, ValueError):
            return {}
        return dict(self._regions.get(wid, {}))

    def cells_of(self, workpaper_id: int) -> dict[int, list[tuple[int, Any]]]:
        """返回指定底稿的单元格 ``{Row: [(Col, vData), ...]}``；无则 ``{}``。

        行内单元格已按 ``Col`` 升序（构建时排序），调用方可直接遍历。
        """
        try:
            wid = int(workpaper_id)
        except (TypeError, ValueError):
            return {}
        return {row: list(cells) for row, cells in self._cells.get(wid, {}).items()}

    # ------------------------------------------------------------------
    # 科目 / 区域名归一
    # ------------------------------------------------------------------
    def _resolve_item(self, item: Any) -> tuple[str, bool]:
        name = _text(item)
        mapped = self._alias["account_alias"].get(name)
        return (mapped, True) if mapped else (name, False)

    def _resolve_region(self, region: Any) -> tuple[str, bool]:
        name = _text(region)
        mapped = self._alias["region_alias"].get(name)
        return (mapped, True) if mapped else (name, False)

    # ------------------------------------------------------------------
    # 底稿定位（精确名优先，禁模糊直取）
    # ------------------------------------------------------------------
    def resolve_workpaper(self, item: str) -> list[dict]:
        """按科目/项目名定位项目底稿，返回 ``[{"id","name","via","tier"}]``。

        优先级：⓪ ``sName == 给定名``（``sname-exact``，**现场规则口径**）>
        ① ``sName == "<科目>明细表"``（``name-exact``）>
        ② ``AuditItem == 科目 且 sName 含"明细表"``（``audititem``）>
        ②b 经 ``AuditItemRelation``（**科目名 → 审计项目名**）间接命中同一判据
        （``auditrelation``；顺序在 ② 之后，故不改变既有命中）>
        ③ 名称包含科目名（``name-contains``，**仅供诊断，取值不采用**）。

        ⓪ 的由来：**项目实际规则**（底稿库 ``CheckFormula``）里 ``MXBData`` 的首参
        常常直接就是**底稿名**（如 ``MXBData("应付职工薪酬审定表","期末未审数")``），
        而模板库口径给的是**科目名**（``MXBData("应收账款","期初余额-净额")``）。
        只按"<科目>明细表"匹配会让现场口径的规则全部取数失败。

        ②b 的由来：模板库口径的科目名与底稿 ``AuditItem`` **粒度不同**——
        ``银行存款`` 归入审计项目 ``货币资金``，直接比 ``AuditItem == 银行存款`` 必失配。
        接 ``AuditItemRelation``（存量表）后即可沿「科目 → 审计项目 → 底稿」间接命中。
        """
        name, _ = self._resolve_item(item)
        candidates: list[dict] = []
        seen: set[int] = set()

        if name:
            for w in self._wps:  # ⓪ sName 精确等于给定名（现场规则口径）
                if w["name"] == name:
                    candidates.append({"id": w["id"], "name": w["name"], "via": "sname-exact", "tier": 0})
                    seen.add(w["id"])
            target = f"{name}明细表"
            for w in self._wps:  # ① 精确名
                if w["id"] not in seen and w["name"] == target:
                    candidates.append({"id": w["id"], "name": w["name"], "via": "name-exact", "tier": 1})
                    seen.add(w["id"])
            for w in self._wps:  # ② AuditItem + 明细表
                if w["id"] in seen or "明细表" not in w["name"]:
                    continue
                if w["audit_item"] == name:
                    candidates.append({"id": w["id"], "name": w["name"], "via": "audititem", "tier": 2})
                    seen.add(w["id"])
            audit_keys = self._account_audit.get(name, set())  # ②b 科目 → 审计项目（存量表）
            if audit_keys:
                for w in self._wps:
                    if w["id"] in seen or "明细表" not in w["name"]:
                        continue
                    if w["audit_item"] in audit_keys:
                        candidates.append({"id": w["id"], "name": w["name"],
                                           "via": "auditrelation", "tier": 2})
                        seen.add(w["id"])
            for w in self._wps:  # ③ 名称包含（诊断用）
                if w["id"] in seen:
                    continue
                if name in w["name"]:
                    candidates.append({"id": w["id"], "name": w["name"], "via": "name-contains", "tier": 3})
                    seen.add(w["id"])
        return candidates

    # ------------------------------------------------------------------
    # 区域取值（含报表侧交叉校验）
    # ------------------------------------------------------------------
    def _report_column(self, region_name: str) -> Optional[str]:
        """由区域名推断 TrialBalance 交叉校验列；无法判定返回 None。"""
        name = _text(region_name)
        family: Optional[str] = None
        if name.startswith("上") or "期初" in name or "年初" in name:
            family = "QC"
        elif "期末" in name or "本期" in name or "年末" in name:
            family = "QM"
        if family is None:
            return None
        return family + "Adjusted" if "审定" in name else family

    def _find_tb(self, name: str) -> Optional[dict]:
        if not name or not self._tb_rows:
            return None
        matches = []
        for row in self._tb_rows:
            if _text(row.get("ReportItemName")) == name or _text(row.get("Item")) == name:
                matches.append(row)
        if not matches:
            return None
        matches.sort(key=lambda r: int(r.get("TypeID") or 0))
        return matches[0]

    def _report_reference(self, item_name: str, region_name: str, raw_item: str) -> dict:
        """报表侧基准值（供交叉校验）：``{report_item, report_column, report_value}``。"""
        column = self._report_column(region_name)
        base = {"report_item": None, "report_column": column, "report_value": None}
        if column is None:
            return base
        for key in (item_name, _text(raw_item)):
            row = self._find_tb(key)
            if row is not None and column in row:
                return {"report_item": key, "report_column": column, "report_value": _to_float(row.get(column))}
        return base

    def _locate(self, item: str, region: str, row: Optional[int] = None) -> tuple[Optional[Any], dict]:
        """定位底稿区域原值；返回 ``(raw, provenance)``。raw 为原值为 None 表示未命中。

        ``row`` 非空时（``MXBData`` 第三参）：命名区域未命中后，按**行号**读单元格数值。
        """
        item_name, item_aliased = self._resolve_item(item)
        region_name, region_aliased = self._resolve_region(region)
        raw_region = _text(region)
        candidates = self.resolve_workpaper(item)

        prov: dict[str, Any] = {
            "item": _text(item),
            "item_resolved": item_name,
            "item_aliased": item_aliased,
            "region": raw_region,
            "region_resolved": region_name,
            "region_aliased": region_aliased,
            "alias": self.alias_state,
            "candidates": candidates,
            "wpid": None,
            "wpname": None,
            "via": None,
            "key": None,
            "raw": None,
            "value": None,
            "found": False,
            "report_item": None,
            "report_column": None,
            "report_value": None,
            "diff": None,
            "suspect": False,
            "note": "",
        }
        prov.update(self._report_reference(item_name, region_name, item))

        exact = next((c for c in candidates if c["tier"] <= 1), None)
        for cand in candidates:
            if cand["tier"] > 2:  # 模糊匹配一律不用于取值（陷阱 2）
                continue
            region_map = self._regions.get(cand["id"], {})
            key = None
            raw = None
            if region_name in region_map:
                key, raw = region_name, region_map[region_name]
            elif region_aliased and raw_region in region_map:
                key, raw = raw_region, region_map[raw_region]
            if key is None:
                continue
            prov.update({"wpid": cand["id"], "wpname": cand["name"], "via": cand["via"],
                         "key": key, "raw": raw, "found": True})
            return raw, prov

        # 未命中：精确命中底稿可能缺该区域 → 显式报告，不静默采用模糊底稿
        if row is not None:
            cell_value, cell_prov = self._cell_row_value(item, row)
            prov.update({"cell_row": row, "via": cell_prov.get("via"),
                         "wpid": cell_prov.get("wpid"), "wpname": cell_prov.get("wpname"),
                         "raw_cells": cell_prov.get("raw_cells") or []})
            if cell_value is not None:
                prov.update({"found": True, "raw": cell_value, "key": f"行{row}"})
                return cell_value, prov
            prov["note"] = cell_prov.get("note", "")
            prov["found"] = False
            if prov["report_value"] is not None:
                prov["suspect"] = True
            return None, prov
        prov["note"] = self._miss_note(item_name, region_name, exact, prov)
        if prov["report_value"] is not None:
            prov["suspect"] = True
        return None, prov

    @staticmethod
    def _miss_note(item_name: str, region_name: str, exact: Optional[dict], prov: dict) -> str:
        where = f"精确底稿 {exact['name']}(ID {exact['id']})" if exact else f"科目 '{item_name}' 无可信底稿"
        note = f"未命中：{where} 无区域 '{region_name}'"
        if prov.get("report_value") is not None:
            note += (
                f"；报表侧 {prov['report_item']}.{prov['report_column']}={prov['report_value']} 为参考；"
                "未采用名称包含档底稿（避免误配）"
            )
        return note

    def region_value(self, item: str, region: str, row: Optional[int] = None) -> tuple[Optional[float], dict]:
        """取底稿命名区域的数值。返回 ``(值, provenance)``；未命中返回 ``(None, provenance)``。

        - 科目名经 ``account_alias`` 归一、区域名经 ``region_alias`` 归一；
        - 取值仅用精确名 / AuditItem+明细表两档（禁模糊直取）；
        - ``row`` 非空（``MXBData`` 第三参）时，命名区域未命中后**按行号**读单元格数值；
        - 与 TrialBalance 报表侧交叉校验，差异 > :data:`TOL` 标 ``suspect=true`` 并给出两侧数值。
        """
        raw, prov = self._locate(item, region, row=row)
        if raw is None:
            return None, prov
        value = _to_float(raw)
        prov["value"] = value
        if value is None:
            prov["note"] = f"区域 '{prov['key']}' 存在但值非数值（raw={_text(raw)!r}）"
            return None, prov
        if prov["report_value"] is not None:
            diff = round(value - prov["report_value"], 10)
            prov["diff"] = diff
            if abs(diff) > TOL:
                prov["suspect"] = True
                prov["note"] = (
                    f"底稿 {prov['wpname']}(ID {prov['wpid']}) 区域 '{prov['key']}'={value} 与报表侧 "
                    f"{prov['report_item']}.{prov['report_column']}={prov['report_value']} "
                    f"差 {diff}（> 容差 {TOL}），已标记 suspect，需人工确认"
                )
        return value, prov

    def region_text(self, item: str, region: str, row: Optional[int] = None) -> tuple[Optional[str], dict]:
        """取底稿命名区域的原始文本（供 ``MXBDataText``）。未命中返回 ``(None, provenance)``。"""
        raw, prov = self._locate(item, region, row=row)
        if raw is None:
            return None, prov
        return _text(raw), prov

    # ------------------------------------------------------------------
    # 底稿明细合计（三级回退）
    # ------------------------------------------------------------------
    @staticmethod
    def _period_family(period: str) -> Optional[str]:
        """期间标签归一：期末族 / 期初族 / None（当作区域名）。"""
        name = _text(period)
        if any(k in name for k in ("期末", "本期", "年末")):
            return "期末"
        if any(k in name for k in ("期初", "上期", "年初", "上年")):
            return "期初"
        return None

    def _detail_region_names(self, period: str, adjusted: bool) -> list[str]:
        """把 (期间, 是否审定) 映射为候选区域名（保持顺序、去重）。"""
        family = self._period_family(period)
        if family == "期末":
            names = (["期末审定数", "期末余额"] if adjusted else ["期末未审数", "期末余额"])
        elif family == "期初":
            names = (["期初审定数", "期初余额", "上期末审定数"] if adjusted
                     else ["期初未审数", "期初余额", "上期末审定数"])
        else:
            names = [_text(period)]
        out: list[str] = []
        for n in names:
            if n and n not in out:
                out.append(n)
        return out

    def detail_total(self, item: str, period: str, adjusted: bool) -> tuple[Optional[float], dict]:
        """底稿明细合计三级回退：``WorkPaperDataName`` → ``K_`` 合计行 → ``.exl`` 资产。

        任一级命中即返回 ``(值, provenance)``；全部未命中返回 ``(None, provenance)``。
        第二级读 ``K_<wpid>_明细表DATA.jsonl`` 的 ``合  计``/``小  计`` 行（列约定见模块头）。
        """
        attempted: list[dict] = []
        for region_name in self._detail_region_names(period, adjusted):
            value, prov = self.region_value(item, region_name)
            attempted.append({"level": "workpaper_data_name", "region": region_name,
                              "found": value is not None})
            if value is not None:
                prov["level"] = "workpaper_data_name"
                return value, prov

        value, prov = self._k_table_total(item, period, adjusted)
        attempted.append({"level": "k_table", "found": value is not None})
        if value is not None:
            return value, prov

        value, prov = self._exl_total(item)
        attempted.append({"level": "exl", "found": value is not None})
        if value is not None:
            return value, prov

        item_name, _ = self._resolve_item(item)
        return None, {
            "level": "none",
            "item": _text(item),
            "item_resolved": item_name,
            "period": _text(period),
            "adjusted": bool(adjusted),
            "found": False,
            "value": None,
            "attempted": attempted,
            "alias": self.alias_state,
            "note": "三级回退（WorkPaperDataName / K_ 合计 / .exl）均未取得数值",
        }

    # ---- 第 2 级：K_ 明细表合计行 ----
    def _external_table_map(self) -> dict[int, list[str]]:
        if self._external_tables is not None:
            return self._external_tables
        mapping: dict[int, list[str]] = {}
        try:
            path = Path(self.source) / "ExternalTable.jsonl"
            if path.is_file():
                with path.open("r", encoding="utf-8") as handle:
                    for line in handle:
                        line = line.strip()
                        if not line:
                            continue
                        rec = json.loads(line)
                        wid, tname = rec.get("WorkpaperID"), _text(rec.get("TableName"))
                        if wid is None or not tname:
                            continue
                        mapping.setdefault(int(wid), []).append(tname)
        except Exception as exc:  # pragma: no cover - 防御性
            logger.warning("[WorkpaperView] ExternalTable 读取失败：%s", exc)
        if not mapping:  # 回退：.eadt 直连时表在 extras 里
            frame = self._extras.get("wp_external_tables")
            if isinstance(frame, pd.DataFrame) and {"WorkpaperID", "TableName"} <= set(frame.columns):
                for rec in frame.to_dict("records"):
                    wid, tname = rec.get("WorkpaperID"), _text(rec.get("TableName"))
                    if wid is None or not tname:
                        continue
                    try:
                        mapping.setdefault(int(wid), []).append(tname)
                    except (TypeError, ValueError):
                        continue
        self._external_tables = mapping
        return mapping

    def _read_k_file(self, filename: str) -> list[dict]:
        if filename in self._k_cache:
            return self._k_cache[filename]
        rows: list[dict] = []
        try:
            path = Path(self.source) / filename
            if path.is_file():
                with path.open("r", encoding="utf-8") as handle:
                    for line in handle:
                        line = line.strip()
                        if line:
                            rows.append(json.loads(line))
        except Exception as exc:  # pragma: no cover - 防御性
            logger.warning("[WorkpaperView] 读取 %s 失败：%s", filename, exc)
        if not rows:  # 回退：.eadt 直连时 K_ 表在 extras（键前缀见 loader.K_DETAIL_KEY_PREFIX）
            table = str(filename).removesuffix(".jsonl")
            frame = self._extras.get(f"wp_detail::{table}")
            if isinstance(frame, pd.DataFrame):
                rows = frame.to_dict("records")
        self._k_cache[filename] = rows
        return rows

    def _k_table_total(self, item: str, period: str, adjusted: bool) -> tuple[Optional[float], dict]:
        family = self._period_family(period)
        column = _K_TOTAL_COLUMN.get((family, bool(adjusted)))
        prov: dict[str, Any] = {"level": "k_table", "found": False, "value": None,
                                "candidates": self.resolve_workpaper(item), "alias": self.alias_state,
                                "report_item": None, "report_column": None, "report_value": None,
                                "diff": None, "suspect": False}
        if column is None:
            prov["note"] = f"期间 '{_text(period)}' 无 K_ 合计列约定"
            return None, prov

        for cand in self.resolve_workpaper(item):
            if cand["tier"] > 2:
                continue
            for tname in self._external_table_map().get(cand["id"], []):
                filename = f"K_{cand['id']}_{tname}.jsonl"
                rows = self._read_k_file(filename)
                total_row = self._pick_total_row(rows)
                if total_row is None:
                    continue
                raw = total_row.get(column)
                value = _to_float(raw)
                if value is None:
                    continue
                prov.update({"wpid": cand["id"], "wpname": cand["name"], "file": filename,
                             "row_label": _text(total_row.get("第1列")), "column": column,
                             "raw": raw, "value": value, "found": True})
                self._attach_k_crosscheck(prov, item, period, adjusted, value)
                return value, prov

        prov["note"] = f"未找到 K_ 合计行（科目 '{_text(item)}'，期间 '{_text(period)}'）"
        return None, prov

    @staticmethod
    def _pick_total_row(rows: list[dict]) -> Optional[dict]:
        """在 K_ 明细表中取合计行：优先 ``合  计``，次取 ``小  计``（后者选最后一个）。"""
        for label in ("合计", "小计"):
            hits = [r for r in rows if _text(r.get("第1列")).replace(" ", "") == label]
            if hits:
                return hits[-1]
        return None

    def _attach_k_crosscheck(self, prov: dict, item: str, period: str, adjusted: bool, value: float) -> None:
        item_name, _ = self._resolve_item(item)
        family = self._period_family(period)
        region_name = "期末审定数" if (family == "期末" and adjusted) else (
            "期末余额" if family == "期末" else "期初余额")
        ref = self._report_reference(item_name, region_name, item)
        prov.update({"report_item": ref["report_item"], "report_column": ref["report_column"],
                     "report_value": ref["report_value"]})
        if ref["report_value"] is not None:
            diff = round(value - ref["report_value"], 10)
            prov["diff"] = diff
            if abs(diff) > TOL:
                prov["suspect"] = True
                prov["note"] = (f"K_ 合计 {prov.get('file')} {prov.get('column')}={value} 与报表侧 "
                                f"{ref['report_item']}.{ref['report_column']}={ref['report_value']} "
                                f"差 {diff}（> 容差 {TOL}），已标记 suspect")

    # ---- 第 3 级：.exl 导出资产（兜底）----
    def _exl_entries(self) -> list[dict]:
        if self._exl_cache is not None:
            return self._exl_cache
        entries: list[dict] = []
        try:
            if EXL_DATA_PATH.is_file():
                payload = json.loads(EXL_DATA_PATH.read_text(encoding="utf-8"))
                if isinstance(payload, list):
                    entries = [e for e in payload if isinstance(e, dict)]
        except Exception as exc:  # pragma: no cover - 防御性
            logger.warning("[WorkpaperView] .exl 导出资产读取失败：%s", exc)
        self._exl_cache = entries
        return entries

    def _exl_total(self, item: str) -> tuple[Optional[float], dict]:
        """.exl 兜底：定位候选底稿文件，但**不臆造合计**（单元格金额非合计），返回 None。"""
        item_name, _ = self._resolve_item(item)
        target = f"{item_name}明细表"
        prov: dict[str, Any] = {"level": "exl", "found": False, "value": None,
                                "file": None, "alias": self.alias_state}
        hits = [e for e in self._exl_entries()
                if Path(_text(e.get("file"))).stem == target]
        if not hits:
            hits = [e for e in self._exl_entries()
                    if item_name and target in _text(e.get("file"))]
        if hits:
            prov["file"] = _text(hits[0].get("file"))
            prov["note"] = ".exl 导出仅含单元格金额（非合计），不做臆造取值"
        else:
            prov["note"] = f".exl 导出无 '{target}' 候选底稿"
        return None, prov
