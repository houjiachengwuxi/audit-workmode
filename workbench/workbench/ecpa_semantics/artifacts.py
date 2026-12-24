"""L1 数据包定位、加载与完整性自检（SPEC F-12）。

运行时只读；所有加载失败都降级为空结构并记录一次 warning。
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

SCHEMA_VERSION = "ecpa-re/1"
BASE_DIR = Path(__file__).resolve().parent.parent / "rules" / "ecpa_re"

#: 期望存在的数据文件（与 ``meta.json.files`` 的键一致）
DATA_FILES: tuple[str, ...] = (
    "field_codes.json",
    "proc_names.json",
    "control_map.json",
    "type_members.json",
)


@dataclass(frozen=True)
class ArtifactStatus:
    """数据包自检结果。"""

    available: bool
    version: str = ""
    checked: int = 0
    missing: list[str] = field(default_factory=list)
    hash_mismatch: list[str] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    schema_ok: bool = False
    error: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "available": self.available,
            "version": self.version,
            "checked": self.checked,
            "missing": list(self.missing),
            "hash_mismatch": list(self.hash_mismatch),
            "counts": dict(self.counts),
            "schema_ok": self.schema_ok,
            "error": self.error,
        }


def data_dir() -> Path:
    """数据包目录。"""
    return BASE_DIR


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


@lru_cache(maxsize=8)
def _load_cached(path_str: str, mtime_ns: int) -> Any:
    """按 (路径, mtime) 缓存加载；mtime 变化即失效。"""
    del mtime_ns  # 仅用于缓存键
    return json.loads(Path(path_str).read_text(encoding="utf-8"))


def load_json(name: str, default: Optional[Any] = None) -> Any:
    """加载数据包内的一个 JSON；失败返回 ``default``（默认空 dict）。"""
    path = BASE_DIR / name
    try:
        st = path.stat()
    except OSError:
        logger.warning("[ecpa_semantics] 数据文件缺失: %s", path.name)
        return {} if default is None else default
    try:
        return _load_cached(str(path), st.st_mtime_ns)
    except (OSError, ValueError) as exc:
        logger.warning("[ecpa_semantics] 数据文件损坏 %s: %s", path.name, exc)
        return {} if default is None else default


def meta() -> dict[str, Any]:
    """``meta.json``；不存在时返回空 dict。"""
    return load_json("meta.json", {}) or {}


def verify(root: Optional[Path] = None) -> ArtifactStatus:
    """校验数据包：文件存在性 + schema + SHA-256 + 条目数。

    **不阻断启动**：任何异常都转为 ``available=False``（SPEC C6）。
    """
    base = Path(root) if root is not None else BASE_DIR
    try:
        meta_path = base / "meta.json"
        if not meta_path.exists():
            return ArtifactStatus(available=False, missing=["meta.json"], error="meta.json 不存在")
        try:
            payload = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            return ArtifactStatus(available=False, error=f"meta.json 损坏: {exc}")

        version = str(payload.get("schema_version") or "")
        schema_ok = version == SCHEMA_VERSION
        files_meta: dict[str, dict] = payload.get("files") or {}

        missing: list[str] = []
        mismatch: list[str] = []
        counts: dict[str, int] = {}

        for name in DATA_FILES:
            path = base / name
            if not path.exists():
                missing.append(name)
                continue
            info = files_meta.get(name) or {}
            expected = str(info.get("sha256") or "")
            if expected and _sha256(path) != expected:
                mismatch.append(name)
            if "count" in info:
                counts[name] = int(info["count"])

        available = schema_ok and not missing and not mismatch
        return ArtifactStatus(
            available=available,
            version=version,
            checked=len(DATA_FILES),
            missing=missing,
            hash_mismatch=mismatch,
            counts=counts,
            schema_ok=schema_ok,
        )
    except Exception as exc:  # noqa: BLE001 - 自检自身绝不抛
        logger.warning("[ecpa_semantics] 自检异常: %s", exc)
        return ArtifactStatus(available=False, error=str(exc))
