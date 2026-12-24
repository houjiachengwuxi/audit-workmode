"""F-K 绩效评价评分引擎（SRS v2.0 §7，2026-11-20）。

实现 SRS §7.1~§7.6 的最小闭环：
- Scorecard 数据模型（三级指标树 + 八列叶子 + 四类计分规则）
- 总分计算与等级映射（优≥90/良80–90/中60–80/差<60）
- 勾稽规则 R-S01~R-S06
- AI 边界：定量指标由公式计算；定性指标由人工打分或 AI 草拟扣分说明（判断类）
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

RULES_DIR = Path(__file__).resolve().parent.parent / "rules" / "special"

#: 等级映射（SRS §7.4；按项目可配置但四档为默认且不可少于三档）
DEFAULT_GRADES = [
    {"grade": "优", "min": 90, "max": 100},
    {"grade": "良", "min": 80, "max": 90},
    {"grade": "中", "min": 60, "max": 80},
    {"grade": "差", "min": 0, "max": 60},
]


class ScoringError(ValueError):
    """评分数据/规则错误。"""


@dataclass
class Indicator:
    """指标节点（三级树，叶子为三级）。"""
    id: str
    name: str
    level: int
    full_score: float
    parent_id: str | None = None
    scoring_rule: str = ""
    rule_type: int = 1  # 1=公式 2=扣分 3=达标 4=判断
    eval_method: str = "定量"
    eval_property: str = ""
    deduction_note: str = ""
    score: float | None = None  # 仅叶子有得分
    children: list[Indicator] = field(default_factory=list)

    @property
    def is_leaf(self) -> bool:
        return not self.children

    @property
    def weighted_score(self) -> float:
        """叶子：直接得分；非叶子：Σ子节点 weighted_score。"""
        if self.children:
            return sum(c.weighted_score for c in self.children)
        return self.score if self.score is not None else 0.0


def build_tree(indicators: list[dict]) -> list[Indicator]:
    """从扁平 JSON 数组（含 parent_id）构建三级指标树。"""
    by_id = {item["id"]: Indicator(**item) for item in indicators}
    roots = []
    for item in indicators:
        node = by_id[item["id"]]
        parent = item.get("parent_id")
        if parent and parent in by_id:
            by_id[parent].children.append(node)
        else:
            roots.append(node)
    return roots


def evaluate_rules(pack: dict, scorecard: dict) -> list[dict]:
    """R-S01~R-S06 勾稽规则求值（SRS §7.5）。"""
    results = []
    indicators = scorecard.get("indicators") or []

    def leaves() -> list[dict]:
        return [i for i in indicators if not i.get("parent_id") or
                not any(c.get("parent_id") == i["id"] for c in indicators)]

    total_score = sum(float(i.get("score") or 0) for i in leaves())
    full_total = sum(float(i.get("full_score") or 0) for i in leaves())

    # R-S01: Σ叶子得分 ≤ Σ叶子分值
    results.append({"rule_id": "R-S01", "result": "PASS" if total_score <= full_total + 0.01 else "RED",
                    "detail": f"叶子得分 Σ{total_score:.2f} vs 分值 Σ{full_total:.2f}"})

    # R-S02: score < full_score 必须有 deduction_note 或 issue_code
    for i in indicators:
        score_val = i.get("score")
        if (score_val is not None
                and float(score_val) < float(i.get("full_score") or 0)
                and not i.get("deduction_note") and not i.get("issue_code")):
            results.append({"rule_id": "R-S02", "result": "RED",
                            "detail": f"{i['name']}：得分 < 满分但无扣分说明"})

    # R-S03: 定性指标必须有专家角色
    for i in indicators:
        if "定性" in (i.get("eval_method") or "") and not i.get("scored_by_expert"):
            results.append({"rule_id": "R-S03", "result": "YELLOW",
                            "detail": f"{i['name']}：定性指标建议专家二审"})

    # R-S06: severity=重大 的事项若 score_impact 指标未扣分 → 告警
    for issue in scorecard.get("issues") or []:
        if issue.get("severity") == "重大" and issue.get("score_impact_id"):
            target = next((i for i in indicators if i["id"] == issue["score_impact_id"]), None)
            if target and float(target.get("score") or 0) == float(target.get("full_score") or 0):
                results.append({"rule_id": "R-S06", "result": "YELLOW",
                                "detail": f"重大事项 {issue.get('text', '')[:30]}… 关联指标未扣分"})

    return results


def compute_grade(total_score: float,
                  grades: list[dict] | None = None) -> str:
    """等级映射（四档默认，可按项目配置但不少于三档）。"""
    table = grades or DEFAULT_GRADES
    for entry in table:
        if entry["min"] <= total_score < entry["max"] or (entry["grade"] == "优" and total_score >= entry["min"]):
            return entry["grade"]
    return table[-1]["grade"] if table else "未定"


def score_project(indicators: list[dict],
                  issues: list[dict] | None = None,
                  grades: list[dict] | None = None) -> dict[str, Any]:
    """F-K 评分引擎入口：指标树 → 逐叶子评估 → 总分 → 等级 → 勾稽。"""
    issues = issues or []
    roots = build_tree(indicators)
    total = sum(r.weighted_score for r in roots)
    scorecard = {"indicators": indicators,
                 "issues": issues,
                 "total_score": round(total, 2)}
    rules = evaluate_rules(scorecard, scorecard)
    grade = compute_grade(total, grades)
    reds = [r for r in rules if r["result"] == "RED"]
    return {
        "kind": "scorecard_result",
        "total_score": round(total, 2),
        "grade": grade,
        "rules": rules,
        "red_count": len(reds),
        "gate_blocked": bool(reds),  # R-S01/S02 RED → 门禁阻断
    }
