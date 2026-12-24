# -*- coding: utf-8 -*-
"""多厂商账套导入框架 + 四层映射管线（复刻 eCPA「电子数据的获取和处理」）。

本模块把 eCPA 查证系统的**多厂商账套接入**能力抽象为两部分：

1. **厂商接口注册表**（:class:`VendorInterface` / :func:`load_vendors` /
   :func:`detect_vendor`）：35 家财务软件接口 + 通用接口，按扩展名与文件签名把
   一份源数据识别到某个厂商/格式；识别不出**返回 ``None``，绝不臆测**。
2. **四层映射管线**（:class:`FourLayerMapper`）：读 ``workbench/rules/mapping_config.json``，
   把**原始表/字段/值**依次经四层映射为内部模型口径：

   ============  ============================================================
   层            规则节（mapping_config.json → sections）
   ============  ============================================================
   ① 文件层       选源（由 :func:`detect_vendor` 与该厂商的读取器承担）
   ② 名称级       ``rename_table``（按 ``InterfaceID`` 改表名）
   ③ 字段级       ``rename_table_field``（按接口改字段名）/ ``env_gb19581``（国标字段）
   ④ 值级         ``convert_table``（值清洗 SQL）/ ``env_gb19581.Convertion``（值转换）
   ============  ============================================================

   管线**不静默丢弃**任何未命中规则的表/字段：一律进入 :class:`MappedTables.unmapped`
   显式登记，交人工裁量。

3. **统一入口** :func:`import_account_set`：识别厂商 → 用对应读取器读取 → 四层映射 →
   产出规范化数据集（``*.jsonl``）+ 导入报告（:class:`ImportResult`）。

读取器分层（如实说明能力边界）
------------------------------
* **规范化读取器**：``.ecpa`` / ``.eadt`` / ``.mdb``（Jet，ACE 直连）、``.xlsx``（Excel 备份）、
  国标 ``.xml``（GB/T 24589）——这些格式已由项目内既有适配器映射为 :class:`LedgerData`，
  四层映射在适配器内部完成；管线对其做**透传核对**（字段均属内部模型，不产生未映射项）。
* **原始表读取器**：``.dbf``（dBASE IV，本模块自带解析）、含 ``*.jsonl`` 的目录（原始表包）
  ——产出「原始表 dict」后，由 :class:`FourLayerMapper` 执行**完整的表/字段/值四层映射**。
* **已知受限**：``.AIS``（金蝶，需 ``.mdw`` 工作组凭据）、``.Adt``（Jet3 库口令未知）、
  ``.eDat``（ZIP 容器但条目为 eCPA 自有加密）、厂商文本中间库——如实抛
  :class:`UnsupportedVendorError`，**不假装支持**。

只读源数据（01_ecpa / 02_extracted 均不写）；异常体系：:class:`VendorError` /
:class:`UnsupportedVendorError` / :class:`MappingError`。
"""

from __future__ import annotations

import json
import logging
import math
import re
import time
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Optional

# ``loader`` 不反向导入 ``vendor``（其对 vendor 的引用均为函数内惰性导入），
# 故此处模块级导入不会形成循环依赖。
from workbench.data.loader import ENTITY_FILES
from workbench.data.models import ENTITY_MODELS

logger = logging.getLogger(__name__)

__all__ = [
    "FAMILY_DIRECT",
    "FAMILY_EXCHANGE",
    "FAMILY_STAGING",
    "FourLayerMapper",
    "ImportResult",
    "MappedTables",
    "MappingError",
    "UnmappedItem",
    "UnsupportedVendorError",
    "VendorError",
    "VendorInterface",
    "detect_vendor",
    "import_account_set",
    "load_vendors",
]

# 三类厂商家族（与 scripts/import_vendor_interfaces.py 保持一致）
FAMILY_DIRECT = "直读"
FAMILY_EXCHANGE = "交换文件"
FAMILY_STAGING = "中间库"

_RULES_DIR = Path(__file__).resolve().parent.parent / "rules"
VENDOR_RULES_PATH = _RULES_DIR / "vendor_interfaces.json"
MAPPING_CONFIG_PATH = _RULES_DIR / "mapping_config.json"

# 通用接口（适用任何财务软件）——按扩展名 + 签名分派的兜底厂商
_GENERIC_CODE = "eCPAGenDB"

# 各 Jet/ACE 账套库的目标表名（供读取器说明，不在本模块直接使用）
_DBF_EXTENSIONS = frozenset({".dbf"})
_JET_EXTENSIONS = frozenset({".ecpa", ".eadt", ".mdb", ".accdb", ".adt", ".ais"})


# --------------------------------------------------------------------------- #
# 异常
# --------------------------------------------------------------------------- #
class VendorError(RuntimeError):
    """厂商识别/导入的通用错误。"""


class UnsupportedVendorError(VendorError):
    """厂商/格式已知受限或读取器未实现（诚实声明，不降级伪造）。"""


class MappingError(RuntimeError):
    """四层映射配置或取值转换错误。"""


# --------------------------------------------------------------------------- #
# 厂商接口
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class VendorInterface:
    """一个厂商接口定义（来自规则包 ``vendor_interfaces.json``）。

    :param code: 稳定编码（ProgID 主名，如 ``eCPAUFO7``）
    :param name: 接口显示名（照抄 interface.ini）
    :param progid: COM ProgID（照抄 interface.ini）
    :param family: 家族：``直读`` / ``交换文件`` / ``中间库``
    :param file_exts: 消费的源文件扩展名（小写含点）
    :param default_password: 厂商默认库口令（未知则 ``None``，由读取器按策略决定）
    :param supported: 本框架当前是否具备可用读取器
    :param notes: 判定依据与已知限制
    :param index: 在 interface.ini 中的序号（1 基）
    """

    code: str
    name: str
    progid: str
    family: str
    file_exts: tuple[str, ...] = ()
    default_password: Optional[str] = None
    supported: bool = False
    notes: str = ""
    index: int = 0

    @classmethod
    def from_dict(cls, data: dict) -> "VendorInterface":
        return cls(
            code=str(data["code"]),
            name=str(data["name"]),
            progid=str(data["progid"]),
            family=str(data["family"]),
            file_exts=tuple(str(e).lower() for e in data.get("file_exts", [])),
            default_password=data.get("default_password"),
            supported=bool(data.get("supported", False)),
            notes=str(data.get("notes", "")),
            index=int(data.get("index", 0)),
        )

    def to_dict(self) -> dict:
        data = asdict(self)
        data["file_exts"] = list(self.file_exts)
        return data


_VENDORS_CACHE: dict[str, list[VendorInterface]] = {}


def load_vendors(path: str | Path | None = None) -> list[VendorInterface]:
    """从规则包加载厂商接口定义（默认 ``workbench/rules/vendor_interfaces.json``）。

    :raises VendorError: 规则包缺失或结构非法。
    """
    rules_path = Path(path) if path is not None else VENDOR_RULES_PATH
    key = str(rules_path)
    cached = _VENDORS_CACHE.get(key)
    if cached is not None:
        return cached
    if not rules_path.is_file():
        raise VendorError(
            f"厂商接口规则包不存在: {rules_path}\n"
            "请先运行: .venv\\Scripts\\python.exe scripts\\import_vendor_interfaces.py"
        )
    try:
        payload = json.loads(rules_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:  # pragma: no cover - 损坏规则包
        raise VendorError(f"厂商接口规则包解析失败: {rules_path}: {exc}") from exc
    raw_vendors = payload.get("vendors")
    if not isinstance(raw_vendors, list) or not raw_vendors:
        raise VendorError(f"厂商接口规则包缺少 vendors 列表: {rules_path}")
    vendors = [VendorInterface.from_dict(item) for item in raw_vendors]
    _VENDORS_CACHE[key] = vendors
    return vendors


# --------------------------------------------------------------------------- #
# 文件签名探测
# --------------------------------------------------------------------------- #
def _probe_signature(path: Path) -> Optional[str]:
    """按文件头签名判定容器格式，返回 ``jet3`` / ``jet4`` / ``zip`` / ``dbf`` / ``xml`` / ``ole`` 或 ``None``。"""
    try:
        with path.open("rb") as handle:
            head = handle.read(32)
    except OSError:
        return None
    if not head:
        return None
    if head.startswith(b"\x00\x01\x00\x00Standard Jet DB"):
        return "jet3"
    if head.startswith(b"\x00\x01\x00\x00Standard ACE DB"):
        return "jet4"
    if head[:2] == b"\x00\x01":
        return "ole"  # OLE 复合文档但非 Jet（或旧 Jet）
    if head[:4] == b"PK\x03\x04":
        return "zip"
    stripped = head.lstrip()
    if stripped[:1] == b"<":
        return "xml"
    # dBASE：首字节为已知版本标记，且偏移 4/8/10 处的记录数/头长/行长合理
    if head[0] in {0x02, 0x03, 0x04, 0x05, 0x30, 0x31, 0x32, 0x43, 0x63, 0x83, 0x8B, 0xF5}:
        header_size = int.from_bytes(head[8:10], "little")
        record_size = int.from_bytes(head[10:12], "little")
        if 32 < header_size < 65536 and 0 < record_size < 65536:
            return "dbf"
    return None


def detect_vendor(source: str | Path, vendors: Optional[list[VendorInterface]] = None) -> Optional[VendorInterface]:
    """按扩展名 + 文件头签名识别厂商/格式；识别不出返回 ``None``（不臆测）。

    * 目录：按内容判断（含 ``*.jsonl`` → 通用、含 ``*.xml`` → 通用）。
    * 文件：先取扩展名候选集，再按签名细分；候选多于一个时回退到「通用接口」
      （``eCPAGenDB``，适用任何财务软件）。
    * 未知扩展名或文件不存在 → ``None``。
    """
    registry = vendors if vendors is not None else load_vendors()
    path = Path(source)

    if path.is_dir():
        if any(p.suffix.lower() == ".jsonl" for p in path.iterdir() if p.is_file()):
            return _generic(registry)
        if any(p.suffix.lower() == ".xml" for p in path.iterdir() if p.is_file()):
            return _generic(registry)
        # eCPA「上海标准 SH2.1」接口目录（含 SHCZ.DEF）：同为通用交换文件格式
        if _has_interface_spec(path):
            return _generic(registry)
        return None

    if not path.is_file():
        return None
    ext = path.suffix.lower()

    candidates = [v for v in registry if ext in v.file_exts]
    if not candidates:
        return None

    # 签名细分：仅用于确认扩展名与容器一致（不一致时仍以扩展名为准，避免误判）
    signature = _probe_signature(path)
    if signature == "dbf" and ext not in _DBF_EXTENSIONS:
        logger.debug("[Vendor] %s 签名像 dBASE 但扩展名为 %s，仍按扩展名处理", path.name, ext)
    if signature in {"jet3", "jet4"} and ext in _JET_EXTENSIONS:
        pass  # Jet 账套库，交读取器处理

    if len(candidates) == 1:
        return candidates[0]
    generic = _generic(registry)
    return generic if generic is not None else candidates[0]


def _generic(vendors: list[VendorInterface]) -> Optional[VendorInterface]:
    for vendor in vendors:
        if vendor.code == _GENERIC_CODE:
            return vendor
    return None


#: eCPA 接口声明文件名（散装接口目录用 ``SHCZ.DEF``；``.eDat`` 内用 ``SHCT.txt``）
_INTERFACE_SPEC_NAMES: tuple[str, ...] = ("SHCZ.DEF", "SHCT.txt", "SHCZ.def")


def _has_interface_spec(directory: Path) -> bool:
    """目录是否为 eCPA「上海标准 SH2.1」接口目录（含接口声明文件）。"""
    return any((directory / name).is_file() for name in _INTERFACE_SPEC_NAMES)


# --------------------------------------------------------------------------- #
# 值转换器（第④层）
# --------------------------------------------------------------------------- #
_ECPA_DATE_RE = re.compile(r"^/Date\((-?\d+)\)/$")


def _convert_date(value: Any) -> Any:
    """``date`` 转换：ISO 字符串 / ``/Date(ms)/`` / datetime 直通 → datetime。"""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    text = str(value).strip()
    if not text:
        return None
    matched = _ECPA_DATE_RE.match(text)
    if matched:
        from datetime import timedelta
        return datetime(1970, 1, 1) + timedelta(milliseconds=int(matched.group(1)))
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


#: 名 → 取值转换函数（值级转换，来自 env_gb19581 的 Convertion 列）
_VALUE_CONVERTERS: dict[str, Any] = {"date": _convert_date}


# --------------------------------------------------------------------------- #
# 四层映射管线
# --------------------------------------------------------------------------- #
@dataclass
class UnmappedItem:
    """未映射项（显式登记，绝不静默丢弃）。"""

    table: str
    field: Optional[str]
    reason: str


@dataclass
class MappedTables:
    """四层映射结果。"""

    tables: dict[str, list[dict]]              # 映射后的表（已改名/改字段/转值）
    unmapped: list[UnmappedItem]               # 未映射项（表或字段）
    interface: Optional[str]                   # 使用的 mapping_config InterfaceID
    mapped_table_count: int = 0                # 产出的表数
    table_renames: int = 0                     # 命中 rename_table 的表数
    mapped_field_count: int = 0                # 成功解析的字段数（含内部模型直通）
    field_renames: int = 0                     # 命中字段改名规则的字段数
    value_converts: int = 0                    # 应用的取值转换单元格数
    convert_pending: list[str] = field(default_factory=list)  # 需外部引擎的 ConvertTable 规则
    params: dict[str, str] = field(default_factory=dict)      # set_param 类规则落库的配置项


@dataclass
class ImportResult:
    """一次 ``import_account_set`` 的导入报告。"""

    vendor: Optional[VendorInterface]
    reader: str
    source: str
    supported: bool
    source_table_count: int
    mapped_table_count: int
    mapped_field_count: int
    unmapped: list[UnmappedItem]
    convert_pending: list[str]
    elapsed_sec: float
    out_dir: Optional[str]
    dataset_files: list[str]
    limitation: str = ""
    entity_rows: dict[str, int] = field(default_factory=dict)
    provenance: dict = field(default_factory=dict)      # 取数留痕（见 workbench.data.provenance）
    coding_system: dict = field(default_factory=dict)   # 编码体系检测（见 workbench.engine.coding_system）

    def to_dict(self) -> dict:
        data = asdict(self)
        if self.vendor is not None:
            data["vendor"] = self.vendor.to_dict()
        return data


class FourLayerMapper:
    """四层映射管线（读 ``mapping_config.json``）。

    对外接口：

    * :meth:`map_table` —— 第②层，表名 -> 新表名（未命中且非内部模型表返回 ``None``）
    * :meth:`map_field` —— 第③层，字段名 -> 新字段名（未命中且非内部模型字段返回 ``None``）
    * :meth:`convert_value` —— 第④层，按转换名做取值转换
    * :meth:`map_tables` —— 一次跑完四层，产出 :class:`MappedTables`（含未映射登记）
    """

    def __init__(self, config_path: str | Path | None = None) -> None:
        self.config_path = Path(config_path) if config_path is not None else MAPPING_CONFIG_PATH
        if not self.config_path.is_file():
            raise MappingError(f"四层映射配置不存在: {self.config_path}")
        try:
            payload = json.loads(self.config_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise MappingError(f"四层映射配置解析失败: {self.config_path}: {exc}") from exc
        sections = payload.get("sections")
        if not isinstance(sections, dict):
            raise MappingError(f"四层映射配置缺少 sections 节: {self.config_path}")

        self._rename_table: dict[tuple[str, str], str] = {}
        for rule in sections.get("rename_table", []):
            self._rename_table[(rule["InterfaceID"], rule["OldTable"])] = rule["NewTable"]

        self._rename_field: dict[tuple[str, str, str], str] = {}
        for rule in sections.get("rename_table_field", []):
            self._rename_field[(rule["InterfaceID"], rule["TableName"], rule["OldField"])] = rule["NewField"]

        self._env: dict[tuple[str, str], tuple[str, str]] = {}
        for rule in sections.get("env_gb19581", []):
            self._env[(rule["MapTable"], rule["Field1"])] = (rule["Field2"], rule.get("Convertion", ""))

        self._convert_rules: dict[str, list[tuple]] = {}
        for rule in sections.get("convert_table", []):
            self._convert_rules.setdefault(rule["InterfaceID"], []).append(
                self._parse_convert_rule(rule)
            )

        # 内部模型表/字段：实体名 + 文件名主名 + env/rename 目标名
        canonical_tables = set(ENTITY_MODELS) | {
            Path(name).stem for name in (
                "AccountCode", "AccountBalance", "AuditVoucher", "TrialBalance",
                "Adjustment", "Workpaper", "WorkPaperDataName", "WorkPaperData",
            )
        }
        canonical_tables |= set(self._rename_table.values())  # rename 目标表
        canonical_tables |= {map_table for (map_table, _f) in self._env}
        canonical_fields: set[str] = set()
        for model_cls in ENTITY_MODELS.values():
            canonical_fields |= set(model_cls.model_fields)
        canonical_fields |= {new for (new, _c) in self._env.values()}
        canonical_fields |= set(self._rename_table_field_targets())
        self._canonical_tables = frozenset(canonical_tables)
        self._canonical_fields = frozenset(canonical_fields)

    # -- 内部：规则解析 ---------------------------------------------------- #
    def _rename_table_field_targets(self) -> list[str]:
        return [rule for rule in self._rename_field.values()]

    @staticmethod
    def _parse_convert_rule(rule: dict) -> tuple:
        """把一条 ConvertTable 规则解析为可执行元组；无法安全执行者标记 ``pending``。

        仅识别**语义无歧义**的安全子集（清表 / 删空值行 / 落配置项），其余（UPDATE…JOIN、
        CREATE TABLE、INSERT SELECT 等）一律 ``pending``——**不得**在无 Jet/Access 引擎时
        假装执行。
        """
        interface = rule.get("InterfaceID")
        sql = (rule.get("sSQL") or "").strip()
        description = rule.get("Description", "")
        if not sql:
            return ("noop", interface, description)
        normalized = " ".join(sql.split())
        matched = re.fullmatch(r"delete\s+from\s+\[?([\w]+)\]?", normalized, re.IGNORECASE)
        if matched:
            return ("clear_table", interface, matched.group(1), description)
        matched = re.fullmatch(
            r"delete\s+from\s+\[?([\w]+)\]?\s+where\s+len\(\s*\[?([\w]+)\]?\s*\)\s*=\s*0",
            normalized, re.IGNORECASE,
        )
        if matched:
            return ("drop_empty", interface, matched.group(1), matched.group(2), description)
        matched = re.fullmatch(
            r"insert\s+into\s+\w+\s*\(\s*section\s*,\s*key\s*,\s*\[value\]\s*\)\s*"
            r"values\s*\(\s*'([^']*)'\s*,\s*'([^']*)'\s*,\s*'([^']*)'\s*\)",
            normalized, re.IGNORECASE,
        )
        if matched:
            return ("set_param", interface, matched.group(1), matched.group(2), matched.group(3), description)
        return ("pending", interface, sql, description)

    # -- 第②层：表名映射 --------------------------------------------------- #
    def map_table(self, table: str, interface: Optional[str] = None) -> Optional[str]:
        """表名 -> 新表名；未命中规则且非内部模型表返回 ``None``。"""
        if interface is not None:
            renamed = self._rename_table.get((interface, table))
            if renamed is not None:
                return renamed
        if table in self._canonical_tables:
            return table
        return None

    # -- 第③层：字段名映射 ------------------------------------------------- #
    def map_field(self, table: str, name: str, interface: Optional[str] = None) -> Optional[str]:
        """字段名 -> 新字段名；未命中规则且非内部模型字段返回 ``None``。"""
        resolved, _conversion, _kind = self._resolve_field(table, name, interface)
        return resolved

    def _resolve_field(self, table: str, name: str, interface: Optional[str]) -> tuple[Optional[str], Optional[str], Optional[str]]:
        """返回 ``(新字段名, 转换名, 命中类型)``；未命中返回 ``(None, None, None)``。"""
        if interface is not None:
            renamed = self._rename_field.get((interface, table, name))
            if renamed is not None:
                return renamed, None, "rename"
        env = self._env.get((table, name))
        if env is not None:
            return env[0], (env[1] or None), "env"
        if name in self._canonical_fields:
            return name, None, "canonical"
        return None, None, None

    # -- 第④层：取值转换 --------------------------------------------------- #
    def convert_value(self, value: Any, conversion: str) -> Any:
        """按转换名做取值转换（当前支持 ``date``）。未知转换名抛 :class:`MappingError`。"""
        if not conversion:
            return value
        converter = _VALUE_CONVERTERS.get(conversion)
        if converter is None:
            raise MappingError(f"未知取值转换规则: {conversion!r}（支持: {sorted(_VALUE_CONVERTERS)}）")
        return converter(value)

    # -- 组合：表/字段/值 -------------------------------------------------- #
    def interfaces(self) -> list[str]:
        """mapping_config 中出现过的 InterfaceID 列表。"""
        names = {i for (i, _t) in self._rename_table}
        names |= {i for (i, _t, _f) in self._rename_field}
        names |= set(self._convert_rules)
        return sorted(names)

    def profile_for_vendor(self, vendor: VendorInterface) -> Optional[str]:
        """按接口名把厂商映射到 mapping_config 的 ``InterfaceID``（命中不了返回 ``None``）。"""
        available = set(self.interfaces())
        for interface in self.interfaces():
            if interface in vendor.name and interface in available:
                return interface
        keyword_profiles = {
            "金算盘6": "金算盘6-Access",
            "金算盘8e": "金算盘9-Oracle",
            "新中大A3": "新中大A3",
            "浪潮": "浪潮集团山东通用软件有限公司8.5",
            "博科": "GB-BOKE-51",
            "用友8.x U8": "GB-UF8-Tong",
        }
        for keyword, interface in keyword_profiles.items():
            if keyword in vendor.name and interface in available:
                return interface
        return None

    def map_tables(self, tables: dict[str, list[dict]], interface: Optional[str] = None) -> MappedTables:
        """一次跑完四层映射：表名 -> 字段名 -> 值转换 -> 值清洗规则。"""
        out: dict[str, list[dict]] = {}
        unmapped: list[UnmappedItem] = []
        seen_unmapped: set[tuple[str, Optional[str]]] = set()
        mapped_fields: set[tuple[str, str]] = set()
        renamed_fields: set[tuple[str, str]] = set()
        table_renames = 0
        value_converts = 0

        def register_unmapped(table: str, name: Optional[str], reason: str) -> None:
            """未映射项按 (表, 字段) 去重登记，避免逐行重复刷屏。"""
            key = (table, name)
            if key not in seen_unmapped:
                seen_unmapped.add(key)
                unmapped.append(UnmappedItem(table, name, reason))

        for original, rows in tables.items():
            new_table = self.map_table(original, interface)
            if new_table is None:
                register_unmapped(original, None, "无表名映射规则且非内部模型表")
                new_table = original
            elif new_table != original:
                table_renames += 1

            renamed_rows: list[dict] = []
            for row in rows:
                new_row: dict = {}
                for name, value in row.items():
                    resolved, conversion, kind = self._resolve_field(new_table, name, interface)
                    if resolved is None and new_table != original:
                        resolved, conversion, kind = self._resolve_field(original, name, interface)
                    if resolved is None:
                        register_unmapped(original, name, "无字段映射规则且非内部模型字段")
                        new_row[name] = value
                        continue
                    mapped_fields.add((new_table, name))
                    if kind == "rename":
                        renamed_fields.add((new_table, name))
                    if conversion:
                        value = self.convert_value(value, conversion)
                        value_converts += 1
                    new_row[resolved] = value
                renamed_rows.append(new_row)
            out[new_table] = renamed_rows

        params: dict[str, str] = {}
        convert_pending: list[str] = []
        if interface is not None:
            self._apply_convert_rules(interface, out, params, convert_pending)

        return MappedTables(
            tables=out,
            unmapped=unmapped,
            interface=interface,
            mapped_table_count=len(out),
            table_renames=table_renames,
            mapped_field_count=len(mapped_fields),
            field_renames=len(renamed_fields),
            value_converts=value_converts,
            convert_pending=convert_pending,
            params=params,
        )

    def _apply_convert_rules(
        self,
        interface: str,
        tables: dict[str, list[dict]],
        params: dict[str, str],
        pending: list[str],
    ) -> None:
        """在已改名的表上应用 ConvertTable 的安全子集；其余登记为 ``pending``。"""
        lookup = {name.lower(): name for name in tables}
        for rule in self._convert_rules.get(interface, []):
            kind = rule[0]
            if kind == "noop":
                continue
            if kind == "clear_table":
                target = lookup.get(rule[2].lower())
                if target is not None:
                    tables[target] = []
            elif kind == "drop_empty":
                target = lookup.get(rule[2].lower())
                if target is not None:
                    field_name = rule[3]
                    tables[target] = [
                        row for row in tables[target]
                        if row.get(field_name) not in (None, "")
                    ]
            elif kind == "set_param":
                params[f"{rule[2]}/{rule[3]}"] = rule[4]
            else:  # pending
                pending.append(f"[{interface}] {rule[3]}（需 Jet/Access 引擎执行）")


# --------------------------------------------------------------------------- #
# 读取器
# --------------------------------------------------------------------------- #
def _jsonable(value: Any) -> Any:
    """把 pandas/numpy/datetime 取值转为可 JSON 序列化的原始值。"""
    if value is None:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, bool):
        return value
    item = getattr(value, "item", None)
    if callable(item) and not isinstance(value, (str, bytes)):
        try:
            value = item()
        except (ValueError, TypeError):  # pragma: no cover - 非标量
            return str(value)
        if isinstance(value, float) and math.isnan(value):
            return None
        return value
    if isinstance(value, (str, int, float)):
        return value
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return str(value)


def _dbf_value(raw: bytes, field_type: str, decimals: int) -> Any:
    """dBASE 字段取值。"""
    text = raw.decode("gbk", errors="replace").strip()
    if field_type in ("N", "F"):
        if not text:
            return None
        try:
            number = float(text)
        except ValueError:
            return text
        return number if decimals else (int(number) if number.is_integer() else number)
    if field_type == "D":
        if len(text) == 8 and text.isdigit():
            return f"{text[:4]}-{text[4:6]}-{text[6:]}"
        return text or None
    if field_type == "L":
        return text.upper() in ("Y", "T")
    return text


def _read_dbf(path: Path) -> dict[str, list[dict]]:
    """读取 dBASE（.dbf）为单表：``{<文件主名>: [row, ...]}``。"""
    data = path.read_bytes()
    if len(data) < 32:
        raise VendorError(f"DBF 文件过短，无法解析: {path}")
    record_count = int.from_bytes(data[4:8], "little")
    header_size = int.from_bytes(data[8:10], "little")
    record_size = int.from_bytes(data[10:12], "little")

    fields: list[tuple[str, str, int, int]] = []
    offset = 32
    while offset + 32 <= len(data):
        descriptor = data[offset:offset + 32]
        if descriptor[0] == 0x0D:
            break
        name = descriptor[:11].split(b"\x00")[0].decode("gbk", errors="replace").strip()
        fields.append((name, chr(descriptor[11]), descriptor[16], descriptor[17]))
        offset += 32

    rows: list[dict] = []
    position = header_size
    for _ in range(record_count):
        record = data[position:position + record_size]
        position += record_size
        if len(record) < record_size:
            break
        if record[:1] == b"*":  # 删除标记行
            continue
        row: dict = {}
        cursor = 1
        for name, field_type, length, decimals in fields:
            row[name] = _dbf_value(record[cursor:cursor + length], field_type, decimals)
            cursor += length
        rows.append(row)
    return {path.stem: rows}


def _read_jsonl_tables(path: Path) -> dict[str, list[dict]]:
    """把目录中的 ``*.jsonl`` 读成原始表包（文件名主名 -> 行列表）。"""
    tables: dict[str, list[dict]] = {}
    for child in sorted(path.glob("*.jsonl")):
        rows: list[dict] = []
        with child.open("r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if line:
                    rows.append(json.loads(line))
        tables[child.stem] = rows
    return tables


def _ledger_to_tables(ledger: Any) -> dict[str, list[dict]]:
    """把 :class:`LedgerData` 的实体 DataFrame 转成原始表 dict（属性名 -> 行列表）。"""
    tables: dict[str, list[dict]] = {}
    for attr in ENTITY_MODELS:
        frame = getattr(ledger, attr)
        records = frame.to_dict("records") if len(frame) else []
        tables[attr] = [{k: _jsonable(v) for k, v in record.items()} for record in records]
    return tables


def _read_source(path: Path, password: Optional[str],
                 allow_fallback: bool = True) -> tuple[
        str, dict[str, list[dict]], dict[str, int], Optional[Any]]:
    """按输入形态分派读取器，返回 ``(读取器名, 原始表, 实体行数, ledger)``。

    第四项 ``ledger`` 供**取数留痕**提取接口声明；原始表读取器（``.dbf``/JSONL）
    不产出 :class:`LedgerData`，此时返回 ``None``。

    :raises UnsupportedVendorError: 已知受限或读取器未实现。
    """
    if path.is_dir():
        if any(p.suffix.lower() == ".jsonl" for p in path.iterdir() if p.is_file()):
            return "JsonlTablesReader", _read_jsonl_tables(path), {}, None
        if any(p.suffix.lower() == ".xml" for p in path.iterdir() if p.is_file()):
            from workbench.data.gbxml_parser import load_from_gbxml
            ledger = load_from_gbxml(path)
            return "GbXmlReader", _ledger_to_tables(ledger), ledger.summary(), ledger
        if _has_interface_spec(path):
            from workbench.data.ecpa_std import load_from_ecpa_std
            ledger = load_from_ecpa_std(path)
            return "EcpaStdReader(SH2.1)", _ledger_to_tables(ledger), ledger.summary(), ledger
        raise UnsupportedVendorError(
            f"目录既不含 .jsonl 原始表包、也不含国标 .xml、也不是 eCPA 接口目录"
            f"（缺 SHCZ.DEF/SHCT.txt）: {path}")

    ext = path.suffix.lower()
    if ext == ".dbf":
        return "DbfReader", _read_dbf(path), {}, None
    if ext == ".ecpa":
        from workbench.data.ecpa_adapter import load_from_ecpa
        ledger = load_from_ecpa(path, db_password=password)
        return "EcpaAdapter(Jet/ACE)", _ledger_to_tables(ledger), ledger.summary(), ledger
    if ext in (".eadt", ".mdb"):
        from workbench.data.loader import load_from_eadt

        try:
            ledger = load_from_eadt(path, db_password=password)
        except Exception:
            if password:
                raise
            # 用户未提供口令：尝试厂商定义里**声明且未掩码**的默认口令（当前资产为空，
            # 源定义把口令值掩码为 ****——此处只做机制挂钩，不猜口令）。
            from workbench.data.access_probe import probe_default_password

            hit = probe_default_password(path)
            if not hit:
                raise
            ledger = load_from_eadt(path, db_password=hit["password"])
            ledger.extras["ecpa_default_password"] = _password_hit_frame(hit["vendor"])
        return "EadtAdapter(Jet/ACE)", _ledger_to_tables(ledger), ledger.summary(), ledger
    if ext in (".xlsx", ".xlsm", ".xls"):
        from workbench.data.xlsx_adapter import load_from_xlsx
        ledger = load_from_xlsx(path)
        return "XlsxAdapter", _ledger_to_tables(ledger), ledger.summary(), ledger
    if ext == ".xml":
        from workbench.data.gbxml_parser import load_from_gbxml
        ledger = load_from_gbxml(path)
        return "GbXmlReader", _ledger_to_tables(ledger), ledger.summary(), ledger
    if ext == ".adt":
        raise UnsupportedVendorError(
            f"{path.name}: .Adt 为 Jet3 账套库，库口令未知（已知受限），本框架不读取。"
        )
    if ext == ".ais":
        raise UnsupportedVendorError(
            f"{path.name}: 金蝶 .AIS 为 Jet3（Access 97）库，需数据库口令与可能的 "
            f"system.mdw 工作组凭据（已知受限）；请在金蝶「账套管理 → 备份」时不设密码后重试。"
        )
    if ext == ".edat":
        # 已实现：``.eDat`` 是 ZIP（``SHCT.txt`` 声明 + KM/PZ/YE 等文本表）。
        # 未加密可直接读；加密包需导出时人工设置的口令（口令不随安装文件保存）。
        from workbench.data.edat import find_readable_sibling, load_from_edat
        from workbench.data.loader import EncryptedInputError
        from workbench.data.provenance import PROVENANCE_NOTES_KEY, provenance_notes_frame

        reader_label = "EdatReader(SH2.1/ZIP)"
        try:
            ledger = load_from_edat(path, password=password)
        except EncryptedInputError as exc:
            sibling = find_readable_sibling(path) if allow_fallback else None
            if sibling is None:
                raise UnsupportedVendorError(str(exc)) from exc
            logger.warning("[导入] %s 加密不可读，自动改读同账套副本 %s", path.name, sibling.name)
            ledger = _read_alternative(sibling, password)
            ledger.source = f"{path} → {sibling}（自动降级）"
            ledger.extras.setdefault(PROVENANCE_NOTES_KEY, provenance_notes_frame(
                str(path), "ZipCrypto 加密且未提供口令，改读同名可读副本"))
            # 读取器标识必须反映**实际读的那份数据**，否则留痕会误导
            reader_label = (f"EdatReader(SH2.1/ZIP)→自动降级"
                            f"[{_alternative_label(sibling)}]")
        return reader_label, _ledger_to_tables(ledger), ledger.summary(), ledger
    if ext == ".txt":
        raise UnsupportedVendorError(
            f"{path.name}: 厂商文本中间库格式解析器未实现（无损解析需厂商文件头字典）。"
        )
    raise UnsupportedVendorError(f"无可用读取器: {path.name}（suffix={ext or '无'}）")


def _password_hit_frame(vendor_name: str):
    """默认口令命中留痕（**只记厂商名，不记口令明文**）。"""
    import pandas as pd

    return pd.DataFrame([{"default_password_vendor": vendor_name,
                          "note": "口令由厂商定义声明并在本次连接中使用，未写入报告"}])


def _alternative_label(path: Path) -> str:
    """副本形态 → 读取器短标识（供留痕写明"实际读了什么"）。"""
    return {
        ".ecpa": "EcpaAdapter(Jet/ACE)",
        ".eadt": "EadtAdapter(Jet/ACE)",
        ".xlsx": "XlsxAdapter",
        ".xlsm": "XlsxAdapter",
    }.get(path.suffix.lower(), "UnknownReader")


def _read_alternative(path: Path, password: Optional[str]):
    """按扩展名读取"同账套可读副本"（供 ``.eDat`` 自动降级使用）。"""
    ext = path.suffix.lower()
    if ext == ".ecpa":
        from workbench.data.ecpa_adapter import load_from_ecpa

        return load_from_ecpa(path, db_password=password)
    if ext in (".eadt", ".mdb"):
        from workbench.data.loader import load_from_eadt

        return load_from_eadt(path, db_password=password)
    if ext in (".xlsx", ".xlsm", ".xls"):
        from workbench.data.xlsx_adapter import load_from_xlsx

        return load_from_xlsx(path)
    raise UnsupportedVendorError(f"副本形态无读取器: {path.name}（suffix={ext or '无'}）")


def _write_dataset(tables: dict[str, list[dict]], out_dir: Path) -> list[str]:
    """把映射后的表写为规范化 JSONL 数据集，返回写出的文件名列表。

    核心实体（键为实体 attr，如 ``accounts``）按 :data:`ENTITY_FILES` 写**正式文件名**
    （``AccountCode.jsonl`` 等），保证 ``load_from_jsonl`` 能原样读回；其余表沿用
    表名清洗逻辑（含已经是正式表名的键，如原始表包中的 ``AccountCode``）。
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    for name, rows in tables.items():
        filename = ENTITY_FILES.get(name)
        if filename is None:
            safe = re.sub(r"[^\w.\-]+", "_", name) or "table"
            filename = f"{safe}.jsonl"
        target = out_dir / filename
        with target.open("w", encoding="utf-8") as handle:
            for row in rows:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        written.append(target.name)
    return sorted(written)


# --------------------------------------------------------------------------- #
# 统一入口
# --------------------------------------------------------------------------- #
def import_account_set(
    source: str | Path,
    *,
    vendor: Optional[VendorInterface] = None,
    out_dir: Optional[str | Path] = None,
    password: Optional[str] = None,
    mapper: Optional[FourLayerMapper] = None,
    allow_fallback: bool = True,
) -> ImportResult:
    """统一导入入口：识别厂商 → 用对应读取器读取 → 四层映射 → 规范化数据集 + 报告。

    :param allow_fallback: 加密 ``.eDat`` 是否允许**自动改读同账套可读副本**（默认允许；
        ``False`` 时保持"缺口令即报错"的严格口径）。降级事实写入取数留痕。
    :raises VendorError: 厂商/格式识别不出。
    :raises UnsupportedVendorError: 厂商标记为不受支持，或读取器已知受限。
    :returns: :class:`ImportResult` 导入报告。
    """
    start = time.perf_counter()
    path = Path(source)
    resolved_vendor = vendor if vendor is not None else detect_vendor(path)
    if resolved_vendor is None:
        raise VendorError(
            f"无法识别厂商/格式: {path.name}（suffix={path.suffix or '无'}）；"
            "未匹配任何已登记厂商接口，拒绝臆测。"
        )
    if not resolved_vendor.supported:
        raise UnsupportedVendorError(f"{resolved_vendor.name}: {resolved_vendor.notes}")

    reader_name, tables, entity_rows, ledger = _read_source(
        path, password, allow_fallback=allow_fallback)
    active_mapper = mapper if mapper is not None else FourLayerMapper()
    interface = active_mapper.profile_for_vendor(resolved_vendor)
    mapped = active_mapper.map_tables(tables, interface=interface)

    provenance: dict = {}
    coding_system: dict = {}
    if ledger is not None:
        from workbench.data.provenance import build_provenance

        provenance = build_provenance(
            path, ledger, reader_name,
            vendor=getattr(resolved_vendor, "name", None))
        try:
            from workbench.engine.coding_system import detect_coding_system

            coding_system = detect_coding_system(ledger).to_dict()
        except Exception as exc:  # 检测失败不应阻断导入（留痕里如实记原因）
            logger.warning("[导入] 编码体系检测失败：%s", exc)
            coding_system = {"system_id": "unknown", "confidence": 0.0,
                             "evidence": {"error": str(exc)}, "template_advice": []}

    dataset_files: list[str] = []
    out_path: Optional[str] = None
    if out_dir is not None:
        out_path = str(Path(out_dir))
        dataset_files = _write_dataset(mapped.tables, Path(out_dir))

    result = ImportResult(
        vendor=resolved_vendor,
        reader=reader_name,
        source=str(path),
        supported=True,
        source_table_count=len(tables),
        mapped_table_count=mapped.mapped_table_count,
        mapped_field_count=mapped.mapped_field_count,
        unmapped=mapped.unmapped,
        convert_pending=mapped.convert_pending,
        elapsed_sec=round(time.perf_counter() - start, 4),
        out_dir=out_path,
        dataset_files=dataset_files,
        limitation="",
        entity_rows=entity_rows,
        provenance=provenance,
        coding_system=coding_system,
    )
    if out_dir is not None:
        _write_import_report(result, Path(out_dir))
    return result


def _write_import_report(result: ImportResult, out_dir: Path) -> str:
    """把导入报告（含取数留痕）写为 ``out_dir/import_report.json``。"""
    target = out_dir / "import_report.json"
    target.write_text(
        json.dumps(result.to_dict(), ensure_ascii=False, indent=2, default=str),
        encoding="utf-8")
    return target.name
