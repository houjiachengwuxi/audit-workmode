# -*- coding: utf-8 -*-
"""账套查询工具（Task 8.2 / spec R5）：科目余额、单月发生额、前缀汇总、科目检索与列示。

工具实现全部经 :class:`~workbench.tools._base.ToolContext` 闭包取数（调用时无需传账套路径），
语义严格对齐 Task 4 的 ``LedgerView``（``GetZZData`` 母本）：

- 科目号须为**完整编码**；未命中按科目名称兜底（Name2Code），仍不命中不报错、返回 ``found=false``。
- ``period=k`` 为**"截至第 k 期累计"**口径（0=期初，12=年末）。
- 前缀汇总**只汇总叶子科目**：父级行金额 = 子级之和，朴素前缀求和会双计。
"""

from __future__ import annotations

from typing import Any, Optional

from workbench.tools._base import ToolContext, make_tool

__all__ = ["build_ledger_tools"]

# 允许的取数字段（对应 LedgerView.get_field 支持的字段族）
_FIELDS = ("JF", "DF", "JFYE", "DFYE", "QMYE", "QCYE")
_SIDES = ("JF", "DF")


def _account_tables(view: Any) -> list[Any]:
    """返回可用于科目检索的表（科目表优先，余额表兜底/补充）。"""
    tables = []
    for name in ("accounts", "balances"):
        table = getattr(view, name, None)
        if table is not None and len(table) > 0 and "AccountCode" in getattr(table, "columns", []):
            tables.append(table)
    return tables


def _account_catalog(view: Any) -> list[dict]:
    """科目目录：[{"account", "name", "direction"}]（科目表 + 余额表合并去重，按科目号排序）。"""
    catalog: dict[str, dict] = {}
    for table in _account_tables(view):
        columns = set(table.columns)
        for _, row in table.iterrows():
            code = str(row.get("AccountCode") or "").strip()
            if not code:
                continue
            record = catalog.setdefault(code, {"account": code, "name": "", "direction": ""})
            if not record["name"] and "AccountName" in columns:
                record["name"] = str(row.get("AccountName") or "").strip()
            if not record["direction"] and "Direction" in columns:
                record["direction"] = str(row.get("Direction") or "").strip()
    return [catalog[code] for code in sorted(catalog)]


def _clamp(value: Any, low: int, high: int) -> int:
    """把 limit 类参数夹到 [low, high] 区间。"""
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = low
    return max(low, min(high, number))


def build_ledger_tools(ctx: ToolContext) -> list:
    """构建绑定到 ``ctx`` 的账套查询工具闭包。"""

    def query_account_balance(account: str, period: int = 12) -> dict[str, Any]:
        """查询单个会计科目的**余额**（自然方向净额）。

        语义要点：
        - ``account`` 必须为**完整科目编码**（如 "1122"、"6401"、"640101"），不支持层级简写；
          未命中时按科目名称兜底匹配一次（Name2Code），仍不命中返回 found=false 而**不报错**。
        - ``period`` 采用**"截至第 period 期累计"**口径：period=0 为期初、period=12（默认）为年末。
        - 返回该科目**自身**余额，不汇总子科目（一级科目/前缀合计请改用 sum_by_prefix）。
        - 余额为科目自然方向净额：借方科目为正、贷方科目为负；单位为元。

        Args:
            account: 完整会计科目编码（或科目名称，按 Name2Code 兜底匹配）。
            period: 期间 0..12（0=期初，12=年末；默认 12），语义为"截至第 period 期累计"。

        Returns:
            dict：account / period / balance / direction / found / note。
        """
        view = ctx.ledger_view
        # 参数类型由工具的 JSON Schema 把关；这里只校验业务取值范围，
        # 避免 period=13 这类越界值被静默当成“无数据”返回 0 余额。
        period_number = int(period)
        if not 0 <= period_number <= 12:
            return {
                "ok": False,
                "account": str(account),
                "error": f"period 越界：{period_number}，应为 0..12（0=期初，12=年末）",
            }
        record = view.seek(period_number, account)
        if record is None:
            return {
                "ok": True,
                "account": str(account),
                "period": period_number,
                "balance": 0.0,
                "direction": "",
                "found": False,
                "note": "科目号未命中：account 须为完整科目编码（如 '1122'），可先用 search_account 检索",
            }
        direction = next(
            (c["direction"] for c in _account_catalog(view) if c["account"] == record["KMID"]), ""
        )
        return {
            "ok": True,
            "account": record["KMID"],
            "period": record["KJQ"],
            "balance": round(float(record["QMYE"]), 2),
            "direction": direction,
            "found": True,
            "note": "自然方向净余额（借方科目为正、贷方科目为负），截至第 period 期累计口径",
        }

    def query_account_amount(account: str, month: int, side: str = "JF") -> dict[str, Any]:
        """查询某科目**单月**借贷发生额（不做累计），用于分月分析。

        语义要点：
        - ``account`` 须为完整科目编码；按该科目**单行**直读，不汇总子科目
          （父级科目的分月合计请用 sum_by_prefix，其口径是"截至第 period 期累计"）。
        - ``month`` 是**会计月份** 1..12（12 月为年末月份），不是"截至第 k 期"的累计口径。
        - ``side`` 取 "JF"（借方，默认）或 "DF"（贷方）；非法取值返回结构化错误而不抛异常。
        - 科目或月份不存在时 amount=0.0 且 found=false，不报错。

        Args:
            account: 完整会计科目编码。
            month: 会计月份 1..12（单月口径，不做累计）。
            side: 借贷方向，"JF"=借方发生额（默认），"DF"=贷方发生额。

        Returns:
            dict：ok / account / month / side / amount / found / note。
        """
        view = ctx.ledger_view
        side_text = str(side).strip().upper()
        try:
            month_number = int(month)
        except (TypeError, ValueError):
            return {"ok": False, "error": f"month 非法：{month!r}，应为 1..12 的整数"}
        if side_text not in _SIDES:
            return {"ok": False, "error": f"side 非法：{side!r}，应为 'JF'（借方）或 'DF'（贷方）"}
        if not 1 <= month_number <= 12:
            return {"ok": False, "error": f"month 越界：{month_number}，应为 1..12（会计月份）"}
        found = view.seek(month_number, account) is not None
        amount = view.monthly_amount(account, month_number, side_text)
        return {
            "ok": True,
            "account": str(account),
            "month": month_number,
            "side": side_text,
            "amount": round(float(amount), 2),
            "found": found,
            "note": "单月发生额（不做累计）；按单科目行直读，不含子科目",
        }

    def sum_by_prefix(prefix: str, period: int = 12, field: str = "JF") -> dict[str, Any]:
        """按科目编码**前缀**汇总发生额或余额。

        语义要点：
        - **只汇总叶子科目**：账套中父级行金额等于其子级之和，朴素前缀求全会**双计**；
          本工具先取叶子科目再求和，故 "6401" 系合计不会重复计入父级 "6401" 行。
        - ``period`` 为"截至第 period 期累计"口径：0=期初、12（默认）=年末。
        - ``field`` 取 "JF"/"DF"（借贷累计发生额）、"JFYE"/"DFYE"（借贷余额做差）、
          "QMYE"/"QCYE"（期末/期初净余额，借正贷负）；非法字段返回结构化错误。

        Args:
            prefix: 科目编码前缀（如 "6401"、"1122"，也接受完整科目编码）。
            period: 期间 0..12（0=期初，12=年末；默认 12），"截至第 period 期累计"。
            field: 取数字段，"JF"/"DF"（发生额）、"JFYE"/"DFYE"/"QMYE"/"QCYE"（余额），默认 "JF"。

        Returns:
            dict：ok / prefix / period / field / total / leaf_count / leaf_accounts / note。
        """
        view = ctx.ledger_view
        prefix_text = str(prefix).strip()
        if not prefix_text:
            return {
                "ok": False,
                "error": "prefix 不能为空：否则会对全部科目求和，请给具体科目编码前缀（如 '1122'）",
            }
        field_text = str(field).strip().upper()
        if field_text not in _FIELDS:
            return {
                "ok": False,
                "error": f"field 非法：{field!r}，应为 {'/'.join(_FIELDS)} 之一",
            }
        # 参数类型由工具的 JSON Schema 把关；这里只校验业务取值范围与空前缀。
        period_number = int(period)
        if not 0 <= period_number <= 12:
            return {
                "ok": False,
                "error": f"period 越界：{period_number}，应为 0..12（0=期初，12=年末）",
            }
        leaves = view.leaf_accounts(prefix_text)
        total = view.sum_by_prefix(prefix_text, period_number, field_text)
        note = (
            "仅汇总叶子科目（父级行=子级之和，朴素前缀会双计）"
            if leaves
            else "前缀未匹配到任何科目（请确认编码前缀，可先用 search_account 检索）"
        )
        return {
            "ok": True,
            "prefix": prefix_text,
            "period": period_number,
            "field": field_text,
            "total": round(float(total), 2),
            "leaf_count": len(leaves),
            "leaf_accounts": leaves[:20],
            "note": note,
        }

    def search_account(keyword: str, limit: int = 20) -> dict[str, Any]:
        """按关键字检索会计科目（科目编码前缀或科目名称包含）。

        语义要点：
        - ``keyword`` 同时按**科目编码前缀**（如 "1122" 命中 1122/1122xx）与
          **科目名称包含**（如 "应收" 命中 应收账款/其他应收款）匹配。
        - 命中数受 ``limit`` 限制，超出时 truncated=true（不静默丢弃）。

        Args:
            keyword: 查询关键字：科目编码前缀或科目名称片段（中文/数字均可）。
            limit: 最多返回的科目数（默认 20，夹在 1..100 之间）。

        Returns:
            dict：keyword / count / matches（account/name/direction）/ truncated。
        """
        view = ctx.ledger_view
        text = str(keyword).strip()
        if not text:
            return {
                "ok": False,
                "keyword": "",
                "error": "keyword 不能为空：请给科目编码前缀（如 '1122'）或名称片段（如 '应收'）",
            }
        capped = _clamp(limit, 1, 100)
        lowered = text.lower()
        matches = [
            item
            for item in _account_catalog(view)
            if item["account"].startswith(text) or lowered in item["name"].lower()
        ]
        return {
            "ok": True,
            "keyword": text,
            "count": len(matches),
            "matches": matches[:capped],
            "truncated": len(matches) > capped,
        }

    def list_accounts(level: Optional[int] = None, limit: int = 300) -> dict[str, Any]:
        """列出账套科目及其方向，可按科目级次过滤（总览科目表结构）。

        语义要点：
        - ``level`` 按科目编码位数判定级次：1=4 位一级科目（如 "1122"）、2=6 位二级
          （如 "640101"）、3=8 位三级；不传（None）返回全部科目（含明细）。
        - 结果受 ``limit`` 限制，超出时 truncated=true。

        Args:
            level: 科目级次 1/2/3；缺省 None 表示不限级次（返回全部科目）。
            limit: 最多返回的科目数（默认 300，夹在 1..2000 之间）。

        Returns:
            dict：ok / level / count / total / accounts（account/name/direction）/ truncated。
        """
        view = ctx.ledger_view
        catalog = _account_catalog(view)
        total = len(catalog)
        if level is not None:
            level_number = int(level)
            if level_number not in (1, 2, 3):
                return {"ok": False, "error": f"level 越界：{level_number}，应为 1/2/3 或 None"}
            width = 4 + 2 * (level_number - 1)
            catalog = [item for item in catalog if len(item["account"]) == width]
        capped = _clamp(limit, 1, 2000)
        return {
            "ok": True,
            "level": level,
            "count": len(catalog),
            "total": total,
            "accounts": catalog[:capped],
            "truncated": len(catalog) > capped,
        }

    return [
        make_tool(query_account_balance),
        make_tool(query_account_amount),
        make_tool(sum_by_prefix),
        make_tool(search_account),
        make_tool(list_accounts),
    ]
