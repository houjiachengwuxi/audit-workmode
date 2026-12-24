# -*- coding: utf-8 -*-
"""自定义模型档案（多模型管理）。

对齐 Trae「添加自定义模型」的交互：用户可以维护**多个模型档案**（名称 / 提供商 /
端点 / 模型 ID / 密钥），随时切换"当前使用"的模型，逐个测试连通性，并从端点
拉取可用模型列表。

设计要点
--------
1. **密钥不落明文**：Windows 下用 DPAPI（``CryptProtectData``，当前用户作用域）
   加密后存盘；非 Windows 或 DPAPI 不可用时降级为 base64 并在档案中标记
   ``weak_storage=true``，界面会明确提示风险（绝不静默降级）。
2. **对外只给掩码**：任何 API 返回都不含明文密钥（``sk-****abcd``）。
3. **单一事实源**：切换档案时把该档案写回 ``.env``（复用既有 ``save_settings``），
   保证引擎、CLI、桌面端读取到的是同一份配置。
4. **不破坏既有用法**：未创建任何档案时，系统仍按 ``.env`` 的单模型配置工作。

存储位置：``03_workbench/llm_profiles.json``（含加密密钥，已在 .gitignore 语义上
视为本地机密文件，不应提交）。
"""

from __future__ import annotations

import base64
import ctypes
import json
import os
import re
import time
import uuid
from ctypes import wintypes
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional

from workbench.llm_config import (
    DEFAULT_BASE_URL,
    DEFAULT_MODEL,
    LlmConfigError,
    list_models as _list_models,
    mask_key,
    probe_connection as _probe,
    read_settings,
    save_settings,
)

__all__ = [
    "PRESETS",
    "ModelProfile",
    "ProfilesError",
    "profiles_path",
    "list_profiles",
    "upsert_profile",
    "delete_profile",
    "set_active",
    "get_active_profile",
    "test_profile",
    "fetch_models",
    "sync_active_to_env",
]

PROFILES_NAME = "llm_profiles.json"

#: 常见 OpenAI 兼容端点预设（界面「提供商」下拉用）
PRESETS: dict[str, dict[str, Any]] = {
    "deepseek": {
        "label": "DeepSeek",
        "base_url": "https://api.deepseek.com",
        "models": ["deepseek-chat", "deepseek-flash"],
        "key_hint": "sk-...",
    },
    "openai": {
        "label": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "models": ["gpt-4o", "gpt-4o-mini"],
        "key_hint": "sk-...",
    },
    "dashscope": {
        "label": "阿里通义千问（兼容模式）",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "models": ["qwen-plus", "qwen-max", "qwen-turbo"],
        "key_hint": "sk-...",
    },
    "moonshot": {
        "label": "月之暗面 Kimi",
        "base_url": "https://api.moonshot.cn/v1",
        "models": ["moonshot-v1-8k", "moonshot-v1-32k", "moonshot-v1-128k"],
        "key_hint": "sk-...",
    },
    "zhipu": {
        "label": "智谱 GLM",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "models": ["glm-4-plus", "glm-4-air", "glm-4-flash"],
        "key_hint": "xxxx.xxxx",
    },
    "ollama": {
        "label": "本地 Ollama",
        "base_url": "http://127.0.0.1:11434/v1",
        "models": ["qwen2.5:14b", "llama3.1:8b"],
        "key_hint": "ollama（本地可不填）",
    },
    "custom": {
        "label": "自定义（OpenAI 兼容）",
        "base_url": "",
        "models": [],
        "key_hint": "填写你的密钥",
    },
}


class ProfilesError(RuntimeError):
    """模型档案读写/校验异常。"""


# --------------------------------------------------------------------------- #
# 密钥加密（Windows DPAPI，失败降级）
# --------------------------------------------------------------------------- #
class _DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _blob_in(data: bytes) -> _DATA_BLOB:
    buf = ctypes.create_string_buffer(data, len(data))
    return _DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))


def _blob_out(blob: _DATA_BLOB) -> bytes:
    size = int(blob.cbData)
    data = ctypes.string_at(blob.pbData, size)
    ctypes.windll.kernel32.LocalFree(blob.pbData)
    return data


def _dpapi_available() -> bool:
    return os.name == "nt" and hasattr(ctypes, "windll")


def protect_key(plain: str) -> tuple[str, bool]:
    """加密密钥，返回 ``(base64密文, 是否弱存储)``。"""
    if not plain:
        return "", False
    raw = plain.encode("utf-8")
    if _dpapi_available():
        try:
            blob_in = _blob_in(raw)
            blob_out = _DATA_BLOB()
            ok = ctypes.windll.crypt32.CryptProtectData(
                ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)
            )
            if ok:
                return "dpapi:" + base64.b64encode(_blob_out(blob_out)).decode("ascii"), False
        except Exception:  # noqa: BLE001 - 降级到 base64
            pass
    return "b64:" + base64.b64encode(raw).decode("ascii"), True


def unprotect_key(stored: str) -> str:
    """解密密钥；失败返回空串（由调用方按"未配置"处理）。"""
    if not stored:
        return ""
    try:
        if stored.startswith("dpapi:") and _dpapi_available():
            encrypted = base64.b64decode(stored.split(":", 1)[1])
            blob_in = _blob_in(encrypted)
            blob_out = _DATA_BLOB()
            ok = ctypes.windll.crypt32.CryptUnprotectData(
                ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)
            )
            if ok:
                return _blob_out(blob_out).decode("utf-8", errors="replace")
            return ""
        if stored.startswith("b64:"):
            return base64.b64decode(stored.split(":", 1)[1]).decode("utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        return ""
    return ""


# --------------------------------------------------------------------------- #
# 档案模型
# --------------------------------------------------------------------------- #
@dataclass
class ModelProfile:
    """一个模型档案（对外表示；密钥只给掩码）。"""

    id: str
    name: str
    provider: str = "custom"
    base_url: str = ""
    model: str = ""
    key_hint: str = ""
    active: bool = False
    created_at: float = field(default_factory=time.time)
    last_test: Optional[dict[str, Any]] = None
    weak_storage: bool = False
    #: 仅内部使用：加密后的密钥（序列化时不对外）
    key_enc: str = ""

    def public(self) -> dict[str, Any]:
        d = asdict(self)
        d.pop("key_enc", None)
        return d


def profiles_path(root: str | Path | None = None) -> Path:
    base = Path(root) if root else Path(__file__).resolve().parent.parent
    return base / PROFILES_NAME


def _load_raw(root: str | Path | None = None) -> dict[str, Any]:
    p = profiles_path(root)
    if not p.exists():
        return {"version": 1, "active_id": "", "profiles": []}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        raise ProfilesError(f"模型档案文件损坏：{p}（{exc}）") from exc
    if not isinstance(data, dict) or not isinstance(data.get("profiles"), list):
        raise ProfilesError(f"模型档案结构非法：{p}")
    return data


def _save_raw(data: dict[str, Any], root: str | Path | None = None) -> Path:
    p = profiles_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)
    return p


def _to_profile(d: dict[str, Any], active_id: str) -> ModelProfile:
    return ModelProfile(
        id=str(d.get("id", "")),
        name=str(d.get("name", "")),
        provider=str(d.get("provider", "custom")),
        base_url=str(d.get("base_url", "")),
        model=str(d.get("model", "")),
        key_hint=str(d.get("key_hint", "")),
        active=(str(d.get("id", "")) == active_id),
        created_at=float(d.get("created_at", 0) or 0),
        last_test=d.get("last_test"),
        weak_storage=bool(d.get("weak_storage", False)),
        key_enc=str(d.get("key_enc", "")),
    )


def list_profiles(root: str | Path | None = None) -> dict[str, Any]:
    """列出全部档案（密钥仅掩码）+ 当前生效配置。"""
    data = _load_raw(root)
    active_id = str(data.get("active_id", ""))
    items = [_to_profile(x, active_id).public() for x in data["profiles"] if isinstance(x, dict)]
    # 附加掩码：从加密串解出后立刻掩码，明文不出本函数
    for item, raw in zip(items, [x for x in data["profiles"] if isinstance(x, dict)]):
        item["key_masked"] = mask_key(unprotect_key(str(raw.get("key_enc", ""))))
    return {
        "active_id": active_id,
        "profiles": items,
        "presets": PRESETS,
        "env_fallback": read_settings().as_dict(),
    }


def _validate(name: str, base_url: str, model: str) -> None:
    if not name.strip():
        raise ProfilesError("档案名称不能为空")
    if not model.strip():
        raise ProfilesError("模型 ID 不能为空")
    if not re.match(r"^https?://", base_url.strip()):
        raise ProfilesError(f"端点地址须以 http:// 或 https:// 开头：{base_url!r}")


def upsert_profile(
    *,
    profile_id: str | None = None,
    name: str,
    provider: str = "custom",
    base_url: str = "",
    model: str = "",
    api_key: str | None = None,
    activate: bool = False,
    root: str | Path | None = None,
) -> dict[str, Any]:
    """新增或更新一个档案；``api_key=None`` 表示保持原密钥不变。"""
    _validate(name, base_url, model)
    data = _load_raw(root)
    items: list[dict[str, Any]] = [x for x in data["profiles"] if isinstance(x, dict)]
    pid = profile_id or uuid.uuid4().hex[:12]
    existing = next((x for x in items if str(x.get("id")) == pid), None)

    key_enc = existing.get("key_enc", "") if existing else ""
    weak = bool(existing.get("weak_storage", False)) if existing else False
    if api_key is not None:
        api_key = api_key.strip()
        if api_key:
            key_enc, weak = protect_key(api_key)
        else:
            key_enc, weak = "", False

    record = {
        "id": pid,
        "name": name.strip(),
        "provider": provider or "custom",
        "base_url": base_url.strip().rstrip("/"),
        "model": model.strip(),
        "key_enc": key_enc,
        "key_hint": str((existing or {}).get("key_hint", "")),
        "created_at": float((existing or {}).get("created_at", time.time()) or time.time()),
        "last_test": (existing or {}).get("last_test"),
        "weak_storage": weak,
    }
    if existing:
        items = [record if str(x.get("id")) == pid else x for x in items]
    else:
        items.append(record)
    data["profiles"] = items
    if activate or not data.get("active_id"):
        data["active_id"] = pid
    _save_raw(data, root)
    if activate:
        sync_active_to_env(root)
    return list_profiles(root)


def delete_profile(profile_id: str, root: str | Path | None = None) -> dict[str, Any]:
    data = _load_raw(root)
    items = [x for x in data["profiles"] if isinstance(x, dict) and str(x.get("id")) != profile_id]
    if len(items) == len(data["profiles"]):
        raise ProfilesError(f"档案不存在：{profile_id}")
    data["profiles"] = items
    if str(data.get("active_id")) == profile_id:
        data["active_id"] = str(items[0]["id"]) if items else ""
        if data["active_id"]:
            _save_raw(data, root)
            sync_active_to_env(root)
            return list_profiles(root)
    _save_raw(data, root)
    return list_profiles(root)


def get_active_profile(root: str | Path | None = None) -> Optional[ModelProfile]:
    data = _load_raw(root)
    active_id = str(data.get("active_id", ""))
    if not active_id:
        return None
    for x in data["profiles"]:
        if isinstance(x, dict) and str(x.get("id")) == active_id:
            return _to_profile(x, active_id)
    return None


def sync_active_to_env(root: str | Path | None = None) -> bool:
    """把当前档案写回 ``.env``（引擎/CLI/桌面端统一读到同一配置）。

    ``root`` 用于测试隔离：传入临时目录时只写该目录下的 ``.env``，
    **不得**触碰项目真实配置（历史上因未透传 root 导致测试值污染真实 .env）。
    """
    prof = get_active_profile(root)
    if prof is None:
        return False
    key = unprotect_key(prof.key_enc)
    try:
        save_settings(
            base_url=prof.base_url or DEFAULT_BASE_URL,
            model=prof.model or DEFAULT_MODEL,
            api_key=key or None,
            root=root,
        )
    except LlmConfigError:
        return False
    if root is None:
        from workbench.config import reload_settings

        reload_settings()
    return True


def set_active(profile_id: str, root: str | Path | None = None) -> dict[str, Any]:
    data = _load_raw(root)
    if not any(str(x.get("id")) == profile_id for x in data["profiles"] if isinstance(x, dict)):
        raise ProfilesError(f"档案不存在：{profile_id}")
    data["active_id"] = profile_id
    _save_raw(data, root)
    ok = sync_active_to_env(root)
    result = list_profiles(root)
    result["synced_to_env"] = ok
    return result


def _resolve_target(profile_id: str | None, root: str | Path | None) -> tuple[str, str, str]:
    """解析 (base_url, model, key)：档案优先，缺省回落到 .env。"""
    if profile_id:
        data = _load_raw(root)
        rec = next((x for x in data["profiles"] if isinstance(x, dict) and str(x.get("id")) == profile_id), None)
        if rec is None:
            raise ProfilesError(f"档案不存在：{profile_id}")
        return (
            str(rec.get("base_url", "")),
            str(rec.get("model", "")),
            unprotect_key(str(rec.get("key_enc", ""))),
        )
    s = read_settings()
    return s.base_url, s.model, ""


def test_profile(profile_id: str | None = None, root: str | Path | None = None) -> dict[str, Any]:
    """测试某个档案（或当前 .env 配置）的连通性。"""
    base, model, key = _resolve_target(profile_id, root)
    result = _probe(api_key=key or None, base_url=base or None, model=model or None)
    if profile_id:
        data = _load_raw(root)
        for rec in data["profiles"]:
            if isinstance(rec, dict) and str(rec.get("id")) == profile_id:
                rec["last_test"] = {
                    "ok": bool(result.get("ok")),
                    "message": str(result.get("message", ""))[:300],
                    "latency_ms": int(result.get("latency_ms", 0) or 0),
                    "at": time.time(),
                }
        _save_raw(data, root)
    return result


def fetch_models(profile_id: str | None = None, root: str | Path | None = None) -> dict[str, Any]:
    """从档案端点拉取可用模型列表。"""
    base, _model, key = _resolve_target(profile_id, root)
    return _list_models(api_key=key or None, base_url=base or None)
