# -*- coding: utf-8 -*-
"""流水线定义存储：内置模板 + 用户流水线。

- 内置模板来自 ``workbench/rules/pipeline_templates.json``，**不可覆盖、不可删除**；
- 用户流水线保存为 ``<root>/<id>.json``（``root`` 缺省 ``Path.cwd()/"输出"/"pipeline"``）。

读取内置模板失败（文件缺失、JSON 非法、结构校验不通过）一律抛 :class:`PipelineError`，
不静默返回空清单——空清单会让调用方误以为「没有模板」而不是「模板坏了」。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from pydantic import ValidationError

from workbench.pipeline.model import PipelineSpec

#: 内置模板文件（相对 :mod:`workbench` 包）
BUILTIN_TEMPLATES_PATH = (
    Path(__file__).resolve().parents[1] / "rules" / "pipeline_templates.json"
)

#: 用户流水线 id 需可安全用作文件名（禁止路径分隔符与 ``..``）
_SAFE_ID = re.compile(r"^[A-Za-z0-9_\-][A-Za-z0-9_.\-]*$")


class PipelineError(RuntimeError):
    """流水线定义缺失、非法或操作被拒绝（内置模板只读）。"""


def _read_payload(path: Path) -> list:
    """读取模板文件并取出流水线数组（兼容顶层数组与 ``pipelines``/``templates`` 键）。"""
    if not path.is_file():
        raise PipelineError(f"内置流水线模板缺失：{path}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise PipelineError(f"内置流水线模板无法解析：{path}（{type(exc).__name__}: {exc}）") from exc

    if isinstance(raw, list):
        items = raw
    elif isinstance(raw, dict):
        items = raw.get("pipelines", raw.get("templates"))
    else:
        items = None
    if not isinstance(items, list) or not items:
        raise PipelineError(
            f"内置流水线模板结构非法：{path} 需为非空的流水线数组"
            "（顶层数组或 pipelines 键）"
        )
    return items


def builtin_templates(path: str | Path | None = None) -> list[PipelineSpec]:
    """加载并校验内置流水线模板（失败抛 :class:`PipelineError`）。"""
    target = Path(path) if path is not None else BUILTIN_TEMPLATES_PATH
    specs: list[PipelineSpec] = []
    seen: set[str] = set()
    for index, item in enumerate(_read_payload(target), start=1):
        if not isinstance(item, dict):
            raise PipelineError(f"内置流水线模板第 {index} 项不是对象：{target}")
        try:
            spec = PipelineSpec.model_validate(item)
        except ValidationError as exc:
            raise PipelineError(
                f"内置流水线模板第 {index} 项校验失败：{target}\n{exc}"
            ) from exc
        if spec.id in seen:
            raise PipelineError(f"内置流水线 id 重复：{spec.id}（{target}）")
        seen.add(spec.id)
        specs.append(spec)
    return specs


class PipelineStore:
    """流水线定义仓库（内置只读 + 用户可写）。"""

    def __init__(self, root: str | Path | None = None) -> None:
        self.root = Path(root) if root is not None else Path.cwd() / "输出" / "pipeline"

    # ------------------------------------------------------------------ 内置
    def builtin_templates(self) -> list[PipelineSpec]:
        """读取内置模板（每次重新读盘，便于改模板后即时生效）。"""
        return builtin_templates()

    def _builtin_map(self) -> dict[str, PipelineSpec]:
        return {spec.id: spec for spec in self.builtin_templates()}

    # ------------------------------------------------------------------ 路径
    def _path(self, pipeline_id: str) -> Path:
        safe = (pipeline_id or "").strip()
        if not _SAFE_ID.match(safe) or ".." in safe:
            raise PipelineError(f"流水线 id 非法（需为安全文件名）：{pipeline_id!r}")
        return self.root / f"{safe}.json"

    def _load_file(self, path: Path) -> PipelineSpec:
        try:
            raw = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            raise PipelineError(
                f"用户流水线文件无法解析：{path}（{type(exc).__name__}: {exc}）"
            ) from exc
        try:
            return PipelineSpec.model_validate(raw)
        except ValidationError as exc:
            raise PipelineError(f"用户流水线校验失败：{path}\n{exc}") from exc

    # ------------------------------------------------------------------ 查询
    def list(self) -> list[dict]:
        """内置 + 用户流水线摘要（``id/name/step_count/source``，用户项带 ``path``）。"""
        rows: list[dict] = []
        for spec in self.builtin_templates():
            rows.append({
                "id": spec.id,
                "name": spec.name,
                "step_count": len(spec.steps),
                "source": "builtin",
                "version": spec.version,
            })
        if self.root.is_dir():
            for path in sorted(self.root.glob("*.json")):
                spec = self._load_file(path)
                if spec.id in {row["id"] for row in rows if row["source"] == "builtin"}:
                    # 与内置同 id 的用户文件不予采纳（内置优先），但也显式提示而非静默
                    raise PipelineError(
                        f"用户流水线 id 与内置模板冲突：{spec.id}（{path}），请改名后再用"
                    )
                rows.append({
                    "id": spec.id,
                    "name": spec.name,
                    "step_count": len(spec.steps),
                    "source": "user",
                    "version": spec.version,
                    "path": str(path),
                })
        return rows

    def get(self, pipeline_id: str) -> PipelineSpec:
        """按 id 取流水线定义（内置优先；未注册抛 :class:`PipelineError`）。"""
        builtin = self._builtin_map().get((pipeline_id or "").strip())
        if builtin is not None:
            return builtin
        path = self._path(pipeline_id)
        if not path.is_file():
            raise PipelineError(f"未注册的流水线：{pipeline_id}")
        return self._load_file(path)

    # ------------------------------------------------------------------ 写入
    def save(self, spec: PipelineSpec) -> Path:
        """保存用户流水线（拒绝与内置同 id）。返回写入路径。"""
        if isinstance(spec, dict):  # 宽容：允许传 dict，但落盘前必须过模型校验
            try:
                spec = PipelineSpec.model_validate(spec)
            except ValidationError as exc:
                raise PipelineError(f"流水线定义校验失败：{spec.get('id')!r}\n{exc}") from exc
        if not isinstance(spec, PipelineSpec):
            raise PipelineError(f"save 需要 PipelineSpec，收到 {type(spec).__name__}")
        if spec.id in self._builtin_map():
            raise PipelineError(f"不能覆盖内置流水线：{spec.id}")
        path = self._path(spec.id)
        self.root.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(spec.model_dump(), ensure_ascii=False, indent=2)
        path.write_text(payload + "\n", encoding="utf-8")
        return path

    def delete(self, pipeline_id: str) -> Path:
        """删除用户流水线（拒绝删除内置）。返回被删除路径。"""
        if (pipeline_id or "").strip() in self._builtin_map():
            raise PipelineError(f"不能删除内置流水线：{pipeline_id}")
        path = self._path(pipeline_id)
        if not path.is_file():
            raise PipelineError(f"未注册的流水线：{pipeline_id}")
        path.unlink()
        return path
