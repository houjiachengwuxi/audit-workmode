#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""xlsx 结构指纹（只读，不打开工作簿、不经过 openpyxl）。

统计四项：zip 部件数 / 公式格数 / 合并区数 / 图片数，外加 definedNames 数。
用途：写前取基线，写后再取一次，四项全等才算没写坏（见 skill: audit-xlsx）。

用法::

    python xlsx_fp.py <簿.xlsx> [--json]

退出码：0 成功；2 文件不存在或不是 zip。
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import zipfile
from pathlib import Path

FORMULA = re.compile(rb"<f[ >]")
MERGED = re.compile(rb"<mergeCell[ >]")
DEFINED = re.compile(rb"<definedName[ >]")


def fingerprint(path: Path) -> dict:
    if not path.exists():
        print(f"文件不存在: {path}", file=sys.stderr)
        sys.exit(2)
    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        print(f"不是 zip/xlsx: {path}", file=sys.stderr)
        sys.exit(2)

    names = sorted(zf.namelist())
    digest = hashlib.sha256("\n".join(names).encode("utf-8")).hexdigest()

    formulas = merged = 0
    for n in names:
        if not (n.startswith("xl/worksheets/") and n.endswith(".xml")):
            continue
        blob = zf.read(n)
        formulas += len(FORMULA.findall(blob))
        merged += len(MERGED.findall(blob))

    images = sum(1 for n in names if n.startswith("xl/media/"))

    defined = 0
    if "xl/workbook.xml" in names:
        defined = len(DEFINED.findall(zf.read("xl/workbook.xml")))

    return {
        "file": str(path),
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "parts": len(names),
        "parts_digest": digest,
        "formulas": formulas,
        "merged": merged,
        "images": images,
        "defined_names": defined,
    }


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print(__doc__)
        return 1
    fp = fingerprint(Path(args[0]))
    if "--json" in sys.argv:
        print(json.dumps(fp, ensure_ascii=False, indent=2))
    else:
        print(f"文件      : {fp['file']}")
        print(f"sha256    : {fp['sha256'][:16]}…")
        print(f"部件      : {fp['parts']}   (清单 sha256 {fp['parts_digest'][:16]}…)")
        print(f"公式格    : {fp['formulas']}")
        print(f"合并区    : {fp['merged']}")
        print(f"图片      : {fp['images']}")
        print(f"定义名称  : {fp['defined_names']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
