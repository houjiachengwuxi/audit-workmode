# -*- coding: utf-8 -*-
"""底稿模板库：清单驱动的模板发现与解析。

清单结构
--------
``workbench/rules/workpaper_templates/manifest.json``::

    {
      "version": 1,
      "templates": [
        {"id", "name", "kind", "template", "required_sheets",
         "entity_field", "period_field", "metrics"}
      ]
    }

- ``template`` 为**相对清单目录**的模板文件名；``kind == "generated"`` 时允许为空
  （由内建版式生成，无需模板文件）；
- ``required_sheets`` 为该模板渲染后必须存在的工作表名；
- ``entity_field`` / ``period_field`` 为主体与期间在渲染 context 中的字段名；
- ``metrics`` 为该模板可交付校验的指标名清单。

校验规则
--------
id 唯一且非空；八个必填字段齐全且类型正确；``template`` 非空时文件必须存在于
清单目录下；``template`` 为空时 ``kind`` 必须是 ``generated``。任一不满足抛
:class:`WorkpaperTemplateError`（不返回半可信的库）。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

__all__ = [
    "WorkpaperTemplateError",
    "LIBRARY_PATH",
    "load_library",
    "list_templates",
    "resolve_template",
]

#: 默认模板清单（随仓库分发）
LIBRARY_PATH = (
    Path(__file__).resolve().parent.parent / "rules" / "workpaper_templates" / "manifest.json"
)

#: 必填字段（存在即可，值另行校验）
REQUIRED_FIELDS: tuple[str, ...] = (
    "id", "name", "kind", "template",
    "required_sheets", "entity_field", "period_field", "metrics",
)


class WorkpaperTemplateError(ValueError):
    """模板清单缺失 / 结构非法 / id 重复 / 模板文件不存在。"""


def _read_manifest(manifest_path: Path) -> dict:
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise WorkpaperTemplateError(f"模板清单不存在：{manifest_path}") from None
    except json.JSONDecodeError as exc:
        raise WorkpaperTemplateError(
            f"模板清单不是合法 JSON：{manifest_path}（{exc}）") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("templates"), list):
        raise WorkpaperTemplateError(
            f"模板清单结构不正确（需要顶层 templates 数组）：{manifest_path}")
    return payload


def _text_fields(entry: dict, index: int) -> tuple[str, str, str]:
    """校验并取出 id / name / kind 三个非空文本字段。"""
    values = []
    for field in ("id", "name", "kind"):
        value = entry.get(field)
        if not isinstance(value, str) or not value.strip():
            raise WorkpaperTemplateError(
                f"第 {index} 个模板的 {field} 必须是非空字符串：{value!r}")
        values.append(value.strip())
    return values[0], values[1], values[2]


def _string_list(entry: dict, field: str, index: int) -> list[str]:
    value = entry.get(field)
    if not isinstance(value, list) or not all(
            isinstance(item, str) and item.strip() for item in value):
        raise WorkpaperTemplateError(
            f"第 {index} 个模板的 {field} 必须是字符串数组：{value!r}")
    return [item.strip() for item in value]


def load_library(path: str | Path | None = None) -> dict:
    """加载并校验模板清单，返回 ``{"path", "version", "templates"}``。

    ``templates`` 每项在原始字段之外补充 ``template_path``（绝对路径；生成型为空串）。
    """
    manifest_path = Path(path) if path is not None else LIBRARY_PATH
    payload = _read_manifest(manifest_path)
    base = manifest_path.parent
    templates: list[dict[str, Any]] = []
    seen: set[str] = set()

    for position, entry in enumerate(payload["templates"], start=1):
        if not isinstance(entry, dict):
            raise WorkpaperTemplateError(f"第 {position} 个模板项不是对象：{entry!r}")
        missing = [field for field in REQUIRED_FIELDS if field not in entry]
        if missing:
            raise WorkpaperTemplateError(
                f"第 {position} 个模板缺少字段：{'、'.join(missing)}")

        template_id, name, kind = _text_fields(entry, position)
        if template_id in seen:
            raise WorkpaperTemplateError(f"模板 id 重复：{template_id}")
        seen.add(template_id)

        required_sheets = _string_list(entry, "required_sheets", position)
        if not required_sheets:
            raise WorkpaperTemplateError(f"模板 {template_id} 的 required_sheets 不能为空")
        metrics = _string_list(entry, "metrics", position)
        entity_field = entry.get("entity_field")
        period_field = entry.get("period_field")
        for field, value in (("entity_field", entity_field), ("period_field", period_field)):
            if not isinstance(value, str) or not value.strip():
                raise WorkpaperTemplateError(
                    f"模板 {template_id} 的 {field} 必须是非空字符串：{value!r}")

        raw_template = entry.get("template")
        if not isinstance(raw_template, str):
            raise WorkpaperTemplateError(
                f"模板 {template_id} 的 template 必须是字符串：{raw_template!r}")
        raw_template = raw_template.strip()
        template_path = ""
        if raw_template:
            candidate = Path(raw_template)
            if not candidate.is_absolute():
                candidate = base / candidate
            if not candidate.is_file():
                raise WorkpaperTemplateError(
                    f"模板文件不存在：{candidate}（模板 {template_id}）")
            template_path = str(candidate)
        elif kind != "generated":
            raise WorkpaperTemplateError(
                f"模板 {template_id} 的 kind={kind!r} 但未提供模板文件")

        templates.append({
            "id": template_id,
            "name": name,
            "kind": kind,
            "template": raw_template,
            "template_path": template_path,
            "required_sheets": required_sheets,
            "entity_field": entity_field.strip(),
            "period_field": period_field.strip(),
            "metrics": metrics,
        })

    return {
        "path": str(manifest_path),
        "version": payload.get("version"),
        "templates": templates,
    }


def list_templates(path: str | Path | None = None) -> list[dict]:
    """列出模板库全部条目（按清单顺序）。"""
    return [dict(entry) for entry in load_library(path)["templates"]]


def resolve_template(template_id: str, path: str | Path | None = None) -> dict:
    """按 id 解析单个模板；找不到抛 :class:`WorkpaperTemplateError`。"""
    wanted = str(template_id or "").strip()
    if not wanted:
        raise WorkpaperTemplateError("模板 id 不能为空")
    library = load_library(path)
    for entry in library["templates"]:
        if entry["id"] == wanted:
            return dict(entry)
    available = "、".join(entry["id"] for entry in library["templates"])
    raise WorkpaperTemplateError(f"模板不存在：{wanted!r}（可用：{available}）")
