# -*- coding: utf-8 -*-
"""通用分页计算（GUI 与质量门禁共用，避免界面与测试各写一套）。"""

from __future__ import annotations


def page_count(total: int, page_size: int = 500) -> int:
    """返回总页数；空表也返回 1 页。"""
    if page_size <= 0:
        raise ValueError("page_size 必须为正整数")
    total = max(0, int(total))
    return max(1, (total + page_size - 1) // page_size)


def page_bounds(total: int, page: int, page_size: int = 500) -> tuple[int, int, int]:
    """返回 ``(start, end, pages)``，并将 page 夹紧到合法范围。"""
    pages = page_count(total, page_size)
    page = max(0, min(int(page), pages - 1))
    start = page * page_size
    end = min(start + page_size, max(0, int(total)))
    return start, end, pages
