# -*- coding: utf-8 -*-
"""节点运行时辅助（Task 7.2 支撑件）。

职责：
1. **引擎对象模块级缓存**：``LedgerData`` / ``LedgerView`` 等不可序列化对象按
   ``source_path`` 缓存，节点按需取用，**绝不写入 State**（checkpoint 要求 JSON）。
2. **LLM 客户端单例**：无密钥时自动 MOCK（见 ``workbench.agents.llm``）。
3. **序列化与结构化辅助**：把引擎返回值（pydantic / dataclass / 任意对象）规整为
   JSON 可序列化的纯 dict；把 LLM 的 mock 占位替换为确定性基线。
4. **差异判定小工具**：finding 标识、是否阻断级、是否需要人工确认。
"""

from __future__ import annotations

import dataclasses
import json
import logging
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Optional

from workbench.agents.llm import LLMClient, MOCK_TAG, build_llm_client
from workbench.data.loader import detect_input_kind, load_auto
from workbench.data.models import LedgerData
from workbench.engine.ledger import LedgerView

logger = logging.getLogger(__name__)

# 规则资产目录（workbench/rules）：runtime.py -> nodes -> graph -> workbench
RULES_DIR: Path = Path(__file__).resolve().parents[2] / "rules"

# 模块级缓存：不可序列化的引擎对象（不入 State）
_ledger_cache: dict[str, LedgerData] = {}
_view_cache: dict[str, LedgerView] = {}
_llm_singleton: Optional[LLMClient] = None


def reset_runtime_cache() -> None:
    """清空引擎与 LLM 缓存（测试隔离用）。"""
    global _llm_singleton
    _ledger_cache.clear()
    _view_cache.clear()
    _llm_singleton = None


# ---------------------------------------------------------------------------
# 账套与视图
# ---------------------------------------------------------------------------
def is_dataset_dir(source_path: str) -> bool:
    """``source_path`` 是否为**目录**形态输入（紧凑 JSONL 数据集或国标 XML 接口账目录）。

    仅为**元信息展示**保留；真正的形态判定请用 :func:`input_kind`。
    """
    return Path(source_path).is_dir()


def input_kind(source_path: str) -> str:
    """识别输入形态（``jsonl`` / ``gbxml`` / ``eadt`` / ``ecpa`` / ``xlsx``）。

    无法识别（路径不存在 / 扩展名不受支持）时返回 ``"unknown"``——**不抛异常**，
    以便元信息摘要始终可产出，具体错误留给 :func:`load_ledger` 抛出。
    """
    try:
        return detect_input_kind(source_path)
    except Exception:  # noqa: BLE001 - 仅用于元信息展示，不吞掉真正的加载错误
        return "unknown"


def _cache_key(source_path: str, snapshot: Any = None) -> str:
    """缓存键：有快照时按 ``snapshot.cache_key`` 隔离，否则沿用旧的 ``source_path``。"""
    return snapshot.cache_key if snapshot is not None else source_path


def load_ledger(source_path: str, snapshot: Any = None) -> LedgerData:
    """按 ``source_path`` 加载账套（**统一入口**，带缓存）。

    经 ``load_auto`` 按形态分派——紧凑 JSONL 目录 / 国标 XML 接口账目录 / ``.eadt`` /
    ``.ecpa`` / ``.xlsx`` **全部走同一条路径**。

    历史缺陷（本轮修复）：原实现只认"目录 = JSONL、文件 = ``.eadt``"，导致
    ``.ecpa`` 被按底稿库表名读取（报"找不到输入表 AccountCode"）、``.xlsx`` 被交给 ACE
    读取（报"不可识别的数据库格式"）——即**新入口从未接入编排层**。改为统一入口后，
    工作流对所有账套形态一致可用。
    """
    key = _cache_key(source_path, snapshot)
    if key not in _ledger_cache:
        ledger = load_auto(source_path)
        # 客户最新凭证清单：账套同目录自动发现并挂到 extras（找不到不影响加载），
        # 供 LEDGER-FRESHNESS-01 做「账套是否落后于客户补录」的判定。
        from workbench.engine.recon.freshness import attach_customer_vouchers

        attach_customer_vouchers(ledger)
        _ledger_cache[key] = ledger
    return _ledger_cache[key]


def get_view(source_path: str, snapshot: Any = None) -> LedgerView:
    """取（并缓存） ``LedgerView``（ZZ 语义总账视图）。"""
    key = _cache_key(source_path, snapshot)
    if key not in _view_cache:
        ledger = (load_ledger(source_path) if snapshot is None
                  else load_ledger(source_path, snapshot=snapshot))
        _view_cache[key] = LedgerView.from_ledger(ledger)
    return _view_cache[key]


def get_llm() -> LLMClient:
    """返回进程级 LLM 客户端单例（无密钥自动 MOCK）。"""
    global _llm_singleton
    if _llm_singleton is None:
        _llm_singleton = build_llm_client()
    return _llm_singleton


def reset_llm() -> None:
    """配置变更后丢弃旧客户端，使下一轮工作流使用新密钥 / 模型。"""
    global _llm_singleton
    _llm_singleton = None


# ---------------------------------------------------------------------------
# 序列化辅助（引擎对象 -> JSON 可序列化纯结构）
# ---------------------------------------------------------------------------
def to_plain(value: Any) -> Any:
    """把任意对象规整为 JSON 可序列化的纯结构（dict / list / 标量）。

    支持 dict / list / 标量 / pydantic ``model_dump`` / dataclass / ``as_dict()`` /
    ``__dict__``；datetime/Decimal 转为字符串/浮点；不可识别者转 ``str``。
    """
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): to_plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [to_plain(v) for v in value]
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        try:
            return to_plain(model_dump())
        except Exception:  # pragma: no cover - 防御性
            pass
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        try:
            return to_plain(dataclasses.asdict(value))
        except Exception:  # pragma: no cover - 防御性
            pass
    as_dict = getattr(value, "as_dict", None)
    if callable(as_dict):
        try:
            return to_plain(as_dict())
        except Exception:  # pragma: no cover - 防御性
            pass
    if hasattr(value, "__dict__"):
        return to_plain({k: v for k, v in vars(value).items() if not k.startswith("_")})
    return str(value)


def is_json_serializable(value: Any) -> bool:
    """值是否可 ``json.dumps``（用于自检 State 可 checkpoint）。"""
    try:
        json.dumps(value, ensure_ascii=False)
        return True
    except (TypeError, ValueError):
        return False


# ---------------------------------------------------------------------------
# LLM 结构化调用（mock 占位 -> 确定性基线）
# ---------------------------------------------------------------------------
def llm_structured(
    llm: LLMClient,
    messages: list[dict[str, str]],
    *,
    schema: Optional[type] = None,
    default: Optional[Callable[[], dict[str, Any]]] = None,
) -> dict[str, Any]:
    """调用 LLM 的 JSON 模式并规整为 dict。

    - MOCK 模式（无密钥 / 端点不可达）：直接返回 ``default()`` 的确定性基线，
      **绝不把 mock 占位冒充真实推理**（返回体带 ``is_mock=True`` 标记）。
    - 真实模式：解析失败时回退 ``default()``；无 default 时返回空 dict。
    """
    if llm.is_mock:
        return _with_mock_tag(default() if default else {})
    try:
        parsed = llm.chat_json(messages, schema=schema)
    except Exception as exc:  # 网络/解析异常 -> 回退基线
        logger.warning("[LLM] 结构化调用失败，回退确定性基线：%s", exc)
        return _with_mock_tag(default() if default else {})
    payload = to_plain(parsed)
    if not isinstance(payload, dict):
        return _with_mock_tag(default() if default else {})
    if payload.get("_mock") or (MOCK_TAG in json.dumps(payload, ensure_ascii=False)):
        return _with_mock_tag(default() if default else {})
    return payload


def _with_mock_tag(payload: dict[str, Any]) -> dict[str, Any]:
    """给确定性基线打上 ``is_mock`` 标记（明确"未调用真实 LLM"）。"""
    out = dict(payload or {})
    out.setdefault("is_mock", True)
    return out


def gate_llm_output(
    node_name: str,
    payload: Any,
    *,
    context: Optional[dict[str, Any]] = None,
    fallback: Optional[Callable[[], dict[str, Any]]] = None,
) -> tuple[Any, list[dict[str, Any]], Any]:
    """对 LLM 节点产物执行**铁律后置闸门**。

    - 无违规：原样返回 ``(payload, [], report)``；
    - 有违规且给了 ``fallback``：返回 ``(fallback(), violations, report)``——
      **违规产物不得流入下游**（宁可回退确定性基线，也不放行编造内容）；
    - 有违规但无 ``fallback``：返回违规一并交由调用方决定（如复核文本仅留痕）。

    ``context`` 只放**显式信号**（findings / confidence / evidence_level 等），
    不臆造缺失键，避免对历史上下文误报。
    """
    from workbench.agents.constraints import check_node_output

    report = check_node_output(node_name, dict(context or {}), output=payload)
    violations = [item.as_dict() for item in report.violations]
    if report.ok:
        return payload, [], report
    logger.warning(
        "[铁律闸门] %s 命中 %d 条违规：%s",
        node_name,
        len(violations),
        "、".join(item.get("rule_id", "") for item in violations),
    )
    if fallback is not None:
        return fallback(), violations, report
    return payload, violations, report


# ---------------------------------------------------------------------------
# 差异判定小工具
# ---------------------------------------------------------------------------
def finding_id(finding: dict[str, Any], index: int) -> str:
    """finding 稳定标识：优先 ``finding_id`` / ``rule_id``，否则按序号。"""
    for key in ("finding_id", "rule_id", "id", "code"):
        value = finding.get(key)
        if value:
            return str(value)
    return f"F{index:03d}"


def is_blocking(finding: dict[str, Any]) -> bool:
    """是否阻断级差异（severity=stop 或显式 blocked）。"""
    if not isinstance(finding, dict):
        return False
    return finding.get("blocked") is True or str(finding.get("severity", "")).lower() == "stop"


def needs_human(finding: dict[str, Any], attribution: Optional[dict[str, Any]] = None) -> bool:
    """finding 是否需要人工确认（未归因 / 归因置信低 / 归因显式要求人工）。"""
    if not isinstance(finding, dict):
        return False
    if finding.get("resolved") is True or finding.get("explained") is True:
        return False
    attr = attribution if attribution is not None else (finding.get("attribution") or {})
    if not attr:
        return True
    return bool(attr.get("requires_human"))


def merge_unique(
    previous: Optional[list[Any]], new_items: Optional[list[Any]], key: Callable[[Any], str]
) -> list[Any]:
    """把 ``new_items`` 合并进 ``previous``，按 ``key`` 去重（保持顺序）。"""
    out: list[Any] = list(previous or [])
    seen = {key(item) for item in out}
    for item in new_items or []:
        k = key(item)
        if k in seen:
            continue
        seen.add(k)
        out.append(item)
    return out
