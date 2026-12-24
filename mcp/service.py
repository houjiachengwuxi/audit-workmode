# -*- coding: utf-8 -*-
"""服务发现与按需拉起（纯 HTTP 握手，不 import 工作台引擎）。

复刻 ``03_workbench/scripts/serve_web.py`` 的判定规则，但客户端侧独立实现，
避免"复用一个指向别的账套的服务"这种静默错配：

* ``/api/ping`` 拿 ``data.api_version`` 判断是不是本地这套代码；
* ``/api/ping`` 的 ``data.source`` 与本次期望账套比对，不一致**绝不复用**；
* 端口被非本服务占用 → 顺延到下一个可用端口；
* ``REA_WB_AUTOSTART=1`` 时才允许自己拉起 ``serve_web.py --no-browser``。

本模块只用标准库（urllib / socket / subprocess / json / msvcrt）。
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

#: 客户端期望的接口版本（与 ``workbench/api.py`` 的 API_VERSION 对齐）。
#: 刻意不 import workbench.api：纯代理进程不加载 pandas/pywin32 等引擎依赖。
# 2026-11-19 写入交付任务：与当前工作台 API_VERSION 同步（此前钉 2026-10-22.2 导致全部工具 service_unavailable）；工作台升版时本行需同步（见 缺陷登记_写入交付任务 E0）
EXPECTED_API_VERSION = "2026-11-20.5"

PROJECT_ROOT = Path(__file__).resolve().parents[1]          # repository root
DEFAULT_WORKBENCH = PROJECT_ROOT / "workbench"
DEFAULT_OUT_DIR = Path(__file__).resolve().parent / "_runtime" / "输出"
DEFAULT_CHECKPOINT = Path(__file__).resolve().parent / "_runtime" / "checkpoints.db"
REGISTRY_PATH = Path(tempfile.gettempdir()) / "rea_workbench_mcp" / "registry.json"


class ServiceError(RuntimeError):
    """服务不可用/不可复用。调用方必须把它映射成 MCP isError，不得返回空数据。"""

    def __init__(self, message: str, hint: str = "", detail: Optional[dict[str, Any]] = None) -> None:
        super().__init__(message)
        self.hint = hint
        self.detail = detail or {}


def normalize_source(source: str) -> str:
    """账套路径归一化（Windows 大小写不敏感、容忍末尾分隔符）。"""
    text = str(source or "").strip()
    if not text:
        return ""
    try:
        return os.path.normcase(str(Path(text).resolve(strict=False)))
    except OSError:
        return os.path.normcase(text)


# --------------------------------------------------------------------------- #
# 端口探测
# --------------------------------------------------------------------------- #
def port_available(port: int) -> bool:
    """端口能否绑定。不设 SO_REUSEADDR：Windows 上会把已占用误判为可用。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind(("127.0.0.1", port))
        except OSError:
            return False
        return True


def find_free_port(start: int, tries: int = 30) -> int:
    for port in range(start, start + tries):
        if port_available(port):
            return port
    raise ServiceError(
        f"端口 {start}–{start + tries - 1} 均不可用，找不到可启动端口",
        "请先用 netstat 检查是否有残留服务进程，或设置 REA_WB_PORT 指定其他端口",
    )


def probe(port: int, host: str = "127.0.0.1", timeout: float = 2.0) -> dict[str, Any]:
    """读 ``/api/ping`` 的 **data** 段；失败返回 {}（不打日志、不抛异常）。"""
    url = f"http://{host}:{port}/api/ping"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8") or "{}")
    except Exception:  # noqa: BLE001 - 探测失败即"端口无本服务"
        return {}
    if isinstance(body, dict) and isinstance(body.get("data"), dict):
        return body["data"]
    return body if isinstance(body, dict) else {}


def wait_ready(port: int, host: str, timeout: float = 40.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if probe(port, host, timeout=2.0).get("pong") is True:
            return True
        time.sleep(0.4)
    return False


def wait_ledger_ready(port: int, host: str, timeout: float = 180.0) -> bool:
    url = f"http://{host}:{port}/api/health"
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=5) as resp:
                body = json.loads(resp.read().decode("utf-8") or "{}")
            if (body.get("data") or {}).get("ledger_ready") is True:
                return True
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.5)
    return False


# --------------------------------------------------------------------------- #
# 配置
# --------------------------------------------------------------------------- #
def _env_flag(name: str, default: bool) -> bool:
    raw = (os.environ.get(name) or "").strip().lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on")


@dataclass
class ServiceConfig:
    host: str = "127.0.0.1"
    port: int = 8782
    source: str = ""
    autostart: bool = True
    workbench: Path = DEFAULT_WORKBENCH
    out_dir: Path = DEFAULT_OUT_DIR
    checkpoint_db: Path = DEFAULT_CHECKPOINT

    @classmethod
    def from_env(cls) -> "ServiceConfig":
        workbench = Path(os.environ.get("WORKMODE_WORKBENCH") or os.environ.get("REA_WB_WORKBENCH") or DEFAULT_WORKBENCH)
        out_dir = Path(os.environ.get("WORKBENCH_OUT_DIR") or DEFAULT_OUT_DIR)
        checkpoint = Path(os.environ.get("WORKBENCH_CHECKPOINT_DB") or DEFAULT_CHECKPOINT)
        return cls(
            host=(os.environ.get("REA_WB_HOST") or "127.0.0.1").strip(),
            port=int(os.environ.get("REA_WB_PORT") or 8782),
            source=(os.environ.get("REA_WB_SOURCE") or "").strip(),
            autostart=_env_flag("REA_WB_AUTOSTART", True),
            workbench=workbench,
            out_dir=out_dir,
            checkpoint_db=checkpoint,
        )

    def python(self) -> Path:
        return self.workbench / ".venv" / "Scripts" / "python.exe"

    def serve_script(self) -> Path:
        return self.workbench / "scripts" / "serve_web.py"


@dataclass
class ServiceHandle:
    base_url: str
    port: int
    api_version: str
    service_source: str
    action: str                       # reuse / free / stale / switch / occupied / started
    notes: list[str] = field(default_factory=list)
    owned: bool = False
    pid: Optional[int] = None


# --------------------------------------------------------------------------- #
# registry（仅记录，不参与判定；判定一律以 /api/ping 为准）
# --------------------------------------------------------------------------- #
def _registry_read() -> dict[str, Any]:
    try:
        return json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {"services": []}


def _registry_write(payload: dict[str, Any]) -> None:
    try:
        REGISTRY_PATH.parent.mkdir(parents=True, exist_ok=True)
        REGISTRY_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:  # noqa: BLE001 - registry 仅是辅助记录，失败不阻断调用
        pass


def _registry_upsert(entry: dict[str, Any]) -> None:
    payload = _registry_read()
    services = [item for item in payload.get("services", [])
                if not (item.get("port") == entry.get("port"))]
    services.append(entry)
    payload["services"] = services
    _registry_write(payload)


# --------------------------------------------------------------------------- #
# 解析与拉起
# --------------------------------------------------------------------------- #
def _mismatch(port: int, cfg: ServiceConfig, reason: str, ping_source: str) -> ServiceError:
    return ServiceError(
        f"端口 {port} 上的服务不可复用：{reason}",
        "请用 --source 启动指向本次账套的服务（scripts\\serve_web.py --source ... --port "
        f"{cfg.port} --no-browser），或设置 REA_WB_AUTOSTART=1 让 MCP 自行拉起新实例",
        {
            "port": port,
            "expected_source": cfg.source,
            "running_source": ping_source,
            "reuse_rejected": True,
        },
    )


def resolve(cfg: ServiceConfig, source: str = "") -> ServiceHandle:
    """找到（或拉起）一个可以安全服务 ``source`` 的实例。

    双重校验：``api_version`` 必须等于客户端期望值；``source`` 必须与期望账套一致。
    任何一项不满足都不复用——这是防止"静默返回别的公司数据"的唯一防线。
    """
    wanted = (source or cfg.source or "").strip()
    wants = normalize_source(wanted)
    notes: list[str] = []

    ping = probe(cfg.port, cfg.host)
    if ping.get("pong") is True:
        running_version = str(ping.get("api_version") or "")
        running_source = str(ping.get("source") or "")
        if running_version != EXPECTED_API_VERSION:
            notes.append(
                f"端口 {cfg.port} 上是 api_version={running_version or '未知'} 的服务，"
                f"客户端期望 {EXPECTED_API_VERSION}，不复用。"
            )
            if not cfg.autostart:
                raise _mismatch(cfg.port, cfg, "接口版本不一致（可能残留旧进程）", running_source)
            port = find_free_port(cfg.port + 1)
            handle = _start(cfg, wanted, port)
            handle.action = "stale"
            handle.notes.extend(notes)
            return handle
        if wants and normalize_source(running_source) != wants:
            notes.append(
                f"端口 {cfg.port} 上的服务指向另一账套（{running_source}），不复用。"
            )
            if not cfg.autostart:
                raise _mismatch(cfg.port, cfg, "running source 与期望账套不一致", running_source)
            port = find_free_port(cfg.port + 1)
            handle = _start(cfg, wanted, port)
            handle.action = "switch"
            handle.notes.extend(notes)
            return handle
        _registry_upsert({
            "source": running_source, "port": cfg.port, "api_version": running_version,
            "pid": None, "owned_by_mcp": False,
            "seen_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        })
        return ServiceHandle(
            base_url=f"http://{cfg.host}:{cfg.port}", port=cfg.port,
            api_version=running_version, service_source=running_source, action="reuse",
            notes=notes,
        )

    # 端口上没有本服务
    if not port_available(cfg.port):
        notes.append(f"端口 {cfg.port} 被其他程序占用。")
        if not cfg.autostart:
            raise ServiceError(
                f"未发现可用服务：端口 {cfg.port} 被非本服务占用",
                "请关闭占用进程，或用 --port 指定其他端口启动工作台服务",
                {"port": cfg.port, "occupied": True},
            )
        port = find_free_port(cfg.port + 1)
        handle = _start(cfg, wanted, port)
        handle.action = "occupied"
        handle.notes.extend(notes)
        return handle

    if not cfg.autostart:
        raise ServiceError(
            f"未发现可用服务：{cfg.host}:{cfg.port} 上没有运行中的工作台服务",
            "请先双击「启动浏览器工作台.bat」，或设置 REA_WB_AUTOSTART=1 允许 MCP 自行拉起",
            {"port": cfg.port, "running": False},
        )

    handle = _start(cfg, wanted, cfg.port)
    handle.action = "free"
    handle.notes.extend(notes)
    return handle


def _start(cfg: ServiceConfig, source: str, port: int) -> ServiceHandle:
    """在当前进程外拉起 ``serve_web.py --no-browser``（独立输出目录，不抢浏览器焦点）。"""
    python_exe, script = cfg.python(), cfg.serve_script()
    if not python_exe.is_file():
        raise ServiceError(
            f"找不到工作台 Python 运行时：{python_exe}",
            "请确认 03_workbench\\.venv 存在；本实现刻意不装额外依赖，但需要复用工作台的 venv",
        )
    if not script.is_file():
        raise ServiceError(f"找不到工作台启动脚本：{script}", "请确认 03_workbench/scripts/serve_web.py 存在")

    cfg.out_dir.mkdir(parents=True, exist_ok=True)
    cfg.checkpoint_db.parent.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env.update({
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1",
        "WORKBENCH_OUT_DIR": str(cfg.out_dir),
        "WORKBENCH_CHECKPOINT_DB": str(cfg.checkpoint_db),
    })
    args = [str(python_exe), str(script), "--no-browser", "--port", str(port)]
    if source:
        args += ["--source", source]

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    log_path = cfg.out_dir.parent / "service_stderr.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_file = open(log_path, "ab")
    try:
        proc = subprocess.Popen(
            args, cwd=str(cfg.workbench), env=env,
            stdin=subprocess.DEVNULL, stdout=log_file, stderr=log_file,
            creationflags=creationflags,
        )
    finally:
        log_file.close()

    notes = [f"已按需拉起工作台服务：pid={proc.pid} port={port}（日志：{log_path}）"]
    if not wait_ready(port, cfg.host, timeout=40):
        raise ServiceError(
            f"服务在 40 秒内未就绪（port={port}）",
            f"请查看日志 {log_path}；账套是否有效、venv 依赖是否完整",
            {"port": port, "pid": proc.pid},
        )
    ping = probe(port, cfg.host)
    version = str(ping.get("api_version") or "")
    if version != EXPECTED_API_VERSION:
        raise ServiceError(
            f"新拉起的服务 api_version={version or '未知'}，与客户端期望 {EXPECTED_API_VERSION} 不一致",
            "工作台代码版本与 MCP 客户端版本不匹配，请核对 API_VERSION",
            {"port": port, "api_version": version},
        )
    if not wait_ledger_ready(port, cfg.host, timeout=180):
        notes.append("账套超过 180 秒仍未就绪，首次调用可能较慢或失败（不伪造空数据）。")

    _registry_upsert({
        "source": str(ping.get("source") or source), "port": port, "api_version": version,
        "pid": proc.pid, "owned_by_mcp": True,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    })
    return ServiceHandle(
        base_url=f"http://{cfg.host}:{port}", port=port, api_version=version,
        service_source=str(ping.get("source") or source), action="started",
        notes=notes, owned=True, pid=proc.pid,
    )


def describe(cfg: ServiceConfig) -> dict[str, Any]:
    return {
        "host": cfg.host, "port": cfg.port, "source": cfg.source,
        "autostart": cfg.autostart, "workbench": str(cfg.workbench),
        "out_dir": str(cfg.out_dir), "checkpoint_db": str(cfg.checkpoint_db),
        "expected_api_version": EXPECTED_API_VERSION,
        "python": str(cfg.python()), "python_exists": cfg.python().is_file(),
        "registry": str(REGISTRY_PATH), "python_running": sys.version.split()[0],
    }
