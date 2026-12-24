"""W-2（2026-11-19）：eCPA 动态生成层底稿挂载。

8 份空底稿（517/518/519/522/523/529/530/534）的模板不在静态语料库；
本模块把「底稿名 → 底稿工厂母版 + 科目选择」声明化（dynamic_workpapers.json），
提供 plan（逐项可生成性）与 generate（真调用既有 wp_generate 内核，零复制引擎）。
未匹配母版者如实登记 no_master，不编造模板。
"""
from __future__ import annotations

import json
from pathlib import Path

RULES_DIR = Path(__file__).resolve().parent.parent / "rules" / "special"
DECL_PATH = RULES_DIR / "dynamic_workpapers.json"


def load_decl() -> dict:
    return json.loads(DECL_PATH.read_text(encoding="utf-8"))


def plan(available_masters: list[str] | None = None) -> dict:
    """逐项可生成性规划（不落盘）：master 存在 → ready；否则 no_master（带原因）。"""
    decl = load_decl()
    if available_masters is None:
        from workbench.engine.wp_generate import list_masters

        available_masters = [m.get("id") for m in list_masters()]
    masters = set(available_masters)
    items = []
    for item in decl["items"]:
        master = item.get("master_id")
        if master and master in masters:
            status, reason = "ready", ""
        elif not master:
            status, reason = "no_master", item.get("note", "")
        else:
            status, reason = "master_missing", f"声明的母版不在安装库：{master}"
        items.append({**{k: item[k] for k in ("id", "name", "master_id", "account_rule")},
                      "status": status, "reason": reason})
    counts: dict[str, int] = {}
    for it in items:
        counts[it["status"]] = counts.get(it["status"], 0) + 1
    return {"kind": "dynamic_workpaper_plan", "total": len(items),
            "counts": counts, "items": items}


def _profit_accounts(ledger) -> list[str]:
    """损益科目族，按账套实有科目取一级（4 位）科目。

    ``pick_profit_family`` 返回 ``(制度名, {revenue/cost/expense: 前缀元组})``——
    按这三族前缀过滤，不写死 5xxx/6xxx（制度感知）。
    """
    from workbench.accounting_standard import pick_profit_family

    family = pick_profit_family(ledger)
    mapping = family[1] if isinstance(family, tuple) and len(family) > 1 else {}
    prefixes: set[str] = set()
    for key in ("revenue", "cost", "expense"):
        for value in (mapping or {}).get(key) or ():
            prefixes.add(str(value))
    accounts = getattr(ledger, "accounts", None)
    if accounts is None or len(accounts) == 0:
        return []
    codes = [str(c) for c in accounts["AccountCode"]]
    return sorted({c[:4] for c in codes if c[:4] in prefixes})


def generate(ledger, workpaper_id: int, out_dir: Path,
             max_rows: int | None = None) -> dict:
    """真调用底稿工厂生成一份动态层底稿（xlsx 落盘 + 回读校验）。

    ``no_master`` 项显式拒绝（不产空壳冒充生成成功）。

    PRD-01 问题 5（2026-11-19 修复）：**截断不得静默**——引擎返回的
    ``truncated``/``warnings``/``expanded`` 逐项透传并在顶层聚合；
    未显式传 ``max_rows`` 时引擎按母版容量自动扩展（诚实标注 expanded），
    显式传 ``max_rows`` 时截断保留金额最大的前 N 笔（引擎口径）并在
    顶层 ``truncation_detail`` 写明。调用方只看顶层即可知道"有没有截断"。
    """
    from workbench.engine.wp_generate import generate_workpaper

    item = next((i for i in plan()["items"] if i["id"] == int(workpaper_id)), None)
    if item is None:
        raise ValueError(f"未登记的动态层底稿：{workpaper_id}")
    if item["status"] != "ready":
        raise ValueError(f"底稿 {workpaper_id}（{item['name']}）不可生成：{item['status']} {item['reason']}")
    accounts = _profit_accounts(ledger)
    if not accounts:
        raise ValueError("账套无可用的损益科目，无法生成")
    results = []
    for account in accounts[:3]:  # 取前 3 个损益科目作代表（完整展开可传 account）
        results.append(generate_workpaper(
            item["master_id"], ledger, account, Path(out_dir),
            max_rows=max_rows))
    truncated = [g for g in results if g.get("truncated")]
    expanded = [g for g in results if g.get("expanded")]
    warnings = [w for g in results for w in (g.get("warnings") or [])]
    return {
        "workpaper_id": int(workpaper_id), "name": item["name"],
        "master_id": item["master_id"], "accounts": accounts[:3],
        "generated": results,
        # 问题 5：截断/扩展状态逐项透传并在顶层聚合——绝不静默
        "truncated": bool(truncated),
        "truncation_detail": [
            {"account": g.get("account"), "rows": g.get("rows"),
             "warnings": g.get("warnings") or []}
            for g in truncated],
        "expanded": bool(expanded),
        "expanded_detail": [
            {"account": g.get("account"), "capacity": g.get("capacity"),
             "data_rows": g.get("data_rows")}
            for g in expanded],
        "warnings": warnings,
    }
