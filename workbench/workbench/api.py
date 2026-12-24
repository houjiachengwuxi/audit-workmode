"""本地 JSON API（纯标准库 ``http.server``）—— 引擎与界面的唯一边界。

定位
----
把 ``03_workbench`` **已有的确定性引擎能力**暴露成 JSON，供 ``05_web_ui`` 调用。
引擎（账套读取 / 101 取数函数 / 136 勾稽规则 / 底稿生成 / 跨系统对账）**不重写、不搬迁**，
本模块只做「路由 + 序列化 + 缓存 + 错误封装」。

设计约束（全部为硬约束）
------------------------
1. **纯标准库**：``http.server`` + ``json``，不引入 FastAPI/Flask/uvicorn。
2. **仅绑回环地址** ``127.0.0.1``：桌面本地服务，不对外网开放。
3. **账套只读**：任何 GET 都不写账套；POST 只写**界面侧状态文件**
   （``03_workbench/输出/底稿状态/state.json``），PUT 只写**单元格覆盖层**
   （``03_workbench/输出/底稿编制/<指纹>/cells.json`` + ``edit_log.jsonl``），
   绝不回写 ``.ecpa/.eadt/.xlsx``。
4. **同源静态托管**：同时托管 ``05_web_ui``，浏览器无需 CORS。
5. **诚实错误**：失败返回 ``{ok:false, error, hint}`` + 合适的 HTTP 状态码，
   不返回"看起来成功"的空结构。

运行
----
::

    .\\.venv\\Scripts\\python.exe -m workbench.api --source "01_ecpa\\ecpa_账套\\...\\X.ecpa" --port 8765 --open

端点
----
GET  /api/health                      服务与账套状态
GET  /api/ledger/summary              账套摘要 + 证据等级 + 数据限制
GET  /api/aux/dimensions              辅助核算维度（往来单位/客户/供应商/个人/部门/项目）
GET  /api/aux/objects                 某维度的辅助对象余额列表（?dim=&q=）
GET  /api/aux/object                  单对象档案 + 分科目余额 + 月度发生（?dim=&code=）
GET  /api/aux/ledger                  辅助明细账（?dim=&code=&account=&period=）
GET  /api/workpaper/index             底稿索引（底稿库注册表）
GET  /api/workpaper/summary           科目审定表（报表项目级）
GET  /api/workpaper/detail            明细表（按底稿分组）
GET  /api/workpaper/item              单份底稿详情（?id=底稿ID）
GET  /api/workpaper/editable          可编辑单元格白名单（?id=底稿ID，M2E）
PUT  /api/workpaper/cell              提交单元格编辑（写入独立覆盖层，M2E）
GET  /api/workpaper/coverage          底稿内容覆盖统计
GET  /api/workpaper/refs              底稿引用关系（所属组/组首/出·入引用，M6）
GET  /api/workpaper/workspace         单份底稿右侧工作区（方法/证据/AI 上下文）
GET  /api/baseline                    事务所模板基线状态（M1 + 套件清单哈希层，2026-11-22）
GET  /api/baseline/deviation          模板偏离对账（M3：生成台账 vs 基线，警示不阻断）
GET  /api/ai/tasks                    AI 确认台账（?workpaper_id=）
POST /api/ai/tasks                    创建 AI 待办 / 确认 / 驳回（乐观锁）
POST /api/ai/workpaper               底稿级结构化 AI 判断（严格 Schema + 证据白名单）
GET  /api/docs                        证据文档列表 + 统计（M-OCR）
GET  /api/docs/item                   证据文档详情（?id=，含全文与事实）
GET  /api/docs/file                   证据原文下载（?id=，二进制）
GET  /api/docs/attachments            某底稿已挂接的证据（?workpaper_id=）
POST /api/docs/ingest                 摄取本地文档（path 或 base64 上传）
POST /api/docs/attach                 挂接证据到底稿
POST /api/docs/detach                 取消挂接
GET  /api/llm                         当前模型配置（密钥掩码）+ 真实/MOCK 状态
POST /api/llm                         保存模型配置到 .env 并即时生效（M8）
POST /api/llm/test                    连通自检（可测未保存配置，不回显密钥）
GET  /api/llm/models                  查询端点可用模型（M8）
GET  /api/workpaper/pack              最近一次底稿包清单（M7）
POST /api/workpaper/pack              生成底稿包 xlsx + manifest（M7）
GET  /api/workpaper/archive           归档登记状态（M7）
POST /api/workpaper/archive           登记归档（M7，门禁：重要性已确认）
GET  /api/workpaper/state             已保存的结论/签署（界面侧）
POST /api/workpaper/state             保存结论/签署（只写状态文件）
GET  /api/recon/checklist             勾稽核查清单
GET  /api/analysis/catalog            审计分析菜单目录（可用 kind/参数声明 + 不可用清单）
GET  /api/analysis                    审计分析统一入口（?kind= + 声明参数，只读）
GET  /api/plugins                     插件清单（静态解析，不执行插件代码）
GET  /api/misstatement                候选错报台账（勾稽失败项 + 重要性评级 + 重复标记，M4）
GET  /api/checkerrmsg                 原版勾稽结果对账（CheckErrMsg ↔ 我方引擎逐值比对，M5）
GET  /api/materiality                 重要性面板（已确认配置 + 门禁 + 基准 + 建议）
POST /api/materiality                 审计师确认重要性并落盘（只写 输出/重要性）
GET  /api/ping                        最小连通性探测
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import math
import mimetypes
import os
import secrets
import subprocess
import threading
import urllib.parse
import webbrowser
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

#: 接口版本：启动器据此判断"端口上跑的是不是本地这套代码"，避免复用旧进程
API_VERSION = "2026-11-20.5"


def _compute_code_fingerprint() -> str:
    """代码指纹（R02）：git 短 HEAD（工作区有改动加 ``-dirty``）。

    git 不可用 → 降级为 ``api.py``/``projects.py`` 的 mtime 哈希（``mtime-`` 前缀）；
    再失败 → ``unknown``（壳侧据此降级为仅比版本号）。
    **import 时算一次缓存**：进程启动后代码再变，旧进程指纹不变，
    壳才能据握手不匹配识别"引擎未重启"。
    """
    repo = Path(__file__).resolve().parent.parent
    try:
        head = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=5, check=True,
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "-C", str(repo), "status", "--porcelain"],
            capture_output=True, text=True, timeout=10, check=True,
        ).stdout.strip()
        if head:
            return f"{head}-dirty" if dirty else head
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        here = Path(__file__).resolve().parent
        parts = [f"{name}:{(here / name).stat().st_mtime_ns}" for name in ("api.py", "projects.py")]
        return "mtime-" + hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:12]
    except OSError:
        return "unknown"


#: 本进程代码指纹（启动时固化，不随后续代码改动变化）
CODE_FINGERPRINT = _compute_code_fingerprint()

__all__ = ["API_VERSION", "CODE_FINGERPRINT", "ApiConfig", "build_server", "main", "serve"]

# --------------------------------------------------------------------------- #
# 路径与常量
# --------------------------------------------------------------------------- #
#: api.py -> workbench -> 03_workbench -> projects -> 9.3_REA
PROJECT_ROOT: Path = Path(__file__).resolve().parents[3]
WEB_ROOT: Path = PROJECT_ROOT / "projects/05_web_ui"
from workbench.paths import out_dir, resolve_out_path

STATE_FILE: Path | None = None  # 模块级覆盖（测试）；None=按源路由


def _project_base(source: str, *parts: str) -> Path | None:
    """按源项目产物子根；source 不在扫描根→None（回落全局，保既有口径）。"""
    from workbench import project_overview as po

    rec = po.record_for(source)
    if rec is None:
        return None
    return po.project_out_root(rec).joinpath(*parts)


def _state_file(source: str = "") -> Path:
    if STATE_FILE is not None:
        return Path(STATE_FILE)
    return _project_base(source, "底稿状态", "state.json") or out_dir("底稿状态", "state.json")

#: 单元格覆盖层根目录（``03_workbench/输出/底稿编制``）。
#: 默认 ``None`` 表示取 ``workpaper_editor.CELL_EDIT_ROOT``；测试可 monkeypatch 本模块变量。
CELL_EDIT_ROOT: Path | None = None
#: 重要性配置根目录（``03_workbench/输出/重要性``）。
#: 默认 ``None`` 表示取 ``materiality.DEFAULT_MATERIALITY_ROOT``；测试可 monkeypatch 本模块变量。
MATERIALITY_ROOT: Path | None = None
#: 底稿包根目录（``03_workbench/输出/底稿包``）；``None`` 取 ``workpaper_pack.PACK_ROOT``。
PACK_ROOT: Path | None = None
#: 归档登记根目录（``03_workbench/输出/归档``）；``None`` 取 ``workpaper_pack.ARCHIVE_ROOT``。
ARCHIVE_ROOT: Path | None = None
#: AI 确认台账根目录（``03_workbench/输出/AI台账``）；``None`` 取 ``ai_tasks.AI_TASKS_ROOT``。
AI_TASKS_ROOT: Path | None = None
#: 证据文档根目录（``03_workbench/输出/文档证据``）；``None`` 取 ``doc_evidence.DEFAULT_DOC_ROOT``。
DOC_ROOT: Path | None = None
#: 文档上传请求体上限（25MB 原文件 + base64 膨胀余量）
DOC_UPLOAD_LIMIT = 36_000_000

#: 允许托管的静态扩展名（白名单，防意外暴露 .py/.db 等）
STATIC_SUFFIXES = {
    ".html", ".css", ".js", ".svg", ".png", ".jpg", ".jpeg", ".webp",
    ".woff", ".woff2", ".ico", ".json", ".map",
}

#: 单次响应上限（防止误把超大表整体序列化导致界面卡死）
MAX_ROWS = 2000


# --------------------------------------------------------------------------- #
# 序列化
# --------------------------------------------------------------------------- #
def _jsonable(value: Any) -> Any:
    """把引擎返回值规整为**严格合法**的 JSON 值。

    - pandas ``DataFrame`` → 记录数组（超出 ``MAX_ROWS`` 截断并在调用处标注）；
    - ``numpy`` 标量 → Python 原生标量；
    - ``NaN`` / ``Inf`` → ``None``（``json`` 默认会写出非法令牌 ``NaN``）；
    - ``Decimal`` / ``date`` → 字符串。
    """
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return None if (math.isnan(value) or math.isinf(value)) else value
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v) for v in value]
    # DataFrame / Series
    if hasattr(value, "to_dict") and hasattr(value, "columns"):
        try:
            return [_jsonable(row) for row in value.head(MAX_ROWS).to_dict(orient="records")]
        except Exception:  # noqa: BLE001
            return str(value)
    if hasattr(value, "item"):  # numpy 标量
        try:
            return _jsonable(value.item())
        except Exception:  # noqa: BLE001
            pass
    return str(value)


_NAV_GROUP_CODES = set("XFABCDZP")


def _fill_nav_columns(frame: Any) -> Any:
    """为注册表行（非生成底稿）回填导航元数据（REQ-WB-NAV-2026-12 FR-1/FR-3 兜底）。

    生成底稿行已带 分组码/科目编码/新索引号/别名；注册表行按类别标签与二级分类推导，
    保证界面两套数据源字段一致；不做静默猜测：推导不出科目码时留空（归入组级节点）。
    """
    if frame is None or getattr(frame, "empty", True):
        return frame
    import re as _re

    import pandas as _pd

    defaults = {"分组码": "", "科目编码": "", "科目名称": "", "工作表角色": "其他",
                "角色序": 9, "新索引号": "", "索引号别名": "", "应有": True, "关联科目": ""}
    for col, default in defaults.items():
        if col not in frame.columns:
            frame[col] = default

    def norm(row: Any) -> dict[str, Any]:
        label = str(row.get("工作底稿类别") or "").strip()
        group = str(row.get("分组码") or "").strip()
        if group not in _NAV_GROUP_CODES:
            group = label[:1] if label[:1] in _NAV_GROUP_CODES else "X"
        acct = str(row.get("科目编码") or "").strip()
        if not _re.match(r"^\d{4}$", acct):
            matched = _re.match(r"^(\d{4})", str(row.get("二级分类") or "").strip())
            acct = matched.group(1) if matched else ""
        old_idx = str(row.get("索引号") or "").strip()
        new_idx = str(row.get("新索引号") or "").strip() or old_idx
        alias = str(row.get("索引号别名") or "").strip()
        if not alias and new_idx != old_idx:
            alias = old_idx
        return {"分组码": group, "科目编码": acct, "新索引号": new_idx, "索引号别名": alias}

    filled = frame.apply(lambda r: _pd.Series(norm(r)), axis=1)
    for col in ("分组码", "科目编码", "新索引号", "索引号别名"):
        frame[col] = filled[col]
    return frame


def _rows(frame: Any) -> dict[str, Any]:
    """DataFrame → ``{rows, total, truncated}``（明确告知是否被截断）。"""
    if frame is None:
        return {"rows": [], "total": 0, "truncated": False}
    try:
        total = len(frame)
    except Exception:  # noqa: BLE001
        total = 0
    return {
        "rows": _jsonable(frame),
        "total": total,
        "truncated": total > MAX_ROWS,
        "columns": [str(c) for c in getattr(frame, "columns", [])],
        "attrs": _jsonable(dict(getattr(frame, "attrs", {}) or {})),
    }


# --------------------------------------------------------------------------- #
# 配置与账套缓存
# --------------------------------------------------------------------------- #
class ApiConfig:
    """服务配置（监听地址 / 端口 / 默认账套 / 静态目录）。"""

    def __init__(
        self,
        source: str = "",
        host: str = "127.0.0.1",
        port: int = 8765,
        web_root: Path | None = None,
        write_token: str = "",
        project_root: str = "",
    ) -> None:
        self.source = str(source or "")
        self.host = host
        self.port = int(port)
        self.web_root = Path(web_root) if web_root else WEB_ROOT
        #: 浏览器写请求令牌（启动时生成；本机无 Origin 的自动化调用不校验）
        self.write_token = str(write_token or "")
        #: 令牌落盘位置（仅 ``serve()`` 持久化，测试构造不写文件）
        self.token_file: Path | None = None
        #: 本地项目包根目录（项目模式；为空时走账套模式）
        self.project_root = str(project_root or "")

    def as_dict(self) -> dict[str, Any]:
        return {"source": self.source, "host": self.host, "port": self.port,
                "web_root": str(self.web_root), "project_root": self.project_root}


#: 当前项目根（单进程服务只承载一个活动项目；切换用 /api/project/open）
_project_root: str = ""
_project_cache: dict[str, Any] = {}
_project_lock = threading.Lock()


def _project_workspace() -> Any:
    """返回当前项目工作区；未打开项目时返回 None。"""
    root = _project_root
    if not root:
        return None
    from workbench.project_workspace import ProjectWorkspace

    with _project_lock:
        workspace = _project_cache.get(root)
        if workspace is None:
            workspace = ProjectWorkspace(root)
            workspace.ensure()
            _project_cache[root] = workspace
        return workspace


def _set_project_root(path: str) -> Any:
    """切换当前项目根并返回工作区。"""
    global _project_root
    text = str(path or "").strip()
    root = str(Path(text).expanduser().resolve()) if text else ""
    _project_root = root
    if not root:
        return None
    from workbench.project_workspace import ProjectWorkspace

    workspace = ProjectWorkspace(root)
    workspace.ensure()
    with _project_lock:
        _project_cache[root] = workspace
    return workspace


_lock = threading.Lock()
_ledger_cache: dict[str, Any] = {}
#: 账套版本戳与首次加载时间：``source -> {"stamp": (mtime_ns, size), "generated_at": ISO}``
_ledger_meta: dict[str, dict[str, Any]] = {}
#: 结果级缓存：``key -> {"value": ..., "generated_at": ISO}``（仅进程内内存，绝不落盘）
_result_cache: dict[str, Any] = {}
#: 结果缓存键 -> 账套来源（用于按 source 失效）
_result_sources: dict[str, str] = {}

#: 请求级上下文：``?fresh=1`` 时置 ``force_fresh=True``，绕过账套缓存与结果缓存
_request_ctx = threading.local()


def _set_force_fresh(value: bool) -> None:
    """设置本次请求是否强制刷新（ThreadingHTTPServer 每请求独立线程）。"""
    _request_ctx.force_fresh = bool(value)


def _force_fresh() -> bool:
    """本次请求是否要求绕过缓存。"""
    return bool(getattr(_request_ctx, "force_fresh", False))


def _now_iso() -> str:
    """本地时间 ISO8601（微秒精度，便于区分连续两次请求）。"""
    return datetime.now().isoformat(timespec="microseconds")


def _stamp(source: str) -> tuple[int, int]:
    """账套版本戳 ``(mtime_ns, size)``；路径不存在时返回 ``(0, 0)``，不抛异常。

    - **文件**：取 ``st_mtime_ns`` 与 ``st_size``。
    - **目录**（紧凑 JSONL / 国标 XML 目录）：递归取所有文件的最大 ``st_mtime_ns``，
      并以「文件大小之和 + 文件数」作为稳定指纹，从而能区分目录内容增删改。
    """
    if not source:
        return (0, 0)
    path = Path(source)
    try:
        if path.is_file():
            st = path.stat()
            return (int(st.st_mtime_ns), int(st.st_size))
        if path.is_dir():
            max_mtime = 0
            total_size = 0
            count = 0
            for root, _dirs, files in os.walk(path):
                for name in files:
                    try:
                        st = os.stat(os.path.join(root, name))
                    except OSError:  # 单个文件不可读不影响整体指纹
                        continue
                    max_mtime = max(max_mtime, int(st.st_mtime_ns))
                    total_size += int(st.st_size)
                    count += 1
            return (max_mtime, total_size + count)
    except OSError:
        return (0, 0)
    return (0, 0)


def _stamp_iso(stamp: tuple[int, int]) -> str:
    """版本戳的 mtime 部分转本地 ISO8601；不存在（0）时返回空字符串。"""
    mtime_ns = stamp[0]
    if not mtime_ns:
        return ""
    try:
        return datetime.fromtimestamp(mtime_ns / 1_000_000_000).isoformat(timespec="microseconds")
    except (OSError, OverflowError, ValueError):  # pragma: no cover - 防御性
        return ""


def _snapshot(source: str, cached: bool, generated_at: str = "") -> dict[str, Any]:
    """响应快照标注：数据来源版本 + 产出时间 + 是否命中缓存。"""
    return {
        "source_mtime": _stamp_iso(_stamp(source)),
        "generated_at": generated_at or _now_iso(),
        "cached": bool(cached),
    }


def _purge_results_locked(source: str) -> None:
    """清空指定账套的结果缓存（调用方须持有 ``_lock``）。"""
    for key in [k for k, s in _result_sources.items() if s == source]:
        _result_cache.pop(key, None)
        _result_sources.pop(key, None)


#: 编排层（langgraph 等 AI 依赖）不可用时的原因；空串 = 可用。
#:
#: 为什么需要：``_load_ledger_fresh`` 原来**必须**导入 ``workbench.graph.nodes.runtime``，
#: 而 runtime 顶层导了 ``workbench.agents.llm``（→ langchain/langgraph）。一旦用错解释器
#: （如系统 Python 而非 .venv），缺 langgraph 会让**账套加载本身**失败，前端只看到
#: 「本地 API 已连接 / 账套未就绪 / ModuleNotFoundError: No module named 'langgraph'」，
#: 完全看不出是装错环境。账套读取是核心能力，不得被可选 AI 依赖绑架——
#: 缺依赖时降级为直接加载器，并在 ``/api/health.orchestration`` 中明示。
_ORCHESTRATION_ERROR: str = ""


def orchestration_status() -> dict[str, Any]:
    """编排层（Agent 工作流）可用性：供 ``/api/health`` 与启动日志自检。"""
    try:
        from workbench.graph.nodes import runtime  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        return {
            "available": False,
            "reason": f"{type(exc).__name__}: {exc}",
            "hint": "AI/工作流功能不可用；请用 03_workbench\\.venv\\Scripts\\python.exe 启动（该环境含 langgraph/langchain）",
        }
    return {"available": True, "reason": ""}


def _load_ledger_fresh(source: str) -> Any:
    """绕过编排层缓存重新加载账套（版本戳变化或 ``?fresh=1`` 时）。

    编排层可用：清其缓存后交给 ``runtime.load_ledger``（保留证据等级等语义）。
    编排层**不可用**（缺 langgraph）：退回 ``workbench.data.loader.load_auto``，
    账套仍可读，仅 AI/工作流端点不可用｜日志留痕不静默。
    """
    global _ORCHESTRATION_ERROR
    try:
        from workbench.graph.nodes import runtime
    except Exception as exc:  # noqa: BLE001 - 缺可选依赖不得阻断账套加载
        _ORCHESTRATION_ERROR = f"{type(exc).__name__}: {exc}"
        logger.warning(
            "编排层不可用（%s）：已降级为直接加载器；AI/工作流端点将返回不可用。"
            "请改用 03_workbench\\.venv\\Scripts\\python.exe 启动。",
            _ORCHESTRATION_ERROR,
        )
        from workbench.data.loader import load_auto

        return load_auto(source)
    _ORCHESTRATION_ERROR = ""
    # 账套已变化：丢弃编排层旧对象，确保读到磁盘上的最新内容
    runtime._ledger_cache.pop(source, None)
    return runtime.load_ledger(source)


def _ledger_entry(source: str) -> tuple[Any, bool, str]:
    """按账套路径加载，返回 ``(ledger, 是否命中缓存, 产出时间)``。

    版本戳变化时自动重新加载，并清空该 source 的结果缓存；``?fresh=1`` 强制重载。
    """
    if not source:
        raise ValueError("未指定账套路径（启动时用 --source，或请求带 ?source=）")
    stamp = _stamp(source)
    force = _force_fresh()
    with _lock:
        meta = _ledger_meta.get(source)
        cached = bool(source in _ledger_cache and meta and meta.get("stamp") == stamp)
        if cached and not force:
            return _ledger_cache[source], True, str(meta.get("generated_at") or "")
        # 账套内容变化或强制刷新：旧结果一并作废
        if force or (meta is not None and meta.get("stamp") != stamp):
            _purge_results_locked(source)
        _ledger_cache.pop(source, None)

    ledger = _load_ledger_fresh(source)
    generated_at = _now_iso()
    with _lock:
        _ledger_cache[source] = ledger
        _ledger_meta[source] = {"stamp": stamp, "generated_at": generated_at}
    return ledger, False, generated_at


def _ledger(source: str) -> Any:
    """按账套路径加载（**复用编排层缓存**，避免重复读库）。"""
    return _ledger_entry(source)[0]


def _cache_key(kind: str, source: str) -> str:
    """结果缓存键：``kind::source::mtime_ns::size``（账套变化即自然失效）。"""
    mtime_ns, size = _stamp(source)
    return f"{kind}::{source}::{mtime_ns}::{size}"


def _cached_entry(key: str, factory, source: str = "") -> tuple[Any, bool, str]:
    """结果级缓存，返回 ``(值, 是否命中, 产出时间)``；``?fresh=1`` 强制重算。"""
    if not _force_fresh():
        with _lock:
            entry = _result_cache.get(key)
        if entry is not None:
            return entry["value"], True, str(entry["generated_at"])
    value = factory()
    generated_at = _now_iso()
    with _lock:
        _result_cache[key] = {"value": value, "generated_at": generated_at}
        _result_sources[key] = source
    return value, False, generated_at


def _cached(key: str, factory, source: str = ""):
    """结果级缓存（兼容旧调用）：仅返回值。"""
    return _cached_entry(key, factory, source)[0]


# --------------------------------------------------------------------------- #
# 业务端点实现
# --------------------------------------------------------------------------- #
class NotFoundError(Exception):
    """请求的资源不存在（HTTP 层映射为 404，而非 5xx/空数据）。"""


def _registry_total(ledger: Any) -> int:
    """底稿注册表行数（无底稿层或读取失败时按 0 处理，不抛异常）。"""
    try:
        table = getattr(ledger, "workpapers", None)
        return len(table) if table is not None else 0
    except Exception:  # noqa: BLE001 - 健康检查不得因统计失败而报 5xx
        return 0


#: 界面资产目录（index.html + assets/），用于算「界面版本戳」。
WEB_UI_ROOT: Path = WEB_ROOT


def ui_revision() -> str:
    """界面版本戳：``index.html`` + ``assets/*.js|css`` 的文件名/大小/mtime 摘要。

    用途：前端定时轮询 ``/api/health.ui_revision``，发现自己跑的版本与磁盘不一致，
    就把顶部「刷新」按钮标红提示（**不自动刷新**：避免在编制底稿时被强制跳转）。
    为什么需要：本页常嵌在壳的 webview 里，浏览器级 Ctrl+F5 被壳拦掉，
    用户无法得知“我看的还是旧界面”。
    """
    import hashlib

    digest = hashlib.md5()
    targets: list[Path] = []
    index = WEB_UI_ROOT / "index.html"
    if index.is_file():
        targets.append(index)
    assets = WEB_UI_ROOT / "assets"
    if assets.is_dir():
        targets.extend(sorted(p for p in assets.iterdir()
                              if p.suffix.lower() in (".js", ".css") and p.is_file()))
    for path in targets:
        try:
            stat = path.stat()
            digest.update(f"{path.name}:{stat.st_size}:{stat.st_mtime_ns}".encode("utf-8"))
        except OSError:
            continue
    return digest.hexdigest()[:12]


def ep_health(cfg: ApiConfig, source: str | None = None) -> dict[str, Any]:
    """服务与账套状态（供界面判断"演示数据 / 真实账套"）。

    ``source`` 可由 ``?source=`` 覆盖默认账套；``workpaper_registry_total`` 为底稿注册表
    行数（无底稿层/加载失败时为 0）。
    """
    ledger_source = str(source if source is not None else cfg.source or "")
    payload: dict[str, Any] = {
        "service": "无锡青松审计 · 本地 API",
        "version": "1.0",
        "api_version": API_VERSION,
        "source": ledger_source,
        "ledger_ready": False,
        "input_kind": None,
        "workpaper_registry_total": 0,
    }
    cached = False
    generated_at = ""
    if ledger_source:
        try:
            from workbench.data.loader import detect_input_kind

            payload["input_kind"] = detect_input_kind(ledger_source)
            ledger, cached, generated_at = _ledger_entry(ledger_source)
            payload["ledger_ready"] = ledger is not None
            payload["workpaper_registry_total"] = _registry_total(ledger)
        except Exception as exc:  # noqa: BLE001 - 健康检查不因账套不可用而报 5xx
            payload["ledger_error"] = f"{type(exc).__name__}: {exc}"
    payload["snapshot"] = _snapshot(ledger_source, cached, generated_at)
    payload["ui_revision"] = ui_revision()
    payload["orchestration"] = orchestration_status()
    if _ORCHESTRATION_ERROR:
        payload["orchestration"]["degraded_reason"] = _ORCHESTRATION_ERROR
    from workbench import project_overview as po

    rec = po.record_for(ledger_source)
    payload["out_root"] = str(po.project_out_root(rec) if rec is not None else po.out_root())
    payload["project_root"] = str(po.resolve_project_root(rec) or "") if rec is not None else ""
    return payload


def ep_projects(cfg: ApiConfig, source: str | None = None) -> dict[str, Any]:
    """可切换的审计项目列表（被审计单位 + 年度），并把当前账套回显为 ``current``。

    只扫描目录与文件元信息，不加载账套，因此可以频繁调用（顶栏下拉每次刷新都取）。
    """
    from workbench.projects import discover_projects, project_for_source

    current_source = str(source if source is not None else cfg.source or "")
    # 项目列表是“权威刷新点”：强制重建（清缓存），保证新建/移动项目目录立刻可见；
    # 其余路径（取底稿等）走 300s 缓存，不为一次目录变动付 0.9s/次的扫描成本。
    projects = discover_projects(force=True)
    current = project_for_source(projects, current_source)
    from workbench.project_overview import scan_roots_meta

    return {
        "projects": projects,
        "current": current,
        "source": current_source,
        "count": len(projects),
        "project_count": sum(1 for item in projects if item.get("scope") == "project"),
        "roots": scan_roots_meta(),
    }


def ep_projects_overview(cfg: ApiConfig, source: str | None = None) -> dict[str, Any]:
    """跨项目只读总览（pine-pi 多项目 R01）：rows+summary+roots，不解析账套。"""
    from workbench import project_overview

    current_source = str(source if source is not None else cfg.source or "")
    return project_overview.overview(current_source)


def ep_ui_prefs_get(cfg: ApiConfig, query: dict[str, list[str]]) -> dict[str, Any]:
    """用户级偏好（最近/收藏）读取；双 UI 同源。"""
    from workbench import ui_prefs

    return ui_prefs.load()


def ep_ui_prefs_post(cfg: ApiConfig, query: dict[str, list[str]], body: dict[str, Any]) -> dict[str, Any]:
    """用户级偏好写入：recent（仅切换成功调用）/favorite_add/favorite_remove。"""
    from workbench import ui_prefs

    action = str(body.get("action") or "").strip()
    source = str(body.get("source") or "").strip()
    label = str(body.get("label") or "").strip()
    if not source:
        raise ValueError("缺少 source")
    if action == "recent":
        return ui_prefs.record_recent(source, label)
    if action == "favorite_add":
        return ui_prefs.add_favorite(source, label)
    if action == "favorite_remove":
        return ui_prefs.remove_favorite(source)
    raise ValueError(f"未知 action：{action!r}（recent/favorite_add/favorite_remove）")


def ep_workspace_manifest(cfg: ApiConfig, source: str | None = None,
                          write: bool = False) -> dict[str, Any]:
    """项目工作区说明（对标 AGENTS.md）：目录角色权限 + 账套年度分布 + AI 约束。

    ``write=true`` 时落盘到项目目录的输出区（``审计输出\\AUDITPINE_WORKSPACE.md``，
    唯一可写位置）；否则仅返回内容。项目尚未绑定目录时返回空 manifest。"""
    from workbench.projects import (
        discover_projects,
        project_for_source,
        render_workspace_manifest,
        write_workspace_manifest,
    )

    current_source = str(source if source is not None else cfg.source or "")
    current = project_for_source(discover_projects(), current_source)
    if not current:
        return {
            "ok": False,
            "reason": "当前账套未归属任何项目目录，无法生成工作区说明",
            "source": current_source,
        }
    written_to = write_workspace_manifest(current) if write else None
    return {
        "ok": True,
        "written_to": str(written_to) if written_to else "",
        "content": render_workspace_manifest(current),
        "manifest": None,
        "source": current_source,
    }


def ep_project_profile(source: str) -> dict[str, Any]:
    """项目设置（审计基准日 + 会计制度）与已调取的底稿模板套件。

    只读本地设置文件与套件注册表，不加载账套。
    """
    from workbench.project_profile import profile_payload

    return profile_payload(source, project=_open_project_dict())


def _open_project_dict() -> dict[str, Any] | None:
    """已打开项目包的 项目.json（PRD-18 立项身份权威）；未打开返回 None。"""
    workspace = _project_workspace()
    if workspace is None:
        return None
    try:
        project = workspace.load_project()
    except Exception:  # noqa: BLE001 — 项目.json 损坏不阻断 profile 只读面板
        return None
    return project if isinstance(project, dict) else None


def ep_post_project_save(body: dict[str, Any]) -> dict[str, Any]:
    """立项身份写入（PRD-18 + PRD-21）：单位名/期间/业务包 → 项目.json 唯一权威。"""
    workspace = _require_project()
    if not isinstance(body, dict):
        raise ValueError("请求体必须是 JSON 对象")
    return workspace.save_project_meta(
        client_name=str(body.get("client_name") or ""),
        period_from=str(body.get("period_from") or ""),
        period_to=str(body.get("period_to") or ""),
        engagement_type=str(body.get("engagement_type") or ""),
        actor=str(body.get("actor") or "web"),
    )


def ep_engagement_packages() -> dict[str, Any]:
    """业务包清单（PRD-21 / AC-2）：单一来源导出，供立项弹窗与引擎消费。

    annual + 全部 landed 专项包；UI **禁硬编码**包名（选项一律来自本端点）。
    """
    from workbench.engagement_package import MINIMUM_GATES, packages

    items = [{"package_id": p["package_id"],
              "display_name": p.get("display_name") or p["package_id"],
              "category": p.get("category") or "",
              "gates": list(p.get("gates") or [])}
             for p in packages()]
    return {"kind": "engagement_packages", "packages": items,
            "total": len(items), "minimum_gates": list(MINIMUM_GATES)}


def _require_package_gates(gate_id: str) -> None:
    """门禁最小集校验（PRD-21 / AC-4）：当前项目业务包须声明 D-0006 三门禁。

    包声明缺最小集 → ValueError（HTTP 400）拒绝放行，**不静默降级**（硬约束 16）。
    未打开项目包时按默认包 annual 校验（三门禁本就与包无关，对任何项目生效）。
    """
    from workbench.engagement_package import DEFAULT_PACKAGE, gates_for

    project = _open_project_dict() or {}
    package_id = str(project.get("engagement_type") or "").strip() or DEFAULT_PACKAGE
    gates = gates_for(package_id)
    if gate_id not in gates:
        raise ValueError(f"业务包 {package_id} 未声明门禁 {gate_id}，拒绝放行")


def ep_post_project_profile(source: str, body: dict[str, Any]) -> dict[str, Any]:
    """审计人员确认基准日与制度 → 校验 → 落盘 → 返回实际调取的模板套件。"""
    from workbench.project_profile import profile_payload, save_profile

    if not isinstance(body, dict):
        raise ValueError("请求体必须是 JSON 对象")
    # 写透（PRD-18）：项目包打开时审计基准日以 项目.json.period.to 为唯一权威，
    # profile 存其派生副本（供报告/底稿直读文件），不接受前端独立改写期间。
    project = _open_project_dict()
    if project:
        p_to = str((project.get("period") or {}).get("to") or "")
        if p_to:
            body = {**body, "period_end": p_to}
    save_profile(source, body)
    return profile_payload(source, project=project)


def ep_ledger_summary(source: str) -> dict[str, Any]:
    """账套摘要 + 证据等级 + 数据限制（对应界面「证据能力边界」卡）。"""
    from workbench.agents.constraints import evidence_limitation_annotations
    from workbench.assurance import (
        EVIDENCE_LEVEL_DEFINITIONS,
        evidence_level_from_ledger,
    )

    ledger, cached, generated_at = _ledger_entry(source)
    level = evidence_level_from_ledger(ledger)
    return {
        "source": source,
        "summary": _jsonable(ledger.summary()),
        "evidence_level": level or "",
        "evidence_definitions": EVIDENCE_LEVEL_DEFINITIONS,
        # 必须传 ledger：限制标注要按**实有数据**判定。证据等级是累加制，
        # 有凭证但无辅助核算时会落到 D0，只按等级反推会把 806 行凭证说成"缺少凭证序时账"。
        "data_limitations": evidence_limitation_annotations(
            ledger, evidence_level=level),
        "snapshot": _snapshot(source, cached, generated_at),
    }


def ep_workpaper_index(source: str) -> dict[str, Any]:
    """底稿索引（项目模式读本地项目包；账套模式读底稿库注册表）。"""
    project = _project_workspace()
    if project is not None:
        return {
            "kind": "workpaper_index",
            **_project_rows(project),
            "snapshot": _snapshot(source, False, ""),
        }
    from workbench.engine.workpaper_report import build_workpaper_index

    def build():
        return build_workpaper_index(_ledger(source))

    frame, cached, generated_at = _cached_entry(_cache_key("index", source), build, source)
    # 生成底稿必须并入底稿树：.eadt 注册表常为**原版空壳**（如 731 条但
    # workpaper_data=0），只认注册表会让界面只看到一堆点不开的空壳（PRD-25/29）。
    from workbench.engine.generated_index import index_rows
    from workbench.engine.workpaper_report import WORKPAPER_INDEX_COLUMNS

    generated = index_rows(_ledger(source))
    if generated:
        import pandas as pd

        gen_frame = pd.DataFrame(generated, columns=list(WORKPAPER_INDEX_COLUMNS))
        if len(frame) == 0:
            frame = gen_frame
            frame.attrs["available"] = True
            frame.attrs["synthetic"] = True
            frame.attrs["reason"] = "底稿注册表为空；以下为工作台模板生成的底稿（按账套隔离）。"
        else:
            merged = pd.concat([frame, gen_frame], ignore_index=True)
            merged = merged.drop_duplicates(subset=["底稿ID"], keep="first")
            merged.attrs.update(dict(getattr(frame, "attrs", {}) or {}))
            merged.attrs["generated_count"] = int(len(gen_frame))
            frame = merged
    frame = _fill_nav_columns(frame)
    return {
        "kind": "workpaper_index",
        **_rows(frame),
        "snapshot": _snapshot(source, cached, generated_at),
    }


def ep_workpaper_summary(source: str) -> dict[str, Any]:
    """科目审定表（报表项目级；无 TrialBalance 的入口返回空表 + reason）。"""
    from workbench.adjustment_overlay import edit_deltas, edit_state
    from workbench.engine.workpaper_report import build_audit_summary_sheet

    def build():
        ledger = _ledger(source)
        return build_audit_summary_sheet(ledger, deltas=edit_deltas(ledger))

    frame, cached, generated_at = _cached_entry(_cache_key("summary", source), build, source)
    data = {"kind": "audit_summary", **_rows(frame)}
    reason = (getattr(frame, "attrs", {}) or {}).get("reason")
    if reason:
        data["reason"] = str(reason)
    # 底稿页要能看出"调整分录被人工改过几行"，避免审定额与「调整与审定」口径脱节
    edits = edit_state(_ledger(source))
    if edits.get("edited_rows"):
        data["edits"] = edits
        data["edits_note"] = (
            f"调整分录已被人工修改 {edits['edited_rows']} 行；"
            "本表调整借/贷与期末审定已按新分录重算（小计行同步），"
            "影响测算、审定TB、审计报告与附注同口径（底稿库原件只读，不改写）"
        )
    data["snapshot"] = _snapshot(source, cached, generated_at)
    return data


def ep_workpaper_detail(source: str) -> dict[str, Any]:
    """明细表（按底稿分组）：``{sheets: {底稿名: {rows, total}}}``。"""
    from workbench.engine.workpaper_report import build_detail_sheets

    def build():
        return build_detail_sheets(_ledger(source))

    sheets, cached, generated_at = _cached_entry(_cache_key("detail", source), build, source)
    sheets = sheets or {}
    return {
        "kind": "detail_sheets",
        "count": len(sheets),
        "sheets": {str(name): _rows(frame) for name, frame in sheets.items()},
        "snapshot": _snapshot(source, cached, generated_at),
    }


def _parse_workpaper_id(raw: str | None) -> int:
    """解析 ``?id=``：缺失/空/非整数一律 ``ValueError``（HTTP 400）。"""
    text = str(raw).strip() if raw is not None else ""
    if not text:
        raise ValueError("缺少 id 参数（须为整数底稿 ID，例如 ?id=1204）")
    try:
        return int(text)
    except ValueError:
        raise ValueError(f"id 参数非法：{text!r}（须为整数底稿 ID，例如 ?id=1204）") from None


def ep_workpaper_item(source: str, raw_id: str | None) -> dict[str, Any]:
    """单份底稿详情（``build_workpaper_sheet`` + ``snapshot``）。

    ``id`` 缺失/非法 → ``ValueError``（400）；ID 不存在 → :class:`NotFoundError`（404）。
    """
    from workbench.engine.workpaper_report import (
        build_workpaper_sheet,
        workpaper_exists,
    )

    wid = _parse_workpaper_id(raw_id)
    project = _project_workspace()
    if project is not None:
        item = project.read_paper(wid, actor="web", source="web", reason="底稿详情打开")
        if item is None:
            raise NotFoundError(f"底稿 ID {wid} 不存在于当前项目")
        item["snapshot"] = _snapshot(source, False, "")
        return item
    ledger = _ledger(source)
    if not workpaper_exists(ledger, wid):
        from workbench.engine.generated_index import item_payload

        generated = item_payload(ledger, wid)
        if generated is not None:
            generated["snapshot"] = _snapshot(source, False, "")
            return generated
        raise NotFoundError(f"底稿 ID {wid} 不存在于该账套的底稿注册表")

    def build():
        return build_workpaper_sheet(ledger, wid, cell_root=_cell_edit_root())

    from workbench.engine.generated_workpapers import generated_stamp

    stamp = generated_stamp(ledger, wid)
    data, cached, generated_at = _cached_entry(
        _cache_key(f"sheet::{wid}::{stamp}", source), build, source)
    payload = dict(data)
    payload["snapshot"] = _snapshot(source, cached, generated_at)
    return payload


def ep_workpaper_workspace(source: str, raw_id: str | None) -> dict[str, Any]:
    """单份底稿的右侧工作区（方法 / 证据 / AI 上下文）聚合。

    一次返回三页签所需的确定性数据；AI 证据包带 ``ref`` 编号，供
    ``POST /api/ai/workpaper`` 做引用白名单校验。
    """
    from workbench.engine.workpaper_report import workpaper_exists
    from workbench.workspace import build_workspace

    wid = _parse_workpaper_id(raw_id)
    project = _project_workspace()
    if project is not None:
        rec = project.find(wid)
        if rec is None:
            raise NotFoundError(f"底稿 ID {wid} 不存在于当前项目")
        return {
            "meta": {"id": wid, "name": rec.get("name"), "index_no": rec.get("index_no")},
            "method": {"notes": ["本地项目底稿；四端可写，浅黄色仅为提示。"]},
            "evidence": {"documents": []},
            "ai": {},
            "snapshot": _snapshot(source, False, ""),
        }
    ledger = _ledger(source)
    if not workpaper_exists(ledger, wid):
        from workbench.engine.generated_index import get_paper

        rec = get_paper(ledger, wid)
        if rec is not None:
            return {
                "meta": {"id": wid, "name": rec.get("name"), "index_no": rec.get("index_no")},
                "method": {"notes": ["模板生成底稿，只读展示；修改请改模板输入后重新生成。"]},
                "evidence": {"documents": []},
                "ai": {},
                "snapshot": _snapshot(source, False, ""),
            }
        raise NotFoundError(f"底稿 ID {wid} 不存在于该账套的底稿注册表")

    # 附件变化必须让工作区缓存失效（否则刚挂接的证据在证据页看不到）
    attachments: list[dict[str, Any]] = []
    try:
        attachments = _doc_store(source).attachments_of(wid)
    except Exception as exc:  # noqa: BLE001 - 无文档库属正常状态
        logger.debug("读取底稿附件失败：%s", exc)
    att_key = ",".join(sorted(str(a.get("doc_id") or "") for a in attachments))

    def build() -> dict[str, Any]:
        from workbench.engine.workpaper_report import build_workpaper_index
        from workbench.materiality import payload as materiality_payload

        try:
            materiality = materiality_payload(
                ledger, store=_materiality_store(ledger, source))
        except Exception as exc:  # noqa: BLE001 - 重要性缺失不阻断工作区
            logger.debug("读取重要性失败：%s", exc)
            materiality = None
        try:
            from workbench.agents.llm import build_llm_client

            client = build_llm_client()
            model, is_mock = str(getattr(client, "model", "")), bool(client.is_mock)
        except Exception:  # noqa: BLE001
            model, is_mock = "", True
        return build_workspace(
            ledger,
            wid,
            index=build_workpaper_index(ledger),
            cell_root=_cell_edit_root(),
            attachments=attachments,
            materiality=materiality,
            model=model,
            is_mock=is_mock,
        )

    data, cached, generated_at = _cached_entry(
        _cache_key(f"workspace::{wid}::{att_key}", source), build, source
    )
    payload = dict(data)
    payload["snapshot"] = _snapshot(source, cached, generated_at)
    return payload


def ep_post_ai_workpaper(source: str, body: dict[str, Any]) -> dict[str, Any]:
    """底稿级结构化 AI 判断（``action=judge|gaps|procedures|conclusion``）。

    与 ``/api/ai/chat`` 不同：本端点强制严格 Schema + 证据引用白名单，
    输出直接供右栏 AI 页签渲染卡片；Schema 失败重试一次，仍失败返回 400。
    """
    from workbench.ai_workpaper import run_workpaper_ai
    from workbench.engine.workpaper_report import (
        build_workpaper_index,
        workpaper_exists,
    )

    if not isinstance(body, dict):
        raise ValueError("请求体必须是 JSON 对象")
    action = str(body.get("action") or "").strip()
    question = str(body.get("question") or "").strip()[:2000]
    wid = _parse_workpaper_id(str(body.get("workpaper_id") or body.get("id") or ""))

    ledger = _ledger(source)
    if not workpaper_exists(ledger, wid):
        raise NotFoundError(f"底稿 ID {wid} 不存在于该账套的底稿注册表")

    index = _cached(
        _cache_key("index", source), lambda: build_workpaper_index(ledger), source
    )
    return run_workpaper_ai(ledger, wid, action, question=question, index=index)


def ep_ai_tasks_get(source: str, raw_workpaper_id: str | None) -> dict[str, Any]:
    """AI 确认台账（``?workpaper_id=`` 可按底稿过滤）。"""
    from workbench.ai_tasks import store_for

    data = store_for(source, _ai_tasks_root()).load()
    raw = str(raw_workpaper_id).strip() if raw_workpaper_id is not None else ""
    if raw:
        try:
            wid = int(raw)
        except ValueError:
            raise ValueError(f"workpaper_id 非法：{raw!r}") from None
        data = dict(data)
        data["tasks"] = [t for t in data["tasks"] if int(t.get("workpaper_id") or 0) == wid]
        data["total"] = len(data["tasks"])
    return data


def ep_post_ai_tasks(source: str, body: dict[str, Any]) -> dict[str, Any]:
    """创建 AI 待办，或确认/驳回（``op=create|decide``，乐观锁 ``base_revision``）。"""
    from workbench.ai_tasks import store_for

    if not isinstance(body, dict):
        raise ValueError("请求体必须是 JSON 对象")
    op = str(body.get("op") or "").strip()
    store = store_for(source, _ai_tasks_root())
    base_revision = str(body.get("base_revision") or "")

    if op == "create":
        wid = _parse_workpaper_id(str(body.get("workpaper_id") or ""))
        result = body.get("result")
        if not isinstance(result, dict):
            raise ValueError("result 必须是结构化 AI 结果对象")
        return store.create_task(
            workpaper_id=wid,
            result=result,
            index_no=str(body.get("index_no") or ""),
            workpaper=str(body.get("workpaper") or ""),
            evidence=body.get("evidence") if isinstance(body.get("evidence"), list) else None,
            model=str(body.get("model") or ""),
            is_mock=bool(body.get("is_mock")),
            user=str(body.get("user") or ""),
            base_revision=base_revision,
        )
    if op == "decide":
        return store.decide(
            str(body.get("task_id") or ""),
            str(body.get("decision") or ""),
            user=str(body.get("user") or ""),
            reason=str(body.get("reason") or ""),
            base_revision=base_revision,
        )
    raise ValueError("op 非法（须为 create/decide）")


def ep_workpaper_refs(source: str, raw_id: str | None) -> dict[str, Any]:
    """底稿引用关系（M6）：所属组 / 组首 / 出·入引用 + ``snapshot``。

    **只展示可证实的关系**：源账套无显式交叉引用时，仅返回结构关系（同组/组首），
    并在 ``notes`` 中写明；不臆造原版引线。
    """
    from workbench.engine.workpaper_report import workpaper_exists
    from workbench.references import build_reference_index, refs_of

    wid = _parse_workpaper_id(raw_id)
    project = _project_workspace()
    if project is not None:
        if project.find(wid) is None:
            raise NotFoundError(f"底稿 ID {wid} 不存在于当前项目")
        return {
            "kind": "workpaper_refs",
            "id": wid,
            "refs": [],
            "notes": ["项目模式暂不提供账套内引用关系；底稿间关系后续由项目索引维护。"],
            "snapshot": _snapshot(source, False, ""),
        }
    ledger = _ledger(source)
    if not workpaper_exists(ledger, wid):
        raise NotFoundError(f"底稿 ID {wid} 不存在于该账套的底稿注册表")

    def build():
        return build_reference_index(ledger)

    index, cached, generated_at = _cached_entry(
        _cache_key("workpaper_refs", source), build, source
    )
    data = {"kind": "workpaper_refs", "id": wid, **refs_of(index, wid)}
    data["snapshot"] = _snapshot(source, cached, generated_at)
    return data


def _cell_edit_root() -> Path:
    """覆盖层根目录（测试可 monkeypatch 模块级 ``CELL_EDIT_ROOT``）。"""
    if CELL_EDIT_ROOT is not None:
        return Path(CELL_EDIT_ROOT)
    from workbench.engine.workpaper_editor import CELL_EDIT_ROOT as default_root

    return default_root


def _ai_tasks_root() -> Path:
    """AI 台账根目录（测试可 monkeypatch 模块级 ``AI_TASKS_ROOT``）。"""
    if AI_TASKS_ROOT is not None:
        return Path(AI_TASKS_ROOT)
    from workbench.ai_tasks import AI_TASKS_ROOT as default_root

    return default_root


def _cell_store(ledger: Any):
    """按账套指纹构造覆盖层存储（只写 ``输出/底稿编制``，不碰账套）。"""
    from workbench.engine.workpaper_editor import CellEditStore, account_fingerprint

    return CellEditStore(
        _cell_edit_root(), account_fingerprint(getattr(ledger, "source", ""))
    )


def ep_workpaper_editable(source: str, raw_id: str | None) -> dict[str, Any]:
    """可编辑单元格白名单（M2E）：``{id, revision, total, cells, snapshot}``。

    每格 ``value`` 取覆盖层值（无覆盖则为空串），``edited`` 标记是否已编辑。
    白名单本身只依赖账套（只读），但 ``value`` 依赖覆盖层，故缓存键带 revision。
    """
    from workbench.engine.workpaper_cells import editable_cells
    from workbench.engine.workpaper_report import workpaper_exists

    wid = _parse_workpaper_id(raw_id)
    project = _project_workspace()
    if project is not None:
        rec = project.find(wid)
        if rec is None:
            raise NotFoundError(f"底稿 ID {wid} 不存在于当前项目")
        grid = project.cells(rec)
        editable = [
            {"row": row["row"], "col": cell["col"], "value": str(cell["value"]), "edited": False}
            for row in grid["rows"]
            for cell in row["cells"]
        ]
        return {
            "id": wid,
            "revision": str(project.load_index().get("revision", 0)),
            "total": len(editable),
            "cells": editable,
            "snapshot": _snapshot(source, False, ""),
        }
    ledger = _ledger(source)
    if not workpaper_exists(ledger, wid):
        from workbench.engine.generated_index import get_paper

        if get_paper(ledger, wid) is not None:
            return {"id": wid, "revision": "", "total": 0, "cells": [],
                    "snapshot": _snapshot(source, False, "")}
        raise NotFoundError(f"底稿 ID {wid} 不存在于该账套的底稿注册表")

    payload = _cell_store(ledger).load()
    cells: list[dict[str, Any]] = []
    for item in editable_cells(ledger, wid):
        entry = payload["cells"].get(f"{wid}:{item['row']}:{item['col']}")
        cells.append({
            "row": item["row"],
            "col": item["col"],
            "value": str(entry.get("value") or "") if entry else "",
            "edited": entry is not None,
        })

    revision = str(payload.get("revision") or "")
    data, cached, generated_at = _cached_entry(
        _cache_key(f"editable::{wid}::{revision}", source), lambda: cells, source)
    return {
        "id": wid,
        "revision": revision,
        "total": len(data),
        "cells": data,
        "snapshot": _snapshot(source, cached, generated_at),
    }


def ep_put_cell(source: str, body: dict[str, Any]) -> dict[str, Any]:
    """提交单元格编辑（M2E）：校验 revision/白名单/数值列后原子落盘覆盖层。

    失败时抛 :class:`CellEditError`（403/400）或 :class:`EditConflictError`（409），
    由 HTTP 层映射；本函数不直接返回错误结构。
    """
    from workbench.engine.workpaper_report import workpaper_exists

    if not isinstance(body, dict):
        raise ValueError("请求体必须是 JSON 对象")

    raw_id = body.get("id")
    if isinstance(raw_id, bool) or not isinstance(raw_id, (int, str)):
        raise ValueError("缺少或非法的 id（须为整数底稿 ID）")
    try:
        wid = int(raw_id)
    except (TypeError, ValueError):
        raise ValueError(f"id 参数非法：{raw_id!r}（须为整数底稿 ID）") from None

    if "base_revision" not in body:
        raise ValueError("缺少 base_revision（首次提交传空串）")
    base_revision = body.get("base_revision")
    if not isinstance(base_revision, str):
        raise ValueError("base_revision 必须是字符串（首次提交传空串）")

    edits = body.get("edits")
    if not isinstance(edits, list):
        raise ValueError("edits 必须是数组：[{row, col, value, reason}]")
    user = body.get("user", "")
    if user is not None and not isinstance(user, str):
        raise ValueError("user 必须是字符串")

    project = _project_workspace()
    if project is not None:
        rec = project.find(wid)
        if rec is None:
            raise NotFoundError(f"底稿 ID {wid} 不存在于当前项目")
        from openpyxl.utils import get_column_letter

        updates: dict[str, Any] = {}
        for edit in edits:
            if not isinstance(edit, dict):
                raise ValueError("edits 每项必须是 {row, col, value, reason}")
            row = int(edit.get("row") or 0)
            col = int(edit.get("col") or 0)
            if row <= 0 or col <= 0:
                raise ValueError("edits 的 row/col 必须为正整数")
            updates[f"{get_column_letter(col)}{row}"] = edit.get("value")
        result = project.write_paper(
            wid, updates, actor=str(user or "web"), source="web",
            reason="网页单元格编辑", base_hash="",
        )
        return {"id": wid, "revision": str(result["revision"]), "applied": len(updates)}

    ledger = _ledger(source)
    if not workpaper_exists(ledger, wid):
        from workbench.engine.generated_index import get_paper

        if get_paper(ledger, wid) is not None:
            raise ValueError("模板生成底稿为只读；请修改模板输入后重新生成")
        raise NotFoundError(f"底稿 ID {wid} 不存在于该账套的底稿注册表")

    result = _cell_store(ledger).apply(
        base_revision, edits, str(user or ""), workpaper_id=wid, ledger=ledger
    )
    # 覆盖层变化不影响账套版本戳，但会改变 /item 与 /editable 的产出：主动失效结果缓存
    with _lock:
        _purge_results_locked(source)
    return {"id": wid, "revision": result["revision"], "applied": result["applied"]}


# --------------------------------------------------------------------------- #
# 本地项目包（项目模式）
# --------------------------------------------------------------------------- #
def _project_rows(project: Any) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for paper in project.papers():
        rows.append({
            "底稿ID": paper.get("id"),
            "底稿名称": paper.get("name"),
            "审计事项": paper.get("account") or "",
            "文件夹": "本地项目底稿",
            "索引号": paper.get("index_no") or "",
            "复核人": paper.get("reviewer") or "",
            "复核日期": paper.get("review_date") or "",
            "是否内置": False,
            "编制人": paper.get("preparer") or "",
            "编制日期": paper.get("prepare_date") or "",
            "工作底稿类别": paper.get("category") or "实质性程序",
            "工作底稿类别序号": int(paper.get("category_order") or 1),
            "二级分类": paper.get("subcategory") or "其他",
            "分类依据": "本地项目包",
            "分组码": str(paper.get("group_code") or paper.get("category") or "X")[:1],
            "科目编码": str(paper.get("account_code") or ""),
            "科目名称": str(paper.get("account_name") or ""),
            "工作表角色": paper.get("role") or "其他",
            "角色序": int(paper.get("role_order") or 9),
            "新索引号": paper.get("index_no") or "",
            "索引号别名": "",
            "应有": paper.get("required", True),
            "关联科目": paper.get("related") or "",
        })
    return {
        "rows": rows,
        "total": len(rows),
        "attrs": {
            "available": True,
            "synthetic": True,
            "project": str(project.root),
            "reason": "",
        },
    }


def _require_project() -> Any:
    project = _project_workspace()
    if project is None:
        raise NotFoundError("当前服务未打开本地项目；请先调用 POST /api/project/open")
    return project


def ep_project_state() -> dict[str, Any]:
    return _require_project().summary()


def ep_project_papers() -> dict[str, Any]:
    project = _require_project()
    index = project.load_index()
    return {"papers": project.papers(), "revision": index.get("revision", 0)}


def ep_project_paper(raw_id: str | None, query: dict[str, list[str]] | None = None) -> dict[str, Any]:
    project = _require_project()
    wid = _parse_workpaper_id(raw_id)
    q = query or {}
    actor = (q.get("actor") or ["web"])[0]
    source = (q.get("source") or ["web"])[0]
    include_formulas = str((q.get("formulas") or [""])[0]).lower() in ("1", "true", "yes")
    item = project.read_paper(
        wid, actor=actor, source=source, reason="项目底稿打开",
        include_formulas=include_formulas)
    if item is None:
        raise NotFoundError(f"底稿 ID {wid} 不存在于当前项目")
    item["snapshot"] = _snapshot("", False, "")
    return item


def ep_project_open(body: dict[str, Any], query: dict[str, list[str]] | None = None) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise ValueError("请求体必须是 JSON 对象")
    q = query or {}
    path = str(body.get("path") or (q.get("path") or [""])[0] or "").strip()
    if not path:
        raise ValueError("缺少项目路径 path")
    workspace = _set_project_root(path)
    actor = str(body.get("actor") or "web")
    source = str(body.get("source") or "web")
    workspace.append_event("project.open", str(workspace.root), actor=actor, source=source,
                           reason=str(body.get("reason") or ""))
    workspace.update_memory("打开本地项目", artifacts=["项目.json", "底稿/index.json"])
    return workspace.summary()


def ep_project_write(body: dict[str, Any]) -> dict[str, Any]:
    project = _require_project()
    if not isinstance(body, dict):
        raise ValueError("请求体必须是 JSON 对象")
    wid = int(body.get("id") or body.get("paper_id") or 0)
    cells = body.get("cells") or {}
    formulas = body.get("formulas") or {}
    if not isinstance(cells, dict) or not isinstance(formulas, dict):
        raise ValueError("cells / formulas 必须是 {单元格: 值} 对象")
    if not cells and not formulas:
        raise ValueError("cells 或 formulas 至少提供一个")
    return project.write_paper(
        wid,
        cells,
        formulas=formulas,
        recalc=bool(body.get("recalc", bool(formulas))),
        actor=str(body.get("actor") or "web"),
        source=str(body.get("source") or "web"),
        reason=str(body.get("reason") or ""),
        base_hash=str(body.get("base_hash") or ""),
        base_structure=str(body.get("base_structure") or ""),
    )


def ep_project_structure(raw_id: str | None) -> dict[str, Any]:
    project = _require_project()
    return project.structure_info(_parse_workpaper_id(raw_id))


def ep_project_structure_post(body: dict[str, Any]) -> dict[str, Any]:
    project = _require_project()
    if not isinstance(body, dict):
        raise ValueError("请求体必须是 JSON 对象")
    wid = int(body.get("id") or body.get("paper_id") or 0)
    return project.apply_structure(
        wid,
        body.get("ops"),
        dry_run=bool(body.get("dry_run", False)),
        base_structure=str(body.get("base_structure") or ""),
        allow_formula_break=bool(body.get("allow_formula_break", False)),
        actor=str(body.get("actor") or "web"),
        source=str(body.get("source") or "web"),
        reason=str(body.get("reason") or ""),
    )


def ep_project_region_post(body: dict[str, Any]) -> dict[str, Any]:
    project = _require_project()
    if not isinstance(body, dict):
        raise ValueError("请求体必须是 JSON 对象")
    wid = int(body.get("id") or body.get("paper_id") or 0)
    if isinstance(body.get("region"), dict):
        region = dict(body["region"])
    else:
        region = {key: body.get(key) for key in
                  ("sheet", "range", "input_ranges", "protected_ranges")
                  if body.get(key) is not None}
    return project.save_region(
        wid,
        region,
        apply_mark=bool(body.get("apply_mark", True)),
        color=str(body.get("color") or "FFFFF2CC"),
        actor=str(body.get("actor") or "web"),
        source=str(body.get("source") or "web"),
        reason=str(body.get("reason") or ""),
    )


def ep_project_mark(body: dict[str, Any]) -> dict[str, Any]:
    project = _require_project()
    if not isinstance(body, dict):
        raise ValueError("请求体必须是 JSON 对象")
    wid = int(body.get("id") or body.get("paper_id") or 0)
    cell_range = str(body.get("range") or body.get("cell_range") or "").strip()
    if not cell_range:
        raise ValueError("缺少 range（如 B9:H25）")
    return project.mark_region(
        wid,
        cell_range,
        color=str(body.get("color") or "FFFFF2CC"),
        actor=str(body.get("actor") or "web"),
        source=str(body.get("source") or "web"),
        reason=str(body.get("reason") or ""),
    )


def ep_project_review(body: dict[str, Any], source: str = "") -> dict[str, Any]:
    project = _require_project()
    if not isinstance(body, dict):
        raise ValueError("请求体必须是 JSON 对象")
    wid = int(body.get("id") or body.get("paper_id") or 0)
    # 待办门禁（human-answer-todo C6）：该底稿有未答复 → 拒绝复核通过并返回编号
    from workbench.todo_store import TodoGateError, store_for
    unanswered = store_for(source).unanswered_ids(workpaper_id=wid)
    if unanswered:
        raise TodoGateError(unanswered, f"底稿 {wid} 复核")
    reviewer = str(body.get("reviewer") or body.get("actor") or "web")
    return project.review_paper(
        wid,
        reviewer=reviewer,
        source=str(body.get("source") or "web"),
        reason=str(body.get("reason") or ""),
    )


def ep_project_event(body: dict[str, Any]) -> dict[str, Any]:
    project = _require_project()
    if not isinstance(body, dict):
        raise ValueError("请求体必须是 JSON 对象")
    action = str(body.get("action") or "").strip()
    if not action:
        raise ValueError("缺少 action")
    extra = {k: v for k, v in body.items()
             if k not in {"action", "target", "actor", "source", "reason"}}
    return project.append_event(
        action,
        str(body.get("target") or ""),
        actor=str(body.get("actor") or "web"),
        source=str(body.get("source") or "web"),
        reason=str(body.get("reason") or ""),
        **extra,
    )


def ep_project_close() -> dict[str, Any]:
    global _project_root
    _project_root = ""
    return {"closed": True}


def ep_workpaper_coverage(source: str) -> dict[str, Any]:
    """底稿内容覆盖统计（``build_workpaper_coverage`` + ``snapshot``）。"""
    from workbench.engine.workpaper_report import build_workpaper_coverage

    def build():
        return build_workpaper_coverage(_ledger(source))

    data, cached, generated_at = _cached_entry(
        _cache_key("coverage", source), build, source)
    payload = dict(data)
    payload["snapshot"] = _snapshot(source, cached, generated_at)
    return payload


def ep_workpaper_gaps(source: str) -> dict[str, Any]:
    """空态底稿清单：逐份原因 + 可执行补数路径（P-01）。"""
    from workbench.engine.workpaper_report import build_workpaper_gaps

    def build():
        return build_workpaper_gaps(_ledger(source))

    data, cached, generated_at = _cached_entry(
        _cache_key("gaps", source), build, source)
    payload = dict(data)
    payload["snapshot"] = _snapshot(source, cached, generated_at)
    return payload


def ep_workpaper_edit_log(source: str, raw_id: str | None) -> dict[str, Any]:
    """单元格编辑留痕（P-08）：只读 ``edit_log.jsonl``，按底稿过滤。"""
    import json as _json

    wid = _parse_workpaper_id(raw_id)
    ledger = _ledger(source)
    store = _cell_store(ledger)
    path = store.log_path
    if not path.is_file():
        return {"id": wid, "entries": [], "note": "该底稿尚无编辑留痕"}
    entries: list[dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        return {"id": wid, "entries": [], "note": f"留痕读取失败：{exc}"}
    for line in lines[-2000:]:
        try:
            row = _json.loads(line)
        except ValueError:
            continue
        try:
            if int(row.get("workpaper_id")) != wid:
                continue
        except (TypeError, ValueError):
            continue
        entries.append(row)
    return {
        "id": wid,
        "entries": _jsonable(entries[-500:]),
        "total": len(entries),
        "note": "" if entries else "该底稿尚无编辑留痕",
    }


def ep_comm_confirmation(source: str) -> dict[str, Any]:
    """调整事项确认单（M-COMM / C-01）。"""
    from workbench.comm import build_confirmation

    return build_confirmation(_ledger(source))


def ep_post_comm_confirmation(source: str, body: dict[str, Any]) -> dict[str, Any]:
    """逐组确认/驳回调整事项（只写输出目录，不改账套）。"""
    from workbench.comm import save_confirmation

    return save_confirmation(_ledger(source), body)


def ep_post_comm_entries(source: str, body: dict[str, Any]) -> dict[str, Any]:
    """人工修改调整分录（科目/借/贷/说明）并返回重算后的确认单。

    修改落在 ``输出/调整确认/<指纹>/adjustment_edits.json``，不回写账套；
    保存后清空结果缓存，使影响测算 / 审定 TB / 报表 / 报告 / 底稿审定表**同步重算**。
    """
    from workbench.comm import save_adjustment_entries

    result = save_adjustment_entries(_ledger(source), body)
    _invalidate_results(source)
    return result


def ep_post_comm_entries_create(source: str, body: dict[str, Any]) -> dict[str, Any]:
    """从零新增调整分录（`.ecpa` 无调整组时使用）。"""
    payload = dict(body or {})
    payload["create"] = True
    return ep_post_comm_entries(source, payload)


def ep_post_comm_entries_restore(source: str, body: dict[str, Any]) -> dict[str, Any]:
    """撤销全部人工修改，恢复账套原始调整分录。"""
    from workbench.comm import restore_adjustment_entries

    actor = str((body or {}).get("actor") or "")
    result = restore_adjustment_entries(_ledger(source), actor=actor)
    _invalidate_results(source)
    return result


def _invalidate_results(source: str) -> None:
    """清空该账套的结果缓存（报表/报告/汇总等），让调整改动立即反映到所有页面。"""
    try:
        with _lock:
            stale = [key for key, src in _result_sources.items() if src == source]
            for key in stale:
                _result_cache.pop(key, None)
                _result_sources.pop(key, None)
    except Exception:
        logger.warning("清理结果缓存失败：%s", source, exc_info=True)


def ep_comm_audited_tb(source: str) -> dict[str, Any]:
    """审定试算平衡表 + 门禁（M-COMM / C-02）。"""
    from workbench.comm import build_audited_tb

    return build_audited_tb(_ledger(source))


def ep_systems() -> dict[str, Any]:
    """会计制度能力矩阵（35 套：3 套已实测 / 32 套未实测）。"""
    from workbench.accounting_standard import list_systems, system_info

    rows = []
    for item in list_systems(tier=None):
        info = system_info(item["system"])
        rows.append({
            **item,
            "verified_by": info.get("verified_by", ""),
            "verification_note": info.get("verification_note", ""),
            "income_statement_name": info.get("income_statement_name", ""),
            "equity_label": info.get("equity_label", ""),
        })
    return {
        "kind": "accounting_systems",
        "rows": rows,
        "total": len(rows),
        "verified": sum(1 for row in rows if row["tier"] == "verified"),
        "reference": sum(1 for row in rows if row["tier"] == "reference"),
        "note": "reference 档材料齐备但未经真实账套实测：可显式选用，不参与自动识别。",
    }


def ep_vendors() -> dict[str, Any]:
    """厂商接口能力矩阵（35 个：14 支持 / 21 不支持）。"""
    from workbench.data.vendor import load_vendors

    rows = [{
        "index": vendor.index,
        "code": vendor.code,
        "name": vendor.name,
        "family": vendor.family,
        "file_exts": list(vendor.file_exts),
        "supported": bool(vendor.supported),
        "notes": vendor.notes,
    } for vendor in load_vendors()]
    return {
        "kind": "vendor_interfaces",
        "rows": rows,
        "total": len(rows),
        "supported": sum(1 for row in rows if row["supported"]),
        "unsupported": sum(1 for row in rows if not row["supported"]),
        "note": "不支持的接口会显式报错并给出原因，不降级伪造数据；"
                "请先用原软件导出 Excel / 国标 XML / 凭证文本，再走导入向导。",
    }


def ep_report(source: str, query: dict[str, list[str]]) -> dict[str, Any]:
    """审计报告草稿（E-03）：意见 + 门禁 + markdown。"""
    from workbench.api_report import build_report

    is_test = (query.get("is_test") or [""])[0].lower() in ("1", "true", "yes", "on")
    result = build_report(_ledger(source), is_test=is_test)
    _persist_report_verdict(source, result.get("gate") or {})
    return result


def _persist_report_verdict(source: str, gate: dict[str, Any]) -> None:
    """报告门禁评估持久化（总览门禁列只读消费；写失败仅告警）。"""
    from workbench import project_overview

    project_overview.write_gate_verdict(source, "report", {
        "ready": bool(gate.get("ready")),
        "reasons": list(gate.get("reasons") or []),
    })


def ep_post_report_docx(source: str, body: dict[str, Any]) -> dict[str, Any]:
    """导出审计报告 DOCX（写 输出/审计报告/，不回写账套）。"""
    from workbench.api_report import export_docx

    is_test = bool(body.get("is_test")) if isinstance(body, dict) else False
    result = export_docx(_ledger(source), is_test=is_test)
    _persist_report_verdict(source, result.get("gate") or {})
    return result


def ep_notes(source: str) -> dict[str, Any]:
    """财务报表附注（E-02）。"""
    from workbench.api_report import build_notes

    return build_notes(_ledger(source))


def ep_workpaper_masters(query: dict[str, list[str]]) -> dict[str, Any]:
    """底稿母版清单（P-07）。"""
    from workbench.engine.wp_generate import list_masters

    kind = (query.get("kind") or [""])[0].strip()
    rows = list_masters(kind or None)
    return {"kind": "workpaper_masters", "rows": rows, "total": len(rows)}


def ep_baseline() -> dict[str, Any]:
    """事务所模板基线状态（M1 + 套件清单哈希层；模板固定收口 2026-11-22）。

    基线缺失/损坏/签名不符都按 **红态** 返回（``missing=True`` /
    ``signature_valid=False``），绝不静默放行——基线是门禁，不是装饰。
    """
    from workbench.special.firm_baseline import (
        BaselineError,
        load_baseline,
        verify_signature,
        verify_suite_files,
    )

    try:
        baseline = load_baseline()
    except BaselineError as exc:
        return {"kind": "firm_baseline", "baseline_id": None, "missing": True,
                "version": None, "issued_by": None, "issued_at": None,
                "suites": [], "master_count": 0, "signature_valid": False,
                "suite_files": None, "error": str(exc)}
    return {"kind": "firm_baseline",
            "baseline_id": baseline.get("baseline_id"),
            "version": baseline.get("version"),
            "issued_by": baseline.get("issued_by"),
            "issued_at": baseline.get("issued_at"),
            "suites": baseline.get("suites") or [],
            "master_count": len(baseline.get("masters") or {}),
            "signature_valid": verify_signature(baseline),
            "suite_files": verify_suite_files(baseline)}


def ep_baseline_deviation(query: dict[str, list[str]]) -> dict[str, Any]:
    """模板偏离对账（M3）：生成台账里的母版 vs 事务所基线（警示不阻断）。"""
    from workbench.special.firm_baseline import (
        BaselineError,
        deviation_report,
        used_masters_from_ledger,
    )

    used = used_masters_from_ledger(ledger_dir=_project_base(_q1(query, "source"), "底稿生成"))
    extra = (query.get("used") or [""])[0]
    if extra:
        used = used + [item.strip() for item in extra.split(",") if item.strip()]
    try:
        report = deviation_report(used)
    except BaselineError as exc:
        return {"baseline_id": None, "missing": True, "error": str(exc),
                "standard": [], "non_standard": [], "is_clean": False,
                "ledger_masters": len(used)}
    report = dict(report)
    report["ledger_masters"] = len(used)
    report["ledger_note"] = ("偏离对账只覆盖经引擎生成的底稿台账；"
                             "台账为空表示本项目尚未通过引擎生成底稿")
    return report


def ep_post_workpaper_generate(source: str, body: dict[str, Any]) -> dict[str, Any]:
    """按母版 + 账套数据生成 xlsx 底稿（P-07）。"""
    from workbench.adjustment_overlay import effective_adjustments
    from workbench.engine.workpaper_editor import account_fingerprint
    from workbench.engine.wp_generate import generate_workpaper

    if not isinstance(body, dict):
        raise ValueError("请求体必须是 JSON 对象")
    master_id = str(body.get("master_id") or "").strip()
    if not master_id:
        raise ValueError("缺少 master_id")
    # MCP-13b（2026-11-19，方案 §2.6.3）：生成前校验母版是否在事务所基线内
    # （M2 套件锁定的服务端强制；越界 master_id 一律 400，不静默放行）。
    from workbench.special.firm_baseline import BaselineError, validate_master

    try:
        stamp = validate_master(master_id)
    except BaselineError as exc:
        raise ValueError(f"master_id 被基线拒绝：{exc}") from exc
    account = str(body.get("account") or "").strip()
    index_no = body.get("index_no")
    max_rows = body.get("max_rows")
    ledger = _ledger(source)
    fingerprint = account_fingerprint(getattr(ledger, "source", "") or "")
    target = resolve_out_path(fingerprint, base=_project_base(source, "底稿生成") or out_dir("底稿生成"))
    # 人工改过的调整分录要先落到内存账套，再生成底稿（账套文件本身仍只读）
    audited = ledger.model_copy(
        update={"adjustments": effective_adjustments(ledger)})
    result = generate_workpaper(
        master_id, audited, account, target,
        index_no=str(index_no) if index_no else None,
        max_rows=int(max_rows) if max_rows else None,
    )
    # 生成台账（M3 数据源，2026-11-22）：append-only 落在输出区，不碰账套源文件
    from workbench.special.firm_baseline import record_generation

    ledger_path = record_generation(
        stamp["master_id"], stamp["sha256"], stamp["baseline_id"],
        account=account, index_no=str(index_no) if index_no else None,
        fingerprint=fingerprint, out_path=str(target),
        ledger_dir=_project_base(source, "底稿生成"))
    result["out_dir"] = str(target)
    result["ledger"] = str(ledger_path)
    result["baseline"] = {"baseline_id": stamp["baseline_id"],
                          "master_sha256": stamp["sha256"]}
    return result


def ep_post_workpaper_review_import(source: str, body: dict[str, Any]) -> dict[str, Any]:
    """Excel 导出件回灌签署/结论（P-05）。"""
    from workbench.engine.review_import import ReviewImportError, import_reviews

    if not isinstance(body, dict):
        raise ValueError("请求体必须是 JSON 对象")
    path = str(body.get("path") or "").strip()
    if not path:
        raise ValueError("缺少 path（服务器可读的导出目录）")
    try:
        return import_reviews(
            path,
            ledger=_ledger(source),
            force=bool(body.get("force")),
            dry_run=bool(body.get("dry_run")),
        )
    except ReviewImportError as exc:
        raise ValueError(str(exc)) from exc


def ep_recon_checklist(source: str) -> dict[str, Any]:
    """勾稽核查清单（失败项 → 核查任务）。"""
    from workbench.engine.workpaper_report import build_recon_checklist

    def build():
        return build_recon_checklist(_ledger(source))

    frame, cached, generated_at = _cached_entry(_cache_key("recon", source), build, source)
    return {
        "kind": "recon_checklist",
        **_rows(frame),
        "snapshot": _snapshot(source, cached, generated_at),
    }


# -- 重要性（M3）：只读基准 + 建议；确认才写 输出/重要性 --------------------- #
# -- 项目基本信息（立项·工作台）：可编辑，落盘在项目根 --------------------- #
#
# 分层约定（2026-12-04 按用户要求重构）：
#   程序文件（模板/母版/规则/A.11 索引）→ 永远在插件根 03_workbench/workbench，只读；
#   项目数据（底稿生成/重要性/待办/归档）→ 项目配置里的 ``data_root``（用户可改）；
#   项目配置本体（项目基本信息.json）→ 项目根，存“这个项目怎么放”的指针。
PROJECT_INFO_NAME = "项目基本信息.json"

#: 可编辑字段（白名单：多传的键一律忽略，不静默写脏）
PROJECT_INFO_FIELDS: tuple[str, ...] = (
    "project_name", "entity_name", "audit_year",
    "preparer", "prepare_date", "reviewer", "review_date",
    "data_root",
)

#: 项目数据目录下的标准子目录（首次设置数据目录时按需创建）
PROJECT_DATA_SUBDIRS: tuple[str, ...] = (
    "底稿生成", "重要性", "底稿编制", "底稿包", "待办", "底稿状态", "归档",
)


def _project_info_path(source: str = "") -> Path:
    """项目基本信息落盘位置：项目根 → 输出根（降级）。"""
    from workbench import project_overview as po

    rec = po.record_for(source) if source else None
    root = po.resolve_project_root(rec) if rec is not None else None
    base = root or _project_base(source) or out_dir()
    return Path(base) / PROJECT_INFO_NAME


def _project_info_defaults(source: str = "") -> dict[str, Any]:
    """从项目发现结果推默认值（**只做默认填充，不覆盖已存值**）。"""
    from workbench import project_overview as po

    rec = po.record_for(source) if source else None
    year = ""
    if rec is not None:
        year = str(rec.get("year") or "")
    if not year:
        import re

        hit = re.search(r"(20\d{2})", str(source or ""))
        year = hit.group(1) if hit else ""
    root = po.resolve_project_root(rec) if rec is not None else None
    default_data_root = str(Path(root) / po._subdir()) if root is not None else ""
    return {
        "project_name": str((rec or {}).get("label") or ""),
        "entity_name": str((rec or {}).get("client") or ""),
        "audit_year": year,
        "preparer": "", "prepare_date": "",
        "reviewer": "", "review_date": "",
        "data_root": default_data_root,
    }


def _resolve_data_root(source: str, raw: str, *, create: bool) -> Path:
    """把用户填的数据目录解析为绝对路径（相对路径以**项目根**为基准）。

    校验：不得落在只读根（corpus）或插件程序目录内；``create=True`` 时连同
    标准子目录（底稿生成/重要性/…）一并创建。失败抛 ``ValueError``（HTTP 400）。
    """
    from workbench import project_overview as po

    text = str(raw or "").strip()
    if not text:
        raise ValueError("数据目录不能为空")
    rec = po.record_for(source) if source else None
    project_root = po.resolve_project_root(rec) if rec is not None else None
    candidate = Path(text)
    if not candidate.is_absolute():
        if project_root is None:
            raise ValueError("未识别项目根，无法解释相对路径；请填绝对路径")
        candidate = Path(project_root) / candidate
    candidate = candidate.resolve()

    for readonly in po.READONLY_ROOTS:
        try:
            candidate.relative_to(Path(readonly).resolve())
            raise ValueError(f"数据目录不能放在只读区：{readonly}")
        except ValueError as exc:
            if "不能放在只读区" in str(exc):
                raise
    program_root = Path(__file__).resolve().parents[1]  # 03_workbench
    try:
        candidate.relative_to(program_root / "workbench")
        raise ValueError("数据目录不能放在插件程序目录内（模板/规则只读）")
    except ValueError as exc:
        if "插件程序目录" in str(exc):
            raise

    if candidate.exists() and not candidate.is_dir():
        raise ValueError(f"数据目录不是文件夹：{candidate}")
    if create:
        candidate.mkdir(parents=True, exist_ok=True)
        for sub in PROJECT_DATA_SUBDIRS:
            (candidate / sub).mkdir(parents=True, exist_ok=True)
    return candidate


def _read_project_info(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def ep_project_info(source: str) -> dict[str, Any]:
    """项目基本信息（立项·工作台）：已存值 + 默认值 + 生效值。

    说明：``effective`` 才是界面应展示的值（已存优先，缺省回落到默认），
    ``source_of`` 逐字段标明来源（``saved`` / ``default``），避免“这到底是谁填的”无法追溯。
    """
    path = _project_info_path(source)
    saved = _read_project_info(path)
    defaults = _project_info_defaults(source)
    effective, origin = {}, {}
    for key in PROJECT_INFO_FIELDS:
        value = str(saved.get(key) or "").strip()
        if value:
            effective[key] = value
            origin[key] = "saved"
        else:
            effective[key] = defaults.get(key, "")
            origin[key] = "default" if defaults.get(key) else "empty"
    return {
        "kind": "project_info",
        "path": str(path),
        "exists": path.is_file(),
        "fields": list(PROJECT_INFO_FIELDS),
        "effective": effective,
        "source_of": origin,
        "defaults": defaults,
        "saved": {k: saved.get(k, "") for k in PROJECT_INFO_FIELDS},
        "updated_at": str(saved.get("updated_at") or ""),
        "updated_by": str(saved.get("updated_by") or ""),
        "resolved_data_root": str(_resolved_out_root(source) or ""),
        "data_subdirs": list(PROJECT_DATA_SUBDIRS),
        "program_root": str(Path(__file__).resolve().parents[1] / "workbench"),
    }


def _resolved_out_root(source: str) -> Any:
    """当前实际生效的项目数据根（走 project_overview，含 data_root 覆盖）。"""
    try:
        from workbench import project_overview as po

        return po.out_root_for_source(source)
    except Exception:  # noqa: BLE001
        return None


def ep_post_project_info(source: str, body: dict[str, Any]) -> dict[str, Any]:
    """保存项目基本信息 / 数据目录（白名单字段，原子写，返回最新面板）。

    ``data_root`` 写入前会解析为绝对路径；``create_dirs=true`` 时连同标准子目录创建。
    """
    if not isinstance(body, dict):
        raise ValueError("请求体必须是 JSON 对象")
    updates = body.get("fields") if isinstance(body.get("fields"), dict) else body
    cleaned = {
        key: str(updates.get(key) or "").strip()
        for key in PROJECT_INFO_FIELDS if key in updates
    }
    if not cleaned:
        raise ValueError("没有可保存的字段（允许：" + "/".join(PROJECT_INFO_FIELDS) + "）")

    create_dirs = bool(body.get("create_dirs"))
    if "data_root" in cleaned:
        resolved = _resolve_data_root(source, cleaned["data_root"], create=create_dirs)
        cleaned["data_root"] = str(resolved)

    path = _project_info_path(source)
    data = _read_project_info(path)
    data.update(cleaned)
    data["updated_at"] = _now_iso()
    data["updated_by"] = str(body.get("user") or "web")[:40]
    stable = {k: v for k, v in data.items() if k in PROJECT_INFO_FIELDS or k.startswith("updated_")}

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(stable, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return ep_project_info(source)


def _materiality_root(source: str = "") -> Path:
    """重要性配置根目录（测试可 monkeypatch 模块级 ``MATERIALITY_ROOT``）。"""
    if MATERIALITY_ROOT is not None:
        return Path(MATERIALITY_ROOT)
    from workbench.materiality import DEFAULT_MATERIALITY_ROOT

    return _project_base(source, "重要性") or DEFAULT_MATERIALITY_ROOT


def _materiality_store(ledger: Any, source: str):
    """按账套指纹构造配置存储（复用 ``account_fingerprint``）。"""
    from workbench.engine.workpaper_editor import account_fingerprint
    from workbench.materiality import MaterialityStore

    return MaterialityStore(
        _materiality_root(source),
        account_fingerprint(getattr(ledger, "source", "") or source),
    )


def _parse_optional_float(raw: str | None, name: str) -> float | None:
    """解析可选的数值查询参数；空 → ``None``，非数值/非正数 → ``ValueError``（400）。"""
    text = str(raw).strip() if raw is not None else ""
    if not text:
        return None
    try:
        value = float(text)
    except (TypeError, ValueError):
        raise ValueError(f"{name} 参数非法：{text!r}（须为数值）") from None
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} 参数非法：{text!r}（须为正数）")
    return value


def _parse_optional_tier(raw: str | None) -> str | None:
    """解析可选的复杂度档位；空 → ``None``，非 L1/L2/L3 → ``ValueError``（400）。"""
    from workbench.assurance import TE_RATIO_BY_COMPLEXITY

    text = str(raw).strip() if raw is not None else ""
    if not text:
        return None
    if text not in TE_RATIO_BY_COMPLEXITY:
        raise ValueError(f"tier 参数非法：{text!r}（须为 L1/L2/L3）")
    return text


def ep_materiality(
    source: str,
    raw_pm: str | None = None,
    raw_tier: str | None = None,
    raw_system: str | None = None,
) -> dict[str, Any]:
    """重要性面板：已确认配置 + 门禁 + 基准 + 各档比例 + TE 建议 + ``snapshot``。

    ``pm`` / ``tier`` 仅用于计算建议值（**纯查询，不落库**）。
    ``system``：会计制度名或声明式报表模板文件路径（可选，缺省自动识别；自定义
    科目码账套须显式传，否则基准会按错误制度算——TD-0093）。
    """
    from workbench.materiality import payload

    pm = _parse_optional_float(raw_pm, "pm")
    tier = _parse_optional_tier(raw_tier)
    system = (raw_system or "").strip() or None
    ledger = _ledger(source)
    store = _materiality_store(ledger, source)

    def build():
        return payload(ledger, pm=pm, tier=tier, store=store, system=system)

    data, cached, generated_at = _cached_entry(
        _cache_key(f"materiality::{pm}::{tier}::{system or ''}", source), build, source
    )
    result = dict(data)
    result["snapshot"] = _snapshot(source, cached, generated_at)
    return result


def ep_cache_invalidate(source: str, body: dict[str, Any]) -> dict[str, Any]:
    """G1（2026-11-19）：清空该账套的结果缓存。

    MCP 回滚直接还原文件、不经 API 写路径——服务进程的结果缓存会停留在
    回滚前状态（重要性门禁残留即此症状）。回滚工具在还原后调用本端点。
    """
    _invalidate_results(source)
    return {"kind": "cache_invalidated", "source": source}


def ep_post_materiality(source: str, body: dict[str, Any],
                        raw_system: str | None = None) -> dict[str, Any]:
    """审计师确认重要性：校验 → 原子落盘 → 返回确认后的面板负载。

    ``MaterialityError`` 由 HTTP 层映射为 400；成功后清空该账套的结果缓存，
    避免门禁状态在其他端点中陈旧。``system`` 同 GET（决定回传的基准口径）。
    """
    from workbench.materiality import confirm

    if not isinstance(body, dict):
        raise ValueError("请求体必须是 JSON 对象")
    system = (raw_system or "").strip() or None
    ledger = _ledger(source)
    store = _materiality_store(ledger, source)
    data = confirm(ledger, body, store=store, system=system)
    with _lock:
        _purge_results_locked(source)
    return data


def ep_misstatement(source: str) -> dict[str, Any]:
    """候选错报台账（M4）：勾稽失败项 + 重要性评级 + 镜像重复标记。

    **纯派生**：不写盘、不改账套；6100 底稿仍是空壳，本端点是其"派生数据区"。
    """
    from workbench.misstatement import build_candidates

    ledger = _ledger(source)

    def build():
        return build_candidates(ledger)

    data, cached, generated_at = _cached_entry(
        _cache_key("misstatement", source), build, source
    )
    result = dict(data)
    result["snapshot"] = _snapshot(source, cached, generated_at)
    return result


def ep_checkerrmsg(source: str) -> dict[str, Any]:
    """原版勾稽结果对账（M5）：底稿库 ``CheckErrMsg`` ↔ 我方引擎**逐值比对**。

    这是唯一能独立验证"我方取数是否正确"的**第三方口径**：``Value1/Value2``
    是原版软件运行时留下的两侧数值，不是我们算出来的。

    **纯派生**：不写盘、不改账套。
    """
    from workbench.engine.bridge import CrossSystemBridge

    ledger = _ledger(source)

    def build():
        result = CrossSystemBridge(ledger, ledger).reconcile_check_results()
        # 统计口径在 ``AnalysisResult.attrs``（bridge 未写进 DataFrame.attrs），
        # 故先取结果级 attrs，缺失时再回退到 frame.attrs。
        attrs = dict(getattr(result, "attrs", {}) or {})
        if not attrs:
            attrs = dict(getattr(result.frame, "attrs", {}) or {})
        notes = list(attrs.pop("notes", []) or [])
        return {
            "kind": "checkerrmsg_reconcile",
            **_rows(result.frame),
            "summary": attrs,
            "notes": notes,
        }

    data, cached, generated_at = _cached_entry(
        _cache_key("checkerrmsg", source), build, source
    )
    result = dict(data)
    result["snapshot"] = _snapshot(source, cached, generated_at)
    return result


# -- LLM 接入配置（M8）；密钥只写 .env，接口只回掩码 ------------------------- #
def ep_llm_status() -> dict[str, Any]:
    """当前模型配置 + 运行时模式（真实 / MOCK）。

    **不返回明文密钥**；``key_masked`` 形如 ``sk-****abcd``。
    """
    from workbench.graph.nodes import runtime
    from workbench.llm_config import read_settings

    settings = read_settings()
    llm = runtime.get_llm()
    return {
        "kind": "llm_config",
        **settings.as_dict(),
        "mock": bool(llm.is_mock),
        "runtime_model": llm.model,
        "runtime_base_url": llm.base_url,
        "stats": dict(llm.stats),
        "notice": (
            "MOCK 模式：未配置密钥或端点不可达，LLM 节点返回结构合法的确定性基线，"
            "不代表真实推理。"
            if llm.is_mock else
            "真实模式：LLM 节点将调用该端点；产物仍须通过铁律闸门。"
        ),
    }


def ep_ocr_status() -> dict[str, Any]:
    """本地 OCR 能力与策略（供界面显示"资料是否只在本机处理"）。"""
    from workbench import ocr as local_ocr
    from workbench.docs_ingest import _ocr_mode

    mode, local_only = _ocr_mode()
    return {
        "available": local_ocr.available(),
        "engine": local_ocr.engine_name(),
        "mode": mode,
        "local_only": local_only,
        "notice": (
            "本地 OCR 可用：图片/扫描件在本机识别，不上传。"
            if local_ocr.available() else
            "本地 OCR 不可用：请安装 `rapidocr-onnxruntime`；当前将按策略回退云端多模态。"
        ),
    }


def ep_post_llm(body: dict[str, Any]) -> dict[str, Any]:
    """保存模型配置到 ``03_workbench/.env``，并让运行时立即生效。"""
    from workbench.config import reload_settings
    from workbench.graph.nodes import runtime
    from workbench.llm_config import save_settings

    api_key = body.get("api_key")
    base_url = body.get("base_url")
    model = body.get("model")
    path = save_settings(
        api_key=(str(api_key) if api_key is not None else None),
        base_url=(str(base_url) if base_url is not None else None),
        model=(str(model) if model is not None else None),
    )
    reload_settings()
    runtime.reset_llm()
    result = dict(ep_llm_status())
    result["saved"] = True
    result["env_file"] = str(path)
    return result


def ep_post_llm_test(body: dict[str, Any]) -> dict[str, Any]:
    """连通自检（可测试尚未保存的配置）。返回结果不含明文密钥。"""
    from workbench.llm_config import probe_connection

    return probe_connection(
        api_key=(str(body["api_key"]) if body.get("api_key") else None),
        base_url=(str(body["base_url"]) if body.get("base_url") else None),
        model=(str(body["model"]) if body.get("model") else None),
    )


def ep_llm_models(raw_base_url: str | None = None) -> dict[str, Any]:
    """查询端点可用模型列表（``GET /models``）。

    密钥只从 ``.env`` / 环境变量读取，**不接受 URL 传参**（避免密钥进入访问日志）。
    """
    from workbench.llm_config import list_models

    return list_models(base_url=(raw_base_url or None))


# -- 证据文档（M-OCR）；只写 输出/文档证据，不碰账套 ------------------------- #
def _doc_store(source: str):
    from workbench.doc_evidence import DEFAULT_DOC_ROOT, DocStore

    if not source:
        raise ValueError("未指定账套路径（启动时用 --source，或请求带 ?source=）")
    root = DOC_ROOT if DOC_ROOT is not None else DEFAULT_DOC_ROOT
    return DocStore(source, root=root)


def ep_docs_list(source: str) -> dict[str, Any]:
    """证据文档列表 + 统计（不含全文）。"""
    store = _doc_store(source)
    return {"kind": "doc_list", "documents": store.list_docs(), "stats": store.stats()}


def ep_docs_item(source: str, doc_id: str | None) -> dict[str, Any]:
    """单份证据详情（含全文与结构化事实）。"""
    if not doc_id:
        raise ValueError("缺少 id 参数")
    store = _doc_store(source)
    return store.get(doc_id)


def ep_post_docs_ingest(source: str, body: dict[str, Any]) -> dict[str, Any]:
    """摄取本地文档：``path`` 或 ``content_base64``（二选一）。

    图片/扫描件在 MOCK 或无密钥时由 ``OcrUnavailableError`` 明确拒绝；绝不写占位文本。
    """
    import base64

    from workbench.doc_evidence import DocEvidenceError

    store = _doc_store(source)
    raw_path = str(body.get("path") or "").strip()
    raw_b64 = body.get("content_base64")
    filename = str(body.get("filename") or "").strip()
    want_facts = bool(body.get("extract_facts", True))

    if bool(raw_path) == bool(raw_b64):
        raise ValueError("path 与 content_base64 必须且只能提供一个")
    if raw_b64:
        try:
            data = base64.b64decode(str(raw_b64), validate=True)
        except Exception as exc:
            raise ValueError(f"content_base64 不是合法 base64：{exc}") from exc
        if not filename:
            raise ValueError("上传内容必须提供 filename（用于判断扩展名）")
        doc = store.ingest_bytes(data, filename, extract_facts=want_facts)
    else:
        doc = store.ingest(raw_path, extract_facts=want_facts)
    if not isinstance(doc, dict):
        raise DocEvidenceError("摄取结果异常")
    return {"kind": "doc_evidence", "doc": doc}


def ep_post_docs_attach(source: str, body: dict[str, Any]) -> dict[str, Any]:
    """把证据文档挂到指定底稿（幂等）。"""
    doc_id = str(body.get("doc_id") or "").strip()
    workpaper_id = body.get("workpaper_id")
    if not doc_id:
        raise ValueError("缺少 doc_id")
    if workpaper_id is None or str(workpaper_id).strip() == "":
        raise ValueError("缺少 workpaper_id")
    store = _doc_store(source)
    return {"kind": "doc_attachment", **store.attach(doc_id, workpaper_id)}


def ep_post_docs_detach(source: str, body: dict[str, Any]) -> dict[str, Any]:
    """取消挂接（幂等）。"""
    doc_id = str(body.get("doc_id") or "").strip()
    workpaper_id = body.get("workpaper_id")
    if not doc_id or workpaper_id is None:
        raise ValueError("缺少 doc_id 或 workpaper_id")
    store = _doc_store(source)
    return {"kind": "doc_attachment", **store.detach(doc_id, workpaper_id)}


def ep_docs_attachments(source: str, raw_workpaper_id: str | None) -> dict[str, Any]:
    """某份底稿已挂接的证据清单。"""
    if not raw_workpaper_id:
        raise ValueError("缺少 workpaper_id 参数")
    store = _doc_store(source)
    return {
        "kind": "doc_attachments",
        "workpaper_id": str(raw_workpaper_id),
        "documents": store.attachments_of(raw_workpaper_id),
    }


# -- 底稿包导出与归档登记（M7）；**绝不写账套** ------------------------------ #
def _pack_root(source: str = "") -> Path:
    from workbench.workpaper_pack import PACK_ROOT as default

    if PACK_ROOT is not None:
        return PACK_ROOT
    return _project_base(source, "底稿包") or out_dir("底稿包")


def _archive_root(source: str = "") -> Path:
    from workbench.workpaper_pack import ARCHIVE_ROOT as default

    if ARCHIVE_ROOT is not None:
        return ARCHIVE_ROOT
    return _project_base(source, "归档") or out_dir("归档")


def ep_workpaper_pack_get(source: str) -> dict[str, Any]:
    """最近一次底稿包清单（项目模式读本地项目包；账套模式按账套过滤）。"""
    project = _project_workspace()
    if project is not None:
        pack = project.latest_pack()
        return {
            "kind": "workpaper_pack",
            "pack": pack,
            "notes": [] if pack else ["尚未生成底稿包；POST /api/workpaper/pack 生成后此处可见"],
            "snapshot": _snapshot(source, True, (pack or {}).get("generated_at", "")),
        }
    from workbench.engine.workpaper_editor import account_fingerprint
    from workbench.workpaper_pack import latest_pack

    ledger = _ledger(source)
    fingerprint = account_fingerprint(str(getattr(ledger, "source", "") or source))
    pack = latest_pack(_pack_root(source), fingerprint=fingerprint)
    return {
        "kind": "workpaper_pack",
        "pack": pack,
        "notes": [] if pack else ["尚未生成底稿包；POST /api/workpaper/pack 生成后此处可见"],
        "snapshot": _snapshot(source, True, (pack or {}).get("generated_at", "")),
    }


def ep_post_workpaper_pack(source: str, body: dict[str, Any]) -> dict[str, Any]:
    """生成底稿包（项目模式 zip + manifest；账套模式 xlsx + manifest）。"""
    project = _project_workspace()
    if project is not None:
        ids = body.get("ids")
        if ids is not None and not isinstance(ids, list):
            raise ValueError("ids 必须是底稿 ID 数组")
        pack = project.pack(
            ids=[int(x) for x in ids] if ids else None,
            actor=str(body.get("actor") or "web"),
            source=str(body.get("source") or "web"),
        )
        return {"kind": "workpaper_pack", "pack": pack}
    from workbench.workpaper_pack import export_pack

    ledger = _ledger(source)
    scope = str(body.get("scope") or "content").strip()
    ids = body.get("ids")
    if ids is not None and not isinstance(ids, list):
        raise ValueError("ids 必须是底稿 ID 数组")
    state_items = dict(_read_state(source).get("items") or {})
    pack = export_pack(
        ledger,
        out_root=_pack_root(source),
        scope=scope,
        ids=[int(x) for x in ids] if ids else None,
        state_items=state_items,
    )
    return {"kind": "workpaper_pack", "pack": pack}


def ep_workpaper_archive_status(source: str) -> dict[str, Any]:
    """归档登记状态（不存在即 ``archived=false``）+ 最近底稿包。"""
    from workbench.workpaper_pack import archive_status, latest_pack

    ledger = _ledger(source)
    real_source = str(getattr(ledger, "source", "") or source)
    status = archive_status(real_source, out_root=_archive_root(source))
    # MCP-20（2026-11-20）：按账套指纹过滤，不跨账套串包
    from workbench.engine.workpaper_editor import account_fingerprint

    fingerprint = account_fingerprint(real_source)
    status["pack"] = latest_pack(_pack_root(source), fingerprint=fingerprint)
    return {"kind": "workpaper_archive", **status}


def ep_post_workpaper_archive(source: str, body: dict[str, Any]) -> dict[str, Any]:
    """登记归档（本地状态）。

    门禁：归档人非空 + 重要性已由审计师确认 + 底稿包存在且 sha256 一致。
    """
    from workbench.materiality import gate
    from workbench.workpaper_pack import archive, latest_pack

    _require_package_gates("ARCHIVE")
    ledger = _ledger(source)
    store = _materiality_store(ledger, source)
    confirmed = bool(gate(ledger, store=store).get("formal_execution_allowed"))

    # 待办门禁（human-answer-todo C6）：项目有未答复 → 拒绝归档并返回编号
    from workbench.todo_store import TodoGateError, store_for
    try:
        unanswered = store_for(source).unanswered_ids()
        if unanswered:
            raise TodoGateError(unanswered, "底稿归档")

        pack_id = str(body.get("pack_id") or "").strip()
        pack = None
        if pack_id:
            ledger_for_fp = ledger
            from workbench.engine.workpaper_editor import account_fingerprint

            fingerprint = account_fingerprint(str(getattr(ledger_for_fp, "source", "") or source))
            latest = latest_pack(_pack_root(source), fingerprint=fingerprint)
            if not latest or str(latest.get("pack_id") or "") != pack_id:
                raise ValueError(f"未找到 pack_id={pack_id} 的底稿包（请重新导出）")
            pack = latest

        result = archive(
            ledger,
            archive_by=str(body.get("archive_by") or ""),
            note=str(body.get("note") or ""),
            pack=pack,
            materiality_confirmed=confirmed,
            out_root=_archive_root(source),
        )
    except Exception as exc:
        _persist_archive_verdict(source, False, [str(exc)])
        raise
    _persist_archive_verdict(source, True, [])
    return {"kind": "workpaper_archive", **result}


def _persist_archive_verdict(source: str, ready: bool, reasons: list[str]) -> None:
    """归档门禁评估持久化（总览门禁列只读消费；写失败仅告警）。"""
    from workbench import project_overview

    project_overview.write_gate_verdict(source, "archive", {"ready": ready, "reasons": reasons})


# -- 界面侧状态（结论 / 签署）；**绝不写账套** ------------------------------- #
def _read_state(source: str = "") -> dict[str, Any]:
    state_file = _state_file(source)
    if not state_file.is_file():
        return {"items": {}, "updated_at": ""}
    try:
        payload = json.loads(state_file.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            return {"items": {}, "updated_at": ""}
        payload.setdefault("items", {})
        return payload
    except (OSError, ValueError) as exc:
        logger.warning("底稿状态文件不可读，按空状态处理：%s", exc)
        return {"items": {}, "updated_at": ""}


def _write_state(payload: dict[str, Any], source: str = "") -> dict[str, Any]:
    items = payload.get("items") or {}
    if not isinstance(items, dict):
        raise ValueError("items 必须是对象：{索引号: {conclusion, preparer, ...}}")
    state_file = _state_file(source)
    state_file.parent.mkdir(parents=True, exist_ok=True)

    out = {
        "items": items,
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "note": "界面侧底稿状态；账套全程只读，本文件不参与审计证据",
    }
    state_file.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


def ep_get_state(source: str = "") -> dict[str, Any]:
    return {"kind": "workpaper_state", **_read_state(source)}


def ep_post_state(body: dict[str, Any], source: str = "") -> dict[str, Any]:
    # 复核门禁（PRD-16 / D-0006）：新增 reviewer 且该底稿有未答复待办 → 403 返回编号。
    # 仅检查「reviewer 由空变非空」的增量签署，存量已复核底稿不被新待办 retro-block。
    # 状态键是索引号或 "ID:<底稿ID>"（前端 workpaper.js toPaper），**不是**底稿 ID，
    # 故归属取 item.workpaper_id 显式上报，缺失时回落 "ID:" 前缀；都无法归属则不猜。
    items = body.get("items") or {}
    if isinstance(items, dict):
        from workbench.todo_store import TodoGateError, store_for
        _require_package_gates("WP-REVIEW")
        old = _read_state(source).get("items") or {}
        store = store_for(source)
        blocked: list[str] = []
        for key, item in items.items():
            if not isinstance(item, dict):
                continue
            new_rev = str(item.get("reviewer") or "")
            old_rev = str((old.get(key) or {}).get("reviewer") or "")
            if not new_rev or old_rev:
                continue
            raw_wid = item.get("workpaper_id")
            if raw_wid is None and str(key).startswith("ID:"):
                raw_wid = str(key)[3:]
            try:
                wid = int(raw_wid)
            except (TypeError, ValueError):
                continue
            blocked += store.unanswered_ids(workpaper_id=wid)
        if blocked:
            raise TodoGateError(sorted(set(blocked)), "底稿复核签署")
    return {"kind": "workpaper_state", **_write_state(body, source)}


# -- 标准化归档（L1 项目归档 + L2 经验沉淀） ---------------------------------- #
def ep_archive_manifest(source: str) -> dict[str, Any]:
    """最近一次 L1 归档的清单（未归档时 ``available=False``）。"""
    from workbench.archive.writer import archive_dir

    root = archive_dir(source, out_root=_project_base(source, "标准归档"))
    path = root / "manifest.json"
    payload: dict[str, Any] = {
        "kind": "archive_manifest",
        "available": path.is_file(),
        "root": str(root),
    }
    if path.is_file():
        try:
            payload["manifest"] = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            logger.warning("归档清单读取失败：%s：%s", path, exc)
            payload["available"] = False
    return payload


def ep_post_archive_export(source: str, body: dict[str, Any]) -> dict[str, Any]:
    """导出 L1 归档并追加一条 L2 经验（幂等；不改账套、不改既有导出）。"""
    from workbench.archive import (
        append_experience,
        build_bundle,
        build_experience,
        write_archive,
    )
    from workbench.archive.experience import experience_path
    from workbench.archive.writer import archive_dir

    payload = body if isinstance(body, dict) else {}
    ledger = _ledger(source)
    # 界面侧状态文件才是结论/签署的真实来源（GET/POST /api/workpaper/state）
    state_items = _read_state(source).get("items") or {}
    edits = [{**item, "idx": idx} for idx, item in state_items.items()
             if isinstance(item, dict)]
    materiality = payload.get("materiality")
    bundle = build_bundle(
        ledger, source,
        edits=edits,
        materiality=materiality if isinstance(materiality, dict) else None,
        year=str(payload.get("year") or ""),
        audit_date=str(payload.get("auditDate") or ""),
    )
    manifest = write_archive(ledger, source, bundle=bundle,
                             out_root=_project_base(source, "标准归档"))
    experience = build_experience(
        bundle,
        fingerprint=manifest["fingerprint"],
        industry=str(payload.get("industry") or ""),
        complexity=str(payload.get("complexity") or ""),
    )
    append_experience(experience)
    return {
        "kind": "archive_export",
        "root": str(archive_dir(source, out_root=_project_base(source, "标准归档"))),
        "manifest": manifest,
        "experience": experience,
        "experienceFile": str(experience_path()),
    }


# -- eCPA 逆向解析成果（SPEC F-01 / F-09 / F-12；无账套依赖） ------------------ #
def _q1(query: dict[str, list[str]], key: str) -> str:
    """取查询参数的第一个非空值（去首尾空白）；缺失返回空字符串。"""
    values = query.get(key) or []
    return values[0].strip() if values and values[0].strip() else ""


def _q_flag(query: dict[str, list[str]], key: str) -> bool:
    """解析布尔型查询参数（1/true/yes/on）。"""
    return _q1(query, key).lower() in ("1", "true", "yes", "on")


def ep_ecpa_formula_codes(query: dict[str, list[str]]) -> dict[str, Any]:
    """字段码字典（F-01）：``?category=`` / ``?q=`` / ``?only_missing=1``。"""
    from workbench.ecpa_semantics import artifacts as ecpa_artifacts
    from workbench.ecpa_semantics import formula_codes

    category = _q1(query, "category")
    keyword = _q1(query, "q").casefold()
    only_missing = _q_flag(query, "only_missing")

    items = formula_codes.by_category(category)
    if only_missing:
        items = [c for c in items if not c.implemented and not c.builtin]
    if keyword:
        items = [
            c for c in items
            if keyword in c.code.casefold()
            or keyword in c.description.casefold()
            or keyword in c.category.casefold()
        ]

    status = ecpa_artifacts.verify()
    return {
        "kind": "ecpa_formula_codes",
        "available": status.available,
        "version": status.version,
        "query": {"category": category, "q": keyword, "only_missing": only_missing},
        "count": len(items),
        "items": [c.as_dict() for c in items],
        "by_category": formula_codes.categories(),
        "stats": formula_codes.stats(),
        "missing_impls": [c.code for c in formula_codes.missing_impls()],
        "snapshot": _snapshot("", True),
    }


def ep_ecpa_procgraph(query: dict[str, list[str]]) -> dict[str, Any]:
    """过程图谱（F-09）：``?va=0x...`` 精确查；``?q=`` / ``?obj=`` 检索。

    未命中返回 ``item: null`` + HTTP 200（与既有端点风格一致，不报 404）。
    """
    from workbench.ecpa_semantics import artifacts as ecpa_artifacts
    from workbench.ecpa_semantics import procgraph

    va = _q1(query, "va")
    keyword = _q1(query, "q")
    obj = _q1(query, "obj")
    kind = _q1(query, "kind")
    try:
        limit = int(_q1(query, "limit") or 200)
    except ValueError as exc:
        raise ValueError(f"limit 必须是整数：{exc}") from exc
    limit = max(1, min(1000, limit))

    item = procgraph.lookup(va) if va else None
    items: list[dict[str, Any]] = []
    if not va:
        if obj:
            items = [p.as_dict() for p in procgraph.by_object(obj)[:limit]]
        else:
            items = [p.as_dict() for p in procgraph.search(keyword, kind=kind, limit=limit)]

    status = ecpa_artifacts.verify()
    return {
        "kind": "ecpa_procgraph",
        "available": status.available,
        "query": {"va": va, "q": keyword, "obj": obj, "kind": kind, "limit": limit},
        "item": item.as_dict() if item else None,
        "items": items,
        "children": [p.as_dict() for p in procgraph.children(item.name)] if item else [],
        "stats": procgraph.stats(),
        "snapshot": _snapshot("", True),
    }


def ep_ecpa_artifacts() -> dict[str, Any]:
    """数据包自检结果（F-12）。"""
    from workbench.ecpa_semantics import artifacts as ecpa_artifacts

    status = ecpa_artifacts.verify()
    return {
        "kind": "ecpa_artifacts",
        **status.as_dict(),
        "data_dir": str(ecpa_artifacts.data_dir()),
        "files": ecpa_artifacts.DATA_FILES,
        "meta": ecpa_artifacts.meta(),
        "snapshot": _snapshot("", True),
    }


def ep_post_ecpa_formula_normalize(body: dict[str, Any]) -> dict[str, Any]:
    """公式规范化（F-04）：``body.formula`` 必填。"""
    from workbench.ecpa_semantics import formula_text

    formula = body.get("formula")
    if formula is None or not str(formula).strip():
        raise ValueError("formula is required")
    strip_propformat = body.get("strip_propformat", True)
    result = formula_text.normalize(str(formula), strip_propformat=bool(strip_propformat))
    return {"kind": "ecpa_formula_normalize", **result.as_dict()}


# --------------------------------------------------------------------------- #
# HTTP 层
# --------------------------------------------------------------------------- #
def _api_ledger(name: str):
    """惰性转发到 ``workbench.api_ledger``（避免模块级循环导入）。"""
    def _call(cfg: ApiConfig, query: dict[str, list[str]]) -> Any:
        module = __import__("workbench.api_ledger", fromlist=[name])
        return getattr(module, name)(_source_of(cfg, query), query)
    return _call


ROUTES_GET = {
    # api_version 供前端/启动器识别"连到的是不是旧版服务"：旧进程缺少新路由时，
    # 前端只会在新接口上报 404，很难判断；带版本号即可直接提示重启。
    "/api/ping": lambda cfg, q: {"pong": True, "source": cfg.source,
                                 "api_version": API_VERSION,
                                 "code_fingerprint": CODE_FINGERPRINT},
    "/api/health": lambda cfg, q: ep_health(cfg, _source_of(cfg, q)),
    # ---- 项目切换（被审计单位 + 年度，供顶栏下拉） ----
    "/api/projects": lambda cfg, q: ep_projects(cfg, _source_of(cfg, q)),
    # ---- 跨项目只读总览 + 用户级偏好（pine-pi 多项目） ----
    "/api/projects/overview": lambda cfg, q: ep_projects_overview(cfg, _source_of(cfg, q)),
    "/api/ui/prefs": lambda cfg, q: ep_ui_prefs_get(cfg, q),
    # ---- 项目工作区说明（目录权限/年度分布/AI 约束；write=1 落盘输出区） ----
    "/api/projects/workspace-manifest": lambda cfg, q: ep_workspace_manifest(
        cfg, _source_of(cfg, q),
        write=str((q or {}).get("write") or "").strip() in {"1", "true", "yes"},
    ),
    # ---- 项目设置（审计基准日 + 会计制度 → 调取底稿模板） ----
    "/api/project/profile": lambda cfg, q: ep_project_profile(_source_of(cfg, q)),
    # ---- 业务包清单（PRD-21：包标识单一来源，UI 禁硬编码） ----
    "/api/engagement/packages": lambda cfg, q: ep_engagement_packages(),
    "/api/ledger/summary": lambda cfg, q: ep_ledger_summary(_source_of(cfg, q)),
    # ---- 账表与报表（L-01 / L-08 / E-01） ----
    "/api/ledger/accounts": _api_ledger("ep_ledger_accounts"),
    "/api/ledger/monthly": _api_ledger("ep_ledger_monthly"),
    "/api/ledger/gl": _api_ledger("ep_ledger_gl"),
    "/api/ledger/detail": _api_ledger("ep_ledger_detail"),
    "/api/ledger/vouchers": _api_ledger("ep_ledger_vouchers"),
    "/api/ledger/quantity": _api_ledger("ep_ledger_quantity"),
    "/api/ledger/aux": _api_ledger("ep_ledger_aux"),
    "/api/ledger/periods": lambda cfg, q: __import__(
        "workbench.api_ledger", fromlist=["ep_ledger_periods"]
    ).ep_ledger_periods(_source_of(cfg, q)),
    # ---- 辅助核算（往来单位 / 客户 / 供应商 / 个人 / 部门 / 项目） ----
    "/api/aux/dimensions": lambda cfg, q: __import__(
        "workbench.api_aux", fromlist=["ep_aux_dimensions"]).ep_aux_dimensions(
        _source_of(cfg, q)),
    "/api/aux/objects": lambda cfg, q: __import__(
        "workbench.api_aux", fromlist=["ep_aux_objects"]).ep_aux_objects(
        _source_of(cfg, q), q),
    "/api/aux/object": lambda cfg, q: __import__(
        "workbench.api_aux", fromlist=["ep_aux_object"]).ep_aux_object(
        _source_of(cfg, q), q),
    "/api/aux/ledger": lambda cfg, q: __import__(
        "workbench.api_aux", fromlist=["ep_aux_ledger"]).ep_aux_ledger(
        _source_of(cfg, q), q),
    "/api/statements": _api_ledger("ep_statements"),
    "/api/project-info": lambda cfg, q: ep_project_info(_source_of(cfg, q)),
    "/api/project/state": lambda cfg, q: ep_project_state(),
    "/api/project/papers": lambda cfg, q: ep_project_papers(),
    "/api/project/paper": lambda cfg, q: ep_project_paper(
        (q.get("id") or [None])[0], q),
    "/api/project/paper/structure": lambda cfg, q: ep_project_structure(
        (q.get("id") or [None])[0]),
    "/api/workpaper/index": lambda cfg, q: ep_workpaper_index(_source_of(cfg, q)),
    "/api/workpaper/summary": lambda cfg, q: ep_workpaper_summary(_source_of(cfg, q)),
    "/api/workpaper/detail": lambda cfg, q: ep_workpaper_detail(_source_of(cfg, q)),
    "/api/workpaper/item": lambda cfg, q: ep_workpaper_item(
        _source_of(cfg, q), (q.get("id") or [None])[0]),
    "/api/workpaper/editable": lambda cfg, q: ep_workpaper_editable(
        _source_of(cfg, q), (q.get("id") or [None])[0]),
    "/api/workpaper/coverage": lambda cfg, q: ep_workpaper_coverage(_source_of(cfg, q)),
    "/api/workpaper/gaps": lambda cfg, q: ep_workpaper_gaps(_source_of(cfg, q)),
    "/api/workpaper/edit-log": lambda cfg, q: ep_workpaper_edit_log(
        _source_of(cfg, q), (q.get("id") or [None])[0]),
    "/api/workpaper/masters": lambda cfg, q: ep_workpaper_masters(q),
    # ---- 模板固定（M1 状态 + M3 偏离对账，2026-11-22 收口） ----
    "/api/baseline": lambda cfg, q: ep_baseline(),
    "/api/baseline/deviation": lambda cfg, q: ep_baseline_deviation(q),
    # ---- M-COMM 调整确认与审定 TB ----
    "/api/comm/confirmation": lambda cfg, q: ep_comm_confirmation(_source_of(cfg, q)),
    "/api/comm/audited-tb": lambda cfg, q: ep_comm_audited_tb(_source_of(cfg, q)),
    "/api/systems": lambda cfg, q: ep_systems(),
    "/api/vendors": lambda cfg, q: ep_vendors(),
    "/api/report": lambda cfg, q: ep_report(_source_of(cfg, q), q),
    "/api/notes": lambda cfg, q: ep_notes(_source_of(cfg, q)),
    "/api/workpaper/refs": lambda cfg, q: ep_workpaper_refs(
        _source_of(cfg, q), (q.get("id") or [None])[0]),
    "/api/workpaper/workspace": lambda cfg, q: ep_workpaper_workspace(
        _source_of(cfg, q), (q.get("id") or [None])[0]),
    "/api/workpaper/state": lambda cfg, q: ep_get_state(_source_of(cfg, q)),
    "/api/recon/checklist": lambda cfg, q: ep_recon_checklist(_source_of(cfg, q)),
    # ---- 审计分析聚合（菜单 → 既有确定性引擎方法的只读映射） ----
    "/api/analysis/catalog": lambda cfg, q: __import__(
        "workbench.api_analysis", fromlist=["ep_analysis_catalog"]).ep_analysis_catalog(),
    "/api/analysis": lambda cfg, q: __import__(
        "workbench.api_analysis", fromlist=["ep_analysis"]).ep_analysis(
            _source_of(cfg, q), q),
    "/api/plugins": lambda cfg, q: __import__(
        "workbench.api_analysis", fromlist=["ep_plugins"]).ep_plugins(),
    "/api/misstatement": lambda cfg, q: ep_misstatement(_source_of(cfg, q)),
    "/api/checkerrmsg": lambda cfg, q: ep_checkerrmsg(_source_of(cfg, q)),
    "/api/ecpa/formula-codes": lambda cfg, q: ep_ecpa_formula_codes(q),
    "/api/ecpa/procgraph": lambda cfg, q: ep_ecpa_procgraph(q),
    "/api/ecpa/artifacts": lambda cfg, q: ep_ecpa_artifacts(),
    "/api/docs": lambda cfg, q: ep_docs_list(_source_of(cfg, q)),
    "/api/docs/item": lambda cfg, q: ep_docs_item(
        _source_of(cfg, q), (q.get("id") or [None])[0]),
    "/api/docs/attachments": lambda cfg, q: ep_docs_attachments(
        _source_of(cfg, q), (q.get("workpaper_id") or [None])[0]),
    "/api/llm": lambda cfg, q: ep_llm_status(),
    "/api/llm/models": lambda cfg, q: ep_llm_models((q.get("base_url") or [None])[0]),
    "/api/workpaper/pack": lambda cfg, q: ep_workpaper_pack_get(_source_of(cfg, q)),
    "/api/workpaper/archive": lambda cfg, q: ep_workpaper_archive_status(_source_of(cfg, q)),
    "/api/materiality": lambda cfg, q: ep_materiality(
        _source_of(cfg, q),
        (q.get("pm") or [None])[0],
        (q.get("tier") or [None])[0],
        (q.get("system") or [None])[0],
    ),
    "/api/ai/tasks": lambda cfg, q: ep_ai_tasks_get(
        _source_of(cfg, q), (q.get("workpaper_id") or [None])[0]),
    # ---- 人工答复式待办（human-answer-todo） ----
    "/api/todos": lambda cfg, q: __import__(
        "workbench.api_todo", fromlist=["ep_todos"]).ep_todos(_source_of(cfg, q)),
    # ---- AI 操作层（受控证据 Copilot + 智能体任务） ----
    "/api/agent/status": lambda cfg, q: __import__(
        "workbench.api_ai", fromlist=["ep_agent_status"]).ep_agent_status(cfg, q),
    "/api/agent/events": lambda cfg, q: __import__(
        "workbench.api_ai", fromlist=["ep_agent_events"]).ep_agent_events(cfg, q),
    # ---- 对话会话（历史列表 / 全文） ----
    "/api/chat/sessions": lambda cfg, q: __import__(
        "workbench.api_ai", fromlist=["ep_chat_sessions"]).ep_chat_sessions(cfg, q),
    "/api/chat/session": lambda cfg, q: __import__(
        "workbench.api_ai", fromlist=["ep_chat_session"]).ep_chat_session(cfg, q),
    "/api/chat/export": lambda cfg, q: __import__(
        "workbench.api_ai", fromlist=["ep_chat_export"]).ep_chat_export(cfg, q),
    # ---- 可配置流水线（列表 / 定义 / 校验 / 执行记录） ----
    "/api/pipeline/list": lambda cfg, q: __import__(
        "workbench.api_pipeline", fromlist=["ep_pipeline_list"]).ep_pipeline_list(cfg, q),
    "/api/pipeline": lambda cfg, q: __import__(
        "workbench.api_pipeline", fromlist=["ep_pipeline_get"]).ep_pipeline_get(cfg, q),
    "/api/pipeline/get": lambda cfg, q: __import__(
        "workbench.api_pipeline", fromlist=["ep_pipeline_get"]).ep_pipeline_get(cfg, q),
    "/api/pipeline/validate": lambda cfg, q: __import__(
        "workbench.api_pipeline", fromlist=["ep_pipeline_validate"]).ep_pipeline_validate(cfg, q),
    "/api/pipeline/runs": lambda cfg, q: __import__(
        "workbench.api_pipeline", fromlist=["ep_pipeline_runs"]).ep_pipeline_runs(cfg, q),
    "/api/pipeline/run": lambda cfg, q: __import__(
        "workbench.api_pipeline", fromlist=["ep_pipeline_run_status"]).ep_pipeline_run_status(cfg, q),
    "/api/pipeline/run-status": lambda cfg, q: __import__(
        "workbench.api_pipeline", fromlist=["ep_pipeline_run_status"]).ep_pipeline_run_status(cfg, q),
    # ---- 自定义模型档案（多模型管理） ----
    "/api/llm/profiles": lambda cfg, q: __import__(
        "workbench.api_ai", fromlist=["ep_llm_profiles"]).ep_llm_profiles(cfg, q),
    # ---- 本地 OCR 状态（离线识别能力探测） ----
    "/api/ocr": lambda cfg, q: ep_ocr_status(),
    # ---- 标准化归档（L1 项目归档清单） ----
    "/api/archive/manifest": lambda cfg, q: ep_archive_manifest(_source_of(cfg, q)),
    # ---- 专项审计（只读：类型注册表 / 按类型预览） ----
    "/api/special/types": lambda cfg, q: __import__(
        "workbench.special_api", fromlist=["ep_special_types"]).ep_special_types(),
    "/api/special/preview": lambda cfg, q: __import__(
        "workbench.special_api", fromlist=["ep_special_preview"]
    ).ep_special_preview(_source_of(cfg, q), _q1(q, "type_id") or "SPEC-033"),
}

ROUTES_POST = {
    "/api/ecpa/formula/normalize": lambda cfg, q, body: ep_post_ecpa_formula_normalize(body),
    "/api/project/profile": lambda cfg, q, body: ep_post_project_profile(
        _source_of(cfg, q), body),
    "/api/docs/ingest": lambda cfg, q, body: ep_post_docs_ingest(_source_of(cfg, q), body),
    "/api/docs/attach": lambda cfg, q, body: ep_post_docs_attach(_source_of(cfg, q), body),
    "/api/docs/detach": lambda cfg, q, body: ep_post_docs_detach(_source_of(cfg, q), body),
    "/api/llm": lambda cfg, q, body: ep_post_llm(body),
    "/api/llm/test": lambda cfg, q, body: ep_post_llm_test(body),
    "/api/workpaper/state": lambda cfg, q, body: ep_post_state(body, _source_of(cfg, q)),
    # ---- 标准化归档（L1 落盘 + L2 经验追加） ----
    "/api/archive/export": lambda cfg, q, body: ep_post_archive_export(
        _source_of(cfg, q), body),
    "/api/comm/confirmation": lambda cfg, q, body: ep_post_comm_confirmation(
        _source_of(cfg, q), body),
    "/api/comm/entries/create": lambda cfg, q, body: ep_post_comm_entries_create(
        _source_of(cfg, q), body),
    "/api/comm/entries": lambda cfg, q, body: ep_post_comm_entries(
        _source_of(cfg, q), body),
    "/api/comm/entries/restore": lambda cfg, q, body: ep_post_comm_entries_restore(
        _source_of(cfg, q), body),
    "/api/report/docx": lambda cfg, q, body: ep_post_report_docx(_source_of(cfg, q), body),
    "/api/project/open": lambda cfg, q, body: ep_project_open(body, q),
    "/api/project/save": lambda cfg, q, body: ep_post_project_save(body),
    "/api/project/paper/write": lambda cfg, q, body: ep_project_write(body),
    "/api/project/paper/mark": lambda cfg, q, body: ep_project_mark(body),
    "/api/project/paper/region": lambda cfg, q, body: ep_project_region_post(body),
    "/api/project/paper/structure": lambda cfg, q, body: ep_project_structure_post(body),
    "/api/project/paper/review": lambda cfg, q, body: ep_project_review(body, _source_of(cfg, q)),
    "/api/project/event": lambda cfg, q, body: ep_project_event(body),
    "/api/project/close": lambda cfg, q, body: ep_project_close(),
    "/api/workpaper/generate": lambda cfg, q, body: ep_post_workpaper_generate(
        _source_of(cfg, q), body),
    "/api/workpaper/review-import": lambda cfg, q, body: ep_post_workpaper_review_import(
        _source_of(cfg, q), body),
    "/api/workpaper/pack": lambda cfg, q, body: ep_post_workpaper_pack(_source_of(cfg, q), body),
    "/api/workpaper/archive": lambda cfg, q, body: ep_post_workpaper_archive(
        _source_of(cfg, q), body),
    "/api/materiality": lambda cfg, q, body: ep_post_materiality(
        _source_of(cfg, q), body, (q.get("system") or [None])[0]),
    "/api/project-info": lambda cfg, q, body: ep_post_project_info(_source_of(cfg, q), body),
    "/api/cache/invalidate": lambda cfg, q, body: ep_cache_invalidate(_source_of(cfg, q), body),
    # ---- AI 操作层 ----
    "/api/ai/chat": lambda cfg, q, body: __import__(
        "workbench.api_ai", fromlist=["ep_ai_chat"]).ep_ai_chat(cfg, q, body),
    "/api/ai/workpaper": lambda cfg, q, body: ep_post_ai_workpaper(
        _source_of(cfg, q), body),
    "/api/ai/tasks": lambda cfg, q, body: ep_post_ai_tasks(
        _source_of(cfg, q), body),
    "/api/todos": lambda cfg, q, body: __import__(
        "workbench.api_todo", fromlist=["ep_post_todos"]).ep_post_todos(_source_of(cfg, q), body),
    "/api/todos/answer": lambda cfg, q, body: __import__(
        "workbench.api_todo", fromlist=["ep_post_todo_answer"]).ep_post_todo_answer(_source_of(cfg, q), body),
    "/api/todos/cancel": lambda cfg, q, body: __import__(
        "workbench.api_todo", fromlist=["ep_post_todo_cancel"]).ep_post_todo_cancel(_source_of(cfg, q), body),
    "/api/todos/arm": lambda cfg, q, body: __import__(
        "workbench.api_todo", fromlist=["ep_post_todo_arm"]).ep_post_todo_arm(_source_of(cfg, q), body),
    "/api/todos/disarm": lambda cfg, q, body: __import__(
        "workbench.api_todo", fromlist=["ep_post_todo_disarm"]).ep_post_todo_disarm(_source_of(cfg, q), body),
    "/api/agent/run": lambda cfg, q, body: __import__(
        "workbench.api_ai", fromlist=["ep_agent_run"]).ep_agent_run(cfg, q, body),
    # ---- 对话会话（重命名 / 删除） ----
    "/api/chat/session/rename": lambda cfg, q, body: __import__(
        "workbench.api_ai", fromlist=["ep_post_chat_session_rename"]).ep_post_chat_session_rename(
            cfg, q, body),
    "/api/chat/session/delete": lambda cfg, q, body: __import__(
        "workbench.api_ai", fromlist=["ep_post_chat_session_delete"]).ep_post_chat_session_delete(
            cfg, q, body),
    "/api/chat/tool-event": lambda cfg, q, body: __import__(
        "workbench.api_ai", fromlist=["ep_post_chat_tool_event"]).ep_post_chat_tool_event(
            cfg, q, body),
    # ---- 用户级偏好（最近/收藏；pine-pi 多项目） ----
    "/api/ui/prefs": lambda cfg, q, body: ep_ui_prefs_post(cfg, q, body),
    # ---- 可配置流水线（保存 / 删除 / 执行 / 重放） ----
    "/api/pipeline/save": lambda cfg, q, body: __import__(
        "workbench.api_pipeline", fromlist=["ep_pipeline_save"]).ep_pipeline_save(
            cfg, q, body),
    "/api/pipeline/delete": lambda cfg, q, body: __import__(
        "workbench.api_pipeline", fromlist=["ep_pipeline_delete"]).ep_pipeline_delete(
            cfg, q, body),
    "/api/pipeline/run": lambda cfg, q, body: __import__(
        "workbench.api_pipeline", fromlist=["ep_pipeline_run"]).ep_pipeline_run(
            cfg, q, body),
    "/api/pipeline/replay": lambda cfg, q, body: __import__(
        "workbench.api_pipeline", fromlist=["ep_pipeline_replay"]).ep_pipeline_replay(
            cfg, q, body),
    # ---- 自定义模型档案（多模型管理） ----
    "/api/llm/profiles/save": lambda cfg, q, body: __import__(
        "workbench.api_ai", fromlist=["ep_llm_profile_save"]).ep_llm_profile_save(cfg, q, body),
    "/api/llm/profiles/delete": lambda cfg, q, body: __import__(
        "workbench.api_ai", fromlist=["ep_llm_profile_delete"]).ep_llm_profile_delete(cfg, q, body),
    "/api/llm/profiles/active": lambda cfg, q, body: __import__(
        "workbench.api_ai", fromlist=["ep_llm_profile_active"]).ep_llm_profile_active(cfg, q, body),
    "/api/llm/profiles/test": lambda cfg, q, body: __import__(
        "workbench.api_ai", fromlist=["ep_llm_profile_test"]).ep_llm_profile_test(cfg, q, body),
    "/api/llm/profiles/models": lambda cfg, q, body: __import__(
        "workbench.api_ai", fromlist=["ep_llm_profile_models"]).ep_llm_profile_models(cfg, q, body),
}

ROUTES_PUT = {
    "/api/workpaper/cell": lambda cfg, q, body: ep_put_cell(_source_of(cfg, q), body),
}


def _source_of(cfg: ApiConfig, query: dict[str, list[str]]) -> str:
    """请求可覆盖默认账套（``?source=``），便于界面切换项目。"""
    values = query.get("source") or []
    if values and values[0].strip():
        return values[0].strip()
    return cfg.source


def _fresh_of(query: dict[str, list[str]]) -> bool:
    """解析 ``?fresh=1``（兼容 true/yes/on）：强制绕过缓存重算。"""
    values = query.get("fresh") or []
    return bool(values) and values[0].strip().lower() in ("1", "true", "yes", "on")


class _Handler(BaseHTTPRequestHandler):
    server_version = "QingSongAuditAPI/1.0"
    config: ApiConfig  # 由 build_server 注入

    # -- 日志：只记方法/路径/状态，不记请求体 ------------------------------
    def log_message(self, fmt: str, *args: Any) -> None:
        logger.info("%s - %s", self.address_string(), fmt % args)

    # -- 响应工具 ----------------------------------------------------------
    def _send_json(self, status: HTTPStatus, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _ok(self, data: Any) -> None:
        self._send_json(HTTPStatus.OK, {"ok": True, "data": data})

    def _fail(
        self,
        status: HTTPStatus,
        error: str,
        hint: str = "",
        data: dict[str, Any] | None = None,
    ) -> None:
        payload: dict[str, Any] = {"ok": False, "error": error, "hint": hint}
        if data is not None:
            payload["data"] = _jsonable(data)
        self._send_json(status, payload)

    # -- 写接口鉴权（C 方案）-----------------------------------------------
    def _cookie_token(self) -> str:
        raw = self.headers.get("Cookie") or ""
        for part in raw.split(";"):
            name, _, value = part.strip().partition("=")
            if name == "wb_write_token":
                return value.strip()
        return ""

    def _read_auth_ok(self) -> bool:
        """MCP-15（2026-11-19，方案 §3.3）：读接口鉴权——环境门控，向后兼容。

        未设 ``REA_WB_READ_TOKEN`` 时行为与旧版完全一致（仅绑 127.0.0.1）；
        设置后所有 /api/* 请求必须携带 ``Authorization: Bearer <token>`` 或
        ``X-WB-Token: <token>``，否则 401。用于 HTTP MCP（/mcp）上线时把
        22 个工具关进令牌围栏，而不是开给本机任意程序。
        """
        expected = os.environ.get("REA_WB_READ_TOKEN", "").strip()
        if not expected:
            return True
        got = (self.headers.get("X-WB-Token") or "").strip()
        auth = (self.headers.get("Authorization") or "").strip()
        if auth.lower().startswith("bearer "):
            got = got or auth[7:].strip()
        return got == expected

    def _write_auth_allowed(self) -> bool:
        """浏览器来源写请求：令牌 + 同源；本机无 Origin 的自动化调用直接放行。

        浏览器标记取 ``Origin`` / ``Sec-Fetch-Site``：真实浏览器发 POST/PUT 时
        必然带其一；MCP/脚本（urllib 等）不带，因此行为保持不变。
        """
        origin = (self.headers.get("Origin") or "").strip().rstrip("/")
        site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if not origin and not site:
            return True
        host = (self.headers.get("Host") or "").strip()
        expected = f"http://{host}".rstrip("/") if host else ""
        if site == "cross-site" or (origin and expected and origin != expected):
            self._fail(
                HTTPStatus.FORBIDDEN,
                f"跨源写请求被拒绝（Origin={origin or '无'}）",
                f"写接口只允许同源页面调用（期望来源 {expected or '同源'}）",
            )
            return False
        token = (self.headers.get("X-WB-Token") or "").strip() or self._cookie_token()
        if not token:
            self._fail(
                HTTPStatus.FORBIDDEN,
                "浏览器写请求缺少令牌",
                "请通过启动页（http://127.0.0.1:<端口>/）打开界面；令牌由服务端以 HttpOnly Cookie 下发，"
                "排查见启动日志与 out_dir 下的 workbench.token.json",
            )
            return False
        if not secrets.compare_digest(token, self.config.write_token or ""):
            self._fail(
                HTTPStatus.FORBIDDEN,
                "写请求令牌无效",
                "服务重启后令牌会轮换，请刷新页面后重试",
            )
            return False
        return True

    # -- GET ---------------------------------------------------------------
    def do_GET(self) -> None:
        from workbench.doc_evidence import DocEvidenceError
        from workbench.materiality import MaterialityError
        from workbench.todo_store import TodoCorruptError, TodoGateError, TodoNotFoundError

        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        query = urllib.parse.parse_qs(parsed.query, keep_blank_values=False)
        # 本次请求的缓存策略（线程局部，互不影响）
        _set_force_fresh(_fresh_of(query))

        # 证据原文下载（二进制，不走 JSON 包装）
        if path == "/api/docs/file":
            try:
                store = _doc_store(_source_of(self.config, query))
                target = store.file_path((query.get("id") or [""])[0])
                data = target.read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header(
                    "Content-Type",
                    mimetypes.guess_type(target.name)[0] or "application/octet-stream",
                )
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(data)
            except DocEvidenceError as exc:
                self._fail(HTTPStatus.NOT_FOUND, str(exc), "请检查 ?id= 是否为已摄取的文档")
            except FileNotFoundError as exc:
                self._fail(HTTPStatus.NOT_FOUND, f"文件不存在：{exc}")
            except Exception as exc:
                logger.exception("证据原文下载失败")
                self._fail(HTTPStatus.INTERNAL_SERVER_ERROR,
                           f"{type(exc).__name__}: {exc}")
            return

        if path.startswith("/api/") and not self._read_auth_ok():
            self._fail(HTTPStatus.UNAUTHORIZED, "缺少或错误的读令牌",
                       "设置 REA_WB_READ_TOKEN 后，请求须带 X-WB-Token 或 "
                       "Authorization: Bearer <token>（MCP-15 读接口鉴权）")
            return
        handler = ROUTES_GET.get(path)
        if handler is not None:
            try:
                self._ok(handler(self.config, query))
            except NotFoundError as exc:
                self._fail(HTTPStatus.NOT_FOUND, str(exc),
                           "请检查 ?id= 是否为该账套中存在的底稿 ID")
            except DocEvidenceError as exc:
                self._fail(HTTPStatus.NOT_FOUND, str(exc),
                           "请检查 ?id= 是否为已摄取的证据文档")
            except FileNotFoundError as exc:
                self._fail(HTTPStatus.NOT_FOUND, f"账套路径不存在：{exc}",
                           "请在启动参数 --source 或请求 ?source= 中给出有效路径")
            except MaterialityError as exc:
                self._fail(HTTPStatus.BAD_REQUEST, str(exc),
                           "请检查重要性参数：pm 须为正数、tier 须为 L1/L2/L3")
            except TodoNotFoundError as exc:
                self._fail(HTTPStatus.NOT_FOUND, str(exc), "请检查待办编号是否存在")
            except TodoCorruptError as exc:
                self._fail(HTTPStatus.CONFLICT, str(exc),
                           "待办数据损坏已拒绝覆盖，请人工检查")
            except TodoGateError as exc:
                self._fail(HTTPStatus.FORBIDDEN, str(exc),
                           "请先在待办页完成人工答复或取消",
                           data={"unanswered": exc.ids})
            except ValueError as exc:
                self._fail(HTTPStatus.BAD_REQUEST, str(exc),
                           "请检查 --source / ?source= 参数")
            except Exception as exc:
                logger.exception("API 处理失败：%s", path)
                self._fail(HTTPStatus.INTERNAL_SERVER_ERROR, f"{type(exc).__name__}: {exc}",
                           "详见服务端日志；引擎侧未改动账套")
            return

        # 未知的 /api/* 不能落到静态托管：否则会被报成"静态资源不存在"，
        # 掩盖真实原因（通常是连到了旧版服务、该接口尚未实现）。
        if path.startswith("/api/"):
            self._fail(
                HTTPStatus.NOT_FOUND,
                f"接口不存在：{path}",
                "当前服务版本可能较旧；请关闭旧的服务窗口后重新双击启动 bat "
                f"（期望 api_version={API_VERSION}）",
            )
            return

        self._serve_static(path)

    # -- SSE（Server-Sent Events）-------------------------------------------
    def _sse_event(self, event: str, data: dict[str, Any]) -> None:
        """写一个 SSE 事件并立即 flush（逐段到达前端）。"""
        payload = json.dumps(data, ensure_ascii=False, allow_nan=False)
        self.wfile.write(f"event: {event}\ndata: {payload}\n\n".encode("utf-8"))
        self.wfile.flush()

    def _handle_ai_chat_stream(self, parsed: Any) -> None:
        """处理 ``/api/ai/chat/stream``：直接写 wfile，**不经过返回 dict 的通用路由**。"""
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                raise ValueError("请求体为空")
            if length > 2_000_000:
                raise ValueError("请求体过大（上限 2MB）")
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(body, dict):
                raise ValueError("请求体必须是 JSON 对象")
        except (ValueError, UnicodeDecodeError) as exc:
            self._fail(HTTPStatus.BAD_REQUEST, str(exc), "请求体须为合法 JSON 对象")
            return

        # 显式写 HTTP/1.1 状态行：通用 send_response 走 HTTP/1.0，且响应由列表推导一次性给出
        try:
            self.wfile.write(
                b"HTTP/1.1 200 OK\r\n"
                b"Content-Type: text/event-stream; charset=utf-8\r\n"
                b"Cache-Control: no-cache\r\n"
                b"Connection: keep-alive\r\n"
                b"\r\n"
            )
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            return

        from workbench.api_ai import stream_ai_chat

        events = None
        try:
            events = stream_ai_chat(
                self.config, body,
                str((urllib.parse.parse_qs(parsed.query).get("source") or [""])[0]
                    or getattr(self.config, "source", "") or ""),
            )
            for name, payload in events:
                self._sse_event(name, payload)
        except (BrokenPipeError, ConnectionResetError):
            logger.info("SSE 客户端断开，已保存已生成部分")
        except Exception as exc:
            logger.exception("SSE 对话失败")
            try:
                self._sse_event("error", {"error": f"{type(exc).__name__}: {exc}"})
            except (BrokenPipeError, ConnectionResetError):
                pass
        finally:
            if events is not None:
                try:
                    events.close()
                except Exception:  # noqa: BLE001 - 关闭阶段容错
                    pass
            # 事件流已结束：关闭连接，前端 reader 读到 EOF
            self.close_connection = True

    # -- POST --------------------------------------------------------------
    def do_POST(self) -> None:
        from workbench.adjustment_overlay import AdjustmentOverlayError
        from workbench.ai_tasks import AiTaskConflictError
        from workbench.todo_store import (
            TodoClosedError,
            TodoCorruptError,
            TodoGateError,
            TodoNotFoundError,
        )
        from workbench.comm import ConfirmationConflictError
        from workbench.doc_evidence import DocEvidenceError
        from workbench.docs_ingest import OcrUnavailableError, UnsupportedDocumentError
        from workbench.llm_config import LlmConfigError
        from workbench.materiality import MaterialityError
        from workbench.project_workspace import StructureConflictError, StructureError

        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        _set_force_fresh(False)  # POST 只写界面侧状态，不涉及账套缓存
        if path.startswith("/api/") and not self._read_auth_ok():
            self._fail(HTTPStatus.UNAUTHORIZED, "缺少或错误的读令牌",
                       "设置 REA_WB_READ_TOKEN 后，请求须带 X-WB-Token 或 "
                       "Authorization: Bearer <token>（MCP-15 读接口鉴权）")
            return
        if not self._write_auth_allowed():
            return
        # SSE 必须逐段 flush，绝不能落到返回 dict 的通用路由
        if path == "/api/ai/chat/stream":
            self._handle_ai_chat_stream(parsed)
            return
        handler = ROUTES_POST.get(path)
        if handler is None:
            self._fail(HTTPStatus.NOT_FOUND, f"未知 POST 路径：{path}")
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                raise ValueError("请求体为空")
            limit = DOC_UPLOAD_LIMIT if path == "/api/docs/ingest" else 2_000_000
            if length > limit:
                self._fail(
                    HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                    f"请求体过大（{length} 字节，上限 {limit} 字节）",
                    "文档上传上限 25MB；请压缩图片或拆分文件",
                )
                return
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(body, dict):
                raise ValueError("请求体必须是 JSON 对象")
            query = urllib.parse.parse_qs(parsed.query, keep_blank_values=False)
            self._ok(handler(self.config, query, body))
        except OcrUnavailableError as exc:
            self._fail(
                HTTPStatus.BAD_REQUEST,
                str(exc),
                "请在顶栏「模型设置」配置真实多模态模型后重试；MOCK 模式不返回占位识别结果",
            )
        except UnsupportedDocumentError as exc:
            self._fail(HTTPStatus.BAD_REQUEST, str(exc),
                       "请改用支持矩阵内的格式，或先安装所需依赖")
        except DocEvidenceError as exc:
            self._fail(HTTPStatus.NOT_FOUND, str(exc),
                       "请检查 doc_id / workpaper_id 是否存在")
        except LlmConfigError as exc:
            self._fail(HTTPStatus.BAD_REQUEST, str(exc),
                       "请检查 API 端点（http/https）、模型名与密钥格式（不得含换行）")
        except ConfirmationConflictError as exc:
            self._fail(
                HTTPStatus.CONFLICT,
                str(exc),
                "请刷新确认单（重新 GET /api/comm/confirmation）后再提交",
                data={
                    "current_revision": exc.current_revision,
                    "submitted_revision": exc.submitted_revision,
                },
            )
        except MaterialityError as exc:
            self._fail(HTTPStatus.BAD_REQUEST, str(exc),
                       "请检查 pm/te/trivial 的阶梯关系（0 < 明显微小 < TE < PM）、"
                       "复杂度（L1/L2/L3）与确认人")
        except AiTaskConflictError as exc:
            self._fail(
                HTTPStatus.CONFLICT,
                str(exc),
                "请重新 GET /api/ai/tasks 获取最新 revision 后再提交",
                data={
                    "current_revision": exc.current_revision,
                    "submitted_revision": exc.submitted_revision,
                },
            )
        except FileNotFoundError as exc:
            self._fail(HTTPStatus.NOT_FOUND, f"文件不存在：{exc}",
                       "请检查 path 是否为服务器可读的本地文件")
        except AdjustmentOverlayError as exc:
            self._fail(HTTPStatus.BAD_REQUEST, str(exc),
                       "请检查：科目代码必须存在于该账套；借方/贷方不能为负；"
                       "同一分录行不能同时有借方和贷方")
        except StructureConflictError as exc:
            self._fail(
                HTTPStatus.CONFLICT,
                str(exc),
                "请重新 GET /api/project/paper/structure 获取最新 structure_hash 后再提交",
                data={
                    "current_structure": exc.current_structure,
                    "submitted_structure": exc.submitted_structure,
                },
            )
        except StructureError as exc:
            self._fail(
                HTTPStatus.BAD_REQUEST,
                str(exc),
                "请检查 ops 是否在 data_region.range 内、是否命中 protected_ranges、"
                "行列号/锚点是否有效",
            )
        except TodoNotFoundError as exc:
            self._fail(HTTPStatus.NOT_FOUND, str(exc), "请检查待办编号是否存在")
        except TodoClosedError as exc:
            self._fail(HTTPStatus.CONFLICT, str(exc),
                       "需要重问请新建一条待办并注明关联编号")
        except TodoCorruptError as exc:
            self._fail(HTTPStatus.CONFLICT, str(exc),
                       "待办数据损坏已拒绝覆盖，请人工检查")
        except TodoGateError as exc:
            self._fail(HTTPStatus.FORBIDDEN, str(exc),
                       "请先在待办页完成人工答复或取消",
                       data={"unanswered": exc.ids})
        except NotFoundError as exc:
            self._fail(HTTPStatus.NOT_FOUND, str(exc),
                       "请先打开本地项目（POST /api/project/open），或检查 id 是否存在")
        except ValueError as exc:
            self._fail(HTTPStatus.BAD_REQUEST, str(exc), "请求体须为合法 JSON 对象")
        except Exception as exc:
            logger.exception("API POST 失败：%s", path)
            self._fail(HTTPStatus.INTERNAL_SERVER_ERROR, f"{type(exc).__name__}: {exc}")

    # -- PUT ---------------------------------------------------------------
    def do_PUT(self) -> None:
        from workbench.engine.workpaper_editor import CellEditError, EditConflictError

        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        _set_force_fresh(False)  # PUT 只写覆盖层，不涉及账套缓存
        if not self._write_auth_allowed():
            return
        handler = ROUTES_PUT.get(path)
        if handler is None:
            self._fail(HTTPStatus.NOT_FOUND, f"未知 PUT 路径：{path}")
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                raise ValueError("请求体为空")
            if length > 2_000_000:
                raise ValueError("请求体过大（上限 2MB）")
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(body, dict):
                raise ValueError("请求体必须是 JSON 对象")
            query = urllib.parse.parse_qs(parsed.query, keep_blank_values=False)
            self._ok(handler(self.config, query, body))
        except EditConflictError as exc:
            self._fail(
                HTTPStatus.CONFLICT,
                str(exc),
                "请刷新底稿（重新 GET /api/workpaper/editable）后再提交",
                data={
                    "current_revision": exc.current_revision,
                    "submitted_revision": exc.submitted_revision,
                    "conflicts": exc.conflicts,
                },
            )
        except CellEditError as exc:
            if exc.code == "forbidden":
                self._fail(HTTPStatus.FORBIDDEN, exc.reason,
                           "仅「空白且非公式/表头」的单元格可编辑；"
                           "改数请走调整分录或 Excel 回灌")
            else:
                self._fail(HTTPStatus.BAD_REQUEST, exc.reason,
                           "请检查 edits 的 row/col/value 类型与数值格式")
        except NotFoundError as exc:
            self._fail(HTTPStatus.NOT_FOUND, str(exc),
                       "请检查 id 是否为该账套中存在的底稿 ID")
        except FileNotFoundError as exc:
            self._fail(HTTPStatus.NOT_FOUND, f"账套路径不存在：{exc}",
                       "请在启动参数 --source 或请求 ?source= 中给出有效路径")
        except ValueError as exc:
            self._fail(HTTPStatus.BAD_REQUEST, str(exc), "请求体须为合法 JSON 对象")
        except Exception as exc:
            logger.exception("API PUT 失败：%s", path)
            self._fail(HTTPStatus.INTERNAL_SERVER_ERROR, f"{type(exc).__name__}: {exc}")

    # -- 静态托管（同源，无需 CORS） ---------------------------------------
    def _serve_static(self, path: str) -> None:
        root = self.config.web_root.resolve()
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        target = (root / rel).resolve()

        # 目录穿越防护：必须落在 web_root 内
        try:
            target.relative_to(root)
        except ValueError:
            self._fail(HTTPStatus.FORBIDDEN, "静态路径越界")
            return

        if target.is_dir():
            target = target / "index.html"
        if not target.is_file():
            self._fail(HTTPStatus.NOT_FOUND, f"静态资源不存在：{rel}",
                       f"静态根目录：{root}")
            return
        if target.suffix.lower() not in STATIC_SUFFIXES:
            self._fail(HTTPStatus.FORBIDDEN, f"不允许托管该类型：{target.suffix}")
            return

        content_type = {
            ".html": "text/html; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".js": "application/javascript; charset=utf-8",
            ".json": "application/json; charset=utf-8",
            ".svg": "image/svg+xml",
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
            ".ico": "image/x-icon",
            ".woff": "font/woff",
            ".woff2": "font/woff2",
            ".map": "application/json",
        }.get(target.suffix.lower(), "application/octet-stream")

        data = target.read_bytes()
        extra_headers: list[tuple[str, str]] = []
        if target.suffix.lower() == ".html" and self.config.write_token:
            # R10（2026-11-24）：写令牌不再内嵌页面明文（旧引导脚本暴露
            # window.__WB_WRITE_TOKEN__，页面源码可见）。改由 HttpOnly Cookie 承载：
            # 页面源码/JS 均不可见，浏览器同源写请求自动带 Cookie 过闸；
            # 无 Origin 的本机自动化调用不受影响，令牌文件/启动日志仍供排查。
            extra_headers.append((
                "Set-Cookie",
                f"wb_write_token={self.config.write_token}; "
                "Path=/; HttpOnly; SameSite=Strict",
            ))
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        for name, value in extra_headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)


#: 写接口令牌文件名（位于 ``out_dir`` 下，不在静态根目录，不会被 HTTP 托管）
WRITE_TOKEN_FILE = "workbench.token.json"


def _ensure_write_token(cfg: ApiConfig, *, persist: bool = False) -> str:
    """确保本次服务有写接口令牌，返回令牌；``persist=True`` 时同时写入 ``out_dir``。"""
    if not cfg.write_token:
        cfg.write_token = secrets.token_urlsafe(32)
    if persist and cfg.token_file is None:
        cfg.token_file = out_dir(WRITE_TOKEN_FILE)
        payload = {
            "token": cfg.write_token,
            "host": cfg.host,
            "port": cfg.port,
            "pid": os.getpid(),
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "note": "浏览器写请求令牌；本机无 Origin 的自动化调用不需要。服务重启后轮换。",
        }
        try:
            cfg.token_file.parent.mkdir(parents=True, exist_ok=True)
            cfg.token_file.write_text(
                json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
            try:
                os.chmod(cfg.token_file, 0o600)
            except OSError:  # pragma: no cover - Windows 上可能不支持
                pass
        except OSError as exc:  # 落盘失败不阻断启动，令牌仍在启动日志里
            logger.warning("写接口令牌落盘失败：%s（令牌仍打印在启动日志中）", exc)
            cfg.token_file = None
    return cfg.write_token


def build_server(cfg: ApiConfig) -> ThreadingHTTPServer:
    """构造（未启动的）HTTP 服务；便于测试用 ``port=0`` 取随机端口。"""
    _ensure_write_token(cfg, persist=False)
    _check_ecpa_artifacts()
    handler = type("BoundHandler", (_Handler,), {"config": cfg})
    return ThreadingHTTPServer((cfg.host, cfg.port), handler)


def _check_ecpa_artifacts() -> None:
    """启动自检 eCPA 数据包（SPEC F-12 / C6）：只告警，绝不阻断启动。"""
    try:
        from workbench.ecpa_semantics import artifacts as ecpa_artifacts

        status = ecpa_artifacts.verify()
        if status.available:
            logger.warning("[ecpa_semantics] 产物自检通过：version=%s counts=%s",
                           status.version, status.counts)
        else:
            logger.warning("[ecpa_semantics] 产物自检未通过：missing=%s hash_mismatch=%s error=%s",
                           status.missing, status.hash_mismatch, status.error)
    except Exception as exc:  # noqa: BLE001 - 自检不得阻断服务
        logger.warning("[ecpa_semantics] 产物自检异常（已忽略）：%s", exc)


def _warm_ledger(source: str) -> None:
    """启动后在后台预加载账套，避免首个 ``/api/health`` 卡十几秒。

    ``.eadt`` 底稿库首次解析需要读 731 张底稿 + 1.2 万行凭证（实测约 17 秒），
    而浏览器在服务起来后立刻就会请求 ``/api/health``；不预热的话界面会长时间停在
    "连接账套中…"，用户容易误以为服务没起来而反复重启。
    """
    if not source:
        return
    try:
        _ledger_entry(source)
        logger.info("[预热] 账套已加载：%s", source)
    except Exception as exc:  # noqa: BLE001 - 预热失败不影响后续按需加载与报错
        logger.warning("[预热] 账套预加载失败（稍后按需重试）：%s", exc)


def serve(cfg: ApiConfig, open_browser: bool = False) -> None:
    """启动服务（阻塞）。"""
    httpd = build_server(cfg)
    host, port = httpd.server_address[0], httpd.server_address[1]
    cfg.port = int(port)
    _ensure_write_token(cfg, persist=True)
    url = f"http://{host}:{port}/"
    logger.warning("无锡青松审计 · 本地 API 已启动：%s （静态根 %s）", url, cfg.web_root)
    logger.warning("浏览器写接口令牌：%s（%s）", cfg.write_token,
                   cfg.token_file or "未落盘")
    print(f"[无锡青松审计] 界面：{url}")
    print(f"                API ：{url}api/health")
    print(f"                写接口令牌：{cfg.write_token}")
    if cfg.token_file:
        print(f"                令牌文件：{cfg.token_file}")
    if cfg.project_root:
        _set_project_root(cfg.project_root)
        print(f"                项目：{cfg.project_root}（本地项目包，四端可写）")
    if cfg.source:
        print(f"                账套：{cfg.source}（只读）")
        # 后台预热：首次解析大账套可能十几秒，不能等到浏览器请求时才做
        threading.Thread(target=_warm_ledger, args=(cfg.source,), daemon=True).start()
    elif not cfg.project_root:
        print("                账套：未指定（界面将以演示数据显示）")
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n[无锡青松审计] 已停止。")
    finally:
        httpd.server_close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="workbench.api",
        description="无锡青松审计 · 本地 JSON API + 静态界面（纯标准库，仅绑 127.0.0.1）",
    )
    parser.add_argument("--source", default="", help="账套路径（.ecpa/.eadt/.xlsx/XML 目录/JSONL 目录）")
    parser.add_argument("--port", type=int, default=8765, help="监听端口（默认 8765）")
    parser.add_argument("--host", default="127.0.0.1", help="监听地址（默认仅本机）")
    parser.add_argument("--web-root", default="", help="静态目录（默认 ../05_web_ui）")
    parser.add_argument("--open", action="store_true", help="启动后自动打开浏览器")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = ApiConfig(
        source=args.source,
        host=args.host,
        port=args.port,
        web_root=Path(args.web_root) if args.web_root else None,
    )
    serve(cfg, open_browser=args.open)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
