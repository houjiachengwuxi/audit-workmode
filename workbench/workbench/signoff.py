"""PRD-08（2026-11-19）：四层复核签章状态机。

四层：编制（preparer）→ 项目复核（reviewer）→ 质控（qc）→ 合伙人（partner）。
每层必须由**不同人**签署（同名禁止跨层）；层序不可跳级；已签署层不可由本层重签。
持久化 JSON 同侧（按账套指纹），全量可追溯（每层留 signer/timestamp/note）。
金额与结论不在此模块——它是纯状态机，与 special/pipeline 的 data_refs 互补。
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

LAYERS = ("preparer", "reviewer", "qc", "partner")
LAYER_LABELS = {"preparer": "编制", "reviewer": "项目复核", "qc": "质控复核", "partner": "合伙人签发"}


class SignoffError(ValueError):
    """签章流转违规（跳层/同人跨层/重复签署/未按顺序）。"""


def _store_path(source: str, root: Path) -> Path:
    from workbench.engine.workpaper_editor import account_fingerprint

    return root / f"{account_fingerprint(source)}.signoff.json"


def _load(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"source": "", "layers": {}, "status": "draft"}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SignoffError(f"签章状态文件损坏（{path}）：{exc}") from exc


def _save(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def sign(source: str, layer: str, signer: str, root: Path,
         *, note: str = "", workpaper_id: int | None = None) -> dict[str, Any]:
    """在指定层签署（按 LAYERS 顺序）；违规流转抛 ``SignoffError``。

    规则：
    - layer 必须是 LAYERS 之一且必须按顺序签署（preparer 最先）；
    - 同一人不得跨层签署（preparer ≠ reviewer ≠ qc ≠ partner）；
    - 已签署层不可重签（可换人重新走状态机：须先 reset，reset 会留痕）；
    - signer 为空 → 拒绝（签章必须实名）。
    """
    if layer not in LAYERS:
        raise SignoffError(f"签章层非法：{layer!r}（允许 {'/'.join(LAYERS)}）")
    signer = str(signer or "").strip()
    if not signer:
        raise SignoffError("签章必须实名：signer 不能为空")
    path = _store_path(source, Path(root))
    state = _load(path)
    state["source"] = state.get("source") or source
    layers: dict[str, Any] = state.get("layers") or {}
    index = LAYERS.index(layer)
    previous = LAYERS[:index]
    from workbench.assurance import same_signer
    for earlier in previous:
        if earlier not in layers:
            raise SignoffError(
                f"签章必须按顺序：{LAYER_LABELS[layer]}之前须完成 "
                f"{LAYER_LABELS[earlier]}（{earlier}）")
        if same_signer(layers[earlier].get("signer"), signer):
            raise SignoffError(
                f"同一人不得跨层签章：{signer} 已签署 {LAYER_LABELS[earlier]}，"
                f"不能再签 {LAYER_LABELS[layer]}")
    if layer in layers:
        raise SignoffError(
            f"{LAYER_LABELS[layer]}已由 {layers[layer].get('signer')} 于 "
            f"{layers[layer].get('at')} 签署，不可重复签署（如需重签请先 reset 并留痕）")
    if layer in {"reviewer", "qc", "partner"}:
        from workbench.assurance import ensure_human_evidence_cleared, same_signer
        ensure_human_evidence_cleared(
            idx=str(workpaper_id or ""), action=LAYER_LABELS[layer])
    layers[layer] = {"signer": signer, "at": time.strftime("%Y-%m-%d %H:%M:%S"),
                     "note": note,
                     "workpaper_id": workpaper_id}
    state["layers"] = layers
    state["status"] = layer  # 当前推进到的层
    if layer == LAYERS[-1]:
        state["status"] = "signed_off"
    _save(path, state)
    return {**state, "last_signer": signer, "last_layer": layer}


def _require_human_override(action: str) -> None:
    if os.environ.get("REA_WB_HUMAN_SIGNOFF_OVERRIDE") != "1":
        raise SignoffError(
            f"{action}属于人工退回/例外授权，默认关闭；须由专人在正式流程显式授权，"
            "AI 或普通请求不得自行启用")


def reset(source: str, root: Path, *, by: str, note: str = "") -> dict[str, Any]:
    """重置全部签章（留痕：by/note/at 写入 history）。默认要求人工授权。"""
    _require_human_override("重置全部签署")
    by = str(by or "").strip()
    if not by:
        raise SignoffError("重置必须实名：by 不能为空")
    path = _store_path(source, Path(root))
    state = _load(path)
    history = state.get("history") or []
    history.append({"at": time.strftime("%Y-%m-%d %H:%M:%S"), "by": by,
                    "note": note, "action": "reset",
                    "previous_status": state.get("status")})
    state["layers"] = {}
    state["status"] = "draft"
    state["history"] = history
    _save(path, state)
    return state


def status(source: str, root: Path) -> dict[str, Any]:
    """当前签章状态（只读）：每层 signer/at/有无缺层。"""
    path = _store_path(source, Path(root))
    state = _load(path)
    layers = state.get("layers") or {}
    missing = [layer for layer in LAYERS if layer not in layers]
    return {**state, "missing_layers": missing,
            "is_signed_off": state.get("status") == "signed_off"}


# --------------------------------------------------------------------------- #
# PRD-11（2026-11-20 决策）：合伙人例外放行——门禁不过可特批出报告，但留痕必须完整
# --------------------------------------------------------------------------- #
def exception_release(source: str, root: Path, *, by: str, reason: str,
                      failed_gates: list[str], note: str = "") -> dict[str, Any]:
    """合伙人例外放行：门禁未过时由合伙人签署放行记录（与失败门禁绑定）。

    规则（PRD-11 决策 + 审计质量底线）：
    - 放行人必须实名，且 reason 必须写明放行理由；
    - failed_gates 必须逐门列出（不得写"全部"含糊带过）；
    - 放行人不得与前置层（编制/复核/质控）同人；
    - 放行记录写入 partner 层签章（exception=true）并落 history，
      状态置 ``partner_exception``——与正常 signed_off 明确区分，报告页脚必须引用。
    """
    _require_human_override("合伙人例外放行")
    by = str(by or "").strip()
    reason = str(reason or "").strip()
    gates = [str(g).strip() for g in (failed_gates or []) if str(g).strip()]
    if not by:
        raise SignoffError("例外放行必须实名：by 不能为空")
    if not reason:
        raise SignoffError("例外放行必须写明理由：reason 不能为空")
    if not gates:
        raise SignoffError(
            "例外放行必须逐门列出被放行的门禁（failed_gates 不能为空）")
    path = _store_path(source, Path(root))
    state = _load(path)
    layers: dict[str, Any] = state.get("layers") or {}
    if "partner" in layers:
        raise SignoffError(
            f"partner 层已由 {layers['partner'].get('signer')} 签署，"
            "不可重复例外放行（如需重签请先 reset 并留痕）")
    from workbench.assurance import same_signer
    for earlier in ("preparer", "reviewer", "qc"):
        if earlier not in layers:
            raise SignoffError(f"例外放行前缺少完整前置签署层：{LAYER_LABELS[earlier]}")
        if same_signer(layers[earlier].get("signer"), by):
            raise SignoffError(
                f"同一人不得跨层签章：{by} 已签署 {LAYER_LABELS[earlier]}，"
                "不能再以合伙人身份例外放行")
    layers["partner"] = {
        "signer": by, "at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "note": note or reason, "exception": True,
        "failed_gates": gates,
    }
    state["layers"] = layers
    state["status"] = "partner_exception"
    state["exception"] = {
        "by": by, "reason": reason, "failed_gates": gates,
        "at": time.strftime("%Y-%m-%d %H:%M:%S"), "note": note,
    }
    history = state.get("history") or []
    history.append({"at": state["exception"]["at"], "by": by,
                    "action": "exception_release", "failed_gates": gates,
                    "reason": reason})
    state["history"] = history
    _save(path, state)
    return state


def active_exception(source: str, root: Path) -> dict[str, Any] | None:
    """读取当前生效的例外放行记录（无则 None）。报告页脚必须引用。"""
    path = _store_path(source, Path(root))
    state = _load(path)
    exc = state.get("exception")
    if exc and state.get("status") == "partner_exception":
        return exc
    return None
