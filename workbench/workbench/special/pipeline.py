"""专项闭环管线（SPEC-033 最小实现，2026-11-19）。

复用既有引擎：load_auto / LedgerView / FunctionLibrary（DSL 取数，data_refs 回溯）/
ReconEngine 思路（规则求值）。金额全部确定性计算；AI 零参与。
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path

RULES_DIR = Path(__file__).resolve().parent.parent / "rules" / "special"


class GateBlocked(RuntimeError):
    """门禁未过，报告/归档拒绝放行。"""


def load_json(name: str) -> dict:
    return json.loads((RULES_DIR / name).read_text(encoding="utf-8"))


@dataclass
class Pack:
    type_id: str
    workpapers: dict[str, dict] = field(default_factory=dict)
    issues: list[dict] = field(default_factory=list)

    def data_refs(self) -> dict[str, float]:
        """报告组装的取数回溯表：DSL 表达式 → 值（合并所有带 values 的底稿）。"""
        out: dict[str, float] = {}
        for data in self.workpapers.values():
            values = data.get("values") if isinstance(data, dict) else None
            if isinstance(values, dict):
                out.update(values)
        return out


def _library(ledger):
    from workbench.engine.dsl.functions import FunctionLibrary
    from workbench.engine.ledger import LedgerView

    return FunctionLibrary(LedgerView.from_ledger(ledger), ledger)


def _dsl(env, expr: str):
    from workbench.engine.dsl.parser import EvalEnv, parse_and_eval

    return parse_and_eval(expr, EvalEnv(functions=env))


def _dsl_value(env, expr: str) -> float:
    """DSL 表达式 → float（NaN 归 0）；所有金额取数都经此函数，保证 data_ref 可回溯。"""
    import math

    v = _dsl(env, expr)
    return 0.0 if isinstance(v, float) and math.isnan(v) else float(v)


# --------------------------------------------------------------------------- #
# W-1（2026-11-19）：复合底稿装配器——按 kind 分派的通用实现，配置来自 SOP spec
# --------------------------------------------------------------------------- #
def _assemble_collection(decl: dict, ledger, env) -> dict:
    """归集表：分类科目 × 项目维度矩阵；合计与总额走 DSL（可回溯）。"""
    spec = decl["spec"]
    vouchers = ledger.vouchers
    cats = spec["categories"]
    codes = [c["code"] for c in cats]
    cat_names = {c["code"]: c["name"] for c in cats}
    # side：debit（默认，费用/资产类，取 JF）/ credit（收入类，取 DF）——按声明逐类取数，
    # 否则贷方科目在归集表里恒为 0（2026-11-19 多类型落地时发现）。
    side_of = {c["code"]: str(c.get("side") or "debit").lower() for c in cats}
    project_field = spec.get("project_field", "XMCode")

    rd = vouchers[vouchers["AccountCode"].astype(str).isin(codes)].copy()
    rd["_amount"] = [
        float(row["DF"]) if side_of.get(str(row["AccountCode"])) == "credit" else float(row["JF"])
        for _, row in rd.iterrows()
    ]
    # 无项目维度的支出 → 归入「未分配」，不得被 pivot 丢弃
    rd[project_field] = rd[project_field].fillna(spec.get("project_fallback", "未分配"))
    matrix = (rd.assign(cat=rd["AccountCode"].astype(str))
                .pivot_table(index=project_field, columns="cat", values="_amount",
                             aggfunc="sum", fill_value=0.0))
    projects = sorted(str(x) for x in matrix.index)
    rows = []
    for code in codes:
        per = {p: float(matrix.loc[p, code]) if p in matrix.index and code in matrix.columns else 0.0
               for p in projects}
        rows.append({"code": code, "name": cat_names[code], "per_project": per,
                     "total": round(sum(per.values()), 2),
                     "data_ref": f'QMYE("{code}")'})

    cap_code = str(spec.get("capitalized_code") or "")
    total_code = str(spec.get("total_code") or "")
    total_mode = spec.get("total_mode", "dsl")
    capitalized = _dsl_value(env, f'QMYE("{cap_code}")') if cap_code else 0.0
    parts_sum = round(sum(r["total"] for r in rows) + capitalized, 2)
    # total_mode="dsl"：以账套总额科目独立勾稽；"parts"：无单一合计科目（不做总额勾稽）
    total_dsl = _dsl_value(env, f'QMYE("{total_code}")') if (total_code and total_mode == "dsl") else parts_sum
    return {
        "kind": decl["kind"], "code": decl["code"], "name": decl["name"],
        "projects": projects, "rows": rows,
        "capitalized": capitalized,
        "capitalized_ref": (f'QMYE("{cap_code}")' if cap_code else ""),
        "total": parts_sum,
        "total_label": spec.get("total_label", "合计"),
        "total_mode": total_mode,
        "total_ref": (f'QMYE("{total_code}")' if total_code and total_mode == "dsl"
                      else "分项合计（无独立总额科目）"),
        "rd_total_dsl": total_dsl,
        "cross": {"费用化合计+资本化": parts_sum,
                  "DSL QMYE('4301')": round(total_dsl, 2)},
    }


def _assemble_sample(decl: dict, ledger, env) -> dict:
    """抽查表：来源科目凭证按金额降序取前 N（大额必查，确定性可复核）。"""
    spec = decl["spec"]
    vouchers = ledger.vouchers
    codes = spec["source_codes"]
    amount_field = spec.get("amount_field", "JF")
    subset = vouchers[vouchers["AccountCode"].astype(str).isin(codes)]
    top = subset.sort_values(amount_field, ascending=False).head(int(spec.get("top_n", 5)))
    rows = [{"voucher_id": int(r["VoucherID"]), "voucher_no": str(r["VoucherNumber"]),
             "zy": str(r["ZY"]), "project": str(r.get("XMCode") or ""),
             "amount": float(r[amount_field]),
             "data_ref": f"Voucher({r['VoucherID']})"}
            for _, r in top.iterrows()]
    sampled = round(sum(r["amount"] for r in rows), 2)
    base = _dsl_value(env, f'QMYE("{spec["coverage_base_code"]}")')
    return {"kind": decl["kind"], "code": decl["code"], "name": decl["name"],
            "rows": rows, "sampled_total": sampled,
            "coverage": round(sampled / max(base, 1e-9), 4)}


def _assemble_measure(decl: dict, ledger, env) -> dict:
    """测算表：声明式取数行 + 比率（分子/分母/阈值全部来自 SOP）。"""
    spec = decl["spec"]
    values: dict[str, float] = {}
    rows = []
    for item in spec["rows"]:
        if item["expr"] not in values:
            values[item["expr"]] = _dsl_value(env, item["expr"])
        rows.append({"item": item["item"], "expr": item["expr"],
                     "value": values[item["expr"]], "is_ratio": False})
    for expr in spec.get("context_values") or []:
        if expr not in values:
            values[expr] = _dsl_value(env, expr)
    ratio_spec = spec["ratio"]
    num = values.get(ratio_spec["numerator"])
    if num is None:
        num = values[ratio_spec["numerator"]] = _dsl_value(env, ratio_spec["numerator"])
    den = values.get(ratio_spec["denominator"])
    if den is None:
        den = values[ratio_spec["denominator"]] = _dsl_value(env, ratio_spec["denominator"])
    ratio = num / max(den, 1e-9)
    ratio_expr = f'{ratio_spec["numerator"]}/{ratio_spec["denominator"]}'
    rows.append({"item": ratio_spec.get("label", "占比"), "expr": ratio_expr,
                 "value": round(ratio, 4), "is_ratio": True})
    return {"kind": decl["kind"], "code": decl["code"], "name": decl["name"],
            "values": values, "ratio": round(ratio, 4),
            "ratio_label": ratio_spec.get("label", "占比"),
            "threshold": float(ratio_spec["threshold"]), "rows": rows}


#: 底稿 kind → 装配器（SOP 声明 kind 即可扩展，无需改 build_pack）
ASSEMBLERS = {
    "归集表": _assemble_collection,
    "抽查表": _assemble_sample,
    "测算表": _assemble_measure,
}


def build_pack(ledger, type_id: str = "SPEC-033", sop: dict | None = None) -> Pack:
    """W-1：按 SOP 声明逐张装配复合底稿（kind → ASSEMBLERS 分派，配置来自 SOP spec）。

    金额全部 DSL/凭证聚合，`data_ref` 逐格可回溯；未注册的 kind 显式报错
    （不静默跳过——G-SCHEMA 依赖"全部生成"）。
    """
    sop = sop if sop is not None else load_json(f"{type_id}_sop.json")
    env = _library(ledger).build()
    pack = Pack(type_id=type_id)
    for decl in sop["workpapers"]:
        assembler = ASSEMBLERS.get(decl["kind"])
        if assembler is None:
            raise ValueError(f"SOP 声明的底稿类型未注册装配器：{decl['kind']}（{decl['code']}）")
        pack.workpapers[decl["code"]] = assembler(decl, ledger, env)
    return pack


def evaluate_rules(pack: Pack, ledger) -> list[dict]:
    """规则求值（声明驱动）：``{type_id}_recon.json`` 的 kind → 通用求值器。

    支持的 kind（新增类型只改 JSON，不改本函数）：
    - ``parts_sum``：归集表分项合计 == DSL 总额
    - ``ratio_min``：测算表比率 ≥ 阈值
    - ``ratio_max``：测算表比率 ≤ 阈值
    - ``cross_equal``：归集表内部两份口径相等
    - ``sample_le_base``：抽查合计 ≤ 指定 DSL 基数
    """
    recon = load_json(f"{pack.type_id}_recon.json")
    out = []
    for rule in recon["items"]:
        kind = rule.get("kind")
        wp = pack.workpapers.get(rule.get("workpaper") or "") or {}
        evaluator = _RULE_KINDS.get(kind)
        if evaluator is None:
            raise ValueError(f"规则 kind 未注册求值器：{kind}（{rule['rule_id']}）")
        passed, detail = evaluator(rule, wp, pack)
        out.append({"rule_id": rule["rule_id"], "name": rule.get("name", ""),
                    "result": "PASS" if passed else "RED",
                    "severity": rule.get("severity", "一般"), "detail": detail})
    return out


def _rule_parts_sum(rule, wp, pack) -> tuple[bool, str]:
    parts = round(sum(r["total"] for r in wp["rows"]) + wp.get("capitalized", 0.0), 2)
    total = float(wp.get("rd_total_dsl") or 0.0)
    return abs(parts - total) < 0.01, f"分项合计 {parts} vs DSL {round(total, 2)}"


def _rule_ratio_min(rule, wp, pack) -> tuple[bool, str]:
    ratio, threshold = float(wp.get("ratio") or 0.0), float(wp.get("threshold") or 0.0)
    return ratio >= threshold, f"比率 {ratio:.2%} vs 阈值 {threshold:.2%}"


def _rule_ratio_max(rule, wp, pack) -> tuple[bool, str]:
    ratio, threshold = float(wp.get("ratio") or 0.0), float(wp.get("threshold") or 0.0)
    return ratio <= threshold, f"比率 {ratio:.2%} vs 阈值 {threshold:.2%}"


def _rule_cross_equal(rule, wp, pack) -> tuple[bool, str]:
    cross = wp.get("cross") or {}
    values = [float(v) for v in cross.values()]
    ok = len(values) >= 2 and abs(values[0] - values[-1]) < 0.01
    return ok, f"交叉核对 {cross}"


def val_of_pack(pack: Pack, expr: str) -> float:
    """从任意测算表 workpaper 的 values 取 DSL 表达式结果（0=未取到）。"""
    for data in pack.workpapers.values():
        values = data.get("values") if isinstance(data, dict) else None
        if isinstance(values, dict) and expr in values:
            return float(values[expr] or 0.0)
    return 0.0


def _rule_sample_le_base(rule, wp, pack) -> tuple[bool, str]:
    base = val_of_pack(pack, rule.get("base_expr") or "")
    sampled = float(wp.get("sampled_total") or 0.0)
    return sampled <= base + 0.01, f"抽查 {sampled} vs 基数 {round(base, 2)}"


_RULE_KINDS = {
    "parts_sum": _rule_parts_sum,
    "ratio_min": _rule_ratio_min,
    "ratio_max": _rule_ratio_max,
    "cross_equal": _rule_cross_equal,
    "sample_le_base": _rule_sample_le_base,
}


def _gate_schema(pack: Pack, rules: list[dict], issues: list[dict],
                 reviews: dict[str, dict]) -> tuple[bool, str]:
    sop = load_json(f"{pack.type_id}_sop.json")
    required = [wp["code"] for wp in sop["workpapers"]]
    ok = all(code in pack.workpapers for code in required)
    return ok, "" if ok else "SOP 底稿未全部生成"


def _gate_evid(pack: Pack, rules: list[dict], issues: list[dict],
               reviews: dict[str, dict]) -> tuple[bool, str]:
    sev_issues = [i for i in issues if i.get("severity") in ("一般", "重要", "严重")]
    ok = all(i.get("evidence_refs") for i in sev_issues)
    return ok, "" if ok else "存在 severity≥一般 的事项无证据"


def _gate_chk(pack: Pack, rules: list[dict], issues: list[dict],
              reviews: dict[str, dict]) -> tuple[bool, str]:
    red = [r for r in rules if r["result"] == "RED"]
    ok = not red
    return ok, "" if ok else f"勾稽红项 {len(red)} 条"


def _gate_qc(pack: Pack, rules: list[dict], issues: list[dict],
             reviews: dict[str, dict]) -> tuple[bool, str]:
    review_values = [v for v in reviews.values() if isinstance(v, dict)]
    reviewed = bool(review_values) and all(v.get("reviewer") for v in review_values)
    ok = bool(reviewed)
    return ok, "" if ok else "三级复核未完成"


def _gate_issue(pack: Pack, rules: list[dict], issues: list[dict],
                reviews: dict[str, dict]) -> tuple[bool, str]:
    issue_ids = {str(i.get("issue_id")) for i in issues}
    report_ids = set(reviews.get("__report_issue_ids__", set()) or []) if isinstance(reviews, dict) else set()
    ok = issue_ids == report_ids
    return ok, "" if ok else "报告问题清单与事项池不一致"


#: 门禁求值分派表（沿用本仓 ASSEMBLERS / _RULE_KINDS 的既有惯例：未注册即报错）。
#: 判定语义与改造前逐字一致（R1 基线 `04_对照基准/gate_baseline_before.json` 逐门比对）。
_GATE_EVALUATORS = {
    "G-SCHEMA": _gate_schema,
    "G-EVID": _gate_evid,
    "G-CHK": _gate_chk,
    "G-QC": _gate_qc,
    "G-ISSUE": _gate_issue,
}


def eval_gates(pack: Pack, rules: list[dict], issues: list[dict],
               reviews: dict[str, dict]) -> dict[str, dict]:
    """按业务包**声明的门禁集**求值（PRD-21 / AC-5：声明真驱动，非硬编码）。

    包声明 gates 缺 D-0006 最小集 → gates_for 抛错（fail-closed）；
    声明了未注册门 id → 显式报错（同 ASSEMBLERS 惯例，不静默跳过）。
    未声明的门（如 G-SCORE）自然不被求值，无需硬编码特例开关。
    """
    from workbench.engagement_package import gates_for

    declared = gates_for(pack.type_id)
    out: dict[str, dict] = {}
    for gate_id in declared:
        evaluator = _GATE_EVALUATORS.get(gate_id)
        if evaluator is None:
            # D-0006 三门禁在 web api 层实现（复核/报告/归档），不属专项 pipeline 求值域
            from workbench.engagement_package import MINIMUM_GATES
            if gate_id in MINIMUM_GATES:
                continue
            raise ValueError(f"未注册门禁求值器：{gate_id}（业务包 {pack.type_id}）")
        passed, reason = evaluator(pack, rules, issues, reviews)
        out[gate_id] = {"passed": passed, "reason": reason}
    return out


def _type_def(type_id: str) -> dict:
    """经业务包加载器取专项类型定义（R3：type_registry 读取点收敛为 1 处）。"""
    from workbench.engagement_package import special_type_def

    return special_type_def(type_id)


def _report_title(tdef: dict, type_id: str) -> str:
    name = str(tdef.get("display_name") or type_id)
    if "专项审计" in name and "报告" not in name:
        return name + "报告（草稿）"
    if "报告" in name:
        return name + "（草稿）"
    return name + "专项审计报告（草稿）"


def _render_workpaper(decl: dict, data: dict) -> list[str]:
    """按 kind 渲染一张底稿的 Markdown 小节（通用渲染器，不认具体类型）。"""
    kind = decl.get("kind")
    out = [f"### {decl['code']} {decl.get('name') or data.get('name', '')}", ""]
    if kind == "归集表":
        out += ["| 费用科目 | 金额（元） | data_ref |", "| --- | --- | --- |"]
        for row in data["rows"]:
            out.append(f"| {row['name']} | {row['total']:,.2f} | {row['data_ref']} |")
        if data.get("capitalized"):
            out.append(f"| 资本化支出 | {data['capitalized']:,.2f} | QMYE(资本化) |")
        label = data.get("total_label") or "合计"
        ref = data.get("total_ref") or "DSL 校验"
        out.append(f"| **{label}** | {data['total']:,.2f} | {ref} |")
    elif kind == "抽查表":
        out += ["| 凭证 | 摘要 | 项目 | 金额（元） | data_ref |", "| --- | --- | --- | --- | --- |"]
        for row in data["rows"]:
            out.append(f"| {row['voucher_no']} | {row['zy']} | {row['project']} | "
                       f"{row['amount']:,.2f} | {row['data_ref']} |")
        out.append("")
        out.append(f"抽样合计 {data['sampled_total']:,.2f} 元，覆盖率 {data['coverage']:.2%}。")
    elif kind == "测算表":
        out += ["| 项目 | 金额/比率 | data_ref |", "| --- | --- | --- |"]
        for row in data["rows"]:
            value = row["value"]
            shown = f"{value:.2%}" if abs(value) < 100 else f"{value:,.2f}"
            out.append(f"| {row['item']} | {shown} | {row['expr']} |")
        out.append("")
        out.append(f"阈值 {data['threshold']:.2%}。")
    out.append("")
    return out


def assemble_report(ledger, pack: Pack, issues: list[dict],
                     reviews: dict[str, dict], conclusion: str,
                     partner_release: dict | None = None) -> str:
    """报告草稿（W-1 泛化：章节按 SOP 声明逐张渲染；门禁未过 → GateBlocked）。

    PRD-11（2026-11-20 决策）：合伙人可例外放行——``partner_release`` 须为
    ``signoff.exception_release`` 的返回记录（by/reason/failed_gates 与签章一致）；
    放行后报告照常组装，但页眉必须带「例外放行」批注（放行人/原因/被放行门禁），
    与正常无保留意见明确区分。
    """
    tdef = _type_def(pack.type_id)
    if not tdef:
        raise GateBlocked(f"类型 {pack.type_id} 未在注册表登记（FR-TY-01/02）")
    conclusion_forms = tdef.get("conclusion_forms") or []
    if conclusion not in conclusion_forms:
        raise GateBlocked(f"结论 {conclusion!r} 不在该类型闭集 {conclusion_forms} 内（FR-TY-03）")
    rules = evaluate_rules(pack, ledger)
    gates = eval_gates(pack, rules, issues, reviews)
    blocked = {g: v for g, v in gates.items() if not v["passed"]}
    release_note = ""
    if blocked:
        release = partner_release or {}
        released_gates = set(release.get("failed_gates") or [])
        covering = blocked.keys() <= released_gates
        if not (release.get("by") and release.get("reason") and covering):
            raise GateBlocked(
                "门禁未过，拒绝出报告："
                + "; ".join(f"{g}({v['reason']})" for g, v in blocked.items())
                + "。如需合伙人例外放行，请先调用 signoff.exception_release 留痕，"
                  "并将放行记录（by/reason/failed_gates 覆盖全部被阻断门禁）传入。")
        release_note = (
            f"⚠️ 合伙人例外放行：{release['by']} 于 {release.get('at', '')} 放行门禁 "
            f"{', '.join(sorted(blocked.keys()))}；理由：{release['reason']}")
    else:
        release_note = ""

    sop = load_json(f"{pack.type_id}_sop.json")
    lines = [
        f"# {_report_title(tdef, pack.type_id)}",
        "",
        "## 一、审计意见",
        "",
        f"**{conclusion}**（结论形态取自类型闭集 {conclusion_forms}，人工选择）",
        "",
    ]
    if release_note:
        lines += [release_note, ""]
    section_no = 1
    for decl in sop["workpapers"]:
        data = pack.workpapers.get(decl["code"])
        if not data:
            continue
        section_no += 1
        lines.append(f"## {section_no}、{decl.get('name') or decl['code']}")
        lines.append("")
        lines += _render_workpaper(decl, data)
    section_no += 1
    lines += [f"## {section_no}、问题清单（与事项池一致，G-ISSUE）", ""]
    if issues:
        for item in issues:
            lines.append(f"- [{item.get('severity')}] {item.get('issue_id')}: {item.get('text')} "
                         f"（证据：{', '.join(item.get('evidence_refs') or [])}）")
    else:
        lines.append("- 无未更正事项。")
    lines += ["", f"## {section_no + 1}、依据", ""]
    for basis in tdef.get("regulatory_basis") or []:
        lines.append(f"- {basis}")
    lines += ["", "> 本草稿全部金额由 DSL 取数确定性计算（data_ref 可回溯），AI 仅参与措辞建议。"]
    return chr(10).join(lines)


def _workpaper_rows(data: dict) -> list[dict]:
    """把任意 kind 的底稿 payload 展平成可落 xlsx 的行（类型无关）。"""
    kind = data.get("kind")
    if kind == "归集表":
        rows = []
        for r in data.get("rows") or []:
            for proj, v in (r.get("per_project") or {}).items():
                rows.append({"科目": r.get("name"), "项目": proj, "金额（元）": v,
                             "data_ref": f'{r.get("data_ref", "")} ×项目聚合'})
            rows.append({"科目": r.get("name"), "项目": "合计",
                         "金额（元）": r.get("total"),
                         "data_ref": r.get("data_ref", "")})
        if data.get("capitalized"):
            rows.append({"科目": "资本化支出", "项目": "合计",
                         "金额（元）": data["capitalized"],
                         "data_ref": data.get("capitalized_ref") or "QMYE(资本化)"})
        rows.append({"科目": data.get("total_label", "合计"), "项目": "合计",
                     "金额（元）": data.get("total"),
                     "data_ref": data.get("total_ref", "")})
        return rows
    if kind == "抽查表":
        return [{"凭证ID": r.get("voucher_id"), "凭证号": r.get("voucher_no"),
                 "摘要": r.get("zy"), "项目": r.get("project"),
                 "金额（元）": r.get("amount"), "data_ref": r.get("data_ref")}
                for r in data.get("rows") or []]
    if kind == "测算表":
        return [{"项目": r.get("item"), "表达式": r.get("expr"), "数值": r.get("value")}
                for r in data.get("rows") or []]
    return [{"说明": f"未注册的底稿 kind：{kind}"}]


def export_workpaper_pack(pack: Pack, out_dir: Path) -> dict:
    """SP5：底稿包——按 SOP 声明的全部底稿落 xlsx + manifest（类型无关）。"""
    import pandas as pd

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    files: list[dict] = []
    for code in sorted(c for c in pack.workpapers if not c.startswith("__")):
        data = pack.workpapers[code]
        rows = _workpaper_rows(data)
        name = str(data.get("name") or code)
        f = out_dir / f"{code}_{name}.xlsx"
        pd.DataFrame(rows).to_excel(f, index=False)
        files.append({"code": code, "name": f.name, "rows": len(rows)})
    manifest = {"pack_id": f"wp-{pack.type_id.lower()}", "type_id": pack.type_id,
                "files": files, "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    return manifest


def build_archive(pack: Pack, report_md: str, archive_dir: Path) -> dict:
    """SP5：归档包——报告草稿 + 底稿包 + 门禁/规则结论 + manifest，打包 zip。"""
    import shutil
    import zipfile

    archive_dir = Path(archive_dir)
    if archive_dir.exists():
        shutil.rmtree(archive_dir)
    workpaper_dir = archive_dir / "workpapers"
    manifest = export_workpaper_pack(pack, workpaper_dir)
    report_path = archive_dir / "report_draft.md"
    report_path.write_text(report_md, encoding="utf-8")
    (archive_dir / "archive_manifest.json").write_text(
        json.dumps({"type_id": pack.type_id, "report": report_path.name,
                    "workpaper_pack": manifest,
                    "rules": pack.workpapers.get("__rules__") or [],
                    "archived_at": time.strftime("%Y-%m-%dT%H:%M:%S")},
                   ensure_ascii=False, indent=1), encoding="utf-8")
    zip_path = archive_dir.parent / (archive_dir.name + ".zip")
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in sorted(archive_dir.rglob("*")):
            if f.is_file():
                zf.write(f, f.relative_to(archive_dir.parent))
    return {"archive_dir": str(archive_dir), "zip": str(zip_path),
            "workpaper_files": [f["name"] for f in manifest["files"]],
            "report": report_path.name}


def attach_rules(pack: Pack, rules: list[dict]) -> None:
    pack.workpapers["__rules__"] = rules
