"""项目设置（审计基准日 + 会计制度）与**底稿模板调取**。

业务要求
--------
新建项目时，由审计人员确定：

1. **审计基准日**（资产负债表日，通常为 12-31）；
2. **企业执行的会计制度**：企业会计准则 / 小企业会计准则 / 企业会计制度
   （企业会计准则还需选择报表格式版本）。

确定后系统按该组合调取对应套件的**科目底稿母版**（审定表/明细表/凭证抽查/函证/
程序表等），作为该项目“从零生成底稿”的母版来源。

数据来源
--------
套件母版由 :mod:`workbench.engine.wp_suites` 从安装库 ``*底稿1.zip`` 摄取，
注册表在 ``workbench/rules/wp_library/suite_registry.json``（10 个套件、629 个母版）。
同一制度在 ★2017★ 与 ★2020★ 两套模板里都有，取较新的 ★2020★。

存储与只读约束
--------------
设置写入 ``03_workbench/输出/项目设置/<账套指纹>.json``（账套外），
不修改账套；同一账套多次保存为覆盖写（原子替换）。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

from workbench.paths import out_dir

__all__ = [
    "STANDARDS",
    "ProjectProfileError",
    "catalog",
    "load_profile",
    "profile_payload",
    "resolve_template",
    "save_profile",
]

#: 设置存储根：``03_workbench/输出/项目设置``（可用 WORKBENCH_OUT_DIR 隔离）
DEFAULT_PROFILE_ROOT: Path = out_dir("项目设置")

#: 套件注册表（wp_suites 产物）
SUITE_REGISTRY = Path(__file__).resolve().parent / "rules" / "wp_library" / "suite_registry.json"

#: 可选的会计制度与报表格式版本（``archive`` 对应安装库 ``*底稿1.zip``）
STANDARDS: tuple[dict[str, Any], ...] = (
    {
        "key": "企业会计准则",
        "label": "企业会计准则",
        "note": "大中型企业/上市公司；需按企业实际执行的报表格式选择版本",
        "variants": (
            {
                "key": "cas_2018_unexecuted",
                "label": "2018 报表格式（未执行新准则）",
                "archive": "企业准则2018（未执行）底稿1.zip",
            },
            {
                "key": "cas_2017",
                "label": "2017 修订版",
                "archive": "企业准则2017底稿1.zip",
            },
            {
                "key": "cas_2006",
                "label": "2006 版",
                "archive": "企业准则底稿1.zip",
            },
        ),
    },
    {
        "key": "小企业会计准则",
        "label": "小企业会计准则",
        "note": "符合《小企业会计准则》适用范围的企业",
        "variants": (
            {
                "key": "small_2013",
                "label": "小企业会计准则（2013）",
                "archive": "小企业准则底稿1.zip",
            },
        ),
    },
    {
        "key": "企业会计制度",
        "label": "企业会计制度",
        "note": "执行《企业会计制度》（2001）的企业",
        "variants": (
            {
                "key": "system_2001",
                "label": "企业会计制度（2001）",
                "archive": "企业制度底稿1.zip",
            },
        ),
    },
)

#: 套件覆盖类型 → 中文
_KIND_LABELS = {
    "audit": "审定表",
    "detail": "明细表",
    "voucher_test": "凭证抽查",
    "confirmation": "函证",
    "program": "程序表",
    "procedure": "程序表",
    "note_table": "附注表",
    "analysis_program": "分析程序",
    "measurement": "测算表",
    "inspection": "检查表",
    "review": "复核表",
    "trial_balance": "试算平衡表",
    "misstatement_summary": "错报汇总",
    "classification_table": "分类表",
    "disclosure_table": "披露表",
    "report_template": "报告模板",
    "index_sheet": "索引表",
    "related_party": "关联方",
}


class ProjectProfileError(ValueError):
    """项目设置不合法（HTTP 层映射为 400，不静默降级）。"""


@dataclass
class ProjectProfile:
    """已由审计人员确认的项目设置（JSON 可序列化）。"""

    period_end: str
    standard: str
    variant: str
    confirmed_by: str
    confirmed_at: str = ""
    note: str = ""
    template: dict[str, Any] = field(default_factory=dict)

    @property
    def period_start(self) -> str:
        year = self.period_end[:4]
        return f"{year}-01-01"

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema": "project-profile/1",
            "period_start": self.period_start,
            "period_end": self.period_end,
            "standard": self.standard,
            "variant": self.variant,
            "confirmed_by": self.confirmed_by,
            "confirmed_at": self.confirmed_at,
            "note": self.note,
            "template": self.template,
        }


# --------------------------------------------------------------------------- #
# 套件母版目录
# --------------------------------------------------------------------------- #
def _registry() -> dict[str, Any]:
    if not SUITE_REGISTRY.is_file():
        return {"entries": []}
    try:
        data = json.loads(SUITE_REGISTRY.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"entries": []}
    return data if isinstance(data, dict) else {"entries": []}


def _suite_rank(suite: str) -> int:
    """较新套件优先（★2020★ > ★2017★ > 其他）。"""
    if "2020" in suite:
        return 0
    if "2017" in suite:
        return 1
    return 2


def _master_names(asset: str) -> list[str]:
    """读取套件 ``masters.json``，返回母版名称清单（供界面展示“将调取哪些底稿”）。"""
    if not asset:
        return []
    path = SUITE_REGISTRY.parent / asset
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    items = data.get("masters") if isinstance(data, dict) else None
    names: list[str] = []
    for item in items or []:
        if isinstance(item, dict):
            name = str(item.get("name") or item.get("id") or "").strip()
            if name:
                names.append(name)
    return names


def resolve_template(archive: str) -> dict[str, Any] | None:
    """按安装库包名解析出**实际可用的套件母版**（取最新套件）。"""
    if not archive:
        return None
    entries = [item for item in _registry().get("entries") or []
               if str(item.get("archive")) == archive and item.get("status") == "ok"]
    if not entries:
        return None
    entries.sort(key=lambda item: _suite_rank(str(item.get("suite") or "")))
    best = entries[0]
    coverage = {key: value for key, value in (best.get("coverage") or {}).items()
                if key != "count" and isinstance(value, int)}
    kinds = [
        {"kind": key, "label": _KIND_LABELS.get(key, key), "count": value}
        for key, value in sorted(coverage.items(), key=lambda pair: -pair[1])
    ]
    return {
        "suite": best.get("suite"),
        "archive": best.get("archive"),
        "masters": int(best.get("master_count") or 0),
        "kinds": kinds,
        "asset": best.get("asset"),
        "master_names": _master_names(str(best.get("asset") or "")),
        "alternatives": [
            {"suite": item.get("suite"), "masters": int(item.get("master_count") or 0)}
            for item in entries[1:]
        ],
    }


def _standard_of(key: str) -> dict[str, Any] | None:
    for item in STANDARDS:
        if item["key"] == key:
            return item
    return None


def _variant_of(standard: dict[str, Any], key: str) -> dict[str, Any] | None:
    for item in standard.get("variants") or ():
        if item["key"] == key:
            return item
    return None


def catalog() -> list[dict[str, Any]]:
    """制度 → 版本 → 实际模板套件（供界面下拉与“将调取 N 张母版”提示）。"""
    items: list[dict[str, Any]] = []
    for standard in STANDARDS:
        variants = []
        for variant in standard["variants"]:
            template = resolve_template(variant["archive"])
            variants.append({
                **variant,
                "template": template,
                "available": template is not None,
            })
        items.append({
            "key": standard["key"],
            "label": standard["label"],
            "note": standard["note"],
            "variants": variants,
        })
    return items


# --------------------------------------------------------------------------- #
# 读取 / 保存
# --------------------------------------------------------------------------- #
def _store_path(source: str, root: str | Path | None = None) -> Path:
    from workbench.engine.workpaper_editor import account_fingerprint

    base = Path(root) if root is not None else DEFAULT_PROFILE_ROOT
    return base / f"{account_fingerprint(source)}.json"


def load_profile(source: str, root: str | Path | None = None) -> dict[str, Any] | None:
    """读取已确认的项目设置；缺失/损坏返回 ``None``（不抛）。"""
    path = _store_path(str(source or ""), root)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _parse_date(value: Any) -> date:
    text = str(value or "").strip()
    if not text:
        raise ProjectProfileError("审计基准日必填（YYYY-MM-DD）")
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise ProjectProfileError(f"审计基准日格式不正确：{text!r}（应为 YYYY-MM-DD）") from None


def save_profile(source: str, payload: dict[str, Any], *,
                 root: str | Path | None = None) -> dict[str, Any]:
    """校验并保存项目设置，返回保存后的完整负载（含实际调取的模板套件）。"""
    if not isinstance(payload, dict):
        raise ProjectProfileError("请求体必须是 JSON 对象")
    text_source = str(source or "").strip()
    if not text_source:
        raise ProjectProfileError("缺少账套来源：项目设置必须绑定到具体账套")

    period_end = _parse_date(payload.get("period_end"))
    standard_key = str(payload.get("standard") or "").strip()
    standard = _standard_of(standard_key)
    if standard is None:
        raise ProjectProfileError(
            "会计制度必填，且须为企业会计准则 / 小企业会计准则 / 企业会计制度之一")
    variant_key = str(payload.get("variant") or "").strip()
    if not variant_key and len(standard["variants"]) == 1:
        variant_key = standard["variants"][0]["key"]
    variant = _variant_of(standard, variant_key)
    if variant is None:
        raise ProjectProfileError(
            f"未选择「{standard_key}」的报表格式版本（可选："
            + "/".join(item["label"] for item in standard["variants"]) + "）")
    confirmed_by = str(payload.get("confirmed_by") or "").strip()
    if not confirmed_by:
        raise ProjectProfileError("须由审计人员签署：请填写确认人姓名")

    template = resolve_template(variant["archive"])
    if template is None:
        raise ProjectProfileError(
            f"未找到「{standard_key} / {variant['label']}」的底稿模板套件"
            f"（{variant['archive']}）；请先运行 scripts 构建套件注册表")

    # M2（2026-11-19，商业化方案 §2.6.2）：项目建 profile 即锁定事务所基线与套件。
    # 已锁定的项目改制度/套件需管理员令牌（admin_token）；审计基准日等要素不受限。
    from workbench.special.firm_baseline import load_baseline

    existing = load_profile(text_source, root)
    baseline = load_baseline()
    if existing and existing.get("baseline_id"):
        old_standard = str(existing.get("standard") or "")
        old_variant = str(existing.get("variant") or "")
        if (old_standard, old_variant) != (standard_key, variant_key):
            admin = str(payload.get("admin_token") or "").strip()
            expected = os.environ.get("REA_WB_ADMIN_TOKEN", "").strip()
            if not admin or not expected or admin != expected:
                raise ProjectProfileError(
                    "该项目已锁定事务所模板基线（" + str(existing.get("baseline_id"))
                    + "），变更制度/套件须管理员令牌（admin_token）；审计基准日与备注可直接更新")
        baseline_id = str(existing.get("baseline_id") or baseline["baseline_id"])
    else:
        baseline_id = baseline["baseline_id"]

    note = str(payload.get("note") or "").strip()
    profile = ProjectProfile(
        period_end=period_end.isoformat(),
        standard=standard_key,
        variant=variant_key,
        confirmed_by=confirmed_by,
        confirmed_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        note=note,
        # 落盘只存套件标识与数量；母版名称清单按需在 payload 中重新解析
        template={key: value for key, value in template.items()
                  if key != "master_names"},
    )
    data = {"source": text_source, "baseline_id": baseline_id,
            "baseline_version": baseline["version"],
            "baseline_signature": baseline["signature"], **profile.as_dict()}
    path = _store_path(text_source, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return {**data, "store": str(path)}


# --------------------------------------------------------------------------- #
# 界面负载
# --------------------------------------------------------------------------- #
def _year_of(path: str) -> int | None:
    import re

    matched = re.search(r"(20\d{2})", Path(path).stem)
    return int(matched.group(1)) if matched else None


def profile_payload(source: str, root: str | Path | None = None,
                    project: dict[str, Any] | None = None) -> dict[str, Any]:
    """项目设置面板数据：已保存设置 + 实际模板 + 可选清单 + 校验提示。

    ``project`` 为已打开项目包的 项目.json（PRD-18）：给出时立项身份
    （client_name / 期间）以其为唯一权威，period_end/period_start 派生自
    project.period，覆盖 profile 自存值；未给出（独立账套模式）保持原行为。
    """
    text = str(source or "").strip()
    profile = load_profile(text, root) if text else None
    template = None
    warnings: list[str] = []
    client_name = ""
    project_period = None
    audit_type = ""
    engagement_type = ""
    if project:
        client_name = str(project.get("client_name") or "")
        audit_type = str(project.get("audit_type") or "")
        engagement_type = str(project.get("engagement_type") or "")
        period = project.get("period") or {}
        p_from = str(period.get("from") or "")
        p_to = str(period.get("to") or "")
        if p_from or p_to:
            project_period = {"from": p_from, "to": p_to}
        # 派生：项目期间止 = 审计基准日（单一权威，覆盖 profile 自存）
        if profile is not None and p_to:
            profile = {**profile, "period_end": p_to, "period_start": p_from or p_to[:4] + "-01-01"}
    if profile:
        standard = _standard_of(str(profile.get("standard") or ""))
        variant = _variant_of(standard, str(profile.get("variant") or "")) if standard else None
        template = resolve_template(variant["archive"]) if variant else None
        if template is None and variant:
            warnings.append("已保存的制度/版本找不到模板套件，请重新选择")
        saved_year = str(profile.get("period_end") or "")[:4]
        ledger_year = _year_of(text)
        if saved_year and ledger_year and int(saved_year) != ledger_year:
            warnings.append(
                f"基准日 {profile.get('period_end')} 与账套年度 {ledger_year} 不一致，请确认账套是否选错")
    return {
        "source": text,
        "profile": profile,
        "client_name": client_name,
        "project_period": project_period,
        "audit_type": audit_type,
        "engagement_type": engagement_type,
        "project_open": project is not None,
        "template": template,
        "catalog": catalog(),
        "warnings": warnings,
        "required": True,
        "hint": "新建项目须先由审计人员确认审计基准日与会计制度，系统随后调取对应底稿模板",
    }
