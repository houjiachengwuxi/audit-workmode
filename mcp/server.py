#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""rea-workbench MCP Server（stdio，阶段 1 只读 8 个工具）。

架构：纯 HTTP 代理，不 import 工作台引擎
------------------------------------------
    Trae (agent) --MCP stdio(JSON-RPC)--> 本进程 --HTTP 127.0.0.1:8782--> workbench/api.py

- stdout 只走 JSON-RPC；所有日志写 stderr（否则会污染协议流）。
- 失败一律返回结构化 ``isError: true``，**不把 HTTP 错误包装成空数据**。
- 只读：本文件不含任何 POST/PUT，也不提供写入工具。

启动::

    .venv\\Scripts\\python.exe server.py            # stdio，供 MCP 客户端拉起
    .venv\\Scripts\\python.exe server.py --selftest # 本地依次调用只读工具并打印原始返回
    .venv\\Scripts\\python.exe server.py --doctor   # 打印配置 + 端口探测结果
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from typing import Any

BASE = os.path.dirname(os.path.abspath(__file__))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

from schemas import ALL_TOOLS                               # noqa: E402
from service import ServiceConfig, ServiceError, describe, probe  # noqa: E402
from tools_read import ToolContext, build_handlers          # noqa: E402
from tools_write import WriteContext, build_write_handlers   # noqa: E402
from tools_session import SessionContext, build_session_handlers  # noqa: E402
from workbench_client import WorkbenchAPIError              # noqa: E402

SERVER_NAME = "rea-workbench"
SERVER_VERSION = "0.1.0"
PROTOCOL_VERSION = "2024-11-05"


def log(message: str) -> None:
    print(f"[{SERVER_NAME}] {message}", file=sys.stderr, flush=True)


# --------------------------------------------------------------------------- #
# 结果封装
# --------------------------------------------------------------------------- #
def _ok_result(payload: dict[str, Any]) -> dict[str, Any]:
    text = json.dumps(payload, ensure_ascii=False, default=str)
    return {
        "content": [{"type": "text", "text": text}],
        "structuredContent": payload,
        "isError": False,
    }


def _error_result(tool: str, error: str, hint: str = "", *, http_status: Any = None,
                  endpoint: str = "", error_type: str = "tool_error",
                  extra: dict[str, Any] | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "ok": False,
        "tool": tool,
        "error": error,
        "hint": hint,
        "http_status": http_status,
        "endpoint": endpoint,
        "error_type": error_type,
    }
    if extra:
        payload.update(extra)
    text = json.dumps(payload, ensure_ascii=False, default=str)
    return {
        "content": [{"type": "text", "text": text}],
        "structuredContent": payload,
        "isError": True,
    }


def _dispatch(handlers: dict[str, Any], name: str, args: dict[str, Any]) -> dict[str, Any]:
    handler = handlers.get(name)
    if handler is None:
        return _error_result(name, f"unknown tool: {name}", "请调用 tools/list 查看可用工具",
                             error_type="unknown_tool")
    if not isinstance(args, dict):
        return _error_result(name, "arguments 必须是 JSON 对象", error_type="invalid_arguments")
    try:
        return _ok_result(handler(args))
    except WorkbenchAPIError as exc:
        log(f"tool {name} api error: {exc}")
        return _error_result(name, str(exc), exc.hint, http_status=exc.http_status,
                             endpoint=exc.endpoint, error_type=exc.kind,
                             extra={"data": exc.data} if exc.data is not None else None)
    except ServiceError as exc:
        log(f"tool {name} service error: {exc}")
        return _error_result(name, str(exc), exc.hint, error_type="service_unavailable",
                             extra=exc.detail or None)
    except Exception as exc:  # noqa: BLE001 - 兜底也不伪造数据
        log(f"tool {name} failed: {type(exc).__name__}: {exc}\n{traceback.format_exc()}")
        return _error_result(name, f"{type(exc).__name__}: {exc}",
                             "内部异常，详见 stderr 日志；本次不返回任何推测性数据",
                             error_type="internal_error")


# --------------------------------------------------------------------------- #
# MCP 协议
# --------------------------------------------------------------------------- #
def _result(msg_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _protocol_error(msg_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def handle(message: dict[str, Any], handlers: dict[str, Any]) -> dict[str, Any] | None:
    method = message.get("method")
    msg_id = message.get("id")

    if method == "initialize":
        return _result(msg_id, {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
        })
    if method in ("notifications/initialized", "initialized", "notifications/cancelled"):
        return None
    if method == "ping":
        return _result(msg_id, {})
    if method == "tools/list":
        return _result(msg_id, {
            "tools": [{"name": item["name"], "description": item["description"],
                       "inputSchema": item["inputSchema"]} for item in ALL_TOOLS],
        })
    if method == "tools/call":
        params = message.get("params") or {}
        name = str(params.get("name") or "")
        args = params.get("arguments") or {}
        return _result(msg_id, _dispatch(handlers, name, args))
    if msg_id is None:
        return None
    return _protocol_error(msg_id, -32601, f"method not found: {method}")


def serve() -> int:
    cfg = ServiceConfig.from_env()
    read_ctx = ToolContext(cfg)
    handlers = build_handlers(read_ctx)
    handlers.update(build_write_handlers(WriteContext(read_ctx)))
    handlers.update(build_session_handlers(SessionContext()))
    log(f"started v{SERVER_VERSION}, protocol={PROTOCOL_VERSION}, "
        f"target={cfg.host}:{cfg.port}, source={cfg.source or '（未指定）'}, "
        f"write_tools={'on' if os.environ.get('REA_WB_WRITE_TOOLS') == '1' else 'off'}")
    for raw in sys.stdin.buffer:
        line = raw.decode("utf-8", errors="replace").strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError as exc:
            sys.stdout.write(json.dumps(_protocol_error(None, -32700, f"parse error: {exc}"),
                                        ensure_ascii=False) + "\n")
            sys.stdout.flush()
            continue
        if not isinstance(message, dict):
            sys.stdout.write(json.dumps(_protocol_error(None, -32600, "invalid request"),
                                        ensure_ascii=False) + "\n")
            sys.stdout.flush()
            continue
        out = handle(message, handlers)
        if out is not None:
            sys.stdout.write(json.dumps(out, ensure_ascii=False, default=str) + "\n")
            sys.stdout.flush()
    return 0


# --------------------------------------------------------------------------- #
# 本地自检（不依赖 Trae）
# --------------------------------------------------------------------------- #
def _selftest_cases() -> list[tuple[str, dict[str, Any]]]:
    return [
        ("audit_overview", {"include_projects": False}),
        ("audit_trial_balance", {"level": "top", "limit": 10}),
        ("audit_account_ledger", {"code": "1002", "mode": "gl"}),
        ("audit_vouchers", {"limit": 3}),
        ("audit_monthly_balance", {"limit": 10}),
        ("audit_statements", {"view": "summary"}),
        ("audit_recon", {"scope": "all", "limit": 10}),
        ("audit_materiality", {}),
        ("audit_aux", {"action": "dimensions"}),
        ("audit_analysis", {"action": "catalog"}),
        ("audit_report", {"part": "notes"}),
        ("audit_workpapers", {"action": "index"}),
        ("audit_evidence", {"action": "list"}),
        ("audit_delivery_status", {}),
    ]


def selftest() -> int:
    cfg = ServiceConfig.from_env()
    read_ctx = ToolContext(cfg)
    handlers = build_handlers(read_ctx)
    handlers.update(build_write_handlers(WriteContext(read_ctx)))
    handlers.update(build_session_handlers(SessionContext()))
    print(json.dumps(describe(cfg), ensure_ascii=False, indent=2))
    failed = 0
    for name, args in _selftest_cases():
        print(f"\n=== {name} {json.dumps(args, ensure_ascii=False)} ===")
        out = _dispatch(handlers, name, args)
        if out.get("isError"):
            failed += 1
        print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    print(f"\n[selftest] {len(_selftest_cases()) - failed}/{len(_selftest_cases())} 成功")
    return 0 if failed == 0 else 1


def doctor() -> int:
    cfg = ServiceConfig.from_env()
    info = describe(cfg)
    info["ping"] = probe(cfg.port, cfg.host)
    print(json.dumps(info, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="rea-workbench MCP Server")
    parser.add_argument("--selftest", action="store_true")
    parser.add_argument("--doctor", action="store_true")
    ns = parser.parse_args()
    if ns.selftest:
        raise SystemExit(selftest())
    if ns.doctor:
        raise SystemExit(doctor())
    raise SystemExit(serve())
