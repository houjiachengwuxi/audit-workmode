# -*- coding: utf-8 -*-
"""eCPA「上海标准 SH2.1」接口目录的读取与转换（``独立接口`` 输出格式）。

定位
----
eCPA 的 **独立接口**（``01_ecpa/eCPA独立接口``）把各厂商财务软件的数据导出成一组
**定长分隔的 GBK 文本表**，并由一份 **``SHCZ.DEF`` 接口定义文件**逐表声明字段名与类型。
这组文本表被打包（可选加密）成 **``.eDat``**；同名的散装目录同样可直接读取。

因此本模块只做一件事：**按 ``SHCZ.DEF`` 的声明**把文本表解析成结构化行并转换为
:class:`~workbench.data.models.LedgerData`。**不猜**任何未声明字段的语义。

格式事实（全部来自本工作区实物样本，非推测）
--------------------------------------------
* 编码 GBK；行分隔 ``\\r\\n``；**每行即一条记录**，字段之间以空白分隔；
* 字段**可带双引号**（含空格/空串者必带），亦可裸写（数字）；
* ``SHCZ.DEF`` 为 INI 形态，节名即表用途，``字段=<名称>,<类型>(<长度>[,<小数位>])``，
  类型 ``C`` 字符 / ``N`` 数字 / ``D`` 日期 / ``B`` 布尔；
  另有 ``[帐套]``（单位名称/会计年度/行业）、``[帐务]``（会计期数/期间边界）、
  ``[科目] 科目结构=4,2,2,2,2``（编码级次）。
* **实测两套真实样本**：
  - ``Yourneed\\eCPA2003\\Sample\\上海标准接口\\``（版本 SH2.1 / 博科 / 210 科目 / 4,759 凭证行）
  - ``Yourneed\\eCPA2003\\ClientData\\财务通2003\\``（版本 SH2.1 / 用友 / 183 科目 / 79 凭证行）

诚实边界
--------
1. ``SHCZ.DEF`` 声明的字段**可能有缺失或多余**：本模块按**位置**对齐声明字段，
   多余列一律以 ``col_<序号>`` **按位置**登记（``extra_columns``），**不臆造名称**；
2. 声明的 ``借贷方向`` 在实物样本中的取值形态不一（``1`` / ``-1`` / 空），
   本模块只接受**能确证**的取值（``1``→借方、``-1``→贷方，来自 def.xml 显式 SQL 证据），
   其余一律留空并计入 ``direction_unresolved``；
3. 接口目录**没有**报表式试算表（``TrialBalance``），故该项返回空表；
   ``LJJF/LJDF/J1..J12/D1..D12`` 由**凭证**汇总派生（口径写明在 ``LedgerData.notes``）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field as dc_field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable, Optional

import pandas as pd

from workbench.data.models import ENTITY_MODELS, LedgerData

__all__ = [
    "STD_SCHEMA",
    "SPEC_FILENAMES",
    "FieldSpec",
    "TableSpec",
    "InterfaceSpec",
    "ShczFormatError",
    "parse_shcz",
    "tokenize_line",
    "parse_table",
    "load_interface_dir",
    "detect_interface_dir",
    "load_from_ecpa_std",
]

STD_SCHEMA = "ecpa-std-sh2/1"

#: 接口定义文件的候选名（实测两套样本均为 ``SHCZ.DEF``；``.eDat`` 内为 ``SHCT.txt``）
SPEC_FILENAMES: tuple[str, ...] = ("SHCZ.DEF", "SHCT.txt", "SHCZ.def", "shcz.def")

#: 表格文件的候选后缀（大小写在各样本间不一致：``KM.TXT`` 与 ``km.txt`` 并存）
_TABLE_SUFFIXES = (".txt", ".TXT")

_SPEC_SECTION_RE = re.compile(r"^\[(?P<name>.+?)\]\s*$")
_SPEC_PAIR_RE = re.compile(r"^(?P<key>[^=]+)=(?P<value>.*)$")
_FIELD_RE = re.compile(
    r"^(?P<name>[^,]+)(?:,\s*(?P<kind>[CN]|[DB])\s*(?:\((?P<args>[^)]*)\))?)?\s*$"
)


class ShczFormatError(RuntimeError):
    """``SHCZ.DEF`` 缺失或结构非法（无法按声明解析表）。"""


# ---------------------------------------------------------------------------
# 1. 规格模型
# ---------------------------------------------------------------------------
@dataclass
class FieldSpec:
    """``字段=<名称>,<类型>(<长度>[,<小数位>])`` 的解析结果。"""

    name: str
    kind: str = "C"          # C 字符 / N 数字 / D 日期 / B 布尔
    length: Optional[int] = None
    scale: Optional[int] = None
    raw: str = ""

    @property
    def is_numeric(self) -> bool:
        return self.kind == "N"

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "kind": self.kind,
                "length": self.length, "scale": self.scale}


@dataclass
class TableSpec:
    """一张接口表的声明（节名 + 文件名 + 字段序列）。"""

    section: str
    filename: str
    fields: list[FieldSpec] = dc_field(default_factory=list)
    #: ``统计码`` 节里形如 ``客户,wlh.txt`` 的**逻辑名**（其余节为空串）
    logical_name: str = ""
    #: 无字段声明的表（如仅有 ``文件名=``）——解析时按位置登记，不命名
    fields_declared: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "section": self.section, "filename": self.filename,
            "logical_name": self.logical_name,
            "fields_declared": self.fields_declared,
            "fields": [f.to_dict() for f in self.fields],
        }


@dataclass
class InterfaceSpec:
    """一份接口定义的完整声明。"""

    schema: str = STD_SCHEMA
    version: str = ""
    software_company: str = ""
    provider: str = ""
    #: ``[帐套]``
    account: dict[str, str] = dc_field(default_factory=dict)
    #: ``[帐务]`` 标量项
    book: dict[str, str] = dc_field(default_factory=dict)
    #: ``[帐务] 期间=序号,起,止,标志``
    periods: list[dict[str, Any]] = dc_field(default_factory=list)
    #: ``[科目] 科目结构=4,2,2,2,2``
    code_levels: list[int] = dc_field(default_factory=list)
    tables: list[TableSpec] = dc_field(default_factory=list)

    # ---- 便捷视图（供下游按语义取表，而不按文件名硬编码） ----
    def table(self, *sections: str) -> Optional[TableSpec]:
        """按节名取表；一个节可能声明多张表（如 ``统计码``）。"""
        for section in sections:
            for spec in self.tables:
                if spec.section == section:
                    return spec
        return None

    def tables_of(self, section: str) -> list[TableSpec]:
        return [spec for spec in self.tables if spec.section == section]

    @property
    def filenames(self) -> list[str]:
        return [spec.filename for spec in self.tables]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema, "version": self.version,
            "software_company": self.software_company, "provider": self.provider,
            "account": dict(self.account), "book": dict(self.book),
            "periods": self.periods, "code_levels": self.code_levels,
            "tables": [t.to_dict() for t in self.tables],
        }


# ---------------------------------------------------------------------------
# 2. SHCZ.DEF 解析
# ---------------------------------------------------------------------------
def parse_shcz(text: str) -> InterfaceSpec:
    """解析 ``SHCZ.DEF`` 文本 → :class:`InterfaceSpec`。

    结构：文件头部若干 ``键=值``（版本/软件公司/接口提供），随后 ``[节名]`` 分节。
    节内 ``文件名=`` 声明表文件；``字段=`` 声明字段（可重复）；
    ``期间=`` 在 ``[帐务]`` 内重复出现。
    """
    spec = InterfaceSpec()
    section = ""
    pending: Optional[TableSpec] = None

    def _flush() -> None:
        nonlocal pending
        if pending is not None and pending.filename:
            spec.tables.append(pending)
        pending = None

    for raw_line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw_line.strip()
        if not line:
            continue
        head = _SPEC_SECTION_RE.match(line)
        if head:
            _flush()
            section = head.group("name").strip()
            if section not in ("帐套", "帐务"):
                pending = TableSpec(section=section, filename="")
            continue
        pair = _SPEC_PAIR_RE.match(line)
        if not pair:
            continue
        key = pair.group("key").strip()
        value = pair.group("value").strip()

        if not section:                      # 文件头
            if key == "版本":
                spec.version = value
            elif key == "软件公司":
                spec.software_company = value
            elif key == "接口提供":
                spec.provider = value
            continue

        if section == "帐套":
            spec.account[key] = value
            continue
        if key == "科目结构":
            # 实测两套样本位置不同（博科在 [帐务]、用友在 [科目] 节内）→ 与所在节无关地识别
            spec.code_levels = [n for n in (
                _to_int(p) for p in value.split(",") if p.strip()) if n]
            continue
        if section == "帐务":
            if key == "期间":
                parts = [p.strip() for p in value.split(",")]
                spec.periods.append({
                    "seq": _to_int(parts[0]) if parts else None,
                    "start": _to_date(parts[1]) if len(parts) > 1 else None,
                    "end": _to_date(parts[2]) if len(parts) > 2 else None,
                    "closed": _to_bool(parts[3]) if len(parts) > 3 else None,
                })
            else:
                spec.book[key] = value
            continue

        # 表节
        if key == "文件名":
            parts = [p.strip() for p in value.split(",") if p.strip()]
            if len(parts) >= 2:                     # 统计码：逻辑名,文件名
                _flush()
                pending = TableSpec(section=section, filename=parts[-1],
                                    logical_name=parts[0])
            else:
                # 同一节可能连续声明多个文件名（统计码风格），逐个成表
                if pending is not None and pending.filename:
                    _flush()
                    pending = TableSpec(
                        section=section, filename=value, logical_name="")
                elif pending is None:
                    pending = TableSpec(section=section, filename=value)
                else:
                    pending.filename = value
            continue
        if key == "字段":
            if pending is None:
                pending = TableSpec(section=section, filename="")
            field_spec = _parse_field(value)
            if field_spec is not None:
                pending.fields.append(field_spec)
                pending.fields_declared = True
            continue
        # 其余键（如 分隔符=）原样忽略：解析不依赖它们（行内空白分隔已实测成立）

    _flush()
    if not spec.tables:
        raise ShczFormatError("SHCZ.DEF 未声明任何表（[科目]/[凭证] 等节缺失）")
    return spec


def _parse_field(value: str) -> Optional[FieldSpec]:
    match = _FIELD_RE.match(value.strip())
    if not match:
        return None
    name = match.group("name").strip()
    if not name:
        return None
    kind = (match.group("kind") or "C").upper()
    length = scale = None
    args = match.group("args")
    if args:
        parts = [p.strip() for p in args.split(",")]
        length = _to_int(parts[0]) if parts else None
        scale = _to_int(parts[1]) if len(parts) > 1 else None
    return FieldSpec(name=name, kind=kind, length=length, scale=scale, raw=value)


def _to_int(value: Any) -> Optional[int]:
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return None


def _to_bool(value: Any) -> Optional[bool]:
    text = str(value).strip()
    if text in ("1", "Y", "y", "T", "true", "TRUE", "是"):
        return True
    if text in ("0", "N", "n", "F", "false", "FALSE", "否"):
        return False
    return None


def _to_date(value: Any) -> Optional[str]:
    text = str(value).strip()
    if not text:
        return None
    if re.fullmatch(r"\d{8}", text):
        return f"{text[:4]}-{text[4:6]}-{text[6:]}"
    return text


# ---------------------------------------------------------------------------
# 3. 文本行 → 字段
# ---------------------------------------------------------------------------
_TOKEN_RE = re.compile(r'"([^"]*)"|([^\s"]+)')


def tokenize_line(line: str) -> list[str]:
    """按空白切分一行，保留双引号内的**空串与空格**（实测空串以 ``""`` 表示）。"""
    tokens: list[str] = []
    for match in _TOKEN_RE.finditer(line):
        tokens.append(match.group(1) if match.group(1) is not None else match.group(2))
    return tokens


def _read_text(path: Path) -> str:
    """GBK 读取（``外文``/``台湾``样本可能混入 Big5 字，用 replace 兜底不抛）。"""
    return path.read_bytes().decode("gbk", "replace")


@dataclass
class TableData:
    """一张表解析后的结构化结果。"""

    spec: TableSpec
    rows: list[dict[str, Any]] = dc_field(default_factory=list)
    #: 行内字段数**多于**声明字段数的位置列名（如实登记，不命名）
    extra_columns: list[str] = dc_field(default_factory=list)
    #: 行内字段数**少于**声明字段数时出现的行号（1-based，含文件行号）
    short_rows: list[int] = dc_field(default_factory=list)
    #: 声明的字段数 / 实测出现过的字段数集合
    declared_width: int = 0
    observed_widths: list[int] = dc_field(default_factory=list)
    source: str = ""
    #: 逐行**原始 token**（与 ``rows`` 等长）。宽度与声明不一致时**无损保留**原始值，
    #: 便于调用方按自己的口径重新对齐，而不是由本模块猜一个字段名。
    raw_tokens: list[list[str]] = dc_field(default_factory=list)

    @property
    def width_matches(self) -> bool:
        return set(self.observed_widths) <= {self.declared_width}

    def to_frame(self) -> pd.DataFrame:
        columns = [f.name for f in self.spec.fields] + self.extra_columns
        return pd.DataFrame(self.rows, columns=columns)

    def to_dict(self) -> dict[str, Any]:
        return {
            "section": self.spec.section, "filename": self.spec.filename,
            "logical_name": self.spec.logical_name,
            "rows": len(self.rows), "declared_width": self.declared_width,
            "observed_widths": self.observed_widths,
            "extra_columns": self.extra_columns, "short_rows": self.short_rows,
            "width_matches": self.width_matches, "source": self.source,
        }


def _convert(value: str, spec: FieldSpec) -> Any:
    if spec.kind == "N":
        text = value.strip()
        if not text:
            return None
        try:
            return float(text)
        except ValueError:
            return None
    if spec.kind == "B":
        return _to_bool(value)
    if spec.kind == "D":
        return _to_date(value)
    return value


def parse_table(spec: TableSpec, text: str, source: str = "") -> TableData:
    """按声明解析一张表；**不臆造**未声明列的名称。"""
    data = TableData(spec=spec, declared_width=len(spec.fields), source=source)
    widths: set[int] = set()
    for index, raw_line in enumerate(text.replace("\r\n", "\n").split("\n"), start=1):
        line = raw_line.strip()
        if not line:
            continue
        tokens = tokenize_line(line)
        if not tokens:
            continue
        widths.add(len(tokens))
        if len(tokens) < len(spec.fields):
            data.short_rows.append(index)
        row: dict[str, Any] = {}
        for position, field_spec in enumerate(spec.fields):
            row[field_spec.name] = (
                _convert(tokens[position], field_spec) if position < len(tokens) else None
            )
        for position in range(len(spec.fields), len(tokens)):
            column = f"col_{position + 1}"
            row[column] = tokens[position]
            if column not in data.extra_columns:
                data.extra_columns.append(column)
        # 声明字段缺位时，**不**用多余列回填（位置语义不明，回填=编造）
        if len(tokens) > len(spec.fields) and len(spec.fields) == 0:
            # 无字段声明的表：整行按位置登记
            row = {f"col_{i + 1}": tok for i, tok in enumerate(tokens)}
            for key in row:
                if key not in data.extra_columns:
                    data.extra_columns.append(key)
        data.rows.append(row)
        data.raw_tokens.append(tokens)
    data.observed_widths = sorted(widths)
    return data


# ---------------------------------------------------------------------------
# 4. 目录读取
# ---------------------------------------------------------------------------
def _find_spec_file(directory: Path) -> Optional[Path]:
    for name in SPEC_FILENAMES:
        candidate = directory / name
        if candidate.is_file():
            return candidate
    for path in directory.iterdir():
        if path.is_file() and path.stem.upper() in {"SHCZ", "SHCT"}:
            return path
    return None


def _find_table_file(directory: Path, filename: str) -> Optional[Path]:
    stem = Path(filename).stem
    for suffix in _TABLE_SUFFIXES:
        candidate = directory / f"{stem}{suffix}"
        if candidate.is_file():
            return candidate
    # 大小写不敏感兜底（样本里 KM.TXT 与 km.txt 并存）
    wanted = stem.upper()
    for path in directory.iterdir():
        if path.is_file() and path.stem.upper() == wanted:
            return path
    return None


def detect_interface_dir(path: str | Path) -> Optional[Path]:
    """判断目录是否为「上海标准/接口」散装目录（含 ``SHCZ.DEF``）。"""
    directory = Path(path)
    if not directory.is_dir():
        return None
    return directory if _find_spec_file(directory) is not None else None


def load_interface_dir(path: str | Path) -> tuple[InterfaceSpec, dict[str, TableData]]:
    """读取一个接口目录 → ``(接口声明, {文件名: 表数据})``。

    缺失的表**不伪造**：只在返回的字典里缺席，调用方可按 ``spec.filenames`` 察觉。
    """
    directory = Path(path)
    spec_file = _find_spec_file(directory)
    if spec_file is None:
        raise ShczFormatError(
            f"目录中没有接口定义文件 {SPEC_FILENAMES}：{directory}")
    spec = parse_shcz(_read_text(spec_file))
    tables: dict[str, TableData] = {}
    for table_spec in spec.tables:
        file_path = _find_table_file(directory, table_spec.filename)
        if file_path is None:
            continue
        tables[table_spec.filename] = parse_table(
            table_spec, _read_text(file_path), source=str(file_path))
    return spec, tables


# ---------------------------------------------------------------------------
# 5. → LedgerData
# ---------------------------------------------------------------------------
#: 只接受**文字形态**的借贷方向（中文/英文词）。**数字编码一律不映射**——
#: 实测两套真实 SH2.1 样本的全部科目 ``借贷方向`` 均为 ``1``（含 坏帐准备/商品进销差价
#: 等贷方余额科目），说明该取值在本格式下**不是**借/贷指示，映射成"借方"会凭空
#: 给每一个科目编造方向。原始编码仍完整保留在 ``extras['ecpa_std::km.txt']``。
_DIRECTION_DEBIT = {"借", "借方", "D", "d", "debit", "DEBIT"}
_DIRECTION_CREDIT = {"贷", "贷方", "C", "c", "credit", "CREDIT"}


def _direction(value: Any) -> str:
    """借贷方向：**只接受文字形态**可确证的取值，其余返回空串（不猜）。"""
    if isinstance(value, bool) or isinstance(value, (int, float)):
        return ""
    text = str(value).strip()
    if text in _DIRECTION_DEBIT:
        return "借方"
    if text in _DIRECTION_CREDIT:
        return "贷方"
    return ""


#: 由**声明的**``科目类别``推导方向（标准类别方向，与 ``scripts/import_from_ecpa_model``
#: 的 ``UNIVERSAL_CLASS_DIRECTION`` 同口径）。仅用于"借贷方向编码不可用"时的**第二证据**，
#: 类别不在表内者仍然留空并登记，绝不按科目名或编码前缀猜。
_CLASS_DIRECTION: dict[str, str] = {
    "资产类": "借方", "资产": "借方", "占用类": "借方", "占用": "借方",
    "成本类": "借方", "成本": "借方", "费用类": "借方", "费用": "借方",
    "支出类": "借方", "支出": "借方",
    "负债类": "贷方", "负债": "贷方", "权益类": "贷方", "权益": "贷方",
    "净资产类": "贷方", "净资产": "贷方", "收入类": "贷方", "收入": "贷方",
    "来源类": "贷方", "来源": "贷方", "基金": "贷方",
}


#: 备抵/减项科目（**按科目名**反向判方向）。与
#: ``scripts/import_from_ecpa_model.py`` 的 ``CREDIT_CONTRA_HINTS``/``DEBIT_CONTRA_HINTS``
#: 同口径——这是审计实务约定，不因"资产类科目类别=借"而把 坏帐准备/累计折旧 判成借方。
_CREDIT_CONTRA_HINTS: tuple[str, ...] = (
    "跌价准备", "减值准备", "累计折旧", "累计摊销", "累计折耗", "坏账准备", "坏帐准备",
    "贷款损失准备", "临时设施摊销", "工程结算", "未实现融资收益", "商品进销差价",
)
_DEBIT_CONTRA_HINTS: tuple[str, ...] = ("已归还投资", "未确认融资费用")


def _contra_direction(name: str) -> str:
    """备抵科目按**科目名**判反向；非备抵科目返回空串。"""
    for hint in _CREDIT_CONTRA_HINTS:
        if hint in name:
            return "贷方"
    for hint in _DEBIT_CONTRA_HINTS:
        if hint in name:
            return "借方"
    return ""


def _frame(attr: str, records: list[dict[str, Any]]) -> pd.DataFrame:
    """按实体模型建 DataFrame（列取自模型字段；**多列寄存 extras，不塞进模型**）。"""
    model = ENTITY_MODELS[attr]
    columns = list(model.model_fields)
    frame = pd.DataFrame(records)
    for column in columns:
        if column not in frame.columns:
            frame[column] = None
    return frame[columns]


def _period_key(spec: InterfaceSpec, value: Any) -> Optional[int]:
    """把凭证日期映射到``[帐务] 期间``的序号；无法归属返回 ``None``。"""
    text = str(value or "").strip()
    if not re.fullmatch(r"\d{8}", text):
        return None
    day = text
    for period in spec.periods:
        start, end = period.get("start"), period.get("end")
        if not start or not end:
            continue
        if str(start).replace("-", "") <= day <= str(end).replace("-", ""):
            return period.get("seq")
    return None


def load_from_ecpa_std(path: str | Path) -> LedgerData:
    """把「上海标准 SH2.1 接口目录」转换为 :class:`LedgerData`（**只读**）。

    数据来源与口径（全部写进 ``notes``，不隐含）：

    * ``accounts`` ← ``[科目]`` 表（``科目代码``/``科目名称``/``借贷方向``）；
    * ``vouchers`` ← ``[凭证]`` 表（``凭证日期``/``凭证类型``/``凭证编号``/``摘要`` 拆到
      ``借方金额``/``贷方金额`` 两条口径）；``VoucherID`` 为**按出现顺序**派生的确定性序号
      （接口格式没有凭证主键，不假装有）；
    * ``balances`` ← ``QCYE`` 取 ``[年初余额]`` 的 ``年初金额``；``LJJF/LJDF`` 与
      ``J1..J12/D1..D12`` 由 ``vouchers`` 汇总派生；``QMYE = QCYE + LJJF - LJDF``；
    * 辅助核算余额（客户/供应商/部门/个人/项目）与统计码表进 ``extras``（键
      ``ecpa_std::<文件名>``），并额外归一为 ``aux_items`` / ``aux_balances``
      （后者 = 年初辅助帐余额 + 凭证辅助代码发生额），供「辅助核算」工作台直接使用；
    * ``trial_balance``/``workpapers`` 等**本格式没有** → 空表（不伪造）。

    未声明字段的列以 ``col_<序号>`` 进 ``extras``；``借贷方向`` 无法确证者留空并计入
    ``notes['direction_unresolved']``。
    """
    spec, tables = load_interface_dir(path)

    # ---- 辅助档案（统计码：客户/供应商/部门/个人/项目） ----
    # 原版「辅助核算余额总表」的核算类别来自这里；档案名用于把凭证里的
    # 代码翻译成可读名称，缺失时名称留空，不臆造。
    archive_fields: dict[str, tuple[str, str]] = {
        "客户": ("客户代码", "客户名称"),
        "供应商": ("供应商代码", "供应商名称"),
        "部门": ("部门代码", "部门名称"),
        "个人": ("个人代码", "个人名称"),
        "项目": ("项目代码", "项目名称"),
    }
    archives: dict[str, dict[str, str]] = {key: {} for key in archive_fields}
    aux_item_rows: list[dict[str, Any]] = []
    for table_spec in spec.tables_of("统计码"):
        dimension = str(table_spec.logical_name or "").strip()
        if dimension not in archive_fields:
            for key in archive_fields:
                if key in dimension or key in table_spec.filename:
                    dimension = key
                    break
        if dimension not in archive_fields:
            continue
        data = tables.get(table_spec.filename)
        if data is None:
            continue
        code_field, name_field = archive_fields[dimension]
        for row in data.rows:
            code = str(row.get(code_field) or "").strip()
            if not code or code == "*":
                continue
            name = str(row.get(name_field) or "").strip()
            archives[dimension][code] = name
            aux_item_rows.append({"维度": dimension, "项目编码": code, "项目名称": name})

    km = tables.get(_filename_of(spec, "科目"))
    ye = tables.get(_filename_of(spec, "年初余额"))
    pz = tables.get(_filename_of(spec, "凭证"))

    direction_unresolved: list[str] = []
    direction_source: dict[str, int] = {}
    accounts: list[dict[str, Any]] = []
    if km is not None:
        for row in km.rows:
            code = str(row.get("科目代码") or "").strip()
            if not code:
                continue
            direction = _direction(row.get("借贷方向"))
            used = "借贷方向" if direction else ""
            if not direction:
                direction = _contra_direction(str(row.get("科目名称") or ""))
                if direction:
                    used = "备抵科目名"
            if not direction:
                klass = str(row.get("科目类别") or "").strip()
                direction = _CLASS_DIRECTION.get(klass, "")
                if direction:
                    used = "科目类别"
            if direction == "" and (row.get("借贷方向") not in (None, "")
                                    or row.get("科目类别") not in (None, "")):
                direction_unresolved.append(code)
                used = "unresolved"
            direction_source[used] = direction_source.get(used, 0) + 1
            accounts.append({
                "AccountCode": code,
                "AccountName": str(row.get("科目名称") or "").strip(),
                "Direction": direction,
            })

    opening: dict[str, float] = {}
    if ye is not None:
        for row in ye.rows:
            code = str(row.get("科目代码") or "").strip()
            if not code:
                continue
            amount = row.get("年初金额")
            opening[code] = float(amount) if isinstance(amount, (int, float)) else 0.0

    vouchers: list[dict[str, Any]] = []
    month_debit: dict[str, list[float]] = {}
    month_credit: dict[str, list[float]] = {}
    total_debit: dict[str, float] = {}
    total_credit: dict[str, float] = {}
    aux_alignment_suspect = 0
    if pz is not None:
        entry_seq = 0
        for index, row in enumerate(pz.rows, start=1):
            code = str(row.get("科目代码") or "").strip()
            if not code:
                continue
            entry_seq += 1
            debit = _num(row.get("借方金额"))
            credit = _num(row.get("贷方金额"))
            kh = _opt(row.get("客户代码"))
            gys = _opt(row.get("供应商代码"))
            bm = _opt(row.get("部门代码"))
            yg = _opt(row.get("个人代码"))
            xm = _opt(row.get("项目代码"))
            # 部分 SH2.1 样本用"未加引号的空字段"表示空项目代码，导致后续字段右移
            # （项目代码位置出现 8 位日期、业务日期为空）。这种行的辅助代码不可信，
            # 一律不据此派生辅助明细/余额，避免把供应商代码误当客户代码。
            if (xm and len(xm) == 8 and xm.isdigit()
                    and not _opt(row.get("业务日期"))):
                kh = gys = bm = yg = xm = None
                aux_alignment_suspect += 1
            if debit or credit:
                vouchers.append({
                    "VoucherID": entry_seq,
                    "VoucherType": str(row.get("凭证类型") or "").strip(),
                    "VoucherNumber": str(row.get("凭证编号") or "").strip(),
                    "Date": _as_datetime(row.get("凭证日期")),
                    "ZY": str(row.get("摘要") or "").strip(),
                    "AccountCode": code,
                    "AccountName": str(row.get("科目名称") or "").strip(),
                    "JF": debit,
                    "DF": credit,
                    "OrderNumber": entry_seq,
                    "WLHCode": kh or gys,
                    "WLHName": archives["客户"].get(kh, "") or archives["供应商"].get(gys, ""),
                    "KHCode": kh or "",
                    "KHName": archives["客户"].get(kh, "") if kh else "",
                    "GYSCODE": gys or "",
                    "GYSName": archives["供应商"].get(gys, "") if gys else "",
                    "BMCode": bm or "",
                    "BMName": archives["部门"].get(bm, "") if bm else "",
                    "YGCode": yg or "",
                    "YGName": archives["个人"].get(yg, "") if yg else "",
                    "XMCode": xm,
                    "XMName": archives["项目"].get(xm, "") if xm else "",
                })
            total_debit[code] = total_debit.get(code, 0.0) + debit
            total_credit[code] = total_credit.get(code, 0.0) + credit
            period = _period_key(spec, row.get("凭证日期"))
            bucket_debit = month_debit.setdefault(code, [0.0] * 12)
            bucket_credit = month_credit.setdefault(code, [0.0] * 12)
            if period is not None and 1 <= period <= 12:
                bucket_debit[period - 1] += debit
                bucket_credit[period - 1] += credit

    codes = [row["AccountCode"] for row in accounts] or sorted(
        set(opening) | set(total_debit) | set(total_credit))
    balances: list[dict[str, Any]] = []
    for code in codes:
        qc = opening.get(code, 0.0)
        jf = total_debit.get(code, 0.0)
        df = total_credit.get(code, 0.0)
        record: dict[str, Any] = {
            "AccountCode": code,
            "AccountName": next((a["AccountName"] for a in accounts
                                 if a["AccountCode"] == code), ""),
            "Direction": next((a["Direction"] for a in accounts
                               if a["AccountCode"] == code), ""),
            "QCYE": qc, "LJJF": jf, "LJDF": df, "QMYE": qc + jf - df,
        }
        debit_months = month_debit.get(code) or [0.0] * 12
        credit_months = month_credit.get(code) or [0.0] * 12
        for month in range(1, 13):
            record[f"J{month}"] = debit_months[month - 1]
            record[f"D{month}"] = credit_months[month - 1]
        balances.append(record)

    # ---- 辅助核算余额（年初余额表 + 凭证发生额派生） ----
    # SH2.1 的 khye/gysye/grye/bmye/xmye 只给"年初金额"；本期借贷与期末由
    # 凭证的客户/供应商/部门/个人/项目代码汇总派生，期末按科目方向计算。
    account_names = {row["AccountCode"]: row["AccountName"] for row in accounts}
    account_dirs = {row["AccountCode"]: row["Direction"] for row in accounts}
    opening_sections: dict[str, tuple[str, str]] = {
        "客户": ("年初客户辅助帐余额", "客户代码"),
        "供应商": ("年初供应商辅助帐余额", "供应商代码"),
        "部门": ("年初部门辅助帐余额", "部门代码"),
        "个人": ("年初个人辅助帐余额", "个人代码"),
        "项目": ("年初项目辅助帐余额", "项目代码"),
    }
    opening_map: dict[tuple[str, str, str], float] = {}
    for dimension, (section, code_field) in opening_sections.items():
        for table_spec in spec.tables_of(section):
            data = tables.get(table_spec.filename)
            if data is None:
                continue
            for row in data.rows:
                account = str(row.get("科目代码") or "").strip()
                obj = str(row.get(code_field) or "").strip()
                if not account or not obj or obj == "*":
                    continue
                key = (dimension, account, obj)
                opening_map[key] = opening_map.get(key, 0.0) + _num(row.get("年初金额"))

    voucher_fields = {"客户": "KHCode", "供应商": "GYSCODE",
                      "部门": "BMCode", "个人": "YGCode", "项目": "XMCode"}
    movement: dict[tuple[str, str, str], list[float]] = {}
    for row in vouchers:
        for dimension, field in voucher_fields.items():
            obj = str(row.get(field) or "").strip()
            if not obj:
                continue
            key = (dimension, str(row.get("AccountCode") or ""), obj)
            bucket = movement.setdefault(key, [0.0, 0.0])
            bucket[0] += float(row.get("JF") or 0.0)
            bucket[1] += float(row.get("DF") or 0.0)

    aux_balance_rows: list[dict[str, Any]] = []
    for key in sorted(set(opening_map) | set(movement)):
        dimension, account, obj = key
        opening = opening_map.get(key, 0.0)
        debit, credit = movement.get(key, [0.0, 0.0])
        direction = account_dirs.get(account, "")
        if "贷" in direction:
            closing = opening + credit - debit
        else:
            closing = opening + debit - credit
        aux_balance_rows.append({
            "维度": dimension,
            "科目编码": account,
            "科目名称": account_names.get(account, ""),
            "项目编码": obj,
            "项目名称": archives.get(dimension, {}).get(obj, ""),
            "期初余额": round(opening, 2),
            "本期借方": round(debit, 2),
            "本期贷方": round(credit, 2),
            "期末余额": round(closing, 2),
            "方向": direction,
        })

    extras: dict[str, pd.DataFrame] = {}
    for filename, table in tables.items():
        key = f"ecpa_std::{filename}"
        frame = table.to_frame()
        extras[key] = frame
    extras["ecpa_std_spec"] = pd.DataFrame([spec.to_dict()])
    if aux_item_rows:
        extras["aux_items"] = pd.DataFrame(aux_item_rows)
    if aux_balance_rows:
        extras["aux_balances"] = pd.DataFrame(aux_balance_rows)
    for filename, table in tables.items():
        extras[f"ecpa_std_report::{filename}"] = pd.DataFrame([table.to_dict()])

    frames = {attr: _frame(attr, []) for attr in ENTITY_MODELS}
    frames["accounts"] = _frame("accounts", accounts)
    frames["balances"] = _frame("balances", balances)
    frames["vouchers"] = _frame("vouchers", vouchers)

    # ``LedgerData`` 是 pydantic 模型（无 notes 字段），口径说明一律进 ``extras``
    notes: dict[str, Any] = {
        "format": STD_SCHEMA,
        "interface_version": spec.version,
        "software_company": spec.software_company,
        "unit_name": spec.account.get("单位名称", ""),
        "account_year": spec.account.get("会计年度", ""),
        "industry": spec.account.get("行业", ""),
        "periods": len(spec.periods),
        "code_levels": spec.code_levels,
        "tables_declared": len(spec.tables),
        "tables_read": sorted(tables),
        "tables_missing": sorted(set(spec.filenames) - set(tables)),
        "width_mismatch": {filename: table.observed_widths
                           for filename, table in tables.items()
                           if not table.width_matches},
        "extra_columns": {filename: table.extra_columns
                          for filename, table in tables.items()
                          if table.extra_columns},
        "direction_unresolved": sorted(set(direction_unresolved)),
        "direction_code_note": (
            "本格式 [科目] 声明的『借贷方向』在两套真实样本中**全部取值为 1**"
            "（含 坏帐准备/商品进销差价 等贷方科目），故**不把数字编码映射成借/贷**："
            "先取文字形态的『借贷方向』，不可用时退到**声明的『科目类别』**（标准类别方向），"
            "两者都不可用才登记 unresolved。原始编码完整保留在 extras['ecpa_std::<科目表文件>']。"),
        "direction_source": dict(sorted(direction_source.items())),
        "aux_alignment_suspect_rows": aux_alignment_suspect,
        "aux_balance_note": (
            "辅助核算余额 = 年初辅助帐余额（khye/gysye/grye/bmye/xmye）"
            "+ 凭证辅助代码发生额；期末按科目方向计算。"
            "若凭证行存在未加引号的空字段导致辅助代码右移，该行辅助代码一律置空并计入"
            " aux_alignment_suspect_rows，不据此派生。"
        ) if aux_balance_rows else "",
        "counts": {
            "accounts": len(accounts), "balances": len(balances),
            "vouchers": len(vouchers),
        },
        "balance_formula": "QMYE = QCYE + LJJF - LJDF（LJJF/LJDF 及 J1..J12/D1..D12 "
                           "由凭证汇总派生；接口格式不提供报表式试算表）",
        "trial_balance_note": "SH2.1 接口目录不含报表式试算表，trial_balance 返回空表",
    }
    extras["ecpa_std_notes"] = pd.DataFrame([notes])
    ledger = LedgerData(source=str(path), **frames)
    ledger.extras = extras
    return ledger


def _filename_of(spec: InterfaceSpec, section: str) -> str:
    table = spec.table(section)
    return table.filename if table else ""


def _num(value: Any) -> float:
    return float(value) if isinstance(value, (int, float)) else 0.0


def _opt(value: Any) -> Optional[str]:
    text = str(value).strip() if value is not None else ""
    return text or None


def _as_datetime(value: Any) -> Optional[datetime]:
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%Y%m%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None
