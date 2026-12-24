# -*- coding: utf-8 -*-
"""本地 OCR（完全离线，不上传任何数据）。

为什么单独成模块
----------------
审计客户资料（发票、对账单、合同扫描件）通常**不允许离开本机**。本模块提供纯本地
识别链路：RapidOCR（ONNX Runtime，CPU）→ 中文/英文文字 + 置信度，全程无网络调用。

支持输入
--------
- 图片：``.png .jpg .jpeg .bmp .gif .webp .tif .tiff``
- 扫描版 PDF：用 PyMuPDF 逐页渲染为 PNG 后识别（页数上限可配）

设计约束
--------
1. **诚实降级**：引擎不可用时抛 :class:`OcrUnavailableError`，**绝不返回占位文本**。
2. **可审计**：返回引擎名、耗时、逐行文本与置信度，便于复核与留痕。
3. **线程安全**：模型实例单例 + 锁（HTTP 服务多线程调用）。
4. **不联网**：RapidOCR 的模型随包分发，首次使用仅从本地加载。
"""

from __future__ import annotations

import hashlib
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

__all__ = [
    "OcrUnavailableError",
    "OcrResult",
    "available",
    "engine_name",
    "ocr_image",
    "ocr_pdf",
    "DEFAULT_PDF_DPI",
    "DEFAULT_MAX_PAGES",
]

#: 扫描 PDF 渲染分辨率（票据/合同场景 180 DPI 足够清晰且体积可控）
DEFAULT_PDF_DPI = 180
#: 单份 PDF 最多识别页数（超出部分如实登记，不静默丢弃）
DEFAULT_MAX_PAGES = 50

_ENGINE_NAME = "rapidocr-onnxruntime"
_lock = threading.Lock()
_engine: Any = None
_init_error: Optional[str] = None


class OcrUnavailableError(RuntimeError):
    """本地 OCR 引擎不可用（未安装或初始化失败）。"""


@dataclass
class OcrResult:
    """一次 OCR 的结果。"""

    text: str
    lines: list[str] = field(default_factory=list)
    scores: list[float] = field(default_factory=list)
    engine: str = _ENGINE_NAME
    elapsed_ms: int = 0
    pages: int = 0
    pages_ocr: int = 0
    warning: str = ""
    #: 逐页渲染证据：page / dpi / image_hash / model / text_chars（追加字段，兼容旧调用）
    page_meta: list[dict[str, Any]] = field(default_factory=list)

    @property
    def avg_score(self) -> float:
        return round(sum(self.scores) / len(self.scores), 4) if self.scores else 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "engine": self.engine,
            "chars": len(self.text),
            "lines": len(self.lines),
            "avg_score": self.avg_score,
            "elapsed_ms": self.elapsed_ms,
            "pages": self.pages,
            "pages_ocr": self.pages_ocr,
            "warning": self.warning,
            "local": True,
        }


def engine_name() -> str:
    return _ENGINE_NAME


def _sha256_tag(data: bytes) -> str:
    """内容寻址标签：``sha256:<hex>``（用于证明识别的是哪一页图像）。"""
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _get_engine() -> Any:
    """惰性初始化 RapidOCR（进程内单例）。"""
    global _engine, _init_error
    if _engine is not None:
        return _engine
    with _lock:
        if _engine is not None:
            return _engine
        if _init_error:
            raise OcrUnavailableError(f"本地 OCR 初始化失败：{_init_error}")
        # venv 基底解释器缺失时，cv2 等扩展找不到依赖 DLL（DLL load failed）：
        # 先把系统 Python 的 DLLs 目录加入搜索路径，再导入引擎。
        try:
            from workbench.env_bootstrap import ensure_native_dlls

            ensure_native_dlls()
        except Exception:  # noqa: BLE001 - 环境注入失败不应阻断 OCR 可用性判断
            pass

        try:
            from rapidocr_onnxruntime import RapidOCR
        except ImportError as exc:  # pragma: no cover - 取决于环境
            _init_error = "未安装 rapidocr-onnxruntime"
            raise OcrUnavailableError(
                "本地 OCR 不可用：请执行 "
                "`pip install rapidocr-onnxruntime pillow`（纯离线，无需系统二进制）"
            ) from exc
        try:
            _engine = RapidOCR()
        except Exception as exc:  # noqa: BLE001
            _init_error = f"{type(exc).__name__}: {exc}"
            raise OcrUnavailableError(f"本地 OCR 初始化失败：{_init_error}") from exc
        return _engine


def available() -> bool:
    """本地 OCR 是否可用（不抛异常，供界面探测）。"""
    try:
        _get_engine()
        return True
    except OcrUnavailableError:
        return False


def _run(img: Any) -> tuple[list[str], list[float]]:
    engine = _get_engine()
    with _lock:  # RapidOCR 会话非线程安全
        result, _elapse = engine(img)
    lines: list[str] = []
    scores: list[float] = []
    for item in result or []:
        # item = [box, text, score]
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            text = str(item[1]).strip()
            if text:
                lines.append(text)
                try:
                    scores.append(float(item[2]))
                except (TypeError, ValueError, IndexError):
                    scores.append(0.0)
    return lines, scores


def ocr_image(source: str | Path | bytes) -> OcrResult:
    """识别单张图片（路径或字节）。"""
    started = time.perf_counter()
    img: Any = source
    raw: Optional[bytes] = None
    if isinstance(source, (str, Path)):
        p = Path(source)
        if not p.is_file():
            raise FileNotFoundError(f"图片不存在：{p}")
        raw = p.read_bytes()
        img = str(p)
    elif isinstance(source, (bytes, bytearray)):
        raw = bytes(source)
    lines, scores = _run(img)
    text = "\n".join(lines)
    return OcrResult(
        text=text,
        lines=lines,
        scores=scores,
        elapsed_ms=int((time.perf_counter() - started) * 1000),
        pages=1,
        pages_ocr=1,
        warning="" if text else "未识别到文字（可能为空白页或图片质量过低），请人工核对。",
        page_meta=[{
            "page": 1,
            "dpi": None,
            "image_hash": _sha256_tag(raw) if raw is not None else "",
            "model": engine_name(),
            "text_chars": len(text),
        }],
    )


def ocr_pdf(
    source: str | Path,
    *,
    dpi: int = DEFAULT_PDF_DPI,
    max_pages: int = DEFAULT_MAX_PAGES,
) -> OcrResult:
    """识别扫描版 PDF：逐页渲染为 PNG 后本地 OCR。"""
    started = time.perf_counter()
    try:
        import pymupdf
    except ImportError as exc:  # pragma: no cover
        raise OcrUnavailableError("PDF 渲染需要 PyMuPDF：pip install pymupdf") from exc

    path = Path(source)
    if not path.is_file():
        raise FileNotFoundError(f"PDF 不存在：{path}")

    document = pymupdf.open(str(path))
    try:
        total = len(document)
        limit = max(0, min(total, int(max_pages)))
        all_lines: list[str] = []
        all_scores: list[float] = []
        chunks: list[str] = []
        page_meta: list[dict[str, Any]] = []
        for index in range(limit):
            pix = document[index].get_pixmap(dpi=dpi)
            data = pix.tobytes("png")
            lines, scores = _run(data)
            all_lines.extend(lines)
            all_scores.extend(scores)
            if lines:
                chunks.append(f"### 第 {index + 1} 页\n" + "\n".join(lines))
            page_meta.append({
                "page": index + 1,
                "dpi": dpi,
                "image_hash": _sha256_tag(data),
                "model": engine_name(),
                "text_chars": len("\n".join(lines)),
            })
        warning = ""
        if total > limit:
            warning = f"PDF 共 {total} 页，本次仅识别前 {limit} 页（上限 {max_pages} 页）。"
        elif not any(chunks):
            warning = "未识别到文字（可能为空白页或扫描质量过低），请人工核对。"
        return OcrResult(
            text="\n\n".join(chunks),
            lines=all_lines,
            scores=all_scores,
            elapsed_ms=int((time.perf_counter() - started) * 1000),
            pages=total,
            pages_ocr=limit,
            warning=warning,
            page_meta=page_meta,
        )
    finally:
        document.close()
