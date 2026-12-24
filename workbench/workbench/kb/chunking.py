# -*- coding: utf-8 -*-
"""知识库分块：Markdown/纯文本 → 带元数据的知识块。

设计原则
--------
1. **按标题分层**：优先用 Markdown 标题（H1–H6）界定章节，保留"章节路径"，
   检索命中后能告诉用户"这句话出自哪一节"。
2. **长度可控**：单块 ≤ ``max_chars``（默认 1000 字），超长按段落/句号二次切分。
3. **去噪**：目录/修订记录等无信息章节跳过；过短块（<40 字）丢弃。
4. **元数据齐全**：``source_file`` / ``section`` / ``appendix`` / ``version`` / ``chars``，
   便于后续按来源过滤、增量重建、引用溯源。
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Iterable, Iterator

__all__ = [
    "SUPPORTED_EXTS",
    "chunk_text",
    "chunk_file",
    "iter_source_files",
]

SUPPORTED_EXTS = frozenset({".md", ".markdown", ".txt", ".rst"})

_HEAD_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_APPX_RE = re.compile(r"附录\s*([A-Z](?:\.\d+)?)")
_VER_RE = re.compile(r"v(\d+(?:\.\d+)+)")
_NOISE_TITLES = {"目录", "修订记录", "版本历史", "变更记录", "toc", "目录结构"}


def _split_long(text: str, limit: int) -> list[str]:
    """超长章节按段落切；段落仍超长按句号切。"""
    if len(text) <= limit:
        return [text]
    paras = [p.strip() for p in re.split(r"\n{2,}", text) if p.strip()]
    out: list[str] = []
    buf = ""
    for p in paras:
        if len(p) > limit:
            if buf:
                out.append(buf)
                buf = ""
            cur = ""
            for sent in re.split(r"(?<=[。；！？])", p):
                if len(cur) + len(sent) > limit and cur:
                    out.append(cur)
                    cur = sent
                else:
                    cur += sent
            if cur:
                out.append(cur)
            continue
        if len(buf) + len(p) + 2 > limit and buf:
            out.append(buf)
            buf = p
        else:
            buf = f"{buf}\n\n{p}" if buf else p
    if buf:
        out.append(buf)
    return out


def _sections(text: str) -> list[tuple[str, str]]:
    """返回 ``[(章节路径, 正文)]``。"""
    lines = text.replace("\r\n", "\n").split("\n")
    stack: list[str] = []
    buf: list[str] = []
    out: list[tuple[str, str]] = []

    def flush() -> None:
        body = "\n".join(buf).strip()
        if body:
            out.append((" > ".join(stack[-3:]), body))
        buf.clear()

    in_fence = False
    for line in lines:
        if line.strip().startswith("```"):
            in_fence = not in_fence
        m = None if in_fence else _HEAD_RE.match(line)
        if m:
            flush()
            level = len(m.group(1))
            stack = stack[: level - 1]
            stack.append(m.group(2).strip())
            continue
        buf.append(line)
    flush()
    return out


def chunk_text(
    text: str,
    *,
    source_file: str = "",
    source_id: str = "",
    version: str = "",
    appendix: str = "",
    max_chars: int = 1000,
    min_chars: int = 40,
    seen: set[str] | None = None,
) -> list[dict]:
    """把一段文本切成知识块（带元数据、按内容去重）。"""
    if not text or not text.strip():
        return []
    # 从文件名/正文推断版本与附录（未显式给出时）
    if not version:
        m = _VER_RE.search(source_file)
        version = f"v{m.group(1)}" if m else ""
    if not appendix:
        m = _APPX_RE.search(source_file)
        appendix = f"附录{m.group(1)}" if m else ""

    rows: list[dict] = []
    for section, body in _sections(text):
        leaf = section.split(" > ")[-1].strip()
        if leaf.lower() in _NOISE_TITLES:
            continue
        for piece in _split_long(body, max_chars):
            piece = piece.strip()
            if len(piece) < min_chars or re.fullmatch(r"[\s\-|:.]+", piece):
                continue
            digest = hashlib.sha1(
                re.sub(r"\s+", "", piece)[:400].encode("utf-8")
            ).hexdigest()
            if seen is not None:
                if digest in seen:
                    continue
                seen.add(digest)
            rows.append({
                "text": piece,
                "title": leaf[:80],
                "section": section[:160],
                "appendix": appendix,
                "version": version,
                "source_file": source_file,
                "source_id": source_id,
                "chars": len(piece),
                "hash": digest,
            })
    return rows


def chunk_file(
    path: str | Path,
    *,
    source_id: str = "",
    encodings: Iterable[str] = ("utf-8-sig", "utf-8", "gbk"),
    **kwargs,
) -> list[dict]:
    """读取文件并切块（自动尝试 utf-8/GBK）。"""
    target = Path(path)
    data = target.read_bytes()
    text = None
    for enc in encodings:
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = data.decode("utf-8", errors="replace")
    return chunk_text(
        text, source_file=target.name, source_id=source_id, **kwargs
    )


def iter_source_files(root: str | Path, exts: Iterable[str] = SUPPORTED_EXTS) -> Iterator[Path]:
    """遍历目录下受支持的文本文件。"""
    base = Path(root)
    allowed = {e.lower() for e in exts}
    if base.is_file():
        if base.suffix.lower() in allowed:
            yield base
        return
    for p in sorted(base.rglob("*")):
        if p.is_file() and p.suffix.lower() in allowed:
            yield p
