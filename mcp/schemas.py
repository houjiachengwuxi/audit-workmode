# -*- coding: utf-8 -*-
"""工具入参 JSON Schema 与统一返回外壳（阶段 1 只读 8 个）。

命名与返回约定严格对齐 ``06_test/07_Trae接入设计/02_MCP工具清单.csv``：
``{"meta": {...}, "data": {...}}``；失败由 server 层包成 MCP ``isError: true``。
"""

from __future__ import annotations

from typing import Any, Optional

SOURCE_SCHEMA = {
    "type": "string",
    "description": "账套路径（.ecpa/.eadt 或 gbxml 目录）。缺省用服务实例的默认账套；"
                   "指向不同账套时必须显式传入，服务端会按 ?source= 覆盖。",
}

LIMIT_SCHEMA = {
    "type": "integer",
    "minimum": 1,
    "maximum": 5000,
    "description": "本次最多返回的行/对象数（在服务端上限之后再截断，截断时 meta.truncated=true）。",
}


def _tool(name: str, description: str, properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": name,
        "description": description,
        "inputSchema": {
            "type": "object",
            "properties": properties,
            "additionalProperties": False,
        },
    }


TOOLS: list[dict[str, Any]] = [
    _tool(
        "audit_overview",
        "账套总览（会话第一个调用）。返回连的是哪套账、接口版本、输入类型（gbxml/ecpa/eadt）、"
        "账套是否就绪、底稿注册表条数、证据等级与数据限制、账套摘要、当前项目设置。"
        "只读。底稿条数为 0 表示该账套无底稿层（gbxml 常见），此时不要调用底稿类能力。",
        {
            "source": SOURCE_SCHEMA,
            "include_projects": {
                "type": "boolean", "default": True,
                "description": "是否附带本机可切换项目列表（扫描目录，只读元信息）。",
            },
        },
    ),
    _tool(
        "audit_trial_balance",
        "科目余额表（试算平衡表）：按科目前缀、级次过滤，返回期初/本期发生/期末借贷方，"
        "并附试算平衡结论 balance_check。只读。total 是过滤后的行数；truncated=true 时必须告知"
        "用户结果未取全。",
        {
            "source": SOURCE_SCHEMA,
            "code": {"type": "string", "description": "科目前缀，如 6602；空=全部科目。"},
            "level": {"type": "string", "enum": ["all", "leaf", "top"], "default": "all",
                      "description": "all=全部；leaf=仅叶子科目；top=仅一级科目。"},
            "hide_zero": {"type": "boolean", "default": False,
                          "description": "隐藏期初/发生/期末六列全为 0 的行。"},
            "limit": LIMIT_SCHEMA,
        },
    ),
    _tool(
        "audit_account_ledger",
        "总账或明细账。mode=gl 按月汇总（期初/本期借贷/期末）；mode=detail 逐笔滚动余额。"
        "code 必填——缺 code 会返回参数错误，工具不会替你猜科目。只读。",
        {
            "source": SOURCE_SCHEMA,
            "code": {"type": "string", "description": "科目编码（必填），如 660201。"},
            "mode": {"type": "string", "enum": ["gl", "detail"], "default": "gl"},
            "period": {"type": "string", "description": "仅 mode=detail 生效，格式 YYYY-MM。"},
            "limit": LIMIT_SCHEMA,
        },
    ),
    _tool(
        "audit_vouchers",
        "凭证查询：返回按凭证分组的凭证头 + 分录行，并附可用会计期间 periods。"
        "可按科目前缀 / 凭证 ID / 期间过滤。只读；默认只回 200 张凭证（truncated 标注未取全）。",
        {
            "source": SOURCE_SCHEMA,
            "code": {"type": "string", "description": "科目编码前缀（取含该科目的整张凭证）。"},
            "voucher_id": {"type": "string", "description": "凭证 ID（精确匹配，优先于 code）。"},
            "period": {"type": "string", "description": "会计期间，格式 YYYY-MM，如 2025-12。"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 5000, "default": 200,
                      "description": "最多返回的凭证张数。"},
        },
    ),
    _tool(
        "audit_monthly_balance",
        "分月发生及余额表（一级科目 × 月份）：期初余额/本期借贷/期末余额。只读。"
        "无发生额时返回空数组 + note，不会补 0。",
        {
            "source": SOURCE_SCHEMA,
            "code": {"type": "string", "description": "一级科目编码前缀，如 1002。"},
            "year": {"type": "integer", "description": "四位年份；缺省取凭证中最大年份。"},
            "limit": LIMIT_SCHEMA,
        },
    ),
    _tool(
        "audit_statements",
        "三大报表（资产负债表 / 利润表 / 现金流量表）+ 表间勾稽结论 check + 现金流量明细。只读。"
        "view=summary（默认）只回行数与勾稽结论，避免整表灌入上下文；view=full 回完整表体。",
        {
            "source": SOURCE_SCHEMA,
            "basis": {"type": "string", "enum": ["audited", "unaudited"],
                      "description": "审定口径（含调整分录）/ 未审口径；缺省由服务端判定。"},
            "system": {"type": "string", "description": "会计制度名（缺省按科目体系自动识别）。"},
            "view": {"type": "string", "enum": ["summary", "full"], "default": "summary"},
        },
    ),
    _tool(
        "audit_recon",
        "勾稽与错报：scope=checklist 勾稽核查清单；misstatement 候选错报台账；"
        "source_compare 与原版 CheckErrMsg 逐值对账（唯一第三方口径）；all 全取。只读。",
        {
            "source": SOURCE_SCHEMA,
            "scope": {"type": "string", "enum": ["checklist", "misstatement", "source_compare", "all"],
                      "default": "all"},
            "limit": LIMIT_SCHEMA,
        },
    ),
    _tool(
        "audit_materiality",
        "重要性面板：已确认配置、门禁 gate、基准 benchmarks、各档比例与 TE 建议。只读"
        "（pm/tier 仅用于测算建议值，不落库）。gate.formal_execution_allowed=false 时不得声称报告可出具。",
        {
            "source": SOURCE_SCHEMA,
            "pm": {"type": "number", "description": "仅测算：计划重要性水平（正数）。"},
            "tier": {"type": "string", "enum": ["L1", "L2", "L3"], "description": "仅测算：复杂度档位。"},
        },
    ),
    _tool(
        "audit_aux",
        "辅助核算查询：dimensions 可用维度与对象数；objects 某维度的对象余额；object 单对象档案；"
        "ledger 单对象辅助明细账。只读。账套无辅助核算层时返回空 + empty_reason（不以 0 冒充）。",
        {
            "source": SOURCE_SCHEMA,
            "action": {"type": "string", "enum": ["dimensions", "objects", "object", "ledger"],
                       "default": "dimensions"},
            "dim": {"type": "string", "description": "辅助维度（往来单位/客户/供应商/个人/部门/项目）"},
            "code": {"type": "string", "description": "辅助对象编码（action=object/ledger 必填）"},
            "account": {"type": "string", "description": "仅 action=ledger：限定科目编码"},
            "period": {"type": "string", "description": "仅 action=ledger：期间 YYYY-MM"},
            "q": {"type": "string", "description": "仅 action=objects：对象名称/编码子串"},
            "limit": LIMIT_SCHEMA,
        },
    ),
    _tool(
        "audit_analysis",
        "审计分析程序：action=catalog 先看可用 kind 与参数声明（含不可用清单）；"
        "action=run 按 kind 执行，params 里的键必须来自 catalog 声明。只读。",
        {
            "source": SOURCE_SCHEMA,
            "action": {"type": "string", "enum": ["catalog", "run"], "default": "catalog"},
            "kind": {"type": "string", "description": "分析类型（action=run 必填，取值见 catalog）"},
            "params": {"type": "object", "description": "分析参数键值（按 catalog 的 params 声明）",
                       "additionalProperties": True},
            "limit": LIMIT_SCHEMA,
        },
    ),
    _tool(
        "audit_report",
        "审计报告草稿与财务报表附注（只读）：part=draft 报告（意见/门禁/正文 markdown）、"
        "part=notes 附注、both 两者。只返回草稿；出具与落盘不在只读能力内。",
        {
            "source": SOURCE_SCHEMA,
            "part": {"type": "string", "enum": ["draft", "notes", "both"], "default": "both"},
            "is_test": {"type": "boolean", "default": False,
                        "description": "是否按测试稿生成（仅影响草稿措辞）"},
        },
    ),
    _tool(
        "audit_workpapers",
        "底稿只读：action=index/summary/detail/item/refs/workspace/coverage/gaps/masters/"
        "edit_log/state/editable，按 action 分发到对应端点。只读。gbxml 账套无底稿层时"
        "返回空表 + 原因，不报错也不返回示例底稿。",
        {
            "source": SOURCE_SCHEMA,
            "action": {"type": "string",
                       "enum": ["index", "summary", "detail", "item", "refs", "workspace",
                                "coverage", "gaps", "masters", "edit_log", "state", "editable"],
                       "default": "index"},
            "id": {"type": "string", "description": "底稿 ID（item/refs/workspace/edit_log/editable 必填）"},
            "kind": {"type": "string", "description": "仅 action=masters：母版类别过滤"},
            "limit": LIMIT_SCHEMA,
        },
    ),
    _tool(
        "audit_evidence",
        "证据文档只读：action=list 列表与统计；item 单份详情（全文默认截断到 max_chars 并标注）；"
        "attachments 某底稿已挂接清单。只读。",
        {
            "source": SOURCE_SCHEMA,
            "action": {"type": "string", "enum": ["list", "item", "attachments"], "default": "list"},
            "id": {"type": "string", "description": "证据文档 ID（action=item 必填）"},
            "workpaper_id": {"type": "string", "description": "底稿 ID（action=attachments 必填）"},
            "max_chars": {"type": "integer", "minimum": 200, "maximum": 200000, "default": 4000,
                          "description": "action=item 时正文字段最大字符数，超出即截断并标注"},
        },
    ),
    _tool(
        "audit_delivery_status",
        "交付与归档状态只读：最近底稿包、归档登记状态、L1 归档清单是否可用。"
        "只读磁盘产物，不触发重新生成。",
        {"source": SOURCE_SCHEMA},
    ),
]

TOOL_NAMES = [item["name"] for item in TOOLS]

#: 写入工具（阶段 2）。始终出现在 tools/list，但未设 ``REA_WB_WRITE_TOOLS=1`` 时
#: 每次调用都返回 ``write_disabled``，不产生任何文件。
WRITE_TOOLS: list[dict[str, Any]] = [
    _tool(
        "audit_state_save",
        "【写入·默认关闭】保存底稿状态表（整表覆盖）或按快照回滚。"
        "action=save 需传完整 items；先 dry_run=true 看差异，确认后再落盘。"
        "写前快照落在输出目录同侧 `_mcp_snapshots/<账套指纹>/<UTC>/`；"
        "未设 REA_WB_WRITE_TOOLS=1 时一律拒绝。",
        {
            "source": SOURCE_SCHEMA,
            "action": {"type": "string", "enum": ["save", "rollback"], "default": "save"},
            "items": {"type": "object",
                      "description": "action=save 必填：整表覆盖对象 {索引号: {conclusion, preparer, ...}}",
                      "additionalProperties": True},
            "snapshot_id": {"type": "string",
                            "description": "action=rollback 必填，取自上次写入返回的 snapshot.snapshot_id"},
            "dry_run": {"type": "boolean", "default": False,
                        "description": "true=只返回差异/回滚计划，不写盘、不建快照"},
        },
    ),
    _tool(
        "audit_materiality_confirm",
        "【写入·默认关闭】确认审计重要性（唯一重要性写入入口）。pm/te/trivial_threshold/confirmed_by 必填；"
        "先 dry_run=true 看将写入什么，再落盘。回传 confirmed_by / confirmed_at，确认后门禁与报告重算。"
        "action=rollback + snapshot_id 可按快照恢复。",
        {
            "source": SOURCE_SCHEMA,
            "action": {"type": "string", "enum": ["save", "rollback"], "default": "save"},
            "pm": {"type": "number", "description": "计划重要性水平"},
            "te": {"type": "number", "description": "可容忍错报"},
            "trivial_threshold": {"type": "number", "description": "明显微小错报阈值（不设默认值）"},
            "complexity_tier": {"type": "string", "enum": ["L1", "L2", "L3"]},
            "confirmed_by": {"type": "string", "description": "确认人（审计师）"},
            "snapshot_id": {"type": "string"},
            "dry_run": {"type": "boolean", "default": False},
        },
    ),
    _tool(
        "audit_cell_write",
        "【写入·默认关闭】底稿单元格写入（PUT /api/workpaper/cell）。必须带 base_revision 乐观锁；"
        "旧 revision 返回 409（工具不重试、不合并）。edits=[{row,col,value,reason}] 必须整批成功。"
        "action=rollback + snapshot_id 恢复覆盖层。",
        {
            "source": SOURCE_SCHEMA,
            "action": {"type": "string", "enum": ["write", "rollback"], "default": "write"},
            "id": {"type": "integer", "description": "整数底稿 ID（index 返回的 13.0 需先取整）"},
            "base_revision": {"type": "string", "description": "当前 revision，经 editable 获取；首次传空串"},
            "edits": {"type": "array", "items": {"type": "object"},
                      "description": "[{row, col, value, reason}]"},
            "user": {"type": "string", "description": "操作人"},
            "snapshot_id": {"type": "string"},
            "dry_run": {"type": "boolean", "default": False},
        },
    ),
    _tool(
        "audit_export",
        "【写入·默认关闭】导出与归档：report_docx（受报告门禁）、pack（底稿包，可 scope/ids 限定）、"
        "archive（归档登记，需归档人与重要性已确认）。门禁未通过时服务端 blocked=true 不落盘，工具不绕过。"
        "带 snapshot_id 时执行回滚（删除本次新增产物）。",
        {
            "source": SOURCE_SCHEMA,
            "action": {"type": "string", "enum": ["report_docx", "pack", "archive"]},
            "is_test": {"type": "boolean", "default": False},
            "scope": {"type": "string", "description": "pack 的 scope（如 content/structure）"},
            "ids": {"type": "array", "items": {"type": "integer"}, "description": "pack 限定的底稿 ID"},
            "archive_by": {"type": "string", "description": "archive 必填：归档人"},
            "note": {"type": "string"},
            "pack_id": {"type": "string", "description": "archive 可选：指定 pack_id"},
            "snapshot_id": {"type": "string"},
            "dry_run": {"type": "boolean", "default": False},
        },
    ),
    _tool(
        "audit_evidence_write",
        "【写入·默认关闭】证据摄取与挂接：ingest（path 或 content_base64 二选一，按内容指纹去重）、"
        "attach/detach（幂等）。优先用 path，禁止把大文件 base64 塞进对话。"
        "带 snapshot_id 时可按快照回滚证据库。",
        {
            "source": SOURCE_SCHEMA,
            "action": {"type": "string", "enum": ["ingest", "attach", "detach"]},
            "path": {"type": "string", "description": "服务器可读的本机文件路径（优先）"},
            "content_base64": {"type": "string", "description": "小文件才用；与 path 二选一"},
            "filename": {"type": "string"},
            "extract_facts": {"type": "boolean", "default": True},
            "doc_id": {"type": "string", "description": "attach/detach 必填"},
            "workpaper_id": {"type": "string", "description": "attach/detach 必填"},
            "snapshot_id": {"type": "string"},
            "dry_run": {"type": "boolean", "default": False},
        },
    ),
    _tool(
        "audit_adjustments_write",
        "【写入·默认关闭】调整与审定写入：confirm（逐组确认/驳回，需 decisions）、"
        "edit_entries（人工改分录，整组替换）、restore（撤销人工修改）。保存后服务端清缓存，"
        "报表/报告/底稿同口径重算。409 冲突原样返回。",
        {
            "source": SOURCE_SCHEMA,
            "action": {"type": "string", "enum": ["confirm", "edit_entries", "restore"]},
            "base_revision": {"type": "string", "description": "confirm/edit_entries 必填，首次传空串"},
            "decisions": {"type": "array", "items": {"type": "object"}},
            "entries": {"type": "array", "items": {"type": "object"}},
            "actor": {"type": "string"},
            "snapshot_id": {"type": "string"},
            "dry_run": {"type": "boolean", "default": False},
        },
    ),
    _tool(
        "audit_workpaper_generate",
        "【写入·默认关闭】按母版生成底稿 xlsx（POST /api/workpaper/generate）。"
        "dry_run 在 MCP 层实现（校验母版存在、列出已有产物），不建快照。"
        "action=rollback + snapshot_id 删除本次新增产物。",
        {
            "source": SOURCE_SCHEMA,
            "action": {"type": "string", "enum": ["generate", "rollback"], "default": "generate"},
            "master_id": {"type": "string", "description": "母版 ID（generate 必填）"},
            "account": {"type": "string", "description": "科目过滤（可选）"},
            "index_no": {"type": "string"},
            "max_rows": {"type": "integer"},
            "snapshot_id": {"type": "string"},
            "dry_run": {"type": "boolean", "default": False},
        },
    ),
    _tool(
        "audit_project_profile_set",
        "【写入·默认关闭】项目设置（POST /api/project/profile）：审计基准日 + 会计制度（可选 variant）。"
        "服务端要求 confirmed_by 签署。会改变报表口径与模板套件，建议人工在界面复核。"
        "action=rollback + snapshot_id 恢复。",
        {
            "source": SOURCE_SCHEMA,
            "action": {"type": "string", "enum": ["save", "rollback"], "default": "save"},
            "period_end": {"type": "string", "description": "审计基准日 YYYY-MM-DD"},
            "standard": {"type": "string", "description": "企业会计准则 / 小企业会计准则 / 企业会计制度"},
            "variant": {"type": "string"},
            "confirmed_by": {"type": "string", "description": "确认人（服务端必填）"},
            "note": {"type": "string"},
            "snapshot_id": {"type": "string"},
            "dry_run": {"type": "boolean", "default": False},
        },
    ),
]

#: 会话/分类/查询（本地能力，不经引擎 HTTP）。
#: 两个会写盘（create / classify / load），meta 里如实标 read_only=False + writes。
SESSION_TOOLS: list[dict[str, Any]] = [
    _tool(
        "audit_session_create",
        "建一个审计会话：分配 S-YYYYMMDD-xxxx，落 session.json 到 <out_dir>/sessions/<id>/。"
        "后续文件分类、数据载入、SQL 查询都挂在这个 id 下。只写会话目录，不碰客户原件与账套。",
        {
            "name": {"type": "string", "description": "会话名称，如「银行函证核查」"},
            "description": {"type": "string", "description": "这次要查什么、范围与交付物"},
            "project_root": {"type": "string", "description": "项目根目录（做分类的默认扫描路径）"},
        },
    ),
    _tool(
        "audit_session_state",
        "看会话现状：已载入的数据集、分类过的文件清单位置、已记录的发现。只读。",
        {"session_id": {"type": "string", "description": "S-YYYYMMDD-xxxx"}},
    ),
    _tool(
        "audit_file_classify",
        "扫描目录或单个文件，按扩展名判文件类型、按文件名关键词推断资料用途，出 files.csv"
        "（含路径/大小/类型/用途/sha256 前16位）。推断只供分流，定性结论要人核。",
        {
            "session_id": {"type": "string"},
            "path": {"type": "string", "description": "要扫的目录或文件；缺省用会话的 project_root"},
            "recursive": {"type": "boolean", "description": "是否递归，默认 true"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 20000, "description": "最多扫多少个文件，默认 2000"},
        },
    ),
    _tool(
        "audit_data_load",
        "把 csv/xlsx 载入会话：落规范化副本到 data/ 并在 sqlite 建同名表（表名=dataset）。"
        "读不出数据或空表会报错，不建空数据集。",
        {
            "session_id": {"type": "string"},
            "path": {"type": "string", "description": "csv/xlsx/xls 的绝对路径"},
            "dataset_name": {"type": "string", "description": "表名；缺省用文件名"},
            "sheet": {"type": "string", "description": "xlsx 的表名或序号，默认第一个"},
            "header_row": {"type": "integer", "minimum": 1, "description": "表头在第几行（1 基），默认 1"},
        },
    ),
    _tool(
        "audit_data_query",
        "对已载入的数据集跑只读 SQL（仅 SELECT/WITH，单条）。返回列名、行与截断信息；"
        "写语句一律拒绝。0 行会原样返回并提示先核对表名与条件。",
        {
            "session_id": {"type": "string"},
            "sql": {"type": "string", "description": "单条 SELECT/WITH"},
            "max_rows": {"type": "integer", "minimum": 1, "maximum": 5000, "description": "最多回多少行，默认 200"},
        },
    ),
]

ALL_TOOLS = TOOLS + WRITE_TOOLS + SESSION_TOOLS
ALL_TOOL_NAMES = [item["name"] for item in ALL_TOOLS]


def build_meta(
    tool: str,
    *,
    source: str,
    service_source: str,
    api_version: str,
    data: dict[str, Any],
    notes: Optional[list[str]] = None,
    truncated: bool = False,
    returned: Optional[int] = None,
    total: Optional[int] = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    snapshot = data.get("snapshot")
    return {
        "meta": {
            "tool": tool,
            "source": source,
            "service_source": service_source,
            "api_version": api_version,
            "snapshot": snapshot if isinstance(snapshot, dict) else None,
            "truncated": bool(truncated),
            "returned": returned,
            "total": total,
            "notes": list(notes or []),
            "dry_run": bool(dry_run),
            "read_only": True,
        },
        "data": data,
    }
