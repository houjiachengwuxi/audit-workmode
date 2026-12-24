#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""只读导出一份财务报表 xlsx 的表体（openpyxl read_only，不写、不重算）。

用法::

    python dump_stmt.py "<簿.xlsx>" [--sheet 名称] [--max 60]
"""
from __future__ import annotations

import sys

from openpyxl import load_workbook


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print(__doc__)
        return 1
    path = args[0]
    only = None
    mx = 80
    for i, a in enumerate(sys.argv):
        if a == "--sheet" and i + 1 < len(sys.argv):
            only = sys.argv[i + 1]
        if a == "--max" and i + 1 < len(sys.argv):
            mx = int(sys.argv[i + 1])

    wb = load_workbook(path, read_only=True, data_only=True)
    print(f"sheets: {wb.sheetnames}\n")
    for ws in wb.worksheets:
        if only and ws.title != only:
            continue
        print(f"===== {ws.title}  ({ws.max_row} x {ws.max_column}) =====")
        n = 0
        for row in ws.iter_rows(values_only=True):
            cells = [c for c in row if c not in (None, "")]
            if not cells:
                continue
            n += 1
            if n > mx:
                print("  …(截断)")
                break
            line = " | ".join("" if c is None else (f"{c:,.2f}" if isinstance(c, (int, float)) else str(c).strip())
                              for c in row)
            print("  " + line[:200])
        print()
    wb.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
