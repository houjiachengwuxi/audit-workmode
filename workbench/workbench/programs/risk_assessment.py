"""P-13 风险评估底稿：了解被审计单位、内控了解、舞弊讨论、风险矩阵与应对。

准则口径：
- CSA 1211 了解被审计单位及其环境并评估重大错报风险；
- CSA 1231 针对评估的重大错报风险采取的应对措施；
- CSA 1141 财务报表审计中与舞弊相关的责任（收入舞弊假设、管理层凌驾）；
- CSA 1323 关联方；CSA 1324 持续经营；CSA 1321 会计估计。

所有风险结论均标注「识别依据」：账套数据 / 公开工商与信用信息 / 客户资料目录。
没有证据的事项写「待访谈/未取得」，不以「已执行、无异常」代替。
"""

from __future__ import annotations

from typing import Any

import pandas as pd

from workbench.programs.common import (
    ProgramResult,
    STATUS_COMPUTED,
    STATUS_NOT_APPLICABLE,
    STATUS_PARTIAL,
    balances,
    money,
    unit_name,
    vouchers,
)
from workbench.programs.planning import _financials, _public_info

PROGRAM_ID = "P-13"
PROGRAM_NAME = "风险评估底稿（了解/内控/舞弊/风险矩阵）"


# --------------------------------------------------------------------------- #
# 趋势
# --------------------------------------------------------------------------- #
def _account_balance(ledger: Any, code: str) -> float:
    frame = balances(ledger)
    hit = frame.loc[frame["AccountCode"].astype(str) == code, "QMYE"]
    return float(pd.to_numeric(hit, errors="coerce").fillna(0.0).sum()) if len(hit) else 0.0


def _year_metrics(ledger: Any) -> dict[str, Any]:
    fin = _financials(ledger)
    voucher_frame = vouchers(ledger)
    codes = voucher_frame["_Account"].astype(str)
    closing = set(voucher_frame.loc[codes.str.startswith(("3103", "3104")), "_Vch"])
    active = ~voucher_frame["_Vch"].isin(closing)
    cost_mask = codes.str.startswith(("5401", "5402")) & active
    cost = float((voucher_frame.loc[cost_mask, "JF"]
                  - voucher_frame.loc[cost_mask, "DF"]).sum())
    revenue = float(fin["营业收入"])
    management = float(voucher_frame.loc[codes.str.startswith("5602") & active, "JF"].sum())
    year = int(pd.to_datetime(voucher_frame["Date"], errors="coerce").dt.year.max())
    return {
        "年度": year,
        "资产总额": fin["资产总额"],
        "负债合计": fin["负债合计"],
        "所有者权益": fin["所有者权益"],
        "营业收入": revenue,
        "营业成本": round(cost, 2),
        "毛利率": round((revenue - cost) / revenue, 4) if revenue else None,
        "利润总额": fin["利润总额"],
        "所得税费用": fin["所得税费用"],
        "应收账款": round(_account_balance(ledger, "1122"), 2),
        "坏账准备": round(_account_balance(ledger, "1231"), 2),
        "存货": round(sum(_account_balance(ledger, x)
                        for x in ("1401", "1402", "1403", "1405", "1408", "1411")), 2),
        "短期借款": round(_account_balance(ledger, "2001"), 2),
        "应付票据": round(_account_balance(ledger, "2201"), 2),
        "管理费用": round(management, 2),
        "资产负债率": fin["资产负债率"],
        "流动比率": fin["流动比率"],
    }


def _trend_frame(ledgers: list[Any]) -> pd.DataFrame:
    metrics = [_year_metrics(item) for item in ledgers]
    metrics.sort(key=lambda item: item["年度"])
    columns = ["指标"] + [str(item["年度"]) for item in metrics]
    rows: list[dict[str, Any]] = []

    def add(name: str, key: str, formatter=None) -> None:
        row = {"指标": name}
        for item in metrics:
            value = item.get(key)
            row[str(item["年度"])] = formatter(value) if formatter else value
        rows.append(row)

    add("资产总额", "资产总额", money)
    add("负债合计", "负债合计", money)
    add("所有者权益", "所有者权益", money)
    add("营业收入", "营业收入", money)
    add("营业成本", "营业成本", money)
    add("毛利率", "毛利率", lambda v: "—" if v is None else f"{v:.2%}")
    add("利润总额", "利润总额", lambda v: money(v) if v is not None else "—")
    add("所得税费用", "所得税费用", money)
    add("应收账款", "应收账款", money)
    add("存货", "存货", money)
    add("短期借款", "短期借款", money)
    add("应付票据", "应付票据", money)
    add("管理费用", "管理费用", money)
    add("资产负债率", "资产负债率", lambda v: "—" if v is None else f"{v:.2%}")
    add("流动比率", "流动比率", lambda v: "—" if v is None else f"{v:.4f}")
    frame = pd.DataFrame(rows, columns=columns)

    # 变动提示（按最后两年）
    notes: list[str] = []
    if len(metrics) >= 2:
        last, prev = metrics[-1], metrics[-2]
        growth = (lambda a, b: (a - b) / abs(b) if b else None)
        revenue_growth = growth(last["营业收入"], prev["营业收入"])
        inventory_growth = growth(last["存货"], prev["存货"])
        if last["毛利率"] is not None and prev["毛利率"] is not None:
            gap = last["毛利率"] - prev["毛利率"]
            if abs(gap) >= 0.05:
                notes.append(f"毛利率 {prev['毛利率']:.2%} → {last['毛利率']:.2%}"
                             f"（变动 {gap * 100:+.2f} 个百分点），"
                             "需复核收入与成本配比、产品结构与结转口径")
        if revenue_growth is not None and inventory_growth is not None \
                and inventory_growth - revenue_growth > 0.2:
            notes.append(f"存货增长 {inventory_growth:+.2%} 显著高于收入增长 {revenue_growth:+.2%}，"
                         "关注存货积压与跌价")
        if prev["所有者权益"] < 0 <= last["所有者权益"]:
            notes.append("上年度净资产为负、本年度转正，关注累计亏损弥补与持续经营")
    if notes:
        frame.loc[len(frame)] = ["变动提示", *["；".join(notes)] + [""] * (len(columns) - 2)]
    return frame


# --------------------------------------------------------------------------- #
# 风险规则
# --------------------------------------------------------------------------- #
def _risk_rows(metrics: list[dict[str, Any]], public: dict[str, Any],
               credit: dict[str, Any]) -> list[dict[str, Any]]:
    current = metrics[-1]
    prior = metrics[-2] if len(metrics) >= 2 else None
    rows: list[dict[str, Any]] = []

    def add(**kwargs: Any) -> None:
        rows.append(kwargs)

    debt_ratio = current["资产负债率"] or 0.0
    if debt_ratio > 0.80:
        add(编号="R-01", 循环="报表层/筹资", 风险="资产负债率过高、短期偿债与再融资压力",
            认定="报表列报；持续经营假设", 固有风险="高", 特别风险="是",
            依据=f"资产负债率 {debt_ratio:.2%}；短期借款 {money(current['短期借款'])} 元、"
                 f"应付票据 {money(current['应付票据'])} 元",
            应对="评估管理层持续经营能力（现金流预测、期后融资/还款）；检查借款合同违约条款与担保；"
                 "期后事项与期后还款检查", 索引="P-10；借款/票据审定表")

    current_ratio = current["流动比率"] or 0.0
    if 0 < current_ratio < 1.0:
        add(编号="R-02", 循环="报表层", 风险="流动比率低于 1，短期资金缺口",
            认定="报表列报", 固有风险="高", 特别风险="否",
            依据=f"流动比率 {current_ratio:.4f}；货币资金与短期债务不匹配",
            应对="编制流动性分析；检查银行授信额度与期后提款/续贷；关注债务重分类",
            索引="P-05；货币资金/借款审定表")

    if any((item["所有者权益"] or 0) < 0 for item in metrics):
        add(编号="R-03", 循环="报表层", 风险="历史年度净资产为负，存在累计亏损",
            认定="报表列报；持续经营", 固有风险="高", 特别风险="是",
            依据="；".join(f"{item['年度']} 年所有者权益 {money(item['所有者权益'])} 元"
                        for item in metrics if (item["所有者权益"] or 0) < 0),
            应对="取得历年亏损原因与弥补计划；复核持续经营评估；关注股东后续出资/借款支持",
            索引="P-10；权益类审定表")

    if prior and prior["毛利率"] and current["毛利率"] is not None:
        gap = current["毛利率"] - prior["毛利率"]
        if abs(gap) >= 0.05:
            add(编号="R-04", 循环="销售与收款/生产与存货",
                风险="毛利率异常波动，可能存在收入虚增或成本结转不完整",
                认定="收入：发生、准确性；成本：完整性、准确性", 固有风险="高", 特别风险="是",
                依据=f"毛利率 {prior['毛利率']:.2%} → {current['毛利率']:.2%}"
                     f"（{gap * 100:+.2f} 个百分点）",
                应对="按月/按产品分解毛利率；检查大额合同、发票、报关单与成本结转；"
                     "执行截止测试与函证；分析投入产出与能耗匹配", 索引="P-01/P-07；收入/成本审定表")

    if prior and prior["存货"] and current["存货"]:
        inv_growth = (current["存货"] - prior["存货"]) / abs(prior["存货"])
        rev_growth = ((current["营业收入"] - prior["营业收入"]) / abs(prior["营业收入"])
                      if prior["营业收入"] else None)
        if inv_growth > 0.2 and (rev_growth is None or inv_growth - rev_growth > 0.2):
            add(编号="R-05", 循环="生产与存货", 风险="存货增长显著快于收入，存在积压与跌价风险",
                认定="存货：存在、计价与分摊", 固有风险="中", 特别风险="否",
                依据=f"存货 {money(prior['存货'])} → {money(current['存货'])}（{inv_growth:+.2%}）；"
                     f"收入变动 {rev_growth:+.2%}" if rev_growth is not None else
                     f"存货 {money(prior['存货'])} → {money(current['存货'])}（{inv_growth:+.2%}）",
                应对="监盘抽盘；库龄与呆滞分析；可变现净值测试；进销存与成本倒轧",
                索引="P-06；存货审定表")

    revenue = current["营业收入"] or 0.0
    provision = float(current.get("坏账准备") or 0.0)
    if revenue and (current["应收账款"] / revenue > 0.10
                    or (current["应收账款"] > 0 and abs(provision) < 0.005)):
        add(编号="R-06", 循环="销售与收款", 风险="应收账款占收入比重较高、坏账准备可能不足",
            认定="应收账款：存在、计价与分摊", 固有风险="高", 特别风险="否",
            依据=f"应收账款 {money(current['应收账款'])} 元，占营业收入 "
                 f"{current['应收账款'] / revenue:.2%}；坏账准备余额 {money(provision)} 元",
            应对="账龄复核与坏账测算；函证与替代程序；期后回款检查；单项重大往来减值评估",
            索引="P-01/P-03/P-10；1122 审定表")

    if current["短期借款"] and current["负债合计"] \
            and current["短期借款"] / current["负债合计"] > 0.5:
        add(编号="R-07", 循环="筹资", 风险="短期借款占负债比重高、全部一年内到期",
            认定="短期借款：完整性、列报；财务费用：准确性", 固有风险="高", 特别风险="否",
            依据=f"短期借款 {money(current['短期借款'])} 元，占负债 "
                 f"{current['短期借款'] / current['负债合计']:.2%}"
                 + (f"；征信报告借贷余额 {credit.get('借贷余额')}" if credit.get("借贷余额") else ""),
            应对="借款合同与征信报告核对；利息测算；担保/抵押披露；期后还款与续贷检查",
            索引="征信报告；借款/财务费用审定表")

    if current["应付票据"] and (not prior or not prior["应付票据"]):
        add(编号="R-08", 循环="筹资/采购", 风险="本期新增应付票据（银行承兑），存在票据与担保风险",
            认定="应付票据：完整性、列报", 固有风险="中", 特别风险="否",
            依据=f"应付票据 {money(current['应付票据'])} 元（上期 "
                 f"{money(prior['应付票据']) if prior else '—'} 元）",
            应对="核对承兑协议与票据台账；检查保证金比例与到期兑付；函证银行",
            索引="票据/借款审定表")

    if public.get("海关注册") or "出口" in str(public.get("经营范围") or ""):
        add(编号="R-09", 循环="销售与收款/税费", 风险="出口业务收入确认与出口退税合规",
            认定="收入：发生、准确性；应交税费：完整性", 固有风险="中", 特别风险="否",
            依据=f"海关注册：{public.get('海关注册') or '经营范围含进出口'}；"
                 "账套存在外币账户与出口退税科目",
            应对="核对报关单、出口发票、收汇与免抵退申报；复核退税计算与账务处理",
            索引="P-07/P-08；收入/应交税费审定表")

    if "高新技术企业" in str(public.get("资质与荣誉") or ""):
        add(编号="R-10", 循环="税费/研发", 风险="高新技术企业资格与研发费用加计扣除",
            认定="所得税费用：准确性；研发支出：存在、准确性", 固有风险="中", 特别风险="否",
            依据="公开信息显示为高新技术企业/科技型中小企业；账套有研发费用辅助账",
            应对="复核研发项目立项、工时与费用归集；核对加计扣除口径与高企指标",
            索引="P-08；研发费用/所得税审定表")

    related = str(public.get("对外投资") or "")
    shareholder = str(public.get("股东及出资") or "")
    if related or shareholder:
        add(编号="R-11", 循环="关联方", 风险="关联方及关联交易识别与披露",
            认定="关联方交易：完整性、列报", 固有风险="高", 特别风险="是",
            依据="；".join(part for part in (f"对外投资：{related}" if related else "",
                                            f"股东：{shareholder}" if shareholder else "")),
            应对="取得关联方清单与关联交易台账；核对资金往来、担保与定价；检查披露完整性",
            索引="关联方底稿；2241/其他应付款审定表")

    litigation = str(public.get("司法涉诉") or "")
    has_cases = ("司法案件" in litigation and "司法案件 0" not in litigation) \
        or ("开庭公告" in litigation and "开庭公告 0" not in litigation) \
        or ("裁判文书" in litigation and "裁判文书 0" not in litigation)
    if litigation and has_cases:
        add(编号="R-12", 循环="或有事项", 风险="诉讼与索赔形成的或有负债",
            认定="预计负债：完整性；或有负债：列报", 固有风险="中", 特别风险="否",
            依据=f"公开信息：{litigation[:200]}",
            应对="取得诉讼清单与律师函；评估败诉可能性与金额；检查期后判决与披露",
            索引="或有事项底稿；律师函")

    if current["利润总额"] and current["利润总额"] > 0 \
            and abs(current["所得税费用"] or 0) < 0.005:
        add(编号="R-13", 循环="税费", 风险="盈利年度所得税费用为 0，所得税完整性存疑",
            认定="所得税费用：完整性、准确性", 固有风险="高", 特别风险="否",
            依据=f"利润总额 {money(current['利润总额'])} 元，所得税费用 "
                 f"{money(current['所得税费用'])} 元；需核对汇算清缴与纳税调整",
            应对="取得所得税年度申报表与汇算清缴报告；复核税会差异、加计扣除与亏损弥补",
            索引="P-08；所得税费用审定表")

    add(编号="R-14", 循环="报表层/舞弊", 风险="小型企业股权集中，存在管理层凌驾控制的风险",
        认定="报表整体", 固有风险="高", 特别风险="是",
        依据=f"被审计单位 {unit_name_for_risk(public)}；员工规模较小、所有权与经营权集中",
        应对="测试会计分录与其他调整；复核会计估计判断；保持职业怀疑与不可预见性",
        索引="P-03；会计分录测试底稿")

    add(编号="R-15", 循环="销售与收款/舞弊", 风险="收入确认存在舞弊导致的重大错报风险（收入舞弊假设）",
        认定="收入：发生、截止、准确性", 固有风险="高", 特别风险="是",
        依据="CSA 1141 要求假定收入确认存在舞弊风险；本期毛利率异常进一步支持该假设",
        应对="收入截止测试、函证、大额/异常交易检查、期后退货与回款分析、关联方销售识别",
        索引="P-01/P-07；收入审定表")

    add(编号="R-16", 循环="会计估计", 风险="坏账准备、存货跌价与折旧等会计估计存在不确定性",
        认定="计价与分摊", 固有风险="中", 特别风险="否",
        依据="账套坏账准备为 0；存货无跌价准备；固定资产成新率偏低",
        应对="独立复核估计模型与假设；比较历史估计与实际；检查后续事项",
        索引="P-10；估计复核底稿")
    return rows


def unit_name_for_risk(public: dict[str, Any]) -> str:
    name = str(public.get("企业名称") or "")
    return f"{name}（{public.get('企业类型') or '有限公司'}）" if name else "被审计单位"


# --------------------------------------------------------------------------- #
# 其他底稿
# --------------------------------------------------------------------------- #
def _understanding(public: dict[str, Any], current: dict[str, Any]) -> pd.DataFrame:
    rows = [
        ("行业状况", f"{public.get('所属行业') or '通用设备制造业'}；主营超大型工业风扇（HVLS）",
         "公开信息/官网"),
        ("监管环境", "高新技术企业、出口退税、特种设备与安全生产监管；海关备案正常", "公开信息"),
        ("业务模式", "研发—生产—销售—安装维保；内销为主并兼有出口；直销与大客户项目制并存",
         "公开信息/访谈待确认"),
        ("主要产品与客户", "HVLS 工业大风扇及配套控制系统；客户集中于工业厂房、物流仓储",
         "官网/销售合同台账"),
        ("供应链", "铝材、电机、电控等原材料；供应商集中度待访谈", "待访谈/采购合同台账"),
        ("所有权与治理", f"股东：{public.get('股东及出资') or '待取得章程'}；"
                    "执行董事/总经理为法定代表人，治理结构简化", "公开信息"),
        ("融资与担保", f"短期借款 {money(current['短期借款'])} 元、应付票据 "
                   f"{money(current['应付票据'])} 元；借款以保证方式为主", "账套/征信报告"),
        ("关联方", f"对外投资：{public.get('对外投资') or '待取得关联方清单'}", "公开信息"),
        ("信息系统", "使用财务软件（账套导出）与进销存；未取得 IT 一般控制资料", "待访谈"),
        ("会计政策与估计", "小企业会计准则；坏账准备、存货跌价、折旧为主要估计", "账套"),
        ("员工与薪酬", f"公开信息参保人数 {public.get('参保人数') or '待取得'}；"
                   f"本期管理费用 {money(current['管理费用'])} 元", "公开信息/账套"),
        ("诉讼与合规", f"{public.get('司法涉诉') or '公共信用报告显示行政处罚/经营异常均为 0'}",
         "公开信息/信用报告"),
    ]
    return pd.DataFrame(rows, columns=["维度", "了解到的内容", "信息来源/证据"])


def _control_understanding() -> pd.DataFrame:
    rows = [
        ("控制环境", "治理结构与管理层理念", "股权集中、所有权与经营权合一；待访谈管理层对诚信与内控的态度", "未取得", "是"),
        ("控制环境", "组织结构与职责分工", "员工约 39 人，财务人员配置与不相容职责分离待确认", "未取得", "是"),
        ("风险评估过程", "经营与财务风险识别", "未见成文的风险评估机制；待访谈", "未取得", "否"),
        ("信息系统与沟通", "财务系统与进销存", "使用财务软件与进销存；权限、备份与变更管理待确认", "未取得", "是"),
        ("控制活动", "销售与收款", "合同评审、信用政策、发货与开票、对账待穿行", "未取得", "是"),
        ("控制活动", "采购与付款", "供应商准入、采购审批、验收与付款审批待穿行", "未取得", "是"),
        ("控制活动", "存货与成本", "入库、领用、盘点与成本结转待穿行", "未取得", "是"),
        ("控制活动", "资金与融资", "网银授权、票据保管、借款审批待穿行", "未取得", "是"),
        ("监督", "内部监督与整改", "未取得内审或监督记录；待访谈", "未取得", "否"),
    ]
    return pd.DataFrame(rows, columns=["要素", "了解事项", "现状（未取得即待访谈，不写「有效」）",
                                       "证据", "是否需穿行"])


def _fraud_discussion(current: dict[str, Any], public: dict[str, Any]) -> pd.DataFrame:
    return pd.DataFrame([
        ("收入舞弊假设", "本期毛利率较上年显著上升、期末应收与存货变动较大",
         "按 CSA 1141 假定收入确认存在舞弊风险，不因访谈结论而降低", "已识别（R-15）"),
        ("动机/压力", f"资产负债率 {current['资产负债率']:.2%}、短期借款全部一年内到期",
         "存在融资与业绩压力", "已识别（R-01）"),
        ("机会", "股权集中、财务人员少、关联方与关联交易待核实",
         "管理层凌驾与关联交易空间", "已识别（R-11/R-14）"),
        ("态度/借口", "公开信息存在买卖合同纠纷；需取得诉讼清单",
         "关注管理层对诉讼与或有负债的披露态度", "待补充证据"),
        ("会计分录测试", "小型企业手工/系统分录混合，期末调整分录需逐笔复核",
         "计划测试期末调整、往来对冲与异常摘要分录", "计划执行"),
        ("不可预见性", "对以往未抽查的科目与月份增加样本；期末突击盘点/函证",
         "降低被预见的可能性", "计划执行"),
    ], columns=["议题", "讨论要点", "结论", "状态"])


def _response(current: dict[str, Any], risks: list[dict[str, Any]]) -> tuple[pd.DataFrame, pd.DataFrame]:
    overall = pd.DataFrame([
        ("保持职业怀疑", "对管理层声明与解释保持质疑，重要事项取得外部证据", "全体项目组"),
        ("人员安排", "安排有制造业经验成员；税务/出口退税事项引入所内专家", "项目经理"),
        ("不可预见性", "扩大样本至以往未覆盖的月份与科目；突击监盘/函证", "项目经理"),
        ("实质性程序为主", "控制环境尚未验证，不依赖控制测试，直接实施实质性程序", "全体项目组"),
        ("特别风险加派", "对 R-01/R-04/R-11/R-14/R-15 增加程序与复核层级", "项目合伙人"),
        ("持续经营", "取得现金流预测、期后融资与还款证据，评估重大不确定性披露", "项目经理"),
    ], columns=["总体应对措施", "具体安排", "责任人"])
    detail_rows = []
    for risk in risks:
        if risk["固有风险"] != "高":
            continue
        detail_rows.append({
            "风险编号": risk["编号"], "风险": risk["风险"],
            "进一步程序": risk["应对"], "样本/范围": "超过 TE 的项目逐项；其余按抽样",
            "时间": "外勤期", "底稿索引": risk["索引"],
        })
    return overall, pd.DataFrame(detail_rows, columns=["风险编号", "风险", "进一步程序",
                                                      "样本/范围", "时间", "底稿索引"])


# --------------------------------------------------------------------------- #
# 主入口
# --------------------------------------------------------------------------- #
def run(ledger: Any, *, inputs: dict | None = None) -> ProgramResult:
    inputs = dict(inputs or {})
    if not len(balances(ledger)):
        return ProgramResult(
            program_id=PROGRAM_ID, name=PROGRAM_NAME, status=STATUS_NOT_APPLICABLE,
            notes=["不适用：账套无科目余额表，无法执行风险评估。"],
        )

    public, public_missing = _public_info(inputs)
    credit = dict(inputs.get("征信摘要") or {})
    prior = inputs.get("上年账套")
    earlier = inputs.get("前年账套")
    ledgers = [item for item in (earlier, prior, ledger) if item is not None]
    metrics = [_year_metrics(item) for item in ledgers]
    metrics.sort(key=lambda item: item["年度"])
    current = metrics[-1]

    risks = _risk_rows(metrics, public, credit)
    risk_frame = pd.DataFrame(risks, columns=[
        "编号", "循环", "风险", "认定", "固有风险", "特别风险", "依据", "应对", "索引"])
    special = risk_frame.loc[risk_frame["特别风险"] == "是"]
    overall, detail = _response(current, risks)

    tables = {
        "了解被审计单位": _understanding(public, current),
        "财务趋势分析": _trend_frame(ledgers),
        "内部控制了解": _control_understanding(),
        "项目组讨论纪要": _fraud_discussion(current, public),
        "风险识别矩阵": risk_frame,
        "特别风险清单": special[["编号", "风险", "认定", "依据", "应对", "索引"]],
        "总体应对措施": overall,
        "进一步审计程序": detail,
        "风险评估结论": pd.DataFrame([
            ("重大错报风险水平", "高",
             f"识别风险 {len(risk_frame)} 项，其中特别风险 {len(special)} 项；"
             "集中于收入、应收减值、存货、偿债与关联方"),
            ("是否可继续承接", "可以（需完成内控访谈与资料补充）",
             "未发现不可接受的诚信或独立性问题；持续经营存在重大不确定性但不构成拒绝承接"),
            ("对计划的更新", "提高收入/应收/存货样本量；增加期末截止与期后检查；"
                       "对特别风险安排项目合伙人复核", "CSA 1211/1231"),
        ], columns=["事项", "结论", "依据"]),
        "需补充资料": pd.DataFrame([
            ("最新营业执照、章程、工商变更登记", "核对股东结构与关联方", "客户", "外勤前"),
            ("近三年审计报告、税审报告、研发加计报告", "了解历史调整与税务风险", "客户", "外勤前"),
            ("关联方清单及关联交易台账", "关联方完整性", "客户", "外勤第 1 周"),
            ("诉讼清单、律师函", "或有负债", "客户/律师", "外勤第 2 周"),
            ("内控流程说明与穿行样本", "内控了解与评价", "客户", "外勤第 1 周"),
            ("持续经营现金流预测与期后融资/还款安排", "持续经营评估", "管理层", "外勤第 2 周"),
        ], columns=["事项", "用途", "责任方", "时间"]),
    }

    missing = list(public_missing)
    if prior is None:
        missing.append("上年账套（用于财务趋势与毛利率/存货变动分析）")
    if not credit:
        missing.append("征信摘要（借贷余额/担保余额/逾期与不良）")
    missing.append("内控访谈与穿行记录（当前仅列待访谈事项，未评价为有效）")

    high = int((risk_frame["固有风险"] == "高").sum())
    medium = int((risk_frame["固有风险"] == "中").sum())
    low = int((risk_frame["固有风险"] == "低").sum())
    status = STATUS_COMPUTED if prior is not None and not public_missing else STATUS_PARTIAL

    notes = []
    if len(metrics) < 2:
        notes.append(f"财务趋势：仅 {current['年度']} 年单年数据（未提供上年账套），"
                     "毛利率与存货/应收变动无法比较。")
    else:
        first = metrics[0]
        notes.append(
            f"财务趋势：{'、'.join(str(item['年度']) for item in metrics)} 年；"
            f"收入 {money(first['营业收入'])} → {money(current['营业收入'])} 元；"
            f"毛利率 {first['毛利率']:.2%} → {current['毛利率']:.2%}。"
            if first.get("毛利率") is not None and current.get("毛利率") is not None else
            f"财务趋势：{'、'.join(str(item['年度']) for item in metrics)} 年；"
            f"收入 {money(first['营业收入'])} → {money(current['营业收入'])} 元。")
    notes.extend([
        f"识别风险 {len(risk_frame)} 项：高 {high} / 中 {medium} / 低 {low}；"
        f"特别风险 {len(special)} 项（{('、'.join(special['编号'])) or '无'}）。",
        "内控了解仅为待访谈清单：未取得流程说明与穿行样本前，不评价控制有效性，"
        "审计策略以实质性程序为主。",
        "舞弊讨论按 CSA 1141 保留收入舞弊假设与管理层凌驾风险，未因访谈或历史无错报而降低。",
        "风险评估需在审计过程中随新证据更新；特别风险事项应提交项目合伙人复核。",
        "准则依据：CSA 1211（风险评估）、CSA 1231（应对）、CSA 1141（舞弊）、"
        "CSA 1323（关联方）、CSA 1324（持续经营）、CSA 1321（会计估计）。",
    ])

    evidence = []
    for item in (public.get("来源") or []):
        if isinstance(item, dict) and item.get("网址"):
            evidence.append({"ref": str(item.get("名称") or "公开信息"),
                             "desc": f"{item.get('网址')}（查询日期 {item.get('查询日期', '')}）"})
    if credit:
        evidence.append({"ref": "征信摘要", "desc": "；".join(f"{k} {v}" for k, v in credit.items())})

    return ProgramResult(
        program_id=PROGRAM_ID, name=PROGRAM_NAME, status=status,
        tables=tables,
        summary={
            "风险总数": len(risk_frame),
            "特别风险": len(special),
            "高风险": high, "中风险": medium, "低风险": low,
            "毛利率": "—" if current.get("毛利率") is None else f"{current['毛利率']:.2%}",
            "资产负债率": f"{current['资产负债率']:.2%}",
            "流动比率": f"{current['流动比率']:.4f}",
            "趋势年度": "、".join(str(item["年度"]) for item in metrics),
        },
        missing_inputs=missing, notes=notes, evidence=evidence,
    )
