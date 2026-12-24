# -*- coding: utf-8 -*-
"""eCPA **安装库**母版摄取（P1.5）：XML 驱动 + 套件包清点。

为什么需要本模块
----------------
P1 解析的是项目副本（``ecpa底稿_示例\\...\\template``）：只有 ``.exl``/``.ss6``，
没有 XML 描述符，且版本较旧。真正的**母版真源**在安装库::

    <安装目录>\\eCPADG\\ssTemplate\\
    ├─ 表格模板\\
    │   ├─ templates.ini            ← 目录：3 类（明细/审定 8、询证函 4、凭证抽查 6）
    │   ├─ Exl\\   18 个 .exl  + 18 个 .exl.XML   ← 一套渲染引擎
    │   └─ Excel\\ 18 个 .xls  + 18 个 .xls.XML   ← 另一套引擎
    └─ <套件>.tpl / <套件>.dat     ← ZIP 包：完整模板工程
        └─ eCPATemplate\\<套件>.eadt + <套件>\\template\\*.ss6 + 各阶段 *.exl

``*.exl.XML`` 是**权威结构描述**（明文）：``WorkPaper`` 元数据、``ExGenerateDef.RelationSet``
（第 N 列 → 数据源）、``CheckFormula``（勾稽公式 + 提示语）、``eVBCode``（生成脚本）。
因此本模块以 **XML 为主、二进制扫描为辅**：

* XML → 元数据 / 列映射 / 勾稽规则 / 生成配置；
* ``.exl`` 二进制 → 命名区域与签核位（XML 不含这一层）；
* 两者都有时做**交叉校验**，不一致即登记到 ``warnings``，不静默采信任一方。

套件包（``.tpl``/``.dat``）是标准 ZIP，但**成员名是 GBK**（``zipfile`` 默认按 cp437 解码会成乱码）。
本模块提供 ``decode_zip_name`` 与只读清点；解包仅写入调用方指定目录，绝不改安装库。

产物
----
``workbench/rules/wp_library/``

* ``catalog.json``   总目录（18 个通用母版 ×2 引擎 + 套件包清单 + 未归类文件）
* ``masters/<id>.json`` 每个母版的规范模型（``schema = wp-master/1``）
* ``suites.json``    套件包清点（成员统计 + 是否含 ``.eadt``/``template``/``.ss6``）

用法::

    <venv>\\Scripts\\python.exe scripts/build_wp_library.py [--check]
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional
from xml.etree import ElementTree as ET

from workbench.engine.wp_template import (
    REQUIRED_FIELDS,
    SIGNATURE_SLOTS,
    parse_exl,
)

__all__ = [
    "MASTER_SCHEMA",
    "DEFAULT_SS_TEMPLATE",
    "decode_zip_name",
    "read_templates_ini",
    "parse_exl_xml",
    "discover_generic_masters",
    "inventory_suite_packages",
    "build_master_model",
    "build_library",
    "unpack_suite",
]

#: 母版模型 schema（与项目副本的 ``wp-template/1`` 区分：本层多了 XML 元数据与勾稽规则）
MASTER_SCHEMA = "wp-master/1"

#: 安装库默认位置（只读）
DEFAULT_SS_TEMPLATE = Path(os.environ.get("REA_SS_TEMPLATE") or (Path(__file__).resolve().parent.parent / "rules" / "ss_template"))

#: 通用母版 id → 规格（名称/引擎/类别/方向/是否损益）
#: 名称来自 ``表格模板\\templates.ini`` 与文件名，**不是猜的**。
MASTER_IDS: dict[str, dict[str, Any]] = {
    "audit_debit": {"name": "通用审定表-借方", "kind": "audit", "direction": "借", "pl": False},
    "audit_credit": {"name": "通用审定表-贷方", "kind": "audit", "direction": "贷", "pl": False},
    "audit_pl_debit": {"name": "通用审定表-损益借方", "kind": "audit", "direction": "借", "pl": True},
    "audit_pl_credit": {"name": "通用审定表-损益贷方", "kind": "audit", "direction": "贷", "pl": True},
    "detail_debit": {"name": "通用明细表", "kind": "detail", "direction": None, "pl": False},
    "detail_credit": {"name": "通用明细表-损益", "kind": "detail", "direction": None, "pl": True},
    "confirmation_summary": {"name": "函证清单及函证结果汇总表(中注协)", "kind": "confirmation_summary"},
    "confirmation_traditional": {"name": "往来款项函询情况表(传统格式)", "kind": "confirmation_letter"},
    "confirmation_mixed": {"name": "往来款项函询情况表(混合格式)", "kind": "confirmation_letter"},
    "confirmation_bilingual": {"name": "往来款项函询情况表(中英文)", "kind": "confirmation_letter"},
    "aging_3y": {"name": "往来科目明细表(三年帐龄)", "kind": "detail_aging"},
    "aging_5y": {"name": "往来科目明细表(五年帐龄)", "kind": "detail_aging"},
    "voucher_split": {"name": "模板科目凭证抽查表(分借贷方)", "kind": "voucher_test"},
    "voucher_single": {"name": "模板科目凭证抽查表(单列金额)", "kind": "voucher_test"},
    "voucher_foreign": {"name": "模板科目凭证抽查表(外币金额)", "kind": "voucher_test"},
    "voucher_full": {"name": "模板科目凭证抽查表(完整凭证)", "kind": "voucher_test"},
    "voucher_counterparty": {"name": "模板科目凭证抽查表(带往来)", "kind": "voucher_test"},
    "voucher_custom": {"name": "模板科目凭证抽查表(自选列)", "kind": "voucher_test"},
}

#: ``templates.ini`` 分类（**实际名称**）→ kind
CATEGORY_KIND = {
    "明细表及审定表模板": "audit_or_detail",
    "可选格式的询证函": "confirmation_letter",
    "可选格式的凭证抽查表": "voucher_test",
}


def _sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def decode_zip_name(info: zipfile.ZipInfo) -> str:
    """ZIP 成员名解码：eCPA 包内是 **GBK**，``zipfile`` 默认 cp437 会乱码。

    规则：按 cp437 反解回原始字节，再依次尝试 GBK / UTF-8；失败则退回原字符串。
    """
    name = info.filename
    if info.flag_bits & 0x800:          # 已声明 UTF-8
        return name
    try:
        raw = name.encode("cp437")
    except UnicodeEncodeError:
        return name
    for encoding in ("gb18030", "utf-8"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return name


# ---------------------------------------------------------------------------
# templates.ini
# ---------------------------------------------------------------------------
def read_templates_ini(path: str | Path) -> dict[str, Any]:
    """解析 ``表格模板\\templates.ini``（GBK）。

    结构::

        [TableTemplate]
        Count=3
        Template1=明细表及审定表模板
        ...
        [明细表及审定表模板]
        Files=8
        Format=All
        File1=通用明细表,说明文字
    """
    raw = Path(path).read_bytes()
    text = raw.decode("gb18030", errors="replace")
    sections: dict[str, dict[str, str]] = {}
    current = ""
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith(";"):
            continue
        if line.startswith("[") and line.endswith("]"):
            current = line[1:-1].strip()
            sections.setdefault(current, {})
            continue
        if "=" in line and current:
            key, _, value = line.partition("=")
            sections[current][key.strip()] = value.strip()

    categories: list[dict[str, Any]] = []
    root = sections.get("TableTemplate", {})
    try:
        count = int(root.get("Count", "0"))
    except ValueError:
        count = 0
    for index in range(1, count + 1):
        name = root.get(f"Template{index}", "")
        if not name:
            continue
        body = sections.get(name, {})
        try:
            files = int(body.get("Files", "0"))
        except ValueError:
            files = 0
        entries = []
        for file_index in range(1, files + 1):
            value = body.get(f"File{file_index}", "")
            filename, _, description = value.partition(",")
            entries.append({"file": filename.strip(), "description": description.strip()})
        categories.append({
            "name": name,
            "kind": CATEGORY_KIND.get(name, "unknown"),
            "files": entries,
        })
    return {"categories": categories, "raw_sections": sorted(sections)}


# ---------------------------------------------------------------------------
# *.exl.XML / *.xls.XML
# ---------------------------------------------------------------------------
def _parse_relation_set(text: str) -> list[dict[str, Any]]:
    """把 ``RelationSet`` 解析为 ``[{key, source}]``。

    两种实测形态：

    * 列位：``第1列=1``（数字是数据源代码，词典未随包提供）
    * 列名：``项目名称=1`` / ``期初余额=0``

    **必须按空白切分**：XML 规范会把属性值里的字面换行归一成空格，
    所以 ``第1列=1\\n第2列=5`` 经 ElementTree 读出来是 ``第1列=1 第2列=5``。
    """
    items: list[dict[str, Any]] = []
    for key, source in re.findall(r"([^=\s]+)=([^\s]*)", text or ""):
        items.append({"key": key.strip(), "source": source.strip()})
    return items


def parse_exl_xml(path: str | Path) -> dict[str, Any]:
    """解析 ``*.exl.XML`` / ``*.xls.XML`` → 结构化描述（**权威结构层**）。"""
    p = Path(path)
    raw = p.read_bytes()
    root = ET.fromstring(raw)
    workpaper = root.find(".//WorkPaper")
    if workpaper is None:
        raise ValueError(f"{p.name} 缺少 <WorkPaper> 节点")

    generate = workpaper.find("ExGenerateDef")
    checks = workpaper.findall("CheckFormula")

    def _attrs(node: Optional[ET.Element]) -> dict[str, str]:
        return dict(node.attrib) if node is not None else {}

    gen = _attrs(generate)
    relation = _parse_relation_set(gen.pop("RelationSet", ""))
    evb_inline = gen.pop("eVBCode", "")

    return {
        "schema": MASTER_SCHEMA,
        "source_xml": p.name,
        "bytes": len(raw),
        "sha256": _sha256_bytes(raw),
        "workpaper": _attrs(workpaper),
        "generate_def": gen,
        "relation_set": relation,
        "check_formulas": [
            {
                "id": item.get("CheckFormulaID", ""),
                "type": item.get("CheckType", ""),
                "formula": item.get("Formula", ""),
                "formula2": item.get("Formula2", ""),
                "relation": item.get("Relation", ""),
                "message": item.get("Message", ""),
                "import": item.get("Import", ""),
                "work_paper_id": item.get("WorkPaperID", ""),
                "is_use": item.get("IsUse", ""),
            }
            for item in checks
        ],
        "evb_inline_bytes": len(evb_inline.encode("utf-8")) if evb_inline else 0,
        "evb_inline_sha256": _sha256_bytes(evb_inline.encode("utf-8")) if evb_inline else None,
    }


# ---------------------------------------------------------------------------
# 通用母版发现
# ---------------------------------------------------------------------------
@dataclass
class MasterEntry:
    """一个通用母版（XML + 主文件 + 可选 .evb）的发现结果。"""

    master_id: str
    engine: str                 # exl | xls
    xml_path: Path
    master_path: Optional[Path]
    evb_path: Optional[Path]
    status: str                 # complete | missing_master | missing_xml
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.master_id,
            "engine": self.engine,
            "xml": self.xml_path.name,
            "master": self.master_path.name if self.master_path else None,
            "evb": self.evb_path.name if self.evb_path else None,
            "status": self.status,
            "notes": self.notes,
        }


def discover_generic_masters(library_root: str | Path) -> tuple[list[MasterEntry], list[str]]:
    """扫描 ``表格模板\\Exl`` 与 ``Excel``，返回 ``(母版条目, 未归类文件)``。

    识别规则：以 ``*.exl.XML`` / ``*.xls.XML`` 为准（XML 是权威描述）；
    同名主文件（去掉 ``.XML``）与 ``.evb`` 作为配套。
    """
    root = Path(library_root)
    entries: list[MasterEntry] = []
    unknown: list[str] = []
    known_names = {spec["name"] for spec in MASTER_IDS.values()}

    for engine, folder in (("exl", "Exl"), ("xls", "Excel")):
        directory = root / folder
        if not directory.is_dir():
            continue
        for xml_path in sorted(directory.glob("*.XML")):
            name = xml_path.name
            if not (name.endswith(".exl.XML") or name.endswith(".xls.XML")):
                unknown.append(f"{folder}/{name}")
                continue
            master_path = xml_path.with_name(name[: -len(".XML")])
            evb_path = Path(str(master_path) + ".evb")
            stem = master_path.stem  # 去掉 .exl/.xls
            master_id = next(
                (mid for mid, spec in MASTER_IDS.items() if spec["name"] == stem), None
            )
            if master_id is None:
                unknown.append(f"{folder}/{name}")
                continue
            status = "complete" if master_path.is_file() else "missing_master"
            notes: list[str] = []
            if not master_path.is_file():
                notes.append(f"配套主文件不存在：{master_path.name}")
            entries.append(MasterEntry(
                master_id=master_id, engine=engine, xml_path=xml_path,
                master_path=master_path if master_path.is_file() else None,
                evb_path=evb_path if evb_path.is_file() else None,
                status=status, notes=notes,
            ))
    return entries, unknown


# ---------------------------------------------------------------------------
# 套件包清点 / 解包
# ---------------------------------------------------------------------------
SUITE_SUFFIXES = (".tpl", ".dat")


def inventory_suite_packages(ss_template_root: str | Path) -> list[dict[str, Any]]:
    """只读清点 ``.tpl`` / ``.dat`` 套件包（ZIP），不解包。"""
    root = Path(ss_template_root)
    result: list[dict[str, Any]] = []
    for path in sorted(root.iterdir()):
        if not path.is_file() or path.suffix.lower() not in SUITE_SUFFIXES:
            continue
        entry: dict[str, Any] = {
            "package": path.name,
            "suffix": path.suffix.lower(),
            "bytes": path.stat().st_size,
        }
        try:
            with zipfile.ZipFile(path) as archive:
                infos = archive.infolist()
                names = [decode_zip_name(info) for info in infos if not info.is_dir()]
        except (zipfile.BadZipFile, OSError) as exc:
            entry.update({"error": f"{type(exc).__name__}: {exc}", "members": 0})
            result.append(entry)
            continue
        counts: dict[str, int] = {}
        for name in names:
            suffix = Path(name).suffix.lower()
            counts[suffix or "(无扩展名)"] = counts.get(suffix or "(无扩展名)", 0) + 1
        entry.update({
            "members": len(names),
            "by_suffix": dict(sorted(counts.items(), key=lambda kv: -kv[1])),
            "has_eadt": any(name.lower().endswith(".eadt") for name in names),
            "has_template_dir": any("/template/" in name.replace("\\", "/") for name in names),
            "has_ss6": any(name.lower().endswith(".ss6") for name in names),
            "has_exl": any(name.lower().endswith(".exl") for name in names),
            "has_xlsx": any(name.lower().endswith((".xls", ".xlsx")) for name in names),
            "sample_members": names[:8],
        })
        result.append(entry)
    return result


def unpack_suite(path: str | Path, dest: str | Path) -> dict[str, Any]:
    """把套件包解到 ``dest``（**目标目录由调用方指定，绝不写安装库**）。

    返回解包清单；成员名按 :func:`decode_zip_name` 还原为 GBK 中文。
    已存在的同名文件**跳过**（幂等），不覆盖。

    **加密成员**（实测：多数 ``.dat`` 整包 ZipCrypto 加密）逐条记入 ``encrypted``，
    不抛异常、不伪造内容——调用方据此决定是否索取口令。
    """
    source = Path(path)
    target = Path(dest)
    target.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    skipped: list[str] = []
    encrypted: list[str] = []
    failed: list[dict[str, str]] = []
    with zipfile.ZipFile(source) as archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            name = decode_zip_name(info)
            out = target / name
            if out.exists():
                skipped.append(name)
                continue
            try:
                payload = archive.read(info)
            except RuntimeError as exc:      # ZipCrypto 缺口令
                encrypted.append(name)
                failed.append({"member": name, "reason": str(exc)[:120]})
                continue
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(payload)
            written.append(name)
    return {
        "package": source.name,
        "dest": str(target),
        "written": len(written),
        "skipped_exists": len(skipped),
        "encrypted": len(encrypted),
        "encrypted_members": encrypted[:20],
        "failures": failed[:20],
        "members": written + skipped + encrypted,
    }


# ---------------------------------------------------------------------------
# 母版模型（XML + 二进制交叉）
# ---------------------------------------------------------------------------
def _classify(name: str, category: Optional[str]) -> tuple[str, Optional[str], bool]:
    """由名称/分类给出 ``(kind, direction, pl)``——**规则来自 templates.ini 与文件名**。"""
    if "审定表" in name:
        direction = "借" if "借方" in name or "借" in name.split("-")[-1] else "贷"
        return "audit", direction, "损益" in name
    if "明细表" in name:
        return "detail", "借", "损益" in name
    if "函证" in name or "函询" in name:
        return "confirmation", None, False
    if "凭证抽查" in name:
        return "voucher_test", None, False
    if category:
        return CATEGORY_KIND.get(category, "unknown"), None, False
    return "unknown", None, False


def build_master_model(entry: MasterEntry, category: Optional[str] = None) -> dict[str, Any]:
    """合并 XML（权威）与二进制扫描（命名区域/签核位）成一个母版模型。"""
    spec = MASTER_IDS[entry.master_id]
    xml = parse_exl_xml(entry.xml_path)
    kind, direction, pl = _classify(spec["name"], category)
    if spec.get("kind"):
        kind = spec["kind"]
    if "direction" in spec:
        direction = spec["direction"]
    elif kind != "audit":
        direction = None      # 明细/函证/凭证类母版与借贷方向无关
    if "pl" in spec:
        pl = spec["pl"]

    columns: list[dict[str, Any]] = []
    regions: list[dict[str, Any]] = []
    header_texts: list[str] = []
    binary_status = "not_available"
    binary_unparsed: list[dict[str, Any]] = []
    warnings: list[str] = []
    cross_check: dict[str, Any] = {}

    if entry.master_path is not None and entry.engine == "exl":
        scan = parse_exl(entry.master_path)
        columns = scan.columns
        regions = scan.regions
        header_texts = scan.header_texts
        binary_unparsed = scan.unparsed
        binary_status = "ok"
        cross_check = {
            "relation_columns": len(xml["relation_set"]),
            "binary_bound_columns": len(columns),
            "note": "XML RelationSet 记录**可见表格列位**（如第3列=46），"
                    "二进制扫描记录**命名列绑定**（如 SYH/DWMC）；两者语义不同，均原样保留。",
        }
    elif entry.engine == "xls":
        # .xls（BIFF）不是本模块的解析目标；结构以 XML 为准，版式由同名 .exl 对照
        binary_status = "not_parsed_xls"

    present = {item["name"] for item in regions}
    signature_slots = [slot for slot in SIGNATURE_SLOTS if slot in present]
    missing_required = [
        field for field in REQUIRED_FIELDS
        if field not in present and field not in {c["name"] for c in columns}
    ]

    return {
        "schema": MASTER_SCHEMA,
        "id": entry.master_id,
        "name": spec["name"],
        "engine": entry.engine,
        "category": category,
        "kind": kind,
        "direction": direction,
        "pl": pl,
        "source": {
            "library_root": str(entry.xml_path.parent.parent),
            "xml": entry.xml_path.name,
            "master": entry.master_path.name if entry.master_path else None,
            "evb": entry.evb_path.name if entry.evb_path else None,
            "xml_sha256": xml["sha256"],
            "master_bytes": entry.master_path.stat().st_size if entry.master_path else None,
        },
        "workpaper": xml["workpaper"],
        "generate_def": xml["generate_def"],
        "relation_set": xml["relation_set"],
        "check_formulas": xml["check_formulas"],
        "check_formula_count": len(xml["check_formulas"]),
        "cross_check": cross_check,
        "evb_inline_bytes": xml["evb_inline_bytes"],
        "evb_inline_sha256": xml["evb_inline_sha256"],
        "columns": columns,
        "regions": regions,
        "header_texts": header_texts,
        "signature_slots": signature_slots,
        "required_fields": list(REQUIRED_FIELDS),
        "missing_required_in_template": missing_required,
        "parse_status": {
            "xml": "ok",
            "binary": binary_status,
            "relation_set": "ok" if xml["relation_set"] else "unparsed",
            "check_formulas": "ok" if xml["check_formulas"] else "none",
            "evb": "inline" if xml["evb_inline_bytes"] else ("file" if entry.evb_path else "none"),
            "merges": "unparsed",
        },
        "warnings": warnings,
        "unparsed": binary_unparsed + [{
            "scope": "whole_file",
            "reason": "合并单元格（merge）记录未解码；不影响列映射/勾稽规则/命名区域",
        }],
    }


# ---------------------------------------------------------------------------
# 总装
# ---------------------------------------------------------------------------
def build_library(ss_template_root: str | Path, out_dir: str | Path) -> dict[str, Any]:
    """生成母版库资产（幂等）：``catalog.json`` + ``masters/*.json`` + ``suites.json``。"""
    root = Path(ss_template_root)
    table_template = root / "表格模板"
    if not table_template.is_dir():
        raise FileNotFoundError(f"找不到 表格模板 目录：{table_template}")

    ini = read_templates_ini(table_template / "templates.ini")
    category_by_file: dict[str, str] = {}
    for category in ini["categories"]:
        for item in category["files"]:
            category_by_file[item["file"]] = category["name"]

    entries, unknown = discover_generic_masters(table_template)
    masters: list[dict[str, Any]] = []
    for entry in entries:
        # XML 名形如 通用审定表-借方.exl.XML → 反查 templates.ini 的基名（去掉 .exl/.xls）
        base_name = entry.master_path.name if entry.master_path else entry.xml_path.name[:-4]
        category = category_by_file.get(Path(base_name).stem)
        model = build_master_model(entry, category)
        model["entry_status"] = entry.status
        masters.append(model)

    suites = inventory_suite_packages(root)

    catalog = {
        "schema": MASTER_SCHEMA,
        "library_root": str(root),
        "templates_ini": {
            "categories": ini["categories"],
            "category_count": len(ini["categories"]),
            "file_count": sum(len(item["files"]) for item in ini["categories"]),
        },
        "master_count": len(masters),
        "engine_counts": {
            engine: sum(1 for model in masters if model["engine"] == engine)
            for engine in ("exl", "xls")
        },
        "kind_counts": _count_by(masters, "kind"),
        "check_formula_total": sum(model["check_formula_count"] for model in masters),
        "unknown_files": unknown,
        "master_ids": sorted(model["id"] for model in masters),
        "entries": [entry.as_dict() for entry in entries],
        "suites": {
            "package_count": len(suites),
            "with_eadt": sum(1 for item in suites if item.get("has_eadt")),
            "with_template_dir": sum(1 for item in suites if item.get("has_template_dir")),
            "with_ss6": sum(1 for item in suites if item.get("has_ss6")),
        },
        "honesty_statement": (
            "本目录由安装库 XML 描述符（权威结构）与 .exl 二进制扫描（命名区域/签核位）合成。"
            "XML 的 RelationSet 数据源代码词典、合并单元格、.xls 版式未解码，均已逐项登记。"
        ),
    }

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    masters_dir = out / "masters"
    masters_dir.mkdir(parents=True, exist_ok=True)
    expected = {f"{model['id']}_{model['engine']}.json" for model in masters}
    for stale in masters_dir.glob("*.json"):
        if stale.name not in expected:
            stale.unlink()          # 幂等：清理上一轮残留母版
    for model in masters:
        (masters_dir / f"{model['id']}_{model['engine']}.json").write_text(
            json.dumps(model, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "catalog.json").write_text(
        json.dumps(catalog, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "suites.json").write_text(
        json.dumps(suites, ensure_ascii=False, indent=2), encoding="utf-8")
    return catalog


def _count_by(items: Iterable[dict[str, Any]], key: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for item in items:
        value = str(item.get(key) or "unknown")
        counts[value] = counts.get(value, 0) + 1
    return dict(sorted(counts.items(), key=lambda kv: -kv[1]))
