# -*- coding: utf-8 -*-
"""跨模块通用小工具。

目前只有文件名清洗：Windows 不允许的文件名字符（``\\ / : * ? " < > |``）以及
CR/LF/制表符只要进入 ``openpyxl.save()`` 的路径就会抛 ``PermissionError`` 或生成
找不到的文件，必须统一在**写入前**清洗，而不是各模块各写一套正则。
"""

from __future__ import annotations

import re

__all__ = ["ILLEGAL", "safe_filename"]

#: 文件名/工作表名非法字符（含控制用的 CR/LF/制表符）
ILLEGAL = re.compile(r'[\\/:*?"<>|\r\n\t]')


def safe_filename(name: str, *, limit: int = 80, fallback: str = "未命名") -> str:
    """把任意文本转成可用于文件名的安全串。

    规则：
    1. 非法字符替换为 ``_``；
    2. 去首尾空白与首尾 ``.``（Windows 不允许以点结尾）；
    3. 清洗后为空则返回 ``fallback``；
    4. 截断到 ``limit``，截断后再次去尾部 ``.``/空白（避免半截名字以点结尾）。
    """
    text = ILLEGAL.sub("_", str(name if name is not None else ""))
    text = text.strip().strip(".").strip()
    if not text:
        return fallback
    text = text[: max(1, int(limit))]
    text = text.rstrip(". \t\r\n")
    return text or fallback
