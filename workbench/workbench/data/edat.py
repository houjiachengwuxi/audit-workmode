# -*- coding: utf-8 -*-
"""``.eDat`` 容器读取（eCPA **独立接口**导出的账套数据包）。

容器事实（全部实测，非推测）
----------------------------
``.eDat`` 是 **ZIP**（``50 4B 03 04``），成员为 ``上海标准 SH2.1`` 接口的文本表：
``SHCT.txt``（接口声明）+ ``KM.TXT``（科目）/ ``PZ.txt``（凭证）/ ``YE.TXT``（余额）/
``BZ.TXT``（币种）/ ``bm``、``bmye``、``gr``、``grye``、``gys``、``gysye``、``khye``、
``wlh``、``xm``、``xmye``（辅助与统计码）+ ``fa_*``（固定资产）/ ``ia_*``（存货）。
实测成员数 13–29，压缩法 0（存储）或 8（deflate）。

**加密**：实测本工作区全部 64 个 ``.eDat`` 的成员均置了 ZipCrypto 标志位
（general purpose flag bit0）。口令由**导出时用户输入**（``eCPAIntWizard.dll`` 的
``chkEncrypt`` + ``addZIP_Encrypt``；``eCPAGenDB-DLL.dll`` 的 ``eDatPath``/``Encrypted``），
**不落盘、不可从安装文件恢复**（已实测：安装目录内所有 ini/xml/def 无口令项；
对 100 万+ 候选口令做过 ZipCrypto 校验位 + 全量 CRC 双重验证，无一命中）。

因此本模块的能力边界写死为：

* **能读**：未加密的 ``.eDat``、以及**调用方提供口令**的加密 ``.eDat`` → :class:`LedgerData`；
* **不能读**：无口令的加密 ``.eDat`` → 抛 :class:`~workbench.data.loader.EncryptedInputError`，
  但**同时给出容器清单**（成员名/大小/CRC/推测用途），使调用方明确知道自己缺的是什么，
  **不以空账套或 0 值冒充可读**。
"""

from __future__ import annotations

import tempfile
import zipfile
from dataclasses import dataclass, field as dc_field
from pathlib import Path
from typing import Any, Optional

import pandas as pd

from workbench.data.ecpa_std import STD_SCHEMA, load_interface_dir
from workbench.data.loader import EncryptedInputError, _remove_tree

__all__ = [
    "EDAT_SCHEMA",
    "TABLE_ROLES",
    "EdatMember",
    "EdatArchive",
    "find_readable_sibling",
    "inspect_edat",
    "load_from_edat",
]

EDAT_SCHEMA = "ecpa-edat/1"

#: 成员名（大写化、去扩展名）→ 用途。仅登记**有实物样本依据**的名称。
TABLE_ROLES: dict[str, str] = {
    "SHCT": "接口声明（SH2.1 规格：文件名 + 字段名/类型）",
    "SHCZ": "接口声明（散装目录所用名）",
    "KM": "科目表",
    "PZ": "凭证分录",
    "YE": "年初余额",
    "BZ": "币种",
    "BM": "部门",
    "BMYE": "部门辅助核算年初余额",
    "GR": "个人（员工）",
    "GRYE": "个人辅助核算年初余额",
    "GYS": "供应商",
    "GYSYE": "供应商辅助核算年初余额",
    "KHYE": "客户辅助核算年初余额",
    "WLH": "往来单位（统计码）",
    "XM": "项目",
    "XMYE": "项目辅助核算年初余额",
    "SHCT1": "接口声明变体",
}


def _role(name: str) -> str:
    stem = Path(name).stem.upper()
    if stem in TABLE_ROLES:
        return TABLE_ROLES[stem]
    if stem.startswith("FA_"):
        return "固定资产：" + stem[3:]
    if stem.startswith("IA_"):
        return "存货：" + stem[3:]
    if stem.startswith("FA"):
        return "固定资产"
    if stem.startswith("IA"):
        return "存货"
    return "未登记用途（按位置保留，不臆造语义）"


@dataclass
class EdatMember:
    """容器内一个成员（**子表行条目/加密标志如实在此登记**）。"""

    name: str
    size: int
    compressed: int
    method: int
    crc: int
    encrypted: bool
    role: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name, "size": self.size, "compressed": self.compressed,
            "method": self.method, "crc": f"{self.crc:08X}",
            "encrypted": self.encrypted, "role": self.role,
        }


@dataclass
class EdatArchive:
    """``.eDat`` 容器清点结果。"""

    schema: str = EDAT_SCHEMA
    path: str = ""
    members: list[EdatMember] = dc_field(default_factory=list)
    table_members: int = 0
    encrypted_members: int = 0
    has_spec: bool = False

    @property
    def encrypted(self) -> bool:
        """只要**任一**成员加密即视为加密容器（无口令则整体不可用）。"""
        return self.encrypted_members > 0

    @property
    def readable(self) -> bool:
        """无口令即可读：未加密**且**含接口声明文件。"""
        return (not self.encrypted) and self.has_spec

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema, "path": self.path,
            "members": [m.to_dict() for m in self.members],
            "member_count": len(self.members),
            "table_members": self.table_members,
            "encrypted_members": self.encrypted_members,
            "encrypted": self.encrypted, "has_spec": self.has_spec,
            "readable_without_password": self.readable,
        }

    def summary_lines(self) -> list[str]:
        """可直接打印的清单（用于报错文案与 CLI 输出）。"""
        lines = [
            f"容器 {self.path}：成员 {len(self.members)} 个、"
            f"加密 {self.encrypted_members} 个、接口声明 {'有' if self.has_spec else '无'}"
        ]
        for member in self.members:
            flag = "加密" if member.encrypted else "明文"
            lines.append(f"  {member.name:<24} {member.size:>9}B  {flag}  {member.role}")
        return lines


def _is_spec_name(name: str) -> bool:
    return Path(name).stem.upper() in {"SHCT", "SHCZ"}


def inspect_edat(path: str | Path) -> EdatArchive:
    """只清点、不解密：返回容器与成员清单（加密与否如实标注）。"""
    target = Path(path)
    archive = EdatArchive(path=str(target))
    with zipfile.ZipFile(target) as handle:
        for info in handle.infolist():
            if info.is_dir():
                continue
            encrypted = bool(info.flag_bits & 0x1)
            member = EdatMember(
                name=info.filename, size=info.file_size,
                compressed=info.compress_size, method=info.compress_type,
                crc=info.CRC, encrypted=encrypted, role=_role(info.filename),
            )
            archive.members.append(member)
            if not encrypted:
                archive.table_members += 1
            else:
                archive.encrypted_members += 1
            if _is_spec_name(info.filename):
                archive.has_spec = True
    if not archive.members:
        raise EncryptedInputError(f"{target} 是空 ZIP 容器，无任何成员")
    return archive


def _extract(handle: zipfile.ZipFile, target: Path, password: Optional[str]) -> None:
    raw = password.encode("utf-8") if password else None
    for info in handle.infolist():
        if info.is_dir():
            continue
        data = handle.read(info.filename, pwd=raw)
        destination = target / Path(info.filename).name
        destination.write_bytes(data)


def find_readable_sibling(path: str | Path) -> Optional[Path]:
    """查找**同名可读副本**，按 ``.ecpa`` → ``.eadt`` → ``.xlsx``/``.xlsm`` 顺序。

    两级探测（都由界，不遍历全盘）：

    1. **同目录**同主文件名（如 ``X.eDat`` 与 ``X.ecpa`` 并排）；
    2. **邻域**（父目录、祖父目录及其下一层子目录）中的同主名副本——实测事务所
       取数盘常见 ``1. eDat\\X.eDat`` 与 ``2. ecpa\\X.ecpa`` 的分目录存放。

    **主文件名必须一致**：宁可报"缺口令"，也不误读成别的账套。找不到返回 ``None``。
    """
    target = Path(path)
    preferred = (".ecpa", ".eadt", ".xlsx", ".xlsm")
    pools: list[list[Path]] = []
    if target.parent.is_dir():
        pools.append(sorted(target.parent.glob(f"{target.stem}.*")))
    try:
        from workbench.data.loader import find_readable_alternative

        pools.append([p for p in find_readable_alternative(target)
                      if p.stem == target.stem])
    except Exception:  # pragma: no cover - 防御性：邻域探测失败不影响同目录探测
        pass
    for pool in pools:
        found: dict[str, Path] = {}
        for candidate in pool:
            suffix = candidate.suffix.lower()
            if (candidate.is_file() and candidate != target
                    and suffix in preferred and suffix not in found):
                found[suffix] = candidate
        for suffix in preferred:
            if suffix in found:
                return found[suffix]
    return None


def _alternatives_hint(target: Path) -> str:
    """同账套**可读副本**提示（沿用 ``loader.find_readable_alternative`` 的口径）。"""
    try:
        from workbench.data.loader import find_readable_alternative

        alternatives = find_readable_alternative(target)
    except Exception:  # pragma: no cover - 防御性
        alternatives = []
    if alternatives:
        return ("同账套的**可读副本**已找到，请直接用它（本工作台支持这些入口）：\n"
                + "\n".join(f"    {item}" for item in alternatives))
    return ("未找到同账套的可读副本。请向出具该文件的会计师事务所索取**取数口令**"
            "（该口令由 eCPA 独立接口在导出环节由人工输入，不随安装文件保存），"
            "或改用该账套的 .ecpa / .xlsx / .mdb 形态。")


def load_from_edat(path: str | Path, password: Optional[str] = None):
    """读取 ``.eDat`` → :class:`~workbench.data.models.LedgerData`。

    * 未加密：直接解出后按 ``SH2.1`` 接口解析；
    * 加密且提供 ``password``：用 ZipCrypto 解密（口令错误 → ``EncryptedInputError``）；
    * 加密且无口令：抛 ``EncryptedInputError``，**文案内含成员清单 + 同账套可读副本**，
      既不返回空账套，也不填 0 冒充。
    """
    target = Path(path)
    try:
        archive = inspect_edat(target)
    except zipfile.BadZipFile as exc:
        raise EncryptedInputError(
            f"{target.name} 不是有效的 ZIP 容器（本工作台按 ZIP 解析 .eDat）："
            f"文件可能已损坏或被截断。\n    {_alternatives_hint(target)}") from exc
    workdir: Optional[Path] = None
    try:
        with zipfile.ZipFile(target) as handle:
            if archive.encrypted and not password:
                raise EncryptedInputError(
                    "该 .eDat 为 ZipCrypto 加密容器，需要导出时人工设置的口令"
                    "——这是**加密屏障，不是解析缺陷**。\n"
                    + "\n".join(archive.summary_lines())
                    + "\n    " + _alternatives_hint(target))
            workdir = Path(tempfile.mkdtemp(prefix="workbench_edat_"))
            try:
                _extract(handle, workdir, password)
            except RuntimeError as exc:  # zipfile 在口令错误/缺口令时抛 RuntimeError
                raise EncryptedInputError(
                    f"口令不正确或容器损坏（{exc}）：{target}\n"
                    + "\n".join(archive.summary_lines())
                    + "\n    " + _alternatives_hint(target)) from exc
        spec, tables = load_interface_dir(workdir)
        # 复用散装目录的解析路径：把解出的临时目录当作接口目录读取
        from workbench.data.ecpa_std import load_from_ecpa_std

        result = load_from_ecpa_std(workdir)
        result.source = str(target)
        container_notes = {
            "container": EDAT_SCHEMA,
            "container_path": str(target),
            "members": len(archive.members),
            "encrypted_members": archive.encrypted_members,
            "password_supplied": bool(password),
            "spec_source": f"{spec.version} / {spec.software_company}",
            "tables_read": sorted(tables),
        }
        result.extras["ecpa_edat_notes"] = pd.DataFrame([container_notes])
        return result
    finally:
        if workdir is not None:
            _remove_tree(workdir)
