# -*- coding: utf-8 -*-
"""导出件复核回灌（离线复核 → 本地状态库）。

补齐的工作流环节
----------------
工作台既定流程是「**自动生成 → 导出 Excel → 人工复核 → 复核后回灌**」：
``workpaper_report`` / ``workpaper_export`` 负责前两步，``workpaper_editor`` 负责状态机与
本地持久化，**但缺少"把 Excel 里填好的签署与结论读回来"这一步**。本模块补上它。

诚实与安全边界
--------------
- **账套只读**：只解析导出件，只写 ``输出/底稿编制/<账套指纹>.json``，绝不回写账套；
- **不代下结论**：Excel 未填结论时，**不得**把状态置为「待复核/已复核」；
- **结论闭集**：只接受 ``assurance.CONCLUSION_OPTIONS``（含历史别名归一），
  未登记写法 → 该条 **rejected**，不擅自映射；
- **防倒退**：本地已是「已复核」时，任何回灌改写/降级均 **rejected**（``force`` 不豁免）；
- **不新建首次编制链**：Excel 编制人不能替代本地提交；批准时本地必须已待复核、
  已有原编制者和原结论，且回灌结论不得改写它；
- **时间戳以 Excel 为准**：仅用于离线导入历史签署时间，不等于 HTTP 在线签署时钟；
- 文件缺失 / 缺 ``openpyxl`` 时给出可行动报错，不静默跳过。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Optional

from workbench.assurance import canonical_signer_name, normalize_conclusion, same_signer
from workbench.engine.workpaper_editor import (
    WorkpaperEdit,
    WorkpaperEditStore,
    approve_review,
    build_edit_items,
    cell_text,
    kind_of,
    submit_for_review,
)
from workbench.paths import out_dir

logger = logging.getLogger(__name__)

__all__ = [
    "ReviewImportError",
    "ImportOutcome",
    "parse_workbook_header",
    "import_reviews",
]

#: 默认状态库目录（``输出/底稿编制``，服从 WORKBENCH_OUT_DIR）
DEFAULT_STATE_DIR: Path = out_dir("底稿编制")

#: 导出件抬头区中与复核相关的标签
_HEADER_LABELS: frozenset[str] = frozenset({
    "底稿ID", "底稿名称", "索引号", "审计事项", "文件夹",
    "编制人", "编制日期", "复核人", "复核日期", "审计结论", "审计说明",
})

#: 抬头区终止标记（其下是数据区表头）
_STOP_LABEL = "区域名"

#: 允许导入为「已复核」的结论（三态闭集；"须进一步获取证据"仍可复核，但需复核人签名）
_REVIEWABLE_CONCLUSIONS: frozenset[str] = frozenset({"可以确认", "须调整", "须进一步获取证据"})


class ReviewImportError(RuntimeError):
    """回灌无法进行（目录不存在 / 缺 openpyxl / 文件损坏）。"""


@dataclass
class ImportOutcome:
    """单张导出件的回灌结论。"""

    workbook: str
    idx: str = ""
    name: str = ""
    action: str = "skipped"        # imported / unchanged / rejected / skipped
    status: str = ""
    reason: str = ""

    def as_dict(self) -> dict[str, str]:
        return {
            "workbook": self.workbook, "idx": self.idx, "name": self.name,
            "action": self.action, "status": self.status, "reason": self.reason,
        }


def _date_text(value: Any) -> str:
    """日期单元格 → 文本（datetime 到分钟；date 到日；其余按文本归一）。"""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M")
    if isinstance(value, date):
        return value.strftime("%Y-%m-%d")
    return cell_text(value)


def _require_openpyxl():
    try:
        import openpyxl  # noqa: F401
    except ImportError as exc:  # pragma: no cover - 取决于环境
        raise ReviewImportError(
            "回灌导出件需要 openpyxl，当前环境未安装。"
            "请执行：<venv>\\Scripts\\python.exe -m pip install openpyxl"
        ) from exc
    return openpyxl


def parse_workbook_header(path: str | Path) -> dict[str, str]:
    """解析导出件**首个工作表**的抬头区，返回 ``{标签: 值}``（只读，不修改文件）。"""
    openpyxl = _require_openpyxl()
    file = Path(path)
    if not file.is_file():
        raise ReviewImportError(f"导出件不存在：{file}")
    try:
        wb = openpyxl.load_workbook(file, read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001 - 损坏/加密等统一包装
        raise ReviewImportError(f"无法打开导出件 {file.name}：{exc}") from exc
    try:
        ws = wb[wb.sheetnames[0]]
        header: dict[str, str] = {}
        for row in ws.iter_rows(min_row=1, max_row=40, max_col=3, values_only=True):
            label = cell_text(row[0]) if row else ""
            if not label:
                continue
            if label == _STOP_LABEL:
                break
            if label in _HEADER_LABELS:
                value = row[1] if len(row) > 1 else None
                header[label] = _date_text(value) if "日期" in label else cell_text(value)
        return header
    finally:
        wb.close()


def _workpaper_maps(ledger: Any) -> tuple[dict[str, str], dict[str, str]]:
    """返回 ``底稿ID→idx`` 与 ``idx→底稿ID``；两种标识均可定位待办。"""
    id_to_idx: dict[str, str] = {}
    idx_to_id: dict[str, str] = {}
    for item in build_edit_items(ledger):
        wid = item.get("workpaper_id")
        idx = item.get("idx")
        if wid and idx:
            id_to_idx[str(wid)] = str(idx)
            idx_to_id[str(idx)] = str(wid)
    return id_to_idx, idx_to_id


def _idx_by_workpaper_id(ledger: Any) -> dict[str, str]:
    """兼容旧测试/调用的 ``底稿ID`` → ``idx`` 映射。"""
    return _workpaper_maps(ledger)[0]


def _target_status(preparer: str, prepared_at: str, reviewer: str,
                   reviewed_at: str, conclusion: str) -> tuple[str, str]:
    """由签署与结论推导目标状态；返回 ``(状态, 拒绝原因)``（原因非空即不得导入）。"""
    if reviewer or reviewed_at:
        if not (reviewer and reviewed_at):
            return "待复核", "复核人/复核日期未成对填写（无法确认复核完成）"
        if not conclusion:
            return "待复核", "已填复核人但审计结论为空（不得复核通过）"
        if conclusion not in _REVIEWABLE_CONCLUSIONS:
            return "待复核", f"结论「{conclusion}」不在可复核闭集内"
        return "已复核", ""
    if preparer or prepared_at:
        if not conclusion:
            return "编制中", "未填审计结论（不得提交复核）"
        return "待复核", ""
    if conclusion:
        return "编制中", "仅有结论、无编制/复核签署"
    return "", "抬头区无复核信息（未填写）"


def import_reviews(
    export_dir: str | Path,
    *,
    ledger: Any,
    store: Optional[WorkpaperEditStore] = None,
    force: bool = False,
    dry_run: bool = False,
    unanswered_by_workpaper: Optional[dict[str, list[str]]] = None,
    todo_gate_loaded: bool = False,
) -> dict[str, Any]:
    """把导出件里的签署/结论回灌到本地状态库（只写状态文件，不碰账套）。

    ``force`` 仅为兼容旧调用保留；已复核记录的降级/改写始终拒绝，须走人工退回流程。
    ``unanswered_by_workpaper`` 提供底稿 ID → 未答复待办编号；复核完成前必须为空。
    直接调用方未显式提供映射时，从默认 todo store 加载；测试隔离可用
    ``todo_gate_loaded=True`` 明确表示已注入完整映射（含空映射）。
    ``dry_run=True`` 只计算不落盘。
    """
    directory = Path(export_dir)
    if not directory.is_dir():
        raise ReviewImportError(f"导出目录不存在：{directory}")
    files = sorted(p for p in directory.glob("*.xlsx") if p.is_file() or p.is_symlink())
    if not files:
        raise ReviewImportError(
            f"目录内没有 .xlsx 导出件：{directory}（CSV 导出不含抬头区结构，无法回灌）"
        )
    _require_openpyxl()

    # 注意：不能用 ``store or ...`` —— ``WorkpaperEditStore.__len__`` 让空 store 变成假值，
    # 会静默改用默认目录（实测踩过：传入的 store 被忽略）。
    edit_store = store if store is not None else WorkpaperEditStore(
        DEFAULT_STATE_DIR, getattr(ledger, "source", "")
    )
    edit_store.load()
    idx_map, idx_to_wid = _workpaper_maps(ledger)
    if unanswered_by_workpaper is None and not todo_gate_loaded:
        from workbench.todo_store import store_for
        unanswered_by_workpaper = store_for(str(getattr(ledger, "source", ""))).unanswered_by_workpaper()
    unanswered_by_workpaper = unanswered_by_workpaper or {}

    outcomes: list[ImportOutcome] = []
    # 批准/冻结只能引用本批导入前的持久化状态。同一 key 的多份工作簿按目录
    # 排序逐个处理时，若允许使用前一份刚修改的内存记录，即可同批先提交后批准。
    seen_in_batch: set[str] = set()
    for path in files:
        outcome = ImportOutcome(workbook=path.name)
        if path.is_symlink() or bool(getattr(path, "is_junction", lambda: False)()):
            outcome.action = "rejected"
            outcome.reason = "拒绝回灌符号链接或链接型导出件，请使用目录内的普通 .xlsx 文件"
            outcomes.append(outcome)
            continue
        try:
            header = parse_workbook_header(path)
        except ReviewImportError as exc:
            outcome.action, outcome.reason = "rejected", str(exc)
            outcomes.append(outcome)
            continue

        name = header.get("底稿名称", "")
        wid = header.get("底稿ID", "")
        idx = idx_map.get(wid) or header.get("索引号", "")
        outcome.name = name
        outcome.idx = idx
        if not idx:
            outcome.action = "rejected"
            outcome.reason = f"无法定位底稿（底稿ID={wid!r}，索引号={header.get('索引号', '')!r}）"
            outcomes.append(outcome)
            continue

        preparer = header.get("编制人", "")
        prepared_at = header.get("编制日期", "")
        reviewer = header.get("复核人", "")
        reviewed_at = header.get("复核日期", "")
        conclusion_raw = header.get("审计结论", "")
        narrative = header.get("审计说明", "")

        conclusion = ""
        if conclusion_raw:
            try:
                conclusion = normalize_conclusion(conclusion_raw)
            except ValueError as exc:
                outcome.action, outcome.reason = "rejected", str(exc)
                outcomes.append(outcome)
                continue

        target, blocked_reason = _target_status(
            preparer, prepared_at, reviewer, reviewed_at, conclusion
        )
        if not target:
            outcome.action, outcome.reason = "skipped", blocked_reason
            outcomes.append(outcome)
            continue
        if idx in seen_in_batch:
            outcome.action = "rejected"
            outcome.reason = "同一批次包含同一底稿的多份导出件；拒绝按文件顺序连续提交/批准，请核对后逐份导入"
            outcomes.append(outcome)
            continue
        seen_in_batch.add(idx)
        edit = edit_store.get(
            idx, name=name, folder=header.get("文件夹", ""), kind=kind_of(name)
        )
        # 后续批准/冻结统一引用这份本批导入前的独立快照。
        original = WorkpaperEdit.from_dict(edit.as_dict())
        outcome.status = target
        if blocked_reason:
            # 有签署但不足以推进到复核：保留较低状态并留痕（不是失败）
            outcome.action, outcome.reason = "skipped", blocked_reason
            outcomes.append(outcome)
            continue
        if original.status == "已复核":
            outcome.action = "rejected"
            outcome.reason = "本地已复核；回灌不得改写签署、结论或降级，须走人工退回流程"
            outcomes.append(outcome)
            continue
        if original.status == "待复核" and target != "已复核":
            outcome.action = "rejected"
            outcome.reason = "本地已待复核；普通回灌不得退回编制中或改写编制链，只能由复核人批准或走独立退回流程"
            outcomes.append(outcome)
            continue
        linked_wid = str(wid or idx_to_wid.get(str(idx), ""))
        unanswered = list(unanswered_by_workpaper.get(linked_wid, []))
        if target == "已复核" and unanswered:
            outcome.action = "rejected"
            outcome.reason = f"底稿有未答复待办，不得复核通过：{unanswered[:10]}"
            outcomes.append(outcome)
            continue

        before = edit.as_dict()
        try:
            if conclusion:
                from workbench.assurance import ensure_conclusion_supported
                ensure_conclusion_supported(
                    conclusion, idx=idx, evidence=None,
                    account_codes=getattr(edit, "account_codes", None),
                    explicit=getattr(edit, "required_human_programs", None),
                )
            if target == "待复核":
                # 本地必须已有编制者和结论；Excel 只能执行与本地一致的离线提交，
                # 不得首次建立编制链或改写已保存结论。
                original_preparer = str(original.preparer or "").strip()
                if not original_preparer:
                    raise ValueError("本地原编制者缺失，不能由 Excel 首次建立编制链；请先在系统保存编制信息")
                if not original.conclusion:
                    raise ValueError("本地原审计结论缺失，不能由 Excel 首次补写后提交")
                if preparer and not same_signer(preparer, original_preparer):
                    raise ValueError("回灌编制者与本地原编制者不一致，拒绝覆盖")
                if conclusion != original.conclusion:
                    raise ValueError("回灌结论与本地已保存结论不一致，拒绝在提交时改写")
                original_prepared_at = str(original.prepared_at or "").strip()
                submit_for_review(edit, preparer=original_preparer)
                # 已有编制日期不得被 Excel 覆盖；首次提交由状态机生成日期。
                if original_prepared_at:
                    edit.prepared_at = original_prepared_at
                edit.reviewer = ""
                edit.reviewed_at = ""
            elif target == "已复核":
                # 批准只能发生在本地已提交的待复核记录上；Excel 编制字段不得
                # 用来新建一条“看似完整”的编制链或替代提交动作。
                if original.status != "待复核":
                    raise ValueError("回灌复核通过前，本地记录必须已处于待复核；禁止同批先提交后批准或跳过提交")
                original_preparer = str(original.preparer or "").strip()
                if not original_preparer:
                    raise ValueError("本地原编制者缺失，不能复核通过；需人工核对迁移")
                if preparer and not same_signer(preparer, original_preparer):
                    raise ValueError("回灌编制者与本地原编制者不一致，拒绝覆盖")
                if not original.conclusion:
                    raise ValueError("本地原审计结论缺失，不能在批准时由 Excel 补写；需人工核对迁移")
                if not str(original.prepared_at or "").strip():
                    raise ValueError("本地原编制日期缺失，不能在批准时由 Excel 补写；需人工核对迁移")
                if conclusion != original.conclusion:
                    raise ValueError("回灌结论与本地已提交结论不一致，拒绝在复核阶段改写")
                original_prepared_at = str(original.prepared_at or "")
                edit.preparer = original_preparer
                approve_review(edit, reviewer=canonical_signer_name(reviewer))
                edit.reviewed_at = reviewed_at
                edit.prepared_at = original_prepared_at
            else:  # 编制中：允许更新草稿说明/结论，但不得新建或改写签署元数据。
                if preparer and edit.preparer and not same_signer(preparer, edit.preparer):
                    raise ValueError("回灌编制者与本地原编制者不一致，拒绝覆盖")
                if preparer and not edit.preparer:
                    raise ValueError("本地尚无编制者；请先在系统保存编制信息，不能由 Excel 首次建立编制链")
                if prepared_at and edit.prepared_at and prepared_at != edit.prepared_at:
                    raise ValueError("回灌编制日期与本地原编制日期不一致，拒绝覆盖")
                if prepared_at and not edit.prepared_at:
                    raise ValueError("本地尚无编制日期；不能由 Excel 首次建立签署时间")
                edit.reviewer = ""
                edit.reviewed_at = ""
                if conclusion:
                    edit.conclusion = conclusion
                edit.status = "编制中"
        except (ValueError, TypeError) as exc:
            outcome.action = "rejected"
            outcome.reason = str(exc)
            outcomes.append(outcome)
            continue
        if narrative:
            edit.execution = narrative
        after = edit.as_dict()

        if after == before:
            outcome.action = "unchanged"
        else:
            outcome.action = "imported"
            edit_store.put(edit)
        outcomes.append(outcome)

    if not dry_run and any(item.action == "imported" for item in outcomes):
        edit_store.save()

    counts = {key: sum(1 for item in outcomes if item.action == key)
              for key in ("imported", "unchanged", "rejected", "skipped")}
    return {
        "dir": str(directory),
        "files": len(files),
        "dry_run": bool(dry_run),
        "store": str(edit_store.path),
        "counts": counts,
        "items": [item.as_dict() for item in outcomes],
    }
