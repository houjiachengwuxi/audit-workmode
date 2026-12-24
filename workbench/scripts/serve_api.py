#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""workbench-server 入口（auditpine-shell 打包用；纯新增文件，不改引擎既有代码）。

用法（源码态）：.venv\\Scripts\\python.exe scripts\\serve_api.py --source "<账套>" --port 8790
用法（打包态）：workbench-server.exe --source "<账套>" --port 8790

为什么需要：PyInstaller 的 workbench.spec 入口是 tkinter 桌面应用，没有可执行的 HTTP server 入口；
壳（auditpine-shell）的引擎管理器 spawn 的是「python -m workbench.api --source X --port N」，
打包后没有裸 python —— 本入口 + workbench-server.spec 提供同契约的冻结可执行文件。
"""
import sys

from workbench.api import main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
