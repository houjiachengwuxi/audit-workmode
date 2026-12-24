# -*- coding: utf-8 -*-
"""交付物 Manifest 与一致性门禁。

交付件（底稿工作簿 / 审计报告 / 索引表等）在落盘前必须过同一套硬校验：

1. **主体一致**：所有文档的 ``entity`` 必须等于本次业务的被审计单位；
2. **文件存在**：文档路径必须真实存在；
3. **指标一致**：同一指标名在不同文档中的数值（含符号）必须完全一致。

任一失败抛 :class:`DeliverableError`，调用方不得把文件写进正式目录。

Manifest hash 算法（稳定、可复现）
----------------------------------
``files`` 逐项记录相对路径 / sha256 / 字节数；顶层 ``hash`` 为：把各文件的
``(相对路径, sha256)`` 按相对路径升序排序，以 ``"相对路径\\tsha256\\n"`` 拼接后
再取 sha256。相对路径的基准为全部文件共同父目录（同一交付目录时即文件名），
因此同内容重复生成得到相同 ``hash``，与机器路径、生成时间无关。
"""

from __future__ import annotations

import hashlib
import os
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional


class DeliverableError(ValueError):
    """交付物一致性校验失败（主体 / 文件 / 指标 / 落盘）。"""


def validate_deliverables(
    *, expected_entity: Optional[str], documents: list[dict]
) -> dict[str, Any]:
    """校验交付物主体、文件存在性与指标一致性。

    - ``documents``：``[{"path": str, "entity": str, "metrics": dict | None}]``；
    - 主体集合不等于 ``{expected_entity}`` → 「主体名称不一致」；
    - 文件不存在 → 「交付文件不存在」；
    - 同名指标值不一致（含符号相反）→ 「指标数值或符号不一致」；
    - 通过返回 ``{"entity": ..., "files": 文件数, "metrics": 合并后的指标}``。
    """
    entities = {doc.get("entity") for doc in documents}
    if entities != {expected_entity}:
        raise DeliverableError(f"主体名称不一致: {entities}")
    metrics: dict[str, Any] = {}
    for doc in documents:
        path = Path(doc["path"])
        if not path.exists():
            raise DeliverableError(f"交付文件不存在: {doc['path']}")
        for key, value in (doc.get("metrics") or {}).items():
            if key in metrics and metrics[key] != value:
                raise DeliverableError(f"指标数值或符号不一致: {key}")
            metrics[key] = value
    return {"entity": expected_entity, "files": len(documents), "metrics": metrics}


def file_sha256(path: str | Path) -> str:
    """文件内容的 sha256（十六进制）。"""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _relative_paths(paths: list[Path]) -> list[str]:
    """相对路径（基准 = 全部文件共同父目录；跨盘等无法相对化时退回文件名）。"""
    if not paths:
        return []
    resolved = [p.resolve() for p in paths]
    try:
        base = Path(os.path.commonpath([str(p.parent) for p in resolved]))
    except ValueError:  # 跨盘符
        return [p.name for p in resolved]
    return [p.relative_to(base).as_posix() for p in resolved]


def build_manifest(
    *,
    snapshot_id: str = "",
    rule_pack_version: str = "",
    entity: str,
    period_from: str = "",
    period_to: str = "",
    documents: list[dict],
    metrics: Optional[dict] = None,
) -> dict[str, Any]:
    """构建交付物 Manifest。

    先调用 :func:`validate_deliverables`（documents 的 entity 必须都等于 ``entity``），
    再记录每个文件的 sha256/字节数与顶层 ``hash``（算法见模块 docstring）。
    ``metrics`` 与 documents 中声明的指标合并（显式参数优先）。
    """
    validated = validate_deliverables(expected_entity=entity, documents=documents)
    paths = [Path(doc["path"]) for doc in documents]
    relatives = _relative_paths(paths)
    files = [
        {
            "path": relative,
            "sha256": file_sha256(path),
            "bytes": path.stat().st_size,
        }
        for path, relative in zip(paths, relatives)
    ]
    digest = hashlib.sha256()
    for item in sorted(files, key=lambda entry: entry["path"]):
        digest.update(f"{item['path']}\t{item['sha256']}\n".encode("utf-8"))
    return {
        "snapshot_id": snapshot_id,
        "rule_pack_version": rule_pack_version,
        "entity": entity,
        "period": {"from": period_from, "to": period_to},
        "files": files,
        "hash": digest.hexdigest(),
        "metrics": {**validated["metrics"], **dict(metrics or {})},
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def stage_and_commit(
    final_dir: str | Path,
    producer: Callable[[Path], dict],
    *,
    expected_entity: Optional[str] = None,
) -> dict:
    """在正式目录内的临时 staging 目录生成文件，校验通过后再原子移入正式目录。

    流程：``final_dir/.staging-<uuid>`` → ``producer(staging_dir)`` → 若返回值含
    ``documents`` 则按 ``expected_entity``（缺省取返回值 ``expected_entity``）执行
    :func:`validate_deliverables` → 逐个 ``os.replace`` 到 ``final_dir``。

    任何异常都会删除 staging 并把原异常原样抛出；**校验失败或生成失败都不会在正式
    目录留下半成品文件**。
    """
    final = Path(final_dir)
    final.mkdir(parents=True, exist_ok=True)
    staging = final / f".staging-{uuid.uuid4().hex}"
    staging.mkdir(parents=True, exist_ok=False)
    try:
        result = producer(staging)
        documents = result.get("documents") if isinstance(result, dict) else None
        if documents is not None:
            entity = expected_entity if expected_entity is not None else result.get("expected_entity")
            validate_deliverables(expected_entity=entity, documents=documents)
        for item in sorted(staging.iterdir(), key=lambda path: path.name):
            os.replace(item, final / item.name)
        staging.rmdir()
        return result
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
