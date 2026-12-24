# -*- coding: utf-8 -*-
"""启动自检（preflight）：在拉起服务之前，把「环境坏了」变成一句人能看懂的话。

为什么需要（2026-12-05 真实故障）
--------------------------------
``03_workbench/.venv`` 原先是 uv 建的，``pyvenv.cfg`` 指向
``%APPDATA%\\uv\\python\\cpython-3.12.13-...``；该目录被清掉后，
``.venv\\Scripts\\python.exe`` 直接报 ``No Python at '...'``，
引擎再也起不来——界面显示「引擎未就绪」，但错误藏在子进程里，没人看得见。

现在的约定
----------
- 运行期依赖装在本目录的 ``.venv``（**不再依赖 uv 缓存**），可由
  ``requirements.lock.txt`` 确定性地重建；
- 启动前跑本模块：解释器、基础前缀、关键依赖任一不满足 → 直接给出
  可执行的修复步骤，并以非 0 退出（不带着坏环境硬启动、不降级成“看起来在跑”）。

用法
----
    python scripts/preflight.py            # 人读摘要；异常返回 2
    python scripts/preflight.py --json     # 机器读（GUI/启动器用）
    python scripts/preflight.py --quiet    # 仅失败时输出
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

#: 运行期必需的模块 → 缺失时的说明（顺序即检查顺序）
REQUIRED_MODULES: tuple[tuple[str, str], ...] = (
    ("pandas", "账套/报表计算基础"),
    ("openpyxl", "xlsx 底稿读写"),
    ("langgraph", "AI 工作流编排（缺失时账套仍可读，但 agent/pipeline 不可用）"),
    ("langchain_core", "LLM 调用层"),
    ("pydantic", "数据模型校验"),
)

#: 可选模块（缺失只提示，不阻断启动）
OPTIONAL_MODULES: tuple[tuple[str, str], ...] = (
    ("xlrd", "旧版 .xls 账套读取"),
    ("pypdf", "PDF 文档抽取"),
    ("pymupdf", "扫描版 PDF 渲染（OCR）"),
    ("openai", "OpenAI 兼容网关"),
)

PROJECT_DIR = Path(__file__).resolve().parents[1]
VENV_PY = PROJECT_DIR / ".venv" / "Scripts" / "python.exe"
LOCK_FILE = PROJECT_DIR / "requirements.lock.txt"

_REBUILD_HINT = (
    "重建步骤（约 3–8 分钟，期间服务不可用）：\n"
    "  1) 删除或改名 .venv：ren .venv .venv.broken\n"
    "  2) 用系统 Python 建新环境：\n"
    '     <system-python> -m venv .venv\n'
    "  3) 按锁文件装依赖（推荐 uv，命中本地缓存更快）：\n"
    "     uv pip install --python .venv\\Scripts\\python.exe -r requirements.lock.txt\n"
    "     uv pip install --python .venv\\Scripts\\python.exe --no-deps -e .\n"
    "  4) 再跑一次：python scripts/preflight.py"
)


def _venv_home_ok() -> tuple[bool, str]:
    """``pyvenv.cfg`` 里的 base 解释器是否真实存在（uv 缓存被清时正是这里坏）。"""
    cfg = PROJECT_DIR / ".venv" / "pyvenv.cfg"
    if not cfg.is_file():
        return True, "非 venv 目录（跳过 base 校验）"
    home = ""
    for line in cfg.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.lower().startswith("home"):
            home = line.split("=", 1)[1].strip()
            break
    if not home:
        return True, "pyvenv.cfg 无 home 字段（跳过）"
    exe = Path(home) / "python.exe"
    if exe.is_file():
        return True, f"base 解释器存在：{home}"
    return False, f"base 解释器缺失：{home}（多半是 uv 缓存被清理）"


def collect() -> dict[str, Any]:
    """收集自检结果（纯读取，不改任何文件）。"""
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str, fatal: bool = True) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail, "fatal": fatal})

    running_in_venv = sys.prefix != sys.base_prefix
    add("解释器", True, f"Python {sys.version.split()[0]}（{sys.executable}）", fatal=False)
    add("虚拟环境", running_in_venv,
        f"sys.prefix={sys.prefix}" + ("" if running_in_venv else "；当前不是 .venv 内的解释器"), fatal=False)

    home_ok, home_detail = _venv_home_ok()
    add("venv base", home_ok, home_detail)

    for mod, purpose in REQUIRED_MODULES:
        ok = importlib.util.find_spec(mod) is not None
        add(f"依赖 {mod}", ok, purpose if ok else f"缺失（{purpose}）")

    for mod, purpose in OPTIONAL_MODULES:
        ok = importlib.util.find_spec(mod) is not None
        add(f"可选 {mod}", ok, purpose if ok else f"未安装（{purpose}）", fatal=False)

    add("锁文件", LOCK_FILE.is_file(),
        str(LOCK_FILE) if LOCK_FILE.is_file() else "requirements.lock.txt 缺失（无法确定性重建）",
        fatal=False)

    fatal_failed = [c for c in checks if c["fatal"] and not c["ok"]]
    return {
        "ok": not fatal_failed,
        "python": sys.version.split()[0],
        "executable": sys.executable,
        "project_dir": str(PROJECT_DIR),
        "checks": checks,
        "failed": [c["name"] for c in fatal_failed],
        "hint": "" if not fatal_failed else _REBUILD_HINT,
    }


def render(report: dict[str, Any]) -> str:
    lines = [f"环境自检 · Python {report['python']}",
             f"  项目：{report['project_dir']}"]
    for check in report["checks"]:
        mark = "✓" if check["ok"] else ("✗" if check["fatal"] else "·")
        lines.append(f"  {mark} {check['name']}: {check['detail']}")
    if not report["ok"]:
        lines.append("")
        lines.append("致命项未通过：" + "、".join(report["failed"]))
        lines.append(report["hint"])
    else:
        lines.append("结论：环境可用")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="03_workbench 启动自检")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--quiet", action="store_true", help="通过时不输出")
    args = ap.parse_args(argv)

    report = collect()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    elif report["ok"]:
        if not args.quiet:
            print(render(report))
    else:
        print(render(report), file=sys.stderr)
    return 0 if report["ok"] else 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
