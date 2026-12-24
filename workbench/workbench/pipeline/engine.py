# -*- coding: utf-8 -*-
"""流水线执行引擎：顺序执行 + 复核评分 + ``turn_to`` 回退。

``runner(step, context) -> dict`` 由调用方提供（同步函数即可），返回::

    {"status": "completed" | "failed", "output": str,
     "score": float | None, "artifacts": list[str]}

失败即整体失败（fail-closed）：runner 抛异常、返回非法结构、返回 ``failed``、
复核分值缺失或低于阈值且无路可退，都会立即停止后续步骤并把 run 标为 ``failed``；
只有全部步骤完成且 ``errors`` 为空时才是 ``completed``。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable
from uuid import uuid4

from workbench.pipeline.model import PipelineRun, PipelineSpec, StepSpec
from workbench.pipeline.store import PipelineError

Runner = Callable[[StepSpec, dict], dict]

_RESULT_STATUSES = ("completed", "failed")
_RUNNER_KINDS = ("llm", "mock", "custom")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _runner_kind(value: Any) -> str:
    """规范化 runner 类型（只认 llm/mock/custom，非法即报错）。"""
    kind = str(value or "custom").strip().lower()
    if kind not in _RUNNER_KINDS:
        raise PipelineError(
            f"runner_kind 非法：{value!r}（应为 {'/'.join(_RUNNER_KINDS)}）"
        )
    return kind


def _dedupe(items: list[str]) -> list[str]:
    """去重并保持首次出现顺序（同一缺失注入键不反复刷屏）。"""
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item in seen:
            continue
        seen.add(item)
        out.append(item)
    return out


def _check_result(raw: Any) -> tuple[str | None, dict | None]:
    """校验 runner 返回值（fail-closed）。返回 ``(错误说明, 规范化结果)``。"""
    if not isinstance(raw, dict):
        return f"runner 返回值必须是 dict，收到 {type(raw).__name__}", None
    status = raw.get("status")
    if status not in _RESULT_STATUSES:
        return f"runner 返回的 status 非法：{status!r}（应为 completed/failed）", None
    output = raw.get("output")
    if not isinstance(output, str):
        return f"runner 返回的 output 必须是字符串，收到 {type(output).__name__}", None
    score = raw.get("score")
    if score is not None:
        if isinstance(score, bool) or not isinstance(score, (int, float)):
            return f"runner 返回的 score 必须是数字或 None：{score!r}", None
        if not 0 <= float(score) <= 10:
            return f"runner 返回的 score 超出 0–10：{score!r}", None
        score = float(score)
    artifacts = raw.get("artifacts")
    if artifacts is None:
        artifacts = []
    if not isinstance(artifacts, list) or any(not isinstance(a, str) for a in artifacts):
        return "runner 返回的 artifacts 必须是字符串数组", None
    is_mock = raw.get("is_mock")
    if is_mock is None:
        is_mock = False
    elif not isinstance(is_mock, bool):
        return f"runner 返回的 is_mock 必须是布尔值：{is_mock!r}", None
    return None, {
        "status": status,
        "output": output,
        "score": score,
        "artifacts": list(artifacts),
        "is_mock": is_mock,
    }


class PipelineEngine:
    """按 :class:`PipelineSpec` 顺序驱动 runner，并记录每步结果与回退次数。

    ``run_store`` 为可选的执行记录仓库（需提供 ``save(run)``）：每轮结束自动落盘，
    保存失败抛 :class:`PipelineError`（不静默丢记录，也不改动已生成的 run 结果）。
    """

    def __init__(self, store: Any, runner: Runner, run_store: Any = None) -> None:
        if not callable(runner):
            raise PipelineError("runner 必须可调用：runner(step, context) -> dict")
        self.store = store
        self.runner = runner
        self.run_store = run_store

    # ------------------------------------------------------------------ 入口
    def run(
        self,
        pipeline_id: str,
        *,
        args: dict | None = None,
        injection: dict | None = None,
        runner_kind: str = "custom",
    ) -> PipelineRun:
        """执行流水线（按当前存储的定义）。``args`` 为业务参数，``injection`` 为注入键→取值。"""
        run_args = self._dict_arg(args, "args")
        run_injection = self._dict_arg(injection, "injection")
        spec: PipelineSpec = self.store.get(pipeline_id)
        return self.run_spec(
            spec, args=run_args, injection=run_injection, runner_kind=runner_kind
        )

    def run_spec(
        self,
        spec: PipelineSpec,
        *,
        args: dict | None = None,
        injection: dict | None = None,
        runner_kind: str = "custom",
    ) -> PipelineRun:
        """按给定 :class:`PipelineSpec` 执行并落盘（不读模板，供重放/端点复用）。"""
        if not isinstance(spec, PipelineSpec):
            raise PipelineError(f"run_spec 需要 PipelineSpec，收到 {type(spec).__name__}")
        run_args = self._dict_arg(args, "args")
        run_injection = self._dict_arg(injection, "injection")
        kind = _runner_kind(runner_kind)
        run = self._execute(spec, run_args, run_injection)
        run.meta.update({
            "spec_snapshot": spec.model_dump(),
            "args": dict(run_args),
            "injection": dict(run_injection),
            "runner_kind": kind,
        })
        self._save(run)
        return run

    def replay(self, run_id: str) -> PipelineRun:
        """按执行记录中的历史快照与参数重跑（不读取当前模板）。"""
        if self.run_store is None or not callable(
            getattr(self.run_store, "replay_context", None)
        ):
            raise PipelineError("run_store 必须提供 replay_context(run_id) 才能重放")
        rid = str(run_id or "").strip()
        if not rid:
            raise PipelineError("run_id 不能为空")
        context = self.run_store.replay_context(rid)
        spec = context["spec"]
        run_args = self._dict_arg(context.get("args"), "args")
        run_injection = self._dict_arg(context.get("injection"), "injection")
        kind = _runner_kind(context.get("runner_kind") or "custom")
        run = self._execute(spec, run_args, run_injection)
        run.meta.update({
            "replay_of": rid,
            "spec_snapshot": spec.model_dump(),
            "args": dict(run_args),
            "injection": dict(run_injection),
            "runner_kind": kind,
        })
        self._save(run)
        return run

    # ------------------------------------------------------------------ 工具
    @staticmethod
    def _dict_arg(value: Any, label: str) -> dict:
        if value is None:
            return {}
        if not isinstance(value, dict):
            raise PipelineError(f"{label} 必须是 dict，收到 {type(value).__name__}")
        return dict(value)

    def _save(self, run: PipelineRun) -> None:
        """运行结束自动落盘（沿用既有语义：失败必须显式抛出）。"""
        if self.run_store is None:
            return
        saver = getattr(self.run_store, "save", None)
        if not callable(saver):
            raise PipelineError("run_store 必须提供 save(run) 方法")
        try:
            saver(run)
        except PipelineError:
            raise
        except Exception as exc:  # noqa: BLE001 - 落盘失败必须显式抛出，不得吞掉
            raise PipelineError(
                f"执行记录保存失败：{type(exc).__name__}: {exc}"
            ) from exc

    # ------------------------------------------------------------------ 执行
    def _execute(self, spec: PipelineSpec, args: dict, injection: dict) -> PipelineRun:
        run_id = uuid4().hex
        started_at = _now()
        warnings: list[str] = []
        errors: list[str] = []

        global_values: dict[str, Any] = {}
        for key in spec.global_injection:
            if key in injection:
                global_values[key] = injection[key]
            else:
                warnings.append(
                    f"缺少全局注入 {key!r}：运行上下文未提供，按未注入处理（不伪造取值）"
                )

        index_of = {step.id: i for i, step in enumerate(spec.steps)}
        turns: dict[str, int] = {step.id: 0 for step in spec.steps}
        final_status: dict[str, str] = {}
        outputs: dict[str, str] = {}
        records: list[dict[str, Any]] = []
        run_failed = False

        index = 0
        while index < len(spec.steps):
            step = spec.steps[index]
            turns[step.id] = turns.get(step.id, 0) + 1
            outputs.pop(step.id, None)  # 重跑时丢弃该步旧输出，避免上游读到过期结果

            ctx_injection = dict(global_values)
            for key in step.injection:
                if key in injection:
                    ctx_injection[key] = injection[key]
                else:
                    warnings.append(
                        f"缺少步骤 {step.id} 注入 {key!r}：运行上下文未提供，按未注入处理"
                    )

            context = {
                "pipeline_id": spec.id,
                "run_id": run_id,
                "args": dict(args),
                "injection": ctx_injection,
                "steps": dict(outputs),
                "step": {
                    "id": step.id,
                    "name": step.name,
                    "agent_role": step.agent_role,
                },
                "turn": turns[step.id],
            }
            record: dict[str, Any] = {
                "step_id": step.id,
                "name": step.name,
                "agent_role": step.agent_role,
                "turn": turns[step.id],
                "status": "failed",
                "output": "",
                "score": None,
                "artifacts": [],
                "is_mock": False,
                "started_at": _now(),
                "finished_at": None,
                "error": None,
            }

            try:
                raw = self.runner(step, context)
            except Exception as exc:  # noqa: BLE001 - 单步异常即整体失败（fail-closed）
                message = f"runner 异常：{type(exc).__name__}: {exc}"
                record.update(finished_at=_now(), error=message)
                records.append(record)
                final_status[step.id] = "failed"
                errors.append(f"步骤 {step.id} 执行失败 —— {message}")
                run_failed = True
                break

            problem, result = _check_result(raw)
            if problem is not None:
                record.update(finished_at=_now(), error=problem)
                records.append(record)
                final_status[step.id] = "failed"
                errors.append(f"步骤 {step.id} 返回值非法 —— {problem}")
                run_failed = True
                break

            record.update(
                output=result["output"],
                score=result["score"],
                artifacts=result["artifacts"],
                is_mock=result["is_mock"],
                finished_at=_now(),
            )

            if result["status"] == "failed":
                record["error"] = result["output"] or "runner 返回 failed"
                records.append(record)
                final_status[step.id] = "failed"
                errors.append(f"步骤 {step.id} 返回 failed —— {result['output'] or '无说明'}")
                run_failed = True
                break

            rejection: str | None = None
            if step.score is not None:
                if result["score"] is None:
                    rejection = f"复核阈值 {step.score} 已配置，但 runner 未返回评分（fail-closed）"
                elif result["score"] < step.score:
                    rejection = (
                        f"复核不通过：评分 {result['score']} 低于阈值 {step.score}"
                    )

            if rejection is not None:
                record["status"] = "failed"
                record["error"] = rejection
                records.append(record)
                final_status[step.id] = "failed"

                if step.turn_to is None:
                    errors.append(f"步骤 {step.id} {rejection}，且未配置 turn_to，整体失败")
                    run_failed = True
                    break

                target = spec.steps[index_of[step.turn_to]]
                if turns.get(target.id, 0) + 1 > target.max_turns:
                    errors.append(
                        f"步骤 {step.id} {rejection}；回退目标 {target.id} 已执行 "
                        f"{turns.get(target.id, 0)} 次，超过 max_turns={target.max_turns}，整体失败"
                    )
                    run_failed = True
                    break

                warnings.append(
                    f"步骤 {step.id} {rejection}，回退到 {target.id} 重试"
                    f"（第 {turns.get(target.id, 0) + 1}/{target.max_turns} 次执行）"
                )
                index = index_of[target.id]
                continue

            record["status"] = "completed"
            records.append(record)
            final_status[step.id] = "completed"
            outputs[step.id] = result["output"]
            index += 1

        total = len(spec.steps)
        done_count = sum(1 for step in spec.steps if final_status.get(step.id) == "completed")
        status = "completed" if (not run_failed and done_count == total and not errors) else "failed"
        return PipelineRun(
            pipeline_id=spec.id,
            run_id=run_id,
            status=status,
            done_count=done_count,
            total=total,
            steps=records,
            errors=errors,
            warnings=_dedupe(warnings),
            is_mock=any(record.get("is_mock") for record in records),
            started_at=started_at,
            finished_at=_now(),
            turns=dict(turns),
        )
