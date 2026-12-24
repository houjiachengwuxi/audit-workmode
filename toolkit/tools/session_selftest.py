#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""会话三件的端到端自检（不启动 MCP、不连引擎，只测本地能力）。

跑法::

    python session_selftest.py <MCP目录> <扫描目录> <要载入的xlsx>

会依次执行：建会话 → 文件分类 → 载入数据 → SQL 查询 → 查状态 → 负例（写语句/非法 id）。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def show(title: str, out: dict, keys: list[str]) -> None:
    meta, data = out.get("meta", {}), out.get("data", {})
    print(f"\n=== {title} ===")
    print(f"  tool={meta.get('tool')}  read_only={meta.get('read_only')}  "
          f"writes={len(meta.get('writes') or [])}  truncated={meta.get('truncated')}  "
          f"returned={meta.get('returned')} total={meta.get('total')}")
    for n in (meta.get("notes") or [])[:3]:
        print(f"  note: {n}")
    for k in keys:
        v = data.get(k)
        if isinstance(v, (list, dict)):
            v = json.dumps(v, ensure_ascii=False)[:220]
        print(f"  {k}: {v}")


def main() -> int:
    mcp_dir, scan_dir, xlsx = sys.argv[1], sys.argv[2], sys.argv[3]
    sys.path.insert(0, mcp_dir)
    from tools_session import SessionContext, SessionStore

    ctx = SessionContext(SessionStore())
    ok = 0

    created = ctx.audit_session_create({
        "name": "银行与往来资料核查（自检）",
        "description": "session 三件端到端自检",
        "project_root": scan_dir,
    })
    sid = created["data"]["session_id"]
    show("1. session_create", created, ["session_id", "session_dir"])
    ok += 1

    cls = ctx.audit_file_classify({"session_id": sid, "path": scan_dir, "recursive": True, "limit": 500})
    show("2. file_classify", cls, ["files", "bytes", "by_kind", "by_role", "csv"])
    ok += 1

    load = ctx.audit_data_load({"session_id": sid, "path": xlsx, "dataset_name": "tb"})
    show("3. data_load", load, ["dataset", "rows", "columns"])
    ok += 1

    q = ctx.audit_data_query({"session_id": sid, "sql": "SELECT * FROM tb LIMIT 3", "max_rows": 3})
    show("4. data_query", q, ["columns", "datasets"])
    print("  rows[0]:", json.dumps((q["data"]["rows"] or [{}])[0], ensure_ascii=False)[:240])
    ok += 1

    agg = ctx.audit_data_query({
        "session_id": sid,
        "sql": "SELECT COUNT(*) AS n FROM tb",
    })
    show("5. count(*)", agg, [])
    print("  n =", (agg["data"]["rows"] or [{}])[0].get("n"))
    ok += 1

    st = ctx.audit_session_state({"session_id": sid})
    show("6. session_state", st, ["session_id", "datasets", "files"])
    ok += 1

    # 负例：写语句必须被拒
    for bad, label in [
        ("DELETE FROM tb", "写语句"),
        ("SELECT 1; SELECT 2", "多语句"),
    ]:
        try:
            ctx.audit_data_query({"session_id": sid, "sql": bad})
            print(f"\n[NEG] {label}: 未拒绝  <-- 缺陷")
        except Exception as exc:
            print(f"\n[NEG] {label}: 已拒绝 -> {exc}")
            ok += 1

    try:
        ctx.audit_session_state({"session_id": "../../etc"})
        print("[NEG] 非法 id: 未拒绝  <-- 缺陷")
    except Exception as exc:
        print(f"[NEG] 非法 id: 已拒绝 -> {exc}")
        ok += 1

    print(f"\n==> {ok} 项通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
