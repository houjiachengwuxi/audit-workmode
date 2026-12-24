# -*- coding: utf-8 -*-
"""取数留痕（provenance）：记录"这份账套数据是怎么来的"。

审计准则要求说明**电子数据的获取与处理过程**。本模块把导入链路中各环节已经掌握的
事实收敛为一份可序列化字典，写入导入报告：

* 源文件路径与识别形态（``detect_input_kind``）；
* 读取器标识与厂商识别结果；
* ``SHCZ.DEF`` / ``SHCT.txt`` 接口声明中的单位、年度、行业、版本、科目结构；
* ``.eDat`` 容器的成员数与加密成员数（只清点，不解密）；
* 自动降级（加密 ``.eDat`` → 同名可读副本）的来龙去脉。

**取不到就缺省，不编造**：任何键在当前账套中无证据时直接不出现，绝不用默认值填充。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Optional

from workbench.data.models import LedgerData

logger = logging.getLogger(__name__)

__all__ = ["build_provenance", "PROVENANCE_NOTES_KEY", "provenance_notes_frame"]

#: ``ledger.extras`` 中承载"降级/补记"事实的键（单行两列表：键 / 值）
PROVENANCE_NOTES_KEY = "provenance_notes"


def _first_row(ledger: LedgerData, key: str) -> dict[str, Any]:
    """取 ``extras[key]`` 的首行（DataFrame 或 dict 均可），无则空字典。"""
    extras = getattr(ledger, "extras", None) or {}
    frame = extras.get(key)
    if frame is None:
        return {}
    try:
        if len(frame) == 0:
            return {}
        record = frame.iloc[0].to_dict()
    except Exception:  # pragma: no cover - 防御性：extras 不是 DataFrame
        return {}
    return {str(k): v for k, v in record.items()}


def _text(value: Any) -> str:
    """把接口声明中的值转为去空白字符串；空值返回空串（调用方据此省略键）。"""
    if value is None:
        return ""
    text = str(value).strip()
    return "" if text.lower() in ("nan", "none") else text


def _detect_kind(source: Path) -> str:
    """尽力识别输入形态；识别不出返回空串（不因留痕而让导入失败）。"""
    try:
        from workbench.data.loader import detect_input_kind

        return detect_input_kind(source)
    except Exception as exc:  # 加密容器/未知格式都可能抛，留痕不应阻断主流程
        logger.debug("[留痕] 形态识别未果（%s）：%s", source, exc)
        return ""


def build_provenance(source: str | Path,
                     ledger: LedgerData,
                     reader: str,
                     vendor: Optional[str] = None) -> dict:
    """构建取数留痕字典。

    :param source: 用户传入的原始路径
    :param ledger: 已读取的账套（用其 ``extras`` 提取接口声明）
    :param reader: 读取器标识（如 ``EdatReader(SH2.1/ZIP)``）
    :param vendor: 厂商接口显示名（未识别则 ``None``）
    :returns: 可直接 ``json.dumps`` 的字典；无证据的键不出现
    """
    path = Path(source)
    data: dict[str, Any] = {
        "source_path": str(path),
        "reader": reader,
        "loaded_summary": dict(ledger.summary()),
    }

    kind = _detect_kind(path)
    if kind:
        data["source_kind"] = kind
    if vendor:
        data["vendor"] = str(vendor)

    # SH2.1 接口声明（散装目录与 .eDat 解包后共用同一份 notes）
    std = _first_row(ledger, "ecpa_std_notes")
    for key, label in (
        ("unit_name", "interface_unit"),
        ("account_year", "interface_year"),
        ("industry", "interface_industry"),
        ("interface_version", "interface_version"),
    ):
        value = _text(std.get(key))
        if value:
            data[label] = value
    levels = std.get("code_levels")
    if levels is not None:
        try:
            iterable = list(levels)
        except TypeError:
            iterable = []
        if iterable:
            data["account_levels"] = ",".join(str(int(x)) for x in iterable)

    # .eDat 容器事实（成员数/加密成员数）
    edat = _first_row(ledger, "ecpa_edat_notes")
    for key, label in (("members", "edat_members"),
                       ("encrypted_members", "edat_encrypted_members")):
        value = edat.get(key)
        if value is not None and _text(value):
            data[label] = int(value)

    # 降级/补记事实（由 loader / vendor 在发生自动降级时写入）
    notes = _first_row(ledger, PROVENANCE_NOTES_KEY)
    for key in ("fallback_from", "fallback_reason"):
        value = _text(notes.get(key))
        if value:
            data[key] = value
    if data.get("fallback_from"):
        data["fallback_used"] = True

    return data


def provenance_notes_frame(fallback_from: str, reason: str):
    """构造 ``extras[PROVENANCE_NOTES_KEY]`` 所用的小表（键 / 值）。

    单行数据以"键"作列、值作行，便于与 ``ecpa_std_notes`` 等口径说明并排阅读。
    """
    import pandas as pd

    return pd.DataFrame([{"fallback_from": fallback_from, "fallback_reason": reason}])
