# -*- coding: utf-8 -*-
"""阶段 2 写入工具：门禁、干跑、幂等、写前快照、写锁、回滚。

设计口径（与 README 第 8 节一致，仅快照位置按业主要求调整）：

1. **默认关闭**：`REA_WB_WRITE_TOOLS=1` 才真正写；否则一律返回
   `isError=true / error_type=write_disabled`，不产生任何文件。
2. **干跑优先**：`dry_run=true` 时只计算"将改什么 + 影响多少行/格"，
   不写盘、不建快照；返回体与真跑同构，仅多 `dry_run:true`。
3. **写前快照**：落在**数据同侧**——`<WORKBENCH_OUT_DIR>\\_mcp_snapshots\\<账套指纹>\\<UTC>\\`，
   按相对路径镜像目标文件；快照失败 → 直接拒绝写入。
4. **锁**：进程内单写锁 + `<WORKBENCH_OUT_DIR>\\.mcp_write.lock` 文件锁 + 服务端
   `base_revision` 乐观锁（仅 cell_write）；409 原样返回，**不重试、不合并**。
5. **幂等**：同一幂等键重复提交 → 返回首次结果 + `idempotent_replay:true`，不重复写。
6. **回滚**：按快照恢复（存在则逐字节写回，原本不存在则删除），并输出前后哈希。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from schemas import build_meta
from service import ServiceConfig, ServiceHandle
from tools_read import ToolContext, _count, _param_error
from workbench_client import WorkbenchAPIError

_SAFE = re.compile(r"[^\w\u4e00-\u9fff]+")  # 与 workbench.engine.workpaper_editor._SAFE_RE 一致
_TOKEN = threading.local()
_PROC_LOCK = threading.Lock()


# --------------------------------------------------------------------------- #
# 基础设施
# --------------------------------------------------------------------------- #
def write_enabled() -> bool:
    return (os.environ.get("REA_WB_WRITE_TOOLS") or "").strip().lower() in ("1", "true", "yes", "on")


def write_disabled_error(tool: str) -> WorkbenchAPIError:
    return WorkbenchAPIError(
        f"写入工具已关闭：{tool} 未启用",
        hint="设置环境变量 REA_WB_WRITE_TOOLS=1 后重启 MCP 进程才会真正写盘；"
             "关闭状态下不产生任何文件、不修改任何输出",
        http_status=None, endpoint="(MCP 写入门禁)", kind="write_disabled",
        data={"tool": tool, "write_enabled": False, "required_env": "REA_WB_WRITE_TOOLS=1"},
    )


def _coerce_int(value, name: str) -> int:
    """U-43（2026-11-19）：底稿 ID 容忍浮点/字符串整数形态（706.0、"13.0" → 706）。

    非整数值原样 400（可行动文案），不改只读侧行为。
    """
    if isinstance(value, bool):
        raise _param_error(f"{name} 参数非法：{value!r}（须为整数）")
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if float(value).is_integer():
            return int(value)
        raise _param_error(f"{name} 参数非法：{value!r}（浮点必须为整数值，如 706.0）")
    text = str(value if value is not None else "").strip()
    if not text:
        raise _param_error(f"缺少 {name}")
    try:
        as_float = float(text)
    except ValueError:
        raise _param_error(f"{name} 参数非法：{value!r}（须为整数底稿 ID）") from None
    if not as_float.is_integer():
        raise _param_error(f"{name} 参数非法：{value!r}（浮点必须为整数值）")
    return int(as_float)


def account_fingerprint(source: str) -> str:
    """与工作台 ``workpaper_editor.account_fingerprint`` 同构（不 import 引擎）。"""
    text = str(source or "").strip()
    if not text:
        return "未命名账套"
    path = Path(text)
    stem = _SAFE.sub("_", path.stem)[:48] or "账套"
    try:
        key = str(path.resolve()).lower().encode("utf-8")
    except OSError:
        key = text.lower().encode("utf-8")
    return f"{stem}-{hashlib.sha256(key).hexdigest()[:8]}"


def sha256_file(path: Path) -> Optional[str]:
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def file_state(path: Path) -> dict[str, Any]:
    exists = path.is_file()
    return {
        "path": str(path),
        "exists": exists,
        "size": path.stat().st_size if exists else None,
        "mtime": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(path.stat().st_mtime)) if exists else None,
        "sha256": sha256_file(path) if exists else None,
    }


def canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class WriteLock:
    """进程内互斥 + 输出目录侧文件锁；超时 5s，陈旧锁 300s 视为残留。"""

    def __init__(self, out_root: Path, timeout: float = 5.0, stale: float = 300.0) -> None:
        self.path = Path(out_root) / ".mcp_write.lock"
        self.timeout = timeout
        self.stale = stale

    def __enter__(self) -> "WriteLock":
        _PROC_LOCK.acquire(timeout=self.timeout)
        if getattr(_TOKEN, "held", False):
            _TOKEN.depth = getattr(_TOKEN, "depth", 1) + 1
            return self
        self.path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.time() + self.timeout
        while True:
            try:
                fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, f"pid={os.getpid()} at={time.strftime('%Y-%m-%dT%H:%M:%S')}".encode())
                os.close(fd)
                break
            except FileExistsError:
                try:
                    age = time.time() - self.path.stat().st_mtime
                except OSError:
                    age = 0
                if age > self.stale:
                    try:
                        self.path.unlink()
                        continue
                    except OSError:
                        pass
                if time.time() >= deadline:
                    _PROC_LOCK.release()
                    raise WorkbenchAPIError(
                        f"写入锁被占用超过 {self.timeout:.0f}s：{self.path}",
                        hint="可能有另一个 MCP/界面进程正在写同一输出目录；请稍后重试，不要删除正在使用的锁",
                        endpoint="(MCP 写锁)", kind="write_locked",
                        data={"lock": str(self.path)},
                    )
                time.sleep(0.05)
        _TOKEN.held = True
        _TOKEN.depth = 1
        return self

    def __exit__(self, *exc: Any) -> None:
        depth = getattr(_TOKEN, "depth", 1) - 1
        _TOKEN.depth = depth
        if depth <= 0:
            _TOKEN.held = False
            try:
                self.path.unlink()
            except OSError:
                pass
            _PROC_LOCK.release()


@dataclass
class Snapshot:
    snapshot_id: str
    root: Path
    manifest: dict[str, Any]

    @property
    def files(self) -> list[dict[str, Any]]:
        return list(self.manifest.get("files") or [])


class WriteStore:
    """快照 / 幂等 / 文件哈希，全部落在输出目录同侧。"""

    def __init__(self, cfg: ServiceConfig, source: str) -> None:
        self.out_root = Path(cfg.out_dir)
        self.fingerprint = account_fingerprint(source)
        self.root = self.out_root / "_mcp_snapshots" / self.fingerprint
        self.idem_path = self.out_root / "_mcp_snapshots" / "_idempotency.json"

    def snapshot(self, tool: str, source: str, paths: list[Path]) -> Snapshot:
        snapshot_id = time.strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:6]
        root = self.root / snapshot_id
        manifest: dict[str, Any] = {
            "snapshot_id": snapshot_id, "tool": tool, "source": source,
            "fingerprint": self.fingerprint,
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "files": [],
        }
        try:
            root.mkdir(parents=True, exist_ok=False)
            for path in paths:
                path = Path(path)
                rel = path.relative_to(self.out_root) if path.is_relative_to(self.out_root) else Path(path.name)
                record = {"path": str(path), "rel": str(rel), "existed": path.is_file(),
                          "sha256": sha256_file(path),
                          "size": path.stat().st_size if path.is_file() else None,
                          "backup": None}
                if path.is_file():
                    dest = root / rel
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(path.read_bytes())
                    if sha256_file(dest) != record["sha256"]:
                        raise OSError(f"快照副本哈希不一致：{dest}")
                    record["backup"] = str(dest)
                manifest["files"].append(record)
            (root / "manifest.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            raise WorkbenchAPIError(
                f"写前快照失败，已拒绝写入：{exc}",
                hint=f"请检查 {self.out_root} 的写权限与磁盘空间；快照是回滚的唯一依据，不允许跳过",
                endpoint="(MCP 快照)", kind="snapshot_failed",
                data={"snapshot_root": str(root)},
            ) from exc
        return Snapshot(snapshot_id, root, manifest)

    def load_snapshot(self, snapshot_id: str) -> Snapshot:
        sid = str(snapshot_id or "").strip()
        if not sid or not re.fullmatch(r"\d{8}T\d{6}-[0-9a-f]{6}", sid):
            raise _param_error(f"snapshot_id 非法：{snapshot_id!r}",
                               "格式形如 20261112T001230-ab12cd，取自上次写入返回的 snapshot.snapshot_id")
        root = self.root / sid
        manifest_path = root / "manifest.json"
        if not manifest_path.is_file():
            raise WorkbenchAPIError(
                f"找不到快照：{sid}",
                hint=f"该账套的快照目录为 {self.root}",
                endpoint="(MCP 回滚)", kind="snapshot_missing",
            )
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        return Snapshot(sid, root, manifest)

    # -- 幂等 -------------------------------------------------------------- #
    def idem_get(self, key: str) -> Optional[dict[str, Any]]:
        if not self.idem_path.is_file():
            return None
        try:
            payload = json.loads(self.idem_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return (payload.get("entries") or {}).get(key)

    def idem_put(self, key: str, value: dict[str, Any]) -> None:
        payload: dict[str, Any] = {"entries": {}}
        if self.idem_path.is_file():
            try:
                payload = json.loads(self.idem_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                payload = {"entries": {}}
        entries = payload.setdefault("entries", {})
        entries[key] = value
        if len(entries) > 200:
            for old in sorted(entries, key=lambda k: entries[k].get("at") or "")[: len(entries) - 200]:
                entries.pop(old, None)
        self.idem_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.idem_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.idem_path)

    def idem_drop_snapshot(self, snapshot_id: str) -> int:
        """回滚后作废该快照对应的幂等记录：否则同样的写入会被当成"已写过"而不再落盘。"""
        if not self.idem_path.is_file():
            return 0
        try:
            payload = json.loads(self.idem_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return 0
        entries = payload.get("entries") or {}
        drop = [key for key, value in entries.items()
                if str((value or {}).get("snapshot_id") or "") == str(snapshot_id)]
        if not drop:
            return 0
        for key in drop:
            entries.pop(key, None)
        tmp = self.idem_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.idem_path)
        return len(drop)

    def idem_drop_target(self, tool: str, fingerprint: str) -> int:
        """U-47（2026-11-19）：回滚时按「目标工具+账套指纹」作废该目标**全部**幂等记录。

        旧实现只作废被回滚快照自己的记录——同目标更晚的写入 B 残留后，回放 B 报
        idempotent_replay=true 却不落盘（文件停留在被回滚状态），使用方误以为已写入。
        """
        if not self.idem_path.is_file():
            return 0
        try:
            payload = json.loads(self.idem_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return 0
        entries = payload.get("entries") or {}
        drop = [key for key, value in entries.items()
                if str((value or {}).get("tool") or "") == str(tool)
                and str((value or {}).get("fingerprint") or "") == str(fingerprint)]
        if not drop:
            return 0
        for key in drop:
            entries.pop(key, None)
        tmp = self.idem_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.idem_path)
        return len(drop)

    # -- 目录级快照（供导出/证据/调整等"多文件目录"写入） ----------------- #
    def snapshot_tree(self, tool: str, source: str, rel: Path, limit_mb: int = 200) -> Snapshot:
        base = self.out_root / rel
        files = sorted(p for p in base.rglob("*") if p.is_file()) if base.exists() else []
        total = sum(p.stat().st_size for p in files)
        if total > limit_mb * 1024 * 1024:
            raise WorkbenchAPIError(
                f"快照体积过大（{total / 1048576:.1f} MB > {limit_mb} MB），已拒绝写入",
                hint="请先人工清理该输出目录，或缩小导出范围（scope/ids）",
                endpoint="(MCP 快照)", kind="snapshot_failed",
                data={"tree": str(base), "bytes": total},
            )
        snapshot_id = time.strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:6]
        root = self.root / snapshot_id
        manifest: dict[str, Any] = {
            "snapshot_id": snapshot_id, "tool": tool, "source": source,
            "fingerprint": self.fingerprint, "tree": str(rel),
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "dir_existed": base.exists(), "files": [],
        }
        try:
            root.mkdir(parents=True, exist_ok=False)
            for path in files:
                relf = path.relative_to(base)
                dest = root / "tree" / relf
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(path.read_bytes())
                digest = sha256_file(path)
                if sha256_file(dest) != digest:
                    raise OSError(f"快照副本哈希不一致：{dest}")
                manifest["files"].append({"rel": str(relf), "sha256": digest,
                                          "size": path.stat().st_size,
                                          "backup": str(dest)})
            (root / "manifest.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            raise WorkbenchAPIError(
                f"写前快照失败，已拒绝写入：{exc}",
                hint=f"请检查 {base} 的可读性与 {self.root} 的写权限",
                endpoint="(MCP 快照)", kind="snapshot_failed",
                data={"snapshot_root": str(root)},
            ) from exc
        return Snapshot(snapshot_id, root, manifest)

    def tree_digest(self, rel: Path) -> dict[str, Any]:
        base = self.out_root / rel
        files = sorted(p for p in base.rglob("*") if p.is_file()) if base.exists() else []
        digest = hashlib.sha256()
        for path in files:
            digest.update(str(path.relative_to(base)).encode("utf-8"))
            digest.update((sha256_file(path) or "").encode("utf-8"))
        return {"tree": str(rel), "files": len(files),
                "bytes": sum(p.stat().st_size for p in files),
                "digest": digest.hexdigest().upper()[:32],
                "names": [str(p.relative_to(base)) for p in files][:50]}

    def restore_tree(self, snapshot: Snapshot, purge_new_files: bool = False) -> dict[str, Any]:
        """P3（2026-11-19）：整目录回滚的「快照后新增文件」口径。

        默认 **保留** 清单外新增文件并在返回值报告（preserved_new_files）——
        避免"快照之后别人放的新文件被回滚误删"；仅当调用方显式传
        ``purge_new_files=True``（人工确认动作）才删除。
        """
        base = self.out_root / str(snapshot.manifest.get("tree") or "")
        wanted = {item["rel"]: item for item in snapshot.files}
        current = ({str(p.relative_to(base)) for p in base.rglob("*") if p.is_file()}
                   if base.exists() else set())
        extra = sorted(current - set(wanted))
        deleted = extra if purge_new_files else []
        preserved = extra if not purge_new_files else []
        for relf in deleted:
            try:
                (base / relf).unlink()
            except OSError:
                pass
        restored = []
        for relf, item in wanted.items():
            dest = base / relf
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(Path(item["backup"]).read_bytes())
            restored.append(relf)
        if base.exists():
            for folder in sorted((p for p in base.rglob("*") if p.is_dir()),
                                 key=lambda p: len(p.parts), reverse=True):
                try:
                    folder.rmdir()
                except OSError:
                    pass
            if not snapshot.manifest.get("dir_existed"):
                try:
                    base.rmdir()
                except OSError:
                    pass
        return {"restored": restored, "deleted": deleted,
                "preserved_new_files": preserved,
                "deleted_new_files": deleted,
                "dir_existed": bool(snapshot.manifest.get("dir_existed"))}


# --------------------------------------------------------------------------- #
# 工具：audit_state_save（最小闭环样板）
# --------------------------------------------------------------------------- #
_STATE_REL = Path("底稿状态") / "state.json"


class WriteContext:
    # -- 目录位置（与工作台 out_dir 约定一致） ------------------------------ #
    def _rel(self, tool: str, fp: str) -> Path:
        return {
            "audit_materiality_confirm": Path("重要性"),
            "audit_cell_write": Path("底稿编制") / fp,
            "audit_export": Path("底稿包"),
            "audit_evidence_write": Path("文档证据") / fp,
            "audit_adjustments_write": Path("调整确认") / fp,
            "audit_workpaper_generate": Path("底稿生成") / fp,
            "audit_project_profile_set": Path("项目设置"),
        }.get(tool, Path("_mcp_other") / fp)

    def _commit(self, tool: str, args: dict[str, Any], source: str, rel: Path,
                method: str, endpoint: str, body: dict[str, Any],
                verify, notes: list[str], key_extra: str = "",
                idem: bool = True) -> dict[str, Any]:
        """统一落盘：锁 → 目录快照 → 写 → 回读校验 → 幂等记账。

        ``idem=False`` 用于依赖 revision 乐观锁的非幂等写入（cell/comm）：
        同样的请求体在 revision 变化后必须由服务端重新判定，不能返回旧结果。
        """
        handle = self.read.handle(source)
        store = self._store(source)
        key = "|".join([tool, store.fingerprint, endpoint, key_extra,
                        hashlib.sha256(canonical(body).encode("utf-8")).hexdigest()[:32]])
        if idem:
            replay = store.idem_get(key)
            if replay:
                data = dict(replay.get("data") or {})
                data["idempotent_replay"] = True
                return self._meta(tool, handle, data,
                                  ["同一幂等键已写过：返回首次结果，未重复落盘。"],
                                  dry_run=False, source=source)
        client = self.read.client(source)
        with WriteLock(store.out_root):
            snapshot = store.snapshot_tree(tool, source, rel)
            before = {str(rel): store.tree_digest(rel)}
            response = (client.put(endpoint, body, source=source, timeout=180)
                        if method == "PUT" else
                        client.post(endpoint, body, source=source, timeout=180))
            verify_data = verify(response) or {}
            after = {str(rel): store.tree_digest(rel)}
            data = {
                "kind": tool, "dry_run": False,
                "snapshot": {"snapshot_id": snapshot.snapshot_id,
                             "root": str(snapshot.root),
                             "files": snapshot.files},
                "tree": {"before": before, "after": after},
                "response": response,
                "verify": verify_data,
                "idempotent_replay": False,
            }
            ok = bool(verify_data.get("ok"))
            if idem:
                store.idem_put(key, {"tool": tool, "fingerprint": store.fingerprint,
                                     "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                     "snapshot_id": snapshot.snapshot_id,
                                     "data": data if ok else {**data, "verify": verify_data}})
            if not ok:
                raise WorkbenchAPIError(
                    f"{tool} 写入后回读校验未通过，已保留快照待回滚",
                    hint=f"请调用 action=rollback, snapshot_id={snapshot.snapshot_id} 恢复",
                    endpoint=endpoint, kind="write_verify_failed",
                    data={"snapshot_id": snapshot.snapshot_id, "verify": verify_data},
                )
        return self._meta(tool, handle, data,
                          notes + [f"已落盘并回读校验；快照 {snapshot.snapshot_id} 与数据同侧。"],
                          dry_run=False, source=source)

    def _rollback(self, tool: str, args: dict[str, Any], source: str, rel: Path,
                  notes: list[str]) -> dict[str, Any]:
        handle = self.read.handle(source)
        store = self._store(source)
        snapshot = store.load_snapshot(str(args.get("snapshot_id") or ""))
        if str(snapshot.manifest.get("tree") or "") != str(rel):
            raise WorkbenchAPIError(
                f"该快照属于 {snapshot.manifest.get('tool')}（{snapshot.manifest.get('tree')}），"
                f"不能用于 {tool}",
                hint="请用对应工具的 action=rollback", endpoint="(MCP 回滚)", kind="snapshot_mismatch")
        dry_run = bool(args.get("dry_run", False))
        expected = {item["rel"]: item["sha256"] for item in snapshot.files}
        current = store.tree_digest(rel)
        if dry_run:
            data = {"kind": tool, "dry_run": True,
                    "plan": {"snapshot_id": snapshot.snapshot_id, "tree": str(rel),
                             "restore": sorted(expected)[:50],
                             "delete_or_overwrite": current["files"]},
                    "will_write": True}
            return self._meta(tool, handle, data,
                              ["dry_run=true：仅返回回滚计划，未改任何文件。"],
                              dry_run=True, source=source)
        purge = bool(args.get("purge_new_files", False))  # P3（2026-11-19）：人工确认动作
        with WriteLock(store.out_root):
            result = store.restore_tree(snapshot, purge_new_files=purge)
            try:
                # G1（2026-11-19）：还原文件不经 API 写路径——清空服务端结果缓存，
                # 否则重要性等 GET 缓存停留在回滚前状态（门禁残留症状）。
                self.read.client(source).post("/api/cache/invalidate", {"source": source},
                                              source=source, timeout=60)
            except Exception:  # noqa: BLE001 - 缓存清理失败不阻断回滚本身
                pass
            after = {item["rel"]: sha256_file(Path(store.out_root) / rel / item["rel"])
                     for item in snapshot.files}
            ok = after == expected
            # U-47：按目标+指纹作废全部幂等记录（2026-11-19），不再只作废被回滚快照
            dropped = store.idem_drop_target(
                str(snapshot.manifest.get("tool") or ""), store.fingerprint)
            data = {"kind": tool, "dry_run": False, "snapshot": snapshot.snapshot_id,
                    "restored": result, "idempotency_dropped": dropped,
                    "purge_new_files": purge,
                    "preserved_new_files": result.get("preserved_new_files") or [],
                    "deleted_new_files": result.get("deleted_new_files") or [],
                    "verify": {"ok": ok, "hash_match": ok}}
            if not ok:
                raise WorkbenchAPIError(
                    "回滚后文件哈希与快照不一致", hint="请人工核对输出目录与快照备份",
                    endpoint="(MCP 回滚)", kind="rollback_verify_failed", data=data)
        return self._meta(tool, handle, data,
                          notes + [f"已按快照 {snapshot.snapshot_id} 回滚。"
                                   + (f"删除新增文件 {len(result.get('deleted_new_files') or [])} 个。"
                                      if purge else
                                      f"保留快照后新增文件 {len(result.get('preserved_new_files') or [])} 个"
                                      f"（如需清除请显式传 purge_new_files=true）。")],
                          dry_run=False, source=source)

    def __init__(self, read_ctx: ToolContext) -> None:
        self.read = read_ctx
        self.cfg = read_ctx.cfg

    # -- 共用 -------------------------------------------------------------- #
    def _store(self, source: str) -> WriteStore:
        # 工作台按 ledger.source（服务端真实账套路径）算指纹；这里必须同口径，
        # 否则 source 传空/相对路径时会快照到另一个目录、回读也比错目录。
        handle = self.read.handle(source)
        return WriteStore(self.cfg, handle.service_source or source)

    def _meta(self, tool: str, handle: ServiceHandle, data: dict[str, Any],
              notes: list[str], *, dry_run: bool, source: str) -> dict[str, Any]:
        wanted = (source or self.cfg.source or handle.service_source or "").strip()
        extra = list(handle.notes)
        return build_meta(tool, source=wanted, service_source=handle.service_source,
                          api_version=handle.api_version, data=data, notes=extra + notes,
                          truncated=False, returned=len(data.get("files") or []) or None,
                          total=None, dry_run=dry_run)

    def _state_path(self) -> Path:
        return Path(self.cfg.out_dir) / _STATE_REL

    def _read_state(self, source: str) -> dict[str, Any]:
        return self.read.client(source).get("/api/workpaper/state", source=source, timeout=60)

    # -- audit_state_save -------------------------------------------------- #
    def audit_state_save(self, args: dict[str, Any]) -> dict[str, Any]:
        if not write_enabled():
            raise write_disabled_error("audit_state_save")
        source = str(args.get("source") or "").strip()
        action = str(args.get("action") or "save")
        dry_run = bool(args.get("dry_run", False))
        if action not in ("save", "rollback"):
            raise _param_error(f"action 参数非法：{action!r}（须为 save 或 rollback）")

        handle = self.read.handle(source)
        store = self._store(source)
        state_path = self._state_path()

        if action == "rollback":
            return self._state_rollback(args, handle, store, state_path, dry_run, source)

        items = args.get("items")
        if items is None:
            raise _param_error("缺少 items（整表覆盖对象：{索引号: {conclusion, preparer, ...}}）")
        if not isinstance(items, dict):
            raise _param_error("items 必须是 JSON 对象", "本工具是整表覆盖，请传入完整 items")
        key = "state_save|" + store.fingerprint + "|" + hashlib.sha256(
            canonical(items).encode("utf-8")).hexdigest()[:32]

        current = self._read_state(source)
        before = current.get("items") or {}
        diff = _diff_items(before, items)

        if dry_run:
            data = {
                "kind": "workpaper_state", "action": "save", "dry_run": True,
                "target": str(state_path), "diff": diff,
                "will_write": bool(diff["added"] or diff["removed"] or diff["changed"]),
                "idempotent_key": key[:24],
            }
            return self._meta("audit_state_save", handle, data,
                              ["dry_run=true：未建快照、未写盘；确认后再以 dry_run=false 落盘。"],
                              dry_run=True, source=source)

        replay = store.idem_get(key)
        if replay:
            data = dict(replay.get("data") or {})
            data["idempotent_replay"] = True
            data["dry_run"] = False
            return self._meta("audit_state_save", handle, data,
                              ["同一幂等键已写过：返回首次结果，未重复落盘。"],
                              dry_run=False, source=source)

        with WriteLock(store.out_root):
            snapshot = store.snapshot("audit_state_save", source, [state_path])
            before_hash = sha256_file(state_path)
            written = self.read.client(source).post(
                "/api/workpaper/state", {"items": items}, source=source, timeout=120)
            after = self._read_state(source)
            after_hash = sha256_file(state_path)
            verified = canonical(after.get("items") or {}) == canonical(items)
            data = {
                "kind": "workpaper_state", "action": "save", "dry_run": False,
                "target": str(state_path), "diff": diff,
                "snapshot": {"snapshot_id": snapshot.snapshot_id,
                             "root": str(snapshot.root),
                             "files": snapshot.files},
                "files": [{"path": str(state_path), "before_sha256": before_hash,
                           "after_sha256": after_hash,
                           "exists_before": snapshot.files[0]["existed"],
                           "exists_after": state_path.is_file()}],
                "verify": {"items_equal": verified,
                           "added": diff["added"], "removed": diff["removed"],
                           "changed": diff["changed"]},
                "state": written,
                "idempotent_key": key[:24],
                "idempotent_replay": False,
            }
            if not verified:
                store.idem_put(key, {"tool": "audit_state_save",
                                     "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                     "snapshot_id": snapshot.snapshot_id,
                                     "data": {**data, "verify": {"items_equal": False}}})
                raise WorkbenchAPIError(
                    "写入后回读与提交内容不一致，已保留快照待回滚",
                    hint=f"请调用 action=rollback, snapshot_id={snapshot.snapshot_id} 恢复",
                    endpoint="/api/workpaper/state", kind="write_verify_failed",
                    data={"snapshot_id": snapshot.snapshot_id},
                )
            store.idem_put(key, {"tool": "audit_state_save",
                                 "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                 "snapshot_id": snapshot.snapshot_id, "data": data})
        notes = [f"已落盘并回读校验：items.items_equal=True；快照 {snapshot.snapshot_id} 与数据同侧。",
                 "state.json 是界面侧底稿状态，不参与审计证据。"]
        return self._meta("audit_state_save", handle, data, notes, dry_run=False, source=source)

    def _state_rollback(self, args: dict[str, Any], handle: ServiceHandle,
                        store: WriteStore, state_path: Path, dry_run: bool,
                        source: str) -> dict[str, Any]:
        snapshot = store.load_snapshot(str(args.get("snapshot_id") or ""))
        record = next((item for item in snapshot.files
                       if Path(item.get("path", "")).name == state_path.name), None)
        if record is None:
            raise WorkbenchAPIError(
                "该快照不包含 state.json", hint="请确认 snapshot_id 属于 audit_state_save",
                endpoint="(MCP 回滚)", kind="snapshot_mismatch")
        current_hash = sha256_file(state_path)
        plan = {"snapshot_id": snapshot.snapshot_id, "target": str(state_path),
                "existed_before": record["existed"],
                "restore_sha256": record.get("sha256"),
                "current_sha256": current_hash,
                "action": "restore_file" if record["existed"] else "delete_file"}
        if dry_run:
            data = {"kind": "workpaper_state", "action": "rollback", "dry_run": True,
                    "plan": plan, "will_write": current_hash != record.get("sha256")}
            return self._meta("audit_state_save", handle, data,
                              ["dry_run=true：仅返回回滚计划，未改任何文件。"],
                              dry_run=True, source=source)

        with WriteLock(store.out_root):
            if record["existed"]:
                backup = Path(record.get("backup") or "")
                if not backup.is_file():
                    raise WorkbenchAPIError("快照备份文件缺失，拒绝回滚",
                                            hint=str(snapshot.root),
                                            endpoint="(MCP 回滚)", kind="snapshot_missing")
                state_path.parent.mkdir(parents=True, exist_ok=True)
                state_path.write_bytes(backup.read_bytes())
            elif state_path.is_file():
                state_path.unlink()
            after_hash = sha256_file(state_path)
            expected = record.get("sha256") if record["existed"] else None
            restored = after_hash == expected
            # U-47：按目标+指纹作废全部幂等记录（2026-11-19），不再只作废被回滚快照
            dropped = store.idem_drop_target(
                str(snapshot.manifest.get("tool") or ""), store.fingerprint)
            state_after = self._read_state(source)
            data = {
                "kind": "workpaper_state", "action": "rollback", "dry_run": False,
                "plan": plan, "files": [{"path": str(state_path),
                                         "after_sha256": after_hash,
                                         "expected_sha256": expected}],
                "verified": restored,
                "idempotency_dropped": dropped,
                "items_after_rollback": _count((state_after.get("items") or {})),
                "snapshot": {"snapshot_id": snapshot.snapshot_id, "root": str(snapshot.root)},
            }
            if not restored:
                raise WorkbenchAPIError(
                    "回滚后哈希与快照不一致", hint="请人工核对 state.json 与快照备份",
                    endpoint="(MCP 回滚)", kind="rollback_verify_failed", data=data)
        notes = ["已按快照回滚：文件哈希与写前一致。" if record["existed"]
                 else "写前文件不存在，已按快照删除本次新建的 state.json。"]
        return self._meta("audit_state_save", handle, data, notes, dry_run=False, source=source)


    # ------------------------------------------------------------------ #
    # 其余 7 个写入工具
    # ------------------------------------------------------------------ #
    def audit_materiality_confirm(self, args: dict[str, Any]) -> dict[str, Any]:
        tool = "audit_materiality_confirm"
        if not write_enabled():
            raise write_disabled_error(tool)
        source = str(args.get("source") or "").strip()
        store = self._store(source)
        rel = self._rel(tool, store.fingerprint)
        if str(args.get("action") or "save") == "rollback":
            result = self._rollback(tool, args, source, rel, ["回滚重要性配置：按快照恢复。"])
            # 工作台结果缓存按账套版本戳失效；外部回滚不会触发 POST 清缓存，
            # 这里用 ?fresh=1 强制重算一次，把缓存值同步回"未确认"。
            self.read.client(source).get("/api/materiality", {"fresh": "1"},
                                         source=source, timeout=120)
            try:
                result["data"]["cache_refreshed"] = True
            except (KeyError, TypeError):
                pass
            return result

        body = {
            "pm": args.get("pm"),
            "te": args.get("te"),
            "trivial_threshold": args.get("trivial_threshold", args.get("trivial")),
            "complexity_tier": args.get("complexity_tier"),
            "confirmed_by": args.get("confirmed_by"),
        }
        for key in ("pm", "te", "trivial_threshold", "confirmed_by"):
            if body.get(key) in (None, ""):
                raise _param_error(f"缺少 {key}（重要性确认必须由审计师显式给出，不设默认值）")
        if str(body["confirmed_by"]).strip() == "":
            raise _param_error("confirmed_by 不能为空")

        panel = self.read.client(source).get("/api/materiality", source=source, timeout=120)
        before = panel.get("config") or {}
        if bool(args.get("dry_run", False)):
            data = {"kind": tool, "dry_run": True, "before": before, "would_write": body,
                    "effects": {"gate_ready": (panel.get("gate") or {}).get("formal_execution_allowed"),
                                "note": "确认后门禁/报告/重要性测算将按新配置重算"},
                    "will_write": canonical(before) != canonical(body)}
            return self._meta(tool, self.read.handle(source), data,
                              ["dry_run=true：未落盘；确认后请用 dry_run=false 提交。"],
                              dry_run=True, source=source)

        def verify(response: dict[str, Any]) -> dict[str, Any]:
            after = self.read.client(source).get("/api/materiality", source=source, timeout=120)
            conf = after.get("config") or {}
            ok = (after.get("confirmed") is True
                  and _eq_num(conf.get("pm"), body["pm"]) and _eq_num(conf.get("te"), body["te"])
                  and str(conf.get("confirmed_by") or "") == str(body["confirmed_by"]))
            return {"ok": ok, "after": conf,
                    "gate_ready": (after.get("gate") or {}).get("formal_execution_allowed"),
                    "confirmed_at": conf.get("confirmed_at")}

        return self._commit(tool, args, source, rel, "POST", "/api/materiality", body, verify,
                            ["重要性是唯一写入入口；返回体已回显 confirmed_by / confirmed_at。"])

    def audit_cell_write(self, args: dict[str, Any]) -> dict[str, Any]:
        tool = "audit_cell_write"
        if not write_enabled():
            raise write_disabled_error(tool)
        source = str(args.get("source") or "").strip()
        store = self._store(source)
        rel = self._rel(tool, store.fingerprint)
        if str(args.get("action") or "write") == "rollback":
            return self._rollback(tool, args, source, rel, ["回滚单元格覆盖层：按快照恢复。"])

        wid = _coerce_int(args.get("id"), "id")  # U-43：容忍 706.0/"13.0"（2026-11-19）
        base_revision = args.get("base_revision")
        if not isinstance(base_revision, str):
            raise _param_error("缺少 base_revision（首次提交传空串 \"\"）")
        edits = args.get("edits")
        if not isinstance(edits, list) or not edits:
            raise _param_error("edits 必须是非空数组：[{row, col, value, reason}]")
        for edit in edits:
            if not isinstance(edit, dict) or "row" not in edit or "col" not in edit:
                raise _param_error("edits 每项必须含 row/col/value/reason")

        editable = self.read.client(source).get(
            "/api/workpaper/editable", {"id": wid}, source=source, timeout=120)
        if bool(args.get("dry_run", False)):
            # P2（2026-11-19）：dry-run 明细——逐格 旧值/新值 + 影响范围
            cell_map = {}
            for cell in (editable.get("cells") or []):
                try:
                    cell_map[(int(cell.get("row")), int(cell.get("col")))] = cell.get("value")
                except (TypeError, ValueError):
                    continue
            entries_detail = []
            for edit in edits:
                key2 = (int(edit.get("row")), int(edit.get("col")))
                entries_detail.append({
                    "row": key2[0], "col": key2[1],
                    "old": cell_map.get(key2),
                    "new": edit.get("value"),
                    "in_whitelist": key2 in cell_map,
                })
            data = {"kind": tool, "dry_run": True, "id": wid,
                    "current_revision": editable.get("revision"),
                    "base_revision": base_revision,
                    "revision_matches": str(editable.get("revision") or "") == base_revision,
                    "edits": len(edits), "affected_cells": len(edits),
                    "would_write": {
                        "file": "输出/底稿编制/<账套指纹>.json（单元格覆盖层）",
                        "entries": entries_detail,
                        "out_of_whitelist": [e for e in entries_detail if not e["in_whitelist"]],
                        "scope": "单文件（单元格覆盖层 JSON），不触碰账套",
                    },
                    "whitelist": {"editable": editable.get("editable"),
                                  "numeric": editable.get("numeric"),
                                  "cells": _count(editable.get("cells"))},
                    "cells_sample": (editable.get("cells") or [])[:5],
                    "will_write": True}
            return self._meta(tool, self.read.handle(source), data,
                              ["dry_run=true：未落盘；revision 不匹配时正式提交会返回 409。"],
                              dry_run=True, source=source)

        body = {"id": wid, "base_revision": base_revision, "edits": edits,
                "user": str(args.get("user") or "mcp")}

        def verify(response: dict[str, Any]) -> dict[str, Any]:
            after = self.read.client(source).get(
                "/api/workpaper/editable", {"id": wid}, source=source, timeout=120)
            ok = (int(response.get("applied") or 0) == len(edits)
                  and str(after.get("revision") or "") != base_revision)
            return {"ok": ok, "revision": response.get("revision"),
                    "revision_after": after.get("revision"), "applied": response.get("applied")}

        return self._commit(tool, args, source, rel, "PUT", "/api/workpaper/cell", body, verify,
                            ["revision 乐观锁：旧 revision 会返回 409，工具不自动重试。"],
                            idem=False)

    def audit_export(self, args: dict[str, Any]) -> dict[str, Any]:
        tool = "audit_export"
        if not write_enabled():
            raise write_disabled_error(tool)
        source = str(args.get("source") or "").strip()
        store = self._store(source)
        action = str(args.get("action") or "")
        if action not in ("report_docx", "pack", "archive"):
            raise _param_error(f"action 参数非法：{action!r}（须为 report_docx/pack/archive）")
        rel = {
            "report_docx": Path("审计报告") / store.fingerprint,
            "pack": Path("底稿包"),
            "archive": Path("归档"),
        }[action]
        if str(args.get("rollback") or "") == "1" or args.get("snapshot_id"):
            return self._rollback(tool, args, source, rel, [f"回滚 {action} 产物：按快照恢复。"])

        dry = bool(args.get("dry_run", False))
        if action == "report_docx":
            is_test = bool(args.get("is_test"))
            report = self.read.client(source).get(
                "/api/report", {"is_test": "1" if is_test else "0"}, source=source, timeout=180)
            gate = report.get("gate") or {}
            blocked = gate.get("ready") is not True
            if dry:
                data = {"kind": tool, "action": action, "dry_run": True,
                        "gate": gate, "blocked": blocked, "is_test": is_test,
                        "will_write": not blocked,
                        "target": str(Path(self.cfg.out_dir) / rel),
                        "note": "门禁未通过时服务端会返回 blocked 且不落盘（工具不绕过）。"}
                return self._meta(tool, self.read.handle(source), data, [], dry_run=True, source=source)
            if blocked:
                raise WorkbenchAPIError(
                    "报告门禁未通过，拒绝导出 DOCX（服务端同样会 blocked）",
                    hint="请先处置未编平调整/未确认事项；is_test=true 仅用于测试稿，需显式传入",
                    endpoint="/api/report/docx", kind="gate_blocked",
                    data={"gate": gate, "is_test": is_test},
                )
            body = {"is_test": is_test}

            def verify(response: dict[str, Any]) -> dict[str, Any]:
                path = str(response.get("path") or response.get("file") or "")
                exists = Path(path).is_file() if path else False
                return {"ok": exists and not bool(response.get("blocked")),
                        "blocked": bool(response.get("blocked")), "path": path,
                        "bytes": Path(path).stat().st_size if exists else None,
                        "gate": response.get("gate")}

            return self._commit(tool, args, source, rel, "POST", "/api/report/docx", body, verify,
                                ["报告导出门禁由服务端把关，工具不绕过。"])

        if action == "pack":
            body = {"scope": str(args.get("scope") or "content")}
            if args.get("ids"):
                body["ids"] = args["ids"]
            if dry:
                coverage = self.read.client(source).get("/api/workpaper/coverage", source=source, timeout=120)
                data = {"kind": tool, "action": action, "dry_run": True,
                        "coverage": {"total": coverage.get("total"), "covered": coverage.get("covered")},
                        "would_write": body, "target": str(Path(self.cfg.out_dir) / "底稿包"),
                        "will_write": True}
                return self._meta(tool, self.read.handle(source), data, [], dry_run=True, source=source)

            def verify_pack(response: dict[str, Any]) -> dict[str, Any]:
                pack = response.get("pack") or {}
                path = str(pack.get("path") or pack.get("xlsx") or "")
                ok = bool(pack) and (Path(path).is_file() if path else True)
                return {"ok": ok, "pack_id": pack.get("pack_id"), "path": path,
                        "sha256": pack.get("sha256")}

            return self._commit(tool, args, source, rel, "POST", "/api/workpaper/pack", body,
                                verify_pack, ["底稿包按 scope/ids 限定生成。"])

        body = {"archive_by": str(args.get("archive_by") or ""),
                "note": str(args.get("note") or "")}
        if args.get("pack_id"):
            body["pack_id"] = str(args["pack_id"])
        if dry:
            status = self.read.client(source).get("/api/workpaper/archive", source=source, timeout=120)
            data = {"kind": tool, "action": action, "dry_run": True,
                    "archive": status, "would_write": body,
                    "will_write": bool(body["archive_by"])}
            return self._meta(tool, self.read.handle(source), data, [], dry_run=True, source=source)

        def verify_archive(response: dict[str, Any]) -> dict[str, Any]:
            status = self.read.client(source).get("/api/workpaper/archive", source=source, timeout=120)
            return {"ok": status.get("archived") is True, "archive": status}

        return self._commit(tool, args, source, rel, "POST", "/api/workpaper/archive", body,
                            verify_archive, ["归档门禁：归档人非空 + 重要性已确认 + 包 sha256 一致。"])

    def audit_evidence_write(self, args: dict[str, Any]) -> dict[str, Any]:
        tool = "audit_evidence_write"
        if not write_enabled():
            raise write_disabled_error(tool)
        source = str(args.get("source") or "").strip()
        store = self._store(source)
        rel = self._rel(tool, store.fingerprint)
        action = str(args.get("action") or "")
        if action not in ("ingest", "attach", "detach"):
            raise _param_error(f"action 参数非法：{action!r}（须为 ingest/attach/detach）")
        if args.get("snapshot_id"):
            return self._rollback(tool, args, source, rel, [f"回滚证据 {action}：按快照恢复。"])
        client = self.read.client(source)
        dry = bool(args.get("dry_run", False))

        if action == "ingest":
            path = str(args.get("path") or "").strip()
            content_b64 = args.get("content_base64")
            if bool(path) == bool(content_b64):
                raise _param_error("path 与 content_base64 必须且只能提供一个")
            filename = str(args.get("filename") or (Path(path).name if path else "")).strip()
            digest = sha256_file(Path(path)) if path else None
            docs = client.get("/api/docs", source=source, timeout=60)
            dup = next((doc for doc in docs.get("documents") or []
                        if digest and str(doc.get("sha256") or "").upper() == digest), None)
            if dry:
                data = {"kind": tool, "action": action, "dry_run": True,
                        "filename": filename, "sha256": digest,
                        "duplicate_doc_id": (dup or {}).get("doc_id"),
                        "will_write": dup is None,
                        "note": "同内容已存在时 ingest 会按内容指纹去重，不新增文档。"}
                return self._meta(tool, self.read.handle(source), data, [], dry_run=True, source=source)
            body = {"path": path, "filename": filename,
                    "extract_facts": bool(args.get("extract_facts", True))}
            if content_b64:
                body = {"content_base64": content_b64, "filename": filename,
                        "extract_facts": bool(args.get("extract_facts", True))}

            def verify_ingest(response: dict[str, Any]) -> dict[str, Any]:
                docs_after = client.get("/api/docs", source=source, timeout=60)
                doc = response.get("doc") or {}
                doc_id = str(doc.get("doc_id") or "")
                found = any(str(item.get("doc_id")) == doc_id for item in docs_after.get("documents") or [])
                return {"ok": found or bool(doc_id), "doc_id": doc_id,
                        "documents": _count(docs_after.get("documents"))}

            return self._commit(tool, args, source, rel, "POST", "/api/docs/ingest", body,
                                verify_ingest, ["ingest 以内容指纹去重；优先用 path，避免 base64 大文件。"])

        doc_id = str(args.get("doc_id") or "").strip()
        wp_id = str(args.get("workpaper_id") or "").strip()
        if not doc_id:
            raise _param_error("缺少 doc_id")
        if not wp_id:
            raise _param_error("缺少 workpaper_id")
        before = client.get("/api/docs/attachments", {"workpaper_id": wp_id}, source=source, timeout=60)
        attached = {str(item.get("doc_id")) for item in before.get("documents") or []}
        if dry:
            data = {"kind": tool, "action": action, "dry_run": True,
                    "doc_id": doc_id, "workpaper_id": wp_id,
                    "currently_attached": doc_id in attached,
                    "will_write": (doc_id not in attached) if action == "attach" else (doc_id in attached)}
            return self._meta(tool, self.read.handle(source), data, [], dry_run=True, source=source)

        endpoint = "/api/docs/attach" if action == "attach" else "/api/docs/detach"
        body = {"doc_id": doc_id, "workpaper_id": wp_id}

        def verify_attach(response: dict[str, Any]) -> dict[str, Any]:
            after = client.get("/api/docs/attachments", {"workpaper_id": wp_id},
                               source=source, timeout=60)
            ids = {str(item.get("doc_id")) for item in after.get("documents") or []}
            ok = (doc_id in ids) if action == "attach" else (doc_id not in ids)
            return {"ok": ok, "attached": sorted(ids), "response": response}

        return self._commit(tool, args, source, rel, "POST", endpoint, body, verify_attach,
                            ["attach/detach 幂等：重复提交同一对 (doc_id, workpaper_id) 结果一致。"])

    def audit_adjustments_write(self, args: dict[str, Any]) -> dict[str, Any]:
        tool = "audit_adjustments_write"
        if not write_enabled():
            raise write_disabled_error(tool)
        source = str(args.get("source") or "").strip()
        store = self._store(source)
        rel = self._rel(tool, store.fingerprint)
        action = str(args.get("action") or "")
        if action not in ("confirm", "edit_entries", "restore"):
            raise _param_error(f"action 参数非法：{action!r}（须为 confirm/edit_entries/restore）")
        if args.get("snapshot_id"):
            return self._rollback(tool, args, source, rel,
                                  ["回滚调整/确认：按快照恢复（服务端缓存需换 fresh 重读）。"])
        client = self.read.client(source)
        dry = bool(args.get("dry_run", False))
        endpoint = {"confirm": "/api/comm/confirmation", "edit_entries": "/api/comm/entries",
                    "restore": "/api/comm/entries/restore"}[action]

        if action == "restore":
            body = {"actor": str(args.get("actor") or "")}
        else:
            base_revision = args.get("base_revision")
            if not isinstance(base_revision, str):
                raise _param_error("缺少 base_revision（首次提交传空串 \"\"）")
            if action == "confirm":
                decisions = args.get("decisions")
                if not isinstance(decisions, list) or not decisions:
                    raise _param_error("decisions 必须是非空数组")
                body = {"base_revision": base_revision, "decisions": decisions,
                        "actor": str(args.get("actor") or "")}
            else:
                entries = args.get("entries")
                if not isinstance(entries, list) or not entries:
                    raise _param_error("entries 必须是非空数组")
                body = {"base_revision": base_revision, "entries": entries,
                        "actor": str(args.get("actor") or "")}

        current = client.get("/api/comm/confirmation", source=source, timeout=120)
        if dry:
            groups = current.get("groups") or []
            data = {"kind": tool, "action": action, "dry_run": True,
                    "current_revision": current.get("revision"),
                    "base_revision": body.get("base_revision"),
                    "revision_matches": (str(current.get("revision") or "") == body.get("base_revision")
                                         if action != "restore" else None),
                    "groups": _count(groups),
                    "groups_sample": [{"adjust_no": g.get("adjust_no"),
                                       "decision": g.get("decision"),
                                       "balanced": g.get("balanced")} for g in groups[:10]],
                    "would_write": {k: v for k, v in body.items() if k != "entries"} |
                                   ({"entries": len(body.get("entries") or [])} if "entries" in body else {}),
                    "will_write": True,
                    "note": "保存后服务端会清缓存，报表/报告/底稿审定表同口径重算。"}
            return self._meta(tool, self.read.handle(source), data, [], dry_run=True, source=source)

        def verify(response: dict[str, Any]) -> dict[str, Any]:
            after = client.get("/api/comm/confirmation", source=source, timeout=120)
            rev_after = str(after.get("revision") or "")
            ok = (rev_after != str(body.get("base_revision") or "")) if action != "restore" else True
            return {"ok": ok, "revision_before": current.get("revision"),
                    "revision_after": rev_after, "groups": _count(after.get("groups"))}

        return self._commit(tool, args, source, rel, "POST", endpoint, body, verify,
                            ["保存即触发全链路重算；工具不合并冲突，409 原样返回。"],
                            idem=False)

    def audit_workpaper_generate(self, args: dict[str, Any]) -> dict[str, Any]:
        tool = "audit_workpaper_generate"
        if not write_enabled():
            raise write_disabled_error(tool)
        source = str(args.get("source") or "").strip()
        store = self._store(source)
        rel = self._rel(tool, store.fingerprint)
        if str(args.get("action") or "generate") == "rollback":
            return self._rollback(tool, args, source, rel, ["回滚生成底稿：删除本次新增文件。"])
        master_id = str(args.get("master_id") or "").strip()
        if not master_id:
            raise _param_error("缺少 master_id（底稿母版 ID）")
        client = self.read.client(source)
        masters = client.get("/api/workpaper/masters", source=source, timeout=60)
        known = {str(item.get("master_id") or item.get("id") or "") for item in masters.get("rows") or []}
        target = Path(self.cfg.out_dir) / rel
        existing = sorted(p.name for p in target.iterdir() if p.is_file()) if target.is_dir() else []
        if bool(args.get("dry_run", False)):
            data = {"kind": tool, "action": "generate", "dry_run": True,
                    "master_known": master_id in known, "master_total": _count(masters.get("rows")),
                    "target": str(target), "existing_files": existing[:20],
                    "will_write": master_id in known, "mode": "native POST（无 dry_run 参数）"}
            return self._meta(tool, self.read.handle(source), data,
                              ["母版不存在时正式提交会被服务端拒绝；dry_run 不建快照。"],
                              dry_run=True, source=source)
        body = {"master_id": master_id, "account": str(args.get("account") or "")}
        if args.get("index_no"):
            body["index_no"] = str(args["index_no"])
        if args.get("max_rows"):
            body["max_rows"] = int(args["max_rows"])

        def verify(response: dict[str, Any]) -> dict[str, Any]:
            path = str(response.get("path") or response.get("file") or "")
            files = [p for p in target.iterdir() if p.is_file()] if target.is_dir() else []
            return {"ok": bool(response) and (bool(path) or len(files) > len(existing)),
                    "path": path, "out_dir": response.get("out_dir"),
                    "target_files": len(files)}

        return self._commit(tool, args, source, rel, "POST", "/api/workpaper/generate", body,
                            verify, ["生成产物落在输出/底稿生成/<账套指纹>/，不写账套。"])

    def audit_project_profile_set(self, args: dict[str, Any]) -> dict[str, Any]:
        tool = "audit_project_profile_set"
        if not write_enabled():
            raise write_disabled_error(tool)
        source = str(args.get("source") or "").strip()
        store = self._store(source)
        rel = self._rel(tool, store.fingerprint)
        if str(args.get("action") or "save") == "rollback":
            return self._rollback(tool, args, source, rel, ["回滚项目设置：按快照恢复。"])
        body = {
            "period_end": args.get("period_end"),
            "standard": args.get("standard"),
            "variant": args.get("variant"),
            "confirmed_by": args.get("confirmed_by"),
            "note": args.get("note"),
        }
        for key in ("period_end", "standard", "confirmed_by"):
            if body.get(key) in (None, ""):
                raise _param_error(f"缺少 {key}（服务端要求签署；变更报表口径不设默认值）")
        client = self.read.client(source)
        payload = client.get("/api/project/profile", source=source, timeout=60)
        before = payload.get("profile") or {}
        if bool(args.get("dry_run", False)):
            data = {"kind": tool, "dry_run": True, "before": before,
                    "would_write": body, "warnings": payload.get("warnings") or [],
                    "catalog": [{"key": item.get("key"),
                                 "variants": [{"key": v.get("key"), "available": v.get("available")}
                                              for v in item.get("variants") or []]}
                                for item in payload.get("catalog") or []],
                    "will_write": True,
                    "note": "会改变报表口径与模板套件，建议人工在界面复核。"}
            return self._meta(tool, self.read.handle(source), data, [], dry_run=True, source=source)

        def verify(response: dict[str, Any]) -> dict[str, Any]:
            after = client.get("/api/project/profile", source=source, timeout=60)
            profile = after.get("profile") or after
            ok = (str(profile.get("period_end") or "") == str(body["period_end"])
                  or str(after.get("period_end") or "") == str(body["period_end"]))
            return {"ok": ok, "after": profile, "template": after.get("template")}

        return self._commit(tool, args, source, rel, "POST", "/api/project/profile", body,
                            verify, ["项目设置属账套口径级配置，建议人工确认。"])


def _eq_num(left: Any, right: Any) -> bool:
    try:
        return abs(float(left) - float(right)) < 1e-6
    except (TypeError, ValueError):
        return False


def _diff_items(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    """整表覆盖的差异摘要（只报键与数量，不复制业务值）。"""
    removed = sorted(set(before) - set(after))
    added = sorted(set(after) - set(before))
    changed = sorted(k for k in (set(before) & set(after)) if canonical(before[k]) != canonical(after[k]))
    unchanged = len(set(before) & set(after)) - len(changed)
    return {"before_count": len(before), "after_count": len(after),
            "added": added, "removed": removed, "changed": changed,
            "unchanged": unchanged,
            "affected": len(added) + len(removed) + len(changed),
            "sample": (added + changed)[:10]}


def build_write_handlers(ctx: WriteContext) -> dict[str, Any]:
    return {
        "audit_materiality_confirm": ctx.audit_materiality_confirm,
        "audit_cell_write": ctx.audit_cell_write,
        "audit_export": ctx.audit_export,
        "audit_evidence_write": ctx.audit_evidence_write,
        "audit_adjustments_write": ctx.audit_adjustments_write,
        "audit_workpaper_generate": ctx.audit_workpaper_generate,
        "audit_state_save": ctx.audit_state_save,
        "audit_project_profile_set": ctx.audit_project_profile_set,
    }
