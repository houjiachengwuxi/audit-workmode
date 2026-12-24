# -*- coding: utf-8 -*-
"""工作台 HTTP 客户端：信封解包 + 错误映射 + 超时（纯标准库）。

只做三件事，不加业务逻辑：

1. 把工具参数拼成 ``?a=1&b=2``（中文/方括号路径走 urlencode，不拼命令行）；
2. 解开 ``{"ok": true, "data": ...}``；``ok=false`` 一律抛 :class:`WorkbenchAPIError`；
3. 网络/超时/JSON 解析失败也抛结构化错误，**绝不返回空结构冒充成功**。
"""

from __future__ import annotations

import json
import socket
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Optional

#: 默认超时（读接口）。报表/报告类由调用点传更大的值。
DEFAULT_TIMEOUT = 30.0


class WorkbenchAPIError(RuntimeError):
    """工作台返回的业务错误（4xx/5xx 或 ok=false）。"""

    def __init__(
        self,
        message: str,
        *,
        hint: str = "",
        http_status: Optional[int] = None,
        endpoint: str = "",
        data: Any = None,
        kind: str = "api",
    ) -> None:
        super().__init__(message)
        self.hint = hint
        self.http_status = http_status
        self.endpoint = endpoint
        self.data = data
        self.kind = kind

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "ok": False,
            "error": str(self),
            "hint": self.hint,
            "http_status": self.http_status,
            "endpoint": self.endpoint,
            "error_type": self.kind,
        }
        if self.data is not None:
            payload["data"] = self.data
        return payload


def _clean(params: dict[str, Any]) -> dict[str, str]:
    """丢弃 None / 空串 / 空列表；布尔转 1/0；数字转字符串。"""
    out: dict[str, str] = {}
    for key, value in (params or {}).items():
        if value is None:
            continue
        if isinstance(value, bool):
            out[key] = "1" if value else "0"
            continue
        if isinstance(value, (list, tuple)):
            if not value:
                continue
            out[key] = ",".join(str(item) for item in value)
            continue
        text = str(value).strip()
        if text == "":
            continue
        out[key] = text
    return out


class WorkbenchClient:
    def __init__(self, base_url: str, source: str = "", default_timeout: float = DEFAULT_TIMEOUT) -> None:
        self.base_url = base_url.rstrip("/")
        self.source = (source or "").strip()
        self.default_timeout = default_timeout

    # -- 低层 ------------------------------------------------------------- #
    def get(
        self,
        endpoint: str,
        params: Optional[dict[str, Any]] = None,
        *,
        source: str = "",
        timeout: Optional[float] = None,
    ) -> dict[str, Any]:
        """GET 一个 JSON 端点，返回 ``data``；任何失败都抛结构化异常。"""
        merged = dict(params or {})
        # 账套覆盖：显式传入优先；与实例默认账套不同时必须显式带 ?source=，
        # 否则服务端会用启动时的默认账套（那就成了"静默取错账套"）。
        wanted = (source or self.source or "").strip()
        if wanted:
            merged["source"] = wanted
        query = urllib.parse.urlencode(_clean(merged), encoding="utf-8")
        url = f"{self.base_url}{endpoint}" + (f"?{query}" if query else "")
        req = urllib.request.Request(url, method="GET", headers={"Accept": "application/json"})
        timeout_value = timeout if timeout is not None else self.default_timeout
        try:
            with urllib.request.urlopen(req, timeout=timeout_value) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                status = resp.status
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
            raise self._http_error(exc.code, endpoint, raw) from None
        except (socket.timeout, TimeoutError):
            raise WorkbenchAPIError(
                f"请求超时（{timeout_value:.0f}s）：{endpoint}",
                hint="账套可能仍在加载或数据量过大；可稍后重试，不要改写成空结果",
                http_status=None, endpoint=endpoint, kind="timeout",
            ) from None
        except urllib.error.URLError as exc:
            raise WorkbenchAPIError(
                f"无法连接工作台服务：{exc.reason}",
                hint="服务可能已停止；请确认 127.0.0.1 上的工作台服务仍在运行",
                endpoint=endpoint, kind="connection",
            ) from None

        try:
            body = json.loads(raw or "{}")
        except json.JSONDecodeError as exc:
            raise WorkbenchAPIError(
                f"响应不是合法 JSON（HTTP {status}）：{raw[:200]}",
                hint="可能连到了非本服务的端口，或服务端返回了静态页面",
                http_status=status, endpoint=endpoint, kind="protocol",
            ) from exc

        if not isinstance(body, dict) or body.get("ok") is not True:
            error = str(body.get("error") or "") if isinstance(body, dict) else ""
            hint = str(body.get("hint") or "") if isinstance(body, dict) else ""
            data = body.get("data") if isinstance(body, dict) else None
            raise WorkbenchAPIError(
                error or f"接口返回 ok=false（HTTP {status}）",
                hint=hint, http_status=status, endpoint=endpoint, data=data, kind="api",
            )
        data = body.get("data")
        return data if isinstance(data, dict) else {"value": data}

    # -- 写：POST（阶段 2） ------------------------------------------------- #
    def post(
        self,
        endpoint: str,
        body: dict[str, Any],
        *,
        source: str = "",
        timeout: Optional[float] = None,
    ) -> dict[str, Any]:
        """POST 一个 JSON 端点。错误映射与 GET 完全一致，**不重试**。"""
        wanted = (source or self.source or "").strip()
        query = urllib.parse.urlencode(_clean({"source": wanted}), encoding="utf-8")
        url = f"{self.base_url}{endpoint}" + (f"?{query}" if query else "")
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            url, data=payload, method="POST",
            headers={"Accept": "application/json", "Content-Type": "application/json; charset=utf-8"},
        )
        timeout_value = timeout if timeout is not None else self.default_timeout
        try:
            with urllib.request.urlopen(req, timeout=timeout_value) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                status = resp.status
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
            raise self._http_error(exc.code, endpoint, raw) from None
        except (socket.timeout, TimeoutError):
            raise WorkbenchAPIError(
                f"写入请求超时（{timeout_value:.0f}s）：{endpoint}",
                hint="写入结果未知，禁止重放；请先用只读接口回读确认当前状态",
                endpoint=endpoint, kind="timeout",
            ) from None
        except urllib.error.URLError as exc:
            raise WorkbenchAPIError(
                f"无法连接工作台服务：{exc.reason}",
                hint="服务可能已停止；写入未确认，禁止重试",
                endpoint=endpoint, kind="connection",
            ) from None

        try:
            body_json = json.loads(raw or "{}")
        except json.JSONDecodeError as exc:
            raise WorkbenchAPIError(
                f"响应不是合法 JSON（HTTP {status}）：{raw[:200]}",
                http_status=status, endpoint=endpoint, kind="protocol",
            ) from exc
        if not isinstance(body_json, dict) or body_json.get("ok") is not True:
            error = str(body_json.get("error") or "") if isinstance(body_json, dict) else ""
            hint = str(body_json.get("hint") or "") if isinstance(body_json, dict) else ""
            raise WorkbenchAPIError(
                error or f"接口返回 ok=false（HTTP {status}）",
                hint=hint, http_status=status, endpoint=endpoint,
                data=body_json.get("data") if isinstance(body_json, dict) else None, kind="api",
            )
        data = body_json.get("data")
        return data if isinstance(data, dict) else {"value": data}

    def put(
        self,
        endpoint: str,
        body: dict[str, Any],
        *,
        source: str = "",
        timeout: Optional[float] = None,
    ) -> dict[str, Any]:
        """PUT 一个 JSON 端点（cell_write 用）。错误映射同 POST。"""
        wanted = (source or self.source or "").strip()
        query = urllib.parse.urlencode(_clean({"source": wanted}), encoding="utf-8")
        url = f"{self.base_url}{endpoint}" + (f"?{query}" if query else "")
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            url, data=payload, method="PUT",
            headers={"Accept": "application/json", "Content-Type": "application/json; charset=utf-8"},
        )
        timeout_value = timeout if timeout is not None else self.default_timeout
        try:
            with urllib.request.urlopen(req, timeout=timeout_value) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                status = resp.status
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
            raise self._http_error(exc.code, endpoint, raw) from None
        except (socket.timeout, TimeoutError):
            raise WorkbenchAPIError(
                f"写入请求超时（{timeout_value:.0f}s）：{endpoint}",
                hint="写入结果未知，禁止重放；请先回读当前 revision", endpoint=endpoint, kind="timeout",
            ) from None
        except urllib.error.URLError as exc:
            raise WorkbenchAPIError(
                f"无法连接工作台服务：{exc.reason}", endpoint=endpoint, kind="connection",
            ) from None
        try:
            body_json = json.loads(raw or "{}")
        except json.JSONDecodeError as exc:
            raise WorkbenchAPIError(
                f"响应不是合法 JSON（HTTP {status}）：{raw[:200]}",
                http_status=status, endpoint=endpoint, kind="protocol",
            ) from exc
        if not isinstance(body_json, dict) or body_json.get("ok") is not True:
            error = str(body_json.get("error") or "") if isinstance(body_json, dict) else ""
            hint = str(body_json.get("hint") or "") if isinstance(body_json, dict) else ""
            raise WorkbenchAPIError(
                error or f"接口返回 ok=false（HTTP {status}）", hint=hint,
                http_status=status, endpoint=endpoint,
                data=body_json.get("data") if isinstance(body_json, dict) else None, kind="api",
            )
        data = body_json.get("data")
        return data if isinstance(data, dict) else {"value": data}

    def _http_error(self, status: int, endpoint: str, raw: str) -> WorkbenchAPIError:
        try:
            body = json.loads(raw or "{}")
        except json.JSONDecodeError:
            body = {}
        error = str(body.get("error") or f"HTTP {status}")
        hint = str(body.get("hint") or "")
        return WorkbenchAPIError(
            error, hint=hint, http_status=status, endpoint=endpoint,
            data=body.get("data"), kind="http",
        )

    # -- 高层：多个端点拼一个工具 ------------------------------------------ #
    def get_many(
        self,
        calls: list[tuple[str, str, dict[str, Any], float]],
        *,
        source: str = "",
        strict_endpoints: tuple[str, ...] = (),
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """依次取多个端点。

        返回 ``(结果字典, 失败清单)``。``strict_endpoints`` 中的端点失败时直接抛出
        （属于工具的核心数据，缺失即不成立）；其余端点失败只记入失败清单，
        由工具在 ``notes`` 里原样说明——不补 0、不伪造成功。
        """
        data: dict[str, Any] = {}
        failures: list[dict[str, Any]] = []
        for key, endpoint, params, timeout in calls:
            try:
                data[key] = self.get(endpoint, params, source=source, timeout=timeout)
            except WorkbenchAPIError as exc:
                if endpoint in strict_endpoints:
                    raise
                failures.append({
                    "key": key, "endpoint": endpoint,
                    "error": str(exc), "hint": exc.hint, "http_status": exc.http_status,
                })
        return data, failures
