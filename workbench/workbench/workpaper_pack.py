"""底稿包导出与归档登记（M7）。

为什么要新写一个导出器
----------------------
既有 ``workpaper_report.export_workpapers()`` 导的是**数据表**（审定表/索引/明细表…，一表一文件），
**不含**底稿版式：表头五要素、三段式审计说明、结论、签署。M7 需要的是"可直接归档的底稿包"，
因此这里按单份底稿渲染工作表，并汇总成一个 xlsx + manifest。

诚实边界
--------
- **只读账套**：导出只写 ``输出/底稿包/<时间戳>/``；归档登记只写 ``输出/归档/<指纹>.json``。
- **不臆造内容**：说明/结论/签署取自界面侧状态文件；没有就写「待填写」。
- **空态如实**：无任何内容的底稿在 ``scope="content"`` 下跳过，并在 manifest 记 ``skipped_empty``。
- **xlsx 不可用即报错**：底稿包要求 xlsx，不做 csv 降级（降级会丢失版式与多表结构）。
- **表头来源可追溯**：被审计单位取自账套 ``edt::Settings/AuditUnitName``；期间取凭证最大日期；
  取不到就留空，不用文件名猜测。

归档 ≠ 法定归档
---------------
``archive()`` 只做**本地状态登记**（归档人/时间/包指纹），不写账套、不替代事务所法定归档流程。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from copy import copy
from datetime import datetime
from pathlib import Path
from typing import Any

from workbench.engine.workpaper_editor import account_fingerprint
from workbench.engine.workpaper_report import (
    build_audit_summary_sheet,
    build_workpaper_index,
    build_workpaper_sheet,
)

logger = logging.getLogger(__name__)

__all__ = [
    "ARCHIVE_LEGAL_NOTE",
    "ARCHIVE_ROOT",
    "PACK_ROOT",
    "PackError",
    "archive",
    "archive_status",
    "export_pack",
    "latest_pack",
]

from workbench.paths import out_dir, resolve_out_path

#: 底稿包根（``03_workbench/输出/底稿包``）
PACK_ROOT = out_dir("底稿包")
#: 归档登记根（``03_workbench/输出/归档``）
ARCHIVE_ROOT = out_dir("归档")

ARCHIVE_LEGAL_NOTE = "本地归档登记，不构成会计师事务所法定归档；法定归档仍须按所内制度执行。"

_ILLEGAL = re.compile(r"[\\/:*?\[\]]")

#: 界面状态里可能出现的日期键名（历史数据两种写法都有）
_PREPARED_AT = (
    "preparedAt", "prepared_at", "preparedDate", "prepare_date", "prepared_date",
    "prepareTime", "preparedTime", "prepared_time", "编制日期", "编制时间",
)
_REVIEWED_AT = (
    "reviewedAt", "reviewed_at", "reviewedDate", "reviewDate", "reviewed_date",
    "review_date", "reviewTime", "reviewedTime", "reviewed_time", "复核日期", "复核时间",
)


class PackError(ValueError):
    """底稿包导出/归档登记的前置条件不满足。"""


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _txt(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    return "" if text.lower() in ("nan", "none", "nat", "null") else text


def _first(state: dict[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        text = _txt(state.get(key))
        if text:
            return text
    return ""


_STRICT_STATUSES = {"未开始", "编制中", "待复核", "已复核", "缺数据", "不适用"}
_PROTECTED_STATE_FIELDS = (
    *_PREPARED_AT, *_REVIEWED_AT, "reviewed", "account_codes", "accountCodes",
)


def parse_strict_json(payload: bytes | str, *, source: str) -> Any:
    """严格解析 JSON：任何层级的重复键都拒绝，防止原始字节藏匿签署状态。"""
    def no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise PackError(f"{source} 含重复 JSON 键：{key!r}；拒绝无法唯一解释的元数据")
            result[key] = value
        return result

    try:
        text = payload.decode("utf-8") if isinstance(payload, bytes) else payload
        return json.loads(text, object_pairs_hook=no_duplicate_keys)
    except PackError:
        raise
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise PackError(f"{source} 不是完整有效的 UTF-8 JSON") from exc


def validate_signature_trace(value: Any, *, source: str) -> None:
    """项目元数据/事件流的窄签署痕迹检查。

    不把事务状态（planned/verified/undone/pack.create 等）误当底稿六态；
    但任何显式复核完成标记、复核日期或成功复核动作都不得作为“无签署痕迹”
    的严格交付包内容。递归检查，避免藏进 details/after/payload。
    """
    def walk(node: Any, *, key: str = "", parent_action: str = "") -> None:
        if isinstance(node, dict):
            action = str(node.get("action") or parent_action)
            raw_status = _txt(node.get("status")).strip().lower()
            if (raw_status in {"reviewed", "signed_off", "qc_passed", "已复核", "质控通过"}
                    or node.get("reviewed") is True
                    or _txt(node.get("reviewed")).strip().lower() in {"true", "1", "yes", "已复核"}
                    or (action in {"workpaper.review", "review.approve", "workpaper.review.approve"}
                        and raw_status not in {"rejected", "returned", "pending", "待复核"})):
                raise PackError(f"{source} 含未验证的复核完成/签署痕迹；拒绝严格导出")
            for field in (*_PREPARED_AT, *_REVIEWED_AT):
                item = node.get(field)
                if item is not None and _txt(item).strip():
                    raise PackError(f"{source} 含非空编制/复核日期字段：{field}；需人工迁移后再导出")
            for child_key, child in node.items():
                if isinstance(child, (dict, list)):
                    walk(child, key=str(child_key), parent_action=action)
        elif isinstance(node, list):
            for entry in node:
                walk(entry, key=key, parent_action=parent_action)

    walk(value)


def validate_strict_state_items(
    state_items: Any,
    *,
    _recursive: bool = False,
    context: str = "pine-state",
) -> None:
    """Pine 严格导出：拒绝不可信签署/范围字段，不信任 source、索引键或嵌套位置。

    ``context="project-index"`` 仅兼容项目索引历史上的 ``drafted/draft``；
    ``prepare_date`` 是界面“编制日期”，不因位于索引而获得豁免。session 与
    Pine state 同样拒绝非空签署日期。递归扫描每个 dict 的受保护字段。
    """
    if context not in {"pine-state", "project-index", "session"}:
        raise ValueError(f"未知严格状态上下文：{context}")
    if not isinstance(state_items, dict):
        raise PackError("严格导出要求 state 为对象；拒绝空状态冒充无结论")

    runtime_containers = {"pending_user_actions", "pending_confirmations", "session_history"}

    def walk(node: Any, *, runtime_action: bool = False) -> None:
        if isinstance(node, dict):
            # 只有动作对象自身的 status 可使用 pending/open 等运行态；
            # 其嵌套 paper/payload/result 仍按底稿 schema 校验，不能借容器继承豁免。
            validate_item(node, workpaper_status=not runtime_action)
            for key, value in node.items():
                if isinstance(value, (dict, list)):
                    walk(value, runtime_action=False)
        elif isinstance(node, list):
            for entry in node:
                walk(entry, runtime_action=False)

    def walk_session_root(root: Any) -> None:
        if not isinstance(root, dict):
            walk(root)
            return
        validate_item(root)
        for key, value in root.items():
            if context == "session" and key in runtime_containers:
                walk_runtime_container(value)
            elif isinstance(value, (dict, list)):
                walk(value)

    def walk_runtime_container(node: Any) -> None:
        if isinstance(node, dict):
            # 容器本身通常不是动作；其每个直接 dict 子项是动作对象。
            validate_item(node)
            for value in node.values():
                if isinstance(value, (dict, list)):
                    walk_action_entry(value)
        elif isinstance(node, list):
            for entry in node:
                walk_action_entry(entry)

    def walk_action_entry(node: Any) -> None:
        if isinstance(node, dict):
            validate_item(node, workpaper_status=False)
            for value in node.values():
                if isinstance(value, (dict, list)):
                    walk(value)
        elif isinstance(node, list):
            for entry in node:
                walk_action_entry(entry)

    def validate_item(item: dict[str, Any], *, workpaper_status: bool = True) -> None:
        raw_status = item.get("status")
        status = _txt(raw_status).strip()
        legacy_draft = context == "project-index" and status.lower() in {"drafted", "draft"}
        if status:
            # 即使位于普通待办/会话容器，显式复核/签署状态也不得借运行态名义通过。
            if status == "已复核":
                raise PackError(
                    "Pine 项目的已复核状态尚无独立正式签署证据；"
                    "在人工迁移或外部复核闭环接入前拒绝导出"
                )
            if status.lower() in {"reviewed", "signed_off", "qc_passed"} or status == "质控通过":
                raise PackError("project/index 记录含未验证的 reviewed/质控通过状态；拒绝导出")
        if status and workpaper_status and not legacy_draft:
            if status not in _STRICT_STATUSES:
                raise PackError(f"非法底稿状态，拒绝打包：{status[:20]}")
        for field in _PROTECTED_STATE_FIELDS:
            value = item.get(field)
            if field in {"account_codes", "accountCodes"}:
                # 键存在即拒绝，即使值为 []/None；正常对象没有这个冗余键。
                if field in item:
                    raise PackError(f"历史状态含禁止的科目范围冗余字段：{field}")
                continue
            if field == "reviewed":
                if value is True or _txt(value).strip().lower() in {"true", "1", "yes", "已复核"}:
                    raise PackError("project/index 记录含未验证的 reviewed=true 签署标记；拒绝导出")
                continue
            if value is not None and _txt(value).strip():
                raise PackError(f"历史状态含禁止由客户端写入的签署/复核日期字段：{field}")

    if _recursive:
        if context == "session":
            walk_session_root(state_items)
        else:
            walk(state_items)
    else:
        if context == "project-index":
            # 调用方传 {"id": rec}，只校验记录本身，不把外层包装当底稿。
            for item in state_items.values():
                if isinstance(item, dict):
                    validate_item(item)
        else:
            for item in state_items.values():
                if isinstance(item, dict):
                    validate_item(item)


def _state_of(state_items: dict[str, Any], wp_id: int, index_no: str) -> dict[str, Any]:
    """界面侧状态：键与前端 ``persist()`` 一致（索引号，缺省 ``ID:<底稿ID>``）。"""
    for key in (index_no, f"ID:{wp_id}", f"WP{wp_id}", str(wp_id)):
        if key and key in state_items and isinstance(state_items[key], dict):
            return state_items[key]
    return {}


def _sheet_title(index_no: str, wp_id: int, used: set[str]) -> str:
    base = _ILLEGAL.sub("_", index_no or f"WP{wp_id}").strip() or f"WP{wp_id}"
    base = base[:28]
    title = base
    seq = 1
    while title in used:
        seq += 1
        suffix = f"_{seq}"
        title = base[: 28 - len(suffix)] + suffix
    used.add(title)
    return title


def _bold(ws: Any, row: int, col: int, *, size: int | None = None) -> Any:
    """设粗体（openpyxl 的 ``Font`` 没有 ``copy()``，必须用 ``copy.copy``）。"""
    cell = ws.cell(row=row, column=col)
    font = copy(cell.font)
    font.bold = True
    if size is not None:
        font.size = size
    cell.font = font
    return cell


def _is_empty(sheet: dict[str, Any]) -> bool:
    """是否**无实际载荷**（存在但空白的区域/空明细/空说明不算内容）。

    与 M2 ``build_workpaper_coverage`` 的差异：这里按"实际有值"判定，
    空壳记录（区域存在但无值、明细 0 行、说明无文字）不占用归档工作簿。
    """
    for item in sheet.get("regions") or []:
        if item.get("value") is not None or _txt(item.get("text")):
            return False
    if (sheet.get("cells") or {}).get("rows"):
        return False

    derived = sheet.get("derived") or {}
    detail = derived.get("detail") or {}
    if detail.get("rows"):
        return False
    summary = derived.get("summary") or {}
    if any(_txt(value) for value in (summary.get("row") or {}).values()):
        return False
    if sheet.get("programs"):
        return False
    note = sheet.get("note") or {}
    if _txt(note.get("AuditNoteText")) or _txt(note.get("Tip")):
        return False
    return True


def _ledger_header(ledger: Any) -> dict[str, str]:
    """表头事实：单位名（账套设置）、期间（凭证最大日期）、项目名（由年份派生）。"""
    entity = ""
    settings = (getattr(ledger, "extras", {}) or {}).get("edt::Settings")
    try:
        import pandas as pd

        if isinstance(settings, pd.DataFrame) and {"SetID", "SetValue"} <= set(settings.columns):
            hit = settings[settings["SetID"].astype(str) == "AuditUnitName"]
            if len(hit):
                entity = _txt(hit["SetValue"].iloc[0])

        period = ""
        year = ""
        vouchers = getattr(ledger, "vouchers", None)
        if isinstance(vouchers, pd.DataFrame) and "Date" in vouchers.columns and len(vouchers):
            dates = pd.to_datetime(vouchers["Date"], errors="coerce").dropna()
            if len(dates):
                end = dates.max()
                period = f"{end.year}年{end.month}月{end.day}日止"
                year = f"{end.year}年度"
    except Exception as exc:  # noqa: BLE001 - 表头缺失不应中断整包
        logger.debug("表头事实推导失败，按空值处理：%s", exc)
        return {"entity": "", "period": "", "project": ""}
    return {
        "entity": entity,
        "period": period,
        "project": f"{year}财务报表审计" if year else "",
    }


def _status_of(state: dict[str, Any], meta: dict[str, Any], *, strict_review_state: bool = False) -> str:
    """与前端 ``statusOf`` 同口径：复核优先，其次编制；不得混用。"""
    # Pine 宿主显式要求 strict_review_state：不信任 state.source（可能缺失/伪造），
    # 也不接受 reviewer + reviewedAt 的历史签署推断。普通旧调用保留兼容口径。
    if strict_review_state or _txt(state.get("source")) == "dsh-auditpine":
        status = _txt(state.get("status"))
        if status == "已复核":
            raise PackError(
                "插件来源的已复核状态缺少独立正式签署证据；"
                "在人工迁移或外部复核闭环接入前拒绝导出，请先核查历史状态"
            )
        if status in {"待复核", "编制中"}:
            return "编制中"
        if status in {"不适用", "缺数据"}:
            return status
        if strict_review_state:
            # 无规范 status 的历史记录同样不能回落 reviewer+date 推断。
            return "编制中" if (status or state.get("conclusion") or state.get("recorded")) else "待办"
    reviewer = _txt(state.get("reviewer")) or _txt(meta.get("复核人"))
    reviewed_at = _first(state, _REVIEWED_AT) or _txt(meta.get("复核日期"))
    if _txt(state.get("source")) != "dsh-auditpine" and reviewer and reviewed_at:
        return "已复核"
    preparer = _txt(state.get("preparer")) or _txt(meta.get("编制人"))
    prepared_at = _first(state, _PREPARED_AT) or _txt(meta.get("编制日期"))
    if _txt(state.get("source")) != "dsh-auditpine" and preparer and prepared_at:
        return "已编制"
    if _txt(state.get("conclusion")) or state.get("recorded"):
        return "编制中"
    return "待办"


def _select_ids(ledger: Any, scope: str, ids: list[int] | None) -> list[int]:
    table = getattr(ledger, "workpapers", None)
    if table is None or len(table) == 0:
        raise PackError("该账套没有底稿注册表，无法导出底稿包")
    all_ids = []
    for rec in table.to_dict("records"):
        try:
            all_ids.append(int(rec.get("ID")))
        except (TypeError, ValueError):
            continue

    if ids is not None:
        from workbench.project_workspace import normalize_paper_ids
        wanted = set(normalize_paper_ids(ids))
        missing = sorted(wanted - set(all_ids))
        if missing:
            raise PackError(f"指定底稿 ID 不存在，拒绝部分打包：{missing[:10]}")
        return [i for i in all_ids if i in wanted]
    return all_ids  # content 时在构建阶段过滤空态，all 时全导


def export_pack(
    ledger: Any,
    *,
    out_root: Path | None = None,
    scope: str = "content",
    ids: list[int] | None = None,
    state_items: dict[str, Any] | None = None,
    strict_review_state: bool = False,
    max_workpapers: int = 800,
) -> dict[str, Any]:
    """导出底稿包（xlsx + manifest）。

    ``scope``：``current``（需 ``ids``）/ ``content``（仅含有内容的底稿）/ ``all``（全部）。
    返回 ``{pack_id, path, manifest_path, sha256, bytes, sheet_count, workpaper_count,
    skipped_empty, scope, generated_at, notes}``。
    """
    try:
        from openpyxl import Workbook
    except Exception as exc:
        raise PackError(f"openpyxl 不可用，无法生成 xlsx 底稿包：{exc}") from exc

    scope = (scope or "content").strip().lower()
    if scope not in ("current", "content", "all"):
        raise PackError(f"scope 非法：{scope!r}（允许 current/content/all）")
    if scope == "current" and ids is None:
        raise PackError("scope=current 时必须提供底稿 id")
    if strict_review_state:
        validate_strict_state_items(state_items or {})

    candidates = _select_ids(ledger, scope, ids)
    if not candidates:
        raise PackError("没有可导出的底稿（id 不存在或注册表为空）")
    if len(candidates) > max_workpapers:
        raise PackError(
            f"候选底稿 {len(candidates)} 份，超过单次导出上限 {max_workpapers}；请缩小范围或用 ids 指定"
        )

    state_items = state_items or {}
    header = _ledger_header(ledger)
    # 索引与审定表只构建一次（避免逐份重建导致的 O(n²)）
    index_frame = build_workpaper_index(ledger)
    summary_frame = build_audit_summary_sheet(ledger)

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    root = Path(out_root) if out_root is not None else PACK_ROOT
    out_dir = resolve_out_path(stamp, base=root)
    seq = 1
    while out_dir.exists():  # 同一秒内重复导出时避免覆盖既有包
        seq += 1
        out_dir = resolve_out_path(f"{stamp}-{seq}", base=root)
    out_dir.mkdir(parents=True, exist_ok=True)

    wb = Workbook()
    index_ws = wb.active
    index_ws.title = "底稿索引"
    index_head = ["索引号", "底稿名称", "文件夹", "状态", "编制人", "编制日期", "复核人", "复核日期", "数据区"]
    for offset, text in enumerate(index_head, start=1):
        index_ws.cell(row=1, column=offset, value=text)
        _bold(index_ws, 1, offset)
    index_ws.freeze_panes = "A2"

    used: set[str] = {"底稿索引"}
    exported = 0
    skipped = 0
    failed: list[int] = []

    for wid in candidates:
        try:
            sheet = build_workpaper_sheet(
                ledger, wid, index=index_frame, summary_frame=summary_frame
            )
        except Exception as exc:  # noqa: BLE001 - 单份失败不应中断整包
            logger.warning("底稿 %s 聚合失败，已跳过：%s", wid, exc)
            failed.append(wid)
            continue

        meta = sheet.get("meta") or {}
        index_no = _txt(meta.get("索引号"))
        name = _txt(meta.get("底稿名称"))
        folder = _txt(meta.get("文件夹"))
        state = _state_of(state_items, wid, index_no)
        has_data = not _is_empty(sheet)

        if scope == "content" and not has_data:
            skipped += 1
            continue

        ws = wb.create_sheet(_sheet_title(index_no, wid, used))
        index_ws.cell(row=exported + 2, column=1, value=index_no)
        index_ws.cell(row=exported + 2, column=2, value=name)
        index_ws.cell(row=exported + 2, column=3, value=folder)
        index_ws.cell(row=exported + 2, column=4, value=_status_of(state, meta, strict_review_state=strict_review_state))
        index_ws.cell(row=exported + 2, column=5, value=_txt(state.get("preparer")) or _txt(meta.get("编制人")))
        index_ws.cell(row=exported + 2, column=6, value=_first(state, _PREPARED_AT) or _txt(meta.get("编制日期")))
        index_ws.cell(row=exported + 2, column=7, value=_txt(state.get("reviewer")) or _txt(meta.get("复核人")))
        index_ws.cell(row=exported + 2, column=8, value=_first(state, _REVIEWED_AT) or _txt(meta.get("复核日期")))
        index_ws.cell(row=exported + 2, column=9, value="有" if has_data else "无")

        # ---- 表头五要素 ----
        preparer = _txt(state.get("preparer")) or _txt(meta.get("编制人"))
        prepared_at = _first(state, _PREPARED_AT) or _txt(meta.get("编制日期"))
        reviewer = _txt(state.get("reviewer")) or _txt(meta.get("复核人"))
        reviewed_at = _first(state, _REVIEWED_AT) or _txt(meta.get("复核日期"))

        head_rows = (
            ("被审计单位名称", header["entity"] or "（账套未提供）", "审计项目名称",
             header["project"] or "（待填写）"),
            ("审计项目时点或期间", header["period"] or "（账套未提供）", "索引号及编号",
             index_no or f"WP{wid}"),
            ("编制者及日期", f"{preparer or '待填写'} {prepared_at}".strip(), "复核者及日期",
             f"{reviewer or '待复核'} {reviewed_at}".strip()),
        )
        for row_no, (label_a, value_a, label_b, value_b) in enumerate(head_rows, start=1):
            _bold(ws, row_no, 1)
            ws.cell(row=row_no, column=1, value=label_a)
            ws.cell(row=row_no, column=2, value=value_a)
            _bold(ws, row_no, 3)
            ws.cell(row=row_no, column=3, value=label_b)
            ws.cell(row=row_no, column=4, value=value_b)

        row = 5
        _bold(ws, row, 1, size=13)
        ws.cell(row=row, column=1, value=f"{name}（{index_no or 'WP' + str(wid)}）")
        row += 2

        # ---- 三段式 ----
        narrative = (
            ("一、审计目标与范围", _txt(state.get("goal")) or "（待填写）"),
            ("二、程序执行与主要发现", _txt(state.get("execution")) or "（待填写）"),
            ("三、审计结论", _txt(state.get("conclusion")) or "（待审计师选择）"),
        )
        for label, text in narrative:
            _bold(ws, row, 1)
            ws.cell(row=row, column=1, value=label)
            row += 1
            ws.cell(row=row, column=1, value=text)
            row += 2

        # ---- 命名区域 ----
        regions = sheet.get("regions") or []
        if regions:
            _bold(ws, row, 1)
            ws.cell(row=row, column=1, value="命名区域")
            row += 1
            ws.cell(row=row, column=1, value="区域名")
            ws.cell(row=row, column=2, value="取值")
            row += 1
            for item in regions:
                ws.cell(row=row, column=1, value=_txt(item.get("name")))
                value = item.get("value")
                ws.cell(
                    row=row,
                    column=2,
                    value=value if value is not None else _txt(item.get("text")),
                )
                row += 1
            row += 1

        # ---- 单元格矩阵 ----
        cells = (sheet.get("cells") or {}).get("rows") or []
        if cells:
            _bold(ws, row, 1)
            ws.cell(row=row, column=1, value="单元格矩阵")
            row += 1
            cols = sorted({int(c.get("col")) for r in cells for c in (r.get("cells") or [])})
            ws.cell(row=row, column=1, value="行")
            for offset, col_no in enumerate(cols, start=2):
                ws.cell(row=row, column=offset, value=f"列{col_no}")
            row += 1
            for rec in cells:
                ws.cell(row=row, column=1, value=rec.get("row"))
                for cell in rec.get("cells") or []:
                    try:
                        offset = cols.index(int(cell.get("col"))) + 2
                    except ValueError:
                        continue
                    ws.cell(row=row, column=offset, value=cell.get("value"))
                row += 1
            row += 1

        # ---- 明细表 ----
        derived = sheet.get("derived") or {}
        detail = derived.get("detail")
        if detail:
            _bold(ws, row, 1)
            ws.cell(row=row, column=1, value=f"明细表：{_txt(detail.get('sheetName'))}")
            row += 1
            columns = [str(c) for c in (detail.get("columns") or [])]
            for offset, text in enumerate(columns, start=1):
                ws.cell(row=row, column=offset, value=text)
            row += 1
            for rec in (detail.get("rows") or [])[:50]:
                for offset, key in enumerate(columns, start=1):
                    ws.cell(row=row, column=offset, value=rec.get(key))
                row += 1
            if detail.get("truncated"):
                ws.cell(row=row, column=1, value=f"（已截断；共 {detail.get('total')} 行）")
                row += 1
            row += 1

        # ---- 审定表行 ----
        summary = derived.get("summary")
        if summary:
            _bold(ws, row, 1)
            ws.cell(row=row, column=1, value="审定表行")
            row += 1
            for key, value in (summary.get("row") or {}).items():
                ws.cell(row=row, column=1, value=str(key))
                ws.cell(row=row, column=2, value=value)
                row += 1
            row += 1

        # ---- 审计程序 ----
        programs = sheet.get("programs") or []
        if programs:
            _bold(ws, row, 1)
            ws.cell(row=row, column=1, value=f"审计程序（{len(programs)} 条）")
            row += 1
            keys = ["序号", "索引号", "审计程序", "认定", "审计目标", "已计划", "执行标记"]
            for offset, text in enumerate(keys, start=1):
                ws.cell(row=row, column=offset, value=text)
            row += 1
            for rec in programs[:50]:
                for offset, key in enumerate(keys, start=1):
                    ws.cell(row=row, column=offset, value=rec.get(key))
                row += 1
            row += 1

        # ---- 说明模板 ----
        note = sheet.get("note")
        if note:
            _bold(ws, row, 1)
            ws.cell(row=row, column=1, value="说明模板（来自底稿库 AuditNote，非 AI 生成）")
            row += 1
            ws.cell(row=row, column=1, value=_txt(note.get("AuditNoteText")))
            row += 2
            if _txt(note.get("Tip")):
                ws.cell(row=row, column=1, value=f"提示：{_txt(note.get('Tip'))}")
                row += 1

        # ---- 结论与签署 ----
        row += 1
        _bold(ws, row, 1)
        ws.cell(row=row, column=1, value="结论（三态）：")
        ws.cell(row=row, column=2, value=_txt(state.get("conclusion")) or "（未选择）")
        row += 2
        ws.cell(row=row, column=1, value=(
            f"编制：{preparer or '待填写'}　日期：{prepared_at or '—'}　"
            f"复核：{reviewer or '待复核'}　日期：{reviewed_at or '—'}"
        ))

        ws.column_dimensions["A"].width = 28
        ws.column_dimensions["B"].width = 30
        for letter in ("C", "D", "E", "F", "G"):
            ws.column_dimensions[letter].width = 22
        exported += 1

    if exported == 0:
        raise PackError("所选范围内没有可导出的底稿（全部为空态）；如需导出空态请用 scope=all")

    for letter, width in (("A", 12), ("B", 30), ("C", 26), ("D", 14), ("E", 14),
                          ("F", 14), ("G", 14), ("H", 14), ("I", 10)):
        index_ws.column_dimensions[letter].width = width

    path = out_dir / "底稿包.xlsx"
    wb.save(path)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    manifest = {
        "pack_id": stamp,
        "generated_at": _now(),
        "source": _txt(getattr(ledger, "source", "")),
        "fingerprint": account_fingerprint(_txt(getattr(ledger, "source", ""))),
        "scope": scope,
        "header": header,
        "sheet_count": exported + 1,
        "workpaper_count": exported,
        "skipped_empty": skipped,
        "failed_ids": failed,
        "package": str(path),
        "bytes": int(path.stat().st_size),
        "sha256": digest,
        "notes": [
            "表头五要素 / 三段式 / 数据区 / 结论 / 签署齐全（无内容处写「待填写」，不臆造）。",
            "数据区来自引擎聚合；说明与结论来自界面侧状态文件，未在界面填写的保持空白。",
            "被审计单位与期间取自账套（设置表 / 凭证最大日期），取不到时如实标注「账套未提供」。",
            "scope=content 的判定是「实际有载荷」：区域有值 / 有单元格 / 明细有行 / 审定行有值 / "
            "有程序 / 说明有文字；空壳记录计入 skipped_empty，不占用工作表。",
            "本包不含审计报告正文（报告在 M8 闸门后生成）。",
        ],
    }
    # M4 导出留痕（2026-11-22 模板固定收口）：基线 ID + 母版哈希 + 偏离对账。
    # 基线缺失/损坏时 archive_stamp 抛 BaselineError——按门禁阻断导出，不静默放行。
    from workbench.special.firm_baseline import archive_stamp, used_masters_from_ledger

    manifest["baseline"] = archive_stamp(used_masters_from_ledger())
    manifest["notes"] = [*manifest["notes"],
                         "模板基线与偏离对账已盖章进 manifest（M4）；基线缺失时导出按门禁阻断。"]
    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    manifest["manifest_path"] = str(manifest_path)
    manifest["path"] = str(path)
    return manifest


def latest_pack(out_root: Path | None = None,
                fingerprint: str | None = None) -> dict[str, Any] | None:
    """取最近一次底稿包清单（按目录名倒序）。无包返回 ``None``。

    MCP-20（2026-11-20 修复）：传 ``fingerprint`` 时只返回**该账套**的底稿包——
    底稿包目录按账套共享，不过滤会把 A 账套的最近包错报给 B 账套。
    """
    root = Path(out_root) if out_root is not None else PACK_ROOT
    if not root.is_dir():
        return None
    for child in sorted(root.iterdir(), reverse=True):
        manifest = child / "manifest.json"
        if manifest.is_file():
            try:
                data = json.loads(manifest.read_text(encoding="utf-8"))
                if fingerprint and str(data.get("fingerprint") or "") != fingerprint:
                    continue
                data["manifest_path"] = str(manifest)
                data.setdefault("path", data.get("package", ""))
                return data
            except (OSError, ValueError):
                continue
    return None


def _archive_file(source: str, out_root: Path | None = None) -> Path:
    root = Path(out_root) if out_root is not None else ARCHIVE_ROOT
    return root / f"{account_fingerprint(source)}.json"


def archive_status(source: str, *, out_root: Path | None = None) -> dict[str, Any]:
    """读取归档登记状态（不存在则 ``archived=False``）。"""
    path = _archive_file(source, out_root)
    if not path.is_file():
        return {"archived": False, "path": str(path), "note": ARCHIVE_LEGAL_NOTE}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        data.setdefault("archived", True)
        data["path"] = str(path)
        data["note"] = ARCHIVE_LEGAL_NOTE
        return data
    except (OSError, ValueError) as exc:
        logger.warning("归档登记文件损坏，按未归档处理：%s", exc)
        return {"archived": False, "path": str(path), "note": ARCHIVE_LEGAL_NOTE,
                "error": "归档登记文件损坏，已按未归档处理"}


def archive(
    ledger: Any,
    *,
    archive_by: str,
    note: str = "",
    pack: dict[str, Any] | None = None,
    materiality_confirmed: bool = False,
    out_root: Path | None = None,
) -> dict[str, Any]:
    """登记归档（本地状态；不写账套、不替代法定归档）。

    前置条件（任一不满足即抛 :class:`PackError`）：
    1. 归档人非空；
    2. 已生成底稿包且文件存在、sha256 与 manifest 一致；
    3. 重要性已由审计师确认。
    """
    if not str(archive_by or "").strip():
        raise PackError("请填写归档人（须为具体人员）")
    if not materiality_confirmed:
        raise PackError("重要性尚未由审计师确认，不得归档（请先完成重要性设置）")
    pack = pack if pack is not None else latest_pack()
    if not pack:
        raise PackError("尚未生成底稿包，无法归档（请先导出底稿包）")
    path = Path(str(pack.get("package") or pack.get("path") or ""))
    if not path.is_file():
        raise PackError(f"底稿包文件不存在：{path}")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != str(pack.get("sha256") or ""):
        raise PackError("底稿包 sha256 与清单不一致（文件可能被改动），拒绝归档")

    source = _txt(getattr(ledger, "source", ""))
    payload = {
        "archived": True,
        "archived_at": _now(),
        "archive_by": str(archive_by).strip(),
        "note": str(note or "").strip(),
        "source": source,
        "pack_id": _txt(pack.get("pack_id")),
        "package": str(path),
        "package_sha256": digest,
        "workpaper_count": int(pack.get("workpaper_count") or 0),
        "sheet_count": int(pack.get("sheet_count") or 0),
        "note_legal": ARCHIVE_LEGAL_NOTE,
    }
    target = _archive_file(source, out_root)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, target)
    payload["path"] = str(target)
    return payload
