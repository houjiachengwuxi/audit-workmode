# -*- coding: utf-8 -*-
"""把「客户资料」接入工作流节点（E6/E7/E8 的节点侧封装）。

背景
----
此前文档证据只进 AI 问答，自动工作流（risk_assess / attribute / report）
只看账套，导致"客户给了合同却没人读"。本模块提供**确定性**的证据摘要，
供各节点拼进 prompt 或报告：

- ``docs``：已摄取文档清单（名称/字数/是否需 OCR）
- ``attachments``：按底稿挂接的附件（可选）
- ``pbc``：按白皮书 A.2 的齐备性核查（覆盖率、P0/P1 缺失）

**不做任何推断**：只汇总 DocStore/PBC 的事实，缺失就写"无"。
"""

from __future__ import annotations

from typing import Any, Optional

__all__ = ["doc_evidence", "doc_evidence_text"]


def doc_evidence(
    source_path: str,
    *,
    workpaper_id: Optional[int] = None,
    max_docs: int = 12,
    snippet_chars: int = 200,
) -> dict[str, Any]:
    """汇总客户资料证据（只读；无资料时返回空结构）。"""
    out: dict[str, Any] = {
        "docs": [],
        "attachments": [],
        "pbc": None,
        "pbc_summary": "",
        "error": "",
    }
    if not source_path:
        return out
    try:
        from workbench.doc_evidence import DocStore

        store = DocStore(source_path)
        docs = store.list_docs()
        for d in docs[:max_docs]:
            did = str(d.get("doc_id") or "")
            text = ""
            try:
                payload = store.get(did)
                text = " ".join(str(payload.get("text") or "").split())[:snippet_chars]
            except Exception:  # noqa: BLE001
                text = ""
            out["docs"].append({
                "doc_id": did,
                "name": str(d.get("file_name") or did),
                "chars": int(d.get("chars") or 0),
                "needs_ocr": bool(d.get("needs_ocr")),
                "snippet": text,
            })
        if workpaper_id is not None:
            for a in store.attachments_of(workpaper_id):
                out["attachments"].append({
                    "doc_id": str(a.get("doc_id") or ""),
                    "name": str(a.get("file_name") or ""),
                })
        from workbench.engine.pbc import evaluate, summarize

        report = evaluate(docs)
        out["pbc"] = report.to_dict()
        out["pbc_summary"] = summarize(report)
    except Exception as exc:  # noqa: BLE001 - 无文档库属正常状态
        out["error"] = f"{type(exc).__name__}: {exc}"
    return out


def doc_evidence_text(
    source_path: str,
    *,
    workpaper_id: Optional[int] = None,
    max_docs: int = 8,
) -> str:
    """把证据汇总成可直接拼进 prompt 的文本（无资料时返回空串）。"""
    ev = doc_evidence(source_path, workpaper_id=workpaper_id, max_docs=max_docs)
    if ev["error"]:
        return ""
    if not ev["docs"] and not ev["pbc_summary"]:
        return ""
    lines = ["", "【客户提供资料（确定性摘要）】"]
    if ev["docs"]:
        lines.append(f"已摄取文档 {len(ev['docs'])} 份（最多列 {max_docs} 份）：")
        for d in ev["docs"]:
            flag = "（需 OCR）" if d.get("needs_ocr") else ""
            snip = d.get("snippet") or ""
            lines.append(f"- {d['name']}（{d['chars']} 字{flag}）" + (f"：{snip}" if snip else ""))
    else:
        lines.append("已摄取文档：无")
    if ev.get("pbc_summary"):
        lines.append(ev["pbc_summary"])
    lines.append("引用以上资料时请标注 [E6]/[E7]/[E8]；资料未覆盖的内容不得臆测。")
    return "\n".join(lines)
