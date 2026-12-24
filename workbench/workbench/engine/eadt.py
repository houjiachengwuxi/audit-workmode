"""eadt.py — eCPA 底稿库 (.eadt) / 账套 (.ecpa) 数据层通道。

设计要点
--------
* 本机 Python 是 **64 位**，而 Jet 4.0 只有 **32 位** 版本；ACE 12/16 虽在 64 位注册，
  但对这些库报「密码无效」。因此所有 Jet 访问统一走
  ``SysWOW64\\WindowsPowerShell\\v1.0\\powershell.exe`` + ``System.Data.OleDb``。
* 中文绝不写进 .ps1（PS 5.1 会把无 BOM 的 UTF-8 当 ANSI 读 → 静默失败）；
  一律通过 **UTF-8 JSON 请求文件**传递。
* 每次调用 = 一次子进程 + 一个请求/响应 JSON；响应由 PS 以 UTF-8(no BOM) 写出。

用法
----
>>> from workbench.engine.eadt import Eadt
>>> dg = Eadt(r"...\\示例企业2025-13_底稿.eadt", password=EADT_PWD)
>>> dg.query("SELECT COUNT(*) AS n FROM Workpaper")
[{'n': 738}]
>>> dg.write_cells(1546, [{"row": 6, "col": 2, "val": "1644147.09"}])

CLI
---
.. code-block:: text

    python -m workbench.engine.eadt schema  <db> [--pwd-b64 ...]
    python -m workbench.engine.eadt query   <db> --sql "SELECT ..." [--writable]
    python -m workbench.engine.eadt exec    <db> --sql "UPDATE ..." --writable
    python -m workbench.engine.eadt backup  <db> --dest <path>

安全
----
* 默认 ``Mode=Read``；只有显式 ``writable=True`` 才允许写。
* 写操作统一走事务（``exec`` / ``write_cells`` 失败自动 Rollback）。
* :meth:`Eadt.backup` 在写库前调用，便于回滚。
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

__all__ = ["Eadt", "EadtError", "EADT_PASSWORD", "ECPA_PASSWORD", "read_password_b64"]

#: eCPA 底稿库 (.eadt) 的 Jet 数据库口令（厂商常量，见 39 号批次 ENV-63）
EADT_PASSWORD = "eCPA审计软件123456"

#: eCPA 账套 (.ecpa) 无口令；.dat/.eDat 压缩包口令另见仓库文档
ECPA_PASSWORD = ""

_PS32 = Path(os.environ.get("SystemRoot") or ((os.environ.get("SystemDrive") or "C:") + "\\Windows")) / "SysWOW64" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
_BRIDGE = Path(__file__).with_name("eadt_bridge.ps1")


class EadtError(RuntimeError):
    """桥接调用失败（SQL 错误、文件锁、口令错误等）。"""


def _b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def read_password_b64(db: str | os.PathLike[str]) -> str:
    """按扩展名给出默认口令（返回 base64；空口令返回空串）。"""
    suffix = Path(db).suffix.lower()
    if suffix == ".ecpa":
        return _b64(ECPA_PASSWORD) if ECPA_PASSWORD else ""
    return _b64(EADT_PASSWORD)


@dataclass
class Eadt:
    """一个 Jet 数据库（.eadt 底稿库或 .ecpa 账套）的通道句柄。

    :param db: 数据库路径
    :param password: Jet 口令；``None`` 时按扩展名自动选择
    :param provider: OLE DB Provider，默认 32 位 Jet 4.0
    :param timeout: 单条语句超时（秒）
    """

    db: str
    password: str | None = None
    provider: str = "Microsoft.Jet.OLEDB.4.0"
    timeout: int = 120

    stats: dict[str, Any] = field(default_factory=dict, init=False, repr=False)

    # ---------------------------------------------------------------- 内部
    def _call(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not _PS32.exists():
            raise EadtError(f"32 位 PowerShell 不存在：{_PS32}")
        if not _BRIDGE.exists():
            raise EadtError(f"桥接脚本不存在：{_BRIDGE}")

        pwd = self.password if self.password is not None else EADT_PASSWORD
        req = {
            "db": str(self.db),
            "provider": self.provider,
            "pwd_b64": _b64(pwd) if pwd else "",
            "timeout": self.timeout,
        }
        req.update(payload)

        with tempfile.TemporaryDirectory(prefix="eadt_") as td:
            req_path = os.path.join(td, "req.json")
            res_path = os.path.join(td, "res.json")
            with open(req_path, "w", encoding="utf-8", newline="") as fh:
                json.dump(req, fh, ensure_ascii=False)
            proc = subprocess.run(
                [str(_PS32), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                 "-File", str(_BRIDGE), "-RequestPath", req_path, "-ResponsePath", res_path],
                capture_output=True, timeout=self.timeout + 60,
            )
            if not os.path.exists(res_path):
                raise EadtError(
                    f"桥接无响应 rc={proc.returncode} stderr={proc.stderr.decode('utf-8', 'replace')[:400]}"
                )
            with open(res_path, encoding="utf-8-sig") as fh:
                res = json.load(fh)

        self.stats = {k: res.get(k) for k in ("elapsed_ms", "rowcount") if k in res}
        if not res.get("ok"):
            raise EadtError(res.get("error") or "未知错误")
        return res

    # ---------------------------------------------------------------- 只读
    def schema(self) -> dict[str, Any]:
        """返回 ``{tables, count, detail:{表名:{columns,rows}}}``。"""
        return self._call({"op": "schema"})["data"]

    def query(self, sql: str, *, max_rows: int = 100_000) -> list[dict[str, Any]]:
        """执行 SELECT，返回行列表。"""
        return self._call({"op": "query", "sql": sql, "max_rows": max_rows})["rows"]

    def scalar(self, sql: str) -> Any:
        rows = self.query(sql, max_rows=1)
        if not rows:
            return None
        return next(iter(rows[0].values()))

    def count(self, table: str) -> int:
        return int(self.scalar(f"SELECT COUNT(*) FROM [{table}]") or 0)

    def cell_state(self, wid: int) -> list[dict[str, Any]]:
        """读取某张底稿已写入的单元格 ``[{row,col,val}]``。"""
        return self._call({"op": "cell_state", "wid": wid})["rows"]

    # ---------------------------------------------------------------- 写入
    def exec(self, statements: str | Iterable[str], *, writable: bool = False) -> dict[str, Any]:
        """在一个事务里执行一条或多条语句，失败自动回滚。

        :param writable: 必须显式为 ``True`` 才允许写。
        """
        if not writable:
            raise EadtError("写操作需显式 writable=True")
        stmts = [statements] if isinstance(statements, str) else list(statements)
        return self._call({"op": "exec", "statements": stmts, "writable": True})["data"]

    def write_cells(self, wid: int, cells: Iterable[dict[str, Any]], *, writable: bool = True) -> dict[str, Any]:
        """整张底稿的单元格替换写入（先按 ``wid`` 清空，再插入，单事务）。

        :param cells: ``[{"row":i,"col":j,"val":"123.45"}, ...]``
        """
        if not writable:
            raise EadtError("写操作需显式 writable=True")
        return self._call({"op": "write_cells", "wid": int(wid), "cells": list(cells), "writable": True})["data"]

    def backup(self, dest: str | os.PathLike[str]) -> dict[str, Any]:
        """原样复制数据库（写库前必备份）。"""
        return self._call({"op": "backup", "dest": str(dest)})["data"]

    def compact(self, dest: str | os.PathLike[str]) -> dict[str, Any]:
        """用 JRO 压缩/修复到新文件（源文件不动）。"""
        return self._call({"op": "compact", "dest": str(dest)})["data"]


def _cli(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(prog="eadt", description="eCPA 底稿库/账套 Jet 通道")
    ap.add_argument("op", choices=["schema", "query", "exec", "backup", "compact"])
    ap.add_argument("db")
    ap.add_argument("--sql", default="")
    ap.add_argument("--dest", default="")
    ap.add_argument("--password", default=None, help="Jet 口令（默认按扩展名自动）")
    ap.add_argument("--writable", action="store_true")
    args = ap.parse_args(argv)

    db = Eadt(args.db, password=args.password)
    if args.op == "schema":
        s = db.schema()
        print(f"tables={s['count']}")
        for name, meta in s["detail"].items():
            if "error" in meta:
                print(f"  {name}: ERR {meta['error']}")
            else:
                print(f"  {name:<28} rows={meta['rows']}")
    elif args.op == "query":
        print(json.dumps(db.query(args.sql), ensure_ascii=False, indent=1))
    elif args.op == "exec":
        print(json.dumps(db.exec(args.sql, writable=args.writable), ensure_ascii=False))
    elif args.op == "backup":
        print(json.dumps(db.backup(args.dest), ensure_ascii=False))
    elif args.op == "compact":
        print(json.dumps(db.compact(args.dest), ensure_ascii=False))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(_cli())