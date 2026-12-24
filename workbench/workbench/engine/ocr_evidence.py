# -*- coding: utf-8 -*-
"""OCR 页级字段证据与人工复核门禁（P1-09）。

设计约束
--------
1. **页级可追溯**：每个识别字段都带 ``source_pdf`` / ``page`` / ``image_hash``，
   EvidenceRef 固定为 ``OCR:<pdf>:p<page>:<field>``；
2. **低置信必须复核**：置信度 < 0.90 且未人工复核时抛
   :class:`OcrEvidenceError`，不得当作正式底稿依据；
3. **只描述证据**：本模块不解析金额语义、不回写账面，仅承载识别结果的引用信息。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

__all__ = [
    "REVIEW_CONFIDENCE",
    "OcrEvidenceError",
    "OcrField",
    "build_evidence_ref",
    "fields_from_result",
    "require_reviewed",
]

#: 可直接采信的置信度门槛（低于该值必须人工复核）
REVIEW_CONFIDENCE = 0.90

#: ``ocr_pdf`` / ``ocr_image`` 输出的分页标记（与既有文本格式一致）
_PAGE_HEADER_RE = re.compile(r"^### 第 (\d+) 页\s*$", re.MULTILINE)


class OcrEvidenceError(ValueError):
    """OCR 字段不满足采信条件（低置信且未复核 / 引用非法）。"""


def build_evidence_ref(source_pdf: str, page: Any, name: Any) -> str:
    """页级引用固定格式：``OCR:<pdf>:p<page>:<field>``。"""
    return f"OCR:{source_pdf}:p{page}:{name}"


@dataclass(frozen=True)
class OcrField:
    """单个 OCR 识别字段的页级证据。"""

    name: str
    text: str
    confidence: float
    page: int
    image_hash: str
    source_pdf: str
    model: str = ""

    @property
    def evidence_ref(self) -> str:
        return build_evidence_ref(self.source_pdf, self.page, self.name)

    def needs_review(self) -> bool:
        """置信度低于门槛，需人工复核后才能进入正式底稿。"""
        return float(self.confidence) < REVIEW_CONFIDENCE

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "text": self.text,
            "confidence": self.confidence,
            "page": self.page,
            "image_hash": self.image_hash,
            "source_pdf": self.source_pdf,
            "model": self.model,
            "evidence_ref": self.evidence_ref,
            "needs_review": self.needs_review(),
        }


def require_reviewed(field: OcrField, *, reviewed: bool) -> OcrField:
    """低置信字段未复核时抛错；通过则原样返回（便于链式使用）。"""
    if field.needs_review() and not reviewed:
        raise OcrEvidenceError(
            f"OCR 字段 {field.evidence_ref} 置信度 {field.confidence:.2f}，需要人工复核"
        )
    return field


def _page_blocks(text: str) -> list[tuple[int, list[str]]]:
    """按 ``### 第 N 页`` 分块；无分页标记时整段视为第 1 页。"""
    matches = list(_PAGE_HEADER_RE.finditer(text))
    if not matches:
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        return [(1, lines)] if lines else []
    blocks: list[tuple[int, list[str]]] = []
    for index, match in enumerate(matches):
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        lines = [line.strip() for line in text[start:end].splitlines() if line.strip()]
        blocks.append((int(match.group(1)), lines))
    return blocks


def fields_from_result(
    result: Any, source_pdf: str, *, name_prefix: str = "line"
) -> list[OcrField]:
    """把 :class:`workbench.ocr.OcrResult` 拆成逐行页级字段。

    行名按页内序号生成（``line1``、``line2``…），配合页号可唯一定位。
    置信度按 ``result.lines`` 的顺序消费 ``result.scores``；页码与图像哈希取自
    ``result.page_meta``，缺失时按第 1 页、空哈希处理。
    """
    scores = list(getattr(result, "scores", []) or [])
    meta: dict[int, dict[str, Any]] = {}
    for item in getattr(result, "page_meta", []) or []:
        if not isinstance(item, dict):
            continue
        try:
            meta[int(item.get("page"))] = item
        except (TypeError, ValueError):
            continue
    default_model = str(getattr(result, "engine", "") or "")
    fields: list[OcrField] = []
    score_index = 0
    for page, lines in _page_blocks(str(getattr(result, "text", "") or "")):
        info = meta.get(page, {})
        image_hash = str(info.get("image_hash") or "")
        model = str(info.get("model") or default_model)
        for index, line in enumerate(lines, start=1):
            try:
                confidence = float(scores[score_index])
            except (IndexError, TypeError, ValueError):
                confidence = 0.0
            score_index += 1
            fields.append(
                OcrField(
                    name=f"{name_prefix}{index}",
                    text=line,
                    confidence=confidence,
                    page=page,
                    image_hash=image_hash,
                    source_pdf=str(source_pdf),
                    model=model,
                )
            )
    return fields
