# -*- coding: utf-8 -*-
"""eCPA 取数 DSL 公式串解析器（Task 5.2 / spec R2「DSL 公式串解析」场景）。

职责边界
--------
只做「词法分析 + 递归下降解析 + 求值调度」，**不含** 74 个取数函数的具体实现
（见 ``functions.py``，Task 5.1）。函数的取数语义由外部注册表注入，单元格/区域取数
由回调注入，因此本模块可独立单测（注入 mock 即可）。

支持的语法
----------
- 函数调用 ``NAME(arg1, arg2, ...)``，含命名参数 ``JFFS("1122", KJQ=12)``
- 四则运算，正确优先级（``* /`` 高于 ``+ -``），支持一元正负号
- 括号分组 ``(expr)``
- 比较表达式（供勾稽规则使用），如 ``资产总计 == 负债合计 + 权益合计``
- 单元格公式 ``D#-C#``（``#`` 为当前行占位符，等价 D5-C5）或 ``D5-C5``
- 区域引用 ``B#:M#``（记为 CellRange 记号），如 ``=sum(B#:M#)``（``=`` 前缀自动去除）
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

__all__ = [
    "IDENT",
    "STRING",
    "NUMBER",
    "OP",
    "COMPARE",
    "CELL",
    "RANGE",
    "HASH",
    "EOF",
    "Token",
    "FormulaSyntaxError",
    "UnknownFunctionError",
    "UnresolvedReferenceError",
    "Number",
    "StringLit",
    "Identifier",
    "CellRef",
    "CellRange",
    "UnaryOp",
    "BinaryOp",
    "Comparison",
    "FuncCall",
    "EvalEnv",
    "MAX_EXPR_LENGTH",
    "MAX_NESTING_DEPTH",
    "tokenize",
    "parse",
    "evaluate",
    "parse_and_eval",
]

# 解析护栏：防御超长/深嵌套表达式触发裸 RecursionError（改为友好 FormulaSyntaxError）。
# - 表达式字符数上限：超过即拒（现实公式远短于此；超长输入多为畸形或注入）
# - 括号/函数调用嵌套层数上限：递归下降每层消耗多个栈帧，200 层已远超正常公式需要
MAX_EXPR_LENGTH = 20000
MAX_NESTING_DEPTH = 200

# ---------------------------------------------------------------------------
# 记号种类
# ---------------------------------------------------------------------------
IDENT = "IDENT"      # 标识符：函数名 / 裸名 / 中文科目名
STRING = "STRING"    # 字符串字面量（双引号）
NUMBER = "NUMBER"    # 数字字面量
OP = "OP"            # 运算符：+ - * / ( ) , =
COMPARE = "COMPARE"  # 比较运算符：== != >= <= > <
CELL = "CELL"        # 单元格引用：D# / D5
RANGE = "RANGE"      # 区域引用：B#:M#
HASH = "HASH"        # 裸行占位符 #
EOF = "EOF"          # 输入结束

# 词法用正则
_WORD_RE = re.compile(r"[^\W\d][\w]*")                # Unicode 字母/下划线开头（含中文字符）
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")             # 整数或小数
_CELLNAME_RE = re.compile(r"^[A-Za-z]{1,3}[0-9]+$")   # 列名(1~3 位 ASCII 字母) + 行号数字
_COL_RE = re.compile(r"^[A-Za-z]{1,3}$")              # 纯 ASCII 列名

# 运算符表
_ARITH_OPS = "+-*/"
_PUNCT_OPS = "(),"
_TWO_CHAR_COMPARE = ("==", "!=", ">=", "<=")


# ---------------------------------------------------------------------------
# 记号与异常
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Token:
    """一个词法记号。``value`` 为解码后的语义值，``text`` 为原始源码片段。"""

    kind: str
    value: Any
    start: int
    end: int
    text: str

    def __repr__(self) -> str:  # pragma: no cover - 便于排查
        return f"Token({self.kind}, {self.value!r})"


class FormulaSyntaxError(Exception):
    """公式串语法错误，携带位置信息（offset / 期望记号 / 实际记号）便于排查。"""

    def __init__(
        self,
        message: str,
        offset: int,
        expected: Optional[str] = None,
        actual: Optional[str] = None,
    ) -> None:
        self.message = message
        self.offset = offset
        self.expected = expected
        self.actual = actual
        detail = f"位置 {offset}"
        if expected is not None:
            detail += f"，期望 {expected}"
        if actual is not None:
            detail += f"，实际 {actual!r}"
        super().__init__(f"{message}（{detail}）")


class UnknownFunctionError(Exception):
    """求值时遇到未注册的取数函数，携带函数名便于排查。"""

    def __init__(self, name: str) -> None:
        self.name = name
        super().__init__(f"未注册的取数函数: {name!r}")


class UnresolvedReferenceError(Exception):
    """无法解析的引用（未提供单元格/区域回调，或未定义的标识符）。"""

    def __init__(self, reference: str, reason: str = "") -> None:
        self.reference = reference
        self.reason = reason
        msg = f"无法解析引用: {reference}"
        if reason:
            msg += f"（{reason}）"
        super().__init__(msg)


# ---------------------------------------------------------------------------
# 词法分析
# ---------------------------------------------------------------------------
def _as_cell(src: str, word: str, start: int, end: int) -> Optional[tuple[str, str, int]]:
    """判断一个词是否应视为单元格引用。

    返回 ``(col, row, cell_end)`` 或 ``None``。两种形态：
      - ``col + #``：行占位符（当前行），如 ``D#``、``M#``
      - ``col + 数字``：显式行号，如 ``D5``（1~3 位 ASCII 字母），但后随 ``(`` 时视为函数名
    """
    n = len(src)
    # 形态一：纯 ASCII 列名紧跟 '#'（当前行占位符）
    if end < n and src[end] == "#" and _COL_RE.match(word):
        return (word, "#", end + 1)
    # 形态二：列名 + 数字（排除函数调用 NAME(...)）
    if _CELLNAME_RE.match(word):
        k = end
        while k < n and src[k].isspace():
            k += 1
        if k < n and src[k] == "(":
            return None
        col = re.match(r"[A-Za-z]+", word).group(0)
        row = word[len(col):]
        return (col, row, end)
    return None


def tokenize(src: str) -> list[Token]:
    """把公式串切分为记号序列，末尾追加 EOF 记号。"""
    tokens: list[Token] = []
    i = 0
    n = len(src)

    while i < n:
        ch = src[i]

        # 空白跳过
        if ch.isspace():
            i += 1
            continue

        # 字符串字面量：双引号，支持 \ 转义
        if ch == '"':
            start = i
            i += 1
            buf: list[str] = []
            escapes = {'"': '"', "\\": "\\", "n": "\n", "t": "\t"}
            while i < n and src[i] != '"':
                if src[i] == "\\" and i + 1 < n:
                    nxt = src[i + 1]
                    buf.append(escapes.get(nxt, nxt))
                    i += 2
                else:
                    buf.append(src[i])
                    i += 1
            if i >= n:
                raise FormulaSyntaxError("字符串字面量未闭合", start, expected='"', actual="行尾")
            i += 1  # 跳过收尾引号
            tokens.append(Token(STRING, "".join(buf), start, i, src[start:i]))
            continue

        # 数字字面量
        if ch.isdigit():
            m = _NUMBER_RE.match(src, i)
            text = m.group(0)
            value: Any = float(text) if "." in text else int(text)
            tokens.append(Token(NUMBER, value, i, m.end(), text))
            i = m.end()
            continue

        # 标识符 / 单元格引用 / 区域引用
        if ch.isalpha() or ch == "_":
            m = _WORD_RE.match(src, i)
            word = m.group(0)
            j = m.end()
            cell = _as_cell(src, word, i, j)
            if cell is not None:
                col, row, cell_end = cell
                # 探测区域引用 col:row : col2:row2
                k = cell_end
                while k < n and src[k].isspace():
                    k += 1
                if k < n and src[k] == ":":
                    m2 = _WORD_RE.match(src, k + 1)
                    cell2 = _as_cell(src, m2.group(0), k + 1, m2.end()) if m2 else None
                    if cell2 is None:
                        raise FormulaSyntaxError(
                            "区域引用右侧不是合法单元格",
                            k,
                            expected="单元格",
                            actual=(src[k + 1: k + 2] or "行尾"),
                        )
                    col2, row2, end2 = cell2
                    tokens.append(Token(RANGE, (col, row, col2, row2), i, end2, src[i:end2]))
                    i = end2
                    continue
                tokens.append(Token(CELL, (col, row), i, cell_end, src[i:cell_end]))
                i = cell_end
                continue
            tokens.append(Token(IDENT, word, i, j, word))
            i = j
            continue

        # 裸行占位符
        if ch == "#":
            tokens.append(Token(HASH, "#", i, i + 1, "#"))
            i += 1
            continue

        # 比较运算符（两字符优先）
        two = src[i:i + 2]
        if two in _TWO_CHAR_COMPARE:
            tokens.append(Token(COMPARE, two, i, i + 2, two))
            i += 2
            continue

        # 单字符运算符
        if ch in _ARITH_OPS or ch in _PUNCT_OPS:
            tokens.append(Token(OP, ch, i, i + 1, ch))
            i += 1
            continue
        if ch == "=":
            tokens.append(Token(OP, "=", i, i + 1, "="))
            i += 1
            continue
        if ch in "><":
            tokens.append(Token(COMPARE, ch, i, i + 1, ch))
            i += 1
            continue

        raise FormulaSyntaxError("无法识别的字符", i, expected="合法记号", actual=ch)

    tokens.append(Token(EOF, None, n, n, ""))
    return tokens


# ---------------------------------------------------------------------------
# AST 节点
# ---------------------------------------------------------------------------
@dataclass
class Number:
    """数字字面量。"""

    value: Any


@dataclass
class StringLit:
    """字符串字面量（通常为科目名/报表项目名）。"""

    value: str


@dataclass
class Identifier:
    """裸标识符（未调用的名字，如勾稽表达式中的「资产总计」）。"""

    name: str


@dataclass
class CellRef:
    """单元格引用，``row`` 可为 ``#``（当前行占位符）。"""

    col: str
    row: str

    def __str__(self) -> str:
        return f"{self.col}{self.row}"


@dataclass
class CellRange:
    """区域引用，如 ``B#:M#``。"""

    start_col: str
    start_row: str
    end_col: str
    end_row: str

    def __str__(self) -> str:
        return f"{self.start_col}{self.start_row}:{self.end_col}{self.end_row}"


@dataclass
class UnaryOp:
    """一元运算（``+`` / ``-``）。"""

    op: str
    operand: Any


@dataclass
class BinaryOp:
    """二元四则运算。"""

    op: str
    left: Any
    right: Any


@dataclass
class Comparison:
    """比较表达式（勾稽规则用）。"""

    op: str
    left: Any
    right: Any


@dataclass
class FuncCall:
    """函数调用，位置参数与命名参数分离保存。"""

    name: str
    args: list = field(default_factory=list)
    kwargs: dict = field(default_factory=dict)


# ---------------------------------------------------------------------------
# 递归下降解析
# ---------------------------------------------------------------------------
class _Parser:
    """公式串递归下降解析器（优先级：比较 < 加减 < 乘除 < 一元 < 原子）。"""

    def __init__(self, tokens: list[Token]) -> None:
        self.tokens = tokens
        self.pos = 0

    def _peek(self, offset: int = 0) -> Token:
        idx = self.pos + offset
        if idx < len(self.tokens):
            return self.tokens[idx]
        return self.tokens[-1]

    def _advance(self) -> Token:
        tok = self.tokens[self.pos]
        if tok.kind != EOF:
            self.pos += 1
        return tok

    def _expect(self, kind: str, value: Optional[str] = None, expected_desc: Optional[str] = None) -> Token:
        tok = self._peek()
        if tok.kind != kind or (value is not None and tok.value != value):
            raise FormulaSyntaxError(
                "语法错误",
                tok.start,
                expected=expected_desc or (value if value is not None else kind),
                actual=(tok.text or tok.kind),
            )
        return self._advance()

    def parse(self) -> Any:
        # 可选前导 '='（eCPA 单元格公式，如 =sum(B#:M#)）
        if self._peek().kind == OP and self._peek().value == "=":
            self._advance()
        expr = self._comparison()
        if self._peek().kind != EOF:
            tok = self._peek()
            raise FormulaSyntaxError(
                "表达式结束后存在多余记号", tok.start, expected="表达式结束", actual=(tok.text or tok.kind)
            )
        return expr

    def _comparison(self) -> Any:
        node = self._additive()
        while self._peek().kind == COMPARE:
            op = self._advance().value
            node = Comparison(op, node, self._additive())
        return node

    def _additive(self) -> Any:
        node = self._multiplicative()
        while self._peek().kind == OP and self._peek().value in ("+", "-"):
            op = self._advance().value
            node = BinaryOp(op, node, self._multiplicative())
        return node

    def _multiplicative(self) -> Any:
        node = self._unary()
        while self._peek().kind == OP and self._peek().value in ("*", "/"):
            op = self._advance().value
            node = BinaryOp(op, node, self._unary())
        return node

    def _unary(self) -> Any:
        tok = self._peek()
        if tok.kind == OP and tok.value in ("+", "-"):
            self._advance()
            return UnaryOp(tok.value, self._unary())
        return self._atom()

    def _atom(self) -> Any:
        tok = self._peek()
        if tok.kind == NUMBER:
            self._advance()
            return Number(tok.value)
        if tok.kind == STRING:
            self._advance()
            return StringLit(tok.value)
        if tok.kind == CELL:
            self._advance()
            col, row = tok.value
            return CellRef(col, row)
        if tok.kind == RANGE:
            self._advance()
            sc, sr, ec, er = tok.value
            return CellRange(sc, sr, ec, er)
        if tok.kind == OP and tok.value == "(":
            self._advance()
            expr = self._comparison()
            self._expect(OP, ")", expected_desc="')'")
            return expr
        if tok.kind == IDENT:
            self._advance()
            if self._peek().kind == OP and self._peek().value == "(":
                return self._func_call(tok.value)
            return Identifier(tok.value)
        raise FormulaSyntaxError(
            "无法解析的记号", tok.start, expected="表达式", actual=(tok.text or tok.kind)
        )

    def _func_call(self, name: str) -> FuncCall:
        self._expect(OP, "(", expected_desc="'('")
        args: list = []
        kwargs: dict = {}
        if not (self._peek().kind == OP and self._peek().value == ")"):
            while True:
                # 命名参数：NAME=value（单 '='，区别于比较 '=='）
                if (
                    self._peek().kind == IDENT
                    and self._peek(1).kind == OP
                    and self._peek(1).value == "="
                ):
                    pname = self._advance().value
                    self._advance()  # 吃掉 '='
                    kwargs[pname] = self._comparison()
                else:
                    args.append(self._comparison())
                nxt = self._peek()
                if nxt.kind == OP and nxt.value == ",":
                    self._advance()
                    continue
                break
        self._expect(OP, ")", expected_desc="')'")
        return FuncCall(name, args, kwargs)


def _check_nesting_depth(tokens: list[Token]) -> None:
    """迭代扫描括号/函数调用嵌套深度，超限即抛 FormulaSyntaxError。

    纯迭代实现（不递归），因此在触发任何递归下降之前就能拦截深嵌套，避免 RecursionError。
    """
    depth = 0
    for tok in tokens:
        if tok.kind == OP and tok.value == "(":
            depth += 1
            if depth > MAX_NESTING_DEPTH:
                raise FormulaSyntaxError(
                    f"表达式嵌套过深（超过上限 {MAX_NESTING_DEPTH} 层）",
                    tok.start,
                    expected=f"嵌套 ≤ {MAX_NESTING_DEPTH} 层",
                    actual="'('",
                )
        elif tok.kind == OP and tok.value == ")":
            depth = max(0, depth - 1)


def parse(src: str) -> Any:
    """解析公式串，返回 AST 根节点。

    带显式护栏：① 表达式长度上限；② 括号/函数调用嵌套深度上限；③ 兜底把递归下降
    可能触发的 ``RecursionError`` 统一转换为 ``FormulaSyntaxError``（**不** 提高
    ``sys.setrecursionlimit``）。正常公式（长度/嵌套均远低于上限）行为不变。
    """
    length = len(src)
    if length > MAX_EXPR_LENGTH:
        raise FormulaSyntaxError(
            f"表达式过长（{length} 字符，超过上限 {MAX_EXPR_LENGTH} 字符）",
            MAX_EXPR_LENGTH,
            expected=f"≤ {MAX_EXPR_LENGTH} 字符",
            actual=f"{length} 字符",
        )
    tokens = tokenize(src)
    _check_nesting_depth(tokens)
    try:
        return _Parser(tokens).parse()
    except RecursionError:
        # 兜底：极端一元链等仍可能递归过深；转换为带位置信息的语法错误而非裸 RecursionError
        raise FormulaSyntaxError(
            "表达式嵌套/递归过深，超出解析器安全上限",
            0,
            expected=f"嵌套 ≤ {MAX_NESTING_DEPTH} 层",
            actual="递归深度超限",
        ) from None


# ---------------------------------------------------------------------------
# 求值
# ---------------------------------------------------------------------------
@dataclass
class EvalEnv:
    """公式求值上下文（可变）。

    - ``functions``：函数注册表 {函数名: callable}，实现见 Task 5.1
    - ``cell_resolver``：单元格回调 ``(col, row) -> value``，供 ``D#-C#`` 使用
    - ``range_resolver``：区域回调 ``(start_col, start_row, end_col, end_row) -> value``
    - ``current_row``：当前行号；当单元格行号为 ``#`` 时用它替换（未提供则原样传递）
    """

    functions: dict = field(default_factory=dict)
    cell_resolver: Optional[Callable[..., Any]] = None
    range_resolver: Optional[Callable[..., Any]] = None
    current_row: Any = None


def _apply_arith(op: str, left: Any, right: Any) -> Any:
    """四则运算求值（浮点消噪）。

    ``+ - *`` 的结果统一 ``round(value, 10)``：二进制浮点下 ``0.1 + 0.2`` 会得到
    ``0.30000000000000004``，直接参与 ``==`` 比较会产生"看似不平、实则为零"的假差异。
    10 位小数远高于审计取数的分/厘精度，不损失有效信息。
    ``/`` 保持原值（除法语义与除零行为不变）；比较运算沿用执行器的 ``TOL``。
    """
    if op == "+":
        value = left + right
    elif op == "-":
        value = left - right
    elif op == "*":
        value = left * right
    else:
        return left / right  # '/'
    # 仅对浮点结果消噪；int / str / Decimal 等保持原类型与语义
    return round(value, 10) if isinstance(value, float) else value


def _apply_compare(op: str, left: Any, right: Any) -> bool:
    if op == "==":
        return left == right
    if op == "!=":
        return left != right
    if op == ">":
        return left > right
    if op == "<":
        return left < right
    if op == ">=":
        return left >= right
    return left <= right  # '<='


def _resolve_row(node_row: str, env: Any) -> str:
    if node_row == "#":
        current = getattr(env, "current_row", None)
        if current is not None:
            return current
    return node_row


def evaluate(node: Any, env: Any) -> Any:
    """对 AST 求值。``env`` 可为 :class:`EvalEnv` 或任意含同名字段的对象（鸭子类型）。"""
    if isinstance(node, Number):
        return node.value
    if isinstance(node, StringLit):
        return node.value
    if isinstance(node, Identifier):
        raise UnresolvedReferenceError(node.name, "未定义的标识符")
    if isinstance(node, CellRef):
        resolver = getattr(env, "cell_resolver", None)
        if resolver is None:
            raise UnresolvedReferenceError(str(node), "未提供 cell_resolver 回调")
        return resolver(node.col, _resolve_row(node.row, env))
    if isinstance(node, CellRange):
        resolver = getattr(env, "range_resolver", None)
        if resolver is None:
            raise UnresolvedReferenceError(str(node), "未提供 range_resolver 回调")
        return resolver(
            node.start_col,
            _resolve_row(node.start_row, env),
            node.end_col,
            _resolve_row(node.end_row, env),
        )
    if isinstance(node, UnaryOp):
        value = evaluate(node.operand, env)
        return -value if node.op == "-" else +value
    if isinstance(node, BinaryOp):
        return _apply_arith(node.op, evaluate(node.left, env), evaluate(node.right, env))
    if isinstance(node, Comparison):
        return _apply_compare(node.op, evaluate(node.left, env), evaluate(node.right, env))
    if isinstance(node, FuncCall):
        functions = getattr(env, "functions", None) or {}
        func = functions.get(node.name)
        if func is None:
            raise UnknownFunctionError(node.name)
        args = [evaluate(a, env) for a in node.args]
        kwargs = {k: evaluate(v, env) for k, v in node.kwargs.items()}
        return func(*args, **kwargs)
    raise TypeError(f"未知 AST 节点类型: {type(node).__name__}")


def parse_and_eval(src: str, env: Any) -> Any:
    """便捷入口：解析并求值。"""
    return evaluate(parse(src), env)
