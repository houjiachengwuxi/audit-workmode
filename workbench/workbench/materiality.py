# -*- coding: utf-8 -*-
"""重要性配置（M3）：由审计师手工确认的 PM / TE / 明显微小阈值。

设计约束（全部为硬约束）
------------------------
1. **账套只读**：基准值只从 ``TrialBalance`` 经
   :func:`workbench.engine.workpaper_report.build_audit_summary_sheet` 读取；
   配置只落 ``03_workbench/输出/重要性/<账套指纹>.json``。
2. **不自动采用建议值**：:func:`payload` 只返回基准与 TE 建议，**绝不落库**；
   只有 :func:`confirm` 在审计师显式提交后写文件。
3. **明显微小阈值不设默认**：缺失即报错（对齐 ``assurance`` 的既有约定）。
4. **复用既有校验**：阶梯校验走 :func:`assurance.validate_materiality_ladder`，
   TE 建议走 :func:`assurance.suggested_te`，不重写比例与区间规则。

诚实边界：本模块不做金额判断，只做「基准展示 + 建议 + 确认留痕 + 门禁状态」。
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from workbench.assurance import (
    TE_RATIO_BY_COMPLEXITY,
    suggested_te,
    validate_materiality_ladder,
)

__all__ = [
    "MaterialityError",
    "MaterialityConfig",
    "MaterialityStore",
    "DEFAULT_MATERIALITY_ROOT",
    "UNCONFIRMED_REASON",
    "benchmarks",
    "suggest",
    "payload",
    "confirm",
    "gate",
    "store_for",
]

#: 默认存储根：``03_workbench/输出/重要性``（可用 WORKBENCH_OUT_DIR 隔离）
from workbench.paths import out_dir

DEFAULT_MATERIALITY_ROOT: Path = out_dir("重要性")

#: 未确认时的门禁原因（界面与 API 共用同一口径，避免各处另写文案）
UNCONFIRMED_REASON = (
    "重要性（PM/TE/明显微小）未由审计师确认，不得进入正式执行与形成审定数"
)

#: 基准取数口径（写入每条基准的 ``source``，供界面显示来源）
BENCHMARK_SOURCE = "TrialBalance.期末未审"


class MaterialityError(ValueError):
    """重要性配置不合法（HTTP 层映射为 400，不静默降级）。"""


# --------------------------------------------------------------------------- #
# 一、配置模型
# --------------------------------------------------------------------------- #
def _to_number(value: Any, label: str) -> float:
    """把输入转成有限浮点数；缺失/非数值/NaN/Inf 一律报错（不替换成 0）。"""
    if value is None or isinstance(value, bool):
        raise MaterialityError(f"{label}必须为数值")
    if isinstance(value, str) and not value.strip():
        raise MaterialityError(f"{label}必须为数值")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise MaterialityError(f"{label}必须为数值：{value!r}") from None
    if not math.isfinite(number):
        raise MaterialityError(f"{label}必须为有限数值：{value!r}")
    return number


@dataclass
class MaterialityConfig:
    """已由审计师确认的重要性阶梯（JSON 可序列化）。

    ``trivial_threshold`` 必须显式给出（白皮书冲突 C02：不设默认值）；
    构造时即调用 :func:`assurance.validate_materiality_ladder`，
    保证 ``0 < 明显微小 < TE < PM``。
    """

    pm: float
    te: float
    trivial_threshold: float
    complexity_tier: str
    confirmed_by: str
    confirmed_at: str
    basis: str = ""

    def __post_init__(self) -> None:
        self.pm = _to_number(self.pm, "财务报表整体重要性 PM ")
        self.te = _to_number(self.te, "实际执行重要性 TE ")
        if self.trivial_threshold is None or (
            isinstance(self.trivial_threshold, str) and not self.trivial_threshold.strip()
        ):
            raise MaterialityError("明显微小阈值须由审计师确认，不设默认值")
        self.trivial_threshold = _to_number(
            self.trivial_threshold, "明显微小阈值 "
        )
        self.complexity_tier = str(self.complexity_tier or "").strip()
        self.confirmed_by = str(self.confirmed_by or "").strip()
        self.confirmed_at = str(self.confirmed_at or "").strip()
        self.basis = str(self.basis or "").strip()

        if self.complexity_tier not in TE_RATIO_BY_COMPLEXITY:
            raise MaterialityError(
                f"未知企业复杂度等级：{self.complexity_tier or '未填写'}"
                f"（允许：{'/'.join(TE_RATIO_BY_COMPLEXITY)}）"
            )
        if not self.confirmed_by:
            raise MaterialityError("请写明确认人（审计师）")
        if not self.confirmed_at:
            raise MaterialityError("确认时间不能为空")
        # 阶梯校验**复用** assurance 的既有实现，不在本模块重写区间规则；
        # 统一转为本模块的 MaterialityError，便于 API 层稳定映射 400
        try:
            validate_materiality_ladder(
                pm=self.pm,
                te=self.te,
                trivial_threshold=self.trivial_threshold,
            )
        except ValueError as exc:
            raise MaterialityError(str(exc)) from None

    def as_dict(self) -> dict[str, Any]:
        """导出为 JSON 结构（键名与 API 契约一致）。"""
        return {
            "pm": self.pm,
            "te": self.te,
            "trivial_threshold": self.trivial_threshold,
            "complexity_tier": self.complexity_tier,
            "confirmed_by": self.confirmed_by,
            "confirmed_at": self.confirmed_at,
            "basis": self.basis,
        }

    @classmethod
    def from_mapping(cls, data: Any) -> "MaterialityConfig":
        """由 dict 构造（读文件用）；缺字段/类型不符抛 :class:`MaterialityError`。"""
        if not isinstance(data, dict):
            raise MaterialityError("重要性配置必须是 JSON 对象")
        trivial = (
            data.get("trivial_threshold")
            if "trivial_threshold" in data
            else data.get("trivial")
        )
        return cls(
            pm=data.get("pm"),
            te=data.get("te"),
            trivial_threshold=trivial,
            complexity_tier=data.get("complexity_tier"),
            confirmed_by=data.get("confirmed_by"),
            confirmed_at=data.get("confirmed_at"),
            basis=data.get("basis") or "",
        )


# --------------------------------------------------------------------------- #
# 二、存储（只写 输出/重要性，原子替换）
# --------------------------------------------------------------------------- #
class MaterialityStore:
    """按账套指纹存取重要性配置（``<root>/<fingerprint>.json``）。

    - ``load()``：文件缺失/损坏/结构不符一律返回 ``None``，**不抛异常**，
      以免界面因一份坏文件完全不可用；
    - ``save()``：先写 ``.tmp`` 再 ``replace``，避免中断留下半截 JSON。
    """

    def __init__(
        self,
        root: str | Path = DEFAULT_MATERIALITY_ROOT,
        fingerprint: str = "",
    ) -> None:
        self.root = Path(root)
        name = Path(str(fingerprint or "")).name or "未命名账套"
        self.fingerprint = name
        self.path = self.root / f"{self.fingerprint}.json"

    def load(self) -> Optional[MaterialityConfig]:
        """读取已确认配置；缺失/损坏 → ``None``（不抛）。"""
        if not self.path.is_file():
            return None
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return MaterialityConfig.from_mapping(data)
        except (OSError, ValueError, TypeError, KeyError):
            return None

    def save(self, config: MaterialityConfig) -> Path:
        """原子写入配置，返回落盘路径。"""
        if not isinstance(config, MaterialityConfig):
            raise MaterialityError("save() 需要 MaterialityConfig 实例")
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps(config.as_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(tmp, self.path)
        return self.path


def store_for(ledger: Any, root: Optional[str | Path] = None) -> MaterialityStore:
    """按账套来源生成存储（复用 ``workpaper_editor.account_fingerprint``）。"""
    from workbench.engine.workpaper_editor import account_fingerprint

    source = str(getattr(ledger, "source", "") or "")
    return MaterialityStore(
        root if root is not None else DEFAULT_MATERIALITY_ROOT,
        account_fingerprint(source),
    )


# --------------------------------------------------------------------------- #
# 三、基准（只展示，不臆造）
# --------------------------------------------------------------------------- #
def _finite(value: Any) -> Optional[float]:
    """单元格值 -> 有限浮点数；None/NaN/非数值返回 ``None``（不填 0）。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def benchmarks(ledger: Any, system: Optional[str] = None) -> list[dict[str, Any]]:
    """从报表项目级审定表取基准（``期末未审``）。

    ``system``：可选会计制度名或声明式报表模板文件路径，透传给
    :func:`workbench.engine.workpaper_report.build_audit_summary_sheet` —— 模板合成的
    报表口径（本账套的 SAP 式自定义科目码必须显式传，不能依赖自动识别，否则会把
    营业成本 5001* 当营业收入）。缺省 ``None`` 保持原行为（自动识别）。

    匹配规则（按名称，**不臆造**；取不到即跳过，不填 0）：

    - ``资产总计``（精确）；
    - ``负债合计``（精确）；
    - 含「营业收入」且以 ``一、`` 开头者优先，否则取首个含「营业收入」者；
    - 含「利润总额」（首个）。
    """
    from workbench.engine.workpaper_report import build_audit_summary_sheet

    frame = build_audit_summary_sheet(ledger, system=system)
    if frame is None or len(frame) == 0:
        return []

    rows: list[tuple[str, Optional[float], Optional[float]]] = []
    for _, row in frame.iterrows():
        name = str(row.get("报表项目") or "").strip()
        if name:
            rows.append(
                (name, _finite(row.get("期末未审")), _finite(row.get("期初未审")))
            )

    picked: list[dict[str, Any]] = []
    used: set[str] = set()

    def take(name: str) -> None:
        if not name or name in used:
            return
        for row_name, value, opening in rows:
            if row_name != name:
                continue
            used.add(name)
            if value is not None:  # 取不到则跳过（不填 0）
                # 利润表行（营业收入/利润总额）无期初数（QC=NaN），QM 是本期发生额不是
                # 期末余额；来源按行标注，不把本期发生额写成「期末未审」。
                source = (
                    BENCHMARK_SOURCE if opening is not None
                    else "TrialBalance.本期发生额（QM）"
                )
                picked.append({"name": name, "value": value, "source": source})
            return

    take("资产总计")
    take("负债合计")

    income_names = [name for name, _value, _opening in rows if "营业收入" in name]
    if income_names:
        preferred = next(
            (name for name in income_names if name.startswith("一、")), income_names[0]
        )
        take(preferred)

    profit_names = [name for name, _value, _opening in rows if "利润总额" in name]
    if profit_names:
        take(profit_names[0])

    return picked


# --------------------------------------------------------------------------- #
# 四、建议值（纯查询）
# --------------------------------------------------------------------------- #
def suggest(pm: float, tier: str) -> float:
    """按复杂度给出 TE 建议（复用 ``assurance.suggested_te``，纯查询不落库）。"""
    return float(suggested_te(float(pm), str(tier or "").strip()))


# --------------------------------------------------------------------------- #
# 五、门禁与响应负载
# --------------------------------------------------------------------------- #
def _gate_of(config: Optional[MaterialityConfig]) -> dict[str, Any]:
    """由配置推导门禁：未确认即关闭正式执行，并给出原因。"""
    if config is None:
        return {"formal_execution_allowed": False, "reason": UNCONFIRMED_REASON}
    return {"formal_execution_allowed": True, "reason": ""}


def gate(ledger: Any, *, store: Optional[MaterialityStore] = None) -> dict[str, Any]:
    """返回 ``{formal_execution_allowed, reason}``（未确认即禁止正式执行）。"""
    resolved = store or store_for(ledger)
    return _gate_of(resolved.load())


def _build_payload(
    ledger: Any,
    store: MaterialityStore,
    pm: Optional[float] = None,
    tier: Optional[str] = None,
    system: Optional[str] = None,
) -> dict[str, Any]:
    """组装 API 响应：已确认配置 + 门禁 + 基准 + 各档比例 + 建议值。"""
    config = store.load()
    bench = benchmarks(ledger, system=system)

    te_suggestion: Optional[float] = None
    if pm is not None and tier is not None:
        te_suggestion = suggest(pm, tier)

    basis_pm: Optional[float] = next(
        (item["value"] for item in bench if "营业收入" in item["name"]), None
    )

    return {
        "confirmed": config is not None,
        "config": config.as_dict() if config is not None else None,
        "gate": _gate_of(config),
        "benchmarks": bench,
        "tiers": dict(TE_RATIO_BY_COMPLEXITY),
        "suggested": {"te": te_suggestion, "basis_pm": basis_pm},
    }


def payload(
    ledger: Any,
    pm: Optional[float] = None,
    tier: Optional[str] = None,
    *,
    store: Optional[MaterialityStore] = None,
    system: Optional[str] = None,
) -> dict[str, Any]:
    """返回重要性面板负载（**只读**：不写库、不改 ``confirmed``）。

    ``system`` 透传到 :func:`benchmarks`（模板口径，缺省自动识别）。
    """
    return _build_payload(
        ledger, store or store_for(ledger), pm=pm, tier=tier, system=system
    )


# --------------------------------------------------------------------------- #
# 六、确认（唯一写入入口）
# --------------------------------------------------------------------------- #
def confirm(
    ledger: Any,
    payload_data: dict[str, Any],
    *,
    store: Optional[MaterialityStore] = None,
    system: Optional[str] = None,
) -> dict[str, Any]:
    """审计师显式确认重要性并落盘，返回确认后的负载。

    校验顺序：确认人 → 明显微小阈值 → 数值/阶梯（复用 ``assurance``）。
    任一不通过抛 :class:`MaterialityError`（HTTP 400）。
    """
    if not isinstance(payload_data, dict):
        raise MaterialityError("请求体必须是 JSON 对象")

    confirmed_by = str(payload_data.get("confirmed_by") or "").strip()
    if not confirmed_by:
        raise MaterialityError("请写明确认人（审计师）")

    trivial = (
        payload_data.get("trivial")
        if "trivial" in payload_data
        else payload_data.get("trivial_threshold")
    )
    if trivial is None or (isinstance(trivial, str) and not trivial.strip()):
        raise MaterialityError("明显微小阈值须由审计师确认，不设默认值")

    config = MaterialityConfig(
        pm=payload_data.get("pm"),
        te=payload_data.get("te"),
        trivial_threshold=trivial,
        complexity_tier=payload_data.get("complexity_tier"),
        confirmed_by=confirmed_by,
        confirmed_at=datetime.now().strftime("%Y-%m-%d %H:%M"),
        basis=payload_data.get("basis") or "",
    )

    resolved = store or store_for(ledger)
    resolved.save(config)
    return _build_payload(ledger, resolved, system=system)
