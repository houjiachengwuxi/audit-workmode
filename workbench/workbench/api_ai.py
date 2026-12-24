# -*- coding: utf-8 -*-
"""AI 操作层 API：受控证据 Copilot + 智能体工作流后台任务。

设计参照 ``FinancialAuditAgent`` 的生产基线：

1. **模型不直接读原文件**：后端先取数、裁剪、编号，形成"受控证据包"；
2. **模型只做判断**：风险等级、程序建议、差异归因、底稿结论；
3. **严格 Schema**：结构化输出经 pydantic 校验，失败即显式报错，不猜；
4. **不许自动过账**：调整只产出"建议 + 待办"，绝不直接写账；
5. **MOCK 明确标记**：未配密钥或端点不可达时，返回 ``is_mock=True``，内容不采信。

端点
----
- ``POST /api/ai/chat``    受控证据问答（单轮，返回答案 + 证据引用 + 建议动作）
- ``POST /api/agent/run``  启动智能体工作流（后台线程）
- ``GET  /api/agent/status`` 查询工作流状态（节点轨迹 / 阶段 / findings 数）
- ``GET  /api/agent/events`` 事件流（JSON 数组快照，供前端轮询式"流"展示）

所有端点只读账套；不修改任何源数据。
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from typing import Any, Iterator, Optional

from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

__all__ = [
    "AiChatRequest",
    "AiChatAnswer",
    "ep_ai_chat",
    "stream_ai_chat",
    "ep_chat_sessions",
    "ep_chat_session",
    "ep_post_chat_session_rename",
    "ep_post_chat_session_delete",
    "ep_post_chat_tool_event",
    "ep_chat_export",
    "ep_agent_run",
    "ep_agent_status",
    "ep_agent_events",
]


# --------------------------------------------------------------------------- #
# 数据契约
# --------------------------------------------------------------------------- #
class AiChatRequest(BaseModel):
    """AI 问答入参。"""

    question: str = Field(..., min_length=1, max_length=2000)
    workpaper_id: Optional[int] = Field(None, description="当前底稿 ID（可选，用于聚焦证据）")
    account: Optional[str] = Field(None, description="当前科目代码（可选）")
    view: Optional[str] = Field(None, description="当前界面视图：workpaper/ledger/recon")
    history: list[dict[str, str]] = Field(default_factory=list, description="最近若干轮对话")
    session_id: Optional[str] = Field(
        None, description="会话 ID（省略则新建会话；给出但会话不存在时报错）"
    )
    snapshot_id: Optional[str] = Field(
        None,
        description="账套快照 ID（首轮绑定到会话；与已绑定快照不一致时 fail-closed）",
    )
    use_tools: bool = Field(
        False,
        description="是否启用只读工具回填循环（非流式 /api/ai/chat 生效；SSE 暂不支持）",
    )
    todo_id: Optional[str] = Field(
        None, description="armed 会话答复的待办编号（human-answer-todo，D-0006）"
    )
    todo_permit: Optional[str] = Field(
        None, description="一次性答复许可（arm 时签发；宿主校验消费，AI 无答复能力）"
    )
    actor: Optional[str] = Field(None, description="人工操作者标识（答复记录显示用）")


class EvidenceItem(BaseModel):
    """一条受控证据（编号 + 类型 + 摘要 + 出处）。"""

    ref: str
    kind: str
    title: str
    content: str
    source: str


class AiChatAnswer(BaseModel):
    """AI 问答出参。"""

    answer: str
    risk_level: Optional[str] = None
    suggestions: list[str] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list)
    evidence: list[EvidenceItem] = Field(default_factory=list)
    is_mock: bool = False
    model: str = ""
    stats: dict[str, int] = Field(default_factory=dict)
    elapsed_ms: int = 0
    warnings: list[str] = Field(default_factory=list)
    session_id: str = ""
    message_id: str = ""


# --------------------------------------------------------------------------- #
# 受控证据构建
# --------------------------------------------------------------------------- #
def _money(value: Any) -> str:
    try:
        return f"{float(value):,.2f}"
    except (TypeError, ValueError):
        return "-"


def _build_evidence(source: str, *, workpaper_id: Optional[int], account: Optional[str]) -> list[EvidenceItem]:
    """构建受控证据包（编号 E1..En）。全部来自确定性引擎，不含模型生成内容。"""
    from workbench.data.loader import load_auto
    from workbench.engine.ledger import LedgerView

    items: list[EvidenceItem] = []
    ledger = load_auto(source)
    summary = ledger.summary() if hasattr(ledger, "summary") else {}
    items.append(
        EvidenceItem(
            ref="E1",
            kind="账套概况",
            title="账套规模",
            content=(
                f"科目 {summary.get('accounts', '-')} / 余额 {summary.get('balances', '-')} / "
                f"凭证 {summary.get('vouchers', '-')} / 试算表 {summary.get('trial_balance', '-')} / "
                f"调整 {summary.get('adjustments', '-')} / 底稿 {summary.get('workpapers', '-')}"
            ),
            source=f"账套：{source}",
        )
    )

    view = LedgerView.from_ledger(ledger)

    # 试算表关键项目（按金额绝对值取前 12，附未审→审定）
    tb = getattr(ledger, "trial_balance", None)
    key_rows: list[str] = []
    if tb is not None and hasattr(tb, "columns") and len(tb):
        cols = set(tb.columns)
        item_col = "Item" if "Item" in cols else ("AuditItemName" if "AuditItemName" in cols else None)
        if item_col:
            frame = tb.copy()
            for c in ("QM", "QMAdjusted"):
                if c in frame.columns:
                    frame[c] = frame[c].fillna(0).astype(float)
                else:
                    frame[c] = 0.0
            frame["_mag"] = frame[["QM", "QMAdjusted"]].abs().max(axis=1)
            frame = frame[frame["_mag"] > 0].sort_values("_mag", ascending=False).head(12)
            for _, row in frame.iterrows():
                name = str(row.get(item_col) or "").strip()
                if not name:
                    continue
                key_rows.append(
                    f"{name}：未审 {_money(row.get('QM'))} → 审定 {_money(row.get('QMAdjusted'))}"
                )
    if key_rows:
        items.append(
            EvidenceItem(
                ref="E2", kind="试算平衡表", title="主要报表项目（按金额排序，未审→审定）",
                content="；".join(key_rows), source="TrialBalance（审计报表口径）",
            )
        )

    # 调整台账（完整列示，供风险判断）
    adj = getattr(ledger, "adjustments", None)
    if adj is not None and hasattr(adj, "columns") and len(adj):
        lines = []
        for _, a in adj.head(20).iterrows():
            lines.append(
                f"{a.get('AdjustNo', '')}（类型{a.get('AdjustType', '')}，期间{a.get('AdjustPeriod', '')}）"
                f"{a.get('KMCode', '')} {a.get('KM1', '')} 借{_money(a.get('JF', 0))}"
                f" 贷{_money(a.get('DF', 0))} → {a.get('ReportItemName', '') or '-'}"
                f"｜原因：{str(a.get('AdjustReason', '') or '')[:40]}"
            )
        items.append(
            EvidenceItem(
                ref="E3", kind="审计调整", title="调整分录台账（含调整原因）",
                content="；".join(lines), source="Adjustment（10 条 / 5 组）",
            )
        )

    # 科目余额（若指定）
    if account:
        try:
            qc = view.get_field("QC", account, 12)
            qm = view.get_field("QMYE", account, 12)
            items.append(
                EvidenceItem(
                    ref="E4", kind="科目余额", title=f"科目 {account}",
                    content=f"期末余额 {_money(qm)}；期初 {_money(qc)}",
                    source=f"LedgerView.get_field({account})",
                )
            )
        except Exception as exc:  # noqa: BLE001 - 证据缺失要显式记录
            items.append(
                EvidenceItem(
                    ref="E4", kind="科目余额", title=f"科目 {account}",
                    content=f"取数失败：{type(exc).__name__}: {exc}", source="LedgerView",
                )
            )

    # 指定底稿的命名区域
    if workpaper_id is not None:
        try:
            from workbench.engine.workpaper_export import WorkpaperExporter

            exporter = WorkpaperExporter.from_ledger(ledger)
            detail = exporter.list_workpapers()
            row = detail[detail["底稿ID"] == workpaper_id] if "底稿ID" in detail.columns else None
            name = str(row.iloc[0]["底稿名称"]) if row is not None and len(row) else str(workpaper_id)
            items.append(
                EvidenceItem(
                    ref="E5", kind="底稿", title=f"底稿 {workpaper_id} {name}",
                    content="底稿已注册；具体区域值可通过 /api/workpaper/detail 获取",
                    source="Workpaper 注册表",
                )
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("底稿证据构建失败：%s", exc)

    # 客户提供资料（已摄取文档）与底稿附件——让 PBC 资料真正进入 AI 推理
    try:
        from workbench.doc_evidence import DocStore

        store = DocStore(source)
        docs = store.list_docs()

        def _snippet(doc_id: str, limit: int = 360) -> str:
            """取文档的**结构化事实**（优先）或正文摘要，供模型判断。"""
            try:
                payload = store.get(doc_id)
            except Exception:  # noqa: BLE001 - 单份损坏不影响其它
                return ""
            facts = payload.get("facts")
            if isinstance(facts, dict) and facts:
                import json as _json

                text = _json.dumps(facts, ensure_ascii=False)
            else:
                text = str(payload.get("text") or "")
            text = " ".join(text.split())
            return text[:limit]

        if docs:
            lines = []
            for d in docs[:6]:
                did = str(d.get("doc_id") or "")
                title = str(
                    d.get("file_name")
                    or d.get("title")
                    or d.get("filename")
                    or d.get("name")
                    or did
                )
                chars = d.get("chars") or 0
                flag = "，需 OCR" if d.get("needs_ocr") else ""
                snippet = _snippet(did)
                if snippet:
                    lines.append(f"{title}（{chars} 字{flag}）：{snippet}")
                else:
                    lines.append(f"{title}（{chars} 字{flag}；未取到正文）")
            items.append(
                EvidenceItem(
                    ref="E6",
                    kind="客户资料",
                    title=f"已摄取文档 {len(docs)} 份（前 {min(len(docs), 6)} 份含内容摘要）",
                    content="\n".join(lines),
                    source="DocStore.get（正文/结构化事实摘要）",
                )
            )
        if workpaper_id is not None:
            atts = store.attachments_of(workpaper_id)
            if atts:
                lines = []
                for a in atts[:8]:
                    did = str(a.get("doc_id") or "")
                    name = str(a.get("file_name") or did)
                    snippet = _snippet(did, 260)
                    lines.append(f"{name}：{snippet}" if snippet else f"{name}（未取到正文）")
                items.append(
                    EvidenceItem(
                        ref="E7",
                        kind="底稿附件",
                        title=f"底稿 {workpaper_id} 附件 {len(atts)} 份（含内容摘要）",
                        content="\n".join(lines),
                        source="DocStore.attachments_of + get",
                    )
                )

        # E8：按白皮书附录 A.2 做资料齐备性核查
        try:
            from workbench.engine.pbc import evaluate as pbc_evaluate
            from workbench.engine.pbc import summarize as pbc_summarize

            report = pbc_evaluate(docs)
            if report.total:
                if report.status == "docs_not_ingested":
                    title = "PBC 核查：未执行资料摄取，齐备性未评估"
                else:
                    title = f"PBC 核查 {report.provided}/{report.total}（缺 {report.missing} 项）"
                items.append(
                    EvidenceItem(
                        ref="E8",
                        kind="资料齐备性",
                        title=title,
                        content=pbc_summarize(report),
                        source="白皮书附录A.2 资料核查指令库",
                    )
                )
        except Exception as exc:  # noqa: BLE001 - 清单缺失不阻断问答
            logger.debug("PBC 核查失败：%s", exc)
    except Exception as exc:  # noqa: BLE001 - 无文档库属正常状态，不阻断问答
        logger.debug("文档证据读取失败：%s", exc)

    return items


def _render_evidence(evidence: list[EvidenceItem]) -> str:
    return "\n".join(
        f"[{e.ref}]（{e.kind}）{e.title}\n    {e.content}\n    出处：{e.source}"
        for e in evidence
    )


# --------------------------------------------------------------------------- #
# 系统提示词（行为铁律）
# --------------------------------------------------------------------------- #
SYSTEM_PROMPT = """你是严谨的中国注册会计师（CPA）审计助手，服务对象是执业审计师。

【铁律】
1. 只能使用下方"受控证据"中的事实。证据没写的数字、科目、结论，一律不得编造。
2. 证据不足以支撑结论时，必须明确说"证据不足，建议补充XX程序/资料"，不得猜测。
3. 金额一律引用证据原文，不得自行推算新金额；如需计算，须写出算式且仅用证据内的数。
4. 不得建议"直接过账""自动调整入账"；调整只能作为"审计建议"，须经被审计单位确认与项目组复核。
5. 涉及重大错报风险、持续经营、舞弊迹象时，必须明确提示"需项目合伙人关注"。
6. 回答用中文，结构清晰；先给结论，再给依据（引用证据编号），最后给下一步动作。
7. E6/E7 是**客户提供资料**（合同/发票/对账单/扫描件）的正文或结构化事实摘要；
   引用合同条款、付款条件、金额时必须标注 [E6]/[E7]；摘要中没写的内容不得臆测，
   应说明"合同摘要未覆盖该条款，建议调阅原文"。
8. E8 是按白皮书附录 A.2 做的**资料齐备性核查**；若 E8 显示缺 P0/P1 项，
   必须把"向客户索取该资料"列入建议动作，并说明缺失会影响哪些认定/程序。

【输出格式】
- 结论：一句话
- 依据：逐条列出，必须带 [E1]/[E2] 之类证据编号
- 建议动作：2-5 条可执行动作
- 风险等级：高 / 中 / 低（若问题不涉及风险判断，写"不适用"）
"""


# --------------------------------------------------------------------------- #
# 端点：AI 问答
# --------------------------------------------------------------------------- #
def _prepare_chat(config: Any, body: dict[str, Any], source: str = "") -> dict[str, Any]:
    """单轮/流式共用的会话准备：会话绑定、证据包与上下文消息。

    返回的 ``messages`` **不含**本轮用户消息；``user_content`` 为带焦点信息的
    用户输入，由调用方自行追加，避免单轮与流式各写一份。
    """
    req = AiChatRequest.model_validate(body)

    from workbench.agents.llm import build_llm_client
    from workbench.chat.store import ChatSessionError

    # 会话按请求口径项目分区（pine-pi AC-24/28）；证据/待办同口径，防跨项目泄漏
    request_source = str(source or getattr(config, "source", "") or "")
    store = _chat_store(request_source)
    if req.session_id:
        # 显式指定会话时必须存在：fail-closed，绝不静默新建导致上下文错乱
        session = _load_session_scoped(store, req.session_id, request_source)
        owner = str(session.meta.get("source") or "").strip()
        if owner and owner != request_source:
            raise ValueError(f"该会话属于 {_client_label(owner)}，请新开会话")
    else:
        try:
            session = store.create(
                title=" ".join(req.question.split())[:30] or "新对话",
                meta={"source": request_source},
            )
        except ChatSessionError as exc:
            raise ValueError(
                f"项目会话区不可写，无法新建会话（不回落全局）：{exc}"
            ) from exc

    warnings: list[str] = []

    # 账套快照绑定：与会话已绑定快照不一致时 bind_snapshot 会 fail-closed 抛错，绝不覆盖
    requested_snapshot = str(req.snapshot_id or "").strip()
    session = store.bind_snapshot(session.id, requested_snapshot)
    bound_snapshot = str(session.meta.get("snapshot_id") or "").strip()
    if bound_snapshot and not requested_snapshot:
        warnings.append(f"未显式提供快照，沿用会话绑定：{bound_snapshot}")

    client = build_llm_client()

    evidence: list[EvidenceItem] = []
    try:
        evidence = _build_evidence(
            request_source,
            workpaper_id=req.workpaper_id,
            account=req.account,
        )
    except Exception as exc:  # noqa: BLE001 - 证据构建失败要显式告知，不静默
        warnings.append(f"证据构建失败：{type(exc).__name__}: {exc}")

    messages: list[dict[str, str]] = [{"role": "system", "content": SYSTEM_PROMPT}]
    messages.append(
        {
            "role": "system",
            "content": "【受控证据】\n" + (_render_evidence(evidence) if evidence else "（无可用证据）"),
        }
    )
    # 待办摘要注入（human-answer-todo FR-13）：计数实时派生 + 只能人工关闭纪律
    # source 尊重 ?source= 覆盖（与 arm/answer 同口径），避免切换项目后注入旧项目计数
    todo_source = source or str(getattr(config, "source", "") or "")
    try:
        from workbench.todo_store import store_for
        todo_summary = store_for(todo_source).summary()
        counts = todo_summary["counts"]
        pending_lines = "\n".join(
            f"- {p['id']} {p['title']}（{p['type']}）" for p in todo_summary["pending"]
        )
        messages.append(
            {
                "role": "system",
                "content": (
                    f"【待办状态】未答复 {counts['待答复']} / 已答复 {counts['已答复']} / 已取消 {counts['已取消']}。\n"
                    "待办只能靠人工答复或人工取消关闭；你不能代选、不能自述完成、不能取消。"
                    "需要人工决定时应创建待办并等待人工答复。\n"
                    + (f"未答复摘要：\n{pending_lines}" if pending_lines else "（无未答复）")
                ),
            }
        )
    except Exception as exc:  # noqa: BLE001 - 注入失败显式告知，不静默
        warnings.append(f"待办摘要注入失败：{type(exc).__name__}: {exc}")
    # 工具事件留痕：只把最近 10 条的摘要注入上下文（完整入参/密钥绝不写入）
    recent_events = session.tool_events[-10:]
    if recent_events:
        event_lines: list[str] = []
        for event in recent_events:
            status = str(event.get("status") or "completed")
            tool = str(event.get("tool") or "").strip() or "(未命名工具)"
            summary = " ".join(str(event.get("result_summary") or "").split())
            event_lines.append(f"- [{status}] {tool}: {summary}")
        messages.append(
            {
                "role": "system",
                "content": "【工具事件摘要】\n" + "\n".join(event_lines),
            }
        )
    # 历史：优先会话内最近 12 条 user/assistant；新会话为空时回退到请求 history（兼容旧调用）
    turns: list[tuple[str, str]] = [
        (m.role, m.content)
        for m in session.messages
        if m.role in ("user", "assistant") and m.content.strip()
    ][-12:]
    if not session.messages:
        turns = [
            (str(t.get("role", "user")), str(t.get("content", "")))
            for t in req.history[-6:]
        ]
    for role, content in turns:
        if role in ("user", "assistant") and content:
            messages.append({"role": role, "content": content})
    focus = []
    if req.view:
        focus.append(f"当前视图={req.view}")
    if req.workpaper_id is not None:
        focus.append(f"当前底稿={req.workpaper_id}")
    if req.account:
        focus.append(f"当前科目={req.account}")
    user_content = (f"（{'；'.join(focus)}）\n" if focus else "") + req.question

    # 会话答复关闭（D-0006）：人工 armed 发送 → 宿主凭一次性许可直记人工原话。
    # 先成功保存答复再消费许可（plan R1）；todo 侧失败仅告警，chat 本身不失败。
    todo_closed = None
    if req.todo_id and req.todo_permit:
        from workbench.todo_store import (
            TodoClosedError,
            TodoCorruptError,
            TodoError,
            store_for,
        )
        tstore = store_for(todo_source)
        if not tstore.peek_permit(req.todo_id, req.todo_permit):
            warnings.append("答复许可无效或已失效，待办未关闭（请重新打开答复卡）")
        else:
            try:
                result = tstore.answer(
                    req.todo_id, text=req.question, channel="会话",
                    actor=str(req.actor or "人工"),
                )
                tstore.consume_permit(req.todo_id, req.todo_permit)
                todo_closed = result["todo"]
            except (TodoError, TodoClosedError, TodoCorruptError) as exc:
                warnings.append(f"待办关闭失败：{exc}")

    return {
        "req": req,
        "store": store,
        "session": session,
        "client": client,
        "evidence": evidence,
        "warnings": warnings,
        "messages": messages,
        "user_content": user_content,
        "todo_closed": todo_closed,
    }


def _analyze_answer(answer_text: str) -> tuple[list[str], Optional[str], list[str]]:
    """从回答中提取证据引用、风险等级与建议动作。"""
    import re

    refs = sorted(set(re.findall(r"\[(E\d+)\]", answer_text)))
    risk = None
    m = re.search(r"风险等级[:：]\s*(高|中|低)", answer_text)
    if m:
        risk = m.group(1)
    suggestions: list[str] = []
    for line in answer_text.splitlines():
        s = line.strip()
        if re.match(r"^(\d+[.、)]|[-*•])\s*", s) and ("建议" in answer_text.splitlines()[0] if answer_text else False):
            suggestions.append(re.sub(r"^(\d+[.、)]|[-*•])\s*", "", s))
    if not suggestions:
        # 退一步：抓"建议动作"小节
        block = answer_text.split("建议动作")
        if len(block) > 1:
            for line in block[1].splitlines()[:8]:
                s = re.sub(r"^(\d+[.、)]|[-*•])\s*", "", line.strip())
                if s and len(s) > 4:
                    suggestions.append(s)
    return refs, risk, suggestions[:6]


def _bind_chat_tools(config: Any, warnings: list[str]) -> Any:
    """按当前账套绑定只读工具；未指定账套/绑定失败返回 ``None`` 并留 warning。"""
    source = str(getattr(config, "source", "") or "").strip()
    if not source:
        warnings.append("未指定账套，跳过工具绑定（本次按普通问答处理）")
        return None
    try:
        from workbench.graph.nodes import runtime
        from workbench.tools import bind_tools

        return bind_tools(runtime.load_ledger(source))
    except Exception as exc:  # noqa: BLE001 - 工具不可用不应阻断问答
        warnings.append(f"工具绑定失败：{type(exc).__name__}: {exc}")
        return None


def ep_ai_chat(config: Any, query: dict[str, list[str]], body: dict[str, Any]) -> dict[str, Any]:
    """受控证据问答（单轮，非流式；行为保持不变）。"""
    started = time.time()
    ctx = _prepare_chat(config, body, str((query.get("source") or [""])[0] or getattr(config, "source", "") or ""))
    from workbench.chat.session import ChatMessage

    req, store, session = ctx["req"], ctx["store"], ctx["session"]
    client, evidence, warnings = ctx["client"], ctx["evidence"], ctx["warnings"]
    messages = list(ctx["messages"]) + [{"role": "user", "content": ctx["user_content"]}]

    answer_text = ""
    is_mock = False
    tool_events: list[dict[str, Any]] = []
    if bool(getattr(req, "use_tools", False)):
        tools = _bind_chat_tools(config, warnings)
        if tools is not None:
            from workbench.chat.agent_loop import run_tool_loop

            try:
                loop = run_tool_loop(
                    req.question,
                    messages=list(ctx["messages"]),
                    client=client,
                    tools=tools,
                    on_tool_event=lambda event: store.append_tool_event(session.id, event),
                )
                answer_text = str(loop["answer"])
                is_mock = bool(loop["is_mock"])
                tool_events = list(loop["tool_events"])
                warnings.extend(loop["warnings"])
            except Exception as exc:  # noqa: BLE001 - 回填循环失败回退单轮，但留痕
                warnings.append(f"工具回填失败，已回退单轮问答：{type(exc).__name__}: {exc}")
        if not answer_text:
            try:
                answer_text = client.chat(messages, temperature=0.0)
                is_mock = client.is_mock
            except Exception as exc:  # noqa: BLE001
                warnings.append(f"LLM 调用失败：{type(exc).__name__}: {exc}")
                answer_text = "（模型调用失败，未生成回答。请检查密钥/端点后重试。）"
    else:
        try:
            answer_text = client.chat(messages, temperature=0.0)
            is_mock = client.is_mock
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"LLM 调用失败：{type(exc).__name__}: {exc}")
            answer_text = "（模型调用失败，未生成回答。请检查密钥/端点后重试。）"

    refs, risk, suggestions = _analyze_answer(answer_text)

    assistant_msg = ChatMessage(
        role="assistant",
        content=answer_text,
        evidence_refs=refs,
        is_mock=is_mock,
        warnings=list(warnings),
        meta={
            "model": str(getattr(client, "model", "")),
            "risk_level": risk,
            "tool_events": len(tool_events),
        },
    )
    out = AiChatAnswer(
        answer=answer_text,
        risk_level=risk,
        suggestions=suggestions,
        evidence_refs=refs,
        evidence=evidence,
        is_mock=is_mock,
        model=str(getattr(client, "model", "")),
        stats=dict(getattr(client, "stats", {})),
        elapsed_ms=int((time.time() - started) * 1000),
        warnings=warnings,
        session_id=session.id,
        message_id=assistant_msg.id,
    )

    # 落盘：先 user 后 assistant，保证下一轮历史顺序正确
    store.append_message(session.id, ChatMessage(role="user", content=req.question))
    if ctx.get("todo_closed"):
        store.append_message(session.id, ChatMessage(
            role="assistant",
            content=f"已记录你对 {ctx['todo_closed']['id']} 的答复并关闭该待办。",
        ))
    store.append_message(session.id, assistant_msg)
    return out.model_dump()


def stream_ai_chat(config: Any, body: dict[str, Any], source: str = "") -> Iterator[tuple[str, dict[str, Any]]]:
    """受控证据问答的 SSE 事件迭代器。

    事件序列：``meta`` → 若干 ``delta`` → ``done``（异常时为 ``error``，由 HTTP 层写出）。
    完整回答会落盘；客户端断开（生成器被 close）时保存已生成部分并标记 ``partial=True``。
    """
    started = time.time()
    ctx = _prepare_chat(config, body, source)
    from workbench.chat.session import ChatMessage

    req, store, session = ctx["req"], ctx["store"], ctx["session"]
    client, evidence, warnings = ctx["client"], ctx["evidence"], ctx["warnings"]
    use_tools = bool(getattr(req, "use_tools", False))
    tools = _bind_chat_tools(config, warnings) if use_tools else None
    is_mock = bool(client.is_mock)
    model = str(getattr(client, "model", ""))
    tool_events: list[dict[str, Any]] = []

    # 先落用户消息：即使流式中断，问题与标题也不丢
    store.append_message(session.id, ChatMessage(role="user", content=req.question))
    if ctx.get("todo_closed"):
        store.append_message(session.id, ChatMessage(
            role="assistant",
            content=f"已记录你对 {ctx['todo_closed']['id']} 的答复并关闭该待办。",
        ))

    assistant_msg = ChatMessage(role="assistant", content="", is_mock=is_mock)

    def _persist(partial: bool) -> None:
        answer = "".join(parts)
        refs, risk, _suggestions = _analyze_answer(answer)
        assistant_msg.content = answer
        assistant_msg.evidence_refs = refs
        assistant_msg.warnings = list(warnings)
        assistant_msg.meta = {
            "model": model,
            "risk_level": risk,
            "partial": bool(partial),
            "tool_events": len(tool_events),
            "elapsed_ms": int((time.time() - started) * 1000),
        }
        try:
            store.append_message(session.id, assistant_msg)
        except Exception:  # noqa: BLE001 - 落盘失败不能掩盖流式错误
            logger.exception("流式回答落盘失败：%s", session.id)

    def _events():
        yield "meta", {
            "session_id": session.id,
            "message_id": assistant_msg.id,
            "is_mock": is_mock,
            "model": model,
            "use_tools": tools is not None,
        }
        messages = list(ctx["messages"]) + [{"role": "user", "content": ctx["user_content"]}]
        final_state: dict[str, Any] = {"is_mock": is_mock}

        def _source():
            """统一两种来源为 ``("delta"|"tool", payload)`` 序列。"""
            if tools is None:
                for chunk in client.chat_stream(messages, temperature=0.0):
                    if chunk:
                        yield "delta", str(chunk)
                return

            from workbench.chat.agent_loop import stream_tool_loop

            final: dict[str, Any] = {}
            for item in stream_tool_loop(
                req.question,
                messages=list(ctx["messages"]),
                client=client,
                tools=tools,
                on_tool_event=lambda event: store.append_tool_event(session.id, event),
            ):
                if item["type"] == "delta":
                    yield "delta", item["text"]
                elif item["type"] == "tool":
                    tool_events.append(dict(item["event"]))
                    yield "tool", dict(item["event"])
                else:
                    final.update(item)
            if final:
                warnings.extend(final.get("warnings") or [])
                final_state["is_mock"] = bool(final.get("is_mock", final_state["is_mock"]))

        try:
            for kind, payload in _source():
                if kind == "delta":
                    parts.append(payload)
                    yield "delta", {"text": payload}
                else:
                    yield kind, payload
        except GeneratorExit:
            _persist(partial=True)
            raise
        except Exception as exc:  # noqa: BLE001
            answer_so_far = "".join(parts)
            if answer_so_far:
                warnings.append(f"流式输出中断：{type(exc).__name__}: {exc}")
                _persist(partial=True)
            else:
                warnings.append(f"LLM 调用失败：{type(exc).__name__}: {exc}")
                assistant_msg.content = "（模型调用失败，未生成回答。请检查密钥/端点后重试。）"
                assistant_msg.warnings = list(warnings)
                try:
                    store.append_message(session.id, assistant_msg)
                except Exception:  # noqa: BLE001
                    logger.exception("失败回答落盘失败：%s", session.id)
            raise

        answer_text = "".join(parts)
        refs, risk, suggestions = _analyze_answer(answer_text)
        _persist(partial=False)
        yield "done", {
            "evidence_refs": refs,
            "evidence": [item.model_dump() for item in evidence],
            "suggestions": suggestions,
            "risk_level": risk,
            "warnings": list(warnings),
            "stats": dict(getattr(client, "stats", {})),
            "is_mock": bool(final_state["is_mock"]),
            "tool_events": len(tool_events),
            "elapsed_ms": int((time.time() - started) * 1000),
            "session_id": session.id,
            "message_id": assistant_msg.id,
        }

    parts: list[str] = []
    return _events()



# --------------------------------------------------------------------------- #
# 端点：聊天会话（历史列表 / 全文 / 重命名 / 删除）
# --------------------------------------------------------------------------- #
def _chat_store(source: str = ""):
    """按当前项目解析会话库（pine-pi AC-24/26）。

    可写项目→项目产物目录会话区；只读→全局输出区指纹分区；
    非发现项目→ChatStore 默认（WORKBENCH_CHAT_DIR / cwd 输出，既有口径）。
    """
    from workbench import project_overview
    from workbench.chat.store import ChatStore

    root = project_overview.chat_root_for_source(source)
    return ChatStore(root) if root is not None else ChatStore()


def _client_label(source: str) -> str:
    """会话归属展示名：项目客户名优先，否则文件名 stem。"""
    from pathlib import Path

    from workbench import project_overview

    rec = project_overview.record_for(source)
    if rec is not None:
        return str(rec.get("client") or source)
    return Path(source).stem or source


def _other_chat_roots(source: str, current_root: Any) -> list[Any]:
    """他会话根（遗留全局 + 其他项目分区），仅用于跨项目归属提示。"""
    from workbench import project_overview as po
    from workbench.projects import discover_projects

    candidates = [po.legacy_chat_root()]
    candidates.extend(
        po.chat_root_for_source(str(rec.get("source") or ""))
        for rec in discover_projects()
    )
    seen: list[Any] = []
    current = current_root.resolve()
    for root in candidates:
        if root is None:
            continue
        resolved = root.resolve()
        if resolved == current or resolved in [r.resolve() for r in seen]:
            continue
        seen.append(root)
    return seen


def _load_session_scoped(store: Any, session_id: str, source: str):
    """当前项目根读取会话；在他根命中 → 显式归属拒绝（AC-28/31）。"""
    from workbench.chat.store import ChatSessionError, ChatStore

    try:
        return store.get(session_id)
    except ChatSessionError:
        for root in _other_chat_roots(source, store.root):
            try:
                other = ChatStore(root).get(session_id)
            except ChatSessionError:
                continue
            owner = str(other.meta.get("source") or "").strip()
            label = _client_label(owner) if owner else "遗留全局"
            raise ValueError(f"该会话属于 {label}，请新开会话") from None
        raise


def _chat_source_of(config: Any, query: dict[str, list[str]]) -> str:
    return str((query.get("source") or [""])[0] or getattr(config, "source", "") or "")


def _legacy_requested(query: dict[str, list[str]]) -> bool:
    return str((query.get("legacy") or [""])[0] or "").strip() in {"1", "true", "yes"}


def ep_chat_sessions(config: Any, query: dict[str, list[str]]) -> dict[str, Any]:
    """列出会话摘要（按最近更新时间倒序）；scoped 当前项目，``?legacy=1`` 只读遗留全局根。"""
    from workbench.chat.store import ChatSessionError, ChatStore
    from workbench import project_overview as po

    raw_limit = str((query.get("limit") or [""])[0] or "").strip()
    limit = 50
    if raw_limit:
        try:
            limit = max(1, min(int(raw_limit), 200))
        except ValueError as exc:
            raise ValueError(f"limit 非法：{raw_limit}") from exc
    store = ChatStore(po.legacy_chat_root()) if _legacy_requested(query) else _chat_store(
        _chat_source_of(config, query))
    try:
        items = store.list(limit=0)
    except ChatSessionError as exc:
        raise ValueError(str(exc)) from exc
    return {"sessions": items[:limit], "total": len(items)}


def ep_chat_session(config: Any, query: dict[str, list[str]]) -> dict[str, Any]:
    """读取单个会话全文（``?id=``；``?legacy=1`` 只读遗留全局根）。"""
    from workbench.chat.store import ChatSessionError, ChatStore
    from workbench import project_overview as po

    session_id = str((query.get("id") or [""])[0] or "").strip()
    if not session_id:
        raise ValueError("缺少 id")
    try:
        if _legacy_requested(query):
            return ChatStore(po.legacy_chat_root()).get(session_id).to_dict()
        return _load_session_scoped(
            _chat_store(_chat_source_of(config, query)), session_id,
            _chat_source_of(config, query),
        ).to_dict()
    except ChatSessionError as exc:
        raise ValueError(str(exc)) from exc


def ep_post_chat_session_rename(
    config: Any, query: dict[str, list[str]], body: dict[str, Any]
) -> dict[str, Any]:
    """重命名会话。"""
    from workbench.chat.store import ChatSessionError

    session_id = str(body.get("session_id") or "").strip()
    if not session_id:
        raise ValueError("缺少 session_id")
    try:
        session = _chat_store(_chat_source_of(config, query)).rename(
            session_id, str(body.get("title") or ""))
    except ChatSessionError as exc:
        raise ValueError(str(exc)) from exc
    return {
        "session_id": session.id,
        "title": session.title,
        "updated_at": session.updated_at,
    }


def ep_post_chat_session_delete(
    config: Any, query: dict[str, list[str]], body: dict[str, Any]
) -> dict[str, Any]:
    """删除会话。"""
    from workbench.chat.store import ChatSessionError

    session_id = str(body.get("session_id") or "").strip()
    if not session_id:
        raise ValueError("缺少 session_id")
    try:
        _chat_store(_chat_source_of(config, query)).delete(session_id)
    except ChatSessionError as exc:
        raise ValueError(str(exc)) from exc
    return {"session_id": session_id, "deleted": True}


def ep_post_chat_tool_event(
    config: Any, query: dict[str, list[str]], body: dict[str, Any]
) -> dict[str, Any]:
    """记录一次工具调用事件（校验与时间戳由 :class:`ChatStore` 统一处理）。"""
    from workbench.chat.store import ChatSessionError

    payload = body if isinstance(body, dict) else {}
    session_id = str(payload.get("session_id") or "").strip()
    if not session_id:
        raise ValueError("缺少 session_id")
    event = {
        key: payload[key]
        for key in ("tool", "status", "args_summary", "result_summary", "evidence_refs")
        if key in payload
    }
    try:
        saved = _chat_store(_chat_source_of(config, query)).append_tool_event(session_id, event)
    except ChatSessionError as exc:
        raise ValueError(str(exc)) from exc
    return {"session_id": session_id, "event": saved}


def _render_session_markdown(session: Any) -> str:
    """把会话渲染为可读证据链（只含消息内容/证据引用/工具摘要，不含密钥）。"""
    meta = dict(getattr(session, "meta", {}) or {})
    lines = [f"# 会话记录：{session.title}", ""]
    lines.append(f"- 会话 ID：{session.id}")
    lines.append(f"- 创建时间：{session.created_at}")
    lines.append(f"- 最近更新：{session.updated_at}")
    for key, label in (
        ("snapshot_id", "账套快照"),
        ("entity", "被审计单位"),
        ("period", "会计期间"),
    ):
        value = str(meta.get(key) or "").strip()
        if value:
            lines.append(f"- {label}：{value}")

    lines.extend(["", "## 对话"])
    if not session.messages:
        lines.append("（无消息）")
    for msg in session.messages:
        role = {"user": "用户", "assistant": "助手"}.get(msg.role, msg.role)
        suffix = "（MOCK）" if msg.is_mock else ""
        lines.extend(["", f"### {role}（{msg.created_at}）{suffix}", msg.content or "（空）"])
        if msg.evidence_refs:
            lines.extend(["", "证据引用：" + "、".join(f"[{r}]" for r in msg.evidence_refs)])
        if msg.warnings:
            lines.extend(["", "提示：" + "；".join(msg.warnings)])

    lines.extend(["", "## 工具事件"])
    if not session.tool_events:
        lines.append("（无工具事件）")
    for event in session.tool_events:
        status = str(event.get("status") or "completed")
        tool = str(event.get("tool") or "").strip() or "(未命名工具)"
        summary = " ".join(str(event.get("result_summary") or "").split())
        created = str(event.get("created_at") or "").strip()
        head = " ".join(part for part in (created, f"[{status}] {tool}：{summary}") if part)
        lines.append(f"- {head}")
        refs = event.get("evidence_refs") or []
        if refs:
            lines.append("  证据引用：" + "、".join(f"[{r}]" for r in refs))
    return "\n".join(lines)


def ep_chat_export(config: Any, query: dict[str, list[str]]) -> dict[str, Any]:
    """导出会话全文 + 可读证据链 markdown（``?id=``）。"""
    from workbench.chat.store import ChatSessionError

    session_id = str((query.get("id") or [""])[0] or "").strip()
    if not session_id:
        raise ValueError("缺少 id")
    try:
        if _legacy_requested(query):
            from workbench.chat.store import ChatStore
            from workbench import project_overview as po

            session = ChatStore(po.legacy_chat_root()).get(session_id)
        else:
            session = _load_session_scoped(
                _chat_store(_chat_source_of(config, query)), session_id,
                _chat_source_of(config, query),
            )
    except ChatSessionError as exc:
        raise ValueError(str(exc)) from exc
    return {
        "session_id": session.id,
        "title": session.title,
        "meta": dict(session.meta),
        "messages": [m.to_dict() for m in session.messages],
        "tool_events": [dict(e) for e in session.tool_events],
        "markdown": _render_session_markdown(session),
    }



# --------------------------------------------------------------------------- #
# 端点：智能体工作流后台任务
# --------------------------------------------------------------------------- #
_AGENT_LOCK = threading.Lock()
_AGENT_TASKS: dict[str, dict[str, Any]] = {}


def _resolve_run_source(config: Any, query: dict[str, list[str]] | None,
                        body: dict[str, Any]) -> str:
    """决定本次运行用哪个账套：请求体 → ``?source=`` → 服务启动账套。

    为什么必须看 ``?source=``：界面顶栏切换项目后，所有请求统一带 ``?source=``；
    若只认 ``config.source``，切换项目后点「运行审计」仍会跑启动时那个账套。
    """
    from_body = str((body or {}).get("source") or "").strip()
    from_query = ""
    if query:
        from_query = str((query.get("source") or [""])[0] or "").strip()
    from_config = str(getattr(config, "source", "") or "").strip()
    return from_body or from_query or from_config


def ep_agent_run(config: Any, query: dict[str, list[str]], body: dict[str, Any]) -> dict[str, Any]:
    """启动智能体工作流（后台线程），返回 thread_id。"""
    source = _resolve_run_source(config, query, body)
    project_id = str(body.get("project_id") or "ai-console")
    thread_id = str(body.get("thread_id") or uuid.uuid4().hex)

    with _AGENT_LOCK:
        if thread_id in _AGENT_TASKS and _AGENT_TASKS[thread_id]["status"] == "running":
            return {"thread_id": thread_id, "status": "running", "reused": True}
        _AGENT_TASKS[thread_id] = {
            "thread_id": thread_id,
            "source": source,
            "status": "running",
            "started_at": time.time(),
            "phase": "启动中",
            "node_history": [],
            "events": [],
            "findings": 0,
            "report_blocked": None,
            "error": None,
        }

    def _runner() -> None:
        from langgraph.errors import GraphInterrupt

        from workbench.graph.state import new_state
        from workbench.graph.workflow import build_graph, open_checkpointer

        task = _AGENT_TASKS[thread_id]
        try:
            with open_checkpointer(None) as saver:
                graph = build_graph(saver)
                initial = new_state(source, project_id, thread_id)
                cfg = {"configurable": {"thread_id": thread_id}}
                for chunk in graph.stream(initial, cfg, stream_mode="updates"):
                    for node, update in chunk.items():
                        if node == "__interrupt__":
                            task["status"] = "interrupted"
                            task["events"].append(
                                {"t": time.time(), "node": "__interrupt__", "detail": str(update)[:500]}
                            )
                            continue
                        task["node_history"].append(node)
                        phase = ""
                        if isinstance(update, dict):
                            phase = str(update.get("phase", "")) or ""
                            if "findings" in update and isinstance(update["findings"], list):
                                task["findings"] = len(update["findings"])
                            if "report_blocked" in update:
                                task["report_blocked"] = update["report_blocked"]
                        task["phase"] = phase or node
                        task["events"].append(
                            {"t": time.time(), "node": node, "detail": phase or "完成"}
                        )
                snapshot = graph.get_state(cfg)
                if task["status"] != "interrupted":
                    task["status"] = "done" if not snapshot.next else "paused"
                task["phase"] = "已完成" if task["status"] == "done" else task["phase"]
        except GraphInterrupt as exc:  # pragma: no cover - 由 stream 已捕获
            task["status"] = "interrupted"
            task["events"].append({"t": time.time(), "node": "__interrupt__", "detail": str(exc)[:300]})
        except Exception as exc:  # noqa: BLE001
            logger.exception("智能体任务失败")
            task["status"] = "failed"
            task["error"] = f"{type(exc).__name__}: {exc}"
            task["events"].append({"t": time.time(), "node": "__error__", "detail": task["error"]})
        finally:
            task["elapsed_s"] = round(time.time() - task["started_at"], 1)

    threading.Thread(target=_runner, daemon=True, name=f"agent-{thread_id[:8]}").start()
    return {"thread_id": thread_id, "status": "running", "source": source}


def ep_agent_status(config: Any, query: dict[str, list[str]]) -> dict[str, Any]:
    """查询任务状态。"""
    thread_id = (query.get("thread_id") or [""])[0]
    with _AGENT_LOCK:
        if not thread_id:
            return {"tasks": [dict(t) for t in _AGENT_TASKS.values()]}
        task = _AGENT_TASKS.get(thread_id)
        if task is None:
            return {"thread_id": thread_id, "status": "not_found"}
        return dict(task)


def ep_agent_events(config: Any, query: dict[str, list[str]]) -> dict[str, Any]:
    """事件流快照（前端轮询获取增量）。"""
    thread_id = (query.get("thread_id") or [""])[0]
    since = int((query.get("since") or ["0"])[0] or 0)
    with _AGENT_LOCK:
        task = _AGENT_TASKS.get(thread_id)
        if task is None:
            return {"thread_id": thread_id, "events": [], "status": "not_found"}
        events = task["events"][max(0, since):]
        return {
            "thread_id": thread_id,
            "status": task["status"],
            "events": events,
            "next": len(task["events"]),
            "node_history": task["node_history"],
            "phase": task["phase"],
        }


# --------------------------------------------------------------------------- #
# 端点：自定义模型档案（多模型管理）
# --------------------------------------------------------------------------- #
def ep_llm_profiles(config: Any, query: dict[str, list[str]]) -> dict[str, Any]:
    """列出全部模型档案（密钥掩码）+ 预设 + 当前生效配置。"""
    from workbench.llm_profiles import ProfilesError, list_profiles

    try:
        return list_profiles()
    except ProfilesError as exc:
        raise ValueError(str(exc)) from exc


def ep_llm_profile_save(config: Any, query: dict[str, list[str]], body: dict[str, Any]) -> dict[str, Any]:
    """新增/更新模型档案并可设为当前。

    请求体：``{id?, name, provider?, base_url, model, api_key?, activate?}``
    ``api_key`` 省略表示"保持原密钥"；传空串表示"清空密钥"。
    """
    from workbench.llm_profiles import ProfilesError, upsert_profile

    api_key = body.get("api_key") if "api_key" in body else None
    try:
        return upsert_profile(
            profile_id=body.get("id") or None,
            name=str(body.get("name", "")),
            provider=str(body.get("provider", "custom")),
            base_url=str(body.get("base_url", "")),
            model=str(body.get("model", "")),
            api_key=None if api_key is None else str(api_key),
            activate=bool(body.get("activate", False)),
        )
    except ProfilesError as exc:
        raise ValueError(str(exc)) from exc


def ep_llm_profile_delete(config: Any, query: dict[str, list[str]], body: dict[str, Any]) -> dict[str, Any]:
    """删除模型档案。"""
    from workbench.llm_profiles import ProfilesError, delete_profile

    pid = str(body.get("id", "")).strip()
    if not pid:
        raise ValueError("缺少档案 id")
    try:
        return delete_profile(pid)
    except ProfilesError as exc:
        raise ValueError(str(exc)) from exc


def ep_llm_profile_active(config: Any, query: dict[str, list[str]], body: dict[str, Any]) -> dict[str, Any]:
    """把某档案设为当前使用（并同步写入 .env）。"""
    from workbench.llm_profiles import ProfilesError, set_active

    pid = str(body.get("id", "")).strip()
    if not pid:
        raise ValueError("缺少档案 id")
    try:
        return set_active(pid)
    except ProfilesError as exc:
        raise ValueError(str(exc)) from exc


def ep_llm_profile_test(config: Any, query: dict[str, list[str]], body: dict[str, Any]) -> dict[str, Any]:
    """测试档案连通性（不传 id 则测试当前 .env 配置）。"""
    from workbench.llm_profiles import ProfilesError, test_profile

    pid = str(body.get("id", "")).strip() or None
    try:
        return test_profile(pid)
    except ProfilesError as exc:
        raise ValueError(str(exc)) from exc


def ep_llm_profile_models(config: Any, query: dict[str, list[str]], body: dict[str, Any]) -> dict[str, Any]:
    """从档案端点拉取可用模型列表。"""
    from workbench.llm_profiles import ProfilesError, fetch_models

    pid = str(body.get("id", "")).strip() or None
    try:
        return fetch_models(pid)
    except ProfilesError as exc:
        raise ValueError(str(exc)) from exc
