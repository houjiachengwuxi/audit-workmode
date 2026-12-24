"""审计程序层：把「算得出」的分析结果变成「可归档、有痕迹」的审计程序底稿。

调用方式::

    from workbench.programs import list_programs, run_program, run_all
    result = run_program(ledger, "P-01", inputs={"回函登记": "回函.xlsx"})
    manifest = run_all(ledger, "06_test/运行产出/程序执行")

设计口径见 :mod:`workbench.programs.common`：缺外部证据时状态为
``needs_input`` / ``partial``，并以「待导入模板 + 缺什么」呈现，绝不填 0 冒充执行。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from workbench.programs.common import (  # noqa: F401  （对外导出）
    ProgramInputError,
    ProgramResult,
    STATUS_COMPUTED,
    STATUS_LABELS,
    STATUS_NEEDS_INPUT,
    STATUS_NOT_APPLICABLE,
    STATUS_PARTIAL,
    aux,
    aux_for_account,
    fiscal_year,
    money,
    period_end,
    read_input,
    require_columns,
    unit_name,
    vouchers,
    write_workbook,
)
from workbench.utils import safe_filename


@dataclass(frozen=True)
class ProgramSpec:
    """程序登记项：``key`` 为稳定标识，``module``/``func`` 延迟导入。"""

    key: str
    name: str
    category: str
    module: str
    func: str = "run"
    requires_input: tuple[str, ...] = ()
    acceptance: str = ""


PROGRAM_SPECS: tuple[ProgramSpec, ...] = (
    ProgramSpec("P-01", "往来函证全流程", "证据", "confirmation",
                requires_input=("回函登记",),
                acceptance="对样本 15 个往来科目生成发函清单并统计覆盖率"),
    ProgramSpec("P-02", "底稿交叉索引与存在性校验", "复核", "cross_index",
                requires_input=("底稿索引",),
                acceptance="审定表索引列非空率 ≥ 90%，引用缺失数为 0"),
    ProgramSpec("P-03", "审定表审计说明与审计结论", "判断", "conclusion",
                requires_input=("底稿索引",),
                acceptance="全部审定表说明/结论区非空且引用证据编号"),
    ProgramSpec("P-04", "分析程序归档（25 项）", "分析", "analysis_export",
                acceptance="25 项分析各输出一张可归档底稿"),
    ProgramSpec("P-05", "银行对账单核对与未达账项调节", "程序", "bank_recon",
                requires_input=("银行对账单",),
                acceptance="有对账单时输出逐笔勾对与调节表；无则明确未执行"),
    ProgramSpec("P-06", "监盘与抽盘（现金/存货/固定资产）", "程序", "count_sheet",
                requires_input=("监盘表",),
                acceptance="抽盘表含选样方法与比例；无盘点记录时明确未执行"),
    ProgramSpec("P-07", "截止测试（收入/存货双向）", "程序", "cutoff",
                requires_input=("次年账套",),
                acceptance="资产负债表日前后明细表 + 跨期判定"),
    ProgramSpec("P-08", "税金计提与申报三向核对", "程序", "tax_check",
                requires_input=("纳税申报表",),
                acceptance="账面计提/申报/实缴三向差异表"),
    ProgramSpec("P-09", "薪酬与个税三向核对", "程序", "payroll_check",
                requires_input=("工资表", "个税申报表"),
                acceptance="工资表/应付职工薪酬/个税三向差异表"),
    ProgramSpec("P-10", "特殊事项（期后/持续经营/舞弊/会计估计）", "程序", "subsequent",
                requires_input=("次年账套",),
                acceptance="期后回款可算则算；持续经营指标与舞弊测试落地"),
    ProgramSpec("P-11", "三级复核签署流转", "复核", "review_signoff",
                requires_input=("底稿索引",),
                acceptance="编制→复核→质控状态机可流转，越级被拒"),
    ProgramSpec("P-12", "计划阶段底稿（承接/重要性/策略/计划）", "计划", "planning",
                requires_input=("工商信息", "项目信息", "客户资料目录"),
                acceptance="重要性三档（PM/TE/CTT）可复算；PBC 到位率可核对"),
    ProgramSpec("P-13", "风险评估底稿（了解/内控/舞弊/风险矩阵）", "风险", "risk_assessment",
                requires_input=("上年账套", "工商信息"),
                acceptance="风险矩阵含特别风险与应对；数据与公开信息逐条可追溯"),
)

_SPEC_BY_KEY = {spec.key: spec for spec in PROGRAM_SPECS}


def list_programs() -> list[dict[str, Any]]:
    """列出全部程序（GUI/CLI 用）。"""
    return [
        {"key": s.key, "name": s.name, "category": s.category,
         "requires_input": list(s.requires_input), "acceptance": s.acceptance}
        for s in PROGRAM_SPECS
    ]


def get_spec(key: str) -> ProgramSpec:
    spec = _SPEC_BY_KEY.get(str(key).upper()) or _SPEC_BY_KEY.get(str(key))
    if spec is None:
        raise KeyError(f"未登记的程序：{key}；可选：{'、'.join(_SPEC_BY_KEY)}")
    return spec


def _load(spec: ProgramSpec) -> Callable[..., ProgramResult]:
    import importlib

    module = importlib.import_module(f"workbench.programs.{spec.module}")
    return getattr(module, spec.func)


def run_program(ledger: Any, key: str, *,
                inputs: Optional[dict[str, Any]] = None) -> ProgramResult:
    """执行单个程序。``inputs`` 的键见 ``PROGRAM_SPECS[*].requires_input``。"""
    spec = get_spec(key)
    func = _load(spec)
    return func(ledger, inputs=inputs or {})


def run_all(ledger: Any, out_dir: str | Path, *,
            inputs: Optional[dict[str, Any]] = None,
            only: Optional[list[str]] = None,
            index_map: Optional[dict[str, str]] = None,
            results_out: Optional[dict[str, ProgramResult]] = None) -> dict[str, Any]:
    """批量执行并落盘：每程序一张 xlsx + ``manifest.json``。

    ``results_out`` 可传入一个字典，函数会把每个 ``ProgramResult`` 放进去，
    供调用方继续做「写入工作底稿系统」等后处理（不必重复执行）。
    """
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    inputs = dict(inputs or {})
    index_map = dict(index_map or {})
    # 明细类程序（P-04）必须把文件落在 --out 下，避免污染工作目录
    inputs.setdefault("输出目录", str(out / "分析程序"))
    selected = [s for s in PROGRAM_SPECS
                if not only or s.key in {str(k).upper() for k in only}]
    results: list[ProgramResult] = []
    files: list[dict[str, Any]] = []
    for spec in selected:
        if spec.key in index_map:
            inputs.setdefault("_index_no", index_map[spec.key])
        try:
            result = run_program(ledger, spec.key, inputs=inputs)
        except Exception as exc:  # 单程序失败不阻断整批；错误如实入账
            result = ProgramResult(
                program_id=spec.key, name=spec.name, status=STATUS_NEEDS_INPUT,
                notes=[f"执行失败：{type(exc).__name__}: {exc}"],
                missing_inputs=["程序执行异常，需排查后重跑"],
            )
        result.program_id = spec.key
        result.name = spec.name
        result.index_no = str(inputs.get("_index_no") or "")
        path = out / f"{spec.key}_{safe_filename(spec.name)}.xlsx"
        write_workbook(result, path, unit=inputs.get("被审计单位") or "",
                       period=inputs.get("审计期间") or "")
        results.append(result)
        files.append({"program_id": spec.key, "name": spec.name, "status": result.status,
                      "path": path.name, "tables": {k: len(v) for k, v in result.tables.items()}})

    counts: dict[str, int] = {}
    for result in results:
        counts[result.status] = counts.get(result.status, 0) + 1
    if results_out is not None:
        results_out.update({result.program_id: result for result in results})
    manifest = {
        "schema": "audit-programs/1",
        "generated_at": __import__("datetime").date.today().isoformat(),
        "counts": counts,
        "status_labels": {k: STATUS_LABELS[k] for k in counts if k in STATUS_LABELS},
        "programs": [r.as_dict() for r in results],
        "files": files,
        "missing_inputs": sorted({m for r in results for m in r.missing_inputs}),
    }
    (out / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def export_input_templates(out_dir: str | Path) -> list[Path]:
    """导出外部证据的「待导入模板」（回函/对账单/监盘/申报/工资），供客户或项目组填列。"""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    import pandas as pd

    templates = {
        "回函登记表": pd.DataFrame(columns=[
            "科目编码", "单位名称", "询证函编号", "函证方式", "发函日期", "回函日期",
            "回函金额", "回函相符", "差异说明", "调节表索引号"]),
        "银行对账单": pd.DataFrame(columns=[
            "银行账户", "日期", "摘要", "收入金额", "支出金额", "银行余额"]),
        "监盘表": pd.DataFrame(columns=[
            "项目类别", "项目名称", "规格", "账面数量", "账面金额", "实盘数量",
            "实盘金额", "差异数量", "差异金额", "差异原因", "监盘人", "监盘日期"]),
        "纳税申报表": pd.DataFrame(columns=[
            "税种", "所属期", "申报销售额", "销项税额", "进项税额",
            "应纳税额", "已缴税额", "申报表索引"]),
        "工资表": pd.DataFrame(columns=[
            "所属月份", "部门", "人数", "应发工资", "个人社保", "个人公积金",
            "代扣个税", "实发工资"]),
        "个税申报表": pd.DataFrame(columns=[
            "所属月份", "申报人数", "收入合计", "应纳税所得额", "应纳个税", "已缴个税"]),
    }
    paths: list[Path] = []
    for name, frame in templates.items():
        path = out / f"待导入_{name}.xlsx"
        frame.to_excel(path, index=False)
        paths.append(path)
    return paths
