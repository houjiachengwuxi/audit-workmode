# -*- coding: utf-8 -*-
"""多年账集合管理（复刻 eCPA「接口 → 多年账设置 / 切换会计年度」）。

原版语义（依据官方《eCPA 审计软件 2008 快速操作手册》第六章 四）
----------------------------------------------------------------
> 用户可以选择系统主菜单或者工具栏上的多年数切换及设置功能，实现对多年数据的审计。
> 【年度切换下拉框】【多年账设置按钮】
> **本功能首先会自动识别当前目录中已经存在的以前年度的数据**，
> **您也可以手工选择各年度的数据库**。设置完了后，点"确定"按钮关闭本界面。

以及第四章 六（账龄分析的多年递推）
----------------------------------
> **如果系统设置了多年数据库，则系统的算法会基于上年的分析结果进行进一步递推。**

因此"多年账"不是简单地列一下文件，而是一个**持久化的年度→账套绑定集合**，
它有两个真实用途：
1. **年度切换**：据此下拉框切换到某年度的账套；
2. **跨年递推**：账龄分析等分析以上年结果为基础递推（见
   :meth:`workbench.engine.analysis.AuditAnalysis.aging_analysis` 的 ``prior_aging`` 参数）。

本模块只做**绑定与识别**，不读写账套数据本身。
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional

__all__ = [
    "YearBinding",
    "MultiYearSet",
    "MultiYearError",
    "detect_year",
    "entity_key",
    "opening_continuity",
    "DEFAULT_STORE",
]

from workbench.paths import out_dir

DEFAULT_STORE = out_dir("多年账", "multi_year.json")

#: 年度识别：优先匹配 "20xx年" / "20xx" / "20xx01-20xx12" 这类形态
_YEAR_RE = re.compile(r"(20\d{2})")
_RANGE_RE = re.compile(r"(20\d{2})\d{2}\s*[-~]\s*(20\d{2})\d{2}")

#: 可从目录名/文件名识别的账套扩展名（与 loader.load_auto 支持的一致）
ACCOUNT_EXTS = (".ecpa", ".eadt", ".mdb", ".xlsx", ".xls", ".xml", ".edat", ".adt")


class MultiYearError(RuntimeError):
    """多年账集合操作异常。"""


def detect_year(label: str) -> Optional[int]:
    """从文件名/目录名/路径中识别会计年度。

    - ``无锡欧盟项目创新中心2024.ecpa``        → 2024
    - ``示例企业_202501-202512`` → 2025（区间取起始年）
    - ``账套2024年.xlsx``                      → 2024
    - 识别不到 → ``None``（**不猜**）
    """
    s = str(label or "")
    m = _RANGE_RE.search(s)
    if m:
        return int(m.group(1))
    m = _YEAR_RE.search(s)
    return int(m.group(1)) if m else None


def entity_key(label: str) -> str:
    """取出"单位键"：去掉**账套扩展名**与**年度部分**后的名称。

    用于判断是否同一被审计单位的多年数据。对 ``无锡欧盟项目创新中心2024.ecpa``
    与 ``无锡欧盟项目创新中心2023.ecpa`` 均返回 ``无锡欧盟项目创新中心``。
    """
    s = str(label or "")
    low = s.lower()
    for ext in ACCOUNT_EXTS:  # 去扩展名（大小写不敏感）
        if low.endswith(ext):
            s = s[: -len(ext)]
            break
    s = _RANGE_RE.sub("", s)
    s = _YEAR_RE.sub("", s)
    s = re.sub(r"[_\-\s]+", "", s)
    return s.strip()


def _balance_records(frame: Any) -> list[dict]:
    """把余额表（``DataFrame`` 或行序列）统一成 ``list[dict]``；空表安全。"""
    if frame is None:
        return []
    if hasattr(frame, "to_dict"):
        try:
            return [row for row in frame.to_dict("records") if isinstance(row, dict)]
        except TypeError:  # pragma: no cover - 非记录型对象
            return []
    return [row for row in frame if isinstance(row, dict)]


def _balance_amount(value: Any) -> Optional[float]:
    """金额取值；``None``/``NaN``/非数值返回 ``None``（不当 0）。"""
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or math.isinf(number):
        return None
    return number


def _balance_index(records: list[dict]) -> dict[str, dict]:
    index: dict[str, dict] = {}
    for row in records:
        code = row.get("AccountCode")
        code = "" if code is None else str(code).strip()
        if code:
            index.setdefault(code, row)
    return index


def opening_continuity(current_balances: Any, prior_balances: Any = None,
                       *, tolerance: float = 0.01) -> dict:
    """跨期期初衔接：逐科目比较**本期期初 QCYE** 与**上期期末 QMYE**。

    - 无上期数据（``None`` 或空表）→ ``status="not_applicable"`` +
      ``skip_reason_code="NO_PRIOR_YEAR"``；
    - 有数据 → ``status="executed"``，``items`` 给出每科目 ``account`` /
      ``current_opening`` / ``prior_closing`` / ``diff`` / ``passed``；
    - 任一侧金额缺失时不按 0 比较，科目记入 ``incomparable`` 并置
      ``passed=False``；总体 ``difference_count`` 只统计可比科目的差异数。

    输入支持 ``pandas.DataFrame``，空表返回空 ``items``，不抛异常。
    """
    current = _balance_records(current_balances)
    prior = _balance_records(prior_balances)
    if not prior:
        return {
            "status": "not_applicable",
            "skip_reason_code": "NO_PRIOR_YEAR",
            "passed": False,
            "difference_count": 0,
            "incomparable_count": 0,
            "incomparable": [],
            "items": [],
        }

    current_index = _balance_index(current)
    prior_index = _balance_index(prior)
    if not current:
        # 无本期余额行 → 没有可比较的科目，避免把上期全部科目误列为不可比。
        return {
            "status": "executed",
            "passed": True,
            "difference_count": 0,
            "incomparable_count": 0,
            "incomparable": [],
            "items": [],
        }

    items: list[dict] = []
    incomparable: list[str] = []
    difference_count = 0
    for code in sorted(set(current_index) | set(prior_index)):
        cur_row = current_index.get(code, {})
        prior_row = prior_index.get(code, {})
        opening = _balance_amount(cur_row.get("QCYE"))
        closing = _balance_amount(prior_row.get("QMYE"))
        name = str(cur_row.get("AccountName") or prior_row.get("AccountName") or "")
        if opening is None or closing is None:
            incomparable.append(code)
            items.append({
                "account": code,
                "account_name": name,
                "current_opening": opening,
                "prior_closing": closing,
                "diff": None,
                "passed": False,
                "comparable": False,
            })
            continue
        diff = round(opening - closing, 2)
        passed = abs(diff) <= float(tolerance)
        if not passed:
            difference_count += 1
        items.append({
            "account": code,
            "account_name": name,
            "current_opening": opening,
            "prior_closing": closing,
            "diff": diff,
            "passed": passed,
            "comparable": True,
        })

    return {
        "status": "executed",
        "passed": difference_count == 0 and not incomparable,
        "difference_count": difference_count,
        "incomparable_count": len(incomparable),
        "incomparable": incomparable,
        "items": items,
    }


@dataclass
class YearBinding:
    """一个年度 → 账套文件 的绑定。"""

    year: int
    path: str
    label: str = ""
    source: str = "auto"  # auto（自动识别）| manual（手工选择）

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class MultiYearSet:
    """多年账集合：年度 → 账套绑定，可持久化。"""

    entity: str = ""
    bindings: dict[int, YearBinding] = field(default_factory=dict)

    # ---------------------------------------------------------------- 查询 --
    def years(self) -> list[int]:
        return sorted(self.bindings)

    def get(self, year: int) -> Optional[YearBinding]:
        return self.bindings.get(int(year))

    def latest(self) -> Optional[YearBinding]:
        ys = self.years()
        return self.bindings[ys[-1]] if ys else None

    def prior_of(self, year: int) -> Optional[YearBinding]:
        """返回**小于** ``year`` 的最近一个年度绑定（供跨年递推）。"""
        cands = [y for y in self.years() if y < int(year)]
        return self.bindings[cands[-1]] if cands else None

    def to_rows(self) -> list[dict]:
        """供界面表格展示（年度升序）。"""
        return [{"年度": y, "账套": b.label or Path(b.path).name,
                 "来源": "自动识别" if b.source == "auto" else "手工选择",
                 "路径": b.path}
                for y, b in ((y, self.bindings[y]) for y in self.years())]

    # ---------------------------------------------------------------- 修改 --
    def bind(self, year: int, path: str, *, source: str = "manual", label: str = "") -> None:
        if not path:
            raise MultiYearError("账套路径不能为空")
        self.bindings[int(year)] = YearBinding(
            year=int(year), path=str(path), label=label or Path(str(path)).name, source=source
        )

    def unbind(self, year: int) -> bool:
        return self.bindings.pop(int(year), None) is not None

    # ------------------------------------------------------------ 自动识别 --
    @classmethod
    def discover(cls, source: str | Path, *, extra_roots: Iterable[str | Path] = ()) -> "MultiYearSet":
        """**自动识别**与 ``source`` 同单位、位于同目录（及额外根目录）下的各年度账套。

        识别规则（保守，宁缺勿滥）：
        1. 候选文件扩展名须在 :data:`ACCOUNT_EXTS` 内，或候选为含账套文件的目录；
        2. 名字里须能识别出年度（:func:`detect_year`）；
        3. **单位键须与 ``source`` 一致**（:func:`entity_key`），避免把不相关账套混进来。

        当前账套自身也会被绑定（来源标记为 auto）。
        """
        src = Path(source)
        me = cls(entity=entity_key(src.stem or src.name))
        me_year = detect_year(src.stem or src.name)
        if me_year:
            me.bindings[me_year] = YearBinding(
                year=me_year, path=str(src), label=src.name, source="auto")

        roots: list[Path] = []
        base = src.parent if src.suffix else src
        if base.exists():
            roots.append(base)
        for r in extra_roots:
            rp = Path(r)
            if rp.exists():
                roots.append(rp)

        seen: set[str] = set()
        for root in roots:
            try:
                entries = list(root.iterdir())
            except OSError:
                continue
            for e in entries:
                cand: Optional[Path] = None
                if e.is_file() and e.suffix.lower() in ACCOUNT_EXTS:
                    cand = e
                elif e.is_dir():
                    # 目录型账套（如国标 XML 账套目录）
                    if any(p.suffix.lower() in ACCOUNT_EXTS for p in e.glob("*")):
                        cand = e
                if cand is None:
                    continue
                label = cand.stem if cand.is_file() else cand.name
                y = detect_year(label)
                if y is None:
                    continue
                if entity_key(label) != me.entity:
                    continue
                key = str(cand).lower()
                if key in seen:
                    continue
                seen.add(key)
                # 同一单位同一年度出现多个候选时，保留先遇到的（当前账套优先）
                me.bindings.setdefault(
                    y, YearBinding(year=y, path=str(cand), label=cand.name, source="auto"))
        return me

    # ------------------------------------------------------------ 持久化 --
    def save(self, path: str | Path | None = None) -> Path:
        p = Path(path) if path else DEFAULT_STORE
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(
            {"entity": self.entity,
             "bindings": [self.bindings[y].as_dict() for y in self.years()]},
            ensure_ascii=False, indent=1), encoding="utf-8")
        return p

    @classmethod
    def load(cls, path: str | Path | None = None) -> "MultiYearSet":
        p = Path(path) if path else DEFAULT_STORE
        if not p.exists():
            return cls()
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise MultiYearError(f"多年账配置不是合法 JSON：{p}（{exc}）") from exc
        out = cls(entity=str(raw.get("entity") or ""))
        for b in raw.get("bindings") or []:
            try:
                out.bindings[int(b["year"])] = YearBinding(
                    year=int(b["year"]), path=str(b["path"]),
                    label=str(b.get("label") or ""), source=str(b.get("source") or "manual"))
            except (KeyError, TypeError, ValueError):
                continue
        return out

    @classmethod
    def load_or_discover(cls, source: str | Path, path: str | Path | None = None) -> "MultiYearSet":
        """优先读已保存配置；无配置或配置单位与当前账套不一致时，改为自动识别。"""
        saved = cls.load(path)
        src_entity = entity_key(Path(str(source)).stem)
        if saved.bindings and (not src_entity or saved.entity == src_entity):
            return saved
        return cls.discover(source)
