# -*- coding: utf-8 -*-
"""插件管理（复刻 eCPA「工具 → 插件管理」）。

设计取舍
--------
原版的插件体系依赖 eCPA 运行时，无法照搬；本复刻版实现一个**等价且真实可用**的
插件机制：约定 ``workbench/plugins/`` 下的 ``*.py`` 为插件，暴露两个可选入口——

::

    PLUGIN = {"name": "示例插件", "version": "1.0.0",
              "description": "一句话说明", "author": "可选"}

    def register(app):     # 加载时调用一次；app 为 ReplicaApp 实例
        ...

    def run(app):          # 可选：由「插件管理」对话框一键运行
        ...

**两段式（安全约定）**：

1. :func:`discover` 只用 ``ast`` **静态解析**源文件读取 ``PLUGIN`` 元数据与
   ``register``/``run`` 是否存在，**不导入、不执行**插件代码；
2. :func:`load` 才真正导入并调用 ``register(app)``——由用户显式触发。

这样"扫描插件目录"不会顺手执行目录里的任意代码。
"""

from __future__ import annotations

import ast
import importlib.util
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any, Optional

__all__ = [
    "PluginInfo",
    "PluginError",
    "PLUGIN_DIR",
    "discover",
    "load",
    "run",
    "load_all",
    "capability_matrix",
    "validate_schemas",
]

#: 默认插件目录
PLUGIN_DIR = Path(__file__).resolve().parent / "plugins"


class PluginError(RuntimeError):
    """插件操作异常。"""


@dataclass
class PluginInfo:
    """一个插件的元信息（由静态解析得到，未执行其代码）。"""

    path: Path
    name: str = ""
    version: str = ""
    description: str = ""
    author: str = ""
    has_register: bool = False
    has_run: bool = False
    error: str = ""
    #: 静态解析得到的 PLUGIN 字面量（不执行插件代码）
    meta: dict[str, Any] = field(default_factory=dict)
    module: Optional[ModuleType] = field(default=None, repr=False)

    @property
    def slug(self) -> str:
        return self.path.stem

    @property
    def ok(self) -> bool:
        return not self.error

    @property
    def loaded(self) -> bool:
        return self.module is not None

    def as_row(self) -> dict[str, Any]:
        return {
            "插件": self.name or self.slug,
            "版本": self.version or "-",
            "说明": self.description or "-",
            "状态": ("已加载" if self.loaded else ("解析失败" if self.error else "未加载")),
            "入口": ("register+run" if self.has_register and self.has_run
                     else ("register" if self.has_register
                           else ("run" if self.has_run else "（无入口）"))),
            "文件": self.path.name,
        }


def _static_meta(path: Path) -> tuple[dict[str, Any], bool, bool, str]:
    """静态解析插件源：返回 (PLUGIN 字典, 是否有 register, 是否有 run, 错误信息)。"""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    except SyntaxError as exc:
        return {}, False, False, f"语法错误：{exc}"
    except OSError as exc:
        return {}, False, False, f"读取失败：{exc}"

    meta: dict[str, Any] = {}
    has_register = has_run = False
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name) and tgt.id == "PLUGIN":
                    try:
                        val = ast.literal_eval(node.value)
                    except (ValueError, TypeError) as exc:
                        return {}, False, False, f"PLUGIN 必须是字面量字典：{exc}"
                    if isinstance(val, dict):
                        meta = val
                    else:
                        return {}, False, False, "PLUGIN 必须是 dict"
        elif isinstance(node, ast.FunctionDef):
            if node.name == "register":
                has_register = True
            elif node.name == "run":
                has_run = True
    return meta, has_register, has_run, ""


def discover(plugins_dir: str | Path | None = None) -> list[PluginInfo]:
    """扫描插件目录并**静态**读取元信息（不执行插件代码）。

    跳过以下划线开头的文件与 ``__pycache__``；目录不存在时返回空列表（不报错）。
    """
    d = Path(plugins_dir) if plugins_dir else PLUGIN_DIR
    if not d.exists():
        return []
    out: list[PluginInfo] = []
    for p in sorted(d.glob("*.py")):
        if p.name.startswith("_"):
            continue
        meta, has_reg, has_run, err = _static_meta(p)
        out.append(PluginInfo(
            path=p,
            name=str(meta.get("name") or ""),
            version=str(meta.get("version") or ""),
            description=str(meta.get("description") or ""),
            author=str(meta.get("author") or ""),
            has_register=has_reg,
            has_run=has_run,
            error=err,
            meta=dict(meta),
        ))
    return out


def load(info: PluginInfo, app: Any) -> PluginInfo:
    """**真正导入**插件并调用其 ``register(app)``。

    :raises PluginError: 静态解析失败、导入失败、或 register 抛异常。
    """
    if not info.ok:
        raise PluginError(f"插件 {info.slug} 静态解析失败：{info.error}")
    if not info.has_register:
        raise PluginError(f"插件 {info.slug} 未定义 register(app) 入口")
    try:
        spec = importlib.util.spec_from_file_location(f"ecpa_plugin_{info.slug}", info.path)
        if spec is None or spec.loader is None:
            raise PluginError(f"无法为 {info.path} 建立导入规范")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)          # 执行插件模块顶层代码
        info.module = mod
        fn = getattr(mod, "register", None)
        if not callable(fn):
            raise PluginError(f"插件 {info.slug} 的 register 不可调用")
        fn(app)                                # 由插件自行装载（通常注册菜单/命令）
    except PluginError:
        raise
    except Exception as exc:  # noqa: BLE001 - 插件代码不可信，需兜住全部异常
        info.error = f"{type(exc).__name__}: {exc}"
        raise PluginError(
            f"插件 {info.slug} 加载失败：{type(exc).__name__}: {exc}\n"
            + traceback.format_exc(limit=2)
        ) from exc
    return info


def run(info: PluginInfo, app: Any) -> Any:
    """运行插件的可选 ``run(app)`` 入口。"""
    if info.module is None:
        raise PluginError(f"插件 {info.slug} 尚未加载")
    fn = getattr(info.module, "run", None)
    if not callable(fn):
        raise PluginError(f"插件 {info.slug} 未定义 run(app) 入口")
    return fn(app)


def capability_matrix(plugins: list[PluginInfo]) -> dict[str, list[str]]:
    """插件角色 → 工具名矩阵（委托 :mod:`workbench.engine.recon.capability_report`）。"""
    from workbench.engine.recon.capability_report import plugin_capability_matrix

    return plugin_capability_matrix(plugins)


def validate_schemas(plugins: list[PluginInfo]) -> dict[str, Any]:
    """校验插件声明的工具 schema（缺失只告警，非法才记错误）。"""
    from workbench.engine.recon.capability_report import validate_plugin_schemas

    return validate_plugin_schemas(plugins)


def load_all(plugins_dir: str | Path | None = None, app: Any = None) -> tuple[list[PluginInfo], list[str]]:
    """加载目录内**全部**可加载插件。

    :returns: ``(成功列表, 失败说明列表)``——失败项不中断其它插件的加载；
        加载完成后执行一次 schema 自检，错误摘要追加到失败说明列表。
    """
    ok: list[PluginInfo] = []
    errs: list[str] = []
    for info in discover(plugins_dir):
        if not info.has_register:
            continue
        try:
            load(info, app)
            ok.append(info)
        except PluginError as exc:
            errs.append(f"{info.slug}: {exc}")
    for item in validate_schemas(ok)["errors"]:
        errs.append(f"{item['plugin']}: schema 校验失败：{item['error']}")
    return ok, errs
