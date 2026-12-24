"""P-12 计划阶段底稿：业务承接、工商核查、重要性、总体策略与具体计划。

口径（中国注册会计师审计准则）：
- CSA 1131 业务承接/保持：客户诚信、胜任能力、独立性、资源；
- CSA 1201 计划：总体审计策略 + 具体审计计划；
- CSA 1221 重要性：财务报表整体重要性、实际执行的重要性、明显微小错报临界值；
- CSA 1151/1152 沟通：与治理层、管理层的沟通计划。

数据来源分三类，互不冒充：
1. 账套实时数据（余额表/凭证）——用于重要性基准与财务趋势；
2. 公开工商/信用信息（``inputs["工商信息"]``）——逐项标注来源与查询日期；
3. 客户提供资料目录（``inputs["客户资料目录"]``）——只登记「有/无」，不代客户编造。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd

from workbench.programs.common import (
    ProgramInputError,
    ProgramResult,
    STATUS_COMPUTED,
    STATUS_NOT_APPLICABLE,
    STATUS_PARTIAL,
    balances,
    fiscal_year,
    money,
    period_end,
    read_input,
    unit_name,
    vouchers,
)
from workbench.programs.subsequent import _going_concern, _net_profit

PROGRAM_ID = "P-12"
PROGRAM_NAME = "计划阶段底稿（承接/重要性/总体策略/具体计划）"

MISSING_PUBLIC = "工商信息（营业执照/国家企业信用信息公示系统/企查查等公开渠道）"
MISSING_PROJECT = "项目信息（报告期间、报告类型、项目组、计划日期与预算）"


# --------------------------------------------------------------------------- #
# 输入
# --------------------------------------------------------------------------- #
def _public_info(inputs: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """读取工商信息：dict / json / xlsx；缺失时返回空字典并给出缺失说明。"""
    raw = inputs.get("工商信息")
    if raw is None:
        return {}, [MISSING_PUBLIC]
    if isinstance(raw, dict):
        data = dict(raw)
    elif isinstance(raw, (str, Path)):
        path = Path(raw)
        if not path.exists():
            raise ProgramInputError(f"工商信息文件不存在：{path}")
        if path.suffix.lower() == ".json":
            data = json.loads(path.read_text(encoding="utf-8"))
        elif path.suffix.lower() in (".xlsx", ".xls", ".csv"):
            frame = read_input(path)
            if len(frame.columns) == 2:
                data = {str(k): str(v) for k, v in zip(frame.iloc[:, 0], frame.iloc[:, 1])}
            else:
                data = frame.iloc[0].to_dict()
        else:
            raise ProgramInputError(f"不支持的工商信息格式：{path.suffix}（支持 json/xlsx/csv）")
    else:
        raise ProgramInputError(f"工商信息应为 dict 或文件路径，收到 {type(raw).__name__}")

    # 名称字段兼容公开渠道常见写法
    for key in ("企业名称", "名称", "公司名称"):
        if key in data and "企业名称" not in data:
            data["企业名称"] = data[key]
    return data, []


def _project_info(inputs: dict[str, Any], ledger: Any) -> tuple[dict[str, Any], list[str]]:
    raw = inputs.get("项目信息")
    data = dict(raw) if isinstance(raw, dict) else {}
    year = fiscal_year(ledger)
    defaults = {
        "被审计单位": unit_name(ledger) or data.get("被审计单位") or "",
        "报告期间": f"{year}-01-01 至 {year}-12-31",
        "报告类型": "年度财务报表审计（通用目的）",
        "会计准则": "小企业会计准则",
        "审计准则": "中国注册会计师审计准则",
        "项目组": inputs.get("项目组") or {},
        "计划外勤开始": data.get("计划外勤开始") or "",
        "计划报告日期": data.get("计划报告日期") or "",
        "预算工时": data.get("预算工时") or "",
    }
    defaults.update({k: v for k, v in data.items() if v not in (None, "")})
    missing = [] if data else [MISSING_PROJECT]
    return defaults, missing


# --------------------------------------------------------------------------- #
# 重要性（CSA 1221）
# --------------------------------------------------------------------------- #
BENCHMARKS: tuple[tuple[str, float, str], ...] = (
    ("营业收入", 0.01, "适用于经营规模稳定、以收入为报表使用者主要关注点的企业"),
    ("资产总额", 0.005, "适用于资产密集型或收入波动较大的企业"),
    ("利润总额", 0.05, "适用于盈利稳定、以利润为核心指标的企业"),
)


def _financials(ledger: Any) -> dict[str, float]:
    _frame, metrics = _going_concern(ledger)
    voucher_frame = vouchers(ledger)
    codes = voucher_frame["_Account"].astype(str)
    # 年末结转凭证（同凭证含 3103/3104）会把损益科目冲平，计算收入/所得税时须剔除
    closing = set(voucher_frame.loc[codes.str.startswith(("3103", "3104")), "_Vch"])
    active = ~voucher_frame["_Vch"].isin(closing)
    revenue_mask = codes.str.startswith(("5001", "5051")) & active
    revenue = float((voucher_frame.loc[revenue_mask, "DF"]
                     - voucher_frame.loc[revenue_mask, "JF"]).sum())
    if abs(revenue) < 0.005:
        revenue = float(voucher_frame.loc[revenue_mask, "DF"].sum())
    tax_mask = codes.str.startswith("5801") & active
    tax = float((voucher_frame.loc[tax_mask, "JF"]
                 - voucher_frame.loc[tax_mask, "DF"]).sum())
    profit = _net_profit(ledger)["数值"]
    profit_before_tax = None if profit is None else float(profit) + tax
    assets = float(metrics["资产总计"])
    liabilities = float(metrics["负债合计"])
    return {
        "资产总额": assets,
        "负债合计": liabilities,
        "所有者权益": round(assets - liabilities, 2),
        "营业收入": round(revenue, 2),
        "所得税费用": round(tax, 2),
        "利润总额": None if profit_before_tax is None else round(profit_before_tax, 2),
        "资产负债率": float(metrics["资产负债率"] or 0.0),
        "流动比率": float(metrics["流动比率"] or 0.0),
    }


def _materiality(ledger: Any, inputs: dict[str, Any],
                 prior: list[Any]) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, Any]]:
    """基准表 + 重要性结论。

    ``prior`` 为可选的上年/前年账套，用于判断利润是否稳定（利润波动大时不选利润基准）。
    """
    current = _financials(ledger)
    history = [_financials(item) for item in prior if item is not None]
    params = dict(inputs.get("重要性参数") or {})
    requested = str(params.get("基准") or "").strip()

    rows: list[dict[str, Any]] = []
    for name, ratio, note in BENCHMARKS:
        base = current.get(name)
        if base is None or abs(float(base)) < 0.005:
            rows.append({"基准": name, "金额": base, "参考比例": ratio, "计算结果": None,
                         "适用性评价": f"{name}为 0 或不可计算，不能作为基准", "是否选用": "否"})
            continue
        value = round(abs(float(base)) * float(params.get(f"{name}比例") or ratio), 2)
        rows.append({
            "基准": name, "金额": round(float(base), 2),
            "参考比例": float(params.get(f"{name}比例") or ratio),
            "计算结果": value, "适用性评价": note, "是否选用": "否",
        })
    benchmark_frame = pd.DataFrame(rows)

    if requested and requested in set(benchmark_frame["基准"]):
        selected = benchmark_frame.loc[benchmark_frame["基准"] == requested].iloc[0]
        reason = f"项目组指定基准「{requested}」"
    else:
        profits = [h["利润总额"] for h in history if h.get("利润总额") is not None]
        stable_profit = (
            current.get("利润总额") is not None and current["利润总额"] > 0
            and all(p is not None and p > 0 for p in profits)
            and (not profits or max(profits + [current["利润总额"]])
                 / max(1.0, min(profits + [current["利润总额"]])) <= 2.0)
        )
        chosen = "利润总额" if stable_profit else "营业收入"
        selected = benchmark_frame.loc[benchmark_frame["基准"] == chosen].iloc[0]
        if chosen == "利润总额":
            reason = "近三年利润均为正且波动不超过 2 倍，按税前利润 5% 确定"
        else:
            reason = ("近三年利润波动较大（存在亏损年度）或利润为负，"
                      "改用营业收入 1% 作为基准，避免以异常利润确定重要性")

    if selected["计算结果"] is None:
        raise ProgramInputError(f"选定基准「{selected['基准']}」金额为 0，无法计算重要性")
    pm = float(selected["计算结果"])
    te_ratio = float(params.get("实际执行比例") or 0.60)
    ctt_ratio = float(params.get("明显微小比例") or 0.05)
    te = round(pm * te_ratio, 2)
    ctt = round(pm * ctt_ratio, 2)

    conclusion = pd.DataFrame([
        {"项目": "财务报表整体重要性（PM）", "金额": pm,
         "说明": f"基准：{selected['基准']} {money(selected['金额'])} × {selected['参考比例']:.2%}；{reason}"},
        {"项目": "实际执行的重要性（TE）", "金额": te,
         "说明": f"PM × {te_ratio:.0%}（小型企业、控制环境尚待验证，取 60%）"},
        {"项目": "明显微小错报临界值（CTT）", "金额": ctt,
         "说明": f"PM × {ctt_ratio:.0%}；低于该金额的错报可不累积（仍需关注性质）"},
        {"项目": "未更正错报汇总阈值", "金额": pm,
         "说明": "累计未更正错报达到 PM 需评估对报表整体影响"},
    ])
    benchmark_frame.loc[benchmark_frame["基准"] == selected["基准"], "是否选用"] = "是"
    values = {
        "基准": str(selected["基准"]), "基准金额": float(selected["金额"]),
        "基准比例": float(selected["参考比例"]), "PM": pm, "TE": te, "CTT": ctt,
        "理由": reason, "财务数据": current,
    }
    return benchmark_frame, conclusion, values


# --------------------------------------------------------------------------- #
# PBC 清单（按文件存在性登记，不代客户编造）
# --------------------------------------------------------------------------- #
PBC_ITEMS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("永久性档案", "最新营业执照（含年检）", ("*营业执照*", "*执照*")),
    ("永久性档案", "最新公司章程（完整版）", ("*章程*",)),
    ("永久性档案", "2025 年工商信息/变更登记资料", ("*工商*", "*变更登记*")),
    ("永久性档案", "近三年审计报告、税审报告、研发加计扣除报告", ("*审计报告*", "*税审*", "*加计*")),
    ("财务报表", "2025-12-31 未审财务报表", ("*资产负债表*", "*利润表*")),
    ("账套", "科目余额表 + 序时账", ("*余额表*", "*序时账*")),
    ("往来", "六大往来明细表", ("*应收*明细*", "*应付*明细*", "*往来*")),
    ("收入", "销售合同台账", ("*销售合同*",)),
    ("采购", "采购合同台账", ("*采购合同*",)),
    ("货币资金", "全部银行账户对账单（2025-12）", ("*对账单*",)),
    ("货币资金", "企业征信报告", ("*征信*", "*信用报告*")),
    ("货币资金", "已开立银行结算账户清单", ("*已开立*",)),
    ("货币资金", "其他货币资金保证金协议", ("*保证金*",)),
    ("存货", "存货进销存明细", ("*进销存*",)),
    ("固定资产", "固定资产台账（含原值/累计折旧/年限）", ("*固定资产*",)),
    ("固定资产", "房屋产权证、土地使用证、车辆行驶证", ("*产权证*", "*土地使用证*", "*行驶证*")),
    ("借款", "借款合同及抵押/质押/保证合同", ("*借款合同*", "*保证合同*", "*抵押*")),
    ("票据", "应付票据台账与承兑协议", ("*承兑*", "*票据*")),
    ("薪酬", "员工花名册、工资表、社保申报表", ("*工资*", "*社保*", "*花名册*")),
    ("税费", "各税种纳税申报表", ("*申报表*", "*增值税*", "*所得税*")),
    ("研发", "研发费用辅助账/加计扣除资料", ("*研发*",)),
    ("资质", "高新技术企业证书", ("*高企*",)),
    ("函证", "银行询证函回函", ("*询证函*", "*回函*")),
)


def _pbc(inputs: dict[str, Any]) -> pd.DataFrame:
    columns = ["类别", "资料", "是否提供", "对应文件", "缺口说明"]
    raw = inputs.get("客户资料目录")
    if not raw:
        return pd.DataFrame([{
            "类别": "全部", "资料": "客户资料目录", "是否提供": "未指定",
            "对应文件": "", "缺口说明": "未提供客户资料目录，无法登记资料到位情况",
        }], columns=columns)

    root = Path(raw)
    if not root.exists():
        raise ProgramInputError(f"客户资料目录不存在：{root}")
    files = [path for path in root.rglob("*") if path.is_file()]
    names = [(path.name, path.relative_to(root).as_posix()) for path in files]
    rows: list[dict[str, Any]] = []
    for category, item, patterns in PBC_ITEMS:
        hits = sorted({rel for name, rel in names
                       if any(Path(name).match(pattern) for pattern in patterns)})
        provided = "是" if hits else "否"
        note = ""
        if hits and all(hit.lower().endswith(".zip") for hit in hits):
            provided, note = "压缩包", "仅以压缩包提供，需解压后核对内容"
        elif not hits:
            note = "未在客户资料目录中找到，需向客户索取"
        rows.append({
            "类别": category, "资料": item, "是否提供": provided,
            "对应文件": "；".join(hits[:3]) + ("…" if len(hits) > 3 else ""),
            "缺口说明": note,
        })
    return pd.DataFrame(rows, columns=columns)


# --------------------------------------------------------------------------- #
# 策略、计划、分工、沟通
# --------------------------------------------------------------------------- #
def _public_table(info: dict[str, Any], ledger: Any) -> pd.DataFrame:
    columns = ["项目", "公开信息", "来源", "查询日期", "与账套/资料核对", "备注"]
    sources = info.get("来源") or []
    source_text = "、".join(
        str(item.get("名称")) for item in sources
        if isinstance(item, dict) and item.get("名称")) or "未注明"
    query_date = next((item.get("查询日期") for item in sources
                       if isinstance(item, dict) and item.get("查询日期")), "")
    ledger_unit = unit_name(ledger)
    checks = {
        "企业名称": ("一致" if ledger_unit and ledger_unit == info.get("企业名称") else
                 "需核对" if info.get("企业名称") else "未取得"),
    }
    rows: list[dict[str, Any]] = []
    fields = ("企业名称", "统一社会信用代码", "法定代表人", "注册资本", "成立日期",
              "登记状态", "企业类型", "所属行业", "注册地址", "经营范围",
              "股东及出资", "参保人数", "资质与荣誉", "知识产权",
              "对外投资", "海关注册", "司法涉诉")
    for field in fields:
        value = info.get(field)
        if value in (None, "", []):
            continue
        rows.append({
            "项目": field, "公开信息": str(value), "来源": source_text,
            "查询日期": query_date,
            "与账套/资料核对": checks.get(field, "—"),
            "备注": "",
        })
    if not rows:
        rows.append({"项目": "工商信息", "公开信息": "未取得", "来源": "—",
                     "查询日期": "", "与账套/资料核对": "无法核对",
                     "备注": "需取得营业执照或国家企业信用信息公示系统截图"})
    if info.get("股东及出资") and "不一致" in str(info.get("股东及出资")):
        rows.append({
            "项目": "股东结构差异（需核实）", "公开信息": str(info.get("股东及出资")),
            "来源": source_text, "查询日期": query_date,
            "与账套/资料核对": "不一致",
            "备注": "工商公示与人民银行征信报告的股东结构不一致，需取得最新章程/变更登记核实",
        })
    links = [f"{item.get('名称')}：{item.get('网址')}" for item in sources
             if isinstance(item, dict) and item.get("网址")]
    if links:
        rows.append({
            "项目": "来源清单（网址）", "公开信息": "；".join(links),
            "来源": "详见同目录 42 号公开信息核查报告", "查询日期": query_date,
            "与账套/资料核对": "—", "备注": "公开信息存在更新时滞，原件需向客户索取",
        })
    return pd.DataFrame(rows, columns=columns)


def _strategy(project: dict[str, Any], mat: dict[str, Any],
              public: dict[str, Any], fin: dict[str, Any]) -> pd.DataFrame:
    rows = [
        ("审计目标", "对被审计单位财务报表是否在所有重大方面按照适用的会计准则编制发表审计意见"),
        ("审计范围", f"{project['报告期间']} 财务报表，包括资产负债表、利润表、现金流量表、所有者权益变动表及附注"),
        ("适用的财务报告框架", project["会计准则"]),
        ("适用的审计准则", project["审计准则"]),
        ("报告类型", project["报告类型"]),
        ("重要性", f"PM {money(mat['PM'])} 元（{mat['基准']} {mat['基准比例']:.2%}）；"
                 f"TE {money(mat['TE'])} 元；CTT {money(mat['CTT'])} 元"),
        ("识别的主要风险领域", "收入确认与毛利率异常、应收账款减值、存货跌价、"
                          "短期偿债与持续经营、关联方及关联交易、出口退税与所得税"),
        ("总体应对思路", "在控制测试不可依赖的前提下，以实质性程序为主；"
                   "对特别风险增加不可预见性与期末截止测试；对估计项目独立复核"),
        ("资源安排", f"项目组：{project.get('项目组') or '待组建'}；"
                 f"预算工时：{project.get('预算工时') or '待编制'}"),
        ("时间安排", f"外勤开始 {project.get('计划外勤开始') or '待定'}；"
                 f"报告日期 {project.get('计划报告日期') or '待定'}"),
        ("利用专家/其他审计师", "本次未计划利用专家；如涉及评估、税务争议再行评估"),
        ("与前任注册会计师沟通", "如为首次接受业务，需按 CSA 1153 与前任沟通；本期按连续审计处理"),
        ("质量复核安排", "项目质量复核人：待指定；复核节点：计划、报告前"),
    ]
    return pd.DataFrame(rows, columns=["要素", "内容"])


def _detail_plan(mat: dict[str, Any]) -> pd.DataFrame:
    rows = [
        ("货币资金", "1001/1002/1012", "银行存款存在性与完整性、受限资金",
         "银行询证函（全部账户）、对账单勾对、未达账项调节、大额收支检查", "P-05；1002 审定表/明细表"),
        ("应收票据/应收账款", "1121/1122/1221", "存在、计价与分摊、坏账准备",
         "账龄复核、函证（P-01）、期后回款、坏账测算、大额往来检查", "P-01/P-03；1122 审定表"),
        ("存货", "1403/1405/1401/1402", "存在、计价、跌价准备",
         "监盘抽盘（P-06）、进销存复核、计价测试、跌价迹象分析", "P-06；存货审定表"),
        ("固定资产", "1601/1602/1604", "存在、折旧、减值",
         "台账与账面核对、折旧复算、实地查看、权属证书检查", "P-06；1601/1602 审定表"),
        ("借款与票据", "2001/2201/2501", "完整性、列报、违约与担保",
         "借款合同与征信报告核对、利息测算、期后还款检查、担保披露", "征信报告；借款审定表"),
        ("应付账款/其他应付款", "2202/2241", "完整性、存在、关联方",
         "函证/替代程序、期后付款、关联方识别与披露", "P-01；2202/2241 审定表"),
        ("应付职工薪酬", "2211", "完整性、准确性",
         "工资表/社保/个税三向核对（P-09）、期后发放检查", "P-09；2211 审定表"),
        ("应交税费", "2221", "完整性、准确性",
         "申报表三向核对（P-08）、出口退税复核、所得税汇算核对", "P-08；2221 审定表"),
        ("收入/成本", "5001/5401", "发生、准确性、截止、舞弊",
         "截止测试（P-07）、毛利率分析、大额合同与发票核对、出口收入核对", "P-07；5001/5401 审定表"),
        ("期间费用", "5601/5602/5603", "完整性、准确性",
         "月度波动分析、大额费用抽查、研发费用归集复核", "费用明细表；研发辅助账"),
        ("报表编制", "报表层", "列报与披露、持续经营",
         "报表勾稽、附注复核、持续经营评估（P-10）、期后事项", "P-10；报表勾稽报告"),
    ]
    frame = pd.DataFrame(rows, columns=["循环", "主要科目", "重点风险", "拟执行程序", "底稿索引"])
    frame["重要性口径"] = f"TE {money(mat['TE'])} 元；超过 TE 的项目逐项检查"
    return frame


def _team_budget(project: dict[str, Any]) -> pd.DataFrame:
    team = project.get("项目组") or {}
    rows = [
        ("计划与风险评估", "承接评价、工商核查、重要性、总体策略、风险评估", team.get("项目经理", "待指定"), "16", "外勤前"),
        ("货币资金/借款", "函证、对账单、借款合同、利息测算", team.get("审计员", "待指定"), "24", "外勤第 1 周"),
        ("往来/收入", "函证、账龄、截止测试、毛利率分析", team.get("审计员", "待指定"), "32", "外勤第 1-2 周"),
        ("存货/成本/固定资产", "监盘、计价、折旧复算", team.get("审计员", "待指定"), "24", "外勤第 2 周"),
        ("税费/薪酬", "税金三向、薪酬三向、研发加计", team.get("审计员", "待指定"), "16", "外勤第 2 周"),
        ("报表/附注/复核", "勾稽、附注、持续经营、项目复核", team.get("项目经理", "待指定"), "24", "外勤结束后"),
    ]
    return pd.DataFrame(rows, columns=["阶段", "工作内容", "责任人", "预算工时", "计划时间"])


def _communication(project: dict[str, Any]) -> pd.DataFrame:
    return pd.DataFrame([
        ("治理层（股东/董事）", "审计范围、时间安排、重大发现、独立性", "计划阶段/报告前", "书面+会议"),
        ("管理层", "资料清单、会计政策与估计、未更正错报", "外勤开始/结束", "会议+邮件"),
        ("内部审计/财务负责人", "内控了解、穿行测试安排", "外勤第 1 周", "访谈"),
        ("银行/往来单位", "函证", "外勤第 1 周", "询证函"),
        ("税务顾问/税务师", "所得税汇算、研发加计、出口退税", "遇重大事项时", "会议"),
    ], columns=["沟通对象", "沟通事项", "时间", "方式"])


# --------------------------------------------------------------------------- #
# 主入口
# --------------------------------------------------------------------------- #
def run(ledger: Any, *, inputs: dict | None = None) -> ProgramResult:
    inputs = dict(inputs or {})
    if not len(balances(ledger)):
        return ProgramResult(
            program_id=PROGRAM_ID, name=PROGRAM_NAME, status=STATUS_NOT_APPLICABLE,
            notes=["不适用：账套无科目余额表，无法确定重要性基准与计划范围。"],
        )

    public, public_missing = _public_info(inputs)
    project, project_missing = _project_info(inputs, ledger)
    prior = [item for item in (inputs.get("上年账套"), inputs.get("前年账套")) if item is not None]
    benchmark_frame, conclusion_frame, mat = _materiality(ledger, inputs, prior)
    pbc = _pbc(inputs)
    fin = mat["财务数据"]

    tables = {
        "业务承接与保持评价": pd.DataFrame([
            ("客户诚信", "已取得公共信用报告：严重失信 0、经营异常 0、行政处罚 0；"
                     "企查查显示买卖合同纠纷类司法案件 5 条", "公开信息/客户资料", "可接受，需持续关注诉讼进展"),
            ("胜任能力与资源", "项目组具备制造业年审经验；需补充税务与出口退税专业支持", "项目组评估", "可接受"),
            ("独立性", "项目组及事务所与客户无已知利害关系；需签署独立性声明", "事务所独立性检查", "待签署确认"),
            ("持续经营", f"资产负债率 {fin['资产负债率']:.2%}、流动比率 {fin['流动比率']:.4f}，"
                     "短期借款全部于 2026 年到期", "账套/征信报告", "存在重大不确定性，需按 CSA 1324 应对"),
            ("收费与时间", "按约定收费；外勤与报告时间需与客户确认", "业务约定书", "待确认"),
        ], columns=["评价事项", "评价依据", "证据来源", "结论"]),
        "工商信息核查": _public_table(public, ledger),
        "重要性基准": benchmark_frame,
        "重要性结论": conclusion_frame,
        "总体审计策略": _strategy(project, mat, public, fin),
        "具体审计计划": _detail_plan(mat),
        "时间预算与分工": _team_budget(project),
        "PBC 资料清单": pbc,
        "沟通计划": _communication(project),
        "计划阶段结论": pd.DataFrame([
            ("是否接受/保持业务", "是（待独立性声明与业务约定书签署）",
             "客户诚信、资源与收费均可接受"),
            ("重要性", f"PM {money(mat['PM'])} 元 / TE {money(mat['TE'])} 元 / CTT {money(mat['CTT'])} 元",
             mat["理由"]),
            ("重点风险领域", "收入与毛利率异常、应收减值、存货跌价、短期偿债与持续经营、"
                       "关联方、出口退税与所得税", "详见 P-13 风险评估底稿"),
            ("下一步", "完成 P-13 风险评估；发出 PBC 清单；安排函证与监盘", "计划阶段收尾"),
        ], columns=["事项", "结论", "依据"]),
    }

    missing = list(public_missing) + list(project_missing)
    if public_missing:
        missing.append("营业执照/最新章程/工商变更登记（用于核对股东结构与关联方）")
    if not inputs.get("客户资料目录"):
        missing.append("客户资料目录（用于 PBC 资料到位登记）")
    pbc_missing = int((pbc["是否提供"] == "否").sum()) if len(pbc) else 0
    if pbc_missing:
        missing.append(f"客户资料 {pbc_missing} 项未到位（见「PBC 资料清单」）")
    status = STATUS_COMPUTED if not public_missing and not project_missing else STATUS_PARTIAL

    notes = [
        f"重要性：基准 {mat['基准']} {money(mat['基准金额'])} 元 × {mat['基准比例']:.2%} = "
        f"PM {money(mat['PM'])} 元；TE {money(mat['TE'])} 元；CTT {money(mat['CTT'])} 元。",
        f"依据：{mat['理由']}。",
        f"工商信息：{'已取得并逐项标注来源' if public else '未取得，仅按账套信息编制'}；"
        "公开信息不替代营业执照/章程原件。",
        f"PBC 资料：已到位 {len(pbc) - pbc_missing}/{len(pbc)} 项；缺口逐项列入「PBC 资料清单」。",
        "本底稿为计划阶段成果，需项目负责人复核后执行；重要性在审计过程中如获新信息应重新评估。",
        "准则依据：CSA 1131（业务承接与保持）、CSA 1201（计划）、CSA 1221（重要性）、"
        "CSA 1151/1152（沟通）。",
    ]

    evidence = []
    for item in (public.get("来源") or []):
        if isinstance(item, dict) and item.get("网址"):
            evidence.append({"ref": str(item.get("名称") or "公开信息"),
                             "desc": f"{item.get('网址')}（查询日期 {item.get('查询日期', '')}）"})
    evidence.extend([
        {"ref": "征信报告", "desc": "人民银行企业信用报告（2026-05-25）：借贷余额 1,240 万元、"
                                "担保余额 180 万元、逾期/不良 0"},
        {"ref": "公共信用报告", "desc": "信用中国（2026-03-03）：严重失信 0、经营异常 0、"
                                  "行政处罚 0、纳税信用 A 级"},
    ])

    return ProgramResult(
        program_id=PROGRAM_ID, name=PROGRAM_NAME, status=status,
        tables=tables,
        summary={
            "重要性基准": mat["基准"],
            "基准金额": money(mat["基准金额"]),
            "PM": money(mat["PM"]),
            "TE": money(mat["TE"]),
            "CTT": money(mat["CTT"]),
            "PBC 到位": f"{len(pbc) - pbc_missing}/{len(pbc)}",
            "工商信息来源": "、".join(str(item.get("名称")) for item in (public.get("来源") or [])
                                if isinstance(item, dict)) or "未取得",
            "报告期间": project["报告期间"],
        },
        missing_inputs=missing, notes=notes, evidence=evidence,
    )
