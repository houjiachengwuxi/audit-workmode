# -*- coding: utf-8 -*-
"""套件科目母版目录（P1-3 阶段 1）：把 629 个套件母版索引成**可按科目查阅**的资产。

为什么需要这一层
----------------
套件母版（``★2017小企业(VIP)模板★\\企业准则2017底稿1.zip`` 等）是 eCPA 交付的
**科目级成品底稿**：应收账款的审定表、存货的凭证抽查表、商誉的附注表……
它们回答了"某个科目到底应该有哪些底稿"。

但 ``suite_registry.json`` 只按**包**统计数量，无法回答"存货有哪些底稿"。
本模块在注册表之上建一层**科目目录**：

1. :func:`load_catalog` —— 读全部 ``masters.json``，按母版名解析出
   ``(科目名, 底稿类型, 版式变体)``，产出可缓存的扁平目录；
2. :func:`find_masters` —— 按科目/类别/关键词/套件检索；
3. :func:`account_matrix` —— 给定科目清单，输出"科目 × 底稿类型"覆盖矩阵
   （缺哪一类、在哪些套件里有）；
4. :func:`coverage_summary` —— 统计缺口，供验收与交接文档引用。

诚实边界
--------
套件母版全部是 ``.exl`` 私有二进制，**没有 XML 结构、没有版式网格**（实测 629/629
``layout is None``）。本模块只做**目录与选型**，不声称能还原这些母版的版式；
实际生成仍由 ``wp_generate`` 用安装库基础母版（有 ``.xls`` 版式）完成。
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Optional

__all__ = [
    "CATALOG_SCHEMA",
    "SUITES_DIR",
    "KIND_LABELS",
    "ACCOUNT_KINDS",
    "load_catalog",
    "find_masters",
    "account_of",
    "normalize_account",
    "account_matrix",
    "coverage_summary",
]

CATALOG_SCHEMA = "wp-suite-catalog/1"
SUITES_DIR = Path(__file__).resolve().parent.parent / "rules" / "wp_library" / "suites"
ALIAS_PATH = Path(__file__).resolve().parent.parent / "rules" / "item_alias.json"

#: 套件里与**单个科目**直接对应的五类底稿（P1-3 阶段 2 的生成范围）
ACCOUNT_KINDS: tuple[str, ...] = ("audit", "detail", "voucher_test", "confirmation", "program")

KIND_LABELS: dict[str, str] = {
    "audit": "审定表",
    "detail": "明细表",
    "voucher_test": "凭证抽查表",
    "confirmation": "函证",
    "program": "程序表",
    "note_table": "附注表",
    "analysis_program": "分析程序表",
    "measurement": "测算表",
    "inspection": "检查表",
    "review": "复核表",
    "count": "监盘表",
    "classification_table": "分类表",
    "disclosure_table": "披露表",
    "misstatement_summary": "错报汇总表",
    "trial_balance": "试算平衡表",
    "report_template": "报表模板",
    "index_sheet": "底稿索引",
    "procedure": "审计程序",
    "related_party": "关联方",
}

#: 按类别解析科目名的正则（顺序即优先级；匹配不到则 ``account`` 为空串）
_ACCOUNT_PATTERNS: dict[str, re.Pattern[str]] = {
    "audit": re.compile(r"^(?P<account>.+?)审定表$"),
    "detail": re.compile(r"^(?P<account>.+?)明细(?:变动)?表(?:（[^）]*）)?$"),
    "voucher_test": re.compile(r"^(?P<account>.+?)凭证抽查表$"),
    "confirmation": re.compile(r"^(?P<account>.+?)(?:函证情况汇总表|函证结果汇总表|询证函)$"),
    "program": re.compile(r"^(?P<account>.+?)(?:实质性)?程序表(?:（\d+）|\d+)?$"),
    "note_table": re.compile(r"^(?P<account>.+?)附注表$"),
    "measurement": re.compile(r"^(?P<account>.+?)测算表$"),
}


def account_of(name: str, kind: str) -> str:
    """从母版名解析出所属科目；无法解析时返回空串（**不猜测**）。"""
    text = str(name or "").strip()
    pattern = _ACCOUNT_PATTERNS.get(kind)
    if not pattern:
        return ""
    match = pattern.match(text)
    return (match.group("account") or "").strip() if match else ""


@lru_cache(maxsize=1)
def _load_account_alias(path: str) -> dict[str, str]:
    """加载 ``item_alias.account_alias``（旧名 → 实际名），失败时返回空表。"""
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    alias = payload.get("account_alias") or {}
    return {
        str(key).strip(): str(value).strip()
        for key, value in alias.items()
        if str(key).strip() and str(value).strip()
    }


def normalize_account(name: str) -> str:
    """按已核实的别名包归一科目名（仅用于**匹配**，不改母版原名）。"""
    text = str(name or "").strip()
    return _load_account_alias(str(ALIAS_PATH)).get(text, text)


#: 兼容内部旧名（私有别名）
_normalize_account = normalize_account


def _iter_master_files(root: Path) -> Iterable[Path]:
    return sorted(root.glob("*/masters.json"))


def _build_catalog(root: Path) -> dict[str, Any]:
    masters: list[dict[str, Any]] = []
    by_account: dict[str, dict[str, list[str]]] = {}
    kind_total: dict[str, int] = {}
    suite_total: dict[str, int] = {}
    for path in _iter_master_files(root):
        payload = json.loads(path.read_text(encoding="utf-8"))
        suite = str(payload.get("suite") or path.parent.name)
        archive = str(payload.get("archive") or "")
        for master in payload.get("masters") or []:
            kind = str(master.get("kind") or "")
            account_raw = account_of(str(master.get("name") or ""), kind)
            account = _normalize_account(account_raw) if account_raw else ""
            entry = {
                "id": master.get("id"),
                "name": master.get("name"),
                "kind": kind,
                "kind_label": KIND_LABELS.get(kind, kind),
                "account": account,
                "account_raw": account_raw,
                "suite": suite,
                "archive": archive,
                "source": (master.get("source") or {}).get("exl"),
                "has_layout": bool(master.get("layout")),
                "columns": len(master.get("columns") or []),
                "regions": [r.get("name") for r in (master.get("regions") or [])],
            }
            masters.append(entry)
            kind_total[kind] = kind_total.get(kind, 0) + 1
            suite_total[suite] = suite_total.get(suite, 0) + 1
            if account:
                bucket = by_account.setdefault(account, {})
                bucket.setdefault(kind, []).append(str(master.get("id")))

    # 科目按拼音/笔画无关的稳定顺序输出，便于比对
    ordered_accounts = {
        account: {
            kind: sorted(set(ids))
            for kind, ids in sorted(kinds.items(), key=lambda kv: kv[0])
        }
        for account, kinds in sorted(by_account.items())
    }
    return {
        "schema": CATALOG_SCHEMA,
        "root": str(root),
        "suite_count": len({item["suite"] for item in masters}),
        "archive_count": len({(item["suite"], item["archive"]) for item in masters}),
        "master_count": len(masters),
        "kind_total": dict(sorted(kind_total.items(), key=lambda kv: -kv[1])),
        "suite_total": dict(sorted(suite_total.items())),
        "account_count": len(ordered_accounts),
        "masters": masters,
        "by_account": ordered_accounts,
        "limits": {
            "layout_available": 0,
            "note": (
                "629 个套件母版均为 .exl 私有二进制，无 XML 结构与版式网格；"
                "本目录只做选型，生成由安装库基础母版承担。"
            ),
        },
    }


def load_catalog(root: str | Path | None = None) -> dict[str, Any]:
    """加载套件科目目录（按目录 mtime 缓存；``root`` 缺省为内置资产目录）。"""
    directory = Path(root) if root else SUITES_DIR
    if not directory.is_dir():
        raise FileNotFoundError(
            f"套件母版目录不存在：{directory}（先运行 scripts/build_wp_suites.py）")
    stamp = max((p.stat().st_mtime for p in _iter_master_files(directory)), default=0.0)
    return _cached_catalog(str(directory), stamp)


@lru_cache(maxsize=4)
def _cached_catalog(directory: str, _stamp: float) -> dict[str, Any]:
    return _build_catalog(Path(directory))


def find_masters(account: Optional[str] = None, kind: Optional[str] = None,
                 keyword: Optional[str] = None, suite: Optional[str] = None,
                 archive: Optional[str] = None, limit: Optional[int] = None,
                 catalog: Optional[dict[str, Any]] = None) -> list[dict[str, Any]]:
    """按科目（精确）/类别/关键词/套件包/压缩包检索母版。"""
    data = catalog or load_catalog()
    items = list(data["masters"])
    if account:
        target = _normalize_account(account)
        items = [m for m in items if m["account"] == target]
    if kind:
        kinds = {k.strip() for k in kind.split(",") if k.strip()}
        items = [m for m in items if m["kind"] in kinds]
    if suite:
        items = [m for m in items if m["suite"] == suite]
    if archive:
        items = [m for m in items if m["archive"] == archive]
    if keyword:
        needle = keyword.lower()
        items = [m for m in items
                 if needle in str(m["name"]).lower() or needle in str(m["account"]).lower()]
    if limit:
        items = items[: int(limit)]
    return items


def account_matrix(accounts: Iterable[str], kinds: Iterable[str] = ACCOUNT_KINDS,
                   catalog: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """输出"科目 × 底稿类型"覆盖矩阵。

    返回 ``{"kinds": [...], "rows": [{account, coverage: {kind: [ids]}, missing: [...]}],
    "summary": {...}}``；``missing`` 只表示**套件库里没有**该科目该类母版，
    不代表不能生成（安装库基础母版仍可生成通用版式）。
    """
    data = catalog or load_catalog()
    wanted = [k for k in kinds if k]
    by_account = data["by_account"]
    rows: list[dict[str, Any]] = []
    missing_total: dict[str, int] = {kind: 0 for kind in wanted}
    for account in accounts:
        target = _normalize_account(str(account))
        bucket = by_account.get(target) or {}
        coverage = {kind: list(bucket.get(kind) or []) for kind in wanted}
        missing = [kind for kind in wanted if not coverage[kind]]
        for kind in missing:
            missing_total[kind] += 1
        rows.append({
            "account": str(account).strip(),
            "coverage": coverage,
            "missing": missing,
            "complete": not missing,
        })
    return {
        "kinds": wanted,
        "rows": rows,
        "summary": {
            "accounts": len(rows),
            "complete_accounts": sum(1 for row in rows if row["complete"]),
            "missing_total": missing_total,
        },
    }


def coverage_summary(catalog: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """按类别统计"有明确科目的母版"数量与覆盖率，供交接文档引用。"""
    data = catalog or load_catalog()
    total = data["master_count"]
    mapped = sum(1 for item in data["masters"] if item["account"])
    by_kind: dict[str, dict[str, int]] = {}
    for item in data["masters"]:
        bucket = by_kind.setdefault(item["kind"], {"total": 0, "with_account": 0})
        bucket["total"] += 1
        if item["account"]:
            bucket["with_account"] += 1
    return {
        "master_count": total,
        "with_account": mapped,
        "without_account": total - mapped,
        "account_count": data["account_count"],
        "by_kind": dict(sorted(by_kind.items(), key=lambda kv: -kv[1]["total"])),
    }
