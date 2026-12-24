# -*- coding: utf-8 -*-
"""候选错报台账（M4）：勾稽失败项 → 可评级的线索清单。

为什么叫「候选」而不是「错报台账」
----------------------------------
实测（华泰 `.eadt`）推翻了两个想当然的前提：

1. ``build_recon_checklist`` 是「规则失败 → 核查任务」，**不是错报台账**：
   没有 ``是否更正``、没有凭证/调整号载体、没有性质与归因；且 ``差额`` 存在
   **镜像重复**（同一重分类在两侧各出一行）与**多口径重复**（16,609.23 出现多次），
   **不能直接求和当作未更正错报总额**。
2. 6100 底稿（ID 1070 / IndexNo 6100）在账套中是**空壳**：命名区域 0、单元格 0，
   无法"回填模板"。

因此本模块只做三件事，且都保持可审计：

- **忠实转写**：把失败项的规则号 / 名称 / 严重度 / 期望 / 实际 / 差额 / 归属底稿搬过来；
- **叠加评级**：M3 已确认重要性时，按 :class:`workbench.assurance.MaterialityLadder` 分级；
  未确认时**明确标"未评级"**，绝不臆断重大与否；
- **标记重复**：按 ``abs(差额)`` 两位小数分组，>1 行标同一重复组——**只标记，不合并、不删除**。

硬边界（与全项目一致）
----------------------
- **不写盘**：纯派生结果，不产生任何文件；账套只读。
- **不下结论**：``更正状态`` 恒为「未知（源无该维度）」；``notes`` 明示"本表不是审计结论"。
- **不合计**：``summary.absolute_sum`` 仅作参考，并附 ``absolute_sum_note`` 说明其含重复。
- **不改 6110/6130**：它们的占位区域保持原样。

"""

from __future__ import annotations

import logging
import math
from typing import Any, Optional

from workbench.assurance import MaterialityLadder
from workbench.engine.workpaper_report import build_recon_checklist

logger = logging.getLogger(__name__)

__all__ = [
    "CANDIDATE_COLUMNS",
    "UNGRADED",
    "build_candidates",
]

#: 候选行字段（顺序即前端列顺序）
CANDIDATE_COLUMNS: tuple[str, ...] = (
    "序号", "来源规则", "名称", "严重度", "期望", "实际", "差额", "绝对差额",
    "归属底稿", "等级", "是否达到TE", "是否达到PM", "重复组", "更正状态",
)

#: 重要性未确认时的等级占位（不得写成"不重大"）
UNGRADED = "未评级（重要性未确认）"

#: 更正状态（源数据无该维度，不猜）
CORRECTION_UNKNOWN = "未知（源无该维度）"

#: 诚实声明（三条，缺一不可）
NOTES: tuple[str, ...] = (
    "本表是勾稽失败项的**候选错报线索**，不是审计结论；是否构成错报须审计师判断。",
    "「差额」含**镜像重复**（同一重分类两侧各一行）与**多口径重复**，"
    "**不得直接合计为未更正错报总额**。",
    "源底稿库无「是否更正」维度，该列固定为「未知」——请以 6110/6130 的实际情况为准。",
)


def _num(value: Any) -> Optional[float]:
    """尽量转 float；``None``/空串/非数字/**NaN** → ``None``（**不填 0**）。

    注意：``NaN`` 必须在这里拦住——它参与比较恒为 False，会绕过后续
    ``abs(diff) < 1e-9`` 的过滤，把合计污染成 NaN。
    """
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        return number if math.isfinite(number) else None
    text = str(value).strip().replace(",", "").replace("，", "")
    if text in ("", "-", "—", "nan", "None", "NoneType"):
        return None
    try:
        number = float(text)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _ladder_of(ledger: Any, ladder: Optional[MaterialityLadder]) -> Optional[MaterialityLadder]:
    """取重要性阶梯：显式传入优先；否则读 M3 已确认配置（未确认 → ``None``）。"""
    if ladder is not None:
        return ladder
    try:
        from workbench.materiality import store_for

        cfg = store_for(ledger).load()
        if cfg is None:
            return None
        return MaterialityLadder(pm=cfg.pm, te=cfg.te, trivial_threshold=cfg.trivial_threshold)
    except Exception as exc:  # noqa: BLE001 - 读取失败按"未确认"处理，不阻断台账
        logger.warning("读取重要性配置失败，按未评级处理：%s", exc)
        return None


def _grade(amount: float, ladder: Optional[MaterialityLadder]) -> tuple[str, Optional[bool], Optional[bool]]:
    """返回 ``(等级, 是否达到TE, 是否达到PM)``；未确认时后两者为 ``None``。"""
    if ladder is None:
        return UNGRADED, None, None
    magnitude = abs(float(amount))
    return (
        ladder.classify_difference(magnitude),
        bool(magnitude >= ladder.te),
        bool(magnitude >= ladder.pm),
    )


def _duplicate_groups(amounts: list[float]) -> dict[int, str]:
    """按 ``abs(差额)`` 两位小数分组，>1 行者分配 ``DUP-n``（按首次出现顺序编号）。"""
    buckets: dict[float, list[int]] = {}
    for index, amount in enumerate(amounts):
        buckets.setdefault(round(abs(float(amount)), 2), []).append(index)
    labels: dict[int, str] = {}
    seq = 0
    for key in sorted(buckets, key=lambda k: buckets[k][0]):
        members = buckets[key]
        if len(members) < 2:
            continue
        seq += 1
        for index in members:
            labels[index] = f"DUP-{seq}"
    return labels


def build_candidates(ledger: Any, ladder: Optional[MaterialityLadder] = None) -> dict[str, Any]:
    """把勾稽失败项转成**候选错报行**（只读、纯派生）。

    仅收录 ``差额`` 为**非零数字**的失败项；``差额`` 为空/零的项单独计数，不混入候选。

    返回::

        {
          "kind": "misstatement_candidates",
          "candidates": [ {14 个字段} ],
          "summary": {
              "候选条数": int, "可评级条数": int, "达到TE": int, "达到PM": int,
              "重复组数": int, "无差额条数": int, "graded": bool,
              "绝对差额合计": float, "absolute_sum_note": str
          },
          "materiality": {"confirmed": bool, "pm": float|None, "te": float|None,
                          "trivial_threshold": float|None},
          "notes": [str, str, str]
        }
    """
    ladder = _ladder_of(ledger, ladder)

    try:
        frame = build_recon_checklist(ledger)
    except Exception as exc:  # noqa: BLE001 - 勾稽不可用时如实降级
        logger.warning("勾稽核查清单不可用：%s", exc)
        return {
            "kind": "misstatement_candidates",
            "candidates": [],
            "summary": {
                "候选条数": 0, "可评级条数": 0, "达到TE": 0, "达到PM": 0,
                "重复组数": 0, "无差额条数": 0, "graded": ladder is not None,
                "绝对差额合计": 0.0,
                "absolute_sum_note": "无可用勾稽结果，未产生候选。",
            },
            "materiality": _materiality_view(ladder),
            "notes": list(NOTES) + [f"勾稽核查清单不可用：{type(exc).__name__}: {exc}"],
        }

    if frame is None or len(frame) == 0:
        return {
            "kind": "misstatement_candidates",
            "candidates": [],
            "summary": {
                "候选条数": 0, "可评级条数": 0, "达到TE": 0, "达到PM": 0,
                "重复组数": 0, "无差额条数": 0, "graded": ladder is not None,
                "绝对差额合计": 0.0,
                "absolute_sum_note": "勾稽未产生失败项，未产生候选。",
            },
            "materiality": _materiality_view(ladder),
            "notes": list(NOTES),
        }

    records = frame.to_dict("records")
    picked: list[dict[str, Any]] = []
    amounts: list[float] = []
    without_diff = 0

    for rec in records:
        diff = _num(rec.get("差额"))
        if diff is None or abs(diff) < 1e-9:
            without_diff += 1
            continue
        amounts.append(diff)
        grade, at_te, at_pm = _grade(diff, ladder)
        picked.append(
            {
                "来源规则": str(rec.get("rule_id", "") or ""),
                "名称": str(rec.get("名称", "") or ""),
                "严重度": str(rec.get("严重度", "") or ""),
                "期望": _num(rec.get("期望")),
                "实际": _num(rec.get("实际")),
                "差额": diff,
                "绝对差额": round(abs(diff), 2),
                "归属底稿": str(rec.get("归属底稿", "") or ""),
                "等级": grade,
                "是否达到TE": at_te,
                "是否达到PM": at_pm,
                "重复组": "",
                "更正状态": CORRECTION_UNKNOWN,
            }
        )

    labels = _duplicate_groups(amounts)
    for index, label in labels.items():
        picked[index]["重复组"] = label
    for index, row in enumerate(picked, start=1):
        row["序号"] = index

    graded_rows = [r for r in picked if r["是否达到TE"] is not None]
    absolute_sum = round(sum(r["绝对差额"] for r in picked), 2)

    summary = {
        "候选条数": len(picked),
        "可评级条数": len(graded_rows),
        "达到TE": int(sum(1 for r in picked if r["是否达到TE"] is True)),
        "达到PM": int(sum(1 for r in picked if r["是否达到PM"] is True)),
        "重复组数": len(set(labels.values())),
        "无差额条数": without_diff,
        "graded": ladder is not None,
        "绝对差额合计": absolute_sum,
        "absolute_sum_note": (
            "仅作参考：该合计包含镜像重复与多口径重复，"
            "**不得作为未更正错报总额**。"
        ),
    }

    return {
        "kind": "misstatement_candidates",
        "candidates": picked,
        "summary": summary,
        "materiality": _materiality_view(ladder),
        "notes": list(NOTES),
    }


def _materiality_view(ladder: Optional[MaterialityLadder]) -> dict[str, Any]:
    if ladder is None:
        return {"confirmed": False, "pm": None, "te": None, "trivial_threshold": None}
    return {
        "confirmed": True,
        "pm": ladder.pm,
        "te": ladder.te,
        "trivial_threshold": ladder.trivial_threshold,
    }
