"""把“模板生成”的 xlsx 接入工作底稿系统（按账套指纹隔离）。

背景：`.ecpa` 没有 Workpaper/WorkPaperData 表，`/api/workpaper/index` 为空，
但 `POST /api/workpaper/generate` 能按母版生成 xlsx 到 `输出/底稿生成/<指纹>/`。
本模块扫描该目录，建立 `index.json`，供 API 把生成底稿合并进底稿树，并
把 xlsx 内容转成界面可渲染的单元格矩阵。

约束：
- 账套只读；只读 `输出/底稿生成/<指纹>`，不写账套；
- 生成层按账套指纹隔离；
- 生成底稿只读展示，单元格编辑仍走“模板输入→重新生成”。
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import OrderedDict
from datetime import date, datetime
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from workbench.engine.workpaper_category import CATEGORY_LABELS, CATEGORY_ORDER
from workbench.engine.workpaper_editor import account_fingerprint
from workbench.paths import out_dir

GENERATED_ROOT = out_dir("底稿生成")
INDEX_NAME = "index.json"

#: 科目底稿文件名：可带 A1_ 之类前缀，后接 4 位科目编码 + 科目名
_ACCOUNT_RE = re.compile(r"^(?:[A-Z]{1,2}\d+[_-])?(\d{4})_(.+)$")
#: 4 位科目编码首位 → 审计分类
_ACCOUNT_CATEGORY = {"1": "A", "2": "B", "3": "A", "4": "C", "5": "D", "6": "D"}

# --------------------------------------------------------------------------- #
# REQ-WB-NAV-2026-12：科目级导航元数据（分组 / 科目 / 角色 / 新索引号）
# --------------------------------------------------------------------------- #
#: 组内角色序（FR-2.2，固定不随索引号）
ROLE_NAMES = {
    1: "审定表", 2: "明细表", 3: "凭证抽查", 4: "函证清单及结果汇总",
    5: "账龄分析", 6: "减值/坏账准备测算", 7: "分析程序", 8: "合同与资料检查", 9: "其他",
}
#: 往来类科目（应有账龄分析）
RECEIVABLE_ACCOUNTS = {"1122", "1123", "1221", "2202", "2203", "2241"}
#: 应有坏账测算的科目
IMPAIR_ACCOUNTS = {"1122"}

#: 科目底稿文件名后缀 → 角色
_ACCOUNT_ROLE_SUFFIX = (
    ("审定表", 1), ("明细表", 2), ("凭证抽查", 3), ("凭证检查", 3), ("函证", 4),
)

#: 00-xx / A1 前缀 → (分组, 科目编码, 角色, 非科目组内序号)；序号 0 表示科目类
_BASE_NAV: tuple[tuple[str, str, str, int, int], ...] = (
    ("00-01_", "F", "", 9, 1), ("00-03_", "F", "", 9, 2), ("00-04_", "F", "", 9, 3), ("00-05_", "F", "", 9, 4),
    ("00-02_", "Z", "", 9, 1), ("00-06_", "Z", "", 9, 2), ("00-07_", "Z", "", 9, 3),
    ("00-11_", "Z", "", 9, 4), ("00-10_", "Z", "", 9, 5), ("00-19_", "Z", "", 9, 6), ("00-20_期后", "Z", "", 9, 7),
    ("00-22_", "X", "", 9, 1), ("00-17_客户资料", "X", "", 9, 2),
    ("00-13_", "P", "", 9, 1), ("00-23_", "P", "", 9, 2),
    ("00-08_", "D", "6602", 7, 0), ("00-09_", "A", "1002", 7, 0), ("00-12_", "A", "1602", 7, 0),
    ("00-14_", "A", "1601", 7, 0), ("00-15_", "D", "6001", 7, 0), ("00-16_", "A", "1122", 5, 0),
    ("00-17_供应商合同", "B", "2202", 8, 0), ("00-18_", "A", "1122", 6, 0),
    ("00-20_银行流水", "A", "1002", 7, 0), ("00-21_", "D", "6001", 7, 0),
    ("00-24_", "B", "2241", 7, 0), ("00-25_", "B", "2211", 7, 0),
    ("A1_", "A", "1002", 1, 0),
)


def required_of(group: str, account: str, role: int) -> bool:
    """该 sheet 是否属「应有」（母版套件角色集合），用于覆盖度占位。"""
    if group in ("A", "B", "C", "D"):
        if role in (1, 2, 3, 4):
            return True
        if role == 5 and account in RECEIVABLE_ACCOUNTS:
            return True
        if role == 6 and account in IMPAIR_ACCOUNTS:
            return True
        return False
    return True


def _nav_of(stem: str) -> tuple[str, str, int, int]:
    """文件名 → (分组码, 科目编码, 角色, 非科目组内序号)。"""
    for prefix, group, account, role, seq in _BASE_NAV:
        if stem.startswith(prefix):
            return group, account, role, seq
    matched = _ACCOUNT_RE.match(stem)
    if matched:
        code = matched.group(1)
        group = _ACCOUNT_CATEGORY.get(code[0], "X")
        label = matched.group(2)
        role = 9
        for suffix, candidate in _ACCOUNT_ROLE_SUFFIX:
            if suffix in label:
                role = candidate
                break
        return group, code, role, 0
    if stem.startswith("00-"):
        return "F", "", 9, 9
    return "X", "", 9, 9


def index_code_of(group: str, account: str, role: int, seq: int, suffix: str = "") -> str:
    if account:
        return f"{group}-{account}.{role}{suffix}"
    if group == "P":
        return f"P-1000.{seq}"
    return f"{group}-0000.{seq}"


#: 程序性底稿（P 组）服务的相关科目：组内以「关联程序」链接呈现，不复制底稿（FR-4）
_P_RELATED: dict[str, tuple[str, ...]] = {
    "00-13_": ("1122", "2202"),
    "00-23_": ("1122", "2202"),
}


def related_accounts_of(stem: str) -> list[str]:
    for prefix, accounts in _P_RELATED.items():
        if stem.startswith(prefix):
            return list(accounts)
    return []

#: 非科目底稿（00-xx 基础/汇总/分析）按名称前缀归入阶段与二级分类。
#: 顺序敏感：先匹配更具体的前缀（如 00-20_期后 vs 00-20_银行流水）。
_BASE_MAP: tuple[tuple[str, str, str], ...] = (
    ("00-01_", "F", "未审科目余额表"),
    ("00-02_", "Z", "报表与试算平衡"),
    ("00-03_", "F", "未审财务报表"),
    ("00-04_", "F", "未审财务报表"),
    ("00-05_", "F", "未审财务报表"),
    ("00-06_", "Z", "审计差异与重分类"),
    ("00-07_", "Z", "错报累积与评价"),
    ("00-08_", "D", "6602 管理费用"),
    ("00-09_", "A", "1002 银行存款"),
    ("00-10_", "Z", "现金流量"),
    ("00-11_", "Z", "报表与试算平衡"),
    ("00-12_", "A", "1602 累计折旧"),
    ("00-13_", "A", "1000 跨科目凭证抽查"),
    ("00-14_", "A", "1601 固定资产"),
    ("00-15_", "D", "6001 主营业务收入"),
    ("00-16_", "A", "1122 应收账款"),
    ("00-17_供应商合同", "B", "2202 应付账款"),
    ("00-17_客户资料", "X", "初步业务活动工作底稿"),
    ("00-18_", "A", "1122 应收账款"),
    ("00-19_", "Z", "报表与试算平衡"),
    ("00-20_期后", "Z", "期后事项"),
    ("00-20_银行流水", "A", "1002 银行存款"),
    ("00-21_", "D", "6001 主营业务收入"),
    ("00-22_", "X", "初步业务活动工作底稿"),
    ("00-23_", "A", "1000 跨科目凭证抽查"),
    ("00-24_", "B", "2241 其他应付款"),
    ("00-25_", "B", "2211 应付职工薪酬"),
)


#: 一级分组固定顺序与标签（FR-1.4：X → F → A → B → C → D → Z → P）
GROUP_ORDER = {"X": 1, "F": 2, "A": 3, "B": 4, "C": 5, "D": 6, "Z": 7, "P": 8}
GROUP_LABELS = {
    "X": "X计划阶段工作底稿", "F": "F未审财务数据", "A": "A资产类", "B": "B负债类",
    "C": "C权益类", "D": "D损益类", "Z": "Z报告阶段工作底稿", "P": "P程序性底稿",
}


def _classify(name: str) -> tuple[str, int, str]:
    """文件名 → (一级分类标签, 类别序号, 二级分类)。

    与 `_nav_of` 同源：科目底稿二级分类为「4 位科目号 + 名称标签」（同一科目码的
    别名合并由界面按科目码完成）；非科目底稿保留语义分组名。
    """
    stem = Path(name).stem
    group, account, _role, _seq = _nav_of(stem)
    if account:
        matched = _ACCOUNT_RE.match(stem)
        label = matched.group(2).split("_")[0].strip("_- ") if matched else ""
        if stem.startswith("A1_"):
            label = "货币资金"
        return GROUP_LABELS[group], GROUP_ORDER[group], f"{account} {label}".strip()
    for prefix, _cat, sub in _BASE_MAP:
        if stem.startswith(prefix):
            return GROUP_LABELS[group], GROUP_ORDER[group], sub
    if group == "P":
        return GROUP_LABELS[group], GROUP_ORDER[group], "程序性底稿"
    return GROUP_LABELS[group], GROUP_ORDER[group], "其他"


def _dir(ledger: Any) -> Path:
    from workbench import project_overview as po

    src = str(getattr(ledger, "source", "") or "")
    rec = po.record_for(src)
    base = po.project_out_root(rec) / "底稿生成" if rec is not None else GENERATED_ROOT
    return base / account_fingerprint(src)


def _index_path(ledger: Any) -> Path:
    return _dir(ledger) / INDEX_NAME


def _header(path: Path) -> tuple[str, str, str]:
    """从生成的 xlsx 表头读 (索引号, 审计项目名称, 被审计单位名称)。"""
    index_no = ""
    account = ""
    entity = ""
    try:
        wb = load_workbook(str(path), read_only=True, data_only=True)
        ws = wb.active
        for row in ws.iter_rows(min_row=1, max_row=6, max_col=12):
            for cell in row:
                text = str(cell.value or "")
                if "索引号" in text and not index_no:
                    right = ws.cell(row=cell.row, column=cell.column + 1).value
                    index_no = str(right or "").strip()
                if "审计项目名称" in text and not account:
                    account = text.split(":", 1)[-1].strip()
                if "被审计单位名称" in text and not entity:
                    entity = text.split(":", 1)[-1].strip()
        wb.close()
    except Exception:
        pass
    return index_no, account, entity


def _stable_id(name: str) -> int:
    digest = hashlib.md5(name.encode("utf-8")).hexdigest()
    return 900000 + (int(digest[:8], 16) % 99999)


def build_index(ledger: Any, *, force: bool = False) -> list[dict[str, Any]]:
    """扫描生成目录，补全/更新 index.json，返回 papers。"""
    directory = _dir(ledger)
    if not directory.is_dir():
        return []
    path = _index_path(ledger)
    old: dict[str, dict[str, Any]] = {}
    if path.is_file() and not force:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            for item in payload.get("papers") or []:
                if isinstance(item, dict) and item.get("file"):
                    old[str(item["file"])] = item
        except (OSError, ValueError):
            old = {}

    files = sorted(p.name for p in directory.glob("*.xlsx") if p.is_file())
    papers: list[dict[str, Any]] = []
    changed = False
    for name in files:
        rec = old.get(name)
        if rec is None:
            rec = {"file": name, "id": _stable_id(name)}
            changed = True
        if force or "index_no" not in rec or "account" not in rec:
            index_no, account, entity = _header(directory / name)
            rec.update({"index_no": index_no, "account": account, "entity": entity})
            changed = True
        category, category_order, subcategory = _classify(name)
        stem = Path(name).stem
        group, account, role, seq = _nav_of(stem)
        nav = {
            "group_code": group,
            "account_code": account,
            "sheet_role": role,
            "nav_seq": seq,
            "required": required_of(group, account, role),
            "related_accounts": related_accounts_of(stem),
        }
        rec.update({
            "name": stem,
            "category": category,
            "category_order": category_order,
            "subcategory": subcategory,
            "preparer": rec.get("preparer") or "AI测试",
            "prepare_date": rec.get("prepare_date") or "2026-11-20",
        })
        for key, value in nav.items():
            if rec.get(key) != value:
                changed = True
            rec[key] = value
        papers.append(rec)

    # 新索引号（FR-3.1）：科目类 = 组-科目.角色[字母后缀]；同角色多张按旧索引号升序加 a/b/c
    buckets: dict[tuple, list[dict[str, Any]]] = {}
    for rec in papers:
        if rec["account_code"]:
            buckets.setdefault(
                (rec["group_code"], rec["account_code"], rec["sheet_role"]), []).append(rec)
    for (group, account, role), items in buckets.items():
        items.sort(key=lambda r: (r.get("index_no") or "\uffff", str(r["file"])))
        for position, rec in enumerate(items):
            suffix = "" if position == 0 else chr(ord("a") + position - 1)
            code = index_code_of(group, account, role, 0, suffix)
            alias = [rec["index_no"]] if rec.get("index_no") else []
            if rec.get("index_code") != code or rec.get("index_alias") != alias:
                changed = True
            rec["index_code"], rec["index_alias"] = code, alias
    for rec in papers:
        if not rec["account_code"]:
            code = index_code_of(rec["group_code"], "", rec["sheet_role"], rec["nav_seq"])
            alias = [rec["index_no"]] if rec.get("index_no") else []
            if rec.get("index_code") != code or rec.get("index_alias") != alias:
                changed = True
            rec["index_code"], rec["index_alias"] = code, alias

    # 科目节点显示名（FR-1.2）：取该科目角色=1（审定表）的名称标签（审计口径，如 1002→货币资金），
    # 无审定表时回退同科目第一张底稿的标签；界面仍可按账套科目表覆盖。
    labels: dict[tuple[str, str], str] = {}
    fallback: dict[tuple[str, str], str] = {}
    for rec in papers:
        if not rec["account_code"]:
            continue
        key = (rec["group_code"], rec["account_code"])
        matched = _ACCOUNT_RE.match(str(rec["file"]))
        label = ""
        if matched:
            label = matched.group(2).split("_")[0].strip("_- ")
        if str(rec["file"]).startswith("A1_"):
            label = "货币资金"
        if label:
            fallback.setdefault(key, label)
            if int(rec["sheet_role"]) == 1:
                labels[key] = label
    for rec in papers:
        key = (rec["group_code"], rec["account_code"])
        rec["account_name"] = labels.get(key) or fallback.get(key, "") if rec["account_code"] else ""

    if changed or len(old) != len(papers):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "schema": "generated-workpaper-index/2",
            "source": str(getattr(ledger, "source", "") or ""),
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "papers": papers,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
    return papers


def get_paper(ledger: Any, workpaper_id: int) -> dict[str, Any] | None:
    for item in build_index(ledger):
        try:
            if int(item.get("id")) == int(workpaper_id):
                return item
        except (TypeError, ValueError):
            continue
    return None


def index_rows(ledger: Any) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for rec in build_index(ledger):
        rows.append({
            "底稿ID": rec.get("id"),
            "底稿名称": rec.get("name"),
            "审计事项": rec.get("account") or "",
            "文件夹": "模板生成底稿",
            "索引号": rec.get("index_no") or "",
            "复核人": "待复核",
            "复核日期": "",
            "是否内置": False,
            "编制人": rec.get("preparer") or "AI测试",
            "编制日期": rec.get("prepare_date") or "2026-11-20",
            "工作底稿类别": rec.get("category") or "实质性程序",
            "工作底稿类别序号": rec.get("category_order") or 1,
            "二级分类": rec.get("subcategory") or "其他",
            "分类依据": "模板生成",
            "分组码": rec.get("group_code") or "X",
            "科目编码": rec.get("account_code") or "",
            "科目名称": rec.get("account_name") or "",
            "工作表角色": ROLE_NAMES.get(int(rec.get("sheet_role") or 9), "其他"),
            "角色序": int(rec.get("sheet_role") or 9),
            "新索引号": rec.get("index_code") or rec.get("index_no") or "",
            "索引号别名": ",".join(rec.get("index_alias") or []),
            "应有": bool(rec.get("required", True)),
            "关联科目": ",".join(rec.get("related_accounts") or []),
        })
    return rows


def _cell(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.strftime("%Y-%m-%d")
    if value is None:
        return ""
    return value


#: item payload 缓存：``{(路径, mtime_ns, 大小): payload}``。
#:
#: 为什么需要：底稿页每次切页/刷新都拉一次 item，而 xlsx 解析是纯 CPU 工作；
#: 同一文件不改就不应重算。按文件 mtime+size 失效（重新生成底稿 → mtime 变）。
_ITEM_CACHE: "OrderedDict[tuple, dict]" = OrderedDict()
_ITEM_CACHE_MAX = 48


def _read_grid(path: Path, *, max_rows: int = 300, max_cols: int = 40) -> tuple[list[dict], int]:
    """读取 xlsx 的单元格矩阵（**线性遍历**）。

    性能教训（2026-12-04）：旧实现在 ``read_only=True`` 的工作簿上用
    ``ws.cell(row=r, column=c)`` 逐格取——只读模式下每次随机访问都可能重扫行，
    300 行 × 40 列退化成平方级，实测单张底稿 47–68 秒。
    改用 ``iter_rows(values_only=True)`` 一次线性扫完，同文件降到百毫秒级。
    """
    rows: list[dict[str, Any]] = []
    wb = load_workbook(str(path), read_only=True, data_only=True)
    try:
        ws = wb.active
        total_rows = int(getattr(ws, "max_row", 0) or 0)
        total_cols = int(getattr(ws, "max_column", 0) or 0)
        limit_rows = min(total_rows, max_rows) if total_rows else max_rows
        limit_cols = min(total_cols, max_cols) if total_cols else max_cols
        for offset, values in enumerate(
                ws.iter_rows(min_row=1, max_row=limit_rows, max_col=limit_cols,
                             values_only=True)):
            cells: list[dict[str, Any]] = []
            for index, value in enumerate(values, start=1):
                cell_value = _cell(value)
                if cell_value == "":
                    continue
                cells.append({"col": index, "value": cell_value})
            if cells:
                rows.append({"row": offset + 1, "cells": cells})
        return rows, total_rows
    finally:
        wb.close()


def item_payload(ledger: Any, workpaper_id: int) -> dict[str, Any] | None:
    rec = get_paper(ledger, workpaper_id)
    if rec is None:
        return None
    path = _dir(ledger) / str(rec["file"])
    if not path.is_file():
        return None

    # 缓存键：文件 mtime + 大小（底稿重生成 → mtime 变 → 自然失效）
    try:
        stat = path.stat()
        cache_key = (str(path), stat.st_mtime_ns, stat.st_size)
    except OSError:
        cache_key = None
    if cache_key is not None:
        hit = _ITEM_CACHE.get(cache_key)
        if hit is not None:
            _ITEM_CACHE.move_to_end(cache_key)
            return hit

    try:
        rows, max_row = _read_grid(path)
    except Exception:
        return None
    payload = {
        "meta": {
            "底稿名称": rec.get("name"),
            "索引号": rec.get("index_no"),
            "审计项目名称": rec.get("account"),
            "被审计单位名称": rec.get("entity") or "",
        },
        "cells": {
            "rowCount": max_row,
            "source": "generated",
            "snapshot_time": "",
            "rows": rows,
        },
        "note": "工作台模板生成的底稿，只读展示；原始 xlsx 在 输出/底稿生成。",
        "empty_reason": "",
    }
    if cache_key is not None:
        _ITEM_CACHE[cache_key] = payload
        _ITEM_CACHE.move_to_end(cache_key)
        while len(_ITEM_CACHE) > _ITEM_CACHE_MAX:
            _ITEM_CACHE.popitem(last=False)
    return payload
