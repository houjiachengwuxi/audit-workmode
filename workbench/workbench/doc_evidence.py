# -*- coding: utf-8 -*-
"""审计证据文档库（M-OCR）：原文件副本 + 抽取结果 + 挂接底稿。

设计约束
--------
1. **只写独立目录**：``03_workbench/输出/文档证据/<账套指纹>/``，**绝不回写账套**。
2. **内容寻址**：``doc_id = sha256(原文件)[:12]``——同文件重复上传幂等，不产生副本。
3. **可追溯**：保存原文件副本、sha256、字节数、抽取方法、页码、识别时间、模型名。
4. **不存不可采信的事实**：MOCK / 无密钥时不调用 ``extract_facts``（避免把占位当事实）。
5. **原子写**：``.tmp`` + ``os.replace``；索引 ``index.jsonl`` 只追加。

目录布局::

    输出/文档证据/<账套指纹>/
      index.jsonl
      files/<doc_id>__<原文件名>
      docs/<doc_id>.json
      attachments.json
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from workbench.engine.ocr_evidence import build_evidence_ref
from workbench.engine.workpaper_editor import account_fingerprint

logger = logging.getLogger(__name__)

__all__ = ["DocEvidenceError", "DEFAULT_DOC_ROOT", "DocStore"]

#: 文档证据根（``03_workbench/输出/文档证据``）
from workbench.paths import out_dir

DEFAULT_DOC_ROOT = out_dir("文档证据")

#: doc_id 只允许 12 位小写十六进制（防路径穿越）
_DOC_ID_RE = re.compile(r"^[0-9a-f]{12}$")
_ILLEGAL = re.compile(r"[\\/:*?\"<>|\r\n]")
_MAX_NAME = 80

_write_lock = threading.Lock()


class DocEvidenceError(RuntimeError):
    """证据文档库的前置条件不满足（非法 id / 文件不存在 / 挂接目标不存在）。"""


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _safe_name(name: str) -> str:
    cleaned = _ILLEGAL.sub("_", str(name or "")).strip().strip(".")
    return (cleaned or "document")[:_MAX_NAME]


def _atomic_write(path: Path, data: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(data, encoding="utf-8")
    os.replace(tmp, path)


class DocStore:
    """单个账套的证据文档库。"""

    def __init__(self, source: str, root: Optional[str | Path] = None) -> None:
        self.source = str(source or "")
        self.fingerprint = account_fingerprint(self.source)
        self.root = (Path(root) if root is not None else DEFAULT_DOC_ROOT) / self.fingerprint
        self.files_dir = self.root / "files"
        self.docs_dir = self.root / "docs"
        self.index_path = self.root / "index.jsonl"
        self.attach_path = self.root / "attachments.json"
        self.tmp_dir = self.root / "tmp"

    # -- 基础 -------------------------------------------------------------
    def _ensure(self) -> None:
        for path in (self.files_dir, self.docs_dir, self.tmp_dir):
            path.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _validate_id(doc_id: str) -> str:
        text = str(doc_id or "").strip().lower()
        if not _DOC_ID_RE.match(text):
            raise DocEvidenceError(f"doc_id 非法：{doc_id!r}（应为 12 位十六进制）")
        return text

    def _doc_path(self, doc_id: str) -> Path:
        return self.docs_dir / f"{self._validate_id(doc_id)}.json"

    # -- 摄取 -------------------------------------------------------------
    def ingest(
        self,
        path: str | Path,
        *,
        client: Any = None,
        extract_facts: bool = True,
        display_name: Optional[str] = None,
    ) -> dict[str, Any]:
        """摄取一份本地文档：复制原文 → 抽取 → 写 ``docs/<id>.json``（幂等）。

        ``display_name``：上传场景保留用户原始文件名（临时文件名为内部使用）。
        体积超过 ``MAX_DOC_BYTES`` 或内容为空时拒绝入库（抛 :class:`DocEvidenceError` /
        ``UnsupportedDocumentError``），不留下无主副本。
        """
        from workbench.docs_ingest import MAX_DOC_BYTES
        from workbench.docs_ingest import UnsupportedDocumentError
        from workbench.docs_ingest import extract_facts as extract_facts_fn
        from workbench.docs_ingest import ingest_document

        source_path = Path(path)
        if not source_path.is_file():
            raise FileNotFoundError(f"文档不存在: {source_path}")
        size = source_path.stat().st_size
        if size > MAX_DOC_BYTES:
            raise UnsupportedDocumentError(
                f"文档体积 {size / 1024 / 1024:.1f}MB 超过上限 "
                f"{MAX_DOC_BYTES / 1024 / 1024:.0f}MB，不予入库：{source_path.name}"
            )
        if size == 0:
            raise DocEvidenceError("空文档，不予入库")
        file_name = str(display_name or source_path.name)

        data = source_path.read_bytes()
        if not data:
            raise DocEvidenceError("空文档，不予入库")
        doc_id = hashlib.sha256(data).hexdigest()[:12]
        self._ensure()

        stored = self.files_dir / f"{doc_id}__{_safe_name(file_name)}"
        created_copy = not stored.is_file()
        if created_copy:
            tmp = self.tmp_dir / f"{doc_id}.upload"
            tmp.write_bytes(data)
            os.replace(tmp, stored)

        existing = self._doc_path(doc_id)
        if existing.is_file():
            return self.get(doc_id)  # 同内容幂等

        try:
            extract = ingest_document(stored, client=client)
        except Exception:
            # 识别失败（如 MOCK 图片）：不留下无主副本，保持证据库干净
            if created_copy:
                try:
                    stored.unlink()
                except OSError:
                    pass
            raise

        facts: Optional[dict[str, Any]] = None
        facts_note = ""
        if extract.text.strip() and extract_facts:
            active = client
            if active is None:
                from workbench.agents.llm import build_llm_client

                active = build_llm_client()
            if getattr(active, "is_mock", True):
                facts_note = "未配置真实 LLM：未抽取结构化事实（避免把占位当事实）"
            else:
                try:
                    result = extract_facts_fn(extract.text, client=active)
                    facts = result.model_dump() if hasattr(result, "model_dump") else dict(result)
                except Exception as exc:  # noqa: BLE001 - 事实抽取失败不影响文本证据
                    facts_note = f"结构化事实抽取失败：{type(exc).__name__}: {exc}"
                    logger.warning("证据 %s 事实抽取失败：%s", doc_id, exc)

        payload = {
            "kind": "doc_evidence",
            "doc_id": doc_id,
            "file_name": file_name,
            "stored_name": stored.name,
            "stored_path": str(stored),
            "suffix": extract.suffix,
            "sha256": hashlib.sha256(data).hexdigest(),
            "bytes": len(data),
            "method": extract.method,
            "chars": len(extract.text),
            "pages": extract.pages,
            "needs_ocr": extract.needs_ocr,
            #: 抽取质量：ok=有文本；empty=抽取为空（如 OCR 失败），不计入「已提供」
            "quality": "ok" if extract.text.strip() else "empty",
            "error": extract.error,
            "warning": extract.warning,
            "extra": extract.extra,
            #: OCR 页级字段证据（默认 reviewed=False，须人工复核后方可作为底稿依据）
            #: 引用使用用户原始文件名，而非内部 ``<doc_id>__`` 副本名
            "ocr_fields": [
                {
                    **dict(item),
                    "source_pdf": file_name,
                    "evidence_ref": build_evidence_ref(
                        file_name, item.get("page"), item.get("name")
                    ),
                }
                for item in (extract.extra.get("ocr_fields") or [])
                if isinstance(item, dict)
            ],
            "text": extract.text,
            "facts": facts,
            "facts_note": facts_note,
            "ingested_at": _now(),
            "source": self.source,
            "fingerprint": self.fingerprint,
        }
        with _write_lock:
            _atomic_write(existing, json.dumps(payload, ensure_ascii=False, indent=2))
            self._append_index(payload)
        return payload

    def ingest_bytes(
        self,
        data: bytes,
        filename: str,
        *,
        client: Any = None,
        extract_facts: bool = True,
    ) -> dict[str, Any]:
        """摄取上传字节：先落临时文件，再走 :meth:`ingest`（临时文件随后删除）。"""
        if not data:
            raise DocEvidenceError("上传内容为空")
        self._ensure()
        suffix = Path(filename).suffix.lower()
        temp = self.tmp_dir / f"upload_{hashlib.sha256(data).hexdigest()[:12]}{suffix}"
        temp.write_bytes(data)
        try:
            return self.ingest(
                temp, client=client, extract_facts=extract_facts, display_name=filename
            )
        finally:
            try:
                temp.unlink()
            except OSError:
                pass

    # -- OCR 人工复核门禁 --------------------------------------------------
    @staticmethod
    def only_reviewed(records: Any) -> list[dict[str, Any]]:
        """只保留已人工复核的 OCR 字段（默认未复核，不得进入正式底稿）。"""
        out: list[dict[str, Any]] = []
        for item in records or []:
            if isinstance(item, dict) and bool(item.get("reviewed")):
                out.append(item)
        return out

    def mark_reviewed(
        self, doc_id: str, field: Optional[str] = None, reviewer: str = ""
    ) -> dict[str, Any]:
        """标记 OCR 字段已复核；``field`` 为空表示整份文档的全部字段。

        ``field`` 可传字段名（如 ``line1``）或完整 EvidenceRef
        （``OCR:<pdf>:p<page>:<field>``）。只改复核标记，不改识别文本或账面。
        """
        payload = self.get(doc_id)
        fields = payload.get("ocr_fields")
        if not isinstance(fields, list) or not fields:
            raise DocEvidenceError("该文档没有 OCR 字段可复核")
        target = str(field or "").strip()
        matched = 0
        for item in fields:
            if not isinstance(item, dict):
                continue
            if target and target not in (
                str(item.get("name") or ""),
                str(item.get("evidence_ref") or ""),
            ):
                continue
            item["reviewed"] = True
            item["reviewed_by"] = str(reviewer or "")
            item["reviewed_at"] = _now()
            matched += 1
        if target and matched == 0:
            raise DocEvidenceError(f"OCR 字段不存在：{field}")
        if isinstance(payload.get("extra"), dict):
            payload["extra"]["ocr_fields"] = fields
        with _write_lock:
            _atomic_write(
                self._doc_path(doc_id), json.dumps(payload, ensure_ascii=False, indent=2)
            )
        return payload

    # -- 索引 / 查询 ------------------------------------------------------
    def _append_index(self, payload: dict[str, Any]) -> None:
        line = {
            "doc_id": payload["doc_id"],
            "file_name": payload["file_name"],
            "suffix": payload["suffix"],
            "method": payload["method"],
            "chars": payload["chars"],
            "quality": payload["quality"],
            "pages": payload["pages"],
            "needs_ocr": payload["needs_ocr"],
            "sha256": payload["sha256"],
            "ingested_at": payload["ingested_at"],
        }
        self.index_path.parent.mkdir(parents=True, exist_ok=True)
        with self.index_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line, ensure_ascii=False) + "\n")

    def list_docs(self) -> list[dict[str, Any]]:
        """按索引倒序返回（同 doc_id 只保留最后一条）。"""
        if not self.index_path.is_file():
            return []
        seen: dict[str, dict[str, Any]] = {}
        order: list[str] = []
        for raw in self.index_path.read_text(encoding="utf-8").splitlines():
            raw = raw.strip()
            if not raw:
                continue
            try:
                item = json.loads(raw)
            except ValueError:
                continue
            doc_id = str(item.get("doc_id") or "")
            if not doc_id:
                continue
            if doc_id not in seen:
                order.append(doc_id)
            seen[doc_id] = item
        return [seen[doc_id] for doc_id in reversed(order)]

    def get(self, doc_id: str) -> dict[str, Any]:
        path = self._doc_path(doc_id)
        if not path.is_file():
            raise DocEvidenceError(f"证据文档不存在：{doc_id}")
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise DocEvidenceError(f"证据文档损坏：{doc_id}（{exc}）") from exc

    def file_path(self, doc_id: str) -> Path:
        payload = self.get(doc_id)
        stored = Path(str(payload.get("stored_path") or "")).resolve()
        root = self.files_dir.resolve()
        if root != stored.parent and root not in stored.parents:
            raise DocEvidenceError(f"原文件路径越界（拒绝读取）：{doc_id}")
        if not stored.is_file():
            raise DocEvidenceError(f"原文件副本丢失：{doc_id}")
        return stored

    # -- 挂接 -------------------------------------------------------------
    def _read_attach(self) -> dict[str, list[str]]:
        if not self.attach_path.is_file():
            return {}
        try:
            payload = json.loads(self.attach_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            logger.warning("挂接文件损坏，按空处理：%s", exc)
            return {}
        out: dict[str, list[str]] = {}
        if isinstance(payload, dict):
            for key, value in payload.items():
                if isinstance(value, list):
                    out[str(key)] = [str(x) for x in value]
        return out

    def attach(self, doc_id: str, workpaper_id: Any) -> dict[str, Any]:
        """把文档挂到某份底稿（幂等）。"""
        doc = self.get(doc_id)  # 校验存在
        key = str(workpaper_id).strip()
        if not key:
            raise DocEvidenceError("workpaper_id 不能为空")
        with _write_lock:
            data = self._read_attach()
            items = data.setdefault(key, [])
            if doc_id not in items:
                items.append(doc_id)
                _atomic_write(self.attach_path, json.dumps(data, ensure_ascii=False, indent=2))
        return {"workpaper_id": key, "doc_id": doc_id, "file_name": doc.get("file_name", "")}

    def detach(self, doc_id: str, workpaper_id: Any) -> dict[str, Any]:
        key = str(workpaper_id).strip()
        with _write_lock:
            data = self._read_attach()
            items = data.get(key, [])
            if doc_id in items:
                items.remove(doc_id)
                _atomic_write(self.attach_path, json.dumps(data, ensure_ascii=False, indent=2))
        return {"workpaper_id": key, "doc_id": doc_id, "attached": False}

    def attachments_of(self, workpaper_id: Any) -> list[dict[str, Any]]:
        key = str(workpaper_id).strip()
        out: list[dict[str, Any]] = []
        for doc_id in self._read_attach().get(key, []):
            try:
                doc = self.get(doc_id)
            except DocEvidenceError:
                continue
            out.append({
                "doc_id": doc_id,
                "file_name": doc.get("file_name", ""),
                "method": doc.get("method", ""),
                "chars": doc.get("chars", 0),
                "needs_ocr": doc.get("needs_ocr", False),
                "ingested_at": doc.get("ingested_at", ""),
                "sha256": doc.get("sha256", ""),
            })
        return out

    def stats(self) -> dict[str, Any]:
        docs = self.list_docs()
        return {
            "fingerprint": self.fingerprint,
            "root": str(self.root),
            "documents": len(docs),
            "with_text": sum(1 for d in docs if int(d.get("chars") or 0) > 0),
            "empty": sum(1 for d in docs if int(d.get("chars") or 0) == 0),
            "needs_ocr": sum(1 for d in docs if d.get("needs_ocr")),
            "attached_workpapers": len(self._read_attach()),
        }
