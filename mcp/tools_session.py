# -*- coding: utf-8 -*-
"""会话 / 文件分类 / 数据查询三件能力（本地实现，不经引擎 HTTP）。

为什么另起一个模块
------------------
`tools_read.py` 的每个工具都是"业务动作 → 引擎 HTTP 端点"的聚合，本模块相反：
它只碰**本机会话目录**（`<out_dir>/sessions/<S-id>/`），不读账套、不写客户原件。

| 工具 | 干什么 | 写盘 |
|---|---|---|
| audit_session_create | 建会话：分配 S-id，落 session.json | 仅会话目录 |
| audit_session_state  | 看会话：数据集/文件/发现/步骤 | 否 |
| audit_file_classify  | 扫目录或单文件，按扩展名+文件名定性，出 files.csv | 仅会话目录 |
| audit_data_load      | 把 csv/xlsx 载入会话（规范化副本 + sqlite 表） | 仅会话目录 |
| audit_data_query     | 对已载入表跑只读 SQL（SELECT/WITH） | 否 |

硬约束（与 `_toolkit/skills/ab-audit` 对应）
------------------------------------------
* 只写在会话目录内；调用方传进来的绝对路径**只读**，且会被记进 session.json 作为来源。
* `audit_data_query` 只允许单条 SELECT/WITH；其它语句一律拒绝，不"尽量执行"。
* 空表不补 0：分类结果为空、查询 0 行都原样返回并给 note。
* 每个工具的 meta 里 `read_only` 与 `writes` 如实标注——这三个工具里有两个会写盘，
  不能沿用 build_meta 里硬编码的 `read_only: True`。
"""

from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

from service import EXPECTED_API_VERSION

try:  # service.DEFAULT_OUT_DIR 在旧版本里可能不存在
    from service import DEFAULT_OUT_DIR  # type: ignore
except Exception:  # pragma: no cover
    DEFAULT_OUT_DIR = Path.cwd() / "_runtime" / "输出"

SERVICE_SOURCE = "(local:session)"
SESSION_ID_RE = re.compile(r"^S-\d{8}-[0-9a-f]{6}$")
SQL_OK_RE = re.compile(r"^\s*(select|with)\b", re.IGNORECASE)
SQL_BAD_RE = re.compile(
    r"\b(insert|update|delete|drop|alter|create|replace|attach|detach|vacuum|pragma\s+writable_schema)\b",
    re.IGNORECASE,
)
SAFE_NAME_RE = re.compile(r"[^0-9A-Za-z_\u4e00-\u9fff]+")

KIND_BY_EXT = {
    ".pdf": "pdf", ".xlsx": "xlsx", ".xlsm": "xlsx", ".xls": "xls", ".csv": "csv",
    ".docx": "docx", ".doc": "doc", ".txt": "text", ".md": "text", ".json": "json",
    ".png": "image", ".jpg": "image", ".jpeg": "image", ".tif": "image", ".tiff": "image",
    ".zip": "archive", ".rar": "archive", ".7z": "archive", ".eml": "mail", ".msg": "mail",
}

# 文件名里出现这些词 → 资料用途（顺序敏感）
ROLE_RULES: list[tuple[str, str]] = [
    ("回函", "回函"), ("询证", "询证函"), ("对账", "对账单"), ("余额表", "余额表"),
    ("序时账", "序时账"), ("明细账", "明细账"), ("总账", "总账"), ("凭证", "凭证"),
    ("发票", "发票"), ("回单", "银行回单"), ("流水", "银行流水"), ("合同", "合同"),
    ("协议", "协议"), ("报表", "财务报表"), ("审计报告", "审计报告"), ("营业执照", "证照"),
    ("章程", "章程"), ("截图", "截图"), ("批注", "批注"), ("申请", "申请单"),
    ("入库", "入库单"), ("出库", "出库单"), ("盘点", "盘点表"), ("折旧", "折旧表"),
    ("工资", "工资表"), ("社保", "社保"), ("纳税", "纳税申报"), ("申报", "纳税申报"),
]


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _sha16(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:16]


def _safe(name: str) -> str:
    cleaned = SAFE_NAME_RE.sub("_", (name or "").strip())
    return cleaned.strip("_") or "t"


def _sessions_root() -> Path:
    base = Path(os.environ.get("WORKBENCH_OUT_DIR") or DEFAULT_OUT_DIR)
    return base / "sessions"


def _meta(tool: str, data: dict[str, Any], *, notes: Optional[Iterable[str]] = None,
          writes: Optional[Iterable[str]] = None, truncated: bool = False,
          returned: Optional[int] = None, total: Optional[int] = None,
          read_only: bool = False, source: str = "") -> dict[str, Any]:
    return {
        "meta": {
            "tool": tool,
            "source": source,
            "service_source": SERVICE_SOURCE,
            "api_version": EXPECTED_API_VERSION,
            "snapshot": None,
            "truncated": bool(truncated),
            "returned": returned,
            "total": total,
            "notes": list(notes or []),
            "dry_run": False,
            "read_only": bool(read_only),
            "writes": list(writes or []),
            "generated_at": _now(),
        },
        "data": data,
    }


class SessionStore:
    """会话目录的唯一读写入口。所有路径都必须落在 root 之内（防穿越）。"""

    def __init__(self, root: Optional[Path] = None) -> None:
        self.root = Path(root or _sessions_root())

    def dir(self, session_id: str) -> Path:
        if not SESSION_ID_RE.match(session_id or ""):
            raise ValueError(f"session_id 非法：{session_id!r}（形如 S-20261212-ab12cd）")
        p = (self.root / session_id).resolve()
        if self.root.resolve() not in p.parents and p != self.root.resolve():
            raise ValueError("session 目录越界")
        return p

    def create(self, name: str, description: str, project_root: str) -> dict[str, Any]:
        sid = f"S-{datetime.now().strftime('%Y%m%d')}-{uuid.uuid4().hex[:6]}"
        d = self.root / sid
        (d / "data").mkdir(parents=True, exist_ok=True)
        state = {
            "schema": "auditpine.session/1",
            "session_id": sid,
            "name": name,
            "description": description,
            "project_root": project_root,
            "created_at": _now(),
            "datasets": {},
            "files": {"csv": None, "count": 0},
            "findings": [],
        }
        (d / "session.json").write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        return state

    def load(self, session_id: str) -> dict[str, Any]:
        d = self.dir(session_id)
        f = d / "session.json"
        if not f.exists():
            raise ValueError(f"会话不存在：{session_id}")
        return json.loads(f.read_text(encoding="utf-8"))

    def save(self, state: dict[str, Any]) -> Path:
        d = self.dir(state["session_id"])
        f = d / "session.json"
        f.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        return f

    def db(self, session_id: str) -> sqlite3.Connection:
        d = self.dir(session_id)
        conn = sqlite3.connect(str(d / "audit.db"))
        return conn


def _role_of(name: str) -> str:
    for kw, role in ROLE_RULES:
        if kw in name:
            return role
    return "未定性"


def _walk(path: Path, recursive: bool, limit: int) -> tuple[list[Path], bool]:
    if path.is_file():
        return [path], False
    it = path.rglob("*") if recursive else path.glob("*")
    files = [p for p in it if p.is_file()]
    files.sort(key=lambda p: (str(p.parent), p.name))
    return files[:limit], len(files) > limit


class SessionContext:
    """与 ToolContext 同形：方法吃 args，返回 {meta, data}。"""

    def __init__(self, store: Optional[SessionStore] = None) -> None:
        self.store = store or SessionStore()

    # 1. ------------------------------------------------------------------ #
    def audit_session_create(self, args: dict[str, Any]) -> dict[str, Any]:
        name = str(args.get("name") or "").strip()
        if not name:
            raise ValueError("缺 name（这次审计叫什么，例如「银行函证核查」）")
        state = self.store.create(
            name=name,
            description=str(args.get("description") or ""),
            project_root=str(args.get("project_root") or ""),
        )
        d = self.store.dir(state["session_id"])
        return _meta("audit_session_create", {
            "session_id": state["session_id"], "name": name,
            "session_dir": str(d), "created_at": state["created_at"],
            "next": "接着调 audit_file_classify 摸清资料，或 audit_data_load 载入表格",
        }, writes=[str(d / "session.json")],
            notes=["会话目录是本工具唯一写入位置；客户原件与账套全程只读。"])

    # 2. ------------------------------------------------------------------ #
    def audit_session_state(self, args: dict[str, Any]) -> dict[str, Any]:
        sid = str(args.get("session_id") or "").strip()
        state = self.store.load(sid)
        d = self.store.dir(sid)
        data = {
            "session_id": sid, "name": state.get("name"),
            "description": state.get("description"),
            "project_root": state.get("project_root"),
            "created_at": state.get("created_at"),
            "session_dir": str(d),
            "datasets": state.get("datasets") or {},
            "files": state.get("files") or {},
            "findings": state.get("findings") or [],
        }
        notes = []
        if not data["datasets"]:
            notes.append("尚未载入任何数据集（audit_data_load 可载入 csv/xlsx）。")
        if not (data["files"] or {}).get("count"):
            notes.append("尚未做过文件分类（audit_file_classify 可扫目录）。")
        return _meta("audit_session_state", data, notes=notes, read_only=True, source=str(d))

    # 3. ------------------------------------------------------------------ #
    def audit_file_classify(self, args: dict[str, Any]) -> dict[str, Any]:
        sid = str(args.get("session_id") or "").strip()
        state = self.store.load(sid)
        raw = str(args.get("path") or state.get("project_root") or "").strip()
        if not raw:
            raise ValueError("缺 path（要扫描的目录或文件）")
        p = Path(raw).expanduser()
        if not p.exists():
            raise ValueError(f"路径不存在：{p}")
        recursive = bool(args.get("recursive", True))
        limit = int(args.get("limit") or 2000)

        files, truncated = _walk(p, recursive, limit)
        rows = []
        by_kind: dict[str, int] = {}
        by_role: dict[str, int] = {}
        total_bytes = 0
        for f in files:
            try:
                size = f.stat().st_size
            except OSError:
                size = 0
            ext = f.suffix.lower()
            kind = KIND_BY_EXT.get(ext, "other")
            role = _role_of(f.name) if kind != "image" else "截图"
            by_kind[kind] = by_kind.get(kind, 0) + 1
            by_role[role] = by_role.get(role, 0) + 1
            total_bytes += size
            rows.append({
                "path": str(f), "name": f.name, "dir": str(f.parent),
                "ext": ext, "kind": kind, "role": role,
                "size": size, "sha16": _sha16(f),
            })

        d = self.store.dir(sid)
        out = d / ("files.csv" if p.is_dir() else "files_single.csv")
        with out.open("w", newline="", encoding="utf-8-sig") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()) if rows else ["path"])
            w.writeheader()
            w.writerows(rows)

        state["files"] = {"csv": str(out), "count": len(rows), "root": str(p)}
        self.store.save(state)

        notes = []
        if truncated:
            notes.append(f"命中文件超过 limit={limit}，只分类了前 {len(rows)} 个（meta.truncated=true）。")
        if not rows:
            notes.append("该路径下没有文件（不补 0，也不代表资料齐全）。")
        notes.append("role 由文件名关键词推断，仅供分流；定性结论要人核。")

        return _meta("audit_file_classify", {
            "session_id": sid, "root": str(p), "recursive": recursive,
            "files": len(rows), "bytes": total_bytes,
            "by_kind": by_kind, "by_role": by_role,
            "csv": str(out), "rows": rows,
        }, notes=notes, writes=[str(out)], truncated=truncated,
            returned=len(rows), total=len(rows), source=str(p))

    # 4. ------------------------------------------------------------------ #
    def audit_data_load(self, args: dict[str, Any]) -> dict[str, Any]:
        import pandas as pd

        sid = str(args.get("session_id") or "").strip()
        state = self.store.load(sid)
        raw = str(args.get("path") or "").strip()
        if not raw:
            raise ValueError("缺 path（要载入的 csv/xlsx）")
        p = Path(raw).expanduser()
        if not p.exists():
            raise ValueError(f"文件不存在：{p}")

        ext = p.suffix.lower()
        sheet = args.get("sheet")
        header_row = args.get("header_row")
        header = int(header_row) - 1 if header_row else 0
        if ext in (".xlsx", ".xlsm", ".xls"):
            df = pd.read_excel(p, sheet_name=(sheet if sheet not in (None, "") else 0), header=header)
        elif ext in (".csv", ".txt"):
            df = pd.read_csv(p, header=header, sep=None, engine="python")
        else:
            raise ValueError(f"不支持的格式：{ext}（只支持 csv/xlsx/xls）")

        if df.empty:
            raise ValueError("读出来是空表——不载入空数据集（请检查 sheet/header_row）")

        df.columns = [str(c).strip() for c in df.columns]
        table = _safe(str(args.get("dataset_name") or p.stem))

        d = self.store.dir(sid)
        copy = d / "data" / f"{table}.csv"
        df.to_csv(copy, index=False, encoding="utf-8-sig")

        conn = self.store.db(sid)
        try:
            df.to_sql(table, conn, if_exists="replace", index=False)
            conn.commit()
        finally:
            conn.close()

        state["datasets"][table] = {
            "source": str(p), "csv": str(copy), "rows": int(len(df)),
            "columns": list(df.columns), "loaded_at": _now(),
        }
        self.store.save(state)

        return _meta("audit_data_load", {
            "session_id": sid, "dataset": table, "source": str(p),
            "rows": int(len(df)), "columns": list(df.columns),
            "dtypes": {c: str(t) for c, t in df.dtypes.items()},
            "sample": json.loads(df.head(5).to_json(orient="records", force_ascii=False)),
            "csv": str(copy),
        }, notes=["数据集已建 sqlite 表，可用 audit_data_query 查询（表名即 dataset）。"],
            writes=[str(copy), str(d / "audit.db")],
            returned=min(5, len(df)), total=int(len(df)), source=str(p))

    # 5. ------------------------------------------------------------------ #
    def audit_data_query(self, args: dict[str, Any]) -> dict[str, Any]:
        import pandas as pd

        sid = str(args.get("session_id") or "").strip()
        state = self.store.load(sid)
        sql = str(args.get("sql") or "").strip()
        if not sql:
            raise ValueError("缺 sql（单条 SELECT/WITH）")
        if not SQL_OK_RE.match(sql):
            raise ValueError("只接受 SELECT / WITH 开头的只读查询；写语句一律拒绝")
        if SQL_BAD_RE.search(sql):
            raise ValueError("SQL 里出现写操作关键字（insert/update/drop/…），已拒绝")
        if ";" in sql.rstrip().rstrip(";"):
            raise ValueError("只允许单条语句（检测到分号分隔的多条）")

        max_rows = int(args.get("max_rows") or 200)
        conn = self.store.db(sid)
        try:
            df = pd.read_sql_query(sql, conn)
        finally:
            conn.close()

        total = int(len(df))
        cut = total > max_rows
        head = df.head(max_rows)
        return _meta("audit_data_query", {
            "session_id": sid, "sql": sql, "columns": list(df.columns),
            "rows": json.loads(head.to_json(orient="records", force_ascii=False)) if total else [],
            "datasets": sorted((state.get("datasets") or {}).keys()),
        }, notes=([f"结果 {total} 行，按 max_rows={max_rows} 截断，仅回前 {max_rows} 行。"] if cut else
                  (["查询返回 0 行——不代表没有该数据，先核对表名与筛选条件。"] if total == 0 else [])),
            truncated=cut, returned=int(len(head)), total=total, read_only=True, source=str(self.store.dir(sid)))


def build_session_handlers(ctx: SessionContext) -> dict[str, Any]:
    return {
        "audit_session_create": ctx.audit_session_create,
        "audit_session_state": ctx.audit_session_state,
        "audit_file_classify": ctx.audit_file_classify,
        "audit_data_load": ctx.audit_data_load,
        "audit_data_query": ctx.audit_data_query,
    }


__all__ = ["SessionContext", "SessionStore", "build_session_handlers"]
