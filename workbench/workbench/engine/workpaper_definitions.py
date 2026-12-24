# -*- coding: utf-8 -*-
"""底稿 → ``.exl`` 文件的**确定性映射**与定义态区域/单元格。

映射优先级（严格按序，禁止“包含关键词”模糊绑定）
----------------------------------------------------
1. ``Workpaper.sName`` 与 ``.exl`` 文件名（去扩展名）**精确相等** → ``exact``；
2. 文件名 stem 以 ``sName`` **结尾** → ``suffix``；多候选时**取最短 stem**
   并在 ``reason`` 记录候选（最短 stem 最接近底稿全名，避免配到更长的复合名）；
3. 文件 stem 以 ``Workpaper.IndexNo`` 为前缀且唯一 → ``index``；
4. ``workpaper_template_alias.json`` 的 ``file_aliases[sName].stem`` 精确命中 →
   ``alias``；
5. 其余不映射，由 :func:`definition_for` 返回三源均未命中的原因。

定义态来源
----------
* 当前 ``.exl`` 有命名区域 / 非零数值单元格 → ``source="exl"``；
* 当前 ``.exl`` 无值、``index["version_files"]`` 有最新快照 → ``source="exl-version"``；
* 五文件均无 → ``workpaper_template_alias.json`` 的 ``template_aliases[sName]``：
  - ``kind="base"``：:func:`workbench.engine.wp_generate.load_master` 读取安装库基础母版；
  - ``kind="suite"``：扫描 ``wp_library/suites/*/masters.json`` 按 ``id`` / ``name`` 查找；
  两者都只提供**定义态区域**（``cells=[]``），不提供账套值。

只读边界
--------
本模块只读取 ``.exl`` 目录、安装库母版与规则 JSON，**不写任何文件**。
"""

from __future__ import annotations

import json
import warnings
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping, Optional

from workbench.engine.wp_generate import MasterError, load_master

__all__ = [
    "ALIAS_PATH",
    "load_alias",
    "resolve_workpaper_file",
    "definition_for",
]

#: 受控别名文件
ALIAS_PATH = Path(__file__).resolve().parent.parent / "rules" / "workpaper_template_alias.json"

#: 旧版模板资产（含真实命名区域，用于基础母版无 ``regions`` 时的同名回退）
WP_TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "rules" / "wp_templates"

#: 套件母版目录
SUITES_DIR = Path(__file__).resolve().parent.parent / "rules" / "wp_library" / "suites"

_EMPTY_ALIAS = {
    "schema": "workpaper-alias/1",
    "file_aliases": {},
    "template_aliases": {},
}


def _text(value: Any) -> str:
    if value is None:
        return ""
    try:
        if value != value:  # NaN
            return ""
    except (TypeError, ValueError):
        pass
    return str(value).strip()


def _mapping(workpaper: Any) -> Mapping[str, Any]:
    """``dict`` / ``pandas.Series`` 统一转成映射。"""
    if isinstance(workpaper, Mapping):
        return workpaper
    if hasattr(workpaper, "to_dict"):
        return workpaper.to_dict()
    return {}


def load_alias(path: str | Path | None = None) -> dict[str, Any]:
    """读取受控别名 JSON；缺失/损坏时返回空结构并通过 ``warnings`` 告警。"""
    target = Path(path) if path else ALIAS_PATH
    empty = {
        "schema": _EMPTY_ALIAS["schema"],
        "file_aliases": {},
        "template_aliases": {},
    }
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        warnings.warn(f"底稿模板别名不可用（{target}）：{exc}", RuntimeWarning, stacklevel=2)
        return empty
    if not isinstance(payload, dict):
        warnings.warn(f"底稿模板别名格式非法（{target}）：顶层应为对象", RuntimeWarning, stacklevel=2)
        return empty
    result = dict(payload)
    for key in ("file_aliases", "template_aliases"):
        value = payload.get(key)
        result[key] = value if isinstance(value, dict) else {}
    return result


def _result(stem: str, entry: Mapping[str, Any], rule: str,
            confidence: float, reason: str) -> dict[str, Any]:
    return {
        "stem": stem,
        "path": str(entry.get("path") or ""),
        "match_rule": rule,
        "confidence": confidence,
        "reason": reason,
    }


def resolve_workpaper_file(workpaper: Any, index: Mapping[str, Any],
                           alias: Optional[Mapping[str, Any]] = None) -> Optional[dict[str, Any]]:
    """按 ``exact → suffix → index → alias`` 将底稿映射到 ``.exl`` 文件。

    返回 ``{"stem","path","match_rule","confidence","reason"}``；未命中返回 ``None``，
    逐规则尝试说明由 :func:`definition_for` 写入 ``reason``。
    """
    data = alias if alias is not None else load_alias()
    row = _mapping(workpaper)
    name = _text(row.get("sName"))
    index_no = _text(row.get("IndexNo"))
    files: Mapping[str, Any] = index.get("files") or {}

    # 1. 精确同名
    if name and name in files:
        return _result(name, files[name], "exact", 1.0,
                       f"sName 与 .exl 文件名精确相等：{name}")

    # 2. 后缀名（唯一命中；多候选取最短 stem 并登记 candidates）
    if name:
        candidates = sorted(stem for stem in files if stem.endswith(name))
        if len(candidates) == 1:
            chosen = candidates[0]
            return _result(chosen, files[chosen], "suffix", 0.9,
                           f"文件名以 sName 结尾（唯一）：{chosen}")
        if candidates:
            chosen = min(candidates, key=lambda stem: (len(stem), stem))
            return _result(chosen, files[chosen], "suffix", 0.9,
                           f"文件名以 sName 结尾（{len(candidates)} 个候选，取最短）："
                           f"{chosen}；candidates={candidates}")

    # 3. 索引号前缀（唯一）
    if index_no:
        candidates = sorted(stem for stem in files if stem.startswith(index_no))
        if len(candidates) == 1:
            chosen = candidates[0]
            return _result(chosen, files[chosen], "index", 0.8,
                           f"文件名以 IndexNo 为前缀（唯一）：{chosen}")

    # 4. 受控文件别名
    file_aliases = data.get("file_aliases") or {}
    entry = file_aliases.get(name) if name else None
    if isinstance(entry, dict):
        stem = _text(entry.get("stem"))
        if stem and stem in files:
            return _result(stem, files[stem], "alias", 0.95,
                           f"受控文件别名：{name} → {stem}")

    return None


def _regions(raw: Any) -> list[dict[str, Any]]:
    """规范化区域为 ``{"name","row","col"}``。"""
    out: list[dict[str, Any]] = []
    for item in raw or []:
        if not isinstance(item, Mapping):
            continue
        try:
            row_value = int(item.get("row"))
            col_value = int(item.get("col"))
        except (TypeError, ValueError):
            continue
        out.append({
            "name": _text(item.get("name")),
            "row": row_value,
            "col": col_value,
        })
    return out


def _cells(raw: Any) -> list[dict[str, Any]]:
    """规范化单元格为 ``{"row","col","value","signature"}``。"""
    out: list[dict[str, Any]] = []
    for item in raw or []:
        if not isinstance(item, Mapping):
            continue
        try:
            row_value = int(item.get("row"))
            col_value = int(item.get("col"))
            value = float(item.get("value"))
        except (TypeError, ValueError):
            continue
        out.append({
            "row": row_value,
            "col": col_value,
            "value": value,
            "signature": _text(item.get("signature")),
        })
    return out


@lru_cache(maxsize=1)
def _wp_template_index() -> dict[str, Any]:
    path = WP_TEMPLATES_DIR / "index.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"templates": []}
    return payload if isinstance(payload, dict) else {"templates": []}


def _wp_template_regions_by_id(template_id: str) -> list[dict[str, Any]]:
    """按 ``wp_templates`` 模板 id 读取真实命名区域（同名模板的已核实区域）。"""
    if not template_id:
        return []
    known = {str(item.get("id")) for item in _wp_template_index().get("templates") or []}
    if template_id not in known:
        return []
    path = WP_TEMPLATES_DIR / f"{template_id}.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return _regions(payload.get("regions") if isinstance(payload, dict) else None)


def _wp_template_regions_by_name(name: str) -> list[dict[str, Any]]:
    if not name:
        return []
    for item in _wp_template_index().get("templates") or []:
        if _text(item.get("name")) == name:
            return _wp_template_regions_by_id(_text(item.get("id")))
    return []


def _base_template_regions(template: Mapping[str, Any]) -> list[dict[str, Any]]:
    master_id = _text(template.get("master_id"))
    if not master_id:
        return []
    try:
        master = load_master(master_id)
    except (MasterError, OSError, ValueError):
        return []
    regions = _regions(master.get("regions"))
    if regions:
        return regions
    # 安装库基础母版只保留版式、无 ``regions``：回退到同名旧版模板的真实区域。
    region_template = _text(template.get("region_template"))
    if region_template:
        regions = _wp_template_regions_by_id(region_template)
        if regions:
            return regions
    return _wp_template_regions_by_name(_text(master.get("name")))


def _suite_template_regions(template: Mapping[str, Any]) -> list[dict[str, Any]]:
    target_id = _text(template.get("master_id"))
    target_name = _text(template.get("master_name") or template.get("name"))
    if not target_id and not target_name:
        return []
    for path in sorted(SUITES_DIR.glob("*/masters.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for master in payload.get("masters") or []:
            if not isinstance(master, Mapping):
                continue
            if target_id and _text(master.get("id")) == target_id:
                return _regions(master.get("regions"))
            if not target_id and target_name and _text(master.get("name")) == target_name:
                return _regions(master.get("regions"))
    return []


def _template_regions(template: Any) -> list[dict[str, Any]]:
    if not isinstance(template, Mapping):
        return []
    kind = _text(template.get("kind"))
    if kind == "base":
        return _base_template_regions(template)
    if kind == "suite":
        return _suite_template_regions(template)
    return []


def _empty_definition(reason: str, match: Optional[Mapping[str, Any]] = None) -> dict[str, Any]:
    return {
        "source": None,
        "match": match,
        "regions": [],
        "cells": [],
        "columns": [],
        "header_texts": [],
        "file": None,
        "stem": (match or {}).get("stem"),
        "snapshot": None,
        "layout": None,
        "corpus": None,
        "programs": [],
        "structure": None,
        "document": None,
        "reason": reason,
    }


def _corpus_hit(row: Mapping[str, Any], stem: str) -> Optional[dict[str, Any]]:
    """在**内嵌模板语料**里找同名原型（版式 + 命名区域 + 程序行）。

    只读；语料未导入时返回 ``None``，不改变旧三源行为。
    """
    from workbench.engine.wp_corpus import (
        LIBRARY_LABELS,
        alternatives,
        find_template,
        layout_of,
        programs_of,
        regions_of,
        related_by_containment,
    )
    from workbench.engine.wp_reports import LIBRARY_LABEL as REPORT_LABEL
    from workbench.engine.wp_reports import document_of, find_report
    from workbench.engine.wp_structure import structure_of

    name = _text(row.get("sName"))
    index_no = _text(row.get("IndexNo"))

    # 文档型底稿（审计报告正文）：无锡东林本地报告模板库
    report = find_report(name, index_no=index_no)
    if report:
        document = document_of(report)
        if document:
            return {
                "layout": None,
                "regions": [],
                "programs": [],
                "structure": None,
                "document": document,
                "corpus": {
                    "library": "local",
                    "libraryLabel": REPORT_LABEL,
                    "standard": "",
                    "stage": "报告",
                    "kind": "报告",
                    "name": _text(report.get("name")),
                    "stem": _text(report.get("name")),
                    "file": _text(report.get("file")),
                    "sheet": "",
                    "rel": f"rules/wp_reports/{_text(report.get('file'))}",
                    "ext": ".docx",
                    "path": f"rules/wp_reports/{_text(report.get('file'))}",
                },
            }

    entry = find_template(name, index_no=index_no, stem=stem)
    if not entry:
        return None
    layout = layout_of(entry) if entry.get("has_layout") else None
    if layout is None and entry.get("has_layout"):
        # 个别 .xls 含 xlrd 不支持的 NAME 公式：换同名的可读副本
        for alt in alternatives(entry):
            if alt is entry or not alt.get("has_layout"):
                continue
            layout = layout_of(alt)
            if layout is not None:
                entry = alt
                break
    regions = regions_of(entry)
    if not layout and not regions:
        # `.exl` 不可解时，再按**底稿名/索引号**找一次（不指定 .exl stem）：
        # 同名文件 stem 下的可读工作表（如 T03001_了解整体层面内部控制表.xls）
        alt_entry = find_template(name, index_no=index_no)
        if alt_entry and (_text(alt_entry.get("rel")), _text(alt_entry.get("sheet"))) != (
                _text(entry.get("rel")), _text(entry.get("sheet"))):
            alt_layout = layout_of(alt_entry) if alt_entry.get("has_layout") else None
            alt_regions = regions_of(alt_entry)
            if alt_layout or alt_regions:
                entry, layout, regions = alt_entry, alt_layout, alt_regions
    if not layout and not regions:
        # 主来源只有不可解析的 .exl/坏 .xls：用“名称互为包含”的唯一模板换库补位
        # （如 eCPA 2211 结论汇总表 .exl 不可读，鼎信诺有同名结论汇总表 .xls）
        primary = (_text(entry.get("rel")), _text(entry.get("sheet")))
        for alt in related_by_containment(
                _text(entry.get("stem")) or _text(entry.get("name"))):
            if (_text(alt.get("rel")), _text(alt.get("sheet"))) == primary:
                continue
            alt_layout = layout_of(alt) if alt.get("has_layout") else None
            alt_regions = regions_of(alt)
            if alt_layout or alt_regions:
                entry, layout, regions = alt, alt_layout, alt_regions
                break
    if not layout and not regions:
        return None
    corpus = {
        "library": _text(entry.get("library")),
        "libraryLabel": LIBRARY_LABELS.get(_text(entry.get("library")), "模板库"),
        "standard": _text(entry.get("standard")),
        "stage": _text(entry.get("stage")),
        "kind": _text(entry.get("kind")),
        "name": _text(entry.get("name")),
        "stem": _text(entry.get("stem")),
        "file": _text(entry.get("file")),
        "sheet": _text(entry.get("sheet")),
        "rel": _text(entry.get("rel")),
        "ext": _text(entry.get("ext")),
        "path": str(entry.get("rel") or ""),
    }
    programs = programs_of(layout)
    return {
        "layout": layout,
        "regions": regions,
        "programs": programs,
        "structure": structure_of(layout, workpaper_name=name, program_count=len(programs)),
        "corpus": corpus,
    }


def _columns_from_layout(layout: Optional[Mapping[str, Any]]) -> list[dict[str, str]]:
    """把版式表头转成 ``columns``（只做展示；过长标签丢弃，不臆造列义）。"""
    if not isinstance(layout, Mapping):
        return []
    out: list[dict[str, str]] = []
    for label in layout.get("header_labels") or []:
        text = _text(label)
        if text and len(text) <= 40:
            out.append({"name": text})
    return out


def _header_texts_from_layout(layout: Optional[Mapping[str, Any]], limit: int = 40) -> list[str]:
    """取版式前 8 行的文本作为抬头（去重、限长），供空态骨架展示。"""
    if not isinstance(layout, Mapping):
        return []
    seen: set[str] = set()
    out: list[str] = []
    for cell in sorted(layout.get("cells") or [],
                       key=lambda item: (int(item.get("row", 0)), int(item.get("col", 0)))):
        if int(cell.get("row", 0)) >= 8:
            break
        text = _text(cell.get("text"))
        if not text or len(text) > 180 or text in seen:
            continue
        seen.add(text)
        out.append(text)
        if len(out) >= limit:
            break
    return out


def _attach_corpus(result: dict[str, Any], row: Mapping[str, Any],
                   stem: str) -> dict[str, Any]:
    """给已命中的定义态结果补**模板原型**（版式/程序），不改变原取值口径。"""
    hit = _corpus_hit(row, stem)
    if not hit:
        return result
    result["layout"] = hit["layout"]
    result["corpus"] = hit["corpus"]
    result["programs"] = hit["programs"]
    result["structure"] = hit["structure"]
    result["document"] = hit.get("document")
    # 不把语料区域回填成 `.exl` 区域：来源计数必须保持 `.exl` 的真实口径
    # （`with_regions_exl` 等基线不能被模板库抬高）；语料区域只在 `source="corpus"` 时使用。
    if not result.get("columns"):
        result["columns"] = _columns_from_layout(hit["layout"])
    if not result.get("header_texts"):
        result["header_texts"] = _header_texts_from_layout(hit["layout"])
    return result


def definition_for(workpaper: Any, index: Mapping[str, Any],
                   alias: Optional[Mapping[str, Any]] = None,
                   *, use_corpus: bool = True) -> dict[str, Any]:
    """返回底稿的**定义态**区域与单元格（只读，不写文件）。

    返回 ``{"source","match","regions","cells","snapshot","reason","layout","corpus","programs"}``：

    * ``source``：``"exl"`` / ``"exl-version"`` / ``"template-alias"`` / ``"corpus"`` / ``None``；
    * ``match``：:func:`resolve_workpaper_file` 的结果（模板别名/语料来源时可能为 ``None``）；
    * ``regions``：``[{"name","row","col"}]``；``cells``：``[{"row","col","value","signature"}]``；
    * ``snapshot``：``{"member","snapshot_time"}``（仅历史快照回退）；
    * ``layout``：内嵌模板语料的工作表版式（``cells/merges/col_widths/...``），供渲染原型；
    * ``corpus``：命中的模板来源（库 / 准则 / 文件 / 工作表）；
    * ``programs``：模板自带的「可供选择的审计程序」行（只读，不生成示例程序）；
    * ``reason``：来源说明或未命中时已尝试的来源。

    ``use_corpus=False`` 时退化为旧三源（``.exl`` / 历史快照 / 模板别名），供回归对照。
    """
    data = alias if alias is not None else load_alias()
    row = _mapping(workpaper)
    name = _text(row.get("sName"))
    files: Mapping[str, Any] = index.get("files") or {}
    version_files: Mapping[str, Any] = index.get("version_files") or {}

    match = resolve_workpaper_file(row, index, data)
    columns: list = []
    header_texts: list = []
    file_path = None
    if match:
        entry = files.get(match["stem"]) or {}
        regions = _regions(entry.get("regions"))
        cells = _cells(entry.get("cells"))
        columns = entry.get("columns") or []
        header_texts = entry.get("header_texts") or []
        file_path = _text(entry.get("path")) or None
        source = "exl"
        snapshot = None
        reason = match.get("reason", "")

        if not cells:
            version = version_files.get(match["stem"])
            if isinstance(version, Mapping) and version.get("cells"):
                regions = _regions(version.get("regions"))
                cells = _cells(version.get("cells"))
                columns = version.get("columns") or []
                header_texts = version.get("header_texts") or []
                source = "exl-version"
                snapshot = {
                    "member": _text(version.get("member")),
                    "snapshot_time": _text(version.get("snapshot_time")),
                }
                reason = (f"当前 .exl 无数值单元格，采用最新历史快照 "
                          f"{snapshot['snapshot_time']}")

        if regions or cells:
            result = {
                "source": source,
                "match": match,
                "regions": regions,
                "cells": cells,
                "columns": columns,
                "header_texts": header_texts,
                "file": file_path,
                "stem": match["stem"],
                "snapshot": snapshot,
                "layout": None,
                "corpus": None,
                "programs": [],
                "structure": None,
                "reason": reason,
            }
            return _attach_corpus(result, row, match["stem"]) if use_corpus else result

        # 文件命中但只有模板定义态（无命名区域/无数值）：仍把「模板列 + 抬头文字」交回，
        # 供界面渲染空白底稿的模板骨架——不然空态只剩一句「未命中」。
        if columns or header_texts:
            result = {
                "source": source,
                "match": match,
                "regions": regions,
                "cells": cells,
                "columns": columns,
                "header_texts": header_texts,
                "file": file_path,
                "stem": match["stem"],
                "snapshot": snapshot,
                "layout": None,
                "corpus": None,
                "programs": [],
                "structure": None,
                "reason": f".exl 已命中（定义态模板，账套未存值）：{match['stem']}",
            }
            return _attach_corpus(result, row, match["stem"]) if use_corpus else result

        # 文件命中但既无区域也无数值：允许模板别名补充定义态区域
        no_data_reason = f".exl 已命中但无命名区域与数值单元格：{match['stem']}"
    else:
        no_data_reason = f"sName={name!r} 未命中任何 .exl 文件"

    template_aliases = data.get("template_aliases") or {}
    template = template_aliases.get(name) if name else None
    regions = _template_regions(template)
    if regions:
        result = {
            "source": "template-alias",
            "match": match,
            "regions": regions,
            "cells": [],
            "columns": [],
            "header_texts": [],
            "file": None,
            "stem": _text((match or {}).get("stem")),
            "snapshot": None,
            "layout": None,
            "corpus": None,
            "programs": [],
            "structure": None,
            "reason": f"模板别名定义态：{name}",
        }
        return (_attach_corpus(result, row, _text((match or {}).get("stem")) or name)
                if use_corpus else result)

    # 第四源：内嵌模板原型库（eCPA / 鼎信诺）。账套无 .exl 时仍可看到模板版式与程序行。
    if use_corpus:
        hit = _corpus_hit(row, _text((match or {}).get("stem")) or name)
        if hit:
            corpus = hit["corpus"]
            return {
                "source": "corpus",
                "match": match,
                "regions": hit["regions"],
                "cells": [],
                "columns": _columns_from_layout(hit["layout"]),
                "header_texts": _header_texts_from_layout(hit["layout"]),
                "file": None,
                "stem": corpus["name"] or corpus["stem"],
                "snapshot": None,
                "layout": hit["layout"],
                "corpus": corpus,
                "programs": hit["programs"],
                "structure": hit["structure"],
                "document": hit.get("document"),
                "reason": (f"模板库命中：{corpus['libraryLabel']}《{corpus['name']}》"
                           f"（{corpus['standard'] or '未标注准则'}，定义态，无账套值）"),
            }

    tail = ("模板别名未命中（无可用模板别名）；内嵌模板库未命中（四源均已尝试）"
            if use_corpus else "模板别名未命中（无可用模板别名，三源均已尝试）")
    return _empty_definition(
        f"WorkPaperDataName 未命中；{no_data_reason}；{tail}",
        match)
