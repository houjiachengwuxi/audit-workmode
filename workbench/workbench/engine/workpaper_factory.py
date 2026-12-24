# -*- coding: utf-8 -*-
"""P2 底稿工厂：账套 → 全量底稿 → 索引 → 逐级勾稽 → 打包。

定位
----
``wp_generate`` 负责**单张**底稿的渲染与填数；本模块负责**项目级编排**：

1. 从**报表模板**（按会计制度）与科目表构建**科目全集**；
2. 逐科目选型：审定表（4 象限）+ 明细表 + 凭证抽查表 + 程序表；往来类加函证汇总；
3. 生成、索引、覆盖率检查（缺一张即列出）；
4. 逐级勾稽 B1–B6，逐条给出数字与差异；
5. 落盘打包（底稿 / 索引 / 勾稽报告 / 场景说明 / manifest）。

测试场景（**test-fixture，不是审计证据**）
------------------------------------------
``build_test_scenarios`` 可注入若干假设情形（重分类、银行未达账项、存货盘盈、
税务计提不规范），用于验证"调整 → 审定数 → 报表"的传导链。所有场景在
manifest 与场景说明中标注 ``source="test-fixture"``，**绝不冒充账套原始数据或审计发现**。

只读与可追溯
------------
* 不写账套；只写调用方指定的输出目录；
* 每张底稿记录：母版 id、源文件、账套科目、行数、告警、未填列；
* 任何缺失/不可判定都进入 ``missing`` / ``warnings`` / ``unparsed``，不静默。
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Optional

import pandas as pd

from workbench.accounting_standard import (
    detect_system_from_codes,
    load_template,
    reference_hint,
)
from workbench.engine.wp_generate import (
    NUMERIC_ROLES,
    MasterError,
    _adjustment_sums,
    _audit_values,
    _leaf_children,
    generate_workpaper,
)
from workbench.utils import safe_filename

__all__ = [
    "ProjectInfo",
    "Subject",
    "build_subjects",
    "build_test_scenarios",
    "generate_project",
    "run_checks",
]

#: 母版选择（安装库基础母版 id；按方向/损益精确指定，避免 select_master 取到账龄表）
_AUDIT = {
    ("借", False): "ecpa__通用审定表-借方",
    ("贷", False): "ecpa__通用审定表-贷方",
    ("借", True): "ecpa__通用审定表-损益借方",
    ("贷", True): "ecpa__通用审定表-损益贷方",
}
_DETAIL = {False: "ecpa__通用明细表", True: "ecpa__通用明细表-损益"}
_VOUCHER = "ecpa__模板科目凭证抽查表(分借贷方)"
_PROGRAM = "ecpa__CheckList2007"
_CONFIRM = "ecpa__函证清单及函证结果汇总表(中注协)"

#: 需函证的往来科目**白名单**（按科目编码，不再用"应收/应付"子串判定）
#: 工资/福利费/股利/债券不属于往来款项函证对象，按白名单排除。
_CONFIRM_CODES = frozenset({
    "1111",  # 应收票据
    "1121",  # 应收股利
    "1122",  # 应收利息
    "1131",  # 应收账款
    "1133",  # 其他应收款
    "1151",  # 预付账款
    "2111",  # 应付票据
    "2121",  # 应付账款
    "2131",  # 预收账款
    "2181",  # 其他应付款
})

#: 底稿表种 → 索引后缀（对齐 eCPA「科目号-表种」惯例，如 1131-1 / 1131-2）
_KIND_SUFFIX = {
    "audit": 1,
    "detail": 2,
    "voucher_test": 3,
    "program": 4,
    "confirmation": 5,
}


# ---------------------------------------------------------------------------
# 项目信息与科目全集
# ---------------------------------------------------------------------------
@dataclass
class ProjectInfo:
    """项目基本信息；未知项保持 ``None``/空串，并由下游标注"待填列"。"""

    entity: str
    report_date: str
    period_start: str
    period_end: str
    standard: str
    source_path: str
    materiality_pm: Optional[float] = None
    materiality_te: Optional[float] = None
    report_type: str = ""
    team: dict[str, str] = field(default_factory=dict)
    is_test: bool = True
    #: 凭证抽查抽样参数（可由项目组调整；缺省值与原行为一致）
    voucher_top_amount: int = 10
    voucher_sample_size: int = 20
    #: 抽样金额覆盖率下限（None=不评价；设置后低于该值标 sampling.sufficient=false）
    sampling_min_ratio: Optional[float] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Subject:
    """一个科目级审计对象（按一级科目聚合，科目表与报表项目双向可追）。"""

    seq: int
    code: str
    name: str
    direction: str
    pl: bool
    counterparty: bool
    report_item: str
    index_no: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _report_item_map(standard: str) -> tuple[dict[str, str], set[str]]:
    """一级科目 → 报表项目名；并返回损益类科目集合。"""
    template = load_template(standard)
    mapping: dict[str, str] = {}
    pl_codes: set[str] = set()
    for sheet, pl in (("balance_sheet", False), ("income_statement", True)):
        for row in (template.get(sheet) or {}).get("rows", []):
            if row.get("kind") != "item" or not row.get("name"):
                continue
            for code, _sign in row.get("accounts") or []:
                top = str(code)[:4]
                mapping.setdefault(top, row["name"])
                if pl:
                    pl_codes.add(top)
    return mapping, pl_codes


def _check_standard(ledger: Any, standard: str, *, force: bool,
                    warnings: list[str] | None) -> None:
    """制度一致性校验：**传入制度** vs **账套实测制度**（按科目编码识别）。

    参考档制度（如《企业会计制度科目》，未经真实账套实测）不会被自动检测直接命中；
    只要它是 ``reference_hint`` 的首选，就视为与账套一致——否则会把"显式选用参考档"
    误判成错配。检测函数异常/返回空时**不阻断**，只写入 ``warnings``。
    """
    if not standard:
        return
    accounts = getattr(ledger, "accounts", pd.DataFrame())
    if accounts is None or len(accounts) == 0:
        return
    codes = list(accounts["AccountCode"])
    try:
        detected = detect_system_from_codes(codes)
    except Exception as exc:  # noqa: BLE001 - 校验失败不得阻断出表
        if warnings is not None:
            warnings.append(
                f"制度一致性校验失败（{type(exc).__name__}: {exc}），"
                f"按传入制度「{standard}」继续")
        return
    if not detected:
        if warnings is not None:
            warnings.append(f"未能从科目编码识别会计制度，按传入制度「{standard}」继续")
        return
    if detected == standard:
        return

    try:
        hints = reference_hint(codes, top=1)
    except Exception:  # noqa: BLE001 - 参考档提示失败不影响判定
        hints = []
    if hints and hints[0].get("system") == standard:
        if warnings is not None:
            warnings.append(
                f"传入制度「{standard}」为参考档（未经真实账套实测），"
                f"自动识别为「{detected}」；已按传入制度生成，请人工复核")
        return

    message = (
        f"制度不一致：传入「{standard}」，账套实测「{detected}」；"
        f"建议改用「{detected}」出表（或显式传 force=True 按传入制度继续并留痕）")
    if force:
        if warnings is not None:
            warnings.append(message)
        return
    raise ValueError(message)


def build_subjects(ledger: Any, standard: str, *, force: bool = False,
                   warnings: list[str] | None = None) -> list[Subject]:
    """构建科目全集：**全部一级科目**（含零余额），并映射到报表项目。

    ``standard`` 会先与账套实测制度比对：不一致时默认抛 ``ValueError``；
    ``force=True`` 时继续生成，但把告警写入 ``warnings``（若传入）。
    """
    _check_standard(ledger, standard, force=force, warnings=warnings)
    mapping, pl_codes = _report_item_map(standard)
    accounts = getattr(ledger, "accounts", pd.DataFrame())
    if accounts is None or accounts.empty:
        return []
    subs: list[Subject] = []
    for seq, (_, row) in enumerate(
            accounts[accounts["AccountCode"].astype(str).str.len() == 4].iterrows(), start=1):
        code = str(row["AccountCode"])
        name = str(row.get("AccountName") or "")
        direction = str(row.get("Direction") or "")
        pl = code.startswith("5") or code in pl_codes
        counterparty = code in _CONFIRM_CODES
        prefix = {"1": "A", "2": "L", "3": "E", "4": "C", "5": "P"}.get(code[:1], "X")
        subs.append(Subject(
            seq=seq, code=code, name=name,
            direction="贷" if direction.startswith("贷") else "借",
            pl=pl, counterparty=counterparty,
            report_item=mapping.get(code, name),
            index_no=f"{prefix}{seq:03d}",
        ))
    return subs


# ---------------------------------------------------------------------------
# 测试场景（test-fixture）
# ---------------------------------------------------------------------------
def build_test_scenarios(ledger: Any) -> dict[str, Any]:
    """构造测试场景：调整分录 + 发现清单 + 银行余额调节表。

    所有条目 ``source="test-fixture"``；**不写入账套**，仅在内存副本上生效。
    """
    rows = [
        dict(AdjustID=1, AdjustNo="T-RCL-01", OrderNumber=1, AdjustType=1,
             AdjustReason="测试场景：应收账款贷方余额重分类至预收账款",
             ReportItemName="应收账款", KMCode="1131", KM1="应收账款", JF=50000.0, DF=0.0,
             AdjustOrNot=True),
        dict(AdjustID=2, AdjustNo="T-RCL-01", OrderNumber=2, AdjustType=1,
             AdjustReason="测试场景：应收账款贷方余额重分类至预收账款",
             ReportItemName="预收账款", KMCode="2131", KM1="预收账款", JF=0.0, DF=50000.0,
             AdjustOrNot=True),
        dict(AdjustID=3, AdjustNo="T-ADJ-01", OrderNumber=1, AdjustType=0,
             AdjustReason="测试场景：存货盘盈（待处理财产损溢）",
             ReportItemName="存货", KMCode="1243", KM1="库存商品", JF=30000.0, DF=0.0,
             AdjustOrNot=True),
        dict(AdjustID=4, AdjustNo="T-ADJ-01", OrderNumber=2, AdjustType=0,
             AdjustReason="测试场景：存货盘盈（待处理财产损溢）",
             ReportItemName="待处理财产损溢", KMCode="1911", KM1="待处理财产损溢",
             JF=0.0, DF=30000.0, AdjustOrNot=True),
        dict(AdjustID=5, AdjustNo="T-ADJ-02", OrderNumber=1, AdjustType=0,
             AdjustReason="测试场景：税务计提不规范（补提税金及附加）",
             ReportItemName="主营业务税金及附加", KMCode="5402", KM1="主营业务税金及附加",
             JF=12000.0, DF=0.0, AdjustOrNot=True),
        dict(AdjustID=6, AdjustNo="T-ADJ-02", OrderNumber=2, AdjustType=0,
             AdjustReason="测试场景：税务计提不规范（补提税金及附加）",
             ReportItemName="应交税金", KMCode="2171", KM1="应交税金",
             JF=0.0, DF=12000.0, AdjustOrNot=True),
    ]
    adjustments = pd.DataFrame(rows)

    # 银行未达账项：按"调节后相等"构造，仅用于测试表述完整性
    book = 0.0
    balances = getattr(ledger, "balances", pd.DataFrame())
    if isinstance(balances, pd.DataFrame) and not balances.empty:
        hit = balances[balances["AccountCode"].astype(str) == "1002"]
        if not hit.empty:
            book = float(hit["QMYE"].iloc[0])
    ent_received_bank_not = 85_000.0
    ent_paid_bank_not = 42_000.0
    bank_received_ent_not = 18_000.0
    bank_paid_ent_not = 6_500.0
    bank_statement = book + bank_received_ent_not - bank_paid_ent_not \
        - ent_received_bank_not + ent_paid_bank_not
    bank = {
        "book_balance": round(book, 2),
        "bank_statement_balance": round(bank_statement, 2),
        "items": [
            {"类型": "企业已收、银行未收", "金额": ent_received_bank_not},
            {"类型": "企业已付、银行未付", "金额": ent_paid_bank_not},
            {"类型": "银行已收、企业未收", "金额": bank_received_ent_not},
            {"类型": "银行已付、企业未付", "金额": bank_paid_ent_not},
        ],
        "adjusted_book": round(book + bank_received_ent_not - bank_paid_ent_not, 2),
        "adjusted_bank": round(bank_statement + ent_received_bank_not - ent_paid_bank_not, 2),
    }

    findings = [
        {"id": "T-F-01", "category": "重分类", "severity": "medium", "amount": 50000.0,
         "description": "应收账款贷方余额重分类至预收账款（测试场景）",
         "accounts": ["1131", "2131"], "source": "test-fixture"},
        {"id": "T-F-02", "category": "银行存款未达账项", "severity": "low",
         "amount": round(abs(bank["adjusted_book"] - bank["adjusted_bank"]), 2),
         "description": "4 笔未达账项，调节后余额一致（测试场景）",
         "accounts": ["1002"], "source": "test-fixture"},
        {"id": "T-F-03", "category": "存货盘盈", "severity": "medium", "amount": 30000.0,
         "description": "存货盘盈 30,000 元，待查明原因后处理（测试场景）",
         "accounts": ["1243", "1911"], "source": "test-fixture"},
        {"id": "T-F-04", "category": "税务计提不规范", "severity": "high", "amount": 12000.0,
         "description": "税金及附加少提 12,000 元，建议补提（测试场景）",
         "accounts": ["5402", "2171"], "source": "test-fixture"},
    ]
    return {"adjustments": adjustments, "findings": findings, "bank_reconciliation": bank}


def _with_adjustments(ledger: Any, adjustments: pd.DataFrame) -> Any:
    """返回带测试调整的账套副本（浅拷贝；不改源对象）。"""
    clone = ledger.model_copy(deep=False)
    clone.adjustments = adjustments
    return clone


# ---------------------------------------------------------------------------
# 生成
# ---------------------------------------------------------------------------
def _plan_for(subject: Subject) -> list[str]:
    plan = [
        _AUDIT[(subject.direction, subject.pl)],
        _DETAIL[subject.pl],
        _VOUCHER,
        _PROGRAM,
    ]
    if subject.code in _CONFIRM_CODES:
        plan.append(_CONFIRM)
    return plan


def _workpaper_no(subject: Subject, kind: str) -> str:
    """底稿编号：``科目索引号-表种``（唯一，供索引反查与底稿页眉使用）。"""
    return f"{subject.index_no}-{_KIND_SUFFIX.get(kind, 9)}"


def _suite_index() -> tuple[dict[str, dict[str, list[dict[str, Any]]]], dict[str, Any]]:
    """科目名 → 底稿类别 → 套件母版清单（用于选型留痕；无目录时返回空）。"""
    try:
        from workbench.engine.wp_catalog import load_catalog, normalize_account

        catalog = load_catalog()
    except Exception:  # pragma: no cover - 资产缺失不阻断生成
        return {}, {}
    index: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for item in catalog.get("masters") or []:
        account = item.get("account")
        if not account:
            continue
        key = normalize_account(str(account))
        index.setdefault(key, {}).setdefault(str(item["kind"]), []).append(item)
    return index, catalog


def _suite_brief(matches: Optional[list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """套件母版选型摘要：只保留可追溯字段（id / 压缩包 / 源文件）。"""
    if not matches:
        return []
    return [
        {"id": item.get("id"), "archive": item.get("archive"),
         "source": item.get("source")}
        for item in matches
    ]


def _normalize_subject(name: str) -> str:
    """按已核实别名归一科目名（如 营业费用 → 销售费用），用于套件选型匹配。"""
    try:
        from workbench.engine.wp_catalog import normalize_account

        return normalize_account(name)
    except Exception:  # pragma: no cover
        return str(name or "").strip()


def _program_pending_rows(subject: Subject,
                          team: Optional[dict[str, str]] = None) -> list[dict[str, str]]:
    """**程序清单待导入**占位行（程序库不可用时的最后兜底）。

    审计程序属专业判断，系统**不代拟**；这里只留一行醒目占位 + 表末说明，
    执行人/日期留待填列。正常情况下应使用标准程序库（方法论模板）。
    """
    return [{
        "序号": "—",
        "审计目标": subject.report_item,
        "审计程序": "【程序清单待导入】本账套未提供程序库（CheckList），系统不代拟审计程序",
        "适用与否": "待定",
        "工作底稿索引": subject.index_no,
        "执行人": str((team or {}).get("编制人") or "待填列"),
        "日期": "待填列",
        "来源": "pending-import",
    }]


def _program_rows_from_library(subject: Subject, index_no: str
                               ) -> tuple[list[dict[str, str]], str]:
    """从标准程序库生成程序行；返回 ``(rows, warning)``。"""
    from workbench.program_library import build_rows, load_library

    base = str(index_no or subject.index_no).rsplit("-", 1)[0]
    ref_index = {"audit": f"{base}-1", "detail": f"{base}-2", "voucher": f"{base}-3"}
    if subject.counterparty:
        ref_index["confirmation"] = f"{base}-5"
    try:
        rows = build_rows(subject.code, ref_index=ref_index, library=load_library(),
                          name=subject.name)
    except Exception as exc:  # noqa: BLE001 - 程序库故障不得阻断出表
        return [], f"标准程序库不可用（{type(exc).__name__}: {exc}）"
    if not rows:
        return [], "标准程序库未匹配到该科目的程序"
    return rows, ""


def _write_program_placeholder(subject: Subject, path: Path,
                               team: Optional[dict[str, str]] = None,
                               *, index_no: str = "") -> tuple[Path, int]:
    """写「程序清单待导入」的空壳程序表（不伪造程序内容）。"""
    from openpyxl import Workbook
    from openpyxl.styles import Font

    rows = _program_pending_rows(subject, team)
    wb = Workbook()
    ws = wb.active
    ws.title = "审计程序表"
    ws.cell(row=1, column=1, value=f"{subject.name}审计程序表").font = Font(bold=True, size=14)
    ws.cell(row=2, column=1, value=f"索引号：{index_no or subject.index_no}")
    ws.cell(row=4, column=1, value="序号").font = Font(bold=True)
    for col, key in enumerate(rows[0].keys(), start=1):
        ws.cell(row=4, column=col, value=key).font = Font(bold=True)
    for col, value in enumerate(rows[0].values(), start=1):
        ws.cell(row=5, column=col, value=value)
    ws.cell(row=7, column=1,
            value="说明：本账套未提供程序库，本表未填充审计程序（系统不代拟）；"
                  "请导入 CheckList/程序库后重新生成本表。")
    wb.save(path)
    # 真实程序行数为 0：占位行不算审计程序
    return path, 0


def _write_program_sheet(subject: Subject, path: Path,
                         team: Optional[dict[str, str]] = None,
                         *, index_no: str = "") -> tuple[Path, int, str, str]:
    """写程序表：优先标准程序库（方法论模板），失败才退回占位。

    返回 ``(路径, 程序行数, 来源, 告警)``；程序行不填执行人/日期/结论。
    """
    from openpyxl import Workbook
    from openpyxl.styles import Font

    from workbench.program_library import write_program_rows

    rows, warning = _program_rows_from_library(subject, index_no)
    if not rows:
        path, count = _write_program_placeholder(
            subject, path, team, index_no=index_no)
        return path, count, "pending-import", warning
    wb = Workbook()
    ws = wb.active
    ws.title = "审计程序表"
    ws.cell(row=1, column=1, value=f"{subject.name}审计程序表").font = Font(bold=True, size=14)
    ws.cell(row=2, column=1, value=f"索引号：{index_no or subject.index_no}")
    for col, key in enumerate(("序号", "审计目标", "审计程序", "适用与否",
                               "工作底稿索引", "执行人", "日期", "来源"), start=1):
        ws.cell(row=4, column=col, value=key).font = Font(bold=True)
    write_program_rows(ws, rows)
    wb.save(path)
    return path, len(rows), "standard-library", (
        "程序来自标准审计程序库（方法论模板），需项目组按风险评估裁剪并执行；"
        "执行人、日期与审计结论待填列")



def _status_of(artifact: dict[str, Any]) -> str:
    """底稿状态（由内容派生，不写死"未开始"）。"""
    kind = artifact.get("kind")
    if artifact.get("source") == "pending-import":
        return "待导入程序"
    if artifact.get("source") == "standard-library":
        return "待执行程序"
    if (artifact.get("rows") or 0) == 0:
        return "本期无发生额" if kind == "voucher_test" else "空表"
    if kind == "detail" and artifact.get("sufficient") is False:
        return "明细待补"
    return "已生成"


def _standard_decision(ledger: Any, project: ProjectInfo, force: bool) -> dict[str, Any]:
    """制度判定留痕：传入 / 实测 / 参考档首选 / 是否 force。

    ``consistent=False`` 表示"传入制度与账套实测制度不一致"（参考档场景属此类）；
    该情形下 ``coverage.complete`` 不得为 true，除非显式 ``force=True``。
    """
    accounts = getattr(ledger, "accounts", pd.DataFrame())
    codes = list(accounts["AccountCode"]) if isinstance(accounts, pd.DataFrame) and len(accounts) else []
    try:
        detected = detect_system_from_codes(codes) if codes else ""
    except Exception:  # noqa: BLE001 - 判定失败不阻断，但如实留痕
        detected = ""
    try:
        hints = reference_hint(codes, top=1) if codes else []
    except Exception:  # noqa: BLE001
        hints = []
    reference = str((hints[0] or {}).get("system") or "") if hints else ""
    consistent = bool(detected) and detected == project.standard
    note = ""
    if not consistent:
        note = (f"传入「{project.standard}」，自动识别「{detected or '未识别'}」"
                f"（参考档首选「{reference or '无'}」）；"
                + ("已 force 按传入制度继续" if force else "未 force：覆盖率不得判为完成"))
    return {
        "requested": project.standard,
        "detected": detected,
        "reference_hint": reference,
        "consistent": consistent,
        "forced": bool(force),
        "note": note,
    }


def generate_project(ledger: Any, project: ProjectInfo, out_dir: str | Path,
                     *, scenarios: bool = True,
                     max_subjects: Optional[int] = None,
                     force: bool = False,
                     programs: bool = False,
                     program_inputs: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """生成一个项目的全量底稿并落盘，返回 manifest。

    ``max_subjects`` **仅用于演练/测试抽样**（取前 N 个科目）；生产不传（None = 全量）。
    ``force`` 传给 :func:`build_subjects`：传入制度与账套实测不一致时是否继续生成。
    ``programs`` 为 True 时追加「审计程序层」：填审定表交叉索引、执行 P-01—P-11
    并把程序底稿写到 ``程序执行/``（缺外部证据的程序标注未执行，不填 0 冒充）。
    ``program_inputs`` 可传回函登记 / 银行对账单 / 监盘表 / 申报表 / 工资表 / 次年账套。
    """
    out = Path(out_dir)
    for sub in ("底稿/审定表", "底稿/明细表", "底稿/凭证抽查", "底稿/程序表",
                "底稿/函证", "索引", "勾稽", "场景"):
        (out / sub).mkdir(parents=True, exist_ok=True)

    scenario = build_test_scenarios(ledger) if scenarios else None
    work_ledger = _with_adjustments(ledger, scenario["adjustments"]) if scenario else ledger
    standard_warnings: list[str] = []
    subjects = build_subjects(work_ledger, project.standard, force=force,
                              warnings=standard_warnings)
    if max_subjects is not None:
        subjects = subjects[: max(0, int(max_subjects))]

    suite_index, suite_catalog = _suite_index()

    artifacts: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    for subject in subjects:
        suite_kinds = suite_index.get(_normalize_subject(subject.name)) or {}
        for master_id in _plan_for(subject):
            kind = _kind_of(master_id)
            workpaper_no = _workpaper_no(subject, kind)
            kind_dir = {
                "audit": "底稿/审定表", "detail": "底稿/明细表",
                "voucher_test": "底稿/凭证抽查", "program": "底稿/程序表",
                "confirmation": "底稿/函证",
            }.get(kind, "底稿")
            suite_templates = _suite_brief(suite_kinds.get(kind))
            if master_id == _PROGRAM:
                # 账套无程序库时使用标准程序库（方法论模板）；程序行不填执行结果
                path, count, source, warning = _write_program_sheet(
                    subject,
                    out / kind_dir / f"{subject.code}_{safe_filename(subject.name)}_审计程序表.xlsx",
                    project.team, index_no=workpaper_no)
                artifacts.append({
                    "subject": subject.code, "subject_name": subject.name,
                    "index_no": subject.index_no, "workpaper_no": workpaper_no,
                    "report_item": subject.report_item,
                    "master": master_id, "kind": "program",
                    "path": str(path.relative_to(out)), "rows": count,
                    "truncated": False, "source": source,
                    "warnings": [warning] if warning else [],
                    "unfilled_columns": [],
                    "pending_input_columns": ["执行人", "日期", "审计结论"],
                    "layout_gaps": [],
                    "sampling": None, "sufficient": None,
                    "suite_templates": suite_templates,
                })
                continue
            account = subject.code
            try:
                result = generate_workpaper(
                    master_id, work_ledger, account, out / kind_dir,
                    index_no=workpaper_no,
                    top_amount=project.voucher_top_amount,
                    sample_size=project.voucher_sample_size)
            except MasterError as exc:
                missing.append({"subject": subject.code, "name": subject.name,
                                "master": master_id, "reason": str(exc)})
                continue
            sampling = result.get("sampling")
            result_warnings = list(result.get("warnings") or [])
            if sampling and project.sampling_min_ratio is not None:
                ratio = sampling.get("ratio")
                sufficient = (ratio is not None
                              and float(ratio) >= float(project.sampling_min_ratio))
                sampling = {**sampling, "sufficient": sufficient,
                            "min_ratio": project.sampling_min_ratio}
                if not sufficient:
                    result_warnings.append(
                        f"抽样金额覆盖率 {ratio if ratio is not None else '无法计算'} "
                        f"低于项目下限 {project.sampling_min_ratio}，样本可能不充分")
            artifacts.append({
                "subject": subject.code, "subject_name": subject.name,
                "index_no": subject.index_no, "workpaper_no": workpaper_no,
                "report_item": subject.report_item,
                "master": master_id, "kind": result.get("kind"),
                "path": str(Path(result["path"]).relative_to(out)),
                "rows": result.get("rows"), "truncated": result.get("truncated"),
                "source": "ledger",
                "warnings": result_warnings,
                "unfilled_columns": result.get("unfilled_columns") or [],
                "pending_input_columns": result.get("pending_input_columns") or [],
                "layout_gaps": result.get("layout_gaps") or [],
                "sampling": sampling,
                "sufficient": result.get("sufficient"),
                "readback": {
                    "sheet": result.get("sheet") or "",
                    "data_first_row": result.get("data_first_row"),
                    "data_rows": result.get("data_rows") or 0,
                    "role_columns": result.get("role_columns") or {},
                },
                "suite_templates": suite_templates,
            })

    for artifact in artifacts:
        artifact["status"] = _status_of(artifact)

    # 模板契约：补公式/浅黄/结论段，再批量重算公式缓存
    from workbench.template_contract import apply_contract_for_family

    kind_family = {
        "audit": "审定表", "detail": "明细表", "voucher_test": "凭证抽查",
        "confirmation": "函证", "program": "程序表",
    }
    contract_paths: list[Path] = []
    contracts_applied = 0
    for artifact in artifacts:
        family = kind_family.get(str(artifact.get("kind") or ""))
        if not family:
            continue
        path = out / str(artifact.get("path") or "")
        try:
            applied = apply_contract_for_family(path, family)
            artifact["contract"] = {"template_id": applied.get("template_id"),
                                    "data_rows": applied.get("data_rows")}
            contracts_applied += 1
            if family in ("审定表", "明细表", "函证"):
                contract_paths.append(path)
        except Exception as exc:  # noqa: BLE001 - 单份失败不拖垮整批
            artifact.setdefault("warnings", []).append(
                f"模板契约套用失败：{type(exc).__name__}: {exc}")
    contract_recalc: dict[str, Any] = {}
    if contract_paths:
        from workbench.engine.excel_recalc import recalculate_workbooks

        try:
            contract_recalc = recalculate_workbooks(contract_paths, timeout=1200)
        except Exception as exc:  # noqa: BLE001
            contract_recalc = {"recalculated": False,
                               "failed": [{"error": f"{type(exc).__name__}: {exc}"}]}

    checks = run_checks(work_ledger, subjects, project)
    checks["B7"] = verify_artifacts(out, artifacts, work_ledger, subjects)
    checks["all_passed"] = bool(checks["all_passed"] and checks["B7"]["passed"])

    # 索引（xlsx + json）；编制/复核人取项目组，日期无来源保持"待填列"
    preparer = str((project.team or {}).get("编制人") or "待填列")
    reviewer = str((project.team or {}).get("复核人") or "待填列")
    index_rows = [
        {"底稿编号": a["workpaper_no"], "索引号": a["index_no"],
         "科目": a["subject"], "科目名称": a["subject_name"],
         "报表项目": a["report_item"], "底稿类型": a["kind"], "母版": a["master"],
         "套件母版": "、".join(str(item.get("id")) for item in a.get("suite_templates") or []),
         "文件": a["path"], "行数": a["rows"],
         "样本张数": (a.get("sampling") or {}).get("sample_vouchers"),
         "总体张数": (a.get("sampling") or {}).get("population_vouchers"),
         "金额覆盖率": (a.get("sampling") or {}).get("ratio"),
         "编制人": preparer, "编制日期": "待填列",
         "复核人": reviewer, "复核日期": "待填列", "状态": a.get("status") or "已生成"}
        for a in artifacts
    ]
    _write_index_xlsx(index_rows, out / "索引" / "底稿索引.xlsx")
    (out / "索引" / "底稿索引.json").write_text(
        json.dumps(index_rows, ensure_ascii=False, indent=2), encoding="utf-8")

    program_summary: Optional[dict[str, Any]] = None
    if programs:
        program_summary = _run_program_layer(out, work_ledger, project, index_rows,
                                             program_inputs or {})

    # 勾稽报告
    (out / "勾稽" / "逐级勾稽报告.md").write_text(
        _checks_markdown(checks), encoding="utf-8")

    if scenario:
        _write_scenarios(scenario, out / "场景" / "测试场景说明.xlsx")
        (out / "场景" / "测试场景.json").write_text(
            json.dumps({"findings": scenario["findings"],
                        "bank_reconciliation": scenario["bank_reconciliation"],
                        "adjustment_rows": len(scenario["adjustments"]),
                        "source": "test-fixture"},
                       ensure_ascii=False, indent=2), encoding="utf-8")

    decision = _standard_decision(ledger, project, force)
    coverage = _coverage(subjects, artifacts, missing,
                         standard_ok=bool(decision["consistent"] or force))

    matched_names = {
        _normalize_subject(subject.name) for subject in subjects
        if suite_index.get(_normalize_subject(subject.name))
    }
    unmatched_subjects = [
        {"subject": subject.code, "name": subject.name,
         "reason": "no_same_name_account",
         "note": "套件库无同名科目（制度或科目命名不同），仅缺对照，不影响本底稿生成"}
        for subject in subjects
        if _normalize_subject(subject.name) not in matched_names
    ]

    manifest = {
        "schema": "workpaper-project/1",
        "project": project.to_dict(),
        "generated_at": date.today().isoformat(),
        "subject_count": len(subjects),
        "artifact_count": len(artifacts),
        "coverage": coverage,
        "standard_decision": decision,
        "detail_sufficiency": {
            "sufficient": sum(1 for a in artifacts
                              if a["kind"] == "detail" and a.get("sufficient") is True),
            "insufficient": sum(1 for a in artifacts
                                if a["kind"] == "detail" and a.get("sufficient") is False),
            "empty": sum(1 for a in artifacts
                         if a["kind"] == "detail" and (a.get("rows") or 0) == 0),
        },
        "suite_library": {
            "enabled": bool(suite_catalog),
            "master_count": int(suite_catalog.get("master_count") or 0),
            "account_count": int(suite_catalog.get("account_count") or 0),
            "matched_subjects": sum(
                1 for subject in subjects if suite_index.get(_normalize_subject(subject.name))),
            "unmatched_subjects": unmatched_subjects,
            "layout_available": int((suite_catalog.get("limits") or {})
                                    .get("layout_available") or 0),
            "note": ("套件母版（.exl）仅用于科目级选型与追溯：它们没有 XML 结构与版式网格，"
                     "实际版式与填数由安装库基础母版完成。索引「套件母版」列记录可对照的成品底稿。"),
        },
        "checks": checks,
        "missing": missing,
        "standard_warnings": standard_warnings,
        "scenarios": {
            "enabled": bool(scenario),
            "source": "test-fixture" if scenario else None,
            "findings": scenario["findings"] if scenario else [],
        },
        "programs": program_summary,
        "contracts": {
            "applied": contracts_applied,
            "recalc": contract_recalc,
        },
        "artifacts": artifacts,
    }
    (out / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def _run_program_layer(out: Path, ledger: Any, project: ProjectInfo,
                       index_rows: list[dict[str, Any]],
                       program_inputs: dict[str, Any]) -> dict[str, Any]:
    """执行审计程序层：填审定表交叉索引 → 跑 P-01—P-11 → 返回汇总。"""
    from workbench.programs import run_all
    from workbench.programs.common import unit_name
    from workbench.programs.cross_index import fill_workbook_index, references_for

    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in index_rows:
        grouped.setdefault(str(row.get("科目") or ""), []).append(row)

    audit_count = 0
    filled = 0
    errors: list[str] = []
    for code, rows in grouped.items():
        refs = references_for(code, rows)
        if not refs:
            continue
        for row in rows:
            if str(row.get("底稿类型")) != "audit":
                continue
            audit_count += 1
            path = out / str(row.get("文件") or "")
            try:
                if fill_workbook_index(path, refs):
                    filled += 1
            except Exception as exc:  # 单张失败不阻断整批，原因如实入账
                errors.append(f"{row.get('底稿编号')}: {type(exc).__name__}: {exc}")

    inputs = dict(program_inputs)
    inputs.setdefault("底稿索引", str(out / "索引" / "底稿索引.json"))
    inputs.setdefault("底稿目录", str(out))
    inputs.setdefault("输出目录", str(out / "程序执行" / "分析程序"))
    inputs.setdefault("被审计单位", unit_name(ledger) or project.entity)
    inputs.setdefault("审计期间", f"{project.period_start} 至 {project.period_end}")
    manifest = run_all(ledger, out / "程序执行", inputs=inputs)
    return {
        "counts": manifest.get("counts") or {},
        "index_reference_filled": filled,
        "audit_workpapers": audit_count,
        "index_fill_errors": errors,
        "programs": [
            {"program_id": item["program_id"], "name": item["name"],
             "status": item["status"], "missing_inputs": item["missing_inputs"]}
            for item in manifest.get("programs") or []
        ],
    }


def _kind_of(master_id: str) -> str:
    if master_id in _AUDIT.values():
        return "audit"
    if master_id in _DETAIL.values():
        return "detail"
    if master_id == _VOUCHER:
        return "voucher_test"
    if master_id == _PROGRAM:
        return "program"
    if master_id == _CONFIRM:
        return "confirmation"
    return "unknown"


def _write_index_xlsx(rows: list[dict], path: Path) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "底稿索引"
    headers = list(rows[0].keys()) if rows else ["索引号"]
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for row in rows:
        ws.append([row.get(h) for h in headers])
    ws.freeze_panes = "A2"
    wb.save(path)


def _write_scenarios(scenario: dict, path: Path) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "发现清单"
    ws.append(["编号", "类别", "严重程度", "金额", "说明", "涉及科目", "来源"])
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for f in scenario["findings"]:
        ws.append([f["id"], f["category"], f["severity"], f["amount"],
                   f["description"], ",".join(f["accounts"]), f["source"]])

    bank = scenario["bank_reconciliation"]
    ws2 = wb.create_sheet("银行存款余额调节表")
    ws2.append(["项目", "金额"])
    ws2.append(["企业账面余额", bank["book_balance"]])
    for item in bank["items"]:
        ws2.append([item["类型"], item["金额"]])
    ws2.append(["调节后企业余额", bank["adjusted_book"]])
    ws2.append(["银行对账单余额", bank["bank_statement_balance"]])
    ws2.append(["调节后银行余额", bank["adjusted_bank"]])

    ws3 = wb.create_sheet("测试说明")
    ws3.append(["本文件为**测试场景**，非账套原始数据，也不是审计发现。"])
    ws3.append(["所有条目 source=test-fixture，仅用于验证调整→审定数→报表的传导链。"])
    wb.save(path)


# ---------------------------------------------------------------------------
# 勾稽
# ---------------------------------------------------------------------------
def _direction_map(ledger: Any) -> dict[str, str]:
    accounts = getattr(ledger, "accounts", pd.DataFrame())
    if accounts is None or accounts.empty:
        return {}
    return {str(c): ("贷" if str(d).startswith("贷") else "借")
            for c, d in zip(accounts["AccountCode"], accounts.get("Direction", []))}


def _balance_of(ledger: Any, code: str) -> dict[str, Any]:
    balances = getattr(ledger, "balances", pd.DataFrame())
    if balances is None or balances.empty:
        return {}
    hit = balances[balances["AccountCode"].astype(str) == code]
    return hit.iloc[0].to_dict() if not hit.empty else {}


def run_checks(ledger: Any, subjects: list[Subject], project: ProjectInfo) -> dict[str, Any]:
    """逐级勾稽 B1–B6（每条给数字与差异）。"""
    dirs = _direction_map(ledger)
    balances = getattr(ledger, "balances", pd.DataFrame())

    # ---- B1 四柱（方向感知）----
    b1_fail: list[dict[str, Any]] = []
    if isinstance(balances, pd.DataFrame) and not balances.empty:
        for _, row in balances.iterrows():
            code = str(row.get("AccountCode"))
            sign = -1.0 if dirs.get(code, "借").startswith("贷") else 1.0
            residual = (float(row.get("QCYE") or 0)
                        + sign * (float(row.get("LJJF") or 0) - float(row.get("LJDF") or 0))
                        - float(row.get("QMYE") or 0))
            if abs(residual) > 0.01:
                b1_fail.append({"code": code, "name": str(row.get("AccountName")),
                                "residual": round(residual, 2)})
    b1 = {"checked": 0 if not isinstance(balances, pd.DataFrame) else len(balances),
          "failed": len(b1_fail), "differences": b1_fail[:20], "passed": not b1_fail}

    # ---- B2 明细表期末 → 审定表期末未审 ----
    # 损益类不能用 QMYE（年结后为 0），必须比较“本期发生额”；
    # 多方向子科目（如应交税金含进项/销项）不能直接加自然方向值，先算带符号净额再归正。
    from workbench.engine.financial_statements import _period_amounts

    pl_amounts, _used_vouchers = _period_amounts(
        ledger, ["3103", "3104", "4103", "4104", "3131", "3141"])
    b2_fail: list[dict[str, Any]] = []
    for subject in subjects:
        leaves = _leaf_children(ledger, subject.code)
        sign_parent = -1.0 if subject.direction.startswith("贷") else 1.0
        if subject.pl:
            codes = [str(r.get("AccountCode")) for r in leaves] or [subject.code]
            detail_close = round(sum(float(pl_amounts.get(c, 0.0)) for c in codes), 2)
        elif leaves:
            net = 0.0
            for row in leaves:
                code = str(row.get("AccountCode"))
                sign = -1.0 if dirs.get(code, "借").startswith("贷") else 1.0
                net += sign * float(row.get("QMYE") or 0)
            detail_close = round(sign_parent * net, 2)
        else:
            detail_close = round(float(_balance_of(ledger, subject.code).get("QMYE") or 0), 2)
        values, _w = _audit_values(ledger, subject.code, subject.name,
                                   subject.direction, pl=subject.pl)
        unaudited = float(values.get("unaudited_current") if subject.pl
                          else values.get("unaudited_closing") or 0)
        diff = round(detail_close - unaudited, 2)
        if abs(diff) > 0.01:
            b2_fail.append({"code": subject.code, "name": subject.name,
                            "detail": detail_close, "audit_unaudited": round(unaudited, 2),
                            "diff": diff})
    b2 = {"checked": len(subjects), "failed": len(b2_fail),
          "differences": b2_fail[:20], "passed": not b2_fail}

    # ---- B3 审定 = 未审 ± 调整 ± 重分类 ----
    b3_fail: list[dict[str, Any]] = []
    for subject in subjects:
        values, _w = _audit_values(ledger, subject.code, subject.name,
                                   subject.direction, pl=subject.pl)
        sums = _adjustment_sums(ledger, subject.code)
        sign = -1.0 if subject.direction.startswith("贷") else 1.0
        base = float(values.get("unaudited_current") if subject.pl
                     else values.get("unaudited_closing") or 0)
        expected = base + sign * (sums["adjust_jf"] - sums["adjust_df"]) \
            + sign * (sums["reclass_jf"] - sums["reclass_df"])
        actual = float(values.get("audited_current") if subject.pl
                       else values.get("audited_closing") or 0)
        diff = round(expected - actual, 2)
        if abs(diff) > 0.01:
            b3_fail.append({"code": subject.code, "name": subject.name,
                            "expected": round(expected, 2), "actual": round(actual, 2),
                            "diff": diff})
    b3 = {"checked": len(subjects), "failed": len(b3_fail),
          "differences": b3_fail[:20], "passed": not b3_fail}

    # ---- B4 审定表合计 = 报表项目（与报表引擎交叉核对，避免循环验证）----
    b4_fail: list[dict[str, Any]] = []
    template = load_template(project.standard)
    subject_by_code = {s.code: s for s in subjects}

    def _audited(subject: Subject) -> float:
        values, _w = _audit_values(ledger, subject.code, subject.name,
                                   subject.direction, pl=subject.pl)
        return float(values.get("audited_current") if subject.pl
                     else values.get("audited_closing") or 0)

    factory_items: dict[str, float] = {}
    for sheet in ("balance_sheet", "income_statement"):
        for row in (template.get(sheet) or {}).get("rows", []):
            name = row.get("name")
            if row.get("kind") != "item" or not name or not row.get("accounts"):
                continue
            if name.startswith("其中"):
                continue          # “其中：”是备忘行，不参与合计（避免与主行双计）
            for code, sign in row["accounts"]:
                subject = subject_by_code.get(str(code)[:4])
                if subject is None:
                    continue
                factory_items[name] = round(
                    factory_items.get(name, 0.0) + sign * _audited(subject), 2)

    # 报表引擎（未审口径）＋按科目归集的调整影响 = 审定报表口径
    adjustment_effect: dict[str, float] = {}
    for sheet in ("balance_sheet", "income_statement"):
        for row in (template.get(sheet) or {}).get("rows", []):
            name = row.get("name")
            if row.get("kind") != "item" or not name or not row.get("accounts"):
                continue
            if name.startswith("其中"):
                continue
            for code, sign in row["accounts"]:
                subject = subject_by_code.get(str(code)[:4])
                if subject is None:
                    continue
                sums = _adjustment_sums(ledger, subject.code)
                sgn = -1.0 if subject.direction.startswith("贷") else 1.0
                effect = sgn * ((sums["adjust_jf"] - sums["adjust_df"])
                                + (sums["reclass_jf"] - sums["reclass_df"]))
                adjustment_effect[name] = round(
                    adjustment_effect.get(name, 0.0) + sign * effect, 2)

    try:
        from workbench.engine.financial_statements import build_financial_statements
        st = build_financial_statements(ledger, system=project.standard)
        engine_items: dict[str, float] = {}
        for frame in (st.get("balance_sheet"), st.get("income_statement")):
            if isinstance(frame, pd.DataFrame) and not frame.empty and "项目" in frame.columns:
                col = "期末余额" if "期末余额" in frame.columns else frame.columns[-1]
                for _, row in frame.iterrows():
                    engine_items[str(row["项目"]).strip()] = float(row[col] or 0)
        for name, amount in factory_items.items():
            if name not in engine_items:
                continue
            engine_audited = engine_items[name] + adjustment_effect.get(name, 0.0)
            diff = round(amount - engine_audited, 2)
            if abs(diff) > 0.01:
                b4_fail.append({"report_item": name, "factory": amount,
                                "engine_audited": round(engine_audited, 2), "diff": diff})
    except Exception as exc:  # noqa: BLE001
        b4_fail.append({"report_item": "*", "error": f"{type(exc).__name__}: {exc}"})
    b4 = {"checked": len(factory_items), "failed": len(b4_fail),
          "differences": b4_fail[:20], "passed": not b4_fail}

    # ---- B5 试算 → 三大报表 ----
    try:
        from workbench.engine.financial_statements import build_financial_statements
        st = build_financial_statements(ledger, system=project.standard)
        b5 = {"passed": bool(st["check"].get("传递")), "detail": {
            k: v for k, v in st["check"].items() if k != "传递"}}
    except Exception as exc:  # noqa: BLE001
        b5 = {"passed": False, "error": f"{type(exc).__name__}: {exc}"}

    # ---- B6 报表 ↔ 附注 ----
    b6: dict[str, Any] = {"passed": False}
    try:
        from workbench.engine.notes import NotesGenerator
        # 必须传项目制度：附注报表族取数在无 TrialBalance 时按该制度回退，
        # 否则会按自动识别制度（可能误判）取数，导致大面积"未解析"。
        doc = NotesGenerator.from_ledger(ledger, system=project.standard).render()
        notes = list(getattr(doc, "notes", []) or [])
        unresolved = [
            {"caption": getattr(n, "caption", ""), "unresolved": list(getattr(n, "unresolved", []) or [])}
            for n in notes if getattr(n, "unresolved", None)
        ]
        template_defects: list[dict[str, Any]] = []
        data_missing: list[dict[str, Any]] = []
        for item in unresolved:
            defects = [expr for expr in item["unresolved"]
                       if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*\s*\(\s*\)", str(expr).strip())]
            missing = [expr for expr in item["unresolved"] if expr not in defects]
            if defects:
                template_defects.append({"caption": item["caption"], "unresolved": defects})
            if missing:
                data_missing.append({"caption": item["caption"], "unresolved": missing})
        b6 = {
            "passed": not unresolved,
            "notes": len(notes),
            "resolved": len(notes) - len(unresolved),
            "unresolved_notes": len(unresolved),
            "unresolved_template_defects": len(template_defects),
            "unresolved_data_missing": len(data_missing),
            "template_defects": template_defects[:10],
            "data_missing": data_missing[:10],
            "unresolved": unresolved[:10],
            "template": getattr(doc, "template_id", ""),
            "reason": (f"附注存在 {len(unresolved)} 条未完全解析：模板缺陷 "
                       f"{len(template_defects)} 条、数据源缺失 {len(data_missing)} 条；"
                       "未以 0 填充，须人工核对" if unresolved else ""),
        }
    except Exception as exc:  # noqa: BLE001
        b6 = {"passed": False, "skipped": True,
              "reason": f"{type(exc).__name__}: {exc}"}

    return {"B1": b1, "B2": b2, "B3": b3, "B4": b4, "B5": b5, "B6": b6,
            "all_passed": all(x.get("passed") for x in (b1, b2, b3, b4, b5, b6))}


def _read_role_sums(artifact: dict[str, Any], out_dir: Path,
                    roles: set[str], *, absolute: bool = False) -> dict[str, float]:
    """回读一张底稿：按列角色汇总数值列（**读文件，不读内存**）。

    ``absolute=True`` 逐格取绝对值后再汇总——凭证抽查允许红字（负数）分录，
    样本金额口径是"逐行金额绝对值之和"，不能先求和再取绝对值。
    """
    from openpyxl import load_workbook

    info = artifact.get("readback") or {}
    role_columns = info.get("role_columns") or {}
    first = info.get("data_first_row")
    count = int(info.get("data_rows") or 0)
    if not role_columns or first is None:
        return {}
    path = out_dir / artifact["path"]
    wb = load_workbook(path, data_only=True)
    try:
        ws = wb[info["sheet"]] if info.get("sheet") in wb.sheetnames else wb.active
        totals = {role: 0.0 for role in roles if role in role_columns}
        for offset in range(count):
            row = int(first) + offset
            for role in totals:
                value = ws.cell(row=row, column=int(role_columns[role])).value
                if isinstance(value, (int, float)):
                    totals[role] += abs(float(value)) if absolute else float(value)
        return totals
    finally:
        wb.close()


def verify_artifacts(out_dir: str | Path, artifacts: list[dict[str, Any]],
                     ledger: Any, subjects: list[Subject]) -> dict[str, Any]:
    """**底稿回读校验（B7）**：把生成的 xlsx 读回来，与账套口径逐项比对。

    为什么必须回读：B1–B5 都在内存账套上计算，底稿写错列、写空、写错值都不会被发现
    （同源自证）。本检查按母版列角色定位单元格，重新求和后与引擎值比对。
    """
    out = Path(out_dir)
    by_code = {s.code: s for s in subjects}
    differences: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    checked = 0

    def _fail(artifact: dict[str, Any], reason: str, **extra: Any) -> None:
        differences.append({
            "workpaper_no": artifact.get("workpaper_no"),
            "path": artifact.get("path"),
            "kind": artifact.get("kind"),
            "reason": reason,
            **extra,
        })

    for artifact in artifacts:
        path = out / artifact["path"]
        if not path.is_file():  # 所有底稿（含程序表）都必须真实存在
            _fail(artifact, "文件不存在")
            continue
        kind = artifact.get("kind")
        subject = by_code.get(str(artifact.get("subject")))
        if subject is None or kind not in ("audit", "detail", "voucher_test"):
            continue

        expected, _warnings = _audit_values(
            ledger, subject.code, subject.name, subject.direction, pl=subject.pl)
        if kind == "audit":
            roles = {role for role in (artifact["readback"]["role_columns"])
                     if role in expected and role in NUMERIC_ROLES}
            sums = _read_role_sums(artifact, out, roles)
            checked += 1
            for role, value in sums.items():
                if abs(float(value) - float(expected.get(role) or 0.0)) > 0.01:
                    _fail(artifact, f"审定表列「{role}」回读不符",
                          read=round(float(value), 2),
                          expected=round(float(expected.get(role) or 0.0), 2))
            # 文件级四柱：审定 = 未审 + 方向符号 ×（调整借−贷 + 重分类借−贷）
            base_role = "unaudited_current" if subject.pl else "unaudited_closing"
            audited_role = "audited_current" if subject.pl else "audited_closing"
            if {base_role, audited_role} <= set(sums) and "adjust_debit" in sums:
                sign = -1.0 if subject.direction.startswith("贷") else 1.0
                recomputed = sums[base_role] + sign * (
                    sums.get("adjust_debit", 0.0) - sums.get("adjust_credit", 0.0)
                    + sums.get("reclass_debit", 0.0) - sums.get("reclass_credit", 0.0))
                if abs(recomputed - sums[audited_role]) > 0.01:
                    _fail(artifact, "审定表文件内四柱不成立",
                          recomputed=round(recomputed, 2),
                          audited=round(sums[audited_role], 2))
        elif kind == "detail":
            role_columns = artifact["readback"]["role_columns"]
            # 多方向子科目（如应交税金含进项/销项）：明细列是"自然方向正值"，
            # 逐行相加会双计，不能用合计比对；如实记为 skipped 而不是假装通过。
            directions = {
                str(row.get("Direction") or "") for row in _leaf_children(ledger, subject.code)
            }
            if len(directions) > 1:
                skipped.append({
                    "workpaper_no": artifact.get("workpaper_no"),
                    "kind": "detail",
                    "reason": "多方向明细科目，自然方向余额不可直接相加，合计比对不适用",
                })
                continue
            if subject.pl:
                target_role = "current_amount" if "current_amount" in role_columns else ""
                expected_value = float(expected.get("unaudited_current") or 0.0)
            else:
                target_role = ("closing_balance" if "closing_balance" in role_columns
                               else "audited_closing_detail")
                expected_value = float(expected.get("unaudited_closing") or 0.0)
            if target_role not in role_columns:
                continue
            sums = _read_role_sums(artifact, out, {target_role})
            checked += 1
            actual = float(sums.get(target_role, 0.0))
            if abs(actual - expected_value) > 0.01:
                _fail(artifact, f"明细表「{target_role}」合计与审定表未审数不符",
                      read=round(actual, 2), expected=round(expected_value, 2))
        elif kind == "voucher_test":
            sampling = artifact.get("sampling") or {}
            if not sampling or sampling.get("sample_amount") is None:
                continue
            sums = _read_role_sums(artifact, out,
                                   {"debit_amount", "credit_amount"}, absolute=True)
            checked += 1
            actual = float(sums.get("debit_amount", 0.0)) + float(sums.get("credit_amount", 0.0))
            expected_amount = float(sampling.get("sample_amount") or 0.0)
            if abs(actual - expected_amount) > 0.01:
                _fail(artifact, "凭证抽查借贷金额合计与样本金额不符",
                      read=round(actual, 2), expected=round(expected_amount, 2))

    return {
        "checked": checked,
        "failed": len(differences),
        "differences": differences[:20],
        "skipped": skipped[:10],
        "skipped_count": len(skipped),
        "passed": not differences,
    }


def _coverage(subjects: list[Subject], artifacts: list[dict], missing: list[dict],
              *, standard_ok: bool = True) -> dict:
    """覆盖率：区分"有效底稿 / 占位 / 空表 / 明细不足"，不再只按张数计数。

    历史缺陷：85 张程序表（rows=0、source=pending-import）与 52 张空凭证表
    也被计入 produced，导致 ``complete=true`` 与事实不符。
    """
    required = {"audit": 0, "detail": 0, "voucher_test": 0, "program": 0}
    produced: dict[str, int] = {}
    valid = placeholder = pending_execution = empty = insufficient = 0
    for artifact in artifacts:
        produced[artifact["kind"]] = produced.get(artifact["kind"], 0) + 1
        if artifact.get("source") == "pending-import":
            placeholder += 1
        elif artifact.get("source") == "standard-library":
            pending_execution += 1
            valid += 1
        elif (artifact.get("rows") or 0) == 0:
            empty += 1
        elif artifact.get("kind") == "detail" and artifact.get("sufficient") is False:
            insufficient += 1
            valid += 1
        else:
            valid += 1
    for subject in subjects:
        for kind in required:
            required[kind] += 1
    confirm_required = sum(1 for s in subjects if s.code in _CONFIRM_CODES)
    required_total = sum(required.values()) + confirm_required
    return {
        "subjects": len(subjects),
        "required": {**required, "confirmation": confirm_required},
        "produced": produced,
        "missing": missing,
        "valid": valid,
        "placeholder": placeholder,
        "pending_execution": pending_execution,
        "empty": empty,
        "detail_insufficient": insufficient,
        "usable_ratio": round(valid / max(1, required_total), 4),
        "standard_ok": bool(standard_ok),
        # "完成"必须同时满足：无缺失、无占位、无待执行程序、无空表、制度判定一致
        "complete": bool(not missing and placeholder == 0 and pending_execution == 0
                         and empty == 0 and standard_ok),
        "subject_coverage": round(
            len({a["subject"] for a in artifacts}) / max(1, len(subjects)), 4),
    }


def _checks_markdown(checks: dict[str, Any]) -> str:
    lines = ["# 逐级勾稽报告", "",
             f"总体：{'通过' if checks['all_passed'] else '未通过'}", ""]
    for key in ("B1", "B2", "B3", "B4", "B5", "B6", "B7"):
        item = checks[key]
        lines.append(f"## {key}")
        lines.append(f"- 通过：{item.get('passed')}")
        for field_name in ("checked", "failed", "notes", "warnings", "error", "reason"):
            if field_name in item and item[field_name] not in (None, [], ""):
                lines.append(f"- {field_name}：{item[field_name]}")
        for diff in item.get("differences", [])[:10]:
            lines.append(f"  - {diff}")
        if key == "B5" and "detail" in item:
            for name, value in item["detail"].items():
                lines.append(f"  - {name}：{value}")
        lines.append("")
    return "\n".join(lines)
