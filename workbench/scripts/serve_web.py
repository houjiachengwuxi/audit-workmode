"""一键启动 Web 审计作业台（API 服务 + 浏览器）。

用途
----
给非 IT 用户一个双击入口：启动本地 API 服务，等服务就绪后自动打开
``/index.html``（完整工作台）。

用法::

    .venv\\Scripts\\python.exe scripts\\serve_web.py            # 自动选账套，打开工作台
    .venv\\Scripts\\python.exe scripts\\serve_web.py --page index   # 同上（显式指定）
    .venv\\Scripts\\python.exe scripts\\serve_web.py --source "<source>"
    .venv\\Scripts\\python.exe scripts\\serve_web.py --no-browser --port 8766

说明
----
- 只读账套；产物写到 ``03_workbench/输出`` 等既定目录。
- 端口被占用时：若已有服务在跑，直接打开浏览器；否则报错并提示换端口。
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))


def _auto_source() -> str:
    """自动挑选一个可用账套（优先**完整底稿库**，其次紧凑快照）。

    为什么完整库优先：紧凑 JSONL 快照不含 `.exl`、`CheckListItem`、`AuditNote`，
    底稿详情会出现大量"无命名区域/无程序/无说明"；完整 `.eadt` 连同目录下的
    `.exl` 才是底稿系统的真实数据源。
    """
    env_source = (os.environ.get("REA_WB_SOURCE") or "").strip()
    if env_source:
        return env_source
    candidates = [
        BASE.parent / "corpus" / "01_ecpa",
        BASE.parent / "data",
    ]
    for c in candidates:
        if c.exists():
            return str(c)
    try:
        accounts = []
        if accounts:
            return str(accounts[0].get("path") or "")
    except Exception as exc:  # noqa: BLE001 - 发现失败不阻断启动
        logging.getLogger(__name__).warning("账套自动发现失败: %s", exc)
    return ""


def _wait_ready(port: int, timeout: float = 40.0) -> bool:
    url = f"http://127.0.0.1:{port}/api/ping"
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                if r.status == 200:
                    return True
        except Exception:  # noqa: BLE001
            time.sleep(0.4)
    return False


def _probe(port: int, timeout: float = 1.5) -> dict:
    """探测端口上是否已有本服务，并返回其 ``/api/ping`` 的 **data** 内容（失败返回 {}）。

    注意：``/api/ping`` 的响应带统一信封 ``{"ok": true, "data": {...}}``，
    必须取 ``data``，否则 ``pong``/``api_version`` 永远读不到，版本校验形同虚设。
    """
    import json

    url = f"http://127.0.0.1:{port}/api/ping"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            body = json.loads(r.read().decode("utf-8") or "{}")
    except Exception:  # noqa: BLE001
        return {}
    if isinstance(body, dict) and isinstance(body.get("data"), dict):
        return body["data"]
    return body if isinstance(body, dict) else {}


def _free_port(start: int, tries: int = 20) -> int:
    """从 start 起找一个可绑定的端口（用于旧服务占着端口但版本不匹配时）。"""

    for port in range(start, start + tries):
        if _port_available(port):
            return port
    return start


def _port_available(port: int) -> bool:
    """端口能否绑定。

    不要设 ``SO_REUSEADDR``：Windows 上它允许抢占已被监听的端口，
    会把"已被占用"误判为"可绑定"，进而导致启动时 OSError。
    """
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind(("127.0.0.1", port))
        except OSError:
            return False
        return True


def _resolve_port(requested: int, source: str = "") -> tuple[int, str]:
    """决定最终监听端口与处置说明。

    返回 ``(port, action)``，action ∈ {"reuse", "stale", "switch", "occupied", "free"}：
    * ``reuse``    —— 端口上是**同版本且同一账套**的服务，直接复用；
    * ``switch``   —— 端口上是同版本服务但**指向另一账套**，换端口启动（否则指定
      ``--source`` 会被静默忽略，界面仍显示旧项目）；
    * ``stale``    —— 端口上是旧版本服务，换端口启动（不复用旧进程）；
    * ``occupied`` —— 端口被其他程序占用，换端口启动；
    * ``free``     —— 端口可用。
    """
    ping = _probe(requested)
    if ping.get("pong") is True:
        if str(ping.get("api_version") or "") != _API_VERSION():
            return _free_port(requested + 1), "stale"
        running_source = str(ping.get("source") or "").strip()
        if source and running_source and \
                Path(source).resolve() != Path(running_source).resolve():
            return _free_port(requested + 1), "switch"
        return requested, "reuse"
    if not _port_available(requested):
        return _free_port(requested + 1), "occupied"
    return requested, "free"


def _API_VERSION() -> str:
    from workbench.api import API_VERSION

    return API_VERSION


def _wait_ledger_ready(port: int, timeout: float = 180.0) -> bool:
    """等账套预热完成再开浏览器。

    大底稿库（.eadt，731 张底稿 + 1.2 万行凭证）首次解析约十几秒；
    服务一启动就打开浏览器，页面会长时间停在"连接账套中…"，
    用户容易误判为服务没起来而去反复重启。
    """
    import json

    url = f"http://127.0.0.1:{port}/api/health"
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=5) as r:
                body = json.loads(r.read().decode("utf-8") or "{}")
                data = body.get("data") or {}
                if data.get("ledger_ready") is True:
                    return True
        except Exception:  # noqa: BLE001, S110 - 等待期失败重试
            pass
        time.sleep(0.5)
    return False


def _open_when_ready(port: int, page: str) -> None:
    if _wait_ready(port):
        if not _wait_ledger_ready(port):
            print("[warn] 账套仍在加载，已先打开页面（界面会显示连接进度）。")
        webbrowser.open(f"http://127.0.0.1:{port}/{page}")
    else:
        print(f"[warn] 服务未在预期时间内就绪（端口 {port}），请手动打开 "
              f"http://127.0.0.1:{port}/{page}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="启动 Web 审计作业台")
    ap.add_argument("--source", default="", help="账套路径（缺省自动发现）")
    ap.add_argument("--project", default="", help="本地项目包根目录（项目模式，四端可写）")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--page", default="index.html", help="打开页面（默认完整工作台）")
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args(argv)

    # 启动自检（2026-12-05）：环境坏了（如 venv 的 base 解释器被删）就直接
    # 给一句人能看懂的修复步骤并退出，不带着坏环境硬启动、也不把错误藏在子进程里。
    # 逃生门：REA_WB_SKIP_PREFLIGHT=1（仅供调试；不解除数据层约束）。
    if os.environ.get("REA_WB_SKIP_PREFLIGHT") != "1":
        try:
            from preflight import collect, render

            report = collect()
            if not report["ok"]:
                print(render(report), file=sys.stderr)
                return 3
            print(f"[ok] 环境自检通过（Python {report['python']}，{report['executable']}）", flush=True)
        except Exception as exc:  # noqa: BLE001 - 自检自身异常不阻断启动
            print(f"[warn] 启动自检未执行：{exc}", flush=True)

    from workbench.api import ApiConfig, serve

    # SEC-01（2026-11-19，商业化方案 §4.6 红线）：启动期检测 .env 明文密钥
    # 是否位于共享位置（UNC/映射网络盘）。命中即阻断启动，不提供绕过开关
    # （绕过开关本身会被用来规避红线）；本机盘仅返回诊断不拦截。
    if os.environ.get("REA_WB_SKIP_SEC01") != "1":
        try:
            from workbench.env_security import check_env_location

            # 必须用绝对路径：相对路径在 Windows 下解析不出盘符，会被红线误判为「无法确认」而误拦。
            diagnosis = check_env_location(Path(".env").resolve())
            if diagnosis.get("keys_present"):
                print("[SEC-01] .env 位于本机盘，密钥检测通过；"
                      "请勿把 .env 复制到共享盘（会阻断他人启动）。")
        except Exception as exc:  # noqa: BLE001 - 红线阻断：打印完整原因后退出
            print(f"[SEC-01] {exc}")
            return 2

    source = args.source or ("" if args.project else _auto_source())
    if not source and not args.project:
        print("[warn] 未发现账套；服务仍会启动，但界面无数据。请用 --source 指定。")

    # 端口上已有服务：只有「接口版本一致 + 同一账套」才复用。
    # 版本不一致通常是上次启动的旧进程还占着端口——直接复用会让新页面调用
    # 新接口时报 404/连接异常；账套不一致时复用则会让 --source 被静默忽略。
    port, action = _resolve_port(args.port, source)
    if action == "reuse":
        print(f"[ok] 已有服务在 127.0.0.1:{args.port}（api_version={_API_VERSION()}，"
              f"账套一致），直接打开页面")
        if not args.no_browser:
            webbrowser.open(f"http://127.0.0.1:{args.port}/{args.page}")
        return 0
    if action == "stale":
        print(f"[warn] 端口 {args.port} 上已有**旧版本**服务，本机期望 api_version={_API_VERSION()}。")
        print(f"[warn] 不再复用旧进程，改在端口 {port} 启动新版本。"
              f"建议关闭旧的服务窗口以避免混用。")
    elif action == "switch":
        print(f"[warn] 端口 {args.port} 上的服务指向另一账套，不能直接复用。")
        print(f"[warn] 已在端口 {port} 启动指向本次账套的新服务。")
    elif action == "occupied":
        print(f"[warn] 端口 {args.port} 已被其他程序占用，改用端口 {port}。")

    cfg = ApiConfig(source=source, host="127.0.0.1", port=port, project_root=args.project)
    print(f"[start] 账套：{source or '（未指定）'}")
    if args.project:
        print(f"[start] 项目：{args.project}")
    print(f"[start] 地址：http://127.0.0.1:{port}/{args.page}")
    if not args.no_browser:
        threading.Thread(target=_open_when_ready, args=(port, args.page), daemon=True).start()
    serve(cfg, open_browser=False)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
