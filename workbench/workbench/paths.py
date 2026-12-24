# -*- coding: utf-8 -*-
r"""统一输出路径解析（支持把测试产出隔离到独立目录）。

优先级
------
1. 环境变量 ``WORKBENCH_OUT_DIR``（推荐用于测试/演示）
2. 环境变量 ``WORKBENCH_DATA_DIR``（兼容旧命名）
3. 默认 ``03_workbench/输出``

checkpoint 单独控制：``WORKBENCH_CHECKPOINT_DB``（默认 ``03_workbench/checkpoints.db``）。

用法（PowerShell）::

    $env:WORKBENCH_OUT_DIR = "<path>"
    $env:WORKBENCH_CHECKPOINT_DB = "<path>"
    .\.venv\Scripts\python.exe ecpa_gui.py

这样**不会**在主程序目录 ``03_workbench\输出`` 下产生任何测试文件。
"""

from __future__ import annotations

import os
from pathlib import Path

__all__ = [
    "OutPathError",
    "repo_root",
    "out_root",
    "out_dir",
    "resolve_out_path",
    "checkpoint_path",
    "describe",
]


class OutPathError(ValueError):
    """导出目标越出允许的输出根目录，或包含绝对路径 / ``..`` 穿越。"""


def repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def out_root() -> Path:
    """输出根目录（环境变量优先）。"""
    raw = os.getenv("WORKBENCH_OUT_DIR") or os.getenv("WORKBENCH_DATA_DIR")
    if raw and raw.strip():
        return Path(raw.strip()).expanduser()
    return repo_root() / "输出"


def out_dir(*parts: str) -> Path:
    return out_root().joinpath(*parts)


def resolve_out_path(*parts: str | Path, base: str | Path | None = None) -> Path:
    """把相对片段解析到输出根目录下，**越界即报错**。

    - ``base`` 缺省为 :func:`out_root`；导出模块可传入自己的子根
      （如 ``out_dir("审计报告")``），但结果仍必须落在该根之下。
    - 任一片段是绝对路径（含盘符/UNC），或含 ``..``，直接抛
      :class:`OutPathError`，不做字符串替换。
    - 解析后（含符号链接展开）再次用 ``relative_to`` 校验，防止绕过。
    """
    root = Path(base).expanduser() if base is not None else out_root()
    root = root.resolve()
    target = root
    for raw in parts:
        text = str(raw if raw is not None else "").strip()
        if not text:
            continue
        part = Path(text)
        if part.drive or part.root or part.is_absolute():
            raise OutPathError(f"导出路径必须是 {root} 下的相对路径，不能是绝对路径：{text}")
        if ".." in part.parts:
            raise OutPathError(f"导出路径不能包含 '..'：{text}")
        target = target / part
    target = target.resolve()
    try:
        target.relative_to(root)
    except ValueError:
        raise OutPathError(f"导出路径越出允许目录 {root}：{target}") from None
    return target


def checkpoint_path() -> Path:
    raw = os.getenv("WORKBENCH_CHECKPOINT_DB")
    if raw and raw.strip():
        return Path(raw.strip()).expanduser()
    return repo_root() / "checkpoints.db"


def describe() -> dict[str, str]:
    """当前解析结果（供自检打印）。"""
    return {
        "out_root": str(out_root()),
        "checkpoint": str(checkpoint_path()),
        "isolated": "是" if os.getenv("WORKBENCH_OUT_DIR") or os.getenv("WORKBENCH_DATA_DIR") else "否（默认主目录）",
    }
