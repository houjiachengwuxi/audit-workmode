# -*- coding: utf-8 -*-
"""厂商接口手册：把 ``ecpa_interfaces.json``（122 家取数定义）变成**可查询、可导出**的现场知识。

审计现场的典型问题是：「客户用的是 XX 软件，账套文件长什么样？该用哪个接口程序导出？
导出的数据里科目/凭证/余额来自哪些表？」

本模块只回答**有证据**的部分：

* 厂商名、数据库类型、接口程序路径、向导声明（文件后缀/搜索分组）、注册信息（省份/行业）；
* 已**确证用途**的取数 SQL（科目表 / 凭证分录 / 年初余额 / 账套列表）——原样引用，不改写；
* 支持状态按**框架实际能力**分类（不是按厂商名猜的）：
  ``直读（格式级）`` / ``需数据库连接器（未接入）`` / ``需接口程序导出`` / ``restricted``（金蝶 .ais）。

**不执行**这些 SQL（它们面向厂商原始库，工作台不连第三方数据库）。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

__all__ = [
    "VendorManualEntry",
    "load_interfaces",
    "list_entries",
    "search_manual",
    "render_markdown",
    "CONFIRMED_ROLES",
]

_RULES_DIR = Path(__file__).resolve().parent.parent / "rules"
INTERFACES_PATH = _RULES_DIR / "ecpa_interfaces.json"

#: 「确证用途」的 role 白名单（其余 role 不进入手册正文）
CONFIRMED_ROLES = (
    "科目表 SQL",
    "凭证分录 SQL",
    "年初余额 SQL",
    "账套/单位列表 SQL",
)

_DB_DIRECT = {"access", "foxpro", "paradox", "dbase", "dbf"}
_DB_SERVER = {"oracle", "sybase", "sql server", "sqlserver", "db2", "informix"}

#: 口令掩码形态（源定义把口令值写成 ****，说明"有口令"但不给值）
_MASKED_PASSWORD = "****"

_VERSION_TAIL = re.compile(r"[\s\-_vV]?\d+(?:\.\d+)*(?:\s*(?:版本|版))?$")


@dataclass
class VendorManualEntry:
    """一家厂商接口的手册条目。"""

    name: str
    db_type: str = ""
    parameter: str = ""
    db_pass_declared: str = ""
    file_ext: str = ""
    wizard_type: str = ""
    search_group: str = ""
    registry_display: str = ""
    province: str = ""
    industry: str = ""
    supported_status: str = ""
    interface_files: list[str] = field(default_factory=list)
    items_summary: list[dict] = field(default_factory=list)

    @property
    def has_declared_password(self) -> bool:
        """源定义是否声明了库口令（值被掩码，不能直接使用）。"""
        return bool(self.db_pass_declared)

    def to_dict(self) -> dict[str, Any]:
        data = self.__dict__.copy()
        data["has_declared_password"] = self.has_declared_password
        return data


@lru_cache(maxsize=1)
def load_interfaces(path: Optional[str] = None) -> dict:
    """加载接口注册表（默认随包资产）。"""
    target = Path(path) if path else INTERFACES_PATH
    return json.loads(target.read_text(encoding="utf-8"))


def _normalize_path(value: str) -> str:
    return str(value or "").replace("/", "\\").strip().lower()


def _base_name(name: str) -> str:
    """去掉"接口/转换程序"等后缀与尾部版本号，用于同名多版本合并。"""
    text = str(name or "").strip()
    for suffix in ("接口", "转换程序", "软件接口", "接口程序"):
        if text.endswith(suffix):
            text = text[: -len(suffix)]
            break
    text = _VERSION_TAIL.sub("", text).strip(" -_")
    return text or str(name or "").strip()


def _status(db_type: str, file_ext: str, interface_file: str) -> str:
    """按框架**实际能力**给出支持状态（不按厂商名猜）。"""
    suffix = Path(str(interface_file or "")).suffix.lower()
    if ".ais" in str(file_ext or "").lower() or suffix == ".ais":
        return "restricted"
    db = str(db_type or "").strip().lower()
    if db in _DB_SERVER:
        return "需数据库连接器（未接入）"
    if db in _DB_DIRECT or suffix in (".mdb", ".dbf"):
        return "直读（格式级）"
    return "需接口程序导出"


def _pick(entry: dict, role: str) -> list[dict]:
    """抽取某 role 的已确证 Item（截断到 80 字，保留序号与原文）。"""
    picked: list[dict] = []
    for key, item in sorted((entry.get("items") or {}).items(), key=lambda kv: str(kv[0])):
        if not isinstance(item, dict):
            continue
        if item.get("role") != role:
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        picked.append({"序号": str(key), "role": role, "text": text[:80]})
    return picked


def list_entries(path: Optional[str] = None) -> list[VendorManualEntry]:
    """构建全部手册条目（按 ``_base_name`` 合并多版本）。"""
    payload = load_interfaces(path)
    interfaces = payload.get("interfaces") or []
    wizard = payload.get("wizard") or []
    registry = payload.get("registry") or []

    wizard_by_path = {_normalize_path(w.get("path")): w for w in wizard}
    registry_by_path = {_normalize_path(r.get("path")): r for r in registry}

    merged: dict[str, VendorManualEntry] = {}
    represented: set[str] = set()
    for entry in interfaces:
        name = str(entry.get("name") or "").strip()
        if not name:
            continue
        key = _base_name(name)
        target = merged.get(key)
        if target is None:
            target = VendorManualEntry(name=key)
            merged[key] = target

        alternative = str(entry.get("alternative") or "")
        interface_file = str(entry.get("file") or "")
        for path_value in (alternative, interface_file):
            if path_value:
                represented.add(_normalize_path(path_value))
        if interface_file and interface_file not in target.interface_files:
            target.interface_files.append(interface_file)

        wizard_row = (wizard_by_path.get(_normalize_path(alternative))
                      or wizard_by_path.get(_normalize_path(interface_file)) or {})
        registry_row = (registry_by_path.get(_normalize_path(interface_file))
                        or registry_by_path.get(_normalize_path(alternative)) or {})

        # 单值字段：取第一个非空（同名多版本时以先出现者为准，不臆造）
        for attr, value in (
            ("db_type", entry.get("db_type")),
            ("parameter", entry.get("parameter")),
            ("db_pass_declared", entry.get("db_pass_declared")),
            ("file_ext", wizard_row.get("file_ext")),
            ("wizard_type", wizard_row.get("type_name")),
            ("search_group", wizard_row.get("search_group")),
            ("registry_display", registry_row.get("display_name")),
            ("province", registry_row.get("province")),
            ("industry", registry_row.get("industry")),
        ):
            text = str(value or "").strip()
            if text and not getattr(target, attr):
                setattr(target, attr, text)

        for role in CONFIRMED_ROLES:
            target.items_summary.extend(_pick(entry, role))

        status = _status(target.db_type, target.file_ext, interface_file)
        if not target.supported_status or status == "restricted":
            target.supported_status = status

    # 仅有向导声明/注册声明、没有 .def.xml 取数定义的接口（如金蝶 KIS 标准版 *.ais）：
    # 同样要进手册——它们正是"账套文件长什么样、该用哪个接口程序"的答案来源。
    for row in wizard:
        path_value = _normalize_path(row.get("path"))
        if not path_value or path_value in represented:
            continue
        name = _base_name(str(row.get("type_name") or row.get("search_group") or ""))
        if not name:
            continue
        target = merged.setdefault(name, VendorManualEntry(name=name))
        target.file_ext = target.file_ext or str(row.get("file_ext") or "").strip()
        target.wizard_type = target.wizard_type or str(row.get("type_name") or "").strip()
        target.search_group = target.search_group or str(row.get("search_group") or "").strip()
        target.interface_files.append(str(row.get("path") or ""))
        target.supported_status = target.supported_status or _status(
            "", target.file_ext, target.interface_files[-1])
        represented.add(path_value)

    for row in registry:
        path_value = _normalize_path(row.get("path"))
        if not path_value or path_value in represented:
            continue
        name = _base_name(str(row.get("display_name") or ""))
        if not name:
            continue
        target = merged.setdefault(name, VendorManualEntry(name=name))
        target.registry_display = target.registry_display or str(row.get("display_name") or "")
        target.province = target.province or str(row.get("province") or "")
        target.industry = target.industry or str(row.get("industry") or "")
        target.interface_files.append(str(row.get("path") or ""))
        target.supported_status = target.supported_status or _status(
            "", target.file_ext, target.interface_files[-1])
        represented.add(path_value)

    # 排序：名称稳定，便于阅读与测试
    return [merged[key] for key in sorted(merged)]


def search_manual(query: str, path: Optional[str] = None,
                  limit: int = 50) -> list[VendorManualEntry]:
    """按软件名/接口名做大小写不敏感的包含匹配（空查询返回空列表）。"""
    text = str(query or "").strip().lower()
    if not text:
        return []
    hits = []
    for entry in list_entries(path):
        haystack = " ".join([
            entry.name, entry.wizard_type, entry.registry_display, entry.search_group,
            " ".join(entry.interface_files),
        ]).lower()
        if text in haystack:
            hits.append(entry)
            if len(hits) >= limit:
                break
    return hits


def _markdown_entry(entry: VendorManualEntry) -> list[str]:
    lines = [f"### {entry.name}", ""]
    rows = [
        ("数据库类型", entry.db_type),
        ("账套文件特征", entry.file_ext),
        ("接口程序", "、".join(entry.interface_files)),
        ("向导声明", entry.wizard_type),
        ("默认库口令", ("已声明（源文件掩码为 ****，需向厂商/事务所索取）"
                       if entry.has_declared_password else "未声明")),
        ("支持状态", entry.supported_status),
        ("注册信息", " / ".join(x for x in (entry.province, entry.industry) if x)),
        ("参数", entry.parameter),
    ]
    for label, value in rows:
        if value:
            lines.append(f"- **{label}**：{value}")
    if entry.items_summary:
        lines += ["", "**已确证的取数 SQL**（原样引用，工作台不执行）：", ""]
        for item in entry.items_summary:
            lines += [f"- {item['role']}（Item {item['序号']}）",
                      "", "```sql", item["text"], "```", ""]
    lines.append("")
    return lines


def render_markdown(entries: list[VendorManualEntry], out: str | Path) -> Path:
    """把手册条目渲染为 Markdown 文件（父目录自动创建），返回写出的路径。"""
    target = Path(out)
    target.parent.mkdir(parents=True, exist_ok=True)
    header = [
        "# eCPA 厂商接口手册",
        "",
        f"> 共 {len(entries)} 家。数据来自 eCPA 独立接口的厂商取数定义（.def.xml，"
        "base64 + 单字节 XOR 解码）与接口程序内嵌声明。",
        "> **SQL 面向厂商原始库，本工作台不执行**——它们只说明「科目/凭证/余额来自哪些表与字段」，"
        "供字段映射参考。",
        "",
    ]
    body: list[str] = []
    for entry in entries:
        body.extend(_markdown_entry(entry))
    target.write_text("\n".join(header + body), encoding="utf-8")
    return target
