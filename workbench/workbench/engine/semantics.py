# -*- coding: utf-8 -*-
"""跨模块共享的基础语义：叶子科目与凭证唯一标识（Plan Task 3 / P0-05）。

账套原始数据有两个反复踩坑的口径问题，集中在这里，避免各模块各写一套：

1. **叶子科目**：``AccountBalance`` 同时包含父级与子级行，父级值 = 子级之和，
   朴素前缀求和会双计。叶子判定统一走 :class:`LeafResolver`；注意科目级次
   不固定（可能只有两位末级），不能用「六位即末级」之类的长度假设。
2. **凭证唯一标识**：部分账套的 ``VoucherID`` 是行级 ID，同一凭证的多条分录
   各不相同；真正的凭证主键是「主体 + 年月 + 凭证字 + 凭证号」，见
   :func:`voucher_uid`。带上期间可避免 12 月与次年各月凭证号重号时被合并。
"""

from __future__ import annotations

from typing import Iterable


class EntryClassifier:
    """凭证语义分类：把「期间结转」与「成本结转」分开（Plan Task 4 / P0-11）。

    旧逻辑把所有含 ``3103/3104/4103/4104`` 的凭证整张剔除，这对年结是对的；
    但「结转12月销售成本」（6401 / 1405）同样是"结转"摘要，若按摘要一刀切会误删
    真实成本，因此必须**先看对方科目**，摘要只作辅助。
    """

    #: 期间结转（本年利润 / 利润分配）科目前缀
    CLOSING_ACCOUNTS = ("3103", "3104", "4103", "4104")
    #: 成本结转的存货对方科目前缀（1403 原材料 / 1405 库存商品）
    INVENTORY_ACCOUNTS = ("1403", "1405")

    @classmethod
    def classify(cls, summary: str, counterpart_accounts: list[str],
                 closing_accounts: Iterable[str] | None = None) -> str:
        """返回 ``period_closing`` / ``cost_carryforward`` / ``business``。

        ``closing_accounts`` 允许模板补充制度特有的结转科目（如民非 3101/3102），
        未传时使用 :attr:`CLOSING_ACCOUNTS`。
        """
        closing = tuple(
            str(code).strip()
            for code in (cls.CLOSING_ACCOUNTS if closing_accounts is None else closing_accounts)
            if str(code).strip()
        )
        codes = [str(code).strip() for code in counterpart_accounts if str(code).strip()]
        if closing and any(code.startswith(closing) for code in codes):
            return "period_closing"
        if "结转" in str(summary) and any(
            code.startswith(cls.INVENTORY_ACCOUNTS) for code in codes
        ):
            return "cost_carryforward"
        return "business"


class LeafResolver:
    """叶子科目解析器（无层级编码规则的通用前缀判定）。"""

    @staticmethod
    def leaf_codes(codes: Iterable[object]) -> set[str]:
        """返回叶子科目编码集合：不存在以它为前缀的更长科目编码。

        入参先去空白、去空串，避免脏数据把父级误判成叶子。
        """
        normalized = {str(code).strip() for code in codes if str(code).strip()}
        return {
            code for code in normalized
            if not any(other != code and other.startswith(code) for other in normalized)
        }


def voucher_uid(entity_id: str, year: int, period: int,
                voucher_type: str, number: str | int) -> str:
    """凭证唯一标识：``主体|年|期间|凭证字|凭证号``。

    纯数字凭证号补足三位，保证「5」与「005」视为同一张凭证。
    """
    number_text = str(number).strip()
    if number_text.isdigit():
        number_text = number_text.zfill(3)
    return f"{entity_id}|{year}|{period}|{voucher_type}|{number_text}"
