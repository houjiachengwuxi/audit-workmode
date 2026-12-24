# -*- coding: utf-8 -*-
"""Jet/ACE 账套库的「默认口令」尝试器（W3 探针）。

**能力边界（实测事实，先读）**
----------------------------
``ecpa_interfaces.json`` 中确有 18 家厂商声明了 ``db_pass_declared``，但源定义把这些值
**统一掩码为 ``****``**——即"声明了口令存在"，却不给口令内容。因此本模块：

* :func:`declared_passwords` 只返回**非掩码**的真实值（当前资产中为空列表）；
* :func:`declaration_summary` 如实报告"哪几家声明了、值被掩码"；
* :func:`try_open_access` 对**调用方提供的**口令逐一验证（ACE OLEDB 12.0，只读打开）；
* :func:`probe_default_password` 是给导入链路的挂钩：无可用口令时**直接返回 None**，
  不做任何"猜口令"式尝试。

**绝不记录口令明文**：返回值用于本次连接，落盘只写厂商名。
"""

from __future__ import annotations

import json
import logging
import subprocess
import sys
from pathlib import Path
from typing import Any, Iterable, Optional

__all__ = [
    "MASKED_PASSWORD",
    "declared_passwords",
    "declaration_summary",
    "try_open_access",
    "probe_default_password",
]

logger = logging.getLogger(__name__)

MASKED_PASSWORD = "****"

_RULES_DIR = Path(__file__).resolve().parent.parent / "rules"
INTERFACES_PATH = _RULES_DIR / "ecpa_interfaces.json"


def _interfaces(path: Optional[str | Path] = None) -> list[dict]:
    target = Path(path) if path else INTERFACES_PATH
    payload = json.loads(target.read_text(encoding="utf-8"))
    return payload.get("interfaces") or []


def _is_masked(value: Any) -> bool:
    text = str(value or "").strip()
    return not text or set(text) <= {"*"}


def declared_passwords(path: Optional[str | Path] = None) -> list[str]:
    """返回**可直接使用**的声明口令（去重保序）。掩码值一律排除。"""
    found: list[str] = []
    for entry in _interfaces(path):
        value = str(entry.get("db_pass_declared") or "").strip()
        if value and not _is_masked(value) and value not in found:
            found.append(value)
    return found


def declaration_summary(path: Optional[str | Path] = None) -> dict:
    """声明状况汇总：哪些厂商声明了口令、掩码几家、可用几条。"""
    declared = [str(e.get("name") or "") for e in _interfaces(path)
                if str(e.get("db_pass_declared") or "").strip()]
    masked = [str(e.get("name") or "") for e in _interfaces(path)
              if str(e.get("db_pass_declared") or "").strip()
              and _is_masked(e.get("db_pass_declared"))]
    return {
        "declared_count": len(declared),
        "masked_count": len(masked),
        "usable_count": len(declared_passwords(path)),
        "declared_vendors": declared,
        "note": ("源定义将口令值掩码为 ****：可确认\"该厂商库有口令\"，"
                 "但口令内容需向厂商或事务所索取"),
    }


def _probe_script(db_path: str, password: str) -> str:
    """生成只读打开测试的 PowerShell 脚本（不查询任何业务表）。"""
    safe_path = db_path.replace("'", "''")
    safe_password = password.replace("'", "''")
    return (
        "$ErrorActionPreference='Stop'\n"
        f"$db='{safe_path}'\n$pwd='{safe_password}'\n"
        "try {\n"
        "  $cs=\"Provider=Microsoft.ACE.OLEDB.12.0;Data Source=$db;"
        "Persist Security Info=false;Jet OLEDB:Database Password=$pwd;\"\n"
        "  $c=New-Object System.Data.OleDb.OleDbConnection($cs)\n"
        "  $c.Open()\n"
        "  $t=$c.GetSchema('Tables')\n"
        "  [pscustomobject]@{ok=$true;tables=$t.Rows.Count}|ConvertTo-Json -Compress\n"
        "  $c.Close()\n"
        "} catch {\n"
        "  [pscustomobject]@{ok=$false;error=$_.Exception.Message}|ConvertTo-Json -Compress\n"
        "}\n"
    )


def try_open_access(path: str | Path, passwords: Iterable[str],
                    timeout: int = 60) -> list[dict]:
    """逐一验证口令能否打开账套库。

    :returns: ``[{ok, tables?/error?, index}]``；非 Windows 或无 PowerShell 时返回 ``[]``
        （并在日志中说明原因），**不抛异常**。
    """
    if sys.platform != "win32":  # pragma: no cover - 取决于运行环境
        logger.info("[口令探针] 非 Windows 环境，跳过 ACE OLEDB 验证")
        return []
    db_path = str(Path(path).resolve())
    results: list[dict] = []
    for index, password in enumerate(passwords, start=1):
        script = _probe_script(db_path, password)
        try:
            completed = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                 "-Command", script],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=timeout, check=False)
        except (OSError, subprocess.SubprocessError) as exc:  # pragma: no cover
            logger.warning("[口令探针] PowerShell 调用失败：%s", exc)
            results.append({"index": index, "ok": False, "error": f"PowerShell 不可用: {exc}"})
            continue
        raw = (completed.stdout or "").strip().splitlines()
        payload: dict = {}
        if raw:
            try:
                payload = json.loads(raw[-1])
            except ValueError:
                payload = {"ok": False, "error": (completed.stderr or raw[-1])[:300]}
        if not payload:
            payload = {"ok": False, "error": (completed.stderr or "无输出")[:300]}
        payload["index"] = index
        results.append(payload)
        if payload.get("ok"):
            break
    return results


def probe_default_password(path: str | Path,
                           registry: Optional[str | Path] = None) -> Optional[dict]:
    """在导入链路里尝试"已声明且可用"的默认口令。

    :returns: 命中时 ``{"vendor": 厂商名, "password": 口令}``——``password`` **仅供本次连接使用**，
        调用方不得写入日志/报告；无可用口令或未命中时 ``None``。
    """
    candidates = declared_passwords(registry)
    if not candidates:
        return None
    results = try_open_access(path, candidates)
    for result in results:
        if result.get("ok"):
            index = int(result.get("index", 0)) - 1
            vendor = ""
            for entry in _interfaces(registry):
                if str(entry.get("db_pass_declared") or "").strip() == candidates[index]:
                    vendor = str(entry.get("name") or "")
                    break
            return {"vendor": vendor, "password": candidates[index]}
    return None
