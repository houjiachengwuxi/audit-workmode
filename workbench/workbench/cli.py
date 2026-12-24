# -*- coding: utf-8 -*-
"""命令行入口：工作流（``run``/``resume``/``status``）+ 复刻功能命令。

复刻功能命令（对齐 eCPA 查证系统与底稿系统）：
- ``import``    多厂商账套导入（识别厂商 → 四层映射 → 规范化数据集）
- ``query``     帐表查询（科目余额表 / 明细账 / 辅助账 / 凭证查询 / 快速报表）
- ``notes``     附注自动生成（550 附注节点 + 取数 DSL 渲染）
- ``workpaper`` 底稿列出与 Excel 导出

checkpoint 默认落 ``03_workbench/checkpoints.db``，可经 ``--db`` 覆盖。
"""

import argparse
import json
from pathlib import Path
from uuid import uuid4

from langgraph.types import Command

from workbench.graph.state import new_state
from workbench.graph.workflow import (
    build_graph,
    default_checkpoint_db,
    open_checkpointer,
)


def build_parser() -> argparse.ArgumentParser:
    """构建 CLI 参数解析器。"""
    parser = argparse.ArgumentParser(
        prog="workbench",
        description="年审智能工作台：eCPA 逆向引擎 + LangGraph 编排的自动年审长任务",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # run：端到端运行审计工作流
    run_parser = subparsers.add_parser(
        "run", help="端到端运行审计工作流（--docs 可先摄取客户资料）")
    run_parser.add_argument(
        "--source",
        required=True,
        help="账套来源：紧凑 JSONL 数据集目录，或 .ecpa/.eadt/.mdb 账套库路径",
    )
    run_parser.add_argument("--thread-id", help="checkpoint thread_id（默认自动生成）")
    run_parser.add_argument("--db", help="checkpoint SQLite 路径")
    run_parser.add_argument("--project-id", default="default", help="项目 ID")
    run_parser.add_argument(
        "--docs",
        metavar="DIR",
        help="客户资料目录：运行前执行资料摄取并写入证据库（失败只记录，不中断工作流）",
    )
    run_parser.add_argument(
        "--customer-vouchers",
        metavar="FILE",
        help="客户最新凭证清单（xlsx/xls/csv）：用于账套新鲜度检查；缺省在账套目录自动发现",
    )

    # resume：从最近 checkpoint 断点续跑
    resume_parser = subparsers.add_parser("resume", help="从最近 checkpoint 断点续跑")
    resume_parser.add_argument("--thread-id", required=True, help="要续跑的 checkpoint thread_id")
    resume_parser.add_argument("--db", help="checkpoint SQLite 路径")
    resume_parser.add_argument(
        "--feedback",
        help="人工反馈（JSON，如 '{\"approved\": true}'）；用于恢复 human_review interrupt。"
             "注意：PowerShell 会吞掉参数中的双引号，Windows 下建议改用 --feedback-file",
    )
    resume_parser.add_argument(
        "--feedback-file",
        help="人工反馈 JSON **文件**路径（推荐；避免 PowerShell 对双引号的吞并，如 feedback.json）",
    )

    # status：查询 checkpoint 状态
    status_parser = subparsers.add_parser("status", help="查询工作流 checkpoint 状态")
    status_parser.add_argument("--thread-id", required=True, help="要查询的 checkpoint thread_id")
    status_parser.add_argument("--db", help="checkpoint SQLite 路径")

    # import：多厂商账套导入
    imp = subparsers.add_parser("import", help="把账套导入为规范化数据集（多厂商）")
    imp.add_argument("--source", required=True, help="账套来源（.ecpa/.eadt/.mdb/.dbf/.xlsx/国标XML/目录）")
    imp.add_argument("--out", required=True, help="输出目录（规范化 jsonl + 导入报告）")
    imp.add_argument("--vendor", help="强制指定厂商接口 code（缺省自动识别）")
    imp.add_argument("--password", help="库密码（.eadt 等带厂商密码的账套）")
    imp.add_argument("--no-fallback", action="store_true",
                     help="加密 .eDat 不自动改读同账套可读副本（严格模式：缺口令即报错）")

    # query：帐表查询
    qry = subparsers.add_parser("query", help="帐表查询（余额表/明细账/辅助账/凭证/快速报表）")
    qry.add_argument("--source", required=True, help="账套来源")
    qry.add_argument(
        "--type",
        required=True,
        choices=["balance", "subsidiary", "auxiliary", "voucher", "quick"],
        help="查询类型：balance 科目余额表 / subsidiary 明细账 / auxiliary 辅助账 / "
             "voucher 凭证查询 / quick 快速报表",
    )
    qry.add_argument("--account", help="科目（subsidiary/voucher 用；支持前缀）")
    qry.add_argument("--kind", help="辅助账维度（auxiliary）或快速报表种类（quick）")
    qry.add_argument("--item", help="辅助账对象（auxiliary）")
    qry.add_argument("--period", type=int, default=12, help="期间（默认 12）")
    qry.add_argument("--period-from", type=int, default=1, help="明细账起始期间")
    qry.add_argument("--period-to", type=int, default=12, help="明细账截止期间")
    qry.add_argument("--voucher-no", help="凭证号过滤")
    qry.add_argument("--summary-kw", help="摘要关键字过滤")
    qry.add_argument("--limit", type=int, default=2000, help="凭证查询返回上限")
    qry.add_argument("--out", help="导出目录（缺省仅打印摘要）")
    qry.add_argument("--name", default="query", help="导出文件名（不含扩展名）")
    qry.add_argument("--formats", default="csv", help="导出格式，逗号分隔（csv,xlsx）")

    # notes：附注自动生成
    nts = subparsers.add_parser("notes", help="附注自动生成（取数 DSL 渲染）")
    nts.add_argument("--source", required=True, help="账套来源")
    nts.add_argument("--template", help="附注模板 id（缺省选节点最多的模板）")
    nts.add_argument("--out", required=True, help="输出目录")
    nts.add_argument("--format", choices=["md", "json", "both"], default="both", help="输出格式")
    nts.add_argument("--adjusted", action="store_true", help="报表取数改用审定口径")

    # workpaper：底稿列出/导出
    wpp = subparsers.add_parser("workpaper", help="底稿列出与 Excel 导出")
    wpp.add_argument("--source", required=True, help="账套来源")
    wpp.add_argument("--list", action="store_true", dest="wp_list", help="仅列出底稿清单")
    wpp.add_argument("--export-one", metavar="ID_OR_NAME", help="导出单张底稿（ID 或名称）")
    wpp.add_argument("--export-all", metavar="OUT_DIR", help="批量导出全部底稿到目录")
    wpp.add_argument("--out", help="单张导出的输出目录")
    wpp.add_argument("--limit", type=int, help="批量导出上限（调试用）")
    wpp.add_argument("--format", default="xlsx", help="导出格式（xlsx/csv）")
    wpp.add_argument("--import-reviews", metavar="EXPORT_DIR",
                     help="把导出件 Excel 中填写的签署/结论回灌到本地状态库（只写状态文件）")
    wpp.add_argument("--force", action="store_true",
                     help="兼容旧调用保留；已复核记录的改写/降级始终拒绝，不提供例外")
    wpp.add_argument("--dry-run", action="store_true", help="回灌试运行：只计算不落盘")
    wpp.add_argument("--gate", action="store_true",
                     help="批量导出后执行目录门禁（xlsx 非空/无错误值），失败返回非零")

    # gate：可执行质量门禁（交付前硬拦截）
    gate = subparsers.add_parser("gate", help="质量门禁：报表/底稿/OCR/分页/隔离")
    gate.add_argument("--source", required=True, help="账套来源")
    gate.add_argument("--workpaper", help="全科目底稿工作簿路径（.xlsx）")
    gate.add_argument("--ocr-dir", help="OCR/抽取文本目录")
    gate.add_argument("--edit-store", help="底稿编制状态 JSON 路径")
    gate.add_argument("--expected-subjects", type=int, default=27, help="期望科目数")
    gate.add_argument("--expected-sheets", type=int, default=59, help="期望工作表数")
    gate.add_argument("--min-ocr", type=int, default=1, help="最低非空 OCR 文本数")
    gate.add_argument("--min-edits", type=int, default=1, help="最低底稿编制记录数")
    gate.add_argument("--require-prefix", help="所有输入/输出路径必须位于该目录下")
    gate.add_argument("--rule-pack", default="workbench/rules/recon_rules.json",
                      help="勾稽规则包路径（默认对内置规则包执行元数据门禁）")
    gate.add_argument("--no-rule-metadata", action="store_true",
                      help="跳过规则元数据门禁（version/owner/assertions/data_requirements）")
    gate.add_argument("--recon", action="store_true",
                      help="运行全量勾稽并执行覆盖门禁（未执行/出错不得计为通过）")
    gate.add_argument("--deliverables-json",
                      help="交付物清单 JSON（主体 + documents），执行交付一致性门禁")
    gate.add_argument("--json", action="store_true", help="输出 JSON")

    # master：安装库基础母版（Yourneed）——列出/渲染版式/从零生成底稿
    mst = subparsers.add_parser(
        "master", help="安装库基础母版：列出 / 渲染版式 / 从零生成底稿")
    mst.add_argument("--list", action="store_true", dest="master_list", help="列出基础母版")
    mst.add_argument("--kind", help="按类别过滤：audit/detail/voucher_test/confirmation/program/other")
    mst.add_argument("--render", metavar="MASTER_ID", help="只渲染版式（不填数据）")
    mst.add_argument("--generate", metavar="MASTER_ID", help="从账套数据生成底稿")
    mst.add_argument("--source", help="账套来源（--generate 必填）")
    mst.add_argument("--account", default="", help="科目代码/名称；程序表填审计项目名")
    mst.add_argument("--index-no", help="覆盖索引号")
    mst.add_argument("--limit", type=int,
                     help="数据行上限（缺省=完整生成并自动扩展母版；仅抽样时使用）")
    mst.add_argument("--out", default="导出/基础母版", help="输出目录")

    # suite：套件科目母版目录（629 个成品底稿）——按科目/类别检索、账套覆盖矩阵
    sup = subparsers.add_parser(
        "suite", help="套件科目母版目录：按科目检索 / 账套覆盖率矩阵")
    sup.add_argument("--list", action="store_true", dest="suite_list", help="列出套件母版")
    sup.add_argument("--kind", help="按类别过滤（audit/detail/voucher_test/confirmation/program/…）")
    sup.add_argument("--suite", help="按套件包过滤（如 ★2017小企业(VIP)模板★）")
    sup.add_argument("--archive", help="按压缩包过滤（如 小企业准则底稿1.zip）")
    sup.add_argument("--account", help="按科目名精确检索（如 商誉）")
    sup.add_argument("--keyword", help="按名称/科目关键词模糊检索")
    sup.add_argument("--coverage", action="store_true", help="输出账套的科目×底稿类型覆盖矩阵")
    sup.add_argument("--source", help="账套来源（--coverage 必填）")
    sup.add_argument("--json", action="store_true", help="以 JSON 输出")
    sup.add_argument("--out", help="把覆盖矩阵写入 JSON 文件")

    # interfaces：独立接口厂商注册表（122 个 .def.xml 解码后的取数定义）
    itf = subparsers.add_parser(
        "interfaces", help="独立接口厂商注册表：列出厂商 / 查某厂商的取数定义（科目·凭证·余额）")
    itf.add_argument("--list", action="store_true", dest="itf_list", help="列出全部厂商")
    itf.add_argument("--vendor", help="按名称/路径关键词过滤厂商（如 用友、金蝶K3）")
    itf.add_argument("--role", help="只看某用途的取数定义（如 科目表 SQL / 凭证分录 SQL / 年初余额 SQL）")
    itf.add_argument("--json", action="store_true", help="以 JSON 输出")
    itf.add_argument("--source", help="从指定独立接口安装目录重新扫描（缺省读随包注册表）")
    itf.add_argument("--find", help="按软件名查「厂商接口手册」（如 用友 / 金蝶）")
    itf.add_argument("--md", help="与 --find 联用：把命中条目导出为 Markdown 手册")

    # llm：LLM 接入配置（查看/写入/连通自检）
    llm = subparsers.add_parser("llm", help="LLM 接入配置：查看 / 写入密钥 / 连通自检")
    llm.add_argument("--show", action="store_true", help="显示当前配置（密钥掩码）")
    llm.add_argument("--key", help="写入 API 密钥（写入 .env，不回显）")
    llm.add_argument("--base-url", help="OpenAI 兼容端点（如 https://api.deepseek.com）")
    llm.add_argument("--model", help="模型名（如 deepseek-chat）")
    llm.add_argument("--test", action="store_true", help="发一次最小请求验证连通性")

    # systems：列出会计制度注册表（含「是否经真实账套实测」档位标注）
    sysp = subparsers.add_parser("systems", help="列出已登记的会计制度（标注是否经真实账套实测）")
    sysp.add_argument("--tier", choices=["verified", "reference"], help="只列某一档")
    sysp.add_argument("--json", action="store_true", help="以 JSON 输出")

    # program：审计程序层（P-01—P-11）：列出 / 单个执行 / 批量归档 / 导出待导入模板
    prg = subparsers.add_parser(
        "program", help="审计程序层：函证/交叉索引/结论/分析归档/银行/监盘/截止/税金/薪酬/特殊事项/复核流转")
    prg.add_argument("--list", action="store_true", dest="program_list", help="列出已登记程序")
    prg.add_argument("--run", metavar="PROGRAM_ID", help="执行单个程序（如 P-01）")
    prg.add_argument("--all", action="store_true", dest="program_all", help="批量执行全部程序")
    prg.add_argument("--source", help="账套来源（--run/--all 必填）")
    prg.add_argument("--out", default="projects/06_test/运行产出/程序执行", help="程序底稿输出目录")
    prg.add_argument("--index", help="底稿索引 JSON（P-02/P-03/P-11 用）")
    prg.add_argument("--workpaper-dir", help="底稿包根目录（P-03 用）")
    prg.add_argument("--replies", help="回函登记表（xlsx/csv，P-01 用）")
    prg.add_argument("--statement", help="银行对账单（xlsx/csv，P-05 用）")
    prg.add_argument("--count-sheet", help="监盘表（xlsx/csv，P-06 用）")
    prg.add_argument("--tax-return", help="纳税申报表（xlsx/csv，P-08 用）")
    prg.add_argument("--payroll", help="工资表（xlsx/csv，P-09 用）")
    prg.add_argument("--tax-detail", help="个税申报表（xlsx/csv，P-09 用）")
    prg.add_argument("--next-year", help="次年账套（P-07/P-10 用）")
    prg.add_argument("--templates", action="store_true", help="导出外部证据待导入模板")
    prg.add_argument("--write-workpapers", action="store_true",
                     help="把 P-12/P-13 结果写入工作底稿系统（生成层，不写账套）")
    prg.add_argument("--json", action="store_true", help="以 JSON 输出")

    # team：多 Agent 团队会诊
    tm = subparsers.add_parser("team", help="多 Agent 团队会诊（5 角色 + 汇总）")
    tm.add_argument("--source", required=True, help="账套来源")
    tm.add_argument("--question", default="请指出本期最需要关注的重大错报风险与应对程序。")
    tm.add_argument("--out", help="结果 JSON 输出路径（可选）")
    tm.add_argument("--no-synthesis", action="store_true", help="跳过项目经理汇总")

    # kb：知识库维护
    kbp = subparsers.add_parser("kb", help="知识库维护：list/add/remove/rebuild/search/stats")
    kbp.add_argument("action", choices=["list", "add", "remove", "rebuild", "search", "stats"])
    kbp.add_argument("--id", help="来源 ID（add/remove/rebuild 用）")
    kbp.add_argument("--name", help="来源名称（add 用）")
    kbp.add_argument("--path", help="来源目录或文件（add 用）")
    kbp.add_argument("--query", help="检索词（search 用）")
    kbp.add_argument("--top", type=int, default=5, help="检索返回条数")
    kbp.add_argument("--scope", choices=["all", "kb", "rules"], default="all", help="检索范围")

    # ecpa-re：eCPA 逆向解析成果（自检 / 字段码 / 公式规范化）
    erp = subparsers.add_parser(
        "ecpa-re", help="eCPA 逆向解析成果：verify（自检）/ codes（字段码）/ normalize（公式规范化）")
    erp.add_argument("action", nargs="?", default="verify",
                     choices=["verify", "codes", "normalize"], help="缺省 verify")
    erp.add_argument("target", nargs="?", help="normalize 的输入文件（缺省读 stdin）")
    erp.add_argument("--category", help="codes 按分类过滤")
    erp.add_argument("--q", help="codes 按码/描述关键词过滤")
    erp.add_argument("--only-missing", action="store_true", dest="only_missing",
                     help="codes 只看未实现且非内建的码")
    erp.add_argument("--json", action="store_true", help="以 JSON 输出")

    # pipeline：可配置流水线（list/show/validate 只读；run 真实执行；runs/run-status 查记录）
    plp = subparsers.add_parser(
        "pipeline",
        help="可配置流水线：list/show/validate（定义）/ run/runs/run-status（执行与记录）")
    plp_sub = plp.add_subparsers(dest="pipeline_action", required=True)
    plp_sub.add_parser("list", help="列出内置与用户流水线（id/名称/步骤数/来源）")
    plp_show = plp_sub.add_parser("show", help="输出流水线定义的 JSON")
    plp_show.add_argument("id", help="流水线 id")
    plp_valid = plp_sub.add_parser("validate", help="只校验定义是否合法，不执行")
    plp_valid.add_argument("id", help="流水线 id")
    plp_run = plp_sub.add_parser(
        "run", help="执行流水线（真实 LLM；--mock 为占位结果，不得作为正式交付）")
    plp_run.add_argument("id", help="流水线 id")
    plp_run.add_argument("--args-json", help="业务参数 JSON（如 '{\"project\":\"P1\"}'）")
    plp_run.add_argument("--injection-json", help="注入键 JSON（如 '{\"pipeline_state\":{}}'）")
    plp_run.add_argument("--mock", action="store_true",
                         help="强制 MOCK 模式（不触网，结果不可采信，退出码 3）")
    plp_run.add_argument("--json", action="store_true", help="以 JSON 输出执行结果")
    plp_runs = plp_sub.add_parser("runs", help="列出已落盘的执行记录（按开始时间倒序）")
    plp_runs.add_argument("--limit", type=int, default=20, help="最多显示条数（默认 20）")
    plp_stat = plp_sub.add_parser("run-status", help="输出单次执行记录的 JSON")
    plp_stat.add_argument("run_id", help="执行记录 run_id")
    plp_replay = plp_sub.add_parser(
        "replay", help="按历史快照与参数重放执行记录（--mock 为占位结果，不得作为正式交付）")
    plp_replay.add_argument("run_id", help="要重放的执行记录 run_id")
    plp_replay.add_argument("--mock", action="store_true",
                            help="强制 MOCK 模式（不触网，结果不可采信，退出码 3）")
    plp_replay.add_argument("--json", action="store_true", help="以 JSON 输出重放结果")


    return parser


#: 用户可读的加载类异常（给非 IT 用户友好提示，而非抛裸栈）。
#: 按**类名**匹配，避免 CLI 顶部引入各适配器模块（其中部分含惰性重依赖）。
_USER_FACING_ERRORS = (
    "UnsupportedInputError", "DataSchemaError", "EadtReadError", "XlsxUnsupportedError",
    "OcrUnavailableError", "FileNotFoundError", "PermissionError", "IsADirectoryError",
)


def _explain(exc: BaseException) -> str:
    """把异常转成用户可读的一行提示（含类型名，便于排查指引对照）。"""
    return f"{type(exc).__name__}: {exc}"


# ---------------------------------------------------------------------------
# 进度输出
# ---------------------------------------------------------------------------
def _print_update(node: str, update: object) -> None:
    """打印单个节点的进度行。"""
    phase = ""
    if isinstance(update, dict):
        phase = str(update.get("phase", "")) or _summarize(update)
    print(f"[{node}] {phase or 'done'}")


def _summarize(update: dict) -> str:
    """从状态增量里挑一两个关键指标做简述。"""
    for key in ("report_blocked", "findings", "workpapers", "ledger_meta"):
        if key in update:
            value = update[key]
            if isinstance(value, (list, dict)):
                return f"{key}: {len(value)}"
            return f"{key}: {value}"
    return ""


def _stream(graph, graph_input, config, label: str) -> None:
    """流式执行并打印进度（含 interrupt 提示）。"""
    for chunk in graph.stream(graph_input, config, stream_mode="updates"):
        for node, update in chunk.items():
            if node == "__interrupt__":
                print(f"[interrupt] {update}")
                continue
            _print_update(node, update)
    print(f"[{label}] 流执行结束")


def _print_state_summary(values: dict, next_nodes: tuple) -> None:
    """打印状态摘要（供 run / status 复用）。"""
    history = values.get("node_history") or []
    print("  phase        :", values.get("phase"))
    print("  node_history :", " -> ".join(history))
    print("  next         :", next_nodes or "（已结束）")
    print("  findings     :", len(values.get("findings") or []))
    print("  report_blocked:", values.get("report_blocked"))
    draft = values.get("report_draft") or ""
    print("  report_draft :", f"{len(draft)} 字符" if draft else "（未生成）")
    if values.get("human_feedback"):
        print("  human_feedback:", values.get("human_feedback"))


# ---------------------------------------------------------------------------
# 子命令
# ---------------------------------------------------------------------------
def _ingest_docs(docs_dir: str, source: str) -> None:
    """``run --docs``：把客户资料目录摄取进证据库（逐份记录，不中断工作流）。

    先复用 :func:`docs_ingest.ingest_directory` 批量抽取（得到失败/跳过清单），
    再把成功抽取的文档写入 :class:`doc_evidence.DocStore`（``--docs`` 的产物位置）。
    证据库根由 ``WORKBENCH_OUT_DIR`` / ``WORKBENCH_DATA_DIR`` 控制。
    """
    from workbench.doc_evidence import DocStore
    from workbench.docs_ingest import ingest_directory

    try:
        extracted = ingest_directory(docs_dir)
    except Exception as exc:  # noqa: BLE001 - 资料摄取失败不阻断审计工作流
        print(f"[run] 资料摄取失败：{type(exc).__name__}: {exc}")
        return

    store = DocStore(source)
    success = 0
    failures: list[str] = [
        f"{Path(item['path']).name}：{item['error_type']}: {item['message']}"
        for item in extracted.get("errors") or []
    ]
    for doc in extracted.get("documents") or []:
        if doc.error:
            failures.append(f"{Path(doc.path).name}：{doc.error}")
            continue
        try:
            store.ingest(doc.path, extract_facts=False)
            success += 1
        except Exception as exc:  # noqa: BLE001 - 单份失败只记录
            failures.append(f"{Path(doc.path).name}：{type(exc).__name__}: {exc}")

    skipped = len(extracted.get("skipped_unsupported") or [])
    print(
        f"[run] 资料摄取：摄取成功 {success} / 失败 {len(failures)} / 跳过 {skipped}"
        f"（证据库：{store.root}）"
    )
    for line in failures[:10]:
        print(f"      - {line}")
    if len(failures) > 10:
        print(f"      …等 {len(failures)} 条失败（完整清单见 docs_ingest 批量结果）")


def cmd_run(args: argparse.Namespace) -> int:
    """端到端运行审计工作流。"""
    thread_id = args.thread_id or uuid4().hex
    config = {"configurable": {"thread_id": thread_id}}
    print(f"[run] source={args.source} thread_id={thread_id}")
    if getattr(args, "docs", None):
        _ingest_docs(args.docs, args.source)
    if getattr(args, "customer_vouchers", None):
        from workbench.engine.recon.freshness import attach_customer_vouchers
        from workbench.graph.nodes import runtime as _runtime

        ledger = _runtime.load_ledger(args.source)
        if attach_customer_vouchers(ledger, args.customer_vouchers, auto=False):
            print(f"[run] 客户凭证清单已挂载：{args.customer_vouchers}")
        else:
            print(f"[run] 客户凭证清单读取失败（继续运行，新鲜度检查将标未执行）："
                  f"{args.customer_vouchers}")
    try:
        with open_checkpointer(args.db) as saver:
            graph = build_graph(saver)
            initial = new_state(args.source, args.project_id, thread_id)
            _stream(graph, initial, config, "run")
            snapshot = graph.get_state(config)
    except Exception as exc:  # noqa: BLE001 - 仅对"用户可读"的加载类异常给出友好提示
        if type(exc).__name__ in _USER_FACING_ERRORS:
            print(
                f"[run] 账套加载/读取失败 —— {_explain(exc)}\n"
                "        请对照《使用说明书》（docs/user-manual.md）『常见问题排查』小节处理。"
            )
            return 1
        raise  # 其余异常保留原始栈，便于定位（不掩盖真实缺陷）
    print("=" * 60)
    _print_state_summary(snapshot.values, snapshot.next)
    return 0


def _load_feedback(args: argparse.Namespace) -> tuple[bool, object, int]:
    """读取人工反馈（文件优先于命令行）。返回 ``(是否提供, 解析结果, 退出码)``。"""
    text = ""
    if getattr(args, "feedback_file", None):
        path = Path(args.feedback_file)
        try:
            text = path.read_text(encoding="utf-8-sig")
        except OSError as exc:
            print(f"[resume] 反馈文件读取失败：{_explain(exc)}")
            return True, None, 2
    elif args.feedback:
        text = args.feedback
    if not text.strip():
        return False, None, 0
    try:
        return True, json.loads(text), 0
    except ValueError as exc:
        print(
            "[resume] 人工反馈不是合法 JSON："
            f"{_explain(exc)}\n"
            "        提示：Windows PowerShell 会吞掉命令行参数里的英文双引号，"
            "请改用 --feedback-file feedback.json（文件内容示例："
            '{"approved": true, "note": "已复核"}）'
        )
        return True, None, 2


def cmd_resume(args: argparse.Namespace) -> int:
    """从 checkpoint 断点续跑。"""
    config = {"configurable": {"thread_id": args.thread_id}}
    provided, payload, code = _load_feedback(args)
    if code:
        return code
    with open_checkpointer(args.db) as saver:
        graph = build_graph(saver)
        snapshot = graph.get_state(config)
        if not snapshot.values:
            print(f"[resume] 未找到 thread_id={args.thread_id} 的 checkpoint")
            return 1
        if not snapshot.next:
            print(f"[resume] thread_id={args.thread_id} 已执行完毕，无需续跑")
            _print_state_summary(snapshot.values, snapshot.next)
            return 0

        graph_input = Command(resume=payload) if provided else None
        if not provided:
            print("[resume] 未提供人工反馈，按静态断点续跑（遇动态 interrupt 将再次暂停）")
        _stream(graph, graph_input, config, "resume")
        snapshot = graph.get_state(config)
    print("=" * 60)
    _print_state_summary(snapshot.values, snapshot.next)
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    """打印 checkpoint 当前状态。"""
    config = {"configurable": {"thread_id": args.thread_id}}
    with open_checkpointer(args.db) as saver:
        graph = build_graph(saver)
        snapshot = graph.get_state(config)
    if not snapshot.values:
        print(f"[status] 未找到 thread_id={args.thread_id} 的 checkpoint")
        return 1
    print(f"[status] db={Path(args.db) if args.db else default_checkpoint_db()}")
    _print_state_summary(snapshot.values, snapshot.next)
    return 0


# ---------------------------------------------------------------------------
# 复刻功能命令（import / query / notes / workpaper）
# ---------------------------------------------------------------------------
def _load(source: str, *, password: str | None = None):
    """统一账套加载（多入口自动分派）。"""
    from workbench.data.loader import load_auto

    return load_auto(source, db_password=password)


def cmd_import(args: argparse.Namespace) -> int:
    """多厂商账套导入：识别厂商 → 读取 → 四层映射 → 规范化数据集。"""
    from workbench.data.vendor import UnsupportedVendorError, import_account_set

    print(f"[import] source={args.source} out={args.out}")
    try:
        result = import_account_set(
            args.source,
            vendor=args.vendor,
            out_dir=args.out,
            password=args.password,
            allow_fallback=not getattr(args, "no_fallback", False),
        )
    except UnsupportedVendorError as exc:
        print(f"[import] 该账套暂不支持导入 —— {_explain(exc)}")
        return 1
    print(f"  识别厂商 : {getattr(result, 'vendor_name', None) or getattr(result, 'vendor', '-')}")
    print(f"  读取器   : {getattr(result, 'reader', '-')}")
    print(f"  输出目录 : {args.out}")
    prov = getattr(result, "provenance", None) or {}
    if prov:
        print(f"  取数留痕 : 单位={prov.get('interface_unit') or '-'} "
              f"年度={prov.get('interface_year') or '-'} "
              f"行业={prov.get('interface_industry') or '-'} "
              f"版本={prov.get('interface_version') or '-'}")
        if prov.get("fallback_from"):
            print(f"  自动降级 : {prov['fallback_from']}（{prov.get('fallback_reason', '')}）")
    coding = getattr(result, "coding_system", None) or {}
    if coding:
        print(f"  编码体系 : {coding.get('system_id', '-')} "
              f"（置信度 {coding.get('confidence', 0):.2f}）"
              + (f"；建议模板：{'/'.join(coding.get('template_advice') or [])}"
                 if coding.get("template_advice") else ""))
    unmapped = getattr(result, "unmapped", None) or []
    print(f"  未映射项 : {len(unmapped)}")
    for item in list(unmapped)[:10]:
        print(f"    - {item}")
    return 0


def cmd_query(args: argparse.Namespace) -> int:
    """帐表查询：按类型分派到 LedgerQuery。"""
    from workbench.engine.query import LedgerQuery, QueryError

    ledger = _load(args.source)
    q = LedgerQuery.from_ledger(ledger)
    try:
        if args.type == "balance":
            frame = q.account_balance_sheet(period=args.period)
        elif args.type == "subsidiary":
            if not args.account:
                print("[query] subsidiary 查询需要 --account")
                return 2
            frame = q.subsidiary_ledger(args.account, args.period_from, args.period_to)
        elif args.type == "auxiliary":
            if not args.kind:
                print("[query] auxiliary 查询需要 --kind（如 客户/供应商/员工/部门/项目）")
                return 2
            frame = q.auxiliary_ledger(args.kind, args.item, args.period)
        elif args.type == "voucher":
            frame = q.voucher_query(
                period=args.period if args.period != 12 else None,
                account=args.account,
                voucher_no=args.voucher_no,
                summary_kw=args.summary_kw,
                limit=args.limit,
            )
        elif args.type == "quick":
            frame = q.quick_report(args.kind or "level1", args.period)
        else:  # pragma: no cover - argparse choices 已限定
            print(f"[query] 未知查询类型：{args.type}")
            return 2
    except QueryError as exc:
        print(f"[query] 查询失败 —— {_explain(exc)}")
        return 1

    attrs = getattr(frame, "attrs", {}) or {}
    print(f"[query] type={args.type} 行数={len(frame)}")
    for k, v in attrs.items():
        print(f"  {k}: {v}")
    if args.out:
        formats = tuple(s.strip() for s in args.formats.split(",") if s.strip())
        info = q.export(frame, args.out, args.name, formats=formats)
        print(f"  导出: {info}")
    elif len(frame):
        with_ = None
        try:
            import pandas as pd  # noqa: F401

            with_ = True
        except Exception:  # pragma: no cover
            with_ = False
        if with_:
            # 只打印前若干行，避免刷屏
            print(frame.head(20).to_string(index=False, max_colwidth=24))
    return 0


def cmd_notes(args: argparse.Namespace) -> int:
    """附注自动生成。"""
    from workbench.engine.notes import NotesGenerator, NotesTemplateError

    ledger = _load(args.source)
    try:
        gen = NotesGenerator.from_ledger(ledger, use_adjusted=args.adjusted)
        doc = gen.render(args.template)
    except NotesTemplateError as exc:
        print(f"[notes] 模板不可用 —— {_explain(exc)}")
        return 1

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stem = f"notes-{doc.template_id}"
    written: list[str] = []
    if args.format in ("md", "both"):
        p = out / f"{stem}.md"
        p.write_text(doc.to_markdown(), encoding="utf-8")
        written.append(str(p))
    if args.format in ("json", "both"):
        p = out / f"{stem}.json"
        p.write_text(json.dumps(doc.to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")
        written.append(str(p))

    print(f"[notes] 模板={doc.template_id} 节点={len(doc.notes)} "
          f"取数成功={doc.total_placeholders} 未解析={doc.unresolved_count}")
    for w in doc.warnings:
        print(f"  ⚠️ {w}")
    for p in written:
        print(f"  -> {p}")
    return 0


def cmd_gate(args: argparse.Namespace) -> int:
    """可执行质量门禁：任一项失败返回非零退出码，供交付前/CICD 拦截。"""
    from workbench.quality_gates import run_gates

    results = run_gates(
        source=args.source,
        workpaper=args.workpaper,
        ocr_dir=args.ocr_dir,
        edit_store=args.edit_store,
        expected_subjects=args.expected_subjects,
        expected_sheets=args.expected_sheets,
        min_ocr=args.min_ocr,
        min_edits=args.min_edits,
        require_prefix=args.require_prefix,
        rule_pack=None if args.no_rule_metadata else args.rule_pack,
        recon=args.recon,
        deliverables_json=args.deliverables_json,
    )
    passed = sum(1 for r in results if r.passed)
    warned = sum(1 for r in results if not r.passed and r.severity == "WARN")
    failed = len(results) - passed - warned
    if args.json:
        print(json.dumps({
            "passed": passed, "failed": failed, "warned": warned,
            "all_passed": failed == 0,
            "results": [r.to_dict() for r in results],
        }, ensure_ascii=False, indent=2, default=str))
    else:
        print(f"[gate] {len(results)} 项；PASS {passed}；WARN {warned}；FAIL {failed}")
        for r in results:
            mark = "✔" if r.passed else ("⚠" if r.severity == "WARN" else "✘")
            print(f"  {mark} {r.gate_id} {r.name}：{r.detail}")
        if failed:
            print("[gate] 结论：FAIL —— 交付被拦截，请先修复上述 BLOCKER。")
        elif warned:
            print("[gate] 结论：PASS（含 WARN）—— 允许交付，但请复核上述提示项。")
        else:
            print("[gate] 结论：PASS —— 允许交付。")
    return 0 if failed == 0 else 1


def cmd_workpaper(args: argparse.Namespace) -> int:
    """底稿列出 / 导出。"""
    from workbench.engine.workpaper_export import WorkpaperExporter, WorkpaperExportError

    ledger = _load(args.source)

    if args.import_reviews:
        from workbench.engine.review_import import ReviewImportError, import_reviews

        try:
            result = import_reviews(
                args.import_reviews, ledger=ledger, force=args.force, dry_run=args.dry_run
            )
        except ReviewImportError as exc:
            print(f"[workpaper] 回灌失败 —— {_explain(exc)}")
            return 1
        counts = result["counts"]
        print(
            f"[workpaper] 回灌{'（试运行）' if result['dry_run'] else ''}："
            f"文件 {result['files']} 导入 {counts['imported']} / 未变 {counts['unchanged']} / "
            f"拒绝 {counts['rejected']} / 跳过 {counts['skipped']}"
        )
        for item in result["items"]:
            if item["action"] in ("rejected", "skipped") and item["reason"]:
                print(f"  · {item['workbook']}（{item['idx'] or '未定位'}）：{item['reason']}")
        print(f"  状态文件：{result['store']}")
        return 0

    try:
        exporter = WorkpaperExporter.from_ledger(ledger)
    except WorkpaperExportError as exc:
        print(f"[workpaper] 初始化失败 —— {_explain(exc)}")
        return 1

    if args.wp_list or not (args.export_one or args.export_all):
        frame = exporter.list_workpapers()
        reason = str((getattr(frame, "attrs", {}) or {}).get("reason") or "")
        shown = min(30, len(frame))
        print(f"[workpaper] 底稿共 {len(frame)} 张（本次显示前 {shown} 张；"
              f"导出用 --export-all，查看单张用 --export-one <ID或名称>）")
        if reason:
            print(f"  说明：{reason}")
        elif len(frame) and "来源" in frame.columns:
            sources = [str(v) for v in frame["来源"].dropna().unique()]
            print(f"  数据来源：{'、'.join(sources)}")
            if "本地状态库" in sources:
                print("  说明：该入口无底稿注册表，已回落到本地「底稿编制」状态库")
        print(frame.head(30).to_string(index=False, max_colwidth=28))
        if not args.wp_list:
            print("  提示：用 --export-one <ID或名称> 或 --export-all <目录> 导出")
        return 0

    if args.export_one:
        out_dir = Path(args.out or ".")
        try:
            path = exporter.export_one(args.export_one, out_dir, fmt=args.format)
        except WorkpaperExportError as exc:
            print(f"[workpaper] 导出失败 —— {_explain(exc)}")
            return 1
        print(f"[workpaper] 已导出：{path}")
        return 0

    info = exporter.export_all(args.export_all, fmt=args.format, limit=args.limit, index=True)
    print(f"[workpaper] 批量导出完成：{info}")
    if args.gate:
        from workbench.quality_gates import gate_export_dir

        gate = gate_export_dir(Path(args.export_all))
        print(f"[gate] {gate.gate_id} {gate.name}：{gate.detail}")
        if not gate.passed:
            print("[gate] 结论：FAIL —— 导出目录未通过门禁。")
            return 1
        print("[gate] 结论：PASS。")
    return 0


def cmd_llm(args: argparse.Namespace) -> int:
    """LLM 接入配置：查看 / 写入 / 连通自检。"""
    from workbench.llm_config import (
        LlmConfigError,
        read_settings,
        save_settings,
        test_connection,
    )

    wrote = False
    if args.key is not None or args.base_url is not None or args.model is not None:
        try:
            path = save_settings(api_key=args.key, base_url=args.base_url, model=args.model)
        except LlmConfigError as exc:
            print(f"[llm] 写入失败 —— {exc}")
            return 1
        print(f"[llm] 已写入配置：{path}")
        if args.key is not None:
            print("      密钥已保存（不回显）。")
        wrote = True

    s = read_settings()
    if args.show or wrote or not args.test:
        print("[llm] 当前配置：")
        for k, v in s.as_dict().items():
            print(f"  {k}: {v}")
        print(f"  模式  : {'真实推理' if s.has_key else 'MOCK（占位，结果不可采信）'}")

    if args.test:
        ok, msg = test_connection()
        print(f"[llm] 连通自检：{'✓ 通过' if ok else '✗ 失败'}")
        print(f"      {msg}")
        return 0 if ok else 1
    return 0


def cmd_systems(args: argparse.Namespace) -> int:
    """列出会计制度注册表（含「是否经真实账套实测」的档位标注）。

    ``verified`` = 有真实账套实测（参与自动识别）；``reference`` = 材料齐备但**未实测**
    （由 eCPA 模板库转译，可显式选用、**不参与自动识别**）。
    """
    import json

    from workbench.accounting_standard import list_systems

    rows = list_systems(args.tier)
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0

    verified = sum(1 for r in rows if r["tier"] == "verified")
    print(f"[systems] 已登记 {len(rows)} 套会计制度；其中经真实账套实测 **{verified}** 套，"
          f"其余 {len(rows) - verified} 套为 eCPA 模板库转译（未实测）")
    for r in sorted(rows, key=lambda x: (x["tier"] != "verified",
                                         x["itrade_id"] if x["itrade_id"] is not None else -1)):
        mark = "✔ 已实测" if r["verified"] else "· 未实测"
        itrade = "—" if r["itrade_id"] is None else f"itrade={r['itrade_id']}"
        assets = "/".join([
            "报表模板" if r["has_statement_template"] else "无报表模板",
            "方向表" if r["has_direction_table"] else "无方向表",
        ])
        print(f"  {mark}  {r['system']}  【{itrade}，{assets}】")
    print()
    print("  说明：自动识别只使用「已实测」档；选其他制度出表请在代码中显式指定 "
          "system=\"<制度名>\"（build_financial_statements / export_financial_statements）。")
    print("        参考档模板未经真实账套验证，出表后必须人工复核；"
          "完整覆盖矩阵见 docs/accounting-standards-coverage.md。")
    return 0


def cmd_master(args: argparse.Namespace) -> int:
    """安装库基础母版：列出 / 渲染版式 / 从零生成底稿。"""
    from pathlib import Path

    from workbench.engine.wp_generate import (
        MasterError,
        generate_workpaper,
        list_masters,
        load_master,
        render_master,
    )

    if args.master_list or (not args.render and not args.generate):
        items = list_masters(args.kind)
        print(f"[master] 安装库基础母版 {len(items)} 个（源：wp_templates/base）")
        for item in items:
            print(f"  {item['id']:<52} {item['kind']:<14} 方向={item.get('direction') or '—'} "
                  f"列={item.get('columns')} 合并={item.get('merges')}")
        return 0

    out = Path(args.out)
    try:
        if args.render:
            master = load_master(args.render)
            path = render_master(master, out / f"{args.render}.xlsx")
            print(f"[master] 版式已渲染 → {path}")
            return 0

        if not args.source:
            print("[master] --generate 需要 --source（账套来源）")
            return 2
        from workbench.data.loader import load_auto

        ledger = load_auto(args.source)
        result = generate_workpaper(args.generate, ledger, args.account, out,
                                    index_no=args.index_no, max_rows=args.limit)
        print(f"[master] 已生成 → {result['path']}")
        print(f"         母版={result['master']} 类别={result['kind']} "
              f"账套对象={result['account']} 行数={result['rows']}/{result['capacity']}"
              f"{'（显式截断）' if result['truncated'] else ''}")
        for warning in result.get("warnings") or []:
            print(f"  提示：{warning}")
        if result.get("unfilled_columns"):
            print("  未绑定列（保持空白）：" + "、".join(result["unfilled_columns"]))
        return 0
    except MasterError as exc:
        print(f"[master] 失败 —— {exc}")
        return 1
    except Exception as exc:  # noqa: BLE001
        print(f"[master] 失败 —— {type(exc).__name__}: {exc}")
        return 1


def cmd_suite(args: argparse.Namespace) -> int:
    """套件科目母版目录：检索 / 覆盖率矩阵。"""
    import json
    from pathlib import Path

    from workbench.engine.wp_catalog import (
        ACCOUNT_KINDS,
        account_matrix,
        coverage_summary,
        find_masters,
        load_catalog,
    )

    try:
        catalog = load_catalog()
    except FileNotFoundError as exc:
        print(f"[suite] 失败 —— {exc}")
        return 1

    if args.coverage:
        if not args.source:
            print("[suite] --coverage 需要 --source（账套来源）")
            return 2
        from workbench.data.loader import load_auto

        ledger = load_auto(args.source)
        frame = getattr(ledger, "accounts", None)
        if frame is None or frame.empty or "AccountName" not in frame.columns:
            print("[suite] 账套没有科目表，无法计算覆盖矩阵")
            return 1
        # 只用**一级科目**：AccountName 在明细账套里同时含辅助核算户名
        # （如「交通银行4482」「人民币」），全量参与会把缺口虚增。
        top = frame
        if "AccountCode" in frame.columns:
            codes = frame["AccountCode"].astype(str).str.strip()
            top = frame[codes.str.len() == 4]
            if top.empty:  # 老准则 3 位编码：取出现最多的编码长度
                width = codes.str.len().mode().iloc[0]
                top = frame[codes.str.len() == width]
        names = sorted({str(name).strip() for name in top["AccountName"].dropna()
                        if str(name).strip()})
        matrix = account_matrix(names, kinds=ACCOUNT_KINDS, catalog=catalog)
        if args.out:
            path = Path(args.out)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(matrix, ensure_ascii=False, indent=2), encoding="utf-8")
        if args.json:
            print(json.dumps(matrix, ensure_ascii=False, indent=2))
            return 0
        summary = matrix["summary"]
        print(f"[suite] 覆盖矩阵：账套科目 {summary['accounts']} 个；"
              f"五类齐全 {summary['complete_accounts']} 个")
        for kind, count in summary["missing_total"].items():
            print(f"         缺 {kind:<14}: {count} 个科目")
        for row in matrix["rows"]:
            if row["missing"]:
                print(f"  {row['account']:<18} 缺：{'、'.join(row['missing'])}")
        if args.out:
            print(f"[suite] 矩阵已写入 → {args.out}")
        return 0

    if args.json:
        payload = {
            "summary": coverage_summary(catalog),
            "masters": find_masters(account=args.account, kind=args.kind,
                                    keyword=args.keyword, suite=args.suite,
                                    archive=args.archive, catalog=catalog),
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    summary = coverage_summary(catalog)
    print(f"[suite] 套件母版 {summary['master_count']} 个 / 压缩包 {catalog.get('archive_count', 0)} 个 / "
          f"可归属科目 {summary['with_account']} 个（{summary['account_count']} 个科目）")
    print("         类别分布：" + "、".join(
        f"{kind}={count}" for kind, count in catalog["kind_total"].items()))
    items = find_masters(account=args.account, kind=args.kind,
                         keyword=args.keyword, suite=args.suite,
                         archive=args.archive, catalog=catalog)
    print(f"[suite] 命中 {len(items)} 个")
    for item in items:
        account = item["account"] or "—"
        print(f"  {item['name']:<40} {item['kind']:<14} 科目={account:<16} "
              f"包={item['archive']}")
    return 0


def cmd_team(args: argparse.Namespace) -> int:
    """多 Agent 团队会诊。"""
    from workbench.agents.team import run_team_review

    print(f"[team] source={args.source}")
    review = run_team_review(
        args.source, question=args.question, synthesize=not args.no_synthesis
    )
    for op in review.opinions:
        print(f"\n=== {op.role_name}（{op.anchors}）===")
        print(op.content[:1500])
    if review.synthesis:
        print("\n=== 项目经理汇总 ===\n" + review.synthesis)
    if review.consensus:
        print("\n【共识】\n" + "\n".join("· " + x for x in review.consensus))
    if review.disagreements:
        print("\n【分歧】\n" + "\n".join("· " + x for x in review.disagreements))
    print(
        f"\n[team] {review.elapsed_ms}ms · 证据 {review.evidence_count} 条"
        + (" · MOCK 不可采信" if review.is_mock else "")
    )
    if args.out:
        p = Path(args.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(review.to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"-> {p}")
    return 0


def cmd_kb(args: argparse.Namespace) -> int:
    """知识库维护：list / add / remove / rebuild / search / stats。"""
    from workbench.kb import KnowledgeStore, clear_cache, search, stats

    store = KnowledgeStore()
    action = args.action

    if action == "list":
        sources = store.list_sources()
        if not sources:
            print("知识库为空。用 `kb add --id <id> --name <名称> --path <目录>` 添加。")
            return 0
        print(f"{'ID':16s} {'名称':22s} {'块数':>7s} {'字数':>10s}  更新时间")
        for s in sources:
            print(f"{s.id:16s} {s.name[:20]:22s} {s.docs:7d} {s.chars:10d}  {s.updated_at}")
        return 0

    if action == "add":
        if not (args.id and args.path):
            print("[kb] add 需要 --id 与 --path")
            return 2
        info = store.add_source(args.id, args.name or args.id, args.path)
        clear_cache()
        print(f"已添加：{info.id}（{info.docs} 块 / {info.chars} 字）→ {info.corpus}")
        return 0

    if action == "remove":
        if not args.id:
            print("[kb] remove 需要 --id")
            return 2
        store.remove_source(args.id)
        clear_cache()
        print(f"已移除：{args.id}（只删语料与登记，不动源文件）")
        return 0

    if action == "rebuild":
        done = store.rebuild(args.id)
        clear_cache()
        print(f"已重建 {len(done)} 个来源：" + "、".join(f"{d.id}({d.docs})" for d in done))
        return 0

    if action == "search":
        q = args.query or ""
        if not q.strip():
            print("[kb] search 需要 --query")
            return 2
        hits = search(q, top_k=args.top, scope=args.scope)
        print(f"命中 {len(hits)} 条（scope={args.scope}）")
        for h in hits:
            print(f"  [{h['score']:.2f}] {h['category']} | {h['title'][:40]}")
            print(f"        {h['snippet'][:110]}")
        return 0

    if action == "stats":
        print(json.dumps(stats(), ensure_ascii=False, indent=1))
        return 0

    return 2


def cmd_interfaces(args: argparse.Namespace) -> int:
    """独立接口厂商注册表：列出厂商 / 查某厂商的取数定义（科目·凭证·余额）。"""
    import json
    from pathlib import Path

    registry_path = Path(__file__).resolve().parent / "rules" / "ecpa_interfaces.json"

    if args.source:
        # 现场重扫：复用生成器逻辑（幂等），便于接入新版本独立接口目录
        import importlib.util

        script = Path(__file__).resolve().parents[1] / "scripts" / "build_ecpa_interfaces.py"
        spec = importlib.util.spec_from_file_location("build_ecpa_interfaces", script)
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)
        payload = module.build(args.source, registry_path)
    else:
        if not registry_path.is_file():
            print(f"[interfaces] 注册表缺失：{registry_path}\n"
                  f"           请运行 scripts/build_ecpa_interfaces.py 生成")
            return 1
        payload = json.loads(registry_path.read_text(encoding="utf-8"))

    if getattr(args, "find", None):
        from workbench.engine.vendor_manual import render_markdown, search_manual

        hits = search_manual(args.find, path=registry_path)
        print(f"[interfaces] 手册命中 {len(hits)} 家（关键词：{args.find}）")
        for entry in hits:
            print(f"  {entry.name:<30} | {entry.db_type or '-':<10} | "
                  f"{entry.file_ext or '-':<8} | {entry.supported_status or '-':<14} | "
                  f"确证SQL {len(entry.items_summary)} 条")
        if not hits:
            print("  未命中。可试：用友 / 金蝶 / 浪潮 / 速达 / 新中大 / 久其")
        if getattr(args, "md", None):
            target = render_markdown(hits, args.md)
            print(f"  -> 手册已导出：{target}")
        return 0

    items = payload.get("interfaces") or []
    needle = (args.vendor or "").strip().lower()
    if needle:
        items = [i for i in items
                 if needle in str(i.get("name", "")).lower()
                 or needle in str(i.get("file", "")).lower()]

    if args.json:
        trimmed = []
        for interface in items:
            rows = {k: v for k, v in (interface.get("items") or {}).items()
                    if not args.role or v.get("role") == args.role}
            trimmed.append({**{k: v for k, v in interface.items() if k != "items"},
                            "items": rows})
        print(json.dumps({"counts": payload.get("counts"), "interfaces": trimmed},
                         ensure_ascii=False, indent=2))
        return 0

    counts = payload.get("counts") or {}
    print(f"[interfaces] 厂商定义 {counts.get('def_files', len(items))} 个 / "
          f"解码 Item {counts.get('items_decoded', 0)} 条 / "
          f"向导 {counts.get('wizard_rows', 0)} 行 / 注册表 {counts.get('registry_rows', 0)} 行")
    print(f"[interfaces] 命中 {len(items)} 个厂商")

    if args.itf_list or not (args.vendor or args.role):
        for interface in items:
            roles: dict[str, int] = {}
            for value in (interface.get("items") or {}).values():
                key = str(value.get("role") or "")
                roles[key] = roles.get(key, 0) + 1
            summary = "、".join(f"{k}×{v}" for k, v in
                               sorted(roles.items(), key=lambda kv: -kv[1])[:3]) or "无 Item"
            print(f"  {str(interface.get('name') or '(未命名)'):<34} "
                  f"v{str(interface.get('version') or '-'):<8} "
                  f"Item {len(interface.get('items') or {}):>3}  {summary}")
        return 0

    for interface in items:
        print(f"\n== {interface.get('name')}  v{interface.get('version')}  "
              f"（{interface.get('file')}）")
        print(f"   XOR 密钥=0x{(interface.get('xor_key') or 0):02X}  "
              f"置信度={interface.get('key_confidence')}  "
              f"支持={interface.get('key_support')} 条")
        for item_id, value in sorted((interface.get("items") or {}).items(),
                                     key=lambda kv: (len(kv[0]), kv[0])):
            if args.role and value.get("role") != args.role:
                continue
            text = str(value.get("text") or "").replace("\n", " ")
            print(f"   [{item_id:>3}] {str(value.get('role')):<26} {text[:150]}")
    return 0


def cmd_ecpa_re(args: argparse.Namespace) -> int:
    """eCPA 逆向解析成果：verify / codes / normalize（SPEC §7.3）。"""
    import sys

    from workbench.ecpa_semantics import artifacts, formula_codes, formula_text

    action = args.action or "verify"

    if action == "verify":
        status = artifacts.verify()
        print(json.dumps(status.as_dict(), ensure_ascii=False, indent=2))
        return 0 if status.available else 1

    if action == "codes":
        items = formula_codes.by_category(args.category or "")
        if args.only_missing:
            items = [c for c in items if not c.implemented and not c.builtin]
        if args.q:
            needle = args.q.casefold()
            items = [c for c in items
                     if needle in c.code.casefold() or needle in c.description.casefold()]
        if args.json:
            print(json.dumps({"count": len(items), "items": [c.as_dict() for c in items]},
                             ensure_ascii=False, indent=2))
            return 0
        print(f"[ecpa-re] 字段码 {len(items)} / 共 {len(formula_codes.names())} 个")
        for code in items:
            flag = "内建" if code.builtin else ("已实现" if code.implemented else "待实现")
            print(f"  {code.code:<22} {code.category:<10} {flag:<4} {code.description}")
        return 0

    # normalize：逐行规范化（保留空行）
    if args.target:
        text = Path(args.target).read_text(encoding="utf-8")
    else:
        text = sys.stdin.read()
    for line in text.splitlines():
        print(formula_text.normalize(line).normalized)
    return 0


def _json_object_arg(text: str | None, label: str) -> dict:
    """解析命令行 JSON 对象参数（空值返回空 dict；非法即抛 ``ValueError``）。"""
    if not text or not text.strip():
        return {}
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ValueError(f"{label} 不是合法 JSON：{exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{label} 必须是 JSON 对象，收到 {type(data).__name__}")
    return data


def _cmd_pipeline_exec(args: argparse.Namespace) -> int:
    """``pipeline run`` / ``runs`` / ``run-status``：执行流水线并读写执行记录。"""
    import sys

    from workbench.agents.llm import build_llm_client
    from workbench.pipeline import (
        LlmPipelineRunner,
        PipelineEngine,
        PipelineError,
        PipelineRunStore,
        PipelineStore,
    )

    store = PipelineStore()
    run_store = PipelineRunStore()
    action = args.pipeline_action

    if action == "runs":
        try:
            rows = run_store.list(limit=args.limit)
        except PipelineError as exc:
            print(f"[pipeline] 读取执行记录失败 —— {exc}")
            return 1
        print(f"[pipeline] 执行记录 {len(rows)} 条（目录：{run_store.root}）")
        for row in rows:
            mock_flag = "  MOCK（不可采信）" if row["is_mock"] else ""
            replay_flag = "可重放" if row.get("replayable") else "不可重放"
            print(f"  {row['run_id']:<34} {row['pipeline_id']:<20} "
                  f"{row['status']:<10} {row['done_count']}/{row['total']}  "
                  f"{replay_flag:<6} {row['started_at']}{mock_flag}")
        return 0

    if action == "run-status":
        try:
            record = run_store.get(args.run_id)
        except PipelineError as exc:
            print(f"[pipeline] 读取失败 —— {exc}")
            return 1
        record.setdefault("is_mock", False)
        meta = record.get("meta")
        if isinstance(meta, dict) and meta.get("replay_of") and "replay_of" not in record:
            record["replay_of"] = meta["replay_of"]
        print(json.dumps(record, ensure_ascii=False, indent=2))
        return 0

    if action == "replay":
        return _cmd_pipeline_replay(args)

    try:
        run_args = _json_object_arg(args.args_json, "--args-json")
        run_injection = _json_object_arg(args.injection_json, "--injection-json")
    except ValueError as exc:
        print(f"[pipeline] {exc}")
        return 2

    client = build_llm_client(mock=True) if args.mock else build_llm_client()
    if not args.mock and bool(getattr(client, "is_mock", False)):
        print(
            "[pipeline] 未配置可用的 LLM（LLM_API_KEY）——拒绝执行，不会伪造 completed 结果。\n"
            "           配置：workbench llm --key <KEY> --base-url <URL> --model <MODEL>；\n"
            "           离线演示：pipeline run <id> --mock（MOCK 结果不得作为正式交付）。"
        )
        return 1

    engine = PipelineEngine(store, LlmPipelineRunner(client), run_store=run_store)
    try:
        run = engine.run(
            args.id, args=run_args, injection=run_injection,
            runner_kind="mock" if args.mock else "llm",
        )
    except PipelineError as exc:
        print(f"[pipeline] 执行失败 —— {exc}")
        return 1

    notice = "MOCK 结果，不得作为正式交付"
    record_path = run_store.path_for(run.run_id)
    if args.json:
        payload = run.to_dict()
        payload["record_path"] = str(record_path)
        if run.is_mock:
            payload["mock_notice"] = notice
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"[pipeline] {run.pipeline_id} → {run.status}"
              f"（{run.done_count}/{run.total} 步，run_id={run.run_id}）")
        for record in run.steps:
            score = "-" if record["score"] is None else record["score"]
            print(f"  [{record['status']}] {record['step_id']} "
                  f"turn={record['turn']} score={score}")
        for error in run.errors:
            print(f"  ✘ {error}")
        for warning in run.warnings:
            print(f"  ⚠ {warning}")
        print(f"  执行记录：{record_path}")
        if run.is_mock:
            print(f"[pipeline] {notice}")
    if run.is_mock:
        if args.json:
            print(notice, file=sys.stderr)
        return 3
    return 0 if run.status == "completed" else 1


def _cmd_pipeline_replay(args: argparse.Namespace) -> int:
    """``pipeline replay``：按执行记录中的历史快照与参数重跑。"""
    import sys

    from workbench.agents.llm import build_llm_client
    from workbench.pipeline import (
        LlmPipelineRunner,
        PipelineEngine,
        PipelineError,
        PipelineRunStore,
        PipelineStore,
    )

    run_store = PipelineRunStore()
    try:
        context = run_store.replay_context(args.run_id)
    except PipelineError as exc:
        print(f"[pipeline] 重放失败 —— {exc}")
        return 1

    client = build_llm_client(mock=True) if args.mock else build_llm_client()
    if not args.mock and bool(getattr(client, "is_mock", False)):
        print(
            "[pipeline] 未配置可用的 LLM（LLM_API_KEY）——拒绝重放，不会伪造 completed 结果。\n"
            "           配置：workbench llm --key <KEY> --base-url <URL> --model <MODEL>；\n"
            "           离线演示：pipeline replay <run_id> --mock（MOCK 结果不得作为正式交付）。"
        )
        return 1

    engine = PipelineEngine(PipelineStore(), LlmPipelineRunner(client), run_store=run_store)
    try:
        run = engine.replay(args.run_id)
    except PipelineError as exc:
        print(f"[pipeline] 重放失败 —— {exc}")
        return 1

    notice = "MOCK 结果，不得作为正式交付"
    record_path = run_store.path_for(run.run_id)
    if args.json:
        payload = run.to_dict()
        payload["record_path"] = str(record_path)
        payload["replay_of"] = args.run_id
        if run.is_mock:
            payload["mock_notice"] = notice
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"[pipeline] 重放 {args.run_id} → {run.pipeline_id}（快照版本 "
              f"{context['spec'].version}；runner={context.get('runner_kind', 'custom')}）")
        print(f"[pipeline] 新 {run.pipeline_id} → {run.status}"
              f"（{run.done_count}/{run.total} 步，run_id={run.run_id}）")
        for record in run.steps:
            score = "-" if record["score"] is None else record["score"]
            print(f"  [{record['status']}] {record['step_id']} "
                  f"turn={record['turn']} score={score}")
        for error in run.errors:
            print(f"  ✘ {error}")
        for warning in run.warnings:
            print(f"  ⚠ {warning}")
        print(f"  执行记录：{record_path}")
        if run.is_mock:
            print(f"[pipeline] {notice}")
    if run.is_mock:
        if args.json:
            print(notice, file=sys.stderr)
        return 3
    return 0 if run.status == "completed" else 1


def cmd_pipeline(args: argparse.Namespace) -> int:
    """可配置流水线：列出 / 查看 / 校验 / 执行 / 查询与重放执行记录。"""
    from workbench.pipeline import PipelineError, PipelineStore

    action = args.pipeline_action
    if action in ("run", "runs", "run-status", "replay"):
        return _cmd_pipeline_exec(args)

    store = PipelineStore()

    if action == "list":
        try:
            rows = store.list()
        except PipelineError as exc:
            print(f"[pipeline] 读取失败 —— {exc}")
            return 1
        builtin = sum(1 for row in rows if row["source"] == "builtin")
        print(f"[pipeline] 共 {len(rows)} 个（内置 {builtin} / 用户 {len(rows) - builtin}）；"
              f"用户目录：{store.root}")
        for row in rows:
            print(f"  {row['id']:<24} {row['name'] or '—':<26} 步骤 {row['step_count']:>2}  "
                  f"来源 {row['source']}")
        return 0

    try:
        spec = store.get(args.id)
    except PipelineError as exc:
        if action == "validate":
            print(f"[pipeline] {args.id} valid=false —— {exc}")
        else:
            print(f"[pipeline] 读取失败 —— {exc}")
        return 1

    if action == "show":
        print(json.dumps(spec.model_dump(), ensure_ascii=False, indent=2))
        return 0

    print(f"[pipeline] {spec.id} valid=true（{len(spec.steps)} 步，版本 {spec.version}；"
          f"仅校验，未执行）")
    return 0


#: 子命令 → 处理函数（须定义在本模块末尾之前的所有 cmd_* 之后）
def cmd_program(args: argparse.Namespace) -> int:
    """审计程序层：列出 / 单个执行 / 批量归档 / 导出待导入模板。"""
    from workbench.programs import (
        export_input_templates,
        list_programs,
        run_all,
        run_program,
    )
    from workbench.programs.common import write_workbook
    from workbench.utils import safe_filename

    if args.program_list:
        rows = list_programs()
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=2))
        else:
            print(f"[program] 已登记 {len(rows)} 个程序：")
            for row in rows:
                need = "、".join(row["requires_input"]) or "—"
                print(f"  {row['key']:<5} {row['category']:<4} {row['name']}（需外部输入：{need}）")
        return 0

    out = Path(args.out)
    if args.templates:
        paths = export_input_templates(out / "待导入模板")
        print(f"[program] 已导出 {len(paths)} 个待导入模板 → {out / '待导入模板'}")
        return 0

    if not (args.run or args.program_all):
        print("[program] 请指定 --list / --run <ID> / --all / --templates")
        return 2
    if not args.source:
        print("[program] --run/--all 需要 --source（账套来源）")
        return 2

    ledger = _load(args.source)
    inputs: dict[str, object] = {}
    for key, value in (("回函登记", args.replies), ("银行对账单", args.statement),
                       ("监盘表", args.count_sheet), ("纳税申报表", args.tax_return),
                       ("工资表", args.payroll), ("个税申报表", args.tax_detail),
                       ("底稿索引", args.index), ("底稿目录", args.workpaper_dir)):
        if value:
            inputs[key] = value
    if args.next_year:
        inputs["次年账套"] = _load(args.next_year)
    # 程序层输出必须受 --out 控制：P-04 等会把明细文件写到该目录，不得污染工作目录
    inputs.setdefault("输出目录", str(out / "分析程序"))

    if args.run:
        result = run_program(ledger, args.run, inputs=inputs)
        path = out / f"{result.program_id}_{safe_filename(result.name)}.xlsx"
        write_workbook(result, path)
        payload = result.as_dict()
        payload["file"] = str(path)
        if args.write_workpapers:
            from workbench.engine.generated_workpapers import sync_results

            payload["written_workpapers"] = sync_results(
                ledger, {result.program_id: result})
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(f"[program] {result.program_id} {result.name} → {payload['status_label']}")
            for key, value in result.summary.items():
                print(f"  {key}：{value}")
            for miss in result.missing_inputs:
                print(f"  缺：{miss}")
            print(f"  底稿：{path}")
            for item in payload.get("written_workpapers") or []:
                print(f"  已写入工作底稿系统：{item['index_no']}（{item['workpapers']} 张）"
                      f" ← {item['program_id']} {('、'.join(item['tables']))}")
        return 0

    collected: dict[str, object] = {}
    manifest = run_all(ledger, out, inputs=inputs, results_out=collected)
    written: list[dict] = []
    if args.write_workpapers:
        from workbench.engine.generated_workpapers import sync_results

        written = sync_results(ledger, collected)
    if args.json:
        manifest["written_workpapers"] = written
        print(json.dumps(manifest, ensure_ascii=False, indent=2))
    else:
        print(f"[program] 批量完成：{manifest['counts']}")
        for item in manifest["files"]:
            print(f"  {item['program_id']:<5} {item['status']:<13} {item['name']}")
        for item in written:
            print(f"  已写入工作底稿系统：{item['index_no']}（{item['workpapers']} 张）"
                  f" ← {item['program_id']} {('、'.join(item['tables']))}")
        print(f"  输出：{out}")
    return 0


_COMMANDS = {
    "run": cmd_run,
    "resume": cmd_resume,
    "status": cmd_status,
    "import": cmd_import,
    "query": cmd_query,
    "notes": cmd_notes,
    "workpaper": cmd_workpaper,
    "gate": cmd_gate,
    "team": cmd_team,
    "kb": cmd_kb,
    "ecpa-re": cmd_ecpa_re,
    "master": cmd_master,
    "suite": cmd_suite,
    "interfaces": cmd_interfaces,
    "llm": cmd_llm,
    "systems": cmd_systems,
    "program": cmd_program,
    "pipeline": cmd_pipeline,
}


def main(argv: list[str] | None = None) -> int:
    """CLI 主入口。"""
    from workbench.logging_setup import configure_logging

    configure_logging()  # 入口统一初始化日志（级别取 LOG_LEVEL，默认 WARNING）
    args = build_parser().parse_args(argv)
    handler = _COMMANDS.get(args.command)
    if handler is None:  # pragma: no cover - argparse 已限定子命令
        print(f"[workbench] 未知子命令：{args.command}")
        return 2
    return handler(args)


if __name__ == "__main__":
    raise SystemExit(main())
