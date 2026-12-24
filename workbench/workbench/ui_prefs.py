# -*- coding: utf-8 -*-
"""用户级 UI 偏好（最近/收藏，pine-pi 多项目 R02，AC-15/16）。

落 ``~/.auditpine/ui-prefs.json``（不随项目走）；双 UI（壳 picker 与 05_web_ui
切换器）经 ``/api/ui/prefs`` 同源消费。原子写沿用 run_store/todo_store 样板
（唯一 tmp 名 + os.replace + WinError32 有界重试）。recent≤5、去重倒序、
**仅切换成功由调用方写入**；损坏按空偏好处理并告警（非审计数据）。
"""
from __future__ import annotations

import json
import logging
import os
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

__all__ = ["prefs_path", "load", "record_recent", "add_favorite", "remove_favorite"]

RECENT_CAP = 5


def prefs_path() -> Path:
    raw = os.getenv("WORKBENCH_UI_PREFS_FILE", "")
    if raw and raw.strip():
        return Path(raw.strip()).expanduser()
    return Path.home() / ".auditpine" / "ui-prefs.json"


def _empty() -> dict[str, Any]:
    return {"recent": [], "favorites": []}


def load() -> dict[str, Any]:
    path = prefs_path()
    if not path.is_file():
        return _empty()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("ui-prefs 损坏，按空偏好处理：%s（%s）", path, exc)
        return _empty()
    if not isinstance(payload, dict):
        return _empty()
    data = _empty()
    for key in ("recent", "favorites"):
        items = payload.get(key)
        if isinstance(items, list):
            data[key] = [i for i in items if isinstance(i, dict) and i.get("source")]
    return data


def _save(data: dict[str, Any]) -> None:
    path = prefs_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        last_error: OSError | None = None
        for attempt in range(3):
            try:
                os.replace(tmp, path)
                last_error = None
                break
            except OSError as exc:
                last_error = exc
                time.sleep(0.02 * (2 ** attempt))
        if last_error is not None:
            raise last_error
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def _entry(source: str, label: str) -> dict[str, Any]:
    return {
        "source": str(source),
        "label": str(label or ""),
        "ts": datetime.now().isoformat(timespec="seconds"),
    }


def record_recent(source: str, label: str) -> dict[str, Any]:
    data = load()
    data["recent"] = [i for i in data["recent"] if i.get("source") != source]
    data["recent"].insert(0, _entry(source, label))
    data["recent"] = data["recent"][:RECENT_CAP]
    _save(data)
    return data


def add_favorite(source: str, label: str) -> dict[str, Any]:
    data = load()
    if not any(i.get("source") == source for i in data["favorites"]):
        data["favorites"].append(_entry(source, label))
    _save(data)
    return data


def remove_favorite(source: str) -> dict[str, Any]:
    data = load()
    data["favorites"] = [i for i in data["favorites"] if i.get("source") != source]
    _save(data)
    return data
