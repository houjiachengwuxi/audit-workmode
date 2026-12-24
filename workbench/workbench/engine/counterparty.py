# -*- coding: utf-8 -*-
"""往来单位主数据与坏账制度边界（P1-02、P1-04）。

设计边界
--------
- 名称匹配只允许 **精确 / 已登记别名 / 归一后精确** 三种，**不做相似度模糊匹配**；
  截断名必须显式登记为别名，并在结果中保留命中的别名原文（``matched_alias``）。
- 重名（同一名称对应多个实体）不猜测，返回 ``unmatched`` 并列出候选实体。
- 自然人命中只标记 ``related_party_candidate=True`` 与 ``requires_manual_review=True``，
  **不自动认定**股东或关联方。
- 坏账政策按会计制度给出**计提义务**与「测算是否等于审计调整」两个边界；
  制度未识别时取保守值，不臆断。
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import Iterable, Optional


#: 视作自然人的实体类型（注册时显式声明，不做姓名猜测）
_PERSON_TYPES = {"自然人", "个人", "person", "individual", "natural_person"}


def normalize_name(name: str) -> str:
    """名称归一：NFKC（全半角统一）、casefold（统一大小写）、去空白与标点。

    仅用于**归一后精确**比对，不产生任何相似度扩展。
    """
    text = unicodedata.normalize("NFKC", str(name or ""))
    return "".join(
        ch for ch in text.casefold()
        if not ch.isspace() and not unicodedata.category(ch).startswith("P")
    )


def _canonical_standard(value: str) -> str:
    text = unicodedata.normalize("NFKC", str(value or ""))
    text = text.replace("《", "").replace("》", "")
    return "".join(ch for ch in text if not ch.isspace())


def _is_person(entity_type: str) -> bool:
    return str(entity_type or "").strip().casefold() in _PERSON_TYPES


@dataclass(frozen=True)
class BadDebtPolicy:
    """坏账准备制度边界。"""

    requires_provision_account: bool
    estimate_is_adjustment: bool
    basis: str
    note: str
    standard: str = ""


@dataclass(frozen=True)
class CounterpartyResolution:
    """一次名称解析的结果；``match_evidence`` ∈ exact/alias/normalized/unmatched。"""

    query: str
    entity_id: Optional[str]
    legal_name: Optional[str]
    match_evidence: str
    matched_alias: Optional[str] = None
    entity_type: str = ""
    related_party_candidate: bool = False
    requires_manual_review: bool = False
    candidates: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Entity:
    entity_id: str
    legal_name: str
    aliases: tuple[str, ...]
    entity_type: str
    related_party_candidate: bool


class CounterpartyMaster:
    """往来单位主数据：登记实体 / 别名，并做可追溯的精确解析。"""

    def __init__(self) -> None:
        self._entities: dict[str, _Entity] = {}
        self._by_name: dict[str, list[_Entity]] = {}
        self._by_alias: dict[str, list[tuple[_Entity, str]]] = {}
        self._by_norm_name: dict[str, list[_Entity]] = {}
        self._by_norm_alias: dict[str, list[tuple[_Entity, str]]] = {}

    def register(self, entity_id: str, legal_name: str,
                 aliases: Optional[Iterable[str]] = None, *,
                 entity_type: str = "",
                 related_party_candidate: bool = False) -> None:
        eid = str(entity_id or "").strip()
        name = str(legal_name or "").strip()
        if not eid or not name:
            raise ValueError("entity_id 与 legal_name 不能为空")
        cleaned = tuple(
            str(a).strip() for a in (aliases or ()) if str(a or "").strip()
        )
        self._entities[eid] = _Entity(
            entity_id=eid,
            legal_name=name,
            aliases=cleaned,
            entity_type=str(entity_type or ""),
            related_party_candidate=bool(related_party_candidate),
        )
        self._reindex()

    def _reindex(self) -> None:
        self._by_name = {}
        self._by_alias = {}
        self._by_norm_name = {}
        self._by_norm_alias = {}
        for entity in self._entities.values():
            self._by_name.setdefault(entity.legal_name, []).append(entity)
            self._by_norm_name.setdefault(
                normalize_name(entity.legal_name), []).append(entity)
            for alias in entity.aliases:
                self._by_alias.setdefault(alias, []).append((entity, alias))
                self._by_norm_alias.setdefault(
                    normalize_name(alias), []).append((entity, alias))

    @staticmethod
    def _resolve_one(entity: _Entity, evidence: str, query: str,
                     matched_alias: Optional[str] = None) -> CounterpartyResolution:
        candidate = bool(entity.related_party_candidate or _is_person(entity.entity_type))
        return CounterpartyResolution(
            query=query,
            entity_id=entity.entity_id,
            legal_name=entity.legal_name,
            match_evidence=evidence,
            matched_alias=matched_alias,
            entity_type=entity.entity_type,
            related_party_candidate=candidate,
            requires_manual_review=candidate,
        )

    @staticmethod
    def _unmatched(query: str, entities: Iterable[_Entity] = ()) -> CounterpartyResolution:
        ids = tuple(sorted({e.entity_id for e in entities}))
        return CounterpartyResolution(
            query=query,
            entity_id=None,
            legal_name=None,
            match_evidence="unmatched",
            candidates=ids,
        )

    def resolve(self, name: str) -> CounterpartyResolution:
        query = str(name or "").strip()
        if not query:
            return self._unmatched(query)

        exact = self._by_name.get(query, [])
        if len(exact) == 1:
            return self._resolve_one(exact[0], "exact", query)
        if len(exact) > 1:
            return self._unmatched(query, exact)

        alias_hits = self._by_alias.get(query, [])
        entity_ids = {entity.entity_id for entity, _ in alias_hits}
        if len(entity_ids) == 1:
            entity, alias = alias_hits[0]
            return self._resolve_one(entity, "alias", query, alias)
        if len(entity_ids) > 1:
            return self._unmatched(query, (entity for entity, _ in alias_hits))

        normalized = normalize_name(query)
        if not normalized:
            return self._unmatched(query)
        norm_name_hits = self._by_norm_name.get(normalized, [])
        norm_alias_hits = self._by_norm_alias.get(normalized, [])
        merged = {e.entity_id: e for e in norm_name_hits}
        merged.update({e.entity_id: e for e, _ in norm_alias_hits})
        if len(merged) > 1:
            return self._unmatched(query, merged.values())
        if len(merged) == 1:
            entity = next(iter(merged.values()))
            if norm_alias_hits:
                return self._resolve_one(
                    entity, "alias", query, norm_alias_hits[0][1])
            return self._resolve_one(entity, "normalized", query)

        return self._unmatched(query)


def bad_debt_policy(accounting_standard: str) -> BadDebtPolicy:
    """按会计制度返回坏账准备边界；制度未识别时取保守值。"""
    canonical = _canonical_standard(accounting_standard)

    if "小企业" in canonical:
        return BadDebtPolicy(
            requires_provision_account=False,
            estimate_is_adjustment=False,
            basis="《小企业会计准则》不计提坏账准备，实际发生时直接核销",
            note="未计提坏账准备不构成错报；账龄/测算结果仅供分析，不作为审计调整建议",
            standard="小企业会计准则",
        )

    if "企业会计准则" in canonical:
        return BadDebtPolicy(
            requires_provision_account=True,
            estimate_is_adjustment=True,
            basis="《企业会计准则》要求按预期信用损失计提坏账准备",
            note="测算数仅为审计调整建议，须经管理层确认并调整账务，不直接作为已计提数",
            standard="企业会计准则",
        )

    return BadDebtPolicy(
        requires_provision_account=False,
        estimate_is_adjustment=False,
        basis=f"会计制度未识别（{canonical or '空'}），无法判断坏账准备计提义务",
        note="请先确认项目适用会计制度；本结果不臆断计提义务或审计调整",
        standard="",
    )
