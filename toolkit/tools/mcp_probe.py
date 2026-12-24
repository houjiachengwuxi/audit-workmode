#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""MCP 连通性探针：spawn 一个 stdio MCP server，走 initialize + tools/list。

只验证协议与工具清单，不调用任何业务工具、不启动引擎、不读账套。

用法::

    python mcp_probe.py "<server.py 路径>" [--python <解释器>]
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path


def send(proc, obj) -> None:
    proc.stdin.write((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))
    proc.stdin.flush()


def read_one(proc, timeout: float = 20.0):
    """读一行 JSON（server 用 NDJSON）。返回 dict 或 None。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        line = proc.stdout.readline()
        if not line:
            time.sleep(0.05)
            continue
        text = line.decode("utf-8", "replace").strip()
        if not text:
            continue
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            continue
    return None


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print(__doc__)
        return 1
    server = str(Path(args[0]))
    py = sys.executable

    proc = subprocess.Popen(
        [py, server],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env={**__import__("os").environ, "PYTHONIOENCODING": "utf-8", "REA_WB_AUTOSTART": "0"},
    )
    try:
        send(proc, {
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "mcp-probe", "version": "1.0"},
            },
        })
        init = read_one(proc)
        if not init:
            print("FAIL: initialize 无响应")
            return 2
        info = init.get("result", {}).get("serverInfo", {})
        print(f"initialize OK  server={info.get('name')} v{info.get('version')}")

        send(proc, {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
        send(proc, {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        lst = read_one(proc)
        if not lst:
            print("FAIL: tools/list 无响应")
            return 2
        tools = lst.get("result", {}).get("tools", [])
        print(f"tools/list OK  count={len(tools)}")
        names = [t.get("name") for t in tools]
        for n in names:
            print(f"  - {n}")
        return 0
    finally:
        proc.kill()


if __name__ == "__main__":
    raise SystemExit(main())
