"""公式文本处理：规范化（F-04）与 ``MXBData`` 引用改写（F-05）。

规则来源：``eCPAWorkpaper.exe`` 反编译
（``cEvalDG.GetFormulaValByPar``、``CheckFormulaDAO.Proc7782652``）。

本模块**纯字符串运算**：不读写盘、不依赖 pandas。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, Optional

MAX_EXPR_LENGTH = 20000
MAX_HITS = 20
DEFAULT_REPORT_BASE = "企业会计制度报表"

_FULLWIDTH_PARENS = str.maketrans({"（": "(", "）": ")"})
_FULLWIDTH_DQUOTE = str.maketrans({"\u201c": '"', "\u201d": '"'})
_FULLWIDTH_SQUOTE = str.maketrans({"\u2018": "'", "\u2019": "'"})
_WS_RE = re.compile(r"[\s\u3000]+")
_PROPFORMAT_RE = re.compile(r"PropFormat\s*\(", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class NormalizedFormula:
    """规范化结果。"""

    original: str
    normalized: str
    placeholders: list[str] = field(default_factory=list)
    changed: bool = False
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "original": self.original,
            "normalized": self.normalized,
            "placeholders": list(self.placeholders),
            "changed": self.changed,
            "notes": list(self.notes),
        }


@dataclass(frozen=True, slots=True)
class RewriteResult:
    """``MXBData`` 引用改写结果。"""

    text: str
    replaced: int = 0
    hits: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"text": self.text, "replaced": self.replaced, "hits": list(self.hits)}


# ---------------------------------------------------------------------------
# 字面量保护：把字符串切成「引号内 / 引号外」
# ---------------------------------------------------------------------------
def _segments(src: str) -> list[tuple[str, bool]]:
    """切分为 ``[(片段, 是否字符串), ...]``。VB 用 ``""`` 表示一个双引号。"""
    out: list[tuple[str, bool]] = []
    buf: list[str] = []
    in_str = False
    i = 0
    n = len(src)

    def flush() -> None:
        if buf:
            out.append(("".join(buf), in_str))
            buf.clear()

    while i < n:
        ch = src[i]
        if not in_str:
            if ch == '"':
                flush()
                in_str = True
                buf.append('"')
                i += 1
            else:
                buf.append(ch)
                i += 1
        else:
            if ch == '"':
                if i + 1 < n and src[i + 1] == '"':
                    buf.append('""')
                    i += 2
                else:
                    buf.append('"')
                    i += 1
                    flush()
                    in_str = False
            else:
                buf.append(ch)
                i += 1
    flush()
    return out


def _map_outside(src: str, fn) -> str:
    return "".join(seg if is_str else fn(seg) for seg, is_str in _segments(src))


# ---------------------------------------------------------------------------
# R7：等号两侧补单空格（避开 == >= <= !=）
# ---------------------------------------------------------------------------
def _pad_equals(seg: str) -> str:
    out: list[str] = []
    i = 0
    n = len(seg)
    while i < n:
        ch = seg[i]
        if ch == "=":
            prev = seg[i - 1] if i > 0 else ""
            nxt = seg[i + 1] if i + 1 < n else ""
            if (prev and prev in "=<>!") or nxt == "=":
                out.append("=")
                i += 1
            else:
                while out and out[-1].isspace():
                    out.pop()
                out.append(" = ")
                i += 1
                while i < n and seg[i] == " ":
                    i += 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


# ---------------------------------------------------------------------------
# R4：剥离 PropFormat(...)（支持嵌套括号）
# ---------------------------------------------------------------------------
def _strip_propformat(src: str, placeholders: list[str]) -> str:
    out: list[str] = []
    last = 0
    pos = 0
    n = len(src)
    while True:
        m = _PROPFORMAT_RE.search(src, pos)
        if not m:
            break
        start = m.start()
        open_idx = m.end() - 1  # 指向 '('
        depth = 0
        j = open_idx
        closed = False
        while j < n:
            if src[j] == "(":
                depth += 1
            elif src[j] == ")":
                depth -= 1
                if depth == 0:
                    closed = True
                    break
            j += 1
        if not closed:
            break
        inner = src[open_idx + 1:j]
        out.append(src[last:start])
        out.append(inner.strip())
        placeholders.append(f"PropFormat({inner})")
        last = j + 1
        pos = last
    out.append(src[last:])
    return "".join(out)


def _parens_balanced(src: str) -> bool:
    depth = 0
    for ch in src:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


def _quotes_balanced(src: str) -> bool:
    """双引号是否成对（VB 中 ``""`` 表示一个字面量引号）。"""
    opened = False
    i = 0
    n = len(src)
    while i < n:
        if src[i] == '"':
            if opened and i + 1 < n and src[i + 1] == '"':
                i += 2
                continue
            opened = not opened
        i += 1
    return not opened


# ---------------------------------------------------------------------------
# F-04 规范化
# ---------------------------------------------------------------------------
def normalize(formula: Optional[str], *, strip_propformat: bool = True) -> NormalizedFormula:
    """按 R1–R7 规范化公式文本。

    规则顺序（SPEC F-04）：
    R1 全角括号 → R2 全角引号 → R3 去首尾空白/逗号 → R4 剥离 PropFormat
    → R6 折叠空白（字面量外）→ R7 等号补空格（字面量外）。

    幂等：``normalize(normalize(x).normalized).normalized == normalize(x).normalized``。
    """
    if formula is None or not isinstance(formula, str):
        return NormalizedFormula(original="", normalized="")

    original = formula
    if not original.strip():
        return NormalizedFormula(original=original, normalized="")

    if len(original) > MAX_EXPR_LENGTH:
        return NormalizedFormula(
            original=original,
            normalized=original,
            notes=[f"超过 {MAX_EXPR_LENGTH} 字符，跳过规范化"],
        )

    # 括号不配对：一律不做规范化（避免把残缺公式改得更糟）
    if not _parens_balanced(original):
        return NormalizedFormula(
            original=original,
            normalized=original,
            notes=["括号不配对，跳过规范化（避免破坏原式）"],
        )

    notes: list[str] = []
    placeholders: list[str] = []
    s = original

    # R1
    if "（" in s or "）" in s:
        s = s.translate(_FULLWIDTH_PARENS)
        notes.append("R1 全角括号转半角")
    # R2
    if "\u201c" in s or "\u201d" in s:
        s = s.translate(_FULLWIDTH_DQUOTE)
        notes.append("R2 全角双引号转半角")
    if "\u2018" in s or "\u2019" in s:
        s = s.translate(_FULLWIDTH_SQUOTE)
        notes.append("R2 全角单引号转半角")

    # R3
    trimmed = s.strip().lstrip(",").strip().rstrip(",").strip()
    if trimmed != s:
        notes.append("R3 去首尾空白/逗号")
    s = trimmed

    # R4
    if strip_propformat:
        before = s
        s = _strip_propformat(s, placeholders)
        if s != before:
            notes.append(f"R4 剥离 PropFormat 占位 ×{len(placeholders)}")

    # R6 / R7：仅在引号配对时执行（未闭合引号无法界定字面量边界）
    if _quotes_balanced(s):
        before6 = s
        s = _map_outside(s, lambda seg: _WS_RE.sub(" ", seg))
        if s != before6:
            notes.append("R6 折叠连续空白")

        before7 = s
        s = _map_outside(s, _pad_equals)
        if s != before7:
            notes.append("R7 等号两侧补空格")
    else:
        notes.append("引号未闭合，跳过 R6/R7")

    s = s.strip()
    return NormalizedFormula(
        original=original,
        normalized=s,
        placeholders=placeholders,
        changed=s != original,
        notes=notes,
    )


def normalize_text(text: Optional[str]) -> str:
    """只取规范化后的字符串（便捷入口）。"""
    return normalize(text).normalized


# ---------------------------------------------------------------------------
# F-05 MXBData 引用改写
# ---------------------------------------------------------------------------
def _as_id(value) -> str:
    """把 ID 归一为纯数字字符串；非法抛 ``ValueError``。"""
    if isinstance(value, bool):
        raise ValueError("id must be positive int")
    try:
        num = int(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise ValueError("id must be positive int") from exc
    if num <= 0:
        raise ValueError("id must be positive int")
    return str(num)


def rewrite_mxb_refs(
    text: Optional[str],
    old_id,
    new_id,
    *,
    mode: str = "formula",
) -> RewriteResult:
    """改写底稿 ID 引用。

    两种口径（严格对齐 ``CheckFormulaDAO.Proc7782652``）：

    - ``mode="formula"``：``MXBData(<old>)`` → ``MXBData(<new>)``
    - ``mode="bare"``：裸 ID，按数字边界替换（``112`` 中的 ``12`` 不替换）

    ``old_id`` 非正整数抛 ``ValueError``；其余情况不抛。
    """
    old = _as_id(old_id)
    new = _as_id(new_id) if new_id is not None else old
    if text is None:
        return RewriteResult(text="")
    src = str(text)
    if old == new:
        return RewriteResult(text=src, replaced=0)

    if mode == "formula":
        pattern = re.compile(r"MXBData\s*\(\s*" + re.escape(old) + r"\s*\)")
        hits: list[str] = []

        def _sub(m) -> str:
            if len(hits) < MAX_HITS:
                hits.append(m.group(0))
            return f"MXBData({new})"

        out = pattern.sub(_sub, src)
        return RewriteResult(text=out, replaced=len(hits), hits=hits)

    if mode != "bare":
        raise ValueError("mode must be 'formula' or 'bare'")

    bare = re.compile(r"(?<!\d)" + re.escape(old) + r"(?!\d)")
    hits = []

    def _sub_bare(m) -> str:
        if len(hits) < MAX_HITS:
            hits.append(m.group(0))
        return new

    out = bare.sub(_sub_bare, src)
    return RewriteResult(text=out, replaced=len(hits), hits=hits)


def rewrite_rule_fields(rule: dict, old_id, new_id) -> tuple[dict, dict]:
    """批量改写一条规则中的底稿 ID 引用。

    返回 ``(新规则, 统计)``；``Formula``/``Formula2`` 走公式口径，
    ``Message`` 走裸 ID 口径（SPEC E4）。
    """
    if not isinstance(rule, dict):
        raise ValueError("rule must be a dict")
    out = dict(rule)
    stats: dict[str, int] = {}
    for key, mode in (("Formula", "formula"), ("Formula2", "formula"), ("Message", "bare")):
        if key not in out:
            continue
        res = rewrite_mxb_refs(out.get(key), old_id, new_id, mode=mode)
        out[key] = res.text
        stats[key] = res.replaced
    return out, stats


def extract_mxb_refs(text: Optional[str]) -> list[int]:
    """提取文本中全部 ``MXBData(<id>)`` 的底稿 ID（去重、升序）。"""
    if not text:
        return []
    found = {int(m.group(1)) for m in re.finditer(r"MXBData\s*\(\s*(\d+)\s*\)", str(text))}
    return sorted(found)


def standardize_report_base(value: Optional[str]) -> str:
    """规范化报表制度名（供 F-08 使用）。"""
    text = str(value or "").strip()
    return text or DEFAULT_REPORT_BASE


def join_formula(formula: Optional[str], formula2: Optional[str], relation: Optional[str]) -> str:
    """把 ``Formula``/``Formula2``/``Relation`` 三字段拼成中缀表达式。

    ``CheckFormula`` 把比较符放在独立的 ``Relation`` 字段（SPEC E3），
    而 DSL 使用中缀语法；此函数是两者之间的**唯一**转换边界（S-35）。
    """
    left = normalize_text(formula)
    right = normalize_text(formula2)
    op = str(relation or "").strip()
    if not op or not right:
        return left
    return f"{left} {op} {right}"


def iter_placeholders(formulas: Iterable[str]) -> list[str]:
    """批量提取全部 PropFormat 占位（去重）。"""
    out: list[str] = []
    for f in formulas:
        for p in normalize(f).placeholders:
            if p not in out:
                out.append(p)
    return out
