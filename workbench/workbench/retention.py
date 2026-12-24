"""SEC-04 / SEC-06（2026-11-20 决策落地）。

- SEC-04：项目结清即删——按账套指纹清除 AI 会话/快照/生成物（账套原件始终只读）；
- SEC-06：AI 调用日志与快照保存 10 年——落盘时写入"保留至"字段（与底稿档案同周期）。

目录约定（与既有产物同侧）：
- 会话/快照根：``<out>/_mcp_snapshots/<指纹>/``、``<out>/底稿状态/``、``<out>/底稿编制/`` 等；
- 清单 ``purge_manifest.json`` 留痕（删了什么/何时/由谁），供合规答复"数据留多久"。
"""
from __future__ import annotations

import json
import shutil
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

RETENTION_YEARS = 10  # SEC-06 决策：与底稿档案同周期

#: SEC-04 可清除的生成物目录名（账套原件绝不在此列）
PURGEABLE_RELPATHS = (
    "_mcp_snapshots",
    "底稿状态",
    "底稿编制",
    "底稿生成",
    "审计报告",
    "底稿包",
    "归档",
)


def retention_until(created_at: str | None = None,
                    years: int = RETENTION_YEARS) -> str:
    """计算"保留至"时间戳（默认 10 年，SEC-06）。"""
    base = (datetime.fromisoformat(created_at) if created_at
            else datetime.now())
    return (base + timedelta(days=365 * years)).strftime("%Y-%m-%dT%H:%M:%S")


def stamp_retention(manifest: dict[str, Any],
                    created_at: str | None = None) -> dict[str, Any]:
    """给 manifest/快照元数据补 ``retention_until`` 字段（SEC-06）。"""
    manifest["retention_until"] = retention_until(created_at)
    manifest["retention_years"] = RETENTION_YEARS
    return manifest


def purge_project_artifacts(out_root: Path, fingerprint: str, *,
                            by: str, note: str = "") -> dict[str, Any]:
    """按账套指纹清除生成物（SEC-04：项目结清即删）。

    - 只删 ``PURGEABLE_RELPATHS`` 内、目录名/内容含该指纹的生成物；
    - 删除清单写入 ``purge_manifest.json``（by/at/保留策略），留痕可审计；
    - ``by`` 必须实名（谁发起的结清删除）。
    """
    by = str(by or "").strip()
    if not by:
        raise ValueError("SEC-04 结清删除必须实名：by 不能为空")
    out_root = Path(out_root)
    removed: list[str] = []
    for rel in PURGEABLE_RELPATHS:
        base = out_root / rel
        if not base.is_dir():
            continue
        for child in sorted(base.iterdir()):
            if fingerprint and fingerprint not in child.name:
                continue
            if child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink(missing_ok=True)
            removed.append(f"{rel}/{child.name}")
    manifest = {
        "action": "purge_project_artifacts",
        "fingerprint": fingerprint,
        "by": by,
        "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "note": note,
        "retention_policy": "项目结清即删（生成物）；账套原件只读不动",
        "removed": removed,
    }
    purge_log = out_root / "_purge_manifest.json"
    history: list[dict[str, Any]] = []
    if purge_log.is_file():
        try:
            history = json.loads(purge_log.read_text(encoding="utf-8"))
        except ValueError:
            history = []
    history.append(manifest)
    purge_log.write_text(json.dumps(history, ensure_ascii=False, indent=1),
                         encoding="utf-8")
    return manifest
