"""E1 业务约定书生成器（SRS v2.0 §4 L-2，2026-11-19）。

按类型注册表 + SOP 生成约定书草稿（Markdown）：审计标的、依据、双方责任、
报告形态（结论闭集）、人工签署位。模板文字为骨架，项目要素由调用方填入；
不臆造金额与结论。
"""
from __future__ import annotations

import json
import time
from pathlib import Path

RULES_DIR = Path(__file__).resolve().parent.parent / "rules" / "special"


def _type_def(type_id: str) -> dict:
    """经业务包加载器取类型定义（R3：本模块不再直读注册表文件）。

    加载器要求 landed=true（更严：未落地类型无 SOP，约定书不得凭空生成）。
    """
    from workbench.engagement_package import special_type_def

    return special_type_def(type_id)


def _sop(type_id: str) -> dict:
    return json.loads((RULES_DIR / f"{type_id}_sop.json").read_text(encoding="utf-8"))


def build_agreement(type_id: str, client: str, period: str,
                    subject: str = "", fee: str = "", preparer: str = "") -> str:
    """生成业务约定书草稿（Markdown）。缺少要素时以「待填写」占位，不编造。"""
    tdef = _type_def(type_id)
    sop = _sop(type_id)
    link1 = next((l for l in sop["eight_links"] if l["link"].startswith("E1")), {})
    forms = tdef.get("conclusion_forms") or []
    basis = tdef.get("regulatory_basis") or []
    lines = [
        f"# 业务约定书（{tdef.get('display_name')}）",
        "",
        f"- 委托方（被审计单位）：{client or '待填写'}",
        f"- 审计期间／基准日：{period or '待填写'}",
        f"- 审计标的：{subject or '待填写（按类型口径：' + '；'.join(link1.get('steps') or []) + '）'}",
        f"- 审计收费：{fee or '待填写'}",
        "",
        "## 一、业务性质与目标",
        "",
        (f"本所接受委托，对上述期间{tdef.get('display_name')}事项实施专项审计，"
         "并出具专项审计报告。审计范围与程序依据本所按该类型 SOP 编制的审计方案执行："),
        "",
    ]
    for step in link1.get("steps") or []:
        lines.append(f"- {step}")
    lines += ["", "## 二、审计依据", ""]
    for item in basis:
        lines.append(f"- {item}")
    lines += [
        "",
        "## 三、双方责任",
        "",
        "- 委托方责任：提供真实、完整、合法的账套数据与相关资料，并对其负责；",
        "- 本所责任：按中国注册会计师执业准则与上述依据实施审计，出具报告并对其负责。",
        "",
        "## 四、报告形态",
        "",
        f"报告结论形态限于：{'、'.join(forms) if forms else '待填写'}（类型闭集，超集不接受）。",
        "",
        "## 五、人工介入点",
        "",
    ]
    for point in sop.get("human_points") or []:
        lines.append(f"- {point}")
    lines += [
        "",
        "## 六、签署",
        "",
        f"- 委托方（盖章）：{client or '待填写'}　　日期：待填写",
        f"- 受托方（盖章）：无锡青松审计　　项目负责人：{preparer or '待填写'}　　日期：待填写",
        "",
        f"> 本草稿由 SOP 模板生成（{time.strftime('%Y-%m-%d')}）；金额、期间与结论均以人工填写为准。",
    ]
    return "\n".join(lines)
