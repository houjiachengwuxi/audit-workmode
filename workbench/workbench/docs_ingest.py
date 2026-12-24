# -*- coding: utf-8 -*-
"""本地文档摄取（文本抽取 / OCR / 多模态）。

目标
----
把审计现场拿到的**本地文档**（合同、发票、对账单、盘点表、扫描件…）读成可用的
文本与结构化事实，供后续知识库检索与调整建议使用。

支持矩阵（**逐格式如实声明能力边界，不做能力夸大**）
----------------------------------------------------
============================  ==========================  ==========================
格式                          方法                        依赖
============================  ==========================  ==========================
``.txt/.md/.log/.csv/.json``  直接读文本                   标准库
``.docx``                    解压 ``word/document.xml`` 取段落/表格  标准库（zipfile+ElementTree）
``.xlsx/.xlsm``              openpyxl 逐表取值 → 文本化表格   openpyxl
``.xls``                     xlrd 逐表取值 → 文本化表格      xlrd
``.zip``                     递归展开成员 → 按后缀分派抽取   标准库（zipfile）
``.pdf``                     文本层提取                   pypdf
``.png/.jpg/.jpeg/.bmp/.gif/.webp/.tif/.tiff``  **多模态（视觉）识别**  需配置 LLM
============================  ==========================  ==========================

体积与编码约束
--------------
* 单份文件超过 :data:`MAX_DOC_BYTES`（200MB）直接拒绝（读取前按 ``stat()`` 判断），
  避免把超大文件整份读入内存。
* 所有抽取文本在拼接/写入前统一经 :func:`clean_text` 清洗：孤立代理项（如 ``\\udcf8``）
  以 ``utf-8/replace`` 去除，防止 ``UnicodeEncodeError`` 中断整批。
* ``.zip`` 只接受相对路径成员，绝对路径与含 ``..`` 的成员一律拒绝（防路径穿越）；
  单个成员失败只记入 ``extra['members']``，不影响其他成员。

降级与禁止伪造（硬要求）
------------------------
* **图片 / 扫描件**：必须走多模态视觉服务。**未配置 LLM 密钥或客户端处于 MOCK 模式时，
  一律抛** :class:`OcrUnavailableError`，**绝不返回占位文本冒充识别结果**。
* **PDF 无文本层**（扫描件）：如实标记 ``needs_ocr=True`` 并保留原因；**不做图文转换**，
  需要渲染时明确提示改用多模态通路。
* 抽不到内容不是异常：返回 ``text=""`` + ``method`` + ``warning``，由调用方判断。

结构化事实
----------
:func:`extract_facts` 用 LLM 从文本抽结构化事实（金额/日期/当事人/事项…）；MOCK 模式下
按既有约定返回带 ``[MOCK MODE]`` 标记的占位结果（结构合法、内容不可采信）。
"""

from __future__ import annotations

import json
import logging
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Optional

from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

__all__ = [
    "DocExtract",
    "OcrUnavailableError",
    "UnsupportedDocumentError",
    "AuditFact",
    "SUPPORTED_SUFFIXES",
    "MAX_DOC_BYTES",
    "clean_text",
    "ingest_document",
    "ingest_directory",
    "extract_facts",
    "extract_facts_from_document",
]

#: 单份文档体积上限（200MB）：超过则拒绝，避免整份读入内存
MAX_DOC_BYTES = 200 * 1024 * 1024

#: 纯文本类扩展名
TEXT_SUFFIXES = frozenset({".txt", ".md", ".log", ".csv", ".tsv", ".json", ".ini", ".conf"})
#: 图片类扩展名（需多模态）
IMAGE_SUFFIXES = frozenset(
    {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp", ".tif", ".tiff"}
)
#: 全部支持的扩展名
SUPPORTED_SUFFIXES = frozenset(
    {".docx", ".xlsx", ".xlsm", ".xls", ".pdf", ".zip"}
    | set(TEXT_SUFFIXES) | set(IMAGE_SUFFIXES)
)

_MEDIA_TYPE_BY_SUFFIX = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
}


class UnsupportedDocumentError(RuntimeError):
    """扩展名不在支持矩阵内（不静默跳过，给出可行动提示）。"""


class OcrUnavailableError(RuntimeError):
    """需要 OCR/多模态但当前不可用（未配置密钥或客户端处于 MOCK）。

    **绝不返回占位文本冒充识别结果**——这是审计场景下最危险的静默失败。
    """


@dataclass
class DocExtract:
    """单份文档的抽取结果。"""

    path: str
    suffix: str
    method: str  # 抽取方法：text / docx / xlsx / xls / pdf-text / image-vision / zip
    text: str = ""
    pages: int = 0
    needs_ocr: bool = False
    warning: str = ""
    extra: dict[str, Any] = field(default_factory=dict)
    #: 抽取错误（空串=无错误）。用于区分"失败/加密/损坏"与"正常但无文本"。
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "suffix": self.suffix,
            "method": self.method,
            "chars": len(self.text),
            "pages": self.pages,
            "needs_ocr": self.needs_ocr,
            "warning": self.warning,
            "error": self.error,
            "extra": self.extra,
        }


def clean_text(value: Any) -> str:
    """统一文本清洗：去除孤立代理项（如 ``\\udcf8``），避免写入/编码时抛错。

    ``str.encode("utf-8", "replace").decode("utf-8")`` 会把无法编码的孤立代理项
    替换为 ``?``，不再抛 ``UnicodeEncodeError``。
    """
    if value is None:
        return ""
    text = value if isinstance(value, str) else str(value)
    try:
        text.encode("utf-8")
        return text
    except UnicodeEncodeError:
        return text.encode("utf-8", "replace").decode("utf-8")


def _check_size(path: Path) -> None:
    """读取前按文件大小拦截超限文档（不整份读入）。"""
    size = path.stat().st_size
    if size > MAX_DOC_BYTES:
        raise UnsupportedDocumentError(
            f"文档体积 {size / 1024 / 1024:.1f}MB 超过上限 "
            f"{MAX_DOC_BYTES / 1024 / 1024:.0f}MB，已拒绝读取：{path.name}"
        )


# ---------------------------------------------------------------------------
# 各格式抽取器
# ---------------------------------------------------------------------------

def _read_text(path: Path) -> tuple[str, str, dict[str, Any]]:
    """纯文本：按 utf-8-sig / utf-8 / gbk 依次尝试解码。"""
    data = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "gbk"):
        try:
            return clean_text(data.decode(encoding)), "", {"encoding": encoding}
        except UnicodeDecodeError:
            continue
    return clean_text(data.decode("utf-8", errors="replace")), "文件非 UTF-8/GBK 可解码，已按替换字符读取", {}


def _read_docx(path: Path) -> tuple[str, str, dict[str, Any]]:
    """``.docx``：解压取 ``word/document.xml``，把 ``w:p`` 段落与 ``w:tab`` 转成文本行。

    仅用标准库（zipfile + ElementTree），不引入 python-docx。
    """
    import xml.etree.ElementTree as ET

    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        if "word/document.xml" not in names:
            return "", "docx 内缺少 word/document.xml", {"entries": len(names)}
        root = ET.fromstring(archive.read("word/document.xml"))

    lines: list[str] = []
    for para in root.iter(f"{ns}p"):
        chunks: list[str] = []
        for node in para.iter():
            if node.tag == f"{ns}t" and node.text:
                chunks.append(node.text)
            elif node.tag == f"{ns}tab":
                chunks.append("\t")
        lines.append("".join(chunks))
    text = clean_text("\n".join(lines).strip("\n"))
    return text, "", {"paragraphs": len(lines)}


def _cell_text(value: Any) -> str:
    """单元格值文本化：整数型浮点去掉 ``.0``（金额可读、便于检索）。"""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return clean_text(value)


def _read_xls(path: Path) -> tuple[str, str, dict[str, Any]]:
    """``.xls``：用 xlrd 逐工作表取值并文本化为 TSV（旧版 BIFF 格式）。"""
    try:
        import xlrd
    except ImportError as exc:  # pragma: no cover - 取决于环境
        raise UnsupportedDocumentError(
            "读取 .xls 需要 xlrd，请执行 pip install xlrd"
        ) from exc

    book = xlrd.open_workbook(str(path), on_demand=True)
    try:
        blocks: list[str] = []
        sheet_rows: dict[str, int] = {}
        for sheet in book.sheets():
            rows: list[str] = []
            for row_index in range(sheet.nrows):
                cells: list[str] = []
                for col_index in range(sheet.ncols):
                    if sheet.cell_type(row_index, col_index) == xlrd.XL_CELL_DATE:
                        try:
                            value = xlrd.xldate_as_datetime(
                                sheet.cell_value(row_index, col_index), book.datemode
                            ).strftime("%Y-%m-%d")
                        except (ValueError, OverflowError):
                            value = sheet.cell_value(row_index, col_index)
                    else:
                        value = sheet.cell_value(row_index, col_index)
                    cells.append(_cell_text(value))
                if any(cell.strip() for cell in cells):
                    rows.append("\t".join(cells).rstrip())
            sheet_rows[str(sheet.name)] = len(rows)
            blocks.append(f"### 工作表 {sheet.name}\n" + "\n".join(rows))
        return clean_text("\n\n".join(blocks)), "", {"sheets": sheet_rows}
    finally:
        book.release_resources()


def _read_xlsx(path: Path) -> tuple[str, str, dict[str, Any]]:
    """``.xlsx``：逐工作表取值并文本化为 TSV（便于 LLM 阅读与检索）。"""
    try:
        import openpyxl
    except ImportError as exc:  # pragma: no cover - 取决于环境
        raise UnsupportedDocumentError(
            "读取 .xlsx 需要 openpyxl，请执行 pip install openpyxl"
        ) from exc

    workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        blocks: list[str] = []
        sheet_rows: dict[str, int] = {}
        for sheet in workbook.worksheets:
            rows: list[str] = []
            for row in sheet.iter_rows(values_only=True):
                cells = ["" if value is None else str(value) for value in row]
                if any(cell.strip() for cell in cells):
                    rows.append("\t".join(cells).rstrip())
            sheet_rows[sheet.title] = len(rows)
            blocks.append(f"### 工作表 {sheet.title}\n" + "\n".join(rows))
        return clean_text("\n\n".join(blocks)), "", {"sheets": sheet_rows}
    finally:
        workbook.close()


def _read_pdf(path: Path) -> tuple[str, str, dict[str, Any]]:
    """``.pdf``：用 pypdf 抽文本层。抽不到（扫描件）时置 ``needs_ocr`` 标记。

    加密/损坏/缺少加密依赖时抛出明确的 :class:`UnsupportedDocumentError`，
    由调用方按"单份失败"记录，不中断整批。
    """
    try:
        from pypdf import PdfReader
        from pypdf.errors import DependencyError, PdfReadError
    except ImportError as exc:  # pragma: no cover - 取决于环境
        raise UnsupportedDocumentError(
            "读取 .pdf 需要 pypdf，请执行 pip install pypdf"
        ) from exc

    try:
        reader = PdfReader(str(path))
    except DependencyError as exc:
        raise UnsupportedDocumentError(
            f"PDF 已加密，解密需要 cryptography>=3.1（pip install 'cryptography>=3.1'）：{exc}"
        ) from exc
    except PdfReadError as exc:
        raise UnsupportedDocumentError(f"PDF 损坏或无法解析：{exc}") from exc
    if getattr(reader, "is_encrypted", False):
        try:
            status = reader.decrypt("")
        except Exception as exc:  # noqa: BLE001 - 加密且无口令
            raise UnsupportedDocumentError(f"PDF 已加密且需要口令，无法抽取文本：{exc}") from exc
        if int(status) == 0:  # PasswordType.NOT_DECRYPTED
            raise UnsupportedDocumentError("PDF 已加密且需要口令，无法抽取文本（请提供解密后的副本）")

    pages = len(reader.pages)
    chunks: list[str] = []
    for index, page in enumerate(reader.pages):
        try:
            content = page.extract_text() or ""
        except Exception as exc:  # pragma: no cover - 个别损坏页
            content = ""
            logger.warning("PDF 第 %s 页文本抽取失败：%s", index + 1, exc)
        if content.strip():
            chunks.append(clean_text(content))
    text = clean_text("\n".join(chunks).strip())
    return text, "", {"pages": pages, "pages_with_text": len(chunks)}


def _resolve_client(client: Any) -> Any:
    """取可用的 LLM 客户端（缺省按配置构造）。"""
    if client is not None:
        return client
    from workbench.agents.llm import build_llm_client
    from workbench.config import get_settings

    settings = get_settings()
    kwargs: dict[str, Any] = {}
    # 视觉 OCR 可独立于对话模型配置（例如本机 Ollama 的 xiaomi-ocr-0），
    # 这样"快速文字层"与"复杂版面层"能用不同模型而互不影响。
    if str(getattr(settings, "OCR_VISION_BASE_URL", "") or "").strip():
        kwargs["base_url"] = settings.OCR_VISION_BASE_URL.strip()
    if str(getattr(settings, "OCR_VISION_MODEL", "") or "").strip():
        kwargs["model"] = settings.OCR_VISION_MODEL.strip()
    if str(getattr(settings, "OCR_VISION_API_KEY", "") or "").strip():
        kwargs["api_key"] = settings.OCR_VISION_API_KEY.strip()
    return build_llm_client(**kwargs)


def _require_real_client(client: Any, what: str) -> None:
    """视觉识别必须真实模式；否则抛 :class:`OcrUnavailableError`（绝不返回占位文本）。"""
    if getattr(client, "is_mock", True):
        raise OcrUnavailableError(
            f"{what}需要配置真实的多模态 LLM（LLM_API_KEY）；当前为 MOCK/未配置状态。"
            "本模块不返回占位文本冒充识别结果。"
        )


def _vision_ocr(path: Path, client: Any, prompt: str) -> tuple[str, str, dict[str, Any]]:
    """图片 → 多模态视觉识别（逐字转写）。

    **MOCK / 无密钥时直接抛** :class:`OcrUnavailableError`：图片识别的产物若为占位文本，
    会被误当作真实票据内容，属审计不可接受的静默失败。
    """
    client = _resolve_client(client)
    _require_real_client(client, "图片识别")

    suffix = path.suffix.lower()
    media_type = _MEDIA_TYPE_BY_SUFFIX.get(suffix, "image/png")
    data = path.read_bytes()
    text = client.chat_vision([(data, media_type)], prompt)
    return text, "", {"media_type": media_type, "image_bytes": len(data)}


#: 图片识别的默认提示词（要求逐字转写 + 保留表格结构）
DEFAULT_OCR_PROMPT = (
    "你是审计文档识别助手。请对图片中的文档做**逐字转写**："
    "保留标题、编号、金额、日期、单位名称、印章文字与表格结构（表格用 TSV 输出）。"
    "数字、金额、日期、发票号码必须**连续书写**，不得逐字加空格（如 12345.67 不得写成 1 2 3 4 5 . 6 7）。"
    "不要总结、不要补充图片中没有的内容；无法辨认的字用「□」标注。"
)

#: 扫描版 PDF 单次最多识别的页数（超出部分如实登记，不静默丢弃）
MAX_PDF_OCR_PAGES = 50
#: 扫描版 PDF 渲染分辨率（DPI）：180 在票据/合同场景下清晰且体积可控
PDF_OCR_DPI = 180


def _ocr_pdf_pages(
    path: Path,
    client: Any,
    prompt: str,
    *,
    max_pages: int = MAX_PDF_OCR_PAGES,
    dpi: int = PDF_OCR_DPI,
) -> tuple[str, str, dict[str, Any]]:
    """扫描版 PDF：逐页渲染为 PNG → 视觉 OCR。

    - 需要真实多模态客户端；MOCK/无密钥抛 :class:`OcrUnavailableError`；
    - 需要 PyMuPDF 渲染；缺失时抛 :class:`UnsupportedDocumentError` 并给出安装指引；
    - 超过 ``max_pages`` 时只识别前 N 页，并在 ``warning`` 中如实说明。
    """
    client = _resolve_client(client)
    _require_real_client(client, "扫描版 PDF 识别")

    try:
        import pymupdf
    except ImportError as exc:  # pragma: no cover - 取决于环境
        raise UnsupportedDocumentError(
            "扫描版 PDF 逐页识别需要 PyMuPDF，请执行 pip install pymupdf"
        ) from exc

    document = pymupdf.open(str(path))
    try:
        total = len(document)
        limit = max(0, min(total, int(max_pages)))
        chunks: list[str] = []
        page_chars: dict[str, int] = {}
        for index in range(limit):
            pix = document[index].get_pixmap(dpi=dpi)
            data = pix.tobytes("png")
            text = client.chat_vision([(data, "image/png")], prompt)
            page_chars[str(index + 1)] = len(text)
            chunks.append(f"### 第 {index + 1} 页\n{text}")

        warning = ""
        if total > limit:
            warning = f"PDF 共 {total} 页，本次仅识别前 {limit} 页（上限 {max_pages} 页）。"
        elif limit and not any(page_chars.values()):
            warning = "视觉识别未返回文本（可能为空白页或模型未识别）；请人工核对。"
        return "\n\n".join(chunks).strip(), warning, {
            "pages": total,
            "pages_ocr": limit,
            "page_chars": page_chars,
            "dpi": dpi,
        }
    finally:
        document.close()


def _ocr_mode() -> tuple[str, bool]:
    """返回 ``(OCR 引擎模式, 是否强制本地)``。

    - ``OCR_ENGINE``：``auto``（默认，优先本地）/ ``local``（只允许本地）/ ``llm``（只允许云端多模态）
    - ``LLM_LOCAL_ONLY``：``true`` 时禁止任何云端调用（客户资料不出本机）
    """
    try:
        from workbench.config import get_settings

        settings = get_settings()
        return (
            str(getattr(settings, "OCR_ENGINE", "auto")).strip().lower() or "auto",
            bool(getattr(settings, "LLM_LOCAL_ONLY", False)),
        )
    except Exception:  # noqa: BLE001 - 配置不可用按默认策略
        return "auto", False


def _ocr_extra(result: Any, path: Path) -> dict[str, Any]:
    """OCR 结果的页级证据：page_meta + 逐字段 ``OCR:<pdf>:p<page>:<field>``。

    字段一律标记 ``reviewed=False``：未人工复核的识别值不得作为正式底稿依据。
    """
    from workbench.engine.ocr_evidence import fields_from_result

    fields = [
        {**item.to_dict(), "reviewed": False}
        for item in fields_from_result(result, path.name)
    ]
    return {
        **result.as_dict(),
        "path": str(path),
        "page_meta": list(result.page_meta),
        "ocr_fields": fields,
        "ocr_reviewed": False,
    }


def _local_ocr_image(path: Path) -> tuple[str, str, dict[str, Any]]:
    """本地 OCR 识别图片（离线，不上传）。"""
    from workbench import ocr as local_ocr

    result = local_ocr.ocr_image(path)
    return result.text, result.warning, _ocr_extra(result, path)


def _local_ocr_pdf(path: Path) -> tuple[str, str, dict[str, Any]]:
    """本地 OCR 识别扫描版 PDF（逐页渲染后离线识别）。"""
    from workbench import ocr as local_ocr

    result = local_ocr.ocr_pdf(path)
    return result.text, result.warning, _ocr_extra(result, path)


#: 压缩包最大递归深度（zip 套 zip），超过即拒绝，防止构造炸弹
MAX_ZIP_DEPTH = 3


def _zip_member_is_safe(name: str) -> bool:
    """压缩包成员路径是否安全：只允许相对路径，拒绝绝对路径与 ``..``。"""
    text = str(name or "").replace("\\", "/")
    if not text:
        return False
    pure = PurePosixPath(text)
    if pure.is_absolute():
        return False
    if any(part == ".." for part in pure.parts):
        return False
    # Windows 盘符（C:/...）也视为绝对路径
    if len(text) > 1 and text[1] == ":":
        return False
    return True


def _read_zip(
    path: Path,
    *,
    client: Any = None,
    ocr_prompt: str = DEFAULT_OCR_PROMPT,
    depth: int = 0,
) -> tuple[str, str, dict[str, Any]]:
    """``.zip``：递归展开成员，按后缀分派到现有抽取器。

    输出文本以「===== 文件名 =====」分隔；单个成员失败/加密/损坏只记入
    ``extra['members']``，不影响其他成员（也不中断整批）。
    """
    if depth >= MAX_ZIP_DEPTH:
        raise UnsupportedDocumentError(
            f"压缩包递归层级超过上限 {MAX_ZIP_DEPTH}，已拒绝：{path.name}"
        )

    blocks: list[str] = []
    members: list[dict[str, Any]] = []
    warnings: list[str] = []
    failed = 0
    skipped = 0

    with zipfile.ZipFile(path) as archive:
        for info in archive.infolist():
            name = str(info.filename or "")
            if info.is_dir() or name.endswith("/"):
                continue
            if not _zip_member_is_safe(name):
                failed += 1
                members.append({
                    "name": name, "ok": False, "error_type": "UnsafePath",
                    "message": "成员路径不安全（绝对路径或含 ..），已拒绝",
                })
                warnings.append(f"{name}：路径不安全，已拒绝")
                continue
            suffix = PurePosixPath(name.replace("\\", "/")).suffix.lower()
            if suffix not in SUPPORTED_SUFFIXES:
                skipped += 1
                members.append({
                    "name": name, "ok": False, "skipped": True,
                    "error_type": "UnsupportedSuffix", "message": f"不支持的后缀 {suffix or '无'}",
                })
                continue
            if int(getattr(info, "file_size", 0) or 0) > MAX_DOC_BYTES:
                failed += 1
                members.append({
                    "name": name, "ok": False, "error_type": "OversizeMember",
                    "message": f"成员声明体积 {info.file_size / 1024 / 1024:.1f}MB 超过上限",
                })
                continue
            try:
                data = archive.read(info)
            except Exception as exc:  # noqa: BLE001 - 加密/损坏成员
                failed += 1
                members.append({
                    "name": name, "ok": False, "error_type": type(exc).__name__,
                    "message": str(exc),
                })
                warnings.append(f"{name}：{type(exc).__name__}: {exc}")
                continue
            if len(data) > MAX_DOC_BYTES:
                failed += 1
                members.append({
                    "name": name, "ok": False, "error_type": "OversizeMember",
                    "message": f"成员 {len(data) / 1024 / 1024:.1f}MB 超过上限",
                })
                continue
            try:
                with tempfile.TemporaryDirectory() as tmp:
                    # 统一落到临时目录的确定文件名：即使成员名恶意也不按原名写盘
                    temp = Path(tmp) / f"member_{len(members)}{suffix}"
                    temp.write_bytes(data)
                    extract = ingest_document(
                        temp, client=client, ocr_prompt=ocr_prompt, _depth=depth + 1
                    )
            except Exception as exc:  # noqa: BLE001 - 单成员失败不影响其他成员
                failed += 1
                members.append({
                    "name": name, "ok": False, "error_type": type(exc).__name__,
                    "message": str(exc),
                })
                warnings.append(f"{name}：{type(exc).__name__}: {exc}")
                continue

            if extract.error:
                failed += 1
            members.append({
                "name": name, "ok": not extract.error, "method": extract.method,
                "chars": len(extract.text), "error_type": "ExtractError" if extract.error else "",
                "message": extract.error,
            })
            if extract.warning:
                warnings.append(f"{name}：{extract.warning}")
            blocks.append(f"===== {name} =====\n{clean_text(extract.text)}")

    text = clean_text("\n\n".join(blocks))
    warning = "；".join(warnings[:10])
    if len(warnings) > 10:
        warning += f"；…等 {len(warnings)} 条"
    return text, warning, {
        "members": members,
        "member_count": len(members),
        "failed_members": failed,
        "skipped_members": skipped,
        "depth": depth,
    }


def _file_signature(path: Path) -> str:
    """按文件头判真实类型：``xlsx`` / ``xls`` / ``pdf`` / 空串（未知）。"""
    try:
        with path.open("rb") as handle:
            head = handle.read(8)
    except OSError:
        return ""
    if head.startswith(b"PK"):
        return "xlsx"
    if head.startswith(b"\xd0\xcf\x11\xe0"):
        return "xls"
    if head.startswith(b"%PDF"):
        return "pdf"
    return ""


def _ingest_document(
    path: str | Path,
    *,
    client: Any = None,
    ocr_prompt: str = DEFAULT_OCR_PROMPT,
    _depth: int = 0,
) -> DocExtract:
    """摄取单份本地文档 → :class:`DocExtract`。

    OCR 策略（``OCR_ENGINE`` / ``LLM_LOCAL_ONLY`` 控制）：

    1. 默认 ``auto``：**优先本地 OCR**（RapidOCR，离线），不可用时才回退云端多模态；
    2. ``local``：只允许本地 OCR，不可用即报错（保证资料不出本机）；
    3. ``llm``：只走云端多模态（原有行为）；
    4. ``LLM_LOCAL_ONLY=true``：任何路径都禁止云端调用。

    图片类文档在 MOCK/无密钥且本地 OCR 不可用时抛 :class:`OcrUnavailableError`；
    其他格式不依赖密钥。``_depth`` 为压缩包递归深度（内部使用）。
    """
    target = Path(path)
    if not target.exists():
        raise FileNotFoundError(f"文档不存在: {target}")
    suffix = target.suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES:
        raise UnsupportedDocumentError(
            f"暂不支持的文档格式：{suffix or '无扩展名'}（{target.name}）；"
            f"支持：{', '.join(sorted(SUPPORTED_SUFFIXES))}"
        )
    _check_size(target)

    # 按文件签名纠正扩展名误判（实测：OLE2 的 .xls 被改名为 .xlsx，openpyxl 直接失败）
    signature = _file_signature(target)
    if suffix in (".xlsx", ".xlsm") and signature == "xls":
        text, warning, extra = _read_xls(target)
        extra["signature_mismatch"] = "扩展名为 .xlsx，文件签名实为 OLE2（.xls），已按签名读取"
        return DocExtract(str(target), suffix, "xls", text, 0, False, warning, extra)
    if suffix == ".xls" and signature == "xlsx":
        text, warning, extra = _read_xlsx(target)
        extra["signature_mismatch"] = "扩展名为 .xls，文件签名实为 OOXML（.xlsx），已按签名读取"
        return DocExtract(str(target), suffix, "xlsx", text, 0, False, warning, extra)

    mode, local_only = _ocr_mode()
    allow_local = mode in ("auto", "local")
    allow_llm = mode in ("auto", "llm") and not local_only

    if suffix in TEXT_SUFFIXES:
        text, warning, extra = _read_text(target)
        return DocExtract(str(target), suffix, "text", text, 0, False, warning, extra)
    if suffix == ".docx":
        text, warning, extra = _read_docx(target)
        return DocExtract(str(target), suffix, "docx", text, 0, False, warning, extra)
    if suffix in (".xlsx", ".xlsm"):
        text, warning, extra = _read_xlsx(target)
        return DocExtract(str(target), suffix, "xlsx", text, 0, False, warning, extra)
    if suffix == ".xls":
        text, warning, extra = _read_xls(target)
        return DocExtract(str(target), suffix, "xls", text, 0, False, warning, extra)
    if suffix == ".zip":
        text, warning, extra = _read_zip(
            target, client=client, ocr_prompt=ocr_prompt, depth=_depth
        )
        error = ""
        if not text.strip() and int(extra.get("failed_members") or 0):
            error = f"{extra['failed_members']} 个压缩包成员抽取失败"
        return DocExtract(
            str(target), suffix, "zip", text, 0, False, warning, extra, error
        )
    if suffix == ".pdf":
        text, warning, extra = _read_pdf(target)
        if text.strip():
            return DocExtract(
                str(target), suffix, "pdf-text", text, int(extra.get("pages", 0)),
                False, warning, extra,
            )
        # 无文本层 = 扫描件：优先本地 OCR（资料不出本机）
        if allow_local:
            try:
                local_text, local_warning, local_extra = _local_ocr_pdf(target)
                local_text = clean_text(local_text)
                extra.update(local_extra)
                local_warning = local_warning or warning
                if not local_text.strip():
                    # 无文本层且 OCR 无结果：保留页级证据，注明需人工核对，不按空文档跳过
                    local_warning = "；".join(
                        part for part in (
                            local_warning, "OCR 结果为空，需人工核对页级证据。"
                        ) if part
                    )
                return DocExtract(
                    str(target), suffix, "pdf-ocr-local", local_text,
                    int(extra.get("pages", 0)), not bool(local_text.strip()),
                    local_warning, extra,
                )
            except Exception as exc:  # noqa: BLE001 - 本地不可用时按策略决定是否回退
                if mode == "local" or local_only:
                    raise OcrUnavailableError(
                        f"已要求本地 OCR，但本地引擎不可用：{type(exc).__name__}: {exc}"
                    ) from exc
                logger.warning("本地 OCR 不可用，回退云端多模态：%s", exc)
        if not allow_llm:
            raise OcrUnavailableError(
                "扫描版 PDF 需要 OCR，但当前策略禁止云端调用（LLM_LOCAL_ONLY/OCR_ENGINE=local），"
                "且本地 OCR 不可用。请安装 `rapidocr-onnxruntime` 或调整配置。"
            )
        scan_text, scan_warning, scan_extra = _ocr_pdf_pages(target, client, ocr_prompt)
        scan_text = clean_text(scan_text)
        extra.update(scan_extra)
        return DocExtract(
            str(target), suffix, "pdf-scan-vision", scan_text,
            int(extra.get("pages", 0)), not bool(scan_text.strip()),
            scan_warning or warning, extra,
        )

    # 图片：优先本地 OCR
    if allow_local:
        try:
            text, warning, extra = _local_ocr_image(target)
            text = clean_text(text)
            return DocExtract(
                str(target), suffix, "image-ocr-local", text, 1,
                not bool(text.strip()), warning, extra,
            )
        except Exception as exc:  # noqa: BLE001
            if mode == "local" or local_only:
                raise OcrUnavailableError(
                    f"已要求本地 OCR，但本地引擎不可用：{type(exc).__name__}: {exc}"
                ) from exc
            logger.warning("本地 OCR 不可用，回退云端多模态：%s", exc)
    if not allow_llm:
        raise OcrUnavailableError(
            "图片识别需要 OCR，但当前策略禁止云端调用（LLM_LOCAL_ONLY/OCR_ENGINE=local），"
            "且本地 OCR 不可用。请安装 `rapidocr-onnxruntime` 或调整配置。"
        )
    text, warning, extra = _vision_ocr(target, client, ocr_prompt)
    text = clean_text(text)
    return DocExtract(str(target), suffix, "image-vision", text, 1, False, warning, extra)


def ingest_document(
    path: str | Path,
    *,
    client: Any = None,
    ocr_prompt: str = DEFAULT_OCR_PROMPT,
    _depth: int = 0,
) -> DocExtract:
    """摄取单份本地文档（对编码异常兜底：转为该文档的 ``error``，不中断整批）。

    见 :func:`_ingest_document` 的能力边界与 OCR 策略。
    """
    try:
        return _ingest_document(
            path, client=client, ocr_prompt=ocr_prompt, _depth=_depth
        )
    except UnicodeEncodeError as exc:
        # 兜底：即使某抽取器漏做清洗，也不让单份文档拖垮整批
        target = Path(path)
        return DocExtract(
            str(target), target.suffix.lower(), "error", "", 0, False,
            "文本含无法编码的字符，已按替换字符处理", {},
            f"UnicodeEncodeError: {exc}",
        )


def ingest_directory(
    directory: str | Path,
    *,
    recursive: bool = True,
    client: Any = None,
    on_error: str = "record",
    ocr_prompt: str = DEFAULT_OCR_PROMPT,
) -> dict[str, Any]:
    """批量摄取目录内文档。

    ``on_error``：
    - ``"record"``（默认）：单份失败记入 ``errors`` 继续；
    - ``"raise"``：首个失败即抛出（用于严格校验）。
    不支持的扩展名、图片在 MOCK 状态下均按错误记录（**不静默跳过、不伪造内容**）。
    """
    root = Path(directory)
    if not root.is_dir():
        raise FileNotFoundError(f"目录不存在: {root}")
    pattern = "**/*" if recursive else "*"
    extracts: list[DocExtract] = []
    errors: list[dict[str, str]] = []
    skipped: list[str] = []

    for path in sorted(root.glob(pattern)):
        if not path.is_file():
            continue
        suffix = path.suffix.lower()
        if suffix not in SUPPORTED_SUFFIXES:
            skipped.append(str(path))
            continue
        try:
            extracts.append(ingest_document(path, client=client, ocr_prompt=ocr_prompt))
        except Exception as exc:  # 逐份记录，避免一份坏文档中断整批
            if on_error == "raise":
                raise
            errors.append({"path": str(path), "error_type": type(exc).__name__, "message": str(exc)})

    return {
        "directory": str(root),
        "documents": extracts,
        "errors": errors,
        "skipped_unsupported": skipped,
        "summary": {
            "扫描文档数": len(extracts),
            "成功抽取文本": sum(1 for e in extracts if e.text.strip()),
            "需 OCR（无文本层）": sum(1 for e in extracts if e.needs_ocr),
            "失败": len(errors),
            "跳过（不支持格式）": len(skipped),
        },
    }


# ---------------------------------------------------------------------------
# 结构化事实抽取（LLM）
# ---------------------------------------------------------------------------

class AuditFact(BaseModel):
    """文档中抽取出的单条审计事实。"""

    fact_type: str = Field(description="事实类型：金额/日期/当事人/事项/条款/其他")
    value: str = Field(description="事实内容（原文字面值）")
    context: str = Field(default="", description="出处上下文（原文片段）")
    confidence: float = Field(default=0.0, description="把握度 0-1")
    page: Optional[int] = Field(default=None, description="所在页码（文本含「### 第 N 页」标记时填写）")


class FactExtraction(BaseModel):
    """一次事实抽取的结构化结果。"""

    document_type: str = Field(default="", description="文档类型判断（合同/发票/对账单/盘点表/其他）")
    summary: str = Field(default="", description="文档一句话摘要")
    facts: list[AuditFact] = Field(default_factory=list, description="抽取到的事实清单")
    notes: list[str] = Field(default_factory=list, description="不确定项或需人工复核点")


_FACT_PROMPT = (
    "你是审计文档信息抽取助手。请阅读给定文档文本，抽取**可核验的审计事实**"
    "（金额、日期、当事人/单位名称、标的或事项、关键条款），并判断文档类型。"
    "只抽取原文中确实存在的信息，不得推测或补全；无把握的内容放入 notes。"
    "若原文含「### 第 N 页」分页标记，请在 fact.page 填写该页码；没有分页标记时保持 null（不要填 0）。"
    "严格输出 JSON，字段：document_type / summary / facts（每项含 fact_type/value/context/confidence/page）/ notes。"
)


def extract_facts(
    text: str,
    *,
    client: Any = None,
    max_chars: int = 12000,
) -> FactExtraction:
    """从文本抽结构化事实（LLM）。

    MOCK 模式按既有约定返回带 ``[MOCK MODE]`` 标记的占位结果（结构合法、内容不可采信），
    调用方可据 ``notes`` 中的标记识别。文本超长时截断到 ``max_chars`` 并记入 ``notes``。
    """
    if client is None:
        from workbench.agents.llm import build_llm_client

        client = build_llm_client()

    notes_prefix: list[str] = []
    payload = text
    if len(text) > max_chars:
        payload = text[:max_chars]
        notes_prefix.append(f"文本超过 {max_chars} 字符，已截断（仅分析前 {max_chars} 字符）。")

    result = client.chat_json(
        [
            {"role": "system", "content": _FACT_PROMPT},
            {"role": "user", "content": payload},
        ],
        schema=FactExtraction,
    )
    if isinstance(result, FactExtraction):
        result.notes = notes_prefix + list(result.notes)
        return result
    # MOCK 且 schema 构造失败时的兜底（结构存在、内容标记为占位）
    from workbench.agents.llm import MOCK_TAG

    return FactExtraction(notes=notes_prefix + [f"{MOCK_TAG} 未返回结构化结果"])


def extract_facts_from_document(
    path: str | Path,
    *,
    client: Any = None,
    ocr_prompt: str = DEFAULT_OCR_PROMPT,
) -> dict[str, Any]:
    """先摄取文档、再抽事实，返回 ``{"extract":..., "facts":...}``（均为可序列化 dict）。"""
    doc = ingest_document(path, client=client, ocr_prompt=ocr_prompt)
    facts = extract_facts(doc.text, client=client)
    return {"extract": doc.to_dict(), "facts": json.loads(facts.model_dump_json())}
