# -*- coding: utf-8 -*-
"""Tcl/Tk 环境注入（CLI 薄壳）。

用途：给 ``.bat`` 与外部脚本调用，把 ``TCL_LIBRARY`` / ``TK_LIBRARY`` 指到可用的
Python 安装上（本项目 venv 的基底 CPython 已被删除，见 ``workbench/env_bootstrap.py``）。

用法::

    .venv\\Scripts\\python.exe scripts\\bootstrap_env.py            # 人类可读
    .venv\\Scripts\\python.exe scripts\\bootstrap_env.py --json     # 结构化
    .venv\\Scripts\\python.exe scripts\\bootstrap_env.py --export bat
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from workbench.env_bootstrap import main  # noqa: E402

if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
