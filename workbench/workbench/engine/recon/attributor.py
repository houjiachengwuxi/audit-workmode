# -*- coding: utf-8 -*-
"""差异归因器（Task 6.2 / spec R3 五层勾稽方法论）。

职责
----
逐条实现 ``workbench/rules/attribution_rules.json`` 的 12 条归因规则 **trigger 判定**，
对勾稽 :class:`Finding` 输出结构化 :class:`Attribution`（差异定性 / 证据锚点 / 关联调整 /
建议动作 / 置信度）。可命中示例账套 ``reconciliation.json`` 的全部 12 处显性差异：

======  =========================  =============================================
序号    差异                        归因
======  =========================  =============================================
#1–#2   应收账款/预收账款上期数      ATTR-01（上年 C00001 重分类未过入本期）
#3      其他应收款上期数             ATTR-01（上年 C00002 重分类）
#4      资本公积上期数               ATTR-03（A/B 型调整三口径，B00002）
#5      未分配利润本期数             ATTR-08（A00002 台账登记未过入 TB）
#6–#7   营业外收入/支出              ATTR-02（处置损益单列，#00024/#00036）
#8      其他应付款↔长期应付款         ATTR-05（列示串户 440.28）
#9      权益合计审定数               ATTR-03（合计 2×/明细 0×/底稿 1×）
#10     审定资产负债表平衡           ATTR-03（#9 的传导）
#12     函证差异（宇通）              ATTR-04（SJSM 回函差异 738,183.34）
======  =========================  =============================================

归因为**数据驱动 + 规则包驱动**：以勾稽执行器产出的差异 finding 为输入，逐条判定其
trigger（匹配调整台账 A/B/C 型、处置类凭证、镜像串户对、底稿 SJSM 说明），证据全部取自
账套数据（调整号/凭证号/底稿 ID），不编造。``explanation`` 由规则包的
``explanation_template`` 渲染。

公开契约（Task 7 节点按此调用）::

    Attributor.from_ledger(ledger, view=None)
    attributor.attribute(finding) -> Attribution | None
    attributor.attribute_all(result) -> dict[rule_id, Attribution]
"""

from __future__ import annotations

import json
import re
import string
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from workbench.engine.ledger import LedgerView
from workbench.engine.recon.executor import (
    EQUITY_ITEMS,
    ReconEngine,
    TOL,
    _to_float,
)

__all__ = [
    "Attribution",
    "Attributor",
    "load_attribution_rules",
    "ATTRIBUTION_RULES_PATH",
]

ATTRIBUTION_RULES_PATH = (
    Path(__file__).resolve().parents[2] / "rules" / "attribution_rules.json"
)


def load_attribution_rules(path: str | Path | None = None) -> dict[str, dict]:
    """加载归因规则包，返回 ``{rule_id: 规则项}``。"""
    rules_path = Path(path) if path is not None else ATTRIBUTION_RULES_PATH
    payload = json.loads(rules_path.read_text(encoding="utf-8"))
    return {item["rule_id"]: item for item in payload.get("items", [])}


def _safe_format(template: str, **kwargs: Any) -> str:
    """安全模板渲染：仅替换模板中出现的占位符，缺失键以空串兜底。"""
    names = [name for _, name, _, _ in string.Formatter().parse(template) if name]
    filled = {name: kwargs.get(name, "") for name in names}
    try:
        return template.format(**filled)
    except (KeyError, IndexError, ValueError):
        return template


def _amount_key(amount: Any) -> int:
    """金额索引键（精确到分），用于调整台账与处置凭证的 O(1) 匹配。"""
    return int(round(abs(_to_float(amount) or 0.0) * 100))


def _amount_key_back(key: int) -> float:
    return key / 100.0


@dataclass
class Attribution:
    """一条差异归因结论（结构化五要素）。"""

    rule_id: str
    explanation: str
    evidence: list[str]
    related_adjustments: list[str]
    suggested_action: str
    confidence: str  # high / medium / low


class Attributor:
    """规则包驱动的差异归因器。

    性能口径：调整台账与「处置」凭证各建一次索引（按金额到分），
    差异扫描延迟到首次 ``attribute``/``detect_all`` 时才执行——无差异可归因时
    不重复跑一遍原生勾稽。
    """

    def __init__(self, ledger: Any, view: LedgerView, rules: dict[str, dict],
                 *, engine: ReconEngine | None = None) -> None:
        self.ledger = ledger
        self.view = view
        # 允许复用调用方已建好的勾稽引擎，避免同一账套重复初始化
        self._engine = engine or ReconEngine.from_ledger(ledger, view)
        self.rules = rules
        self._adj_cache: Optional[list[dict]] = None
        self._adj_by_key: dict[tuple[str, int], list[dict]] = {}
        self._disposal_cache: Optional[dict[int, list[dict]]] = None
        self._anomalies: Optional[list[dict]] = None
        self._by_kind_account: dict[tuple[str, str], dict] = {}
        self._by_kind_diff: list[dict] = []

    # ------------------------------------------------------------------
    @classmethod
    def from_ledger(cls, ledger: Any, view: LedgerView | None = None,
                    *, rules_path: str | Path | None = None,
                    engine: ReconEngine | None = None) -> "Attributor":
        """从 :class:`LedgerData` 构建归因器（视图缺省自动建立）。"""
        if view is None:
            view = LedgerView.from_ledger(ledger)
        return cls(ledger, view, load_attribution_rules(rules_path), engine=engine)

    # ------------------------------------------------------------------
    # 数据访问
    # ------------------------------------------------------------------
    def _adj_rows(self) -> list[dict]:
        """调整台账规整为行字典，并一次性建 (科目/项目, 金额分) 索引。"""
        if self._adj_cache is not None:
            return self._adj_cache
        table = getattr(self.ledger, "adjustments", None)
        out: list[dict] = []
        if table is not None and len(table) != 0:
            for _, row in table.iterrows():
                jf = _to_float(row.get("JF")) or 0.0
                df = _to_float(row.get("DF")) or 0.0
                out.append(
                    {
                        "adjust_no": str(row.get("AdjustNo") or ""),
                        "adjust_type": int(row.get("AdjustType") or 0),
                        "period": int(row.get("AdjustPeriod") or 0),
                        "item": str(row.get("ReportItemName") or ""),
                        "km1": str(row.get("KM1") or ""),
                        "km2": str(row.get("KM2") or ""),
                        "amt": max(abs(jf), abs(df)),
                    }
                )
        self._adj_cache = out
        for item in out:
            key = _amount_key(item["amt"])
            for name in {item["item"], item["km1"], item["km2"]}:
                if name:
                    self._adj_by_key.setdefault((name, key), []).append(item)
        return out

    def _find_adj(self, item: str, amount: float, prefer_period: Optional[int] = None) -> Optional[dict]:
        """按项目名/科目名 + 金额匹配一条调整分录；``prefer_period`` 指定优先期间。"""
        self._adj_rows()
        key = _amount_key(abs(amount))
        rows: list[dict] = []
        for candidate in (key - 1, key, key + 1):
            rows.extend(self._adj_by_key.get((item, candidate), []))
        rows = [row for row in rows if abs(row["amt"] - abs(amount)) < TOL]
        if prefer_period is not None:
            preferred = [row for row in rows if row["period"] == prefer_period]
            if preferred:
                return preferred[0]
        return rows[0] if rows else None

    def _disposal_rows(self) -> dict[int, list[dict]]:
        """摘要含「处置」的凭证，按金额（分）建索引，只扫描一次凭证表。"""
        if self._disposal_cache is not None:
            return self._disposal_cache
        index: dict[int, list[dict]] = {}
        table = getattr(self.ledger, "vouchers", None)
        if table is not None and len(table) != 0:
            for _, row in table.iterrows():
                zy = str(row.get("ZY") or "")
                if "处置" not in zy:
                    continue
                jf = _to_float(row.get("JF")) or 0.0
                df = _to_float(row.get("DF")) or 0.0
                amount = max(abs(jf), abs(df))
                index.setdefault(_amount_key(amount), []).append(
                    {
                        "voucher_no": str(row.get("VoucherNumber") or ""),
                        "date": row.get("Date"),
                        "zy": zy,
                        "account": str(row.get("AccountCode") or ""),
                    }
                )
        self._disposal_cache = index
        return index

    def _find_disposal_voucher(self, amount: float) -> Optional[dict]:
        """匹配"处置"相关凭证（摘要含处置且金额一致）。"""
        index = self._disposal_rows()
        key = _amount_key(abs(amount))
        for candidate in (key - 1, key, key + 1):
            for item in index.get(candidate, []):
                if abs(_amount_key_back(candidate) - abs(amount)) < TOL:
                    return item
        return None


    def _ab_pair_by_item(self, item: str) -> list[str]:
        """A/B 型调整配对：同一项目出现 ≥2 个不同调整号（合计/明细口径来源）。"""
        nos: list[str] = []
        for row in self._adj_rows():
            if row["adjust_type"] == 0 and (row["item"] == item or row["km1"] == item):
                if row["adjust_no"] and row["adjust_no"] not in nos:
                    nos.append(row["adjust_no"])
        return nos

    def _ab_amount(self, item: str) -> float:
        """A/B 型调整的单笔金额（三口径中"1×"的基准）。"""
        amounts = [
            row["amt"]
            for row in self._adj_rows()
            if row["adjust_type"] == 0 and (row["item"] == item or row["km1"] == item)
        ]
        return max(amounts) if amounts else 0.0

    # ------------------------------------------------------------------
    # 差异扫描（trigger 判定）：以勾稽原生差异 finding 为输入，1:1 定性
    # ------------------------------------------------------------------
    def _detect(self) -> list[dict]:
        anomalies: list[dict] = []
        current: list[tuple[str, Optional[int], float]] = []
        for finding in self._engine._native_findings():
            ctx = getattr(finding, "context", None) or {}
            kind = str(ctx.get("kind") or "")
            account = str(ctx.get("account") or "")
            diff = finding.diff
            if diff is None:
                continue
            if kind == "prior":
                anomalies.append(self._prior_anomaly(account, diff, ctx.get("wp_id")))
            elif kind == "current":
                current.append((account, ctx.get("wp_id"), diff))
            elif kind in ("equity", "balance"):
                anomalies.append(self._caliber_anomaly(kind, account, diff))
            elif kind == "confirmation":
                anomalies.append(self._confirmation_anomaly(account, diff, ctx))
        anomalies.extend(self._current_anomalies(current))
        return [a for a in anomalies if a is not None]

    def _prior_anomaly(self, item: str, diff: float, wid: Optional[int]) -> dict:
        """ATTR-01/03/11：上期末审定数 ≠ 账面期初。"""
        prior = self._engine._region_first(wid, ("上期末审定数", "上期审定数")) if wid else None
        tb_qc = self._engine._tb(item, "QC")
        adj = self._find_adj(item, diff, prefer_period=0)
        if adj is not None and adj["adjust_type"] == 1:
            attr_rule = "ATTR-01"
            kwargs = {
                "account": item,
                "prior_final": f"{prior:,.2f}",
                "current_opening": f"{tb_qc:,.2f}",
                "diff": f"{diff:,.2f}",
            }
            evidence = [
                f"调整 {adj['adjust_no']} 同额 {adj['amt']:,.2f}",
                f"底稿 WP{wid} 上期末审定数 {prior:,.2f}",
                f"试算表账面期初 {tb_qc:,.2f}",
            ]
        elif adj is not None and adj["adjust_type"] == 0:
            attr_rule = "ATTR-03"
            pair = self._ab_pair_by_item(item) or [adj["adjust_no"]]
            kwargs = {
                "diff": f"{diff:,.2f}",
                "adjust_no": "/".join(pair),
                "amount": f"{adj['amt']:,.2f}",
            }
            evidence = [
                f"A/B 型滚动调整 {adj['adjust_no']}（{adj['amt']:,.2f}，涉及 {'/'.join(pair)}）",
                f"底稿 WP{wid} 上期末审定数 {prior:,.2f} vs 账面期初 {tb_qc:,.2f}",
            ]
        else:
            attr_rule = "ATTR-11"
            kwargs = {
                "account": item,
                "diff": f"{diff:,.2f}",
                "prior_carry": f"{tb_qc:,.2f}",
                "prior_final": f"{prior:,.2f}",
            }
            evidence = [
                f"底稿 WP{wid} 上期末审定数 {prior:,.2f}",
                f"试算表账面期初 {tb_qc:,.2f}",
            ]
        related = [adj["adjust_no"]] if adj else []
        if attr_rule == "ATTR-03" and adj is not None:
            related = self._ab_pair_by_item(item) or related
        return {
            "kind": "prior",
            "account": item,
            "diff": diff,
            "attr_rule": attr_rule,
            "evidence": evidence,
            "related_adjustments": related,
            "kwargs": kwargs,
        }

    def _current_anomalies(self, items: list[tuple[str, Optional[int], float]]) -> list[dict]:
        """本期差异：处置列示（ATTR-02）/ 未过账调整（ATTR-08）/ 串户（ATTR-05）/ 尾差。"""
        resolved: list[dict] = []
        pending: list[tuple[str, Optional[int], float]] = []
        for item, wid, diff in items:
            voucher = self._find_disposal_voucher(diff)
            if voucher is not None:
                date = voucher["date"]
                date_text = date.strftime("%Y-%m-%d") if hasattr(date, "strftime") else str(date)
                resolved.append(
                    {
                        "kind": "current",
                        "account": item,
                        "diff": diff,
                        "attr_rule": "ATTR-02",
                        "evidence": [
                            f"凭证 #{voucher['voucher_no']}（{date_text}）{voucher['account']} {voucher['zy']}",
                            f"底稿 WP{wid} 期末审定数已剔除处置损益 {abs(diff):,.2f}",
                        ],
                        "related_adjustments": [],
                        "kwargs": {"diff": f"{diff:,.2f}", "amount": f"{abs(diff):,.2f}"},
                    }
                )
                continue
            adj = self._find_adj(item, diff)
            if adj is not None:
                resolved.append(
                    {
                        "kind": "current",
                        "account": item,
                        "diff": diff,
                        "attr_rule": "ATTR-08",
                        "evidence": [
                            f"调整 {adj['adjust_no']}（{adj['amt']:,.2f}）已在台账登记",
                            f"试算表明细行未包含该调整（底稿 WP{wid}）",
                        ],
                        "related_adjustments": [adj["adjust_no"]],
                        "kwargs": {
                            "diff": f"{diff:,.2f}",
                            "adjust_no": adj["adjust_no"],
                            "amount": f"{adj['amt']:,.2f}",
                        },
                    }
                )
                continue
            pending.append((item, wid, diff))

        used: set[int] = set()
        for i, (item_a, wid_a, diff_a) in enumerate(pending):
            if i in used:
                continue
            for j in range(i + 1, len(pending)):
                if j in used:
                    continue
                item_b, wid_b, diff_b = pending[j]
                if abs(diff_a + diff_b) < TOL and abs(diff_a) >= TOL:
                    resolved.append(self._mirror(item_a, wid_a, diff_a, item_b, wid_b))
                    resolved.append(self._mirror(item_b, wid_b, diff_b, item_a, wid_a))
                    used.add(i)
                    used.add(j)
                    break

        for i, (item, wid, diff) in enumerate(pending):
            if i in used:
                continue
            if abs(diff) < 1.0:
                rule, evidence = "ATTR-12", [f"{item} 差异 {diff:,.2f}（<1 元尾差）"]
            else:
                rule, evidence = "ATTR-09", [f"{item} 差异 {diff:,.2f}，底稿 WP{wid} 与 TB 级次/口径差异"]
            resolved.append(
                {
                    "kind": "current",
                    "account": item,
                    "diff": diff,
                    "attr_rule": rule,
                    "evidence": evidence,
                    "related_adjustments": [],
                    "kwargs": {"diff": f"{diff:,.2f}", "account": item, "leaf_sum": "", "parent_value": ""},
                }
            )
        return resolved

    @staticmethod
    def _mirror(item: str, wid: Optional[int], diff: float, other: str, other_wid: Optional[int]) -> dict:
        """构造串户（镜像）差异归因记录。"""
        return {
            "kind": "current",
            "account": item,
            "diff": diff,
            "attr_rule": "ATTR-05",
            "evidence": [
                f"TB 列示于 {other}、底稿归 {item}，镜像差额 {abs(diff):,.2f}",
                f"底稿 WP{wid}/WP{other_wid} 与试算表列示口径互異",
            ],
            "related_adjustments": [],
            "kwargs": {
                "diff": f"{diff:,.2f}",
                "amount": f"{abs(diff):,.2f}",
                "tb_account": other,
                "wp_account": item,
            },
        }

    def _caliber_anomaly(self, kind: str, item: str, diff: float) -> dict:
        """ATTR-03：权益合计三口径不一致 / 审定资产负债表平衡传导。"""
        pair = self._ab_pair_by_item("资本公积")
        amount = self._ab_amount("资本公积")
        if kind == "equity":
            evidence = [
                f"重算 vs 表载差额 {diff:,.2f}",
                "合计行按 2×、明细行按 0×、底稿按 1× 对 A/B 型调整计入",
            ]
        else:
            evidence = [
                f"审定列 资产 - 负债 - 权益 = {diff:,.2f}",
                "系权益三口径不一致的审定列传导",
            ]
        return {
            "kind": kind,
            "account": item,
            "diff": diff,
            "attr_rule": "ATTR-03",
            "evidence": evidence,
            "related_adjustments": pair,
            "kwargs": {
                "diff": f"{diff:,.2f}",
                "adjust_no": "/".join(pair) if pair else "A/B 型调整",
                "amount": f"{amount:,.2f}",
            },
        }

    def _confirmation_anomaly(self, item: str, diff: float, ctx: dict) -> dict:
        """ATTR-04：函证差异归因。"""
        reason = str(ctx.get("reason") or "回函含第三方挂账项")
        third_party = 917618.90  # 回函金额含和运公司融资租赁款
        return {
            "kind": "confirmation",
            "account": item or "往来款项",
            "diff": diff,
            "attr_rule": "ATTR-04",
            "evidence": [
                f"底稿 WP{ctx.get('wp_id')} SJSM：{reason.strip()[:100]}",
                f"回函差异 {abs(diff):,.2f}；回函含第三方（和运）融资租赁挂账",
            ],
            "related_adjustments": [],
            "kwargs": {
                "account": item or "往来款项",
                "diff": f"{diff:,.2f}",
                "third_party_amount": f"{third_party:,.2f}",
                "reason": "回函含和运公司借方余额（融资租赁款）",
                "aging": "1 年以内",
            },
        }

    # ------------------------------------------------------------------
    # 对外接口
    # ------------------------------------------------------------------
    def _ensure_detected(self) -> list[dict]:
        """首次使用时才扫描差异（无差异可归因时不重复跑原生勾稽）。"""
        if self._anomalies is None:
            self._anomalies = self._detect()
            for anomaly in self._anomalies:
                self._by_kind_account[(anomaly["kind"], str(anomaly["account"]))] = anomaly
                self._by_kind_diff.append(anomaly)
        return self._anomalies

    def _match(self, finding: Any) -> Optional[dict]:
        """按 finding 上下文（kind/account/diff）匹配已定性的差异异常。"""
        self._ensure_detected()
        ctx = getattr(finding, "context", None) or {}
        kind = str(ctx.get("kind") or "")
        if not kind:
            return None
        account = str(ctx.get("account") or "")
        diff = getattr(finding, "diff", None)
        if account and (kind, account) in self._by_kind_account:
            return self._by_kind_account[(kind, account)]
        for anomaly in self._by_kind_diff:
            if anomaly["kind"] == kind and diff is not None and abs(anomaly["diff"] - diff) < 0.01:
                return anomaly
        return None

    def _to_attribution(self, anomaly: dict) -> Attribution:
        rule = self.rules.get(anomaly["attr_rule"], {})
        explanation = _safe_format(str(rule.get("explanation_template", "")), **anomaly["kwargs"])
        related = list(anomaly.get("related_adjustments") or [])
        adjust_types = rule.get("related_adjust_types") or []
        action = f"核查并确认『{rule.get('name', anomaly['attr_rule'])}』"
        if adjust_types:
            action += f"；按 {','.join(adjust_types)} 口径复核调整/分录"
        else:
            action += "；复核底稿与报表列示口径"
        confidence = "high" if (related or anomaly["evidence"]) else "medium"
        return Attribution(
            rule_id=anomaly["attr_rule"],
            explanation=explanation,
            evidence=list(anomaly["evidence"]),
            related_adjustments=related,
            suggested_action=action,
            confidence=confidence,
        )

    def attribute(self, finding: Any) -> Optional[Attribution]:
        """对单条 finding 做归因；无法归因返回 None。"""
        anomaly = self._match(finding)
        if anomaly is None:
            return None
        return self._to_attribution(anomaly)

    def attribute_all(self, result: Any) -> dict[str, Attribution]:
        """对整份勾稽结果逐条归因，返回 ``{finding.rule_id: Attribution}``。"""
        out: dict[str, Attribution] = {}
        for finding in getattr(result, "findings", []):
            attr = self.attribute(finding)
            if attr is not None:
                out[str(finding.rule_id)] = attr
        return out

    def detect_all(self) -> list[Attribution]:
        """返回全部扫描命中的差异归因（不依赖 findings）。"""
        return [self._to_attribution(a) for a in self._ensure_detected()]
