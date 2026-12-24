# -*- coding: utf-8 -*-
"""流水线执行记录存储：每次 run 落盘为 ``<root>/<run_id>.json``。

- ``root`` 缺省取 ``WORKBENCH_PIPELINE_RUN_DIR``，否则 ``<cwd>/输出/pipeline/runs``；
- 写入采用临时文件 + ``os.replace`` 原子替换，避免中断留下半截 JSON；
- 单步输出超过 :data:`MAX_OUTPUT_CHARS` 字符时**显式截断并标注**（截断在副本上做，
  不改动 run 对象）；
- 为支持重放，记录额外落盘 ``spec_snapshot``（历史流水线定义快照）、``args``、
  ``injection``、``runner_kind``。**不写入任何密钥/Authorization/完整证据原文**；
  ``args``/``injection`` 必须是可 JSON 序列化的对象，序列化失败即报错，绝不静默丢弃。
- 旧版记录没有 ``spec_snapshot``：:meth:`PipelineRunStore.replay_context` 会显式拒绝，
  绝不拿当前模板冒充历史版本。
"""

from __future__ import annotations

import copy
import json
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import ValidationError

from workbench.pipeline.model import PipelineRun, PipelineSpec
from workbench.pipeline.store import PipelineError

#: 执行记录目录的环境变量（缺省 ``<cwd>/输出/pipeline/runs``）
RUN_DIR_ENV = "WORKBENCH_PIPELINE_RUN_DIR"
#: 单步输出落盘上限（超出即截断并标注）
MAX_OUTPUT_CHARS = 4000

#: run_id 需可安全用作文件名（禁止路径分隔符与 ``..``）
_SAFE_RUN_ID = re.compile(r"^[A-Za-z0-9_\-][A-Za-z0-9_.\-]*$")

# Windows 对同一路径并发 os.replace 可能返回 WinError 5；同进程按目标路径串行，
# 不同 run 不互相阻塞。跨进程/杀软/读者占用仍由下方有界重试处理。
_PATH_WRITE_LOCKS: dict[str, threading.RLock] = {}
_PATH_WRITE_LOCKS_GUARD = threading.Lock()


def _path_write_lock(path: Path) -> threading.RLock:
    key = str(path.resolve())
    with _PATH_WRITE_LOCKS_GUARD:
        return _PATH_WRITE_LOCKS.setdefault(key, threading.RLock())

#: 重放所需字段：引擎放在 ``meta`` 里，落盘时提升为记录顶层（meta 只留 replay_of 等标记）
_REPLAY_KEYS = ("spec_snapshot", "args", "injection", "runner_kind")
#: 允许的 runner 类型（与 ``PipelineEngine.run_spec`` 一致）
_RUNNER_KINDS = ("llm", "mock", "custom")
#: 疑似密钥字段：执行记录只存业务参数，绝不落盘凭据
_SECRET_KEY = re.compile(
    r"^(api[_-]?key|apikey|authorization|access[_-]?token|refresh[_-]?token|"
    r"password|passwd|secret|private[_-]?key)$",
    re.IGNORECASE,
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _reject_secrets(value: Any, label: str) -> None:
    """递归拒绝疑似密钥字段（不写入任何密钥/Authorization）。"""
    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(key, str) and _SECRET_KEY.match(key.strip()):
                raise PipelineError(
                    f"{label} 含疑似密钥字段 {key!r}，拒绝落盘（执行记录不保存任何密钥）"
                )
            _reject_secrets(item, label)
    elif isinstance(value, list):
        for item in value:
            _reject_secrets(item, label)


def _json_object(value: Any, label: str) -> dict:
    """校验并返回可 JSON 序列化的对象（失败抛 :class:`PipelineError`，不静默丢弃）。"""
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise PipelineError(f"{label} 必须是 JSON 对象，收到 {type(value).__name__}")
    try:
        json.dumps(value, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise PipelineError(
            f"{label} 无法序列化为 JSON（{type(exc).__name__}: {exc}），拒绝落盘"
        ) from exc
    _reject_secrets(value, label)
    return value


class PipelineRunStore:
    """流水线执行记录仓库（JSON 文件，按 run_id 寻址）。"""

    def __init__(self, root: str | Path | None = None) -> None:
        if root is not None:
            self.root = Path(root)
        else:
            env = os.environ.get(RUN_DIR_ENV, "").strip()
            self.root = (
                Path(env) if env else Path.cwd() / "输出" / "pipeline" / "runs"
            )

    # ------------------------------------------------------------------ 路径
    def path_for(self, run_id: str) -> Path:
        """执行记录文件路径（run_id 非法即报错，避免越权写入）。"""
        safe = (run_id or "").strip()
        if not _SAFE_RUN_ID.match(safe) or ".." in safe:
            raise PipelineError(f"run_id 非法（需为安全文件名）：{run_id!r}")
        return self.root / f"{safe}.json"

    # ------------------------------------------------------------------ 写入
    def _payload(self, run: Any) -> dict:
        """构造落盘载荷（深拷贝 + 输出截断，不改动调用方对象）。"""
        if isinstance(run, PipelineRun):
            data: dict = copy.deepcopy(run.to_dict())
        elif isinstance(run, dict):
            data = copy.deepcopy(run)
        else:
            raise PipelineError(f"save 需要 PipelineRun 或 dict，收到 {type(run).__name__}")
        if not data.get("run_id"):
            raise PipelineError("run_id 不能为空，拒绝落盘")
        data.setdefault("is_mock", False)
        # 引擎把重放载荷放在 meta 里；落盘时提升为顶层字段，meta 只保留 replay_of 等标记
        meta = data.get("meta")
        if meta is None:
            meta = {}
            data["meta"] = meta
        elif not isinstance(meta, dict):
            raise PipelineError("执行记录 meta 必须是 JSON 对象")
        for key in _REPLAY_KEYS:
            if key in meta:
                data.setdefault(key, meta.pop(key))

        snapshot = data.get("spec_snapshot")
        if snapshot is not None:
            if not isinstance(snapshot, dict) or not snapshot:
                raise PipelineError("spec_snapshot 必须是非空的流水线定义对象")
            try:
                json.dumps(snapshot, ensure_ascii=False, allow_nan=False)
            except (TypeError, ValueError) as exc:
                raise PipelineError(
                    f"spec_snapshot 无法序列化为 JSON（{type(exc).__name__}: {exc}），拒绝落盘"
                ) from exc
        for key in ("args", "injection"):
            if key in data:
                data[key] = _json_object(data[key], key)
        kind = data.get("runner_kind")
        if kind is not None:
            if not isinstance(kind, str) or kind not in _RUNNER_KINDS:
                raise PipelineError(
                    f"runner_kind 非法：{kind!r}（应为 {'/'.join(_RUNNER_KINDS)}）"
                )

        data["saved_at"] = _now()
        steps = data.get("steps")
        if isinstance(steps, list):
            for record in steps:
                if not isinstance(record, dict):
                    continue
                output = record.get("output")
                if isinstance(output, str) and len(output) > MAX_OUTPUT_CHARS:
                    record["output"] = (
                        output[:MAX_OUTPUT_CHARS]
                        + f"……（已截断，原文 {len(output)} 字）"
                    )
        return data

    def save(self, run: Any) -> Path:
        """原子写入执行记录，返回文件路径。

        并发安全：
        - 临时文件名带 ``进程/线程/随机串``，避免多线程写同一条记录时争用同一个 ``.tmp``；
        - ``os.replace`` 在 Windows 上可能因目标文件正被读取而短暂 ``WinError 32``，
          做**有界重试**（3 次，20/40/80ms）后再失败，绝不吞错。
        """
        data = self._payload(run)
        path = self.path_for(str(data["run_id"]))
        self.root.mkdir(parents=True, exist_ok=True)
        try:
            text = json.dumps(data, ensure_ascii=False, indent=1, allow_nan=False) + "\n"
        except (TypeError, ValueError) as exc:
            raise PipelineError(
                f"执行记录无法序列化为 JSON（{type(exc).__name__}: {exc}），拒绝落盘"
            ) from exc
        tmp = path.with_name(
            f".{path.name}.{os.getpid()}.{threading.get_ident()}.{uuid4().hex[:8]}.tmp"
        )
        try:
            tmp.write_text(text, encoding="utf-8")
            last_error: OSError | None = None
            with _path_write_lock(path):
                for attempt in range(3):
                    try:
                        os.replace(tmp, path)
                        last_error = None
                        break
                    except OSError as exc:  # 目标被占用：退避后重试
                        last_error = exc
                        time.sleep(0.02 * (2 ** attempt))
            if last_error is not None:
                raise last_error
        except OSError as exc:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise PipelineError(
                f"执行记录写入失败：{path}（{type(exc).__name__}: {exc}）"
            ) from exc
        return path

    # ------------------------------------------------------------------ 读取
    def get(self, run_id: str) -> dict:
        """读取单次执行记录（不存在或损坏抛 :class:`PipelineError`）。"""
        path = self.path_for(run_id)
        if not path.is_file():
            raise PipelineError(f"未找到执行记录：{run_id}")
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            raise PipelineError(
                f"执行记录无法解析：{path}（{type(exc).__name__}: {exc}）"
            ) from exc
        if not isinstance(data, dict):
            raise PipelineError(f"执行记录结构非法（需为 JSON 对象）：{path}")
        return data

    def replay_context(self, run_id: str) -> dict:
        """取重放上下文：``{pipeline_id, spec, args, injection, runner_kind}``。

        只用**落盘时的历史快照**，绝不回退到当前模板；旧记录无快照即
        :class:`PipelineError`（明确拒绝，而不是拿现版本冒充历史）。
        """
        data = self.get(run_id)
        snapshot = data.get("spec_snapshot")
        if not isinstance(snapshot, dict) or not snapshot:
            raise PipelineError("执行记录缺少可重放快照")
        try:
            spec = PipelineSpec.model_validate(snapshot)
        except ValidationError as exc:
            raise PipelineError(
                f"执行记录中的流水线快照非法（{run_id}）：{exc}"
            ) from exc
        args = data.get("args")
        injection = data.get("injection")
        if args is None:
            args = {}
        if injection is None:
            injection = {}
        if not isinstance(args, dict) or not isinstance(injection, dict):
            raise PipelineError(f"执行记录的 args/injection 结构非法：{run_id}")
        return {
            "pipeline_id": str(data.get("pipeline_id") or spec.id),
            "spec": spec,
            "args": dict(args),
            "injection": dict(injection),
            "runner_kind": str(data.get("runner_kind") or "custom"),
        }

    def list(self, limit: int = 50) -> list[dict]:
        """按 ``started_at`` 倒序返回执行记录摘要。

        新版记录（含 ``spec_snapshot``）带 ``replayable`` 标记；旧版记录没有快照，
        摘要不输出该键，调用方按 ``False`` 处理（不把「未知」伪装成可重放）。
        """
        if not self.root.is_dir():
            return []
        rows: list[dict] = []
        for path in sorted(self.root.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError) as exc:
                raise PipelineError(
                    f"执行记录无法解析：{path}（{type(exc).__name__}: {exc}）"
                ) from exc
            if not isinstance(data, dict):
                raise PipelineError(f"执行记录结构非法（需为 JSON 对象）：{path}")
            row = {
                "run_id": data.get("run_id") or path.stem,
                "pipeline_id": data.get("pipeline_id", ""),
                "status": data.get("status", ""),
                "done_count": data.get("done_count", 0),
                "total": data.get("total", 0),
                "is_mock": bool(data.get("is_mock", False)),
                "started_at": data.get("started_at", ""),
            }
            if "spec_snapshot" in data:
                row["replayable"] = bool(data.get("spec_snapshot"))
            rows.append(row)
        rows.sort(key=lambda row: str(row.get("started_at") or ""), reverse=True)
        if limit is None:
            return rows
        return rows[: max(0, int(limit))]
