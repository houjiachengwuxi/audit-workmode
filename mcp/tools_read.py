# -*- coding: utf-8 -*-
"""阶段 1 的 8 个只读工具实现。

每个工具都是"业务动作 → 1~4 个 HTTP 端点"的一次聚合，**不含引擎逻辑**：

| 工具 | 端点 |
|---|---|
| audit_overview | ping + health + projects + project/profile + ledger/summary |
| audit_trial_balance | ledger/accounts |
| audit_account_ledger | ledger/gl 或 ledger/detail |
| audit_vouchers | ledger/periods + ledger/vouchers |
| audit_monthly_balance | ledger/monthly |
| audit_statements | statements |
| audit_recon | recon/checklist + misstatement + checkerrmsg |
| audit_materiality | materiality |

质量约束（逐条对应设计稿 §2.4 / §6.4）：

* HTTP 失败 → 抛 :class:`WorkbenchAPIError`，由 server 层转成 ``isError``；
* 空态 → 原样保留服务端 ``note``，**禁止补 0**；
* 截断 → ``meta.truncated=true`` 并给出 ``total``；
* 任何"账套没就绪/路径不对"都不返回空表。
"""

from __future__ import annotations

import re
from typing import Any, Optional

from schemas import build_meta
from service import (
    EXPECTED_API_VERSION,
    ServiceConfig,
    ServiceError,
    ServiceHandle,
    normalize_source,
    resolve,
)
from workbench_client import WorkbenchAPIError, WorkbenchClient

_PERIOD_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
_CN_EN_NOTE = "列名中英混用（中文列名如「科目编码」与英文列名如 AccountCode 并存）已原样透传，未做重命名。"


def _count(value: Any) -> int:
    """把「列表长度」或「服务端直接给的计数」统一成 int（notes 的 unresolved 两种都出现过）。"""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, (list, tuple, dict, str)):
        return len(value)
    return 0


def _param_error(message: str, hint: str = "") -> WorkbenchAPIError:
    """MCP 层参数校验错误（400）。服务端不校验的枚举/必填项在这里前置拦截。"""
    return WorkbenchAPIError(
        message, hint=hint or "请按工具 inputSchema 传参",
        http_status=400, endpoint="(MCP 参数校验)", kind="invalid_parameter",
    )


def _check_period(period: str) -> str:
    text = (period or "").strip()
    if text and not _PERIOD_RE.match(text):
        raise WorkbenchAPIError(
            f"period 参数非法：{text!r}（必须是 YYYY-MM，例如 2025-12）",
            hint="不要传 2025-13 这类不存在的期间；可先取 audit_vouchers 返回的 periods 列表",
            http_status=400, endpoint="(MCP 参数校验)", kind="invalid_parameter",
        )
    return text


def _limit(value: Any, default: Optional[int] = None, maximum: int = 5000) -> Optional[int]:
    """校验 limit（整数 1..maximum）；非法值直接报参数错误，不静默忽略。"""
    if value is None:
        return default
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise WorkbenchAPIError(
            f"limit 参数非法：{value!r}（须为整数）",
            hint=f"limit 取值 1..{maximum}",
            http_status=400, endpoint="(MCP 参数校验)", kind="invalid_parameter",
        ) from None
    if number < 1 or number > maximum:
        raise WorkbenchAPIError(
            f"limit 参数越界：{number}（须在 1..{maximum}）",
            hint=f"limit 取值 1..{maximum}",
            http_status=400, endpoint="(MCP 参数校验)", kind="invalid_parameter",
        )
    return number


def _trim(rows: Any, limit: Optional[int]) -> tuple[list[Any], bool]:
    """按 limit 截断行数组，返回 ``(rows, 是否被本次截断)``。"""
    if not isinstance(rows, list):
        return [], False
    if limit and len(rows) > limit:
        return rows[:limit], True
    return rows, False


class ToolContext:
    """一次 MCP 进程内的服务握手缓存（实例只解析一次；账套可按调用覆盖）。

    双重校验（api_version + source）针对的是**实例的默认账套**（``REA_WB_SOURCE``）：
    配置的默认账套与端口上运行实例不一致时，绝不复用（换端口或报错）。
    单次调用显式传 ``source`` 属于有意覆盖，会通过 ``?source=`` 明确下发，
    并在 ``meta.notes`` 里留痕——两者都不是"静默复用"。
    """

    def __init__(self, cfg: ServiceConfig) -> None:
        self.cfg = cfg
        self._handle: Optional[ServiceHandle] = None

    def handle(self, source: str = "") -> ServiceHandle:
        if self._handle is None:
            self._handle = resolve(self.cfg, self.cfg.source)
        return self._handle

    def client(self, source: str = "") -> WorkbenchClient:
        handle = self.handle(source)
        return WorkbenchClient(handle.base_url, source=(source or self.cfg.source or ""))

    def _meta(
        self,
        tool: str,
        handle: ServiceHandle,
        data: dict[str, Any],
        notes: list[str],
        *,
        truncated: bool = False,
        returned: Optional[int] = None,
        total: Optional[int] = None,
        source: str = "",
    ) -> dict[str, Any]:
        wanted = (source or self.cfg.source or handle.service_source or "").strip()
        extra = list(handle.notes)
        if wanted and normalize_source(wanted) != normalize_source(handle.service_source):
            extra.append("本次调用通过 ?source= 显式指定了与实例默认账套不同的账套（非静默复用）。")
        return build_meta(
            tool, source=wanted, service_source=handle.service_source,
            api_version=handle.api_version, data=data, notes=extra + notes,
            truncated=truncated, returned=returned, total=total,
        )

    # ------------------------------------------------------------------ #
    # 1. audit_overview
    # ------------------------------------------------------------------ #
    def audit_overview(self, args: dict[str, Any]) -> dict[str, Any]:
        source = str(args.get("source") or "").strip()
        include_projects = bool(args.get("include_projects", True))
        handle = self.handle(source)
        client = self.client(source)

        health = client.get("/api/health", timeout=60)
        notes: list[str] = []
        echoed = str(health.get("source") or "")
        if source and echoed and normalize_source(echoed) != normalize_source(source):
            raise WorkbenchAPIError(
                f"服务返回的账套与请求不一致：请求 {source}，实际 {echoed}",
                hint="服务端未按 ?source= 切换账套；请勿使用本次数据，先核对服务启动参数",
                http_status=None, endpoint="/api/health", kind="source_mismatch",
            )
        if health.get("ledger_ready") is not True:
            reason = health.get("ledger_error") or "账套未就绪（ledger_ready=false）"
            raise WorkbenchAPIError(
                f"账套不可用：{health.get('source') or source}；{reason}",
                hint="请确认账套路径存在且为 .ecpa/.eadt 文件或 gbxml 目录；"
                     "路径含中文与方括号时按 JSON 参数传入，不要拼命令行",
                http_status=None, endpoint="/api/health", kind="ledger_unavailable",
                data={"input_kind": health.get("input_kind"), "snapshot": health.get("snapshot")},
            )

        calls: list[tuple[str, str, dict[str, Any], float]] = [
            ("ledger_summary", "/api/ledger/summary", {}, 120),
            ("project_profile", "/api/project/profile", {}, 30),
        ]
        if include_projects:
            calls.append(("projects", "/api/projects", {}, 30))
        extra, failures = client.get_many(calls, source=source)

        data: dict[str, Any] = {
            "api_version": health.get("api_version") or handle.api_version,
            "source": health.get("source") or source or handle.service_source,
            "service": health.get("service"),
            "ledger_ready": health.get("ledger_ready"),
            "input_kind": health.get("input_kind"),
            "workpaper_registry_total": health.get("workpaper_registry_total"),
            "snapshot": health.get("snapshot"),
            "summary": extra.get("ledger_summary", {}).get("summary"),
            "evidence_level": extra.get("ledger_summary", {}).get("evidence_level"),
            "evidence_definitions": extra.get("ledger_summary", {}).get("evidence_definitions"),
            "data_limitations": extra.get("ledger_summary", {}).get("data_limitations"),
            "ledger_snapshot": extra.get("ledger_summary", {}).get("snapshot"),
            "project": extra.get("project_profile"),
        }
        if include_projects:
            projects = extra.get("projects") or {}
            data["projects"] = projects.get("projects")
            data["project_current"] = projects.get("current")
            data["project_count"] = projects.get("count")
        if failures:
            data["partial_errors"] = failures
            notes.append("部分附加信息获取失败（见 partial_errors），核心账套状态仍然有效。")

        total = data.get("workpaper_registry_total")
        notes.append("workpaper_registry_total=0 表示该账套无底稿层（gbxml 常见），底稿类能力不可用。")
        return self._meta("audit_overview", handle, data, notes, source=source,
                          total=total, returned=total)

    # ------------------------------------------------------------------ #
    # 2. audit_trial_balance
    # ------------------------------------------------------------------ #
    def audit_trial_balance(self, args: dict[str, Any]) -> dict[str, Any]:
        source = str(args.get("source") or "").strip()
        handle = self.handle(source)
        client = self.client(source)
        params = {
            "code": args.get("code"),
            "level": args.get("level") or "all",
            "hide_zero": args.get("hide_zero"),
        }
        data = client.get("/api/ledger/accounts", params, source=source, timeout=120)
        limit = _limit(args.get("limit"))
        rows, cut = _trim(data.get("rows"), limit)
        server_total = int(data.get("total") or len(rows))
        data["rows"] = rows
        data["returned"] = len(rows)
        data["truncated"] = bool(data.get("truncated")) or cut
        if cut:
            data["note"] = (data.get("note") or "") + f"本次 limit={limit} 截断，仅回 {len(rows)}/{server_total} 行。"
        notes = [_CN_EN_NOTE]
        if data.get("limits"):
            notes.extend(str(item) for item in data["limits"])
        if not rows:
            data.setdefault("note", "所选条件无科目余额行（服务端未返回数据，非 0）")
        return self._meta("audit_trial_balance", handle, data, notes, source=source,
                          truncated=bool(data.get("truncated")),
                          returned=len(rows), total=server_total)

    # ------------------------------------------------------------------ #
    # 3. audit_account_ledger
    # ------------------------------------------------------------------ #
    def audit_account_ledger(self, args: dict[str, Any]) -> dict[str, Any]:
        source = str(args.get("source") or "").strip()
        handle = self.handle(source)
        client = self.client(source)
        mode = str(args.get("mode") or "gl")
        if mode not in ("gl", "detail"):
            raise WorkbenchAPIError(
                f"mode 参数非法：{mode!r}（须为 gl 或 detail）",
                hint="gl=总账按月汇总；detail=明细账逐笔",
                http_status=400, endpoint="(MCP 参数校验)", kind="invalid_parameter",
            )
        endpoint = "/api/ledger/detail" if mode == "detail" else "/api/ledger/gl"
        params: dict[str, Any] = {"code": args.get("code")}
        if mode == "detail":
            period = _check_period(str(args.get("period") or ""))
            params["period"] = period
        # 不替调用方补科目：缺 code 时让服务端返回 400，原样透传
        data = client.get(endpoint, params, source=source, timeout=120)
        limit = _limit(args.get("limit"))
        rows, cut = _trim(data.get("rows"), limit)
        total = int(data.get("total") or len(rows))
        data["rows"] = rows
        data["returned"] = len(rows)
        data["truncated"] = bool(cut)
        notes = [f"mode={mode}（{'明细账' if mode == 'detail' else '总账按月汇总'}）。"]
        if cut:
            data["note"] = (data.get("note") or "") + f"本次 limit={limit} 截断，仅回 {len(rows)}/{total} 行。"
        return self._meta("audit_account_ledger", handle, data, notes, source=source,
                          truncated=bool(cut), returned=len(rows), total=total)

    # ------------------------------------------------------------------ #
    # 4. audit_vouchers
    # ------------------------------------------------------------------ #
    def audit_vouchers(self, args: dict[str, Any]) -> dict[str, Any]:
        source = str(args.get("source") or "").strip()
        handle = self.handle(source)
        client = self.client(source)
        period = _check_period(str(args.get("period") or ""))
        limit = _limit(args.get("limit"), default=200)

        periods = client.get("/api/ledger/periods", source=source, timeout=60)
        available = periods.get("periods") or []
        if period and available and period not in available:
            raise WorkbenchAPIError(
                f"period={period} 不在该账套可用期间内（可用 {available[0]} ~ {available[-1]}）",
                hint="请使用 /api/ledger/periods 返回的期间；不会替你回退成全量凭证",
                http_status=400, endpoint="/api/ledger/periods", kind="invalid_parameter",
                data={"periods": available},
            )

        data = client.get(
            "/api/ledger/vouchers",
            {"code": args.get("code"), "voucher_id": args.get("voucher_id"), "period": period},
            source=source, timeout=180,
        )
        rows, cut = _trim(data.get("rows"), limit)
        total = int(data.get("total") or len(rows))
        data["rows"] = rows
        data["returned"] = len(rows)
        data["truncated"] = bool(data.get("truncated")) or cut
        data["periods"] = available
        data["period_min"] = periods.get("min")
        data["period_max"] = periods.get("max")
        if cut:
            data["note"] = (data.get("note") or "") + f"默认/指定 limit={limit} 截断，仅回 {len(rows)}/{total} 张凭证。"
        notes = ["凭证为按 VoucherID 分组的嵌套结构，体量偏大；请优先用 code/period 收窄。"]
        return self._meta("audit_vouchers", handle, data, notes, source=source,
                          truncated=bool(data.get("truncated")),
                          returned=len(rows), total=total)

    # ------------------------------------------------------------------ #
    # 5. audit_monthly_balance
    # ------------------------------------------------------------------ #
    def audit_monthly_balance(self, args: dict[str, Any]) -> dict[str, Any]:
        source = str(args.get("source") or "").strip()
        handle = self.handle(source)
        client = self.client(source)
        data = client.get(
            "/api/ledger/monthly",
            {"code": args.get("code"), "year": args.get("year")}, source=source, timeout=120,
        )
        limit = _limit(args.get("limit"))
        rows, cut = _trim(data.get("rows"), limit)
        total = int(data.get("total") or len(rows))
        data["rows"] = rows
        data["returned"] = len(rows)
        data["truncated"] = bool(data.get("truncated")) or cut
        notes = ["仅一级科目 × 月份，避免父子双计。"]
        if cut:
            data["note"] = (data.get("note") or "") + f"本次 limit={limit} 截断，仅回 {len(rows)}/{total} 行。"
        if not rows:
            data.setdefault("note", "该年度无分月发生额（服务端明确空态，不代表余额为 0）")
        return self._meta("audit_monthly_balance", handle, data, notes, source=source,
                          truncated=bool(data.get("truncated")),
                          returned=len(rows), total=total)

    # ------------------------------------------------------------------ #
    # 6. audit_statements
    # ------------------------------------------------------------------ #
    def audit_statements(self, args: dict[str, Any]) -> dict[str, Any]:
        source = str(args.get("source") or "").strip()
        handle = self.handle(source)
        client = self.client(source)
        view = str(args.get("view") or "summary")
        basis = str(args.get("basis") or "")
        if view not in ("summary", "full"):
            raise WorkbenchAPIError(
                f"view 参数非法：{view!r}（须为 summary 或 full）",
                hint="默认 summary 只回行数与勾稽结论",
                http_status=400, endpoint="(MCP 参数校验)", kind="invalid_parameter",
            )
        if basis and basis not in ("audited", "unaudited"):
            raise WorkbenchAPIError(
                f"basis 参数非法：{basis!r}（须为 audited 或 unaudited）",
                hint="审定口径=含调整分录；未审口径=不含",
                http_status=400, endpoint="(MCP 参数校验)", kind="invalid_parameter",
            )
        data = client.get(
            "/api/statements",
            {"basis": args.get("basis"), "system": args.get("system")},
            source=source, timeout=180,
        )
        notes = [f"口径：{data.get('basis')}（{data.get('basis_note') or '—'}）。"]
        if data.get("limits"):
            notes.extend(str(item) for item in data["limits"])

        statements = ("balance_sheet", "income_statement", "cash_flow_statement", "cash_flow_detail")
        if view == "summary":
            summary: dict[str, Any] = {}
            for key in statements:
                block = data.get(key) or {}
                summary[key] = {
                    "total": block.get("total"),
                    "note": block.get("note") or "",
                    "columns": sorted({col for row in (block.get("rows") or [])[:1]
                                       for col in (row.keys() if isinstance(row, dict) else [])}),
                }
            data["summary"] = summary
            for key in statements:
                data.pop(key, None)
            notes.append("view=summary 只回各表行数与勾稽结论；需要完整表体请传 view=full。")
            returned = sum(int((block or {}).get("total") or 0) for block in summary.values())
            total = returned
        else:
            returned = sum(int((data.get(key) or {}).get("total") or 0) for key in statements)
            total = returned
        return self._meta("audit_statements", handle, data, notes, source=source,
                          returned=returned, total=total)

    # ------------------------------------------------------------------ #
    # 7. audit_recon
    # ------------------------------------------------------------------ #
    def audit_recon(self, args: dict[str, Any]) -> dict[str, Any]:
        source = str(args.get("source") or "").strip()
        scope = str(args.get("scope") or "all")
        if scope not in ("checklist", "misstatement", "source_compare", "all"):
            raise WorkbenchAPIError(
                f"scope 参数非法：{scope!r}（须为 checklist/misstatement/source_compare/all）",
                hint="口径较多时先用 scope=all",
                http_status=400, endpoint="(MCP 参数校验)", kind="invalid_parameter",
            )
        handle = self.handle(source)
        client = self.client(source)
        limit = _limit(args.get("limit"))

        wanted: list[tuple[str, str, float]] = []
        if scope in ("checklist", "all"):
            wanted.append(("checklist", "/api/recon/checklist", 120))
        if scope in ("misstatement", "all"):
            wanted.append(("misstatement", "/api/misstatement", 180))
        if scope in ("source_compare", "all"):
            wanted.append(("source_compare", "/api/checkerrmsg", 180))

        data: dict[str, Any] = {}
        notes: list[str] = []
        failures: list[dict[str, Any]] = []
        total = 0
        returned = 0
        truncated = False
        for key, endpoint, timeout in wanted:
            try:
                block = client.get(endpoint, source=source, timeout=timeout)
            except WorkbenchAPIError as exc:
                failures.append({"key": key, "endpoint": endpoint, "error": str(exc),
                                 "hint": exc.hint, "http_status": exc.http_status})
                continue
            # 不同口径的行数组键不同：checklist/checkerrmsg 用 rows，misstatement 用 candidates
            if isinstance(block.get("rows"), list):
                list_key = "rows"
            elif isinstance(block.get("candidates"), list):
                list_key = "candidates"
            else:
                list_key = ""
            rows = block.get(list_key) if list_key else []
            rows, cut = _trim(rows, limit)
            if list_key:
                block[list_key] = rows
                block["returned"] = len(rows)
            block_total = block.get("total")
            if block_total is None:
                summary_block = block.get("summary") or {}
                block_total = summary_block.get("候选条数") if isinstance(summary_block, dict) else None
            block_total = int(block_total or len(rows))
            total += block_total
            returned += len(rows)
            truncated = truncated or cut or bool(block.get("truncated"))
            if cut:
                block["note"] = (block.get("note") or "") + f"本次 limit={limit} 截断，仅回 {len(rows)}/{block_total} 行。"
            data[key] = block
            if key == "source_compare":
                notes.append("source_compare 是原版 CheckErrMsg 留下的两侧数值，属唯一第三方口径。")
                summary = block.get("summary") or {}
                if not summary:
                    notes.append("source_compare 的 summary 为空：该账套可能无底稿层（CheckErrMsg 不可用）。")
                elif "不可比" in str(summary.get("结论") or ""):
                    notes.append(f"source_compare 结论：{summary.get('结论')}（未做逐值对账，非'对账通过'）。")
            if key == "checklist" and block.get("reason"):
                notes.append(f"勾稽清单原因：{block['reason']}")
            if key == "checklist" and not (block.get("rows") or []) and not block.get("reason"):
                notes.append("勾稽核查清单为空：服务端未返回失败项，也未给出 reason（不做原因推断）。")
        if failures:
            data["partial_errors"] = failures
            notes.append("部分口径获取失败（见 partial_errors），未用 0 或空表顶替。")
        if not data:
            raise WorkbenchAPIError(
                "audit_recon 没有取得任何口径的数据",
                hint="请检查 scope 取值与账套是否就绪",
                endpoint="(aggregate)", kind="empty_result",
            )
        return self._meta("audit_recon", handle, data, notes, source=source,
                          truncated=truncated, returned=returned, total=total)

    # ------------------------------------------------------------------ #
    # 8. audit_materiality
    # ------------------------------------------------------------------ #
    def audit_materiality(self, args: dict[str, Any]) -> dict[str, Any]:
        source = str(args.get("source") or "").strip()
        handle = self.handle(source)
        client = self.client(source)
        pm = args.get("pm")
        if pm is not None:
            try:
                pm_value = float(pm)
            except (TypeError, ValueError):
                raise WorkbenchAPIError(
                    f"pm 参数非法：{pm!r}（须为数值）", hint="pm 为正数金额，如 120000",
                    http_status=400, endpoint="(MCP 参数校验)", kind="invalid_parameter",
                ) from None
            if not (pm_value > 0) or pm_value != pm_value or pm_value in (float("inf"),):
                raise WorkbenchAPIError(
                    f"pm 参数非法：{pm!r}（须为正数）", hint="pm 为正数金额，如 120000",
                    http_status=400, endpoint="(MCP 参数校验)", kind="invalid_parameter",
                )
        data = client.get("/api/materiality", {"pm": pm, "tier": args.get("tier")},
                          source=source, timeout=120)
        gate = data.get("gate") or {}
        notes: list[str] = []
        if not data.get("benchmarks"):
            notes.append("benchmarks 为空：该账套无科目审定表入口（gbxml 常见），属预期空态而非故障。")
        if gate and gate.get("formal_execution_allowed") is not True:
            notes.append("重要性未确认/门禁未通过：不得声称审计报告可以正式出具。")
        return self._meta("audit_materiality", handle, data, notes, source=source, total=1, returned=1)


    # ------------------------------------------------------------------ #
    # 9. audit_aux
    # ------------------------------------------------------------------ #
    def audit_aux(self, args: dict[str, Any]) -> dict[str, Any]:
        source = str(args.get("source") or "").strip()
        action = str(args.get("action") or "dimensions")
        if action not in ("dimensions", "objects", "object", "ledger"):
            raise _param_error(f"action 参数非法：{action!r}"
                               "（须为 dimensions/objects/object/ledger）")
        dim = str(args.get("dim") or "").strip()
        code = str(args.get("code") or "").strip()
        if action in ("objects", "object", "ledger") and not dim:
            raise _param_error("缺少 dim（辅助核算维度）",
                               "可先 action=dimensions 查看该账套可用维度")
        if action in ("object", "ledger") and not code:
            raise _param_error("缺少 code（辅助对象编码）", "可用 action=objects 先查对象编码")
        period = _check_period(str(args.get("period") or "")) if action == "ledger" else ""
        limit = _limit(args.get("limit"))

        endpoint = {
            "dimensions": "/api/aux/dimensions",
            "objects": "/api/aux/objects",
            "object": "/api/aux/object",
            "ledger": "/api/aux/ledger",
        }[action]
        params: dict[str, Any] = {}
        if action == "objects":
            params = {"dim": dim, "q": args.get("q"), "limit": limit}
        elif action == "object":
            params = {"dim": dim, "code": code}
        elif action == "ledger":
            params = {"dim": dim, "code": code, "account": args.get("account"),
                      "period": period, "limit": limit}

        handle = self.handle(source)
        data = self.client(source).get(endpoint, params, source=source, timeout=120)
        list_key = "rows" if isinstance(data.get("rows"), list) else (
            "dimensions" if isinstance(data.get("dimensions"), list) else "")
        rows = (data.get(list_key) or []) if list_key else []
        rows, cut = _trim(rows, limit if action in ("objects", "ledger") else None)
        if list_key and cut:
            data[list_key] = rows
        total = int(data.get("total") or len(rows))
        notes: list[str] = []
        reason = str(data.get("empty_reason") or "").strip()
        if reason:
            notes.append(f"空态原因：{reason}")
        if not rows and not reason:
            notes.append("服务端返回空结果且未给出 empty_reason（不做原因推断）。")
        if cut:
            data["note"] = (data.get("note") or "") + f"本次 limit={limit} 截断，仅回 {len(rows)}/{total} 行。"
        return self._meta("audit_aux", handle, data, notes, source=source,
                          truncated=bool(cut), returned=len(rows), total=total)

    # ------------------------------------------------------------------ #
    # 10. audit_analysis
    # ------------------------------------------------------------------ #
    def audit_analysis(self, args: dict[str, Any]) -> dict[str, Any]:
        source = str(args.get("source") or "").strip()
        action = str(args.get("action") or "catalog")
        if action not in ("catalog", "run"):
            raise _param_error(f"action 参数非法：{action!r}（须为 catalog 或 run）")
        handle = self.handle(source)
        client = self.client(source)

        if action == "catalog":
            data = client.get("/api/analysis/catalog", source=source, timeout=60)
            items = data.get("items") or []
            notes = [f"共 {data.get('total', len(items))} 个可用分析；"
                     f"不可用 {len(data.get('unavailable') or [])} 项（见 unavailable）。"]
            return self._meta("audit_analysis", handle, data, notes, source=source,
                              returned=len(items), total=len(items))

        kind = str(args.get("kind") or "").strip()
        if not kind:
            raise _param_error("action=run 时必须提供 kind", "先 action=catalog 查看可用 kind")
        params = args.get("params") or {}
        if not isinstance(params, dict):
            raise _param_error("params 必须是 JSON 对象（键名取自 catalog 的 params 声明）")
        query: dict[str, Any] = {"kind": kind}
        for key, value in params.items():
            query[str(key)] = value
        data = client.get("/api/analysis", query, source=source, timeout=180)
        limit = _limit(args.get("limit"))
        rows, cut = _trim(data.get("rows"), limit)
        total = int(data.get("total") or len(rows))
        if isinstance(data.get("rows"), list):
            data["rows"] = rows
            data["returned"] = len(rows)
            data["truncated"] = bool(data.get("truncated")) or cut
        notes = []
        reason = str(data.get("empty_reason") or "").strip()
        if reason:
            notes.append(f"空态原因：{reason}")
        for item in data.get("notes") or []:
            notes.append(str(item))
        if cut:
            data["note"] = (data.get("note") or "") + f"本次 limit={limit} 截断，仅回 {len(rows)}/{total} 行。"
        return self._meta("audit_analysis", handle, data, notes, source=source,
                          truncated=bool(data.get("truncated")), returned=len(rows), total=total)

    # ------------------------------------------------------------------ #
    # 11. audit_report
    # ------------------------------------------------------------------ #
    def audit_report(self, args: dict[str, Any]) -> dict[str, Any]:
        source = str(args.get("source") or "").strip()
        part = str(args.get("part") or "both")
        if part not in ("draft", "notes", "both"):
            raise _param_error(f"part 参数非法：{part!r}（须为 draft/notes/both）")
        handle = self.handle(source)
        client = self.client(source)

        calls: list[tuple[str, str, dict[str, Any], float]] = []
        if part in ("draft", "both"):
            calls.append(("report", "/api/report", {"is_test": args.get("is_test")}, 180))
        if part in ("notes", "both"):
            calls.append(("notes", "/api/notes", {}, 180))
        blocks, failures = client.get_many(calls, source=source)
        if failures and len(failures) == len(calls):
            first = failures[0]
            raise WorkbenchAPIError(first["error"], hint=first["hint"],
                                    http_status=first["http_status"], endpoint=first["endpoint"])

        data: dict[str, Any] = {"part": part}
        notes: list[str] = []
        if "report" in blocks:
            draft = blocks["report"]
            data["report"] = draft
            gate = draft.get("gate") if isinstance(draft.get("gate"), dict) else {}
            if gate and gate.get("ready") is not True:
                reasons = gate.get("reasons") or gate.get("reason") or ""
                notes.append(f"报告门禁未通过：{reasons}（草稿仅供审阅，不得声称可出具）。")
            markdown = draft.get("markdown") or ""
            data["markdown_chars"] = len(str(markdown))
        if "notes" in blocks:
            notes_block = blocks["notes"]
            data["notes"] = notes_block
            unresolved = notes_block.get("unresolved") or []
            warnings = notes_block.get("warnings") or []
            notes.append(f"附注：未解决 {_count(unresolved)} 项、警告 {_count(warnings)} 项。")
            data["notes_markdown_chars"] = len(str(notes_block.get("markdown") or ""))
        if failures:
            data["partial_errors"] = failures
            notes.append("部分内容获取失败（见 partial_errors），未用空内容顶替。")
        # report/notes 的顶层无统一 snapshot；meta.snapshot 允许为 null
        return self._meta("audit_report", handle, data, notes, source=source,
                          total=len(blocks), returned=len(blocks))

    # ------------------------------------------------------------------ #
    # 12. audit_workpapers
    # ------------------------------------------------------------------ #
    _WP_ACTIONS = {
        "index": "/api/workpaper/index", "summary": "/api/workpaper/summary",
        "detail": "/api/workpaper/detail", "item": "/api/workpaper/item",
        "refs": "/api/workpaper/refs", "workspace": "/api/workpaper/workspace",
        "coverage": "/api/workpaper/coverage", "gaps": "/api/workpaper/gaps",
        "masters": "/api/workpaper/masters", "edit_log": "/api/workpaper/edit-log",
        "state": "/api/workpaper/state", "editable": "/api/workpaper/editable",
    }
    _WP_NEED_ID = ("item", "refs", "workspace", "edit_log", "editable")

    def audit_workpapers(self, args: dict[str, Any]) -> dict[str, Any]:
        source = str(args.get("source") or "").strip()
        action = str(args.get("action") or "index")
        if action not in self._WP_ACTIONS:
            raise _param_error(f"action 参数非法：{action!r}（须为 {'/'.join(self._WP_ACTIONS)}）")
        wid = str(args.get("id") or "").strip()
        if action in self._WP_NEED_ID and not wid:
            raise _param_error(f"action={action} 时必须提供 id（底稿 ID，整数）")
        limit = _limit(args.get("limit"))

        params: dict[str, Any] = {}
        if action in self._WP_NEED_ID:
            params["id"] = wid
        if action == "masters":
            params["kind"] = args.get("kind")
        handle = self.handle(source)
        client = self.client(source)
        data = client.get(self._WP_ACTIONS[action], params, source=source, timeout=180)

        notes: list[str] = []
        truncated = bool(data.get("truncated"))
        returned = 0
        total = 0
        if isinstance(data.get("rows"), list):
            rows, cut = _trim(data["rows"], limit)
            data["rows"] = rows
            data["returned"] = len(rows)
            data["truncated"] = truncated or cut
            truncated = bool(data["truncated"])
            returned = len(rows)
            total = int(data.get("total") or len(rows))
            if cut:
                data["note"] = (data.get("note") or "") + f"本次 limit={limit} 截断，仅回 {len(rows)}/{total} 行。"
        elif isinstance(data.get("sheets"), dict):
            trimmed = {}
            for name, block in data["sheets"].items():
                block_rows, cut = _trim((block or {}).get("rows"), limit)
                if cut:
                    notes.append(f"明细表「{name}」按 limit 截断，仅回 {len(block_rows)} 行。")
                    truncated = True
                trimmed[name] = {**(block or {}), "rows": block_rows,
                                 "returned": len(block_rows),
                                 "total": int((block or {}).get("total") or len(block_rows))}
            data["sheets"] = trimmed
            returned = total = int(data.get("count") or len(trimmed))
        elif isinstance(data.get("cells"), list):
            returned = total = len(data["cells"])
        else:
            total = int(data.get("total") or 0)
            returned = total

        attrs = data.get("attrs") if isinstance(data.get("attrs"), dict) else {}
        reason = str(data.get("reason") or data.get("empty_reason")
                     or attrs.get("reason") or "").strip()
        if reason:
            notes.append(f"空态原因：{reason}")
        empty_lists = [key for key in ("rows", "documents", "cells")
                       if isinstance(data.get(key), list) and not data[key]]
        if empty_lists and not reason:
            notes.append("服务端返回空结果且未给出 reason；gbxml 账套无底稿层时属预期，"
                         "但不在此处替服务端下结论。")
        if action == "masters" and not (data.get("rows") or []):
            notes.append("未发现底稿母版（masters 为空）。")
        return self._meta("audit_workpapers", handle, data, notes, source=source,
                          truncated=truncated, returned=returned, total=total)

    # ------------------------------------------------------------------ #
    # 13. audit_evidence
    # ------------------------------------------------------------------ #
    def audit_evidence(self, args: dict[str, Any]) -> dict[str, Any]:
        source = str(args.get("source") or "").strip()
        action = str(args.get("action") or "list")
        if action not in ("list", "item", "attachments"):
            raise _param_error(f"action 参数非法：{action!r}（须为 list/item/attachments）")
        handle = self.handle(source)
        client = self.client(source)
        notes: list[str] = []

        if action == "list":
            data = client.get("/api/docs", source=source, timeout=60)
            documents = data.get("documents") or []
            stats = data.get("stats") or {}
            if not documents:
                notes.append("尚未摄取任何证据文档（documents=[]，stats.documents=0）。")
            return self._meta("audit_evidence", handle, data, notes, source=source,
                              returned=len(documents), total=int(stats.get("documents") or len(documents)))

        if action == "item":
            doc_id = str(args.get("id") or "").strip()
            if not doc_id:
                raise _param_error("action=item 时必须提供 id（证据文档 ID）")
            data = client.get("/api/docs/item", {"id": doc_id}, source=source, timeout=120)
            max_chars = int(args.get("max_chars") or 4000)
            text = data.get("text")
            if isinstance(text, str) and len(text) > max_chars:
                data["text"] = text[:max_chars]
                data["text_truncated"] = True
                data["text_total_chars"] = len(text)
                notes.append(f"正文字段按 max_chars={max_chars} 截断（原文 {len(text)} 字符），"
                             "需要全文请调大 max_chars。")
            elif isinstance(text, str):
                data["text_truncated"] = False
                data["text_total_chars"] = len(text)
            if int(data.get("chars") or 0) == 0:
                notes.append("该文档正文字符数为 0（可能为扫描件且未完成 OCR）。")
            return self._meta("audit_evidence", handle, data, notes, source=source,
                              returned=1, total=1)

        wp_id = str(args.get("workpaper_id") or "").strip()
        if not wp_id:
            raise _param_error("action=attachments 时必须提供 workpaper_id")
        data = client.get("/api/docs/attachments", {"workpaper_id": wp_id},
                          source=source, timeout=60)
        documents = data.get("documents") or []
        if not documents:
            notes.append(f"底稿 {wp_id} 尚未挂接任何证据文档。")
        return self._meta("audit_evidence", handle, data, notes, source=source,
                          returned=len(documents), total=len(documents))

    # ------------------------------------------------------------------ #
    # 14. audit_delivery_status
    # ------------------------------------------------------------------ #
    def audit_delivery_status(self, args: dict[str, Any]) -> dict[str, Any]:
        source = str(args.get("source") or "").strip()
        handle = self.handle(source)
        client = self.client(source)
        blocks, failures = client.get_many([
            ("pack", "/api/workpaper/pack", {}, 60),
            ("archive", "/api/workpaper/archive", {}, 60),
            ("manifest", "/api/archive/manifest", {}, 60),
        ], source=source)
        if not blocks:
            first = failures[0]
            raise WorkbenchAPIError(first["error"], hint=first["hint"],
                                    http_status=first["http_status"], endpoint=first["endpoint"])

        notes: list[str] = []
        for item in (blocks.get("pack") or {}).get("notes") or []:
            notes.append(str(item))
        archive = blocks.get("archive") or {}
        if archive and archive.get("archived") is not True:
            notes.append("尚未登记归档（archived=false）。")
        manifest = blocks.get("manifest") or {}
        if manifest and manifest.get("available") is not True:
            notes.append("尚无 L1 归档清单（manifest.available=false）。")
        if failures:
            blocks["partial_errors"] = failures
            notes.append("部分交付状态读取失败（见 partial_errors）。")
        data = {
            "pack": blocks.get("pack"),
            "archive": blocks.get("archive"),
            "manifest": blocks.get("manifest"),
            "available": bool(manifest.get("available")),
        }
        if failures:
            data["partial_errors"] = failures
        data["notes"] = notes
        # 取底稿包快照作为整体版本证据；没有则为 null
        snapshot = (blocks.get("pack") or {}).get("snapshot")
        if isinstance(snapshot, dict):
            data["snapshot"] = snapshot
        return self._meta("audit_delivery_status", handle, data, notes, source=source,
                          total=3, returned=len(blocks))


def build_handlers(ctx: ToolContext) -> dict[str, Any]:
    return {
        "audit_overview": ctx.audit_overview,
        "audit_trial_balance": ctx.audit_trial_balance,
        "audit_account_ledger": ctx.audit_account_ledger,
        "audit_vouchers": ctx.audit_vouchers,
        "audit_monthly_balance": ctx.audit_monthly_balance,
        "audit_statements": ctx.audit_statements,
        "audit_recon": ctx.audit_recon,
        "audit_materiality": ctx.audit_materiality,
        "audit_aux": ctx.audit_aux,
        "audit_analysis": ctx.audit_analysis,
        "audit_report": ctx.audit_report,
        "audit_workpapers": ctx.audit_workpapers,
        "audit_evidence": ctx.audit_evidence,
        "audit_delivery_status": ctx.audit_delivery_status,
    }


__all__ = ["ToolContext", "build_handlers", "EXPECTED_API_VERSION", "ServiceError"]
