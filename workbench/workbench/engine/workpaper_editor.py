# -*- coding: utf-8 -*-
"""底稿编制与复核（**在线编制**的确定性内核）。

补齐既有能力的缺口
------------------
``workpaper_report.py`` 只做「**生成 → 导出**」（审定表 / 明细表 / 底稿索引 → Excel），
**没有内置编辑器**，编制与复核只能在 Excel 里手工做（见 ``docs/user-manual.md``）。
本模块补上这一层：**单张底稿的编辑状态、签核留痕、状态流转与本地持久化**。

诚实与安全边界
--------------
- **只读账套**：所有编辑状态写到独立的 ``输出/底稿编制/<账套指纹>.json``，
  **绝不回写账套库**（与全项目只读原则一致）；
- **结论为闭集**：只接受 :data:`workbench.assurance.CONCLUSION_OPTIONS`
  三态（可以确认 / 须调整 / 须进一步获取证据），未登记写法直接报错，不擅自映射；
- **不得代下结论**：新建底稿的 ``conclusion`` 一律为空；``submit_for_review``
  在结论为空时**拒绝**（对应白皮书「AI 不得代替审计师下结论」）；
- **证据不足不得流转为已复核**：``缺数据`` / ``不适用`` 状态必须写明原因
  （复用 :func:`workbench.assurance.data_limitation_note` 的**规定格式**），
  且**不能**被 ``submit_for_review`` / ``approve_review`` 通过；
- **成功形态仅「已复核」**：与 ``assurance.SUCCESSFUL_PROCEDURE_STATUSES`` 的取向一致。

一张底稿的要素（对齐白皮书 A.11 / A.13 / A.14）
-----------------------------------------------
- 审计说明**三段式**：审计目标与范围 / 程序执行与主要发现 / 审计结论；
  前两段可由系统给「AI 草稿」（确定性模板，不调 LLM），第三段由三态结论驱动；
- 签署：编制者及日期、复核者及日期；
- 数据限制标注：⚪/⏳ 规定格式（来自 ``assurance``）。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterable, Optional

from workbench.assurance import (
    CONCLUSION_OPTIONS,
    DATA_LIMITATION_MARKERS,
    data_limitation_note,
    normalize_conclusion,
    ensure_human_evidence_cleared,
    same_signer,
)
from workbench.engine.workpaper_cells import check_editable, numeric_columns

logger = logging.getLogger(__name__)

__all__ = [
    "WORKPAPER_STATUSES",
    "SUCCESSFUL_STATUSES",
    "FLOW_STATUSES",
    "NARRATIVE_SECTIONS",
    "KIND_RULES",
    "WorkpaperEdit",
    "WorkpaperEditStore",
    "WorkpaperEditError",
    "EditTransitionError",
    "CellEditError",
    "EditConflictError",
    "CellEditStore",
    "CELL_EDIT_ROOT",
    "suggest_narrative",
    "account_fingerprint",
    "coverage_by_folder",
    "export_edit_markdown",
    "kind_of",
    "cell_text",
    "build_edit_items",
]

# --------------------------------------------------------------------------- #
# 状态机
# --------------------------------------------------------------------------- #
#: 底稿状态（闭集）。成功形态**仅**「已复核」。
WORKPAPER_STATUSES: tuple[str, ...] = (
    "未开始",
    "编制中",
    "待复核",
    "已复核",
    "不适用",
    "缺数据",
)

#: 唯一计入"完成"的状态（与 assurance.SUCCESSFUL_PROCEDURE_STATUSES 取向一致）
SUCCESSFUL_STATUSES: frozenset[str] = frozenset({"已复核"})

#: 允许"编制→待复核→已复核"流转的状态（非成功、非终态阻断）
FLOW_STATUSES: frozenset[str] = frozenset({"未开始", "编制中", "待复核"})

#: 需写明原因才能进入的状态（证据不足类）
REASON_REQUIRED_STATUSES: frozenset[str] = frozenset({"不适用", "缺数据"})

#: 审计说明三段式（白皮书 A.11 §1.6.4 / assurance.AUDIT_NARRATIVE_SECTIONS）
NARRATIVE_SECTIONS: tuple[str, ...] = (
    "审计目标与范围",
    "程序执行与主要发现",
    "审计结论",
)


class WorkpaperEditError(ValueError):
    """底稿编制数据非法（索引号为空 / 状态未知 / 结论未登记等）。"""


class EditTransitionError(WorkpaperEditError):
    """状态流转被守卫拒绝（附可读原因，供界面直接提示）。"""


# --------------------------------------------------------------------------- #
# 数据模型
# --------------------------------------------------------------------------- #
@dataclass
class WorkpaperEdit:
    """一张底稿的编制状态（**全部 JSON 可序列化**，便于落盘与断点续编）。"""

    idx: str                                   # 索引号及编号（唯一键）
    name: str = ""                             # 底稿名称
    folder: str = ""                           # 所属文件夹 / 阶段
    kind: str = "audit"                        # audit/detail/program/memo/checklist/report/index
    goal: str = ""                             # 第一段：审计目标与范围
    execution: str = ""                        # 第二段：程序执行与主要发现
    conclusion: str = ""                       # 第三段驱动：三态之一（空＝未下结论）
    status: str = "未开始"
    preparer: str = ""                         # 编制者
    prepared_at: str = ""                      # 编制日期（YYYY-MM-DD HH:MM）
    reviewer: str = ""                         # 复核者
    reviewed_at: str = ""                      # 复核日期
    limitations: list[str] = field(default_factory=list)   # 数据限制标注（规定格式）
    note: str = ""                             # 备注 / 流转原因
    workpaper_id: str = ""                    # 账套底稿数字 ID（HTTP 归属/待办）
    account_codes: list[str] = field(default_factory=list)
    required_human_programs: list[str] = field(default_factory=list)
    human_evidence: Any = None                 # 请求自报证据；当前不得据此解除 pending

    def __post_init__(self) -> None:
        self.idx = str(self.idx or "").strip()
        if not self.idx:
            raise WorkpaperEditError("索引号（idx）不能为空")
        if self.status not in WORKPAPER_STATUSES:
            raise WorkpaperEditError(
                f"未知底稿状态 {self.status!r}（允许：{'、'.join(WORKPAPER_STATUSES)}）"
            )
        if self.conclusion:
            # 触发闭集校验：未登记写法直接报错，不擅自映射。
            # 统一包装为本模块的 WorkpaperEditError，便于调用方单一捕获。
            try:
                self.conclusion = normalize_conclusion(self.conclusion)
            except ValueError as exc:
                raise WorkpaperEditError(str(exc)) from exc

    # -- 便捷 --------------------------------------------------------------
    @property
    def done(self) -> bool:
        """是否达到成功形态（仅「已复核」）。"""
        return self.status in SUCCESSFUL_STATUSES

    @property
    def blocked(self) -> bool:
        """是否处于证据不足的终止态（不得流转为已复核）。"""
        return self.status in REASON_REQUIRED_STATUSES

    @property
    def narrative(self) -> str:
        """三段式说明的合成文本（第三段由结论驱动）。"""
        third = (
            f"【{self.conclusion}】"
            if self.conclusion
            else "【待审计师填写】结论须由审计师选择，系统不代下结论。"
        )
        return (
            f"1）{NARRATIVE_SECTIONS[0]}：{self.goal or '（待填写）'}\n"
            f"2）{NARRATIVE_SECTIONS[1]}：{self.execution or '（待填写）'}\n"
            f"3）{NARRATIVE_SECTIONS[2]}：{third}"
        )

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "WorkpaperEdit":
        data = dict(payload or {})
        data["limitations"] = [str(x) for x in (data.get("limitations") or [])]
        known = {f for f in cls.__dataclass_fields__}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in data.items() if k in known})


# --------------------------------------------------------------------------- #
# 状态流转（守卫集中在此，界面只调这里，避免规则散落）
# --------------------------------------------------------------------------- #
def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def start_drafting(edit: WorkpaperEdit) -> WorkpaperEdit:
    """开始编制（未开始 → 编制中）。已是「编制中/待复核」则原样返回（幂等）。"""
    if edit.blocked:
        raise EditTransitionError(
            f"该底稿处于「{edit.status}」（证据不足终止态），不得开始编制；"
            "请先补齐资料并说明后再编制"
        )
    if edit.status == "已复核":
        raise EditTransitionError("该底稿已复核；如需修改请先撤销复核（由复核人操作）")
    if edit.status == "未开始":
        edit.status = "编制中"
    return edit


def submit_for_review(edit: WorkpaperEdit, *, preparer: str) -> WorkpaperEdit:
    """编制完成 → 待复核。**结论为空则拒绝**（不得代替审计师下结论）。"""
    if edit.blocked:
        raise EditTransitionError(
            f"该底稿处于「{edit.status}」，不得提交复核；请先按数据限制标注补齐资料"
        )
    if edit.status == "已复核":
        raise EditTransitionError("该底稿已复核，无需重复提交")
    if edit.status != "编制中":
        raise EditTransitionError(
            f"该底稿当前为「{edit.status or '未开始'}」，必须先处于编制中才能提交；禁止重复提交或跳步"
        )
    if not str(preparer or "").strip():
        raise EditTransitionError("请填写编制者后再提交复核")
    if not edit.conclusion:
        raise EditTransitionError(
            f"请先选择审计结论（{' / '.join(CONCLUSION_OPTIONS)}）后再提交复核"
        )
    if edit.conclusion == "须进一步获取证据":
        raise EditTransitionError("“须进一步获取证据”不能提交待复核")
    ensure_human_evidence_cleared(
        idx=edit.idx, account_codes=edit.account_codes or None,
        evidence=edit.human_evidence, action="提交待复核")
    edit.status = "待复核"
    edit.preparer = str(preparer).strip()
    edit.prepared_at = _now()
    return edit


def approve_review(edit: WorkpaperEdit, *, reviewer: str) -> WorkpaperEdit:
    """复核通过 → 已复核。**必须先「待复核」**，且不得跳过编制。"""
    if edit.status == "已复核":
        raise EditTransitionError("该底稿已复核")
    if edit.status != "待复核":
        raise EditTransitionError(
            f"该底稿当前为「{edit.status}」，未完成编制，不能直接复核通过"
        )
    reviewer_name = str(reviewer or "").strip()
    if not reviewer_name:
        raise EditTransitionError("请填写复核者后再复核通过")
    preparer_name = str(edit.preparer or "").strip()
    if not preparer_name:
        raise EditTransitionError("原编制者缺失，不能复核通过；需人工核对并迁移签署记录")
    if same_signer(reviewer_name, preparer_name):
        raise EditTransitionError("编制者与复核者不得为同一人（职责分离）")
    if not edit.conclusion:
        # 双保险：待复核态理论上必有结论，但仍显式防守
        raise EditTransitionError("该底稿缺少审计结论，不能复核通过")
    if edit.conclusion == "须进一步获取证据":
        raise EditTransitionError("“须进一步获取证据”不能复核通过")
    ensure_human_evidence_cleared(
        idx=edit.idx, account_codes=edit.account_codes or None,
        evidence=edit.human_evidence, action="复核通过")
    edit.status = "已复核"
    edit.reviewer = str(reviewer).strip()
    edit.reviewed_at = _now()
    return edit


def mark_not_applicable(edit: WorkpaperEdit, *, reason: str) -> WorkpaperEdit:
    """标记「不适用」（必须写明原因，按白皮书规定格式留痕）。"""
    return _mark_limitation(edit, status="不适用", reason=reason)


def mark_missing_data(edit: WorkpaperEdit, *, reason: str) -> WorkpaperEdit:
    """标记「缺数据」（必须写明原因，按白皮书规定格式留痕）。"""
    return _mark_limitation(edit, status="缺数据", reason=reason)


def _mark_limitation(edit: WorkpaperEdit, *, status: str, reason: str) -> WorkpaperEdit:
    text = str(reason or "").strip()
    if not text:
        raise EditTransitionError(f"标记「{status}」必须写明原因，不得留空")
    # 「不适用」在白皮书里有同名标注；「缺数据」归入「数据限制」（规定格式）
    marker_status = status if status in DATA_LIMITATION_MARKERS else "数据限制"
    note = data_limitation_note(marker_status, text)
    edit.status = status
    edit.note = text
    edit.limitations = list(dict.fromkeys([*(edit.limitations or []), note]))
    edit.conclusion = ""      # 证据不足时不得保留结论
    edit.reviewer = ""
    edit.reviewed_at = ""
    return edit


# --------------------------------------------------------------------------- #
# 索引与类型（界面与「导出件回灌」共用，避免两套唯一键规则）
# --------------------------------------------------------------------------- #
#: 底稿名称 → 类型（顺序即优先级；与界面 ``_KIND_RULES`` 同义）
KIND_RULES: tuple[tuple[str, str], ...] = (
    ("审定表", "audit"),
    ("明细表", "detail"),
    ("程序表", "program"),
    ("穿行测试", "data"),
    ("测试", "data"),
    ("沟通函", "memo"),
    ("询问", "memo"),
    ("纪要", "memo"),
    ("声明", "memo"),
    ("归档", "memo"),
    ("核对表", "checklist"),
    ("评价表", "checklist"),
    ("报告", "report"),
    ("索引", "index"),
    ("清单", "index"),
)


def kind_of(name: str) -> str:
    """按底稿名判定类型（未命中为 ``data``）。"""
    text = str(name or "")
    for token, kind in KIND_RULES:
        if token in text:
            return kind
    return "data"


def cell_text(value: Any) -> str:
    """DataFrame 单元格 → 文本。

    ``None`` / ``NaN`` / ``NaT`` / 空白 → 空串（否则 ``str(nan)`` 会被当成真实索引号）；
    整型浮点去掉 ``.0``（底稿 ID 在库里是整型）。
    """
    if value is None:
        return ""
    if isinstance(value, float):
        if value != value:   # NaN 自身不相等
            return ""
        if value.is_integer():
            return str(int(value))
    text = str(value).strip()
    return "" if text.lower() in {"nan", "nat", "none"} else text


def build_edit_items(ledger: Any, index: Any = None) -> list[dict[str, str]]:
    """构建底稿清单 ``[{idx,name,folder,kind,workpaper_id}]``（唯一键，保序）。

    **唯一键规则**（与界面完全一致）：优先「索引号」；为空则 ``WP<底稿ID>``；
    若索引号重复，追加 ``#<底稿ID>`` 消歧——**不得为去重而丢弃底稿**
    （实测 514 条注册仅 358 个不同索引号）。

    ``index`` 可传入已构建的 :func:`workpaper_report.build_workpaper_index` 结果，
    避免重复构建；无底稿层时返回空表（审定表回退由界面负责）。
    """
    if index is None:
        from workbench.engine.workpaper_report import build_workpaper_index

        try:
            index = build_workpaper_index(ledger)
        except Exception:  # noqa: BLE001 - 无底稿层时由调用方降级
            return []
    if index is None or len(index) == 0:
        return []
    items: list[dict[str, str]] = []
    used: set[str] = set()
    for _, row in index.iterrows():
        wid = cell_text(row.get("底稿ID"))
        name = cell_text(row.get("底稿名称")) or "（未命名底稿）"
        base = cell_text(row.get("索引号")) or (f"WP{wid}" if wid else f"ROW{len(items) + 1}")
        key = base if base not in used else f"{base}#{wid or len(items) + 1}"
        used.add(key)
        items.append({
            "idx": key,
            "name": name,
            "folder": cell_text(row.get("文件夹")) or "未分类",
            "kind": kind_of(name),
            "workpaper_id": wid,
        })
    return items


# --------------------------------------------------------------------------- #
# 持久化（JSON；按账套隔离）
# --------------------------------------------------------------------------- #
_SAFE_RE = re.compile(r"[^\w\u4e00-\u9fff]+")


def account_fingerprint(source: str | Path) -> str:
    """按账套来源路径生成稳定指纹（同账套复用同一份编制记录）。

    形如 ``示例企业2024-12_底稿-3f9a1c2b``：可读前缀 + 路径短哈希，
    便于人工辨认，且不同目录下同名账套不会互相串写。
    """
    text = str(source or "").strip()
    if not text:
        return "未命名账套"
    path = Path(text)
    stem = _SAFE_RE.sub("_", path.stem)[:48] or "账套"
    try:
        key = str(path.resolve()).lower().encode("utf-8")
    except OSError:  # pragma: no cover - 极端路径
        key = text.lower().encode("utf-8")
    return f"{stem}-{hashlib.sha256(key).hexdigest()[:8]}"


class WorkpaperEditStore:
    """底稿编制记录的本地存储（**只写独立目录，不碰账套**）。

    ``base_dir`` 默认 ``<cwd>/输出/底稿编制``；每个账套一个 JSON 文件。
    写入采用**原子替换**（先写临时文件再 ``replace``），避免中断产生半截文件。
    """

    def __init__(self, base_dir: str | Path, source: str | Path) -> None:
        self.base_dir = Path(base_dir)
        self.source = str(source or "")
        self.fingerprint = account_fingerprint(self.source)
        self.path = self.base_dir / f"{self.fingerprint}.json"
        self._edits: dict[str, WorkpaperEdit] = {}
        self._loaded = False
        self._load_failed = False

    # -- 读写 --------------------------------------------------------------
    def load(self) -> "WorkpaperEditStore":
        """读取编辑库。

        文件不存在时为空；已存在但不可读、JSON/结构损坏或含非法记录时 fail-closed。
        不得静默从空开始或跳过部分签署后再保存，否则一次普通复核可能覆盖历史痕迹。
        """
        self._edits = {}
        self._loaded = True
        self._load_failed = False
        if not self.path.exists():
            return self
        if self.path.is_symlink() or bool(getattr(self.path, "is_junction", lambda: False)()) \
                or not self.path.is_file():
            self._load_failed = True
            raise WorkpaperEditError("底稿编制记录必须是普通文件，拒绝链接/目录")
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, ValueError) as exc:
            self._load_failed = True
            raise WorkpaperEditError(
                "底稿编制记录完整可读校验失败；拒绝按空状态继续或覆盖原文件"
            ) from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("edits"), dict):
            self._load_failed = True
            raise WorkpaperEditError("底稿编制记录结构非法：缺少 edits 对象")
        for idx, raw in payload["edits"].items():
            if not isinstance(raw, dict):
                self._load_failed = True
                raise WorkpaperEditError(f"底稿编制记录 {idx} 不是对象；拒绝跳过并覆盖")
            try:
                self._edits[str(idx)] = WorkpaperEdit.from_dict(raw)
            except WorkpaperEditError as exc:
                self._load_failed = True
                raise WorkpaperEditError(
                    f"底稿编制记录 {idx} 非法；拒绝跳过并覆盖：{exc}"
                ) from exc
        return self

    def save(self) -> Path:
        """落盘（同目录唯一临时文件 + fsync + os.replace），拒绝链接目标。"""
        if self._load_failed:
            raise WorkpaperEditError("此前读取编制记录失败；保存已锁定，请人工核对迁移后重新加载")
        if not self._loaded and self.path.exists():
            # 未加载的实例不能直接以内存中的部分记录覆盖磁盘。
            self.load()
        self.base_dir.mkdir(parents=True, exist_ok=True)
        if self.path.is_symlink() or bool(getattr(self.path, "is_junction", lambda: False)()):
            raise WorkpaperEditError("拒绝写入符号链接或联接型底稿编制记录")
        if self.path.exists() and not self.path.is_file():
            raise WorkpaperEditError("底稿编制记录路径不是普通文件，拒绝替换")
        payload = {
            "version": 1,
            "source": self.source,
            "fingerprint": self.fingerprint,
            "saved_at": _now(),
            "edits": {idx: edit.as_dict() for idx, edit in self._edits.items()},
        }
        text = json.dumps(payload, ensure_ascii=False, indent=1)
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{self.path.stem}.", suffix=".tmp", dir=self.base_dir)
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, self.path)
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                logger.warning("临时编制记录清理失败：%s", tmp)
        return self.path

    # -- 访问 --------------------------------------------------------------
    @property
    def edits(self) -> dict[str, WorkpaperEdit]:
        if not self._loaded:
            self.load()
        return self._edits

    def get(self, idx: str, *, name: str = "", folder: str = "", kind: str = "audit") -> WorkpaperEdit:
        """取一条编制记录；不存在则按给定元信息**新建**（结论为空，状态「未开始」）。"""
        key = str(idx or "").strip()
        if not key:
            raise WorkpaperEditError("索引号不能为空")
        item = self.edits.get(key)
        if item is None:
            item = WorkpaperEdit(idx=key, name=name, folder=folder, kind=kind)
            self.edits[key] = item
        else:
            # 元信息以入参为准刷新（账套/底稿库可能更新名称）
            if name:
                item.name = name
            if folder:
                item.folder = folder
            if kind:
                item.kind = kind
        return item

    def put(self, edit: WorkpaperEdit) -> WorkpaperEdit:
        self.edits[edit.idx] = edit
        return edit

    def has(self, idx: str) -> bool:
        return str(idx) in self.edits

    def __len__(self) -> int:
        return len(self.edits)


# --------------------------------------------------------------------------- #
# 单元格覆盖层（M2E）：只写独立目录，**绝不回写账套**
# --------------------------------------------------------------------------- #
#: 单元格覆盖层根目录（``03_workbench/输出/底稿编制``）
from workbench.paths import out_dir

CELL_EDIT_ROOT: Path = out_dir("底稿编制")

#: 单格文本上限（防止把整段说明塞进金额格）
_CELL_VALUE_MAX = 200


class CellEditError(WorkpaperEditError):
    """单元格写入被拒绝（携带机器可读 ``code`` 与可读 ``reason``）。

    ``code`` 取 ``"forbidden"``（不在白名单 / 公式 / 表头）或 ``"invalid"``
    （类型、长度、数值格式等不合法），供 HTTP 层分别映射 403 / 400。
    """

    def __init__(self, code: str, reason: str) -> None:
        self.code = str(code)
        self.reason = str(reason)
        super().__init__(self.reason)


class EditConflictError(WorkpaperEditError):
    """``base_revision`` 与当前覆盖层不一致（并发编辑冲突）。"""

    def __init__(
        self,
        current_revision: str,
        submitted_revision: str,
        conflicts: Optional[list[dict[str, Any]]] = None,
    ) -> None:
        self.current_revision = str(current_revision or "")
        self.submitted_revision = str(submitted_revision or "")
        self.conflicts = list(conflicts or [])
        super().__init__("覆盖层已被其他修改更新（revision 不匹配），请刷新后重试")


def _as_int(value: Any) -> Optional[int]:
    """宽松转 int（空/NaN/非数字返回 None）。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        if isinstance(value, float) and value != value:   # NaN
            return None
    except (TypeError, ValueError):  # pragma: no cover - 防御性
        pass
    try:
        return int(value)
    except (TypeError, ValueError):
        try:
            return int(float(str(value).strip()))
        except (TypeError, ValueError):
            return None


class CellEditStore:
    """单元格覆盖层存储（按账套指纹隔离）。

    落盘结构::

        <root>/<fingerprint>/cells.json     # {"version","fingerprint","updated_at","cells":{...}}
        <root>/<fingerprint>/edit_log.jsonl # 每次 apply 每格追加一行（append-only）

    设计要点：

    - **只写独立目录**：绝不触碰账套文件；
    - **原子替换**：先写 ``.tmp`` 再 ``replace``，避免中断产生半截 JSON；
    - **损坏从空开始**：``cells.json`` 缺失/损坏时 ``load()`` 返回空（``revision=""``），
      与既有 :class:`WorkpaperEditStore` 一致，不阻断界面；
    - **revision**：``cells.json`` 字节的 sha256（缺失/损坏为 ``""``），用于乐观并发控制。
    """

    def __init__(self, root: str | Path, fingerprint: str) -> None:
        self.root = Path(root)
        self.fingerprint = str(fingerprint or "")
        self.dir = self.root / self.fingerprint
        self.path = self.dir / "cells.json"
        self.log_path = self.dir / "edit_log.jsonl"

    # -- 读取 --------------------------------------------------------------
    def _read_payload(self) -> Optional[dict[str, Any]]:
        """读取并校验 ``cells.json``；缺失/损坏/结构不符返回 ``None``。"""
        if not self.path.is_file():
            return None
        try:
            payload = json.loads(self.path.read_bytes().decode("utf-8"))
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            logger.warning("单元格覆盖层读取失败（将从空开始）：%s：%s", self.path, exc)
            return None
        if not isinstance(payload, dict) or not isinstance(payload.get("cells"), dict):
            logger.warning("单元格覆盖层结构非法（将从空开始）：%s", self.path)
            return None
        return payload

    @property
    def revision(self) -> str:
        """当前覆盖层 revision（``cells.json`` 内容 sha256；缺失/损坏为 ``""``）。"""
        if self._read_payload() is None:
            return ""
        try:
            return hashlib.sha256(self.path.read_bytes()).hexdigest()
        except OSError:  # pragma: no cover - 极端 IO
            return ""

    def load(self) -> dict[str, Any]:
        """返回 ``{"revision": str, "cells": {"wp:row:col": {...}}}``。

        文件缺失/损坏时返回空结构（``revision=""``、``cells={}``），**不抛异常**。
        """
        payload = self._read_payload()
        if payload is None:
            return {"revision": "", "cells": {}}

        cells: dict[str, dict[str, str]] = {}
        for key, raw in (payload.get("cells") or {}).items():
            if not isinstance(raw, dict):
                continue
            cells[str(key)] = {
                "value": str(raw.get("value") or ""),
                "user": str(raw.get("user") or ""),
                "updated_at": str(raw.get("updated_at") or ""),
            }
        return {"revision": self.revision, "cells": cells}

    # -- 写入 --------------------------------------------------------------
    def _save(self, cells: dict[str, dict[str, str]]) -> None:
        """原子写入 ``cells.json``（临时文件 → replace）。"""
        self.dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "fingerprint": self.fingerprint,
            "updated_at": _now(),
            "cells": cells,
        }
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    def _append_log(self, rows: list[dict[str, Any]]) -> None:
        """追加留痕（append-only，一行一格）。"""
        if not rows:
            return
        self.dir.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("a", encoding="utf-8") as handle:
            for row in rows:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")

    @staticmethod
    def _conflicts(
        edits: list[dict[str, Any]],
        cells: dict[str, dict[str, str]],
        wid: int,
    ) -> list[dict[str, Any]]:
        """逐格 diff：``当前覆盖值 vs 本次提交值``（仅列出有差异者）。"""
        out: list[dict[str, Any]] = []
        for edit in edits:
            row, col = _as_int(edit.get("row")), _as_int(edit.get("col"))
            if row is None or col is None:
                continue
            current = str(cells.get(f"{wid}:{row}:{col}", {}).get("value") or "")
            submitted = str(edit.get("value") or "")
            if current != submitted:
                out.append({"row": row, "col": col,
                            "current": current, "submitted": submitted})
        return out

    def apply(
        self,
        base_revision: str,
        edits: list[dict[str, Any]],
        user: str,
        *,
        workpaper_id: Optional[int] = None,
        ledger: Any = None,
    ) -> dict[str, Any]:
        """校验并落盘一批单元格编辑。

        - ``base_revision != 当前 revision`` → :class:`EditConflictError`；
        - 逐格走 :func:`workpaper_cells.check_editable`（**账套只读白名单**），
          不在白名单 → :class:`CellEditError("forbidden", 原因)`；
        - 数值列（:func:`workpaper_cells.numeric_columns`）非空值须可解析为
          :class:`decimal.Decimal`，否则 ``CellEditError("invalid", ...)``；
        - 值长度 ≤200 且不得含换行；
        - 原子写 ``cells.json``，并逐格追加 ``edit_log.jsonl``。

        ``ledger`` 为校验必需的账套对象（本模块不自行加载账套）；``workpaper_id``
        可由 ``edits[i]["workpaper_id"]/["id"]`` 兜底。
        """
        if not isinstance(edits, list) or not edits:
            raise CellEditError("invalid", "edits 必须是非空数组")
        if ledger is None:
            raise CellEditError("invalid", "缺少账套上下文，无法校验可编辑白名单")

        wid = _as_int(workpaper_id)
        if wid is None:
            for edit in edits:
                if not isinstance(edit, dict):
                    continue
                wid = _as_int(edit.get("workpaper_id")) or _as_int(edit.get("id"))
                if wid is not None:
                    break
        if wid is None:
            raise CellEditError("invalid", "缺少底稿 ID（id）")

        current_revision = self.revision
        submitted = str(base_revision or "")
        state = self.load()
        cells = dict(state["cells"])
        if submitted != current_revision:
            raise EditConflictError(
                current_revision, submitted, self._conflicts(edits, cells, wid)
            )

        numeric_cols = numeric_columns(ledger, wid)
        cleaned: list[dict[str, Any]] = []
        for edit in edits:
            if not isinstance(edit, dict):
                raise CellEditError("invalid", "edits 的每一项必须是对象")
            row, col = _as_int(edit.get("row")), _as_int(edit.get("col"))
            if row is None or col is None:
                raise CellEditError("invalid", "row/col 必须为整数")
            value = edit.get("value")
            if not isinstance(value, str):
                raise CellEditError("invalid", "value 必须是字符串")
            if len(value) > _CELL_VALUE_MAX:
                raise CellEditError(
                    "invalid", f"单元格内容过长（上限 {_CELL_VALUE_MAX} 字符）"
                )
            if "\n" in value or "\r" in value:
                raise CellEditError("invalid", "单元格内容不得包含换行")
            ok, reason, _code = check_editable(ledger, wid, row, col)
            if not ok:
                # 非白名单（已填/公式/表头）统一按 403 处理
                raise CellEditError("forbidden", reason)
            text = value.strip()
            if text and col in numeric_cols:
                try:
                    number = Decimal(text)
                except InvalidOperation:
                    raise CellEditError(
                        "invalid", "该列为数值列，请输入数字或留空"
                    ) from None
                if not number.is_finite():
                    raise CellEditError("invalid", "该列为数值列，请输入数字或留空")
            cleaned.append({
                "row": row,
                "col": col,
                "value": value,
                "reason": str(edit.get("reason") or ""),
            })

        ts = datetime.now().isoformat(timespec="seconds")
        now_text = _now()
        log_rows: list[dict[str, Any]] = []
        for edit in cleaned:
            key = f"{wid}:{edit['row']}:{edit['col']}"
            old = str(cells.get(key, {}).get("value") or "")
            cells[key] = {"value": edit["value"], "user": str(user or ""),
                          "updated_at": now_text}
            log_rows.append({
                "ts": ts,
                "user": str(user or ""),
                "workpaper_id": wid,
                "row": edit["row"],
                "col": edit["col"],
                "old": old,
                "new": edit["value"],
                "reason": edit["reason"],
            })
        self._save(cells)
        self._append_log(log_rows)
        return {"revision": self.revision, "applied": len(cleaned)}


# --------------------------------------------------------------------------- #
# 说明草稿与统计
# --------------------------------------------------------------------------- #
#: 按底稿类型的确定性说明模板（**不调 LLM**；第三段永不由模板给出）
_NARRATIVE_TEMPLATES: dict[str, tuple[str, str]] = {
    "audit": (
        "验证该科目期末余额的存在性、完整性与准确性，并核对审定数与报表列示一致。",
        "已取得总账、明细账与相关凭证；执行账账、账表核对与余额勾稽；差异见数据区「调整/重分类」列。",
    ),
    "detail": (
        "验证明细构成的准确性，并支持审定表结论。",
        "明细构成取自账套辅助核算余额表；未取得部分以空值列示，待补资料后登记资料缺口。",
    ),
    "program": (
        "按程序表逐项执行既定程序，确定拟信赖的控制并评估重大错报风险。",
        "程序表所列程序均已执行；发现与记录见各分项底稿；未发现导致程序无法执行的限制。",
    ),
    "data": (
        "按既定程序采集并复核数据。",
        "数据取自账套只读副本，未做人工改写。",
    ),
    "summary": (
        "汇总各分项结果并形成结论。",
        "逐项汇总分项底稿结论；不一致处已在数据区标注。",
    ),
    "memo": (
        "记录沟通 / 询问 / 纪要内容。",
        "内容由项目组记录，需双方签署确认。",
    ),
    "checklist": (
        "逐项核对是否满足要求。",
        "核对项均已逐条检查，缺项在表内标注。",
    ),
    "report": (
        "按审计准则形成审计报告。",
        "报告意见类型须在完成全部复核程序后确定。",
    ),
    "index": (
        "列示本项目底稿目录与存档要求。",
        "目录由系统按索引号自动编制。",
    ),
}


def suggest_narrative(kind: str) -> tuple[str, str]:
    """给定底稿类型，返回「审计目标与范围 / 程序执行与主要发现」的**确定性草稿**。

    这是模板文字（非 AI 生成），界面可标注为「系统草稿」供审计师修改；
    **第三段（结论）永不由此函数给出**。
    """
    return _NARRATIVE_TEMPLATES.get(str(kind or "").strip() or "audit", _NARRATIVE_TEMPLATES["audit"])


def coverage_by_folder(edits: Iterable[WorkpaperEdit]) -> dict[str, dict[str, int]]:
    """按文件夹（阶段）统计：总数 / 已复核 / 待复核 / 待办（含缺数据·不适用）。"""
    out: dict[str, dict[str, int]] = {}
    for edit in edits:
        folder = edit.folder or "未分类"
        stat = out.setdefault(
            folder, {"total": 0, "reviewed": 0, "drafted": 0, "pending": 0}
        )
        stat["total"] += 1
        if edit.status in SUCCESSFUL_STATUSES:
            stat["reviewed"] += 1
        elif edit.status == "待复核":
            stat["drafted"] += 1
        else:
            stat["pending"] += 1
    return out


def export_edit_markdown(edit: WorkpaperEdit, *, header: Optional[dict[str, Any]] = None) -> str:
    """把一张底稿导出为可读 Markdown（含表头要素、三段式、结论与签署）。

    ``header`` 可传表头五要素（被审计单位 / 项目名称 / 期间 / 索引号 / 编制与复核），
    缺省时只写索引号。
    """
    head = dict(header or {})
    lines: list[str] = []
    lines.append(f"# {edit.idx} {edit.name or '（未命名底稿）'}")
    lines.append("")
    lines.append("| 要素 | 值 |")
    lines.append("| --- | --- |")
    lines.append(f"| 被审计单位名称 | {head.get('entity', '')} |")
    lines.append(f"| 审计项目名称 | {head.get('project', '')} |")
    lines.append(f"| 审计项目时点或期间 | {head.get('period', '')} |")
    lines.append(f"| 索引号及编号 | {edit.idx} |")
    lines.append(f"| 编制者及日期 | {edit.preparer or '待编制'}　{edit.prepared_at or ''} |")
    lines.append(f"| 复核者及日期 | {edit.reviewer or '待复核'}　{edit.reviewed_at or ''} |")
    lines.append(f"| 状态 | {edit.status} |")
    if edit.folder:
        lines.append(f"| 所属阶段 | {edit.folder} |")
    lines.append("")
    lines.append("## 审计说明（三段式）")
    lines.append("")
    for index, name in enumerate(NARRATIVE_SECTIONS, start=1):
        if index == 1:
            body = edit.goal or "（待填写）"
        elif index == 2:
            body = edit.execution or "（待填写）"
        else:
            body = (
                f"【{edit.conclusion}】"
                if edit.conclusion
                else "【待审计师填写】结论须由审计师选择，系统不代下结论。"
            )
        lines.append(f"{index}）**{name}**：{body}")
        lines.append("")
    if edit.limitations:
        lines.append("## 数据限制")
        lines.append("")
        for note in edit.limitations:
            lines.append(f"- {note}")
        lines.append("")
    if edit.note:
        lines.append(f"> 备注：{edit.note}")
        lines.append("")
    lines.append("---")
    lines.append("")
    lines.append(
        "> 本底稿由「无锡青松审计 · 底稿编制与复核」导出；"
        "编辑状态存于独立目录，**未回写账套**。"
    )
    return "\n".join(lines)
