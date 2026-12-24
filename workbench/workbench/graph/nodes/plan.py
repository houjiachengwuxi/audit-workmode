# -*- coding: utf-8 -*-
"""plan 节点（LLM）：按白皮书三阶段产出审计程序清单。

真实模式：调用 LLM（JSON 模式）产出程序清单。MOCK 模式：返回**基于账套摘要的
确定性三阶段基线程序**（可读 DSL 表达式，供 query 节点真实取数），带 ``is_mock`` 标记。

程序清单结构::

    {"phases": [
        {"stage": "计划与准备",           "programs": [ {code,name,method,expression}, ... ]},
        {"stage": "实质性程序（七大循环）", "programs": [...]},
        {"stage": "完成与报告",           "programs": [...]},
    ]}
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from workbench.graph.nodes import runtime
from workbench.graph.state import AuditState

NODE_NAME = "plan"

# 白皮书三阶段
STAGE_PREPARE = "计划与准备"
STAGE_SUBSTANTIVE = "实质性程序（七大循环）"
STAGE_COMPLETION = "完成与报告"


class Program(BaseModel):
    """一条审计程序。"""

    code: str = ""
    name: str = ""
    method: str = ""
    expression: str = Field(default="", description="DSL 取数表达式（可为空）")


class PlanPhase(BaseModel):
    """一个阶段及其程序清单。"""

    stage: str = ""
    programs: list[Program] = Field(default_factory=list)


class AuditPlan(BaseModel):
    """审计程序清单（LLM 结构化输出契约）。"""

    phases: list[PlanPhase] = Field(default_factory=list)
    rationale: str = ""


def _default_plan(ledger_meta: dict[str, Any]) -> dict[str, Any]:
    """确定性三阶段程序基线：表达式均为已实现的核心取数函数，安全可执行。"""
    return {
        "phases": [
            {
                "stage": STAGE_PREPARE,
                "programs": [
                    {"code": "PP-01", "name": "账套借贷平衡复算", "method": "校验",
                     "expression": ""},
                    {"code": "PP-02", "name": "期初余额核对", "method": "DSL 取数",
                     "expression": 'QCYE("1002")'},
                ],
            },
            {
                "stage": STAGE_SUBSTANTIVE,
                "programs": [
                    {"code": "SP-CASH", "name": "货币资金-银行存款期末余额", "method": "DSL 取数",
                     "expression": 'QMYE("1002")'},
                    {"code": "SP-AR", "name": "应收账款期末余额", "method": "DSL 取数",
                     "expression": 'QMYE("1122")'},
                    {"code": "SP-AP", "name": "应付账款期末余额", "method": "DSL 取数",
                     "expression": 'QMYE("2202")'},
                    {"code": "SP-REV", "name": "主营业务收入贷方累计发生额", "method": "DSL 取数",
                     "expression": 'DFFS("6001", 12)'},
                    {"code": "SP-AR-TZJ", "name": "应收账款审计调整借方合计", "method": "DSL 取数",
                     "expression": 'TZJ("1122")'},
                ],
            },
            {
                "stage": STAGE_COMPLETION,
                "programs": [
                    {"code": "CP-TB-ASSET", "name": "报表资产总计（期末）", "method": "DSL 取数",
                     "expression": 'BBQM("资产总计")'},
                    {"code": "CP-TB-PROFIT", "name": "报表净利润（期末）", "method": "DSL 取数",
                     "expression": 'BBQM("净利润")'},
                ],
            },
        ],
        "rationale": "MOCK 规则基线：按白皮书三阶段生成确定性程序清单（未调用真实 LLM）",
    }


def flatten_programs(plan: dict[str, Any]) -> list[dict[str, Any]]:
    """把三阶段程序清单拍平为单一程序列表（供 query 节点批量取数）。"""
    programs: list[dict[str, Any]] = []
    for phase in (plan or {}).get("phases") or []:
        if not isinstance(phase, dict):
            continue
        for program in phase.get("programs") or []:
            if isinstance(program, dict):
                item = dict(program)
                item.setdefault("stage", phase.get("stage", ""))
                programs.append(item)
    return programs


def plan_node(state: AuditState) -> dict:
    """调用 LLM 产出三阶段程序清单（mock 下返回确定性基线）。"""
    llm = runtime.get_llm()
    ledger_meta = dict(state.get("ledger_meta") or {})
    risk = dict(state.get("risk_assessment") or {})
    messages = [
        {
            "role": "system",
            "content": (
                "你是资深审计项目经理。请按白皮书三阶段（计划与准备 / 实质性程序（七大循环）/ "
                "完成与报告）生成审计程序清单，输出 JSON，包含字段 phases：列表，每项含 "
                "stage 与 programs（每项含 code/name/method/expression）。expression 为 eCPA "
                "取数 DSL 表达式（如 QMYE(\"1122\")、JFFS(\"6001\",12)），无取数需求可留空。"
                "禁止虚构账套中不存在的科目或数据。"
            ),
        },
        {
            "role": "user",
            "content": f"风险评估：{runtime.to_plain(risk)}；账套摘要：{runtime.to_plain(ledger_meta)}",
        },
    ]
    payload = runtime.llm_structured(
        llm,
        messages,
        schema=AuditPlan,
        default=lambda: _default_plan(ledger_meta),
    )

    def _gate_fallback() -> dict:
        base = _default_plan(ledger_meta)
        base["is_mock"] = True
        base["gate_fallback"] = True
        base["rationale"] = "铁律闸门拦截 LLM 产物，已回退确定性三阶段基线（违规见 violations）"
        return base

    payload, gate_violations, _ = runtime.gate_llm_output(
        NODE_NAME,
        payload,
        context={"findings": list(state.get("findings") or [])},
        fallback=_gate_fallback,
    )
    violations = runtime.merge_unique(
        state.get("violations") or [],
        gate_violations,
        lambda item: f"{item.get('rule_id')}:{item.get('detail')}",
    )
    return {
        "phase": NODE_NAME,
        "audit_plan": payload,
        "violations": violations,
        "node_history": [NODE_NAME],
    }
