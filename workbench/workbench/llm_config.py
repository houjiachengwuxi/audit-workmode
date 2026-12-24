# -*- coding: utf-8 -*-
"""LLM 配置管理：安全地读写 ``.env`` 中的模型接入参数，并做连通性自检。

为什么单独成模块
----------------
1. **不手改文件**：密钥写入 ``.env`` 时保留其它配置行与注释，避免用户手工编辑出错。
2. **不泄露**：读取接口只返回**掩码**后的密钥（``sk-****abcd``），日志与界面均不打印明文。
3. **可自检**：写入后可立即发一次最小请求验证连通，明确区分"配好了"与"能用了"。

用法（CLI）::

    python -m workbench.cli llm --show
    python -m workbench.cli llm --key sk-xxxx --base-url https://api.deepseek.com --model deepseek-chat
    python -m workbench.cli llm --test
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

__all__ = [
    "LlmSettings",
    "LlmConfigError",
    "env_path",
    "read_settings",
    "save_settings",
    "mask_key",
    "probe_connection",
    "test_connection",
    "list_models",
    "DEFAULT_BASE_URL",
    "DEFAULT_MODEL",
]

DEFAULT_BASE_URL = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-chat"

ENV_NAME = ".env"
EXAMPLE_NAME = ".env.example"

#: 写入 .env 时管控的键（其余行原样保留）
MANAGED_KEYS = ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY")


class LlmConfigError(RuntimeError):
    """LLM 配置读写异常。"""


def env_path(root: str | Path | None = None) -> Path:
    """返回项目 ``.env`` 路径（默认取本模块上两级目录，即 03_workbench/）。"""
    base = Path(root) if root else Path(__file__).resolve().parent.parent
    return base / ENV_NAME


@dataclass
class LlmSettings:
    """LLM 接入配置（密钥以掩码形式对外）。"""

    base_url: str
    model: str
    has_key: bool
    key_masked: str
    env_file: str
    #: 当前密钥来源：``env``（系统环境变量）/ ``.env``（配置文件）/ ``none``（未配置）。
    #: 用于界面明确提示"实际生效的是哪一份"，避免"界面填了新的、实际仍用旧的"。
    key_source: str = "none"

    def as_dict(self) -> dict[str, str | bool]:
        return {
            "base_url": self.base_url,
            "model": self.model,
            "has_key": self.has_key,
            "key_masked": self.key_masked,
            "env_file": self.env_file,
            "key_source": self.key_source,
        }


def mask_key(key: str) -> str:
    """把密钥掩码为 ``sk-****abcd``（保留前 3 后 4，长度不足则全掩）。"""
    k = (key or "").strip()
    if not k:
        return "（未配置）"
    if len(k) <= 8:
        return "*" * len(k)
    return f"{k[:3]}{'*' * 4}{k[-4:]}"


def _read_env_lines(path: Path) -> list[str]:
    if path.exists():
        return path.read_text(encoding="utf-8-sig").splitlines()
    return []


def _parse(lines: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for ln in lines:
        s = ln.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, _, v = s.partition("=")
        out[k.strip()] = v.strip()
    return out


def read_settings(root: str | Path | None = None) -> LlmSettings:
    """读取当前 LLM 配置（``.env`` → 回落到 ``.env.example`` → 环境变量覆盖）。

    环境变量 ``LLM_BASE_URL`` / ``LLM_MODEL`` / ``LLM_API_KEY`` 优先于文件——
    与 :class:`workbench.config.Settings` 的优先级保持一致，避免"界面显示 A、实际用 B"。
    """
    p = env_path(root)
    file_vals = _parse(_read_env_lines(p))
    if not file_vals:
        file_vals = _parse(_read_env_lines(p.parent / EXAMPLE_NAME))
    vals = dict(file_vals)
    key_source = "none"
    for name in MANAGED_KEYS:
        # 环境变量**存在即覆盖**（包括空串——显式置空表示"禁用该密钥"）
        if name in os.environ:
            vals[name] = os.environ[name].strip()
            if name == "LLM_API_KEY":
                key_source = "env" if vals[name] else "none"
    key = vals.get("LLM_API_KEY", "")
    if key and key_source == "none":
        key_source = ".env"
    return LlmSettings(
        base_url=vals.get("LLM_BASE_URL", DEFAULT_BASE_URL),
        model=vals.get("LLM_MODEL", DEFAULT_MODEL),
        has_key=bool(key.strip()),
        key_masked=mask_key(key),
        env_file=str(p),
        key_source=key_source if key.strip() else "none",
    )


def save_settings(
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    root: str | Path | None = None,
) -> Path:
    """把 LLM 配置写入 ``.env``（保留其它行与注释；未给的项沿用现值）。

    :returns: 写入的 ``.env`` 路径
    :raises LlmConfigError: 密钥含换行等非法字符
    """
    for label, val in (("API key", api_key), ("base_url", base_url), ("model", model)):
        if val is not None and re.search(r"[\r\n]", val):
            raise LlmConfigError(f"{label} 含换行符，拒绝写入")

    if api_key is not None:
        api_key = api_key.strip()
        if not api_key:
            raise LlmConfigError("API key 不能为空（如需更换请填写新密钥）")
    if base_url is not None:
        base_url = base_url.strip().rstrip("/")
        parsed = urllib.parse.urlparse(base_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise LlmConfigError(f"base_url 非法：{base_url!r}（须为 http(s) 地址）")
    if model is not None:
        model = model.strip()
        if not model:
            raise LlmConfigError("模型名称不能为空")

    p = env_path(root)
    lines = _read_env_lines(p)
    if not lines:
        # 首次创建：以 .env.example 为模板（保留注释与其它配置项）
        lines = _read_env_lines(p.parent / EXAMPLE_NAME) or [
            "# 年审智能工作台环境配置",
            "DATA_DIR=data",
        ]

    updates = {
        "LLM_BASE_URL": base_url,
        "LLM_MODEL": model,
        "LLM_API_KEY": api_key,
    }
    seen: set[str] = set()
    out: list[str] = []
    for ln in lines:
        s = ln.strip()
        if s and not s.startswith("#") and "=" in s:
            k = s.split("=", 1)[0].strip()
            if k in updates:
                seen.add(k)
                if updates[k] is not None:
                    out.append(f"{k}={updates[k]}")
                else:
                    out.append(ln)
                continue
        out.append(ln)
    for k in MANAGED_KEYS:
        if k not in seen and updates.get(k) is not None:
            out.append(f"{k}={updates[k]}")

    p.write_text("\n".join(out).rstrip() + "\n", encoding="utf-8")
    return p


def _resolve_key(explicit: str | None = None) -> str:
    """密钥优先级：显式参数 → 环境变量（存在即生效，含空串）→ ``.env``。"""
    if explicit is not None and explicit.strip():
        return explicit.strip()
    if "LLM_API_KEY" in os.environ:
        return os.environ["LLM_API_KEY"].strip()
    return _raw_key()


def probe_connection(
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    timeout: float = 30.0,
) -> dict[str, object]:
    """发一次最小 chat 请求验证连通性（支持"未保存先测试"）。

    返回 ``{ok, message, latency_ms, base_url, model, masked_key}``。
    **任何返回都不含明文密钥**。
    """
    s = read_settings()
    key = _resolve_key(api_key)
    base = (base_url or s.base_url or DEFAULT_BASE_URL).strip().rstrip("/")
    name = (model or s.model or DEFAULT_MODEL).strip()
    out: dict[str, object] = {
        "ok": False,
        "message": "",
        "latency_ms": 0,
        "base_url": base,
        "model": name,
        "masked_key": mask_key(key),
    }
    if not key:
        out["message"] = "未配置 LLM_API_KEY（仍为 MOCK 模式）。请在「模型设置」中填写密钥"
        return out
    try:
        from openai import OpenAI
    except Exception as exc:  # noqa: BLE001
        out["message"] = f"openai 客户端不可用：{type(exc).__name__}: {exc}"
        return out

    started = time.perf_counter()
    try:
        client = OpenAI(api_key=key, base_url=base, timeout=timeout)
        resp = client.chat.completions.create(
            model=name,
            messages=[{"role": "user", "content": "ping"}],
            max_tokens=8,
        )
        got = (resp.choices[0].message.content or "").strip()
        out["ok"] = True
        if got:
            out["message"] = f"连通成功：{base} / {name}（返回 {len(got)} 字符）"
        else:
            # 推理型模型（如 deepseek-flash / reasoner）在极小的 max_tokens 下会把预算
            # 全部用于 reasoning，正文为空——**鉴权与端点已确认正常**，不得误判为失败。
            usage = getattr(resp, "usage", None)
            rt = getattr(getattr(usage, "completion_tokens_details", None), "reasoning_tokens", None)
            extra = f"，推理 token {rt}" if rt else ""
            out["message"] = (
                f"连通成功：{base} / {name}（推理型模型：本次探测未返回正文{extra}；"
                "鉴权与端点正常，实际问答不受影响）"
            )
    except Exception as exc:  # noqa: BLE001
        out["message"] = f"连通失败：{type(exc).__name__}: {str(exc)[:180]}"
    finally:
        out["latency_ms"] = int((time.perf_counter() - started) * 1000)
    return out


def test_connection(timeout: float = 20.0) -> tuple[bool, str]:
    """向后兼容的连通自检：``(是否成功, 说明文字)``。"""
    result = probe_connection(timeout=timeout)
    return bool(result["ok"]), str(result["message"])


def list_models(
    *,
    api_key: str | None = None,
    base_url: str | None = None,
    timeout: float = 20.0,
) -> dict[str, object]:
    """查询 OpenAI 兼容端点的 ``GET /models``（用于界面下拉选择）。

    返回 ``{ok, models, base_url, message}``；失败时 ``models=[]`` 并给出原因，
    **不抛异常、不回显密钥**。
    """
    s = read_settings()
    key = _resolve_key(api_key)
    base = (base_url or s.base_url or DEFAULT_BASE_URL).strip().rstrip("/")
    out: dict[str, object] = {"ok": False, "models": [], "base_url": base, "message": ""}
    if not key:
        out["message"] = "未配置 API 密钥，无法查询模型列表"
        return out
    req = urllib.request.Request(
        f"{base}/models", headers={"Authorization": f"Bearer {key}"}
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        models = [
            str(item.get("id"))
            for item in (payload.get("data") or [])
            if isinstance(item, dict) and item.get("id")
        ]
        out["ok"] = True
        out["models"] = models
        out["message"] = f"共 {len(models)} 个可用模型"
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:180]
        out["message"] = f"HTTP {exc.code}：{detail}"
    except Exception as exc:  # noqa: BLE001
        out["message"] = f"查询失败：{type(exc).__name__}: {str(exc)[:180]}"
    return out


def _raw_key() -> str:
    """内部用：取明文密钥（仅供 client 构造；不对外暴露）。"""
    return _parse(_read_env_lines(env_path())).get("LLM_API_KEY", "")
