# -*- coding: utf-8 -*-
"""知识库存储：来源登记、语料生成、增删改查（可独立维护）。

目录结构（默认 ``03_workbench/knowledge/``）
------------------------------------------
```
knowledge/
  manifest.json          # 来源登记（唯一事实源）
  corpus/<source_id>.jsonl   # 每个来源一份分块语料
```

维护方式
--------
- 代码：``KnowledgeStore.add_source/remove_source/rebuild``
- 命令：``python -m workbench.cli kb add|remove|rebuild|list|search|stats``

安全边界
--------
- **不删除用户源文件**；``remove`` 只删本模块生成的语料与登记。
- ``rebuild`` 时若原目录不可达，**保留旧语料并报错**，不静默清空。
- 所有写入用临时文件 + 原子替换。
"""

from __future__ import annotations

import json
import shutil
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional

from workbench.kb.chunking import SUPPORTED_EXTS, chunk_file, iter_source_files

__all__ = ["KB_ROOT", "SourceInfo", "KnowledgeStore", "default_store"]


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


KB_ROOT = _repo_root() / "knowledge"


class KbError(RuntimeError):
    """知识库维护异常。"""


@dataclass
class SourceInfo:
    id: str
    name: str
    type: str = "markdown_dir"          # markdown_dir / file / corpus
    origin: str = ""                    # 原始目录或文件（rebuild 用）
    corpus: str = ""                    # 相对 knowledge/ 的语料路径
    docs: int = 0
    chars: int = 0
    updated_at: str = ""
    enabled: bool = True
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class KnowledgeStore:
    """知识库来源与语料管理。"""

    def __init__(self, root: str | Path | None = None) -> None:
        self.root = Path(root) if root else KB_ROOT
        self.manifest_path = self.root / "manifest.json"
        self.corpus_dir = self.root / "corpus"

    # -- 基础 --------------------------------------------------------------
    def _ensure(self) -> None:
        self.corpus_dir.mkdir(parents=True, exist_ok=True)

    def load_manifest(self) -> dict[str, Any]:
        if not self.manifest_path.is_file():
            return {"version": 1, "sources": []}
        try:
            data = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise KbError(f"知识库登记文件损坏：{self.manifest_path}（{exc}）") from exc
        if not isinstance(data.get("sources"), list):
            raise KbError(f"知识库登记结构非法：{self.manifest_path}")
        return data

    def save_manifest(self, data: dict[str, Any]) -> None:
        self._ensure()
        tmp = self.manifest_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.manifest_path)

    def list_sources(self) -> list[SourceInfo]:
        data = self.load_manifest()
        return [SourceInfo(**{k: v for k, v in item.items() if k in SourceInfo.__dataclass_fields__})
                for item in data["sources"] if isinstance(item, dict)]

    def get(self, source_id: str) -> Optional[SourceInfo]:
        for s in self.list_sources():
            if s.id == source_id:
                return s
        return None

    def _upsert(self, info: SourceInfo) -> None:
        data = self.load_manifest()
        items = [x for x in data["sources"] if isinstance(x, dict) and x.get("id") != info.id]
        items.append(info.to_dict())
        data["sources"] = items
        self.save_manifest(data)

    def _drop(self, source_id: str) -> None:
        data = self.load_manifest()
        data["sources"] = [x for x in data["sources"]
                           if not (isinstance(x, dict) and x.get("id") == source_id)]
        self.save_manifest(data)

    # -- 生成语料 ----------------------------------------------------------
    def _write_corpus(self, source_id: str, rows: Iterable[dict]) -> tuple[int, int]:
        """写语料到 ``corpus/<id>.jsonl``，返回 ``(块数, 字符数)``。"""
        self._ensure()
        path = self.corpus_dir / f"{source_id}.jsonl"
        tmp = path.with_suffix(".tmp")
        count = 0
        chars = 0
        with tmp.open("w", encoding="utf-8", newline="\n") as fh:
            for idx, row in enumerate(rows, 1):
                row = dict(row)
                row["id"] = f"{source_id}-{idx:05d}"
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
                count += 1
                chars += int(row.get("chars") or len(str(row.get("text", ""))))
        tmp.replace(path)
        return count, chars

    def add_source(
        self,
        source_id: str,
        name: str,
        path: str | Path,
        *,
        exts: Iterable[str] = SUPPORTED_EXTS,
        max_chars: int = 1000,
        meta: Optional[dict[str, Any]] = None,
    ) -> SourceInfo:
        """登记并解析一个目录/文件，生成语料。"""
        sid = str(source_id).strip()
        if not sid or "/" in sid or "\\" in sid:
            raise KbError(f"source_id 非法：{source_id!r}（仅字母数字、下划线、短横线）")
        origin = Path(path)
        if not origin.exists():
            raise KbError(f"来源不存在：{origin}")
        files = list(iter_source_files(origin, exts))
        if not files:
            raise KbError(f"目录中没有受支持的文本文件（{', '.join(sorted(exts))}）：{origin}")

        seen: set[str] = set()
        rows: list[dict] = []
        for f in files:
            rows.extend(chunk_file(
                f, source_id=sid, max_chars=max_chars, seen=seen,
            ))
        if not rows:
            raise KbError(f"解析后没有有效知识块（文件过短或无正文）：{origin}")

        count, chars = self._write_corpus(sid, rows)
        info = SourceInfo(
            id=sid,
            name=str(name or sid),
            type="markdown_dir" if origin.is_dir() else "file",
            origin=str(origin),
            corpus=f"corpus/{sid}.jsonl",
            docs=count,
            chars=chars,
            updated_at=datetime.now().isoformat(timespec="seconds"),
            enabled=True,
            meta=dict(meta or {}),
        )
        self._upsert(info)
        return info

    def register_corpus(
        self,
        source_id: str,
        name: str,
        corpus_path: str | Path,
        *,
        origin: str = "",
        meta: Optional[dict[str, Any]] = None,
    ) -> SourceInfo:
        """登记一份已生成的语料（迁移/预构建场景），不重新切块。"""
        src = Path(corpus_path)
        if not src.is_file():
            raise KbError(f"语料文件不存在：{src}")
        self._ensure()
        dst = self.corpus_dir / f"{source_id}.jsonl"
        if src.resolve() != dst.resolve():
            shutil.copyfile(src, dst)
        count = 0
        chars = 0
        for line in dst.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except ValueError:
                continue
            count += 1
            chars += int(item.get("chars") or len(str(item.get("text", ""))))
        info = SourceInfo(
            id=str(source_id),
            name=str(name or source_id),
            type="corpus",
            origin=str(origin),
            corpus=f"corpus/{source_id}.jsonl",
            docs=count,
            chars=chars,
            updated_at=datetime.now().isoformat(timespec="seconds"),
            enabled=True,
            meta=dict(meta or {}),
        )
        self._upsert(info)
        return info

    def rebuild(self, source_id: Optional[str] = None) -> list[SourceInfo]:
        """按登记重新切块（全部或指定来源）。原目录不可达时保留旧语料并报错。"""
        targets = ([self.get(source_id)] if source_id else self.list_sources())
        if source_id and targets[0] is None:
            raise KbError(f"来源未登记：{source_id}")
        done: list[SourceInfo] = []
        errors: list[str] = []
        for info in targets:
            if info is None or info.type == "corpus":
                continue
            if not info.origin or not Path(info.origin).exists():
                errors.append(f"{info.id}：原路径不可达（{info.origin}），保留旧语料")
                continue
            done.append(self.add_source(
                info.id, info.name, info.origin,
                meta=info.meta,
            ))
        if errors and not done:
            raise KbError("；".join(errors))
        return done

    def remove_source(self, source_id: str) -> None:
        info = self.get(source_id)
        if info is None:
            raise KbError(f"来源未登记：{source_id}")
        path = self.root / info.corpus
        if path.is_file():
            path.unlink()
        self._drop(source_id)

    # -- 读取 --------------------------------------------------------------
    def iter_documents(self, *, enabled_only: bool = True) -> Iterator[dict[str, str]]:
        """遍历全部语料块（供检索层建索引）。"""
        for info in self.list_sources():
            if enabled_only and not info.enabled:
                continue
            path = self.root / info.corpus
            if not path.is_file():
                continue
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except ValueError:
                    continue
                yield {
                    "title": str(item.get("title", "")),
                    "text": str(item.get("text", "")),
                    "source": f"{info.name}/{item.get('source_file', '')}",
                    "category": f"知识库·{item.get('appendix') or info.name}",
                }

    def stats(self) -> dict[str, Any]:
        sources = self.list_sources()
        return {
            "root": str(self.root),
            "sources": len(sources),
            "docs": sum(s.docs for s in sources),
            "chars": sum(s.chars for s in sources),
            "items": [
                {"id": s.id, "name": s.name, "docs": s.docs, "chars": s.chars,
                 "updated_at": s.updated_at, "enabled": s.enabled, "origin": s.origin}
                for s in sources
            ],
        }


def default_store(root: str | Path | None = None) -> KnowledgeStore:
    return KnowledgeStore(root)
