"""P-11 三级复核签署流转（工作流，不是只读分析）。

状态机（严格）
--------------
``未开始 → 编制中 → 待复核 → 已复核 → 质控通过``

- ``start``：未开始 → 编制中（编制人）
- ``submit``：编制中 → 待复核（编制人）
- ``review``：待复核 → 已复核（复核人）
- ``approve``：已复核 → 质控通过（质控）
- ``reject``：待复核（复核人）/ 已复核（质控）→ 编制中

越级或角色不符一律抛 :class:`ProgramInputError`，错误信息写明
「当前状态 X，动作 Y 不允许，需先 Z」。

持久化：``复核流转.json``（默认与底稿索引同目录），结构
``{"schema": "review-signoff/1", "records": {...}, "log": [...]}``；
每次动作追加日志，并回写 ``底稿索引.json`` 的「状态」列（保留其余字段）。
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd

from workbench.programs.common import (
    STATUS_COMPUTED,
    STATUS_NEEDS_INPUT,
    ProgramInputError,
    ProgramResult,
)

PROGRAM_ID = "P-11"
PROGRAM_NAME = "三级复核签署流转"
SCHEMA = "review-signoff/1"
FLOW_FILENAME = "复核流转.json"

STATE_NOT_STARTED = "未开始"
STATE_PREPARING = "编制中"
STATE_PENDING_REVIEW = "待复核"
STATE_REVIEWED = "已复核"
STATE_QC_PASSED = "质控通过"
STATES = (STATE_NOT_STARTED, STATE_PREPARING, STATE_PENDING_REVIEW,
          STATE_REVIEWED, STATE_QC_PASSED)

_ROLES = ("编制人", "复核人", "质控")

#: 动作 → (允许的前置状态, 允许的角色, 后置状态)
_ACTIONS: dict[str, tuple[tuple[str, ...], tuple[str, ...], str]] = {
    "start": ((STATE_NOT_STARTED,), ("编制人",), STATE_PREPARING),
    "submit": ((STATE_PREPARING,), ("编制人",), STATE_PENDING_REVIEW),
    "review": ((STATE_PENDING_REVIEW,), ("复核人",), STATE_REVIEWED),
    "approve": ((STATE_REVIEWED,), ("质控",), STATE_QC_PASSED),
}
#: reject：待复核由复核人退回，已复核由质控退回
_REJECT_ROLES: dict[str, tuple[str, ...]] = {
    STATE_PENDING_REVIEW: ("复核人",),
    STATE_REVIEWED: ("质控",),
}

#: 当前状态 → 需先执行的动作（错误提示 / 待办清单共用）
_NEXT_ACTION: dict[str, str] = {
    STATE_NOT_STARTED: "start",
    STATE_PREPARING: "submit",
    STATE_PENDING_REVIEW: "review",
    STATE_REVIEWED: "approve",
    STATE_QC_PASSED: "（已终结，无后续动作）",
}
#: 下一步动作的责任角色
_NEXT_ROLE: dict[str, str] = {
    STATE_NOT_STARTED: "编制人",
    STATE_PREPARING: "编制人",
    STATE_PENDING_REVIEW: "复核人",
    STATE_REVIEWED: "质控",
    STATE_QC_PASSED: "—",
}
#: 状态 → 底稿索引「状态」列取值
_INDEX_STATUS: dict[str, str] = {
    STATE_PREPARING: "编制中",
    STATE_PENDING_REVIEW: "待复核",
    STATE_REVIEWED: "已复核",
    STATE_QC_PASSED: "质控通过",
}


def _default_flow_path(index_path: str | Path) -> Path:
    return Path(index_path).parent / FLOW_FILENAME


def load_state(path: str | Path) -> dict:
    """读取流转状态；文件不存在时返回空状态（不建文件）。"""
    file = Path(path)
    if not file.exists():
        return {"schema": SCHEMA, "records": {}, "log": []}
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ProgramInputError(f"复核流转文件不是有效 JSON：{file}：{exc}") from exc
    if not isinstance(data, dict):
        raise ProgramInputError(f"复核流转文件格式错误（应为对象）：{file}")
    data.setdefault("schema", SCHEMA)
    data.setdefault("records", {})
    data.setdefault("log", [])
    return data


def save_state(path: str | Path, state: dict) -> Path:
    """写回流转状态（自动创建目录）。"""
    file = Path(path)
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    return file


def status_of(state: dict, workpaper_no: str) -> str:
    """取某张底稿的当前状态；未流转过视为「未开始」。"""
    record = (state.get("records") or {}).get(str(workpaper_no)) or {}
    return str(record.get("状态") or STATE_NOT_STARTED)


def _read_index(path: Path) -> tuple[list[dict], str | None]:
    """读取底稿索引 JSON（数组，或含 rows/记录 的对象），返回（行, 容器键）。"""
    if not path.exists():
        raise ProgramInputError(
            f"底稿索引不存在：{path}；请先用底稿生成功能产出「底稿索引.json」")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ProgramInputError(f"底稿索引不是有效 JSON：{path}：{exc}") from exc
    if isinstance(data, list):
        return data, None
    if isinstance(data, dict):
        for key in ("rows", "记录", "workpapers", "底稿"):
            if isinstance(data.get(key), list):
                return data[key], key
    raise ProgramInputError(
        f"底稿索引格式无法识别（需为 JSON 数组或含 rows 的对象）：{path}")


def _sync_index(path: Path, rows: list[dict], key: str | None,
                workpaper_no: str, status: str) -> None:
    """把状态写回底稿索引（保留原有其他字段）。"""
    target = _INDEX_STATUS.get(status)
    if not target:
        return
    changed = False
    for row in rows:
        if str(row.get("底稿编号", "")).strip() == str(workpaper_no):
            row["状态"] = target
            changed = True
    if not changed:
        return
    if key is None:
        payload: Any = rows
    else:
        payload = json.loads(path.read_text(encoding="utf-8"))
        payload[key] = rows
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def sign(index_path: str | Path, workpaper_no: str, role: str, name: str, *,
         action: str, opinion: str = "", at: str | None = None) -> dict:
    """对一张底稿执行一次流转动作，返回更新后的流转记录。"""
    index_file = Path(index_path)
    rows, key = _read_index(index_file)
    workpaper_no = str(workpaper_no).strip()
    index_row = next((row for row in rows
                      if str(row.get("底稿编号", "")).strip() == workpaper_no), None)
    if index_row is None:
        known = "、".join(str(r.get("底稿编号", "")) for r in rows[:20])
        raise ProgramInputError(
            f"底稿编号 {workpaper_no} 不在底稿索引中；可选：{known or '（索引为空）'}")

    role = str(role).strip()
    if role not in _ROLES:
        raise ProgramInputError(f"角色「{role}」无效；可选：{'、'.join(_ROLES)}")
    name = str(name).strip()
    if not name:
        raise ProgramInputError("签署人姓名不能为空")

    return _apply(index_file, _default_flow_path(index_file), rows, key,
                  index_row, workpaper_no, role, name,
                  action=str(action).strip(), opinion=str(opinion or "").strip(), at=at)


def _apply(index_file: Path, flow_path: Path, rows: list[dict], key: str | None,
           index_row: dict, workpaper_no: str, role: str, name: str, *,
           action: str, opinion: str, at: str | None) -> dict:
    state = load_state(flow_path)
    current = status_of(state, workpaper_no)

    if action == "reject":
        if current not in _REJECT_ROLES:
            raise ProgramInputError(
                f"底稿 {workpaper_no}：当前状态 {current}，动作 reject 不允许，"
                f"需先 {_NEXT_ACTION.get(current, '推进到待复核')}")
        allowed: tuple[str, ...] = _REJECT_ROLES[current]
        next_state = STATE_PREPARING
    elif action in _ACTIONS:
        from_states, allowed, next_state = _ACTIONS[action]
        if current not in from_states:
            raise ProgramInputError(
                f"底稿 {workpaper_no}：当前状态 {current}，动作 {action} 不允许，"
                f"需先 {_NEXT_ACTION.get(current, '（无）')}")
    else:
        raise ProgramInputError(
            f"动作「{action}」无效；可选：start/submit/review/approve/reject")

    if role not in allowed:
        raise ProgramInputError(
            f"底稿 {workpaper_no}：动作 {action} 需由「{'、'.join(allowed)}」执行，"
            f"实际角色「{role}」")
    if action in {"submit", "review", "approve"}:
        from workbench.assurance import ensure_human_evidence_cleared
        from workbench.assurance import same_signer
        try:
            ensure_human_evidence_cleared(
                idx=str(index_row.get("索引号") or workpaper_no),
                account_codes=[str(index_row.get("科目代码") or "")]
                if index_row.get("科目代码") else None,
                action={"submit": "提交待复核", "review": "复核通过",
                        "approve": "质控通过"}[action],
            )
        except ValueError as exc:
            raise ProgramInputError(str(exc)) from exc
    record_preparer = str(
        (state["records"].get(workpaper_no) or {}).get("编制人") or "").strip()
    if action in {"review", "approve"} and not record_preparer:
        raise ProgramInputError("原编制者缺失，不能继续复核签署；需人工核对迁移")
    if action == "review" and same_signer(record_preparer, name):
        raise ProgramInputError("编制者与复核者不得为同一人（职责分离）")
    if action == "approve":
        prior_reviewer = str((state["records"].get(workpaper_no) or {}).get("复核人") or "").strip()
        if not prior_reviewer:
            raise ProgramInputError("原复核者缺失，不能质控签署；需人工核对迁移")
        if same_signer(record_preparer, prior_reviewer):
            raise ProgramInputError("历史编制者与复核者为同一人，不能继续质控签署；需人工核对迁移")
        if same_signer(prior_reviewer, name):
            raise ProgramInputError("复核者与质控不得为同一人（职责分离）")

    stamp = at or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    record = dict(state["records"].get(workpaper_no) or {})
    record.update({
        "底稿编号": workpaper_no,
        "索引号": str(index_row.get("索引号") or ""),
        "科目": str(index_row.get("科目") or index_row.get("科目名称") or ""),
        "底稿类型": str(index_row.get("底稿类型") or ""),
    })
    for column in ("编制人", "编制时间", "复核人", "复核时间", "质控人", "质控时间", "意见"):
        record.setdefault(column, "")
    record["状态"] = next_state

    if action == "start":
        record["编制人"] = name
        record["编制时间"] = stamp
    elif action == "submit":
        record["编制人"] = record["编制人"] or name
        record["编制时间"] = record["编制时间"] or stamp
    elif action == "review":
        record["复核人"] = name
        record["复核时间"] = stamp
    elif action == "approve":
        record["质控人"] = name
        record["质控时间"] = stamp

    if action == "reject":
        text = "退回" + (f"：{opinion}" if opinion else "")
        record["意见"] = f"{record['意见']}；{text}" if record["意见"] else text
    elif opinion:
        record["意见"] = f"{record['意见']}；{opinion}" if record["意见"] else opinion

    entry = {"时间": stamp, "底稿编号": workpaper_no, "动作": action, "角色": role,
             "姓名": name, "意见": opinion, "前状态": current, "后状态": next_state}
    state["records"][workpaper_no] = record
    state["log"].append(entry)
    save_state(flow_path, state)
    _sync_index(index_file, rows, key, workpaper_no, next_state)
    return {**record, "前状态": current, "后状态": next_state,
            "日志": entry, "流转文件": str(flow_path)}


def _empty_tables() -> dict[str, pd.DataFrame]:
    return {
        "流转台账": pd.DataFrame(columns=[
            "底稿编号", "索引号", "科目", "底稿类型", "当前状态", "编制人", "编制时间",
            "复核人", "复核时间", "质控人", "质控时间", "意见"]),
        "状态汇总": pd.DataFrame(columns=["状态", "张数"]),
        "流转日志": pd.DataFrame(columns=[
            "时间", "底稿编号", "动作", "角色", "姓名", "前状态", "后状态", "意见"]),
        "待办清单": pd.DataFrame(columns=["底稿编号", "当前状态", "下一步动作", "责任角色"]),
    }


def run(ledger: Any, *, inputs: dict | None = None) -> ProgramResult:
    inputs = dict(inputs or {})
    source = inputs.get("底稿索引")
    if source is None or (isinstance(source, str) and not source.strip()):
        return ProgramResult(
            program_id=PROGRAM_ID, name=PROGRAM_NAME, status=STATUS_NEEDS_INPUT,
            tables=_empty_tables(),
            summary={"状态机": "未开始 → 编制中 → 待复核 → 已复核 → 质控通过"},
            missing_inputs=["底稿索引（底稿索引.json）"],
            notes=["未提供底稿索引：无法确定待流转的底稿清单，本程序未执行。",
                   "请先完成底稿生成（产出「索引/底稿索引.json」）后重跑。"],
        )
    if not isinstance(source, (str, Path)):
        raise ProgramInputError(
            f"底稿索引需为 json 文件路径，实际收到 {type(source).__name__}")

    index_file = Path(source)
    rows, key = _read_index(index_file)
    flow_path = (Path(inputs["流转文件"]) if inputs.get("流转文件")
                 else _default_flow_path(index_file))
    state = load_state(flow_path)

    ledger_rows: list[dict[str, Any]] = []
    todo_rows: list[dict[str, Any]] = []
    counts = {name: 0 for name in STATES}
    for index_row in rows:
        number = str(index_row.get("底稿编号") or "").strip()
        record = state["records"].get(number) or {}
        current = str(record.get("状态") or STATE_NOT_STARTED)
        if current not in counts:
            counts[current] = 0
        counts[current] += 1
        ledger_rows.append({
            "底稿编号": number,
            "索引号": str(index_row.get("索引号") or ""),
            "科目": str(index_row.get("科目") or index_row.get("科目名称") or ""),
            "底稿类型": str(index_row.get("底稿类型") or ""),
            "当前状态": current,
            "编制人": str(record.get("编制人") or ""),
            "编制时间": str(record.get("编制时间") or ""),
            "复核人": str(record.get("复核人") or ""),
            "复核时间": str(record.get("复核时间") or ""),
            "质控人": str(record.get("质控人") or ""),
            "质控时间": str(record.get("质控时间") or ""),
            "意见": str(record.get("意见") or ""),
        })
        todo_rows.append({
            "底稿编号": number,
            "当前状态": current,
            "下一步动作": _NEXT_ACTION.get(current, "—"),
            "责任角色": _NEXT_ROLE.get(current, "—"),
        })

    journal = pd.DataFrame(state.get("log") or [], columns=[
        "时间", "底稿编号", "动作", "角色", "姓名", "前状态", "后状态", "意见"])
    summary_rows = [{"状态": name, "张数": counts.get(name, 0)} for name in STATES]

    not_started = counts.get(STATE_NOT_STARTED, 0)
    notes = [
        "状态机：未开始 → 编制中 → 待复核 → 已复核 → 质控通过；"
        "start/submit 由编制人执行，review 由复核人执行，approve 由质控执行，"
        "reject 由复核人（待复核）或质控（已复核）退回编制中。",
        f"本次台账共 {len(rows)} 张底稿，其中未开始 {not_started} 张。",
        f"流转记录：{flow_path}",
    ]
    if not rows:
        notes.append("底稿索引为空：无底稿可流转。")

    return ProgramResult(
        program_id=PROGRAM_ID,
        name=PROGRAM_NAME,
        status=STATUS_COMPUTED,
        tables={
            "流转台账": pd.DataFrame(ledger_rows, columns=[
                "底稿编号", "索引号", "科目", "底稿类型", "当前状态", "编制人", "编制时间",
                "复核人", "复核时间", "质控人", "质控时间", "意见"]),
            "状态汇总": pd.DataFrame(summary_rows, columns=["状态", "张数"]),
            "流转日志": journal,
            "待办清单": pd.DataFrame(todo_rows, columns=[
                "底稿编号", "当前状态", "下一步动作", "责任角色"]),
        },
        summary={
            "底稿张数": len(rows),
            "状态分布": "；".join(f"{row['状态']} {row['张数']} 张" for row in summary_rows),
            "未开始张数": not_started,
            "流转文件": str(flow_path),
            "日志条数": int(len(journal)),
        },
        missing_inputs=[],
        notes=notes,
        evidence=[{"ref": "底稿索引", "desc": str(index_file)}],
    )
