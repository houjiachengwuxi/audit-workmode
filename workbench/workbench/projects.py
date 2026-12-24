# -*- coding: utf-8 -*-
"""审计项目（被审计单位 + 年度）发现与「项目切换」元数据。

背景
----
界面此前只能靠启动参数 ``--source`` 或 URL ``?source=`` 换账套，没有一个可点选的
「当前项目」。本模块按工作区目录结构自动列出项目，供 Web 顶栏下拉切换：

    projects/06_test/06.01_示例企业/      ← 项目目录
        2_电子账套/示例企业2025_底稿.eadt   ← 主数据源（底稿库）
        2_电子账套/示例企业2024.ecpa         ← 上年比较数

判定规则
--------
- 项目目录：``projects/06_test`` 下 ``NN.NN_客户名`` 形态的目录；或任一目录内存在
  ``2_电子账套``（内部约定）；``corpus/01_ecpa/ecpa_账套``、``corpus/01_ecpa/ecpa底稿_*``
  下的账套文件按「一个账套 = 一个项目」列出；
- 主数据源：优先 ``*.eadt``（含底稿层，界面才能显示底稿树），其次年度最新的
  ``.ecpa``；
- 年度：取文件名中的 ``20xx``；无年份时留空（界面显示"—"）；
- 只读：只做 ``stat`` 与少量 JSON 读取，不加载账套、不改任何文件。

环境变量 ``WORKBENCH_PROJECT_ROOTS``（``;`` 分隔）可覆盖扫描根目录。
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any, Iterable, Optional

from workbench.paths import out_dir

__all__ = [
    "discover_projects",
    "find_project",
    "project_for_source",
    "suggest_workpaper_source",
    "no_workpaper_reason",
    "clear_discover_cache",
    "ROOTS_CONFIG",
]

ROOT = Path(__file__).resolve().parents[1]      # 03_workbench
REPO = ROOT.parent.parent                              # 9.3_REA

#: 可作为账套的数据文件后缀
LEDGER_SUFFIXES = (".eadt", ".ecpa", ".edat", ".mdb")

#: 跳过扫描的目录名（缓存/产物/测试报告 + 隐藏工作区目录）
_SKIP_NAMES = {
    "__pycache__", ".venv", "node_modules", "运行产出", "workbuddy的测试结果与反馈",
    "输出", "导出", "程序执行", "template", ".git", ".trae",
    ".auditpine", ".workbuddy", ".pi",
}

#: 项目目录命名（06.01_客户名）
_PROJECT_DIR_RE = re.compile(r"^\d{2}\.\d{2}_.+")
#: 审计文号签名（客户根下的审计工作单元目录特征）
# 真实样本：4.1_项目承做_锡东林内审[2025]276号_2024年度财务审计
#           4.2_项目承做_锡东林内审〔2026〕109号_2025年度会计报表审计
# 半角/全角方括号都要匹配
_AUDIT_UNIT_SIGNATURE = re.compile(r"(?:\[\d{4}\]|〔\d{4}〕)\d+号")
#: 文件名中的年度
_YEAR_RE = re.compile(r"(20\d{2})(?:[-_.]\d{1,2})?")
#: 文件名尾部需要去掉的标记（底稿 / 备份 / 分隔符）
_TAIL_NOISE_RE = re.compile(r"[_\-\s]*(底稿|副本|备份)?$")


#: 扫描根配置文件（相对 ``03_workbench``）。
#:
#: 为什么需要：项目上下文（``project_root`` / 重要性目录 / 底稿输出目录）全靠扫描根
#: 命中项目目录；而扫描根原来只靠环境变量 ``WORKBENCH_PROJECT_ROOTS`` 注入。
#: 双击 ``启动*.bat`` 或裸 ``python scripts/serve_web.py`` 启动时不带该变量，
#: 项目根会变成空串，重要性门禁「莫名关闭」、产物写到全局 ``输出/``。
#: 固化到文件后，任何启动方式都一致；环境变量仍优先（测试/临时切换用）。
ROOTS_CONFIG = ROOT / "project_roots.json"


def _config_roots() -> list[Path]:
    """读 ``project_roots.json``（绝对路径原样；相对路径相对仓库根）。

    缺失/畸形 → 空列表（回落默认根，不报错）。
    """
    try:
        data = json.loads(ROOTS_CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    items = data.get("roots") if isinstance(data, dict) else data
    if not isinstance(items, list):
        return []
    out: list[Path] = []
    for item in items:
        text = str(item or "").strip()
        if not text:
            continue
        path = Path(text)
        out.append(path if path.is_absolute() else (REPO / path))
    return out


#: 项目发现结果缓存：``{roots 元组: (时间, 结果)}``
_DISCOVER_CACHE: dict[tuple, tuple[float, list[dict[str, Any]]]] = {}
#: 缓存有效期（秒）。
#: 项目目录变动很少；列表刷新点（``GET /api/projects``）会 ``force=True`` 主动重建，
#: 因此 TTL 可以放长，避免浏览底稿时周期性重扫目录（0.9s/次）。
DISCOVER_TTL = 300.0


def clear_discover_cache() -> None:
    """清空项目发现缓存（项目切换/新建后需要立即生效时调用）。"""
    _DISCOVER_CACHE.clear()


def _roots() -> list[Path]:
    raw = os.getenv("WORKBENCH_PROJECT_ROOTS", "")
    if raw.strip():
        return [Path(item.strip()) for item in raw.split(os.pathsep) if item.strip()]
    configured = _config_roots()
    if configured:
        return configured
    roots = [REPO / "projects" / "06_test", REPO / "corpus" / "01_ecpa" / "ecpa_账套"]
    roots.extend(sorted((REPO / "corpus" / "01_ecpa").glob("ecpa底稿_*")))
    return [path for path in roots if path.is_dir()]


def _iter_ledgers(root: Path, max_depth: int = 4) -> Iterable[Path]:
    """遍历根目录下的账套文件（限制深度，跳过缓存/产物目录）。"""
    base_depth = len(root.parts)
    for current, dirnames, filenames in os.walk(root):
        path = Path(current)
        if len(path.parts) - base_depth >= max_depth:
            dirnames[:] = []
        dirnames[:] = [name for name in dirnames
                       if name not in _SKIP_NAMES and not name.startswith(".")]
        for name in filenames:
            if Path(name).suffix.lower() in LEDGER_SUFFIXES:
                yield path / name


def _project_dir(ledger: Path, root: Path) -> Path:
    """账套文件所属的项目目录（优先 ``2_电子账套`` 的上级）。"""
    for parent in ledger.parents:
        if parent.name == "2_电子账套":
            return parent.parent
        if parent == root:
            break
    return ledger.parent


def _resolve_audit_unit_root(ledger: Path, root: Path) -> Path:
    """账套所属的审计工作单元目录（客户根下含审计文号的子目录）。

    真实样本::

        KJ20252390_示例企业/              ← 客户根
        ├── 4.1_项目承做_锡东林内审[2025]276号_2024年度财务审计/  ← 工作单元 A
        ├── 4.2_项目承做_锡东林内审[2026]109号_2025年度会计报表审计/  ← 工作单元 B
        └── 2_电子账套/2024年度审计账套（2025年已修改2024年账套）/   ← 版本化账套

    匹配策略：
    1. 先找客户根（``2_电子账套`` 的上级）；
    2. 在客户根的直接子目录中扫描含 ``[xxxx]xxx号`` / ``〔xxxx〕xxx号`` 签名的目录；
    3. 若账套路径中已含该签名，优先取路径上已命中的那个；
    4. 若有多个候选，取名字中与账套年度匹配（含相同 4 位年份）的那个；
    5. 都没命中 → 退回客户根。

    引擎唯一可写区 ``.auditpine/`` 落在审计工作单元目录下，
    而非客户根——因为同客户可能同时有多个年度的审计文号底稿。
    """
    client_root = _project_dir(ledger, root)

    # 1. 账套路径上是否已经带审计文号签名？（极端情况，一般不会）
    for parent in ledger.parents:
        if parent == client_root or parent == root:
            break
        if _AUDIT_UNIT_SIGNATURE.search(parent.name):
            return parent

    # 2. 扫描客户根直接子目录中的候选
    if not client_root.is_dir():
        return client_root
    candidates = [
        child for child in client_root.iterdir()
        if child.is_dir() and _AUDIT_UNIT_SIGNATURE.search(child.name)
    ]
    if not candidates:
        return client_root

    ledger_year = _year_of(ledger.stem)
    # 3. 优先匹配同年度的工作单元——用目录名里**最后一个** 4 位年份匹配，
    #    规避审计文号内年份（如 [2025]276号 先于 2024年度 出现）
    if ledger_year is not None:
        for cand in candidates:
            cand_years = re.findall(r"(20\d{2})", cand.name)
            # 最后一个 4 位年份通常是实际审计年度，而非文号编号
            if cand_years and int(cand_years[-1]) == ledger_year:
                return cand

    # 4. 只有一个候选就直接返回；多个时退回客户根（让用户手动选择）
    if len(candidates) == 1:
        return candidates[0]
    return client_root


def _client_of(name: str) -> str:
    """从文件名/目录名还原被审计单位名称。"""
    text = name.strip()
    text = _YEAR_RE.sub("", text).strip(" _-")
    text = _TAIL_NOISE_RE.sub("", text).strip(" _-")
    return text or name.strip()

def _year_of(name: str) -> Optional[int]:
    matched = _YEAR_RE.search(name)
    return int(matched.group(1)) if matched else None


def _company_of_dir(dirname: str) -> str:
    """``06.01_示例企业`` → ``示例企业``。"""
    return dirname.split("_", 1)[1] if "_" in dirname else dirname


def _fingerprint_dir(ledger_path: str) -> Optional[Path]:
    try:
        from workbench.engine.workpaper_editor import account_fingerprint

        return out_dir("生成底稿") / account_fingerprint(ledger_path)
    except Exception:  # noqa: BLE001 - 指纹失败不影响项目列表
        return None


def _generated_papers(ledger_path: str) -> int:
    """程序层已写入该账套的底稿张数（无生成层返回 0）。"""
    folder = _fingerprint_dir(ledger_path)
    if folder is None or not folder.is_dir():
        return 0
    return sum(1 for item in folder.glob("*.json") if not item.name.startswith("idx_"))


def _read_project_info(project_dir: Path) -> dict[str, Any]:
    """读取项目目录内的 ``项目信息*.json``（可选），用于期间/单位名称。"""
    if not project_dir.is_dir():
        return {}
    for path in sorted(project_dir.rglob("项目信息*.json")):
        if len(path.parts) - len(project_dir.parts) > 2:
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(payload, dict):
            return payload
    return {}


def _kind_label(kind: str) -> str:
    return {
        "eadt": "底稿账套库",
        "ecpa": "加密查证账套",
        "edat": "接口数据包",
        "mdb": "Access 账套",
        "xlsx": "Excel 备份账套",
        "jsonl": "紧凑数据集",
        "excel_dir": "余额表+序时账",
    }.get(kind, kind)


def _detect_kind(path: Path) -> str:
    try:
        from workbench.data.loader import detect_input_kind

        return str(detect_input_kind(path))
    except Exception:  # noqa: BLE001 - 不可识别时按后缀兜底
        return path.suffix.lower().lstrip(".")


def _project_from_group(key: str, ledgers: list[Path], root: Path,
                        *, scope: str = "project") -> Optional[dict[str, Any]]:
    """把同一「项目」的多个账套文件合成一条记录。"""
    if not ledgers:
        return None
    kinds = {path: _detect_kind(path) for path in ledgers}
    # 主数据源：底稿库优先（界面才有底稿树），其次年度最新
    ranked = sorted(
        ledgers,
        key=lambda p: (
            0 if kinds.get(p) == "eadt" else 1,
            -( _year_of(p.stem) or 0 ),
        ),
    )
    primary = ranked[0]
    project_dir = _project_dir(primary, root)
    # 审计工作单元目录（引擎可写区 .auditpine/ 落在这里）
    audit_unit_root = _resolve_audit_unit_root(primary, root)
    info = _read_project_info(project_dir)

    client = str(info.get("被审计单位") or "").strip()
    if not client:
        if _PROJECT_DIR_RE.match(project_dir.name):
            client = _company_of_dir(project_dir.name)
        else:
            client = _client_of(primary.stem)
    if not client:
        return None

    years = []
    seen_years: dict[int, dict[str, Any]] = {}
    for path in ledgers:
        year = _year_of(path.stem)
        if year is None:
            continue
        kind = kinds.get(path, "")
        item = {
            "year": year,
            "path": str(path),
            "kind": kind,
            "kind_label": _kind_label(kind),
            "name": path.name,
        }
        # 同一年有多个账套（.ecpa 与 _底稿.eadt）时保留底稿库：界面才有底稿树
        existing = seen_years.get(year)
        if existing is None or (kind == "eadt" and existing["kind"] != "eadt"):
            seen_years[year] = item
    years = sorted(seen_years.values(), key=lambda item: item["year"])

    year = _year_of(primary.stem) or (years[-1]["year"] if years else None)
    period = str(info.get("报告期间") or "").strip()
    if not period and year:
        period = f"{year}-01-01 至 {year}-12-31"
    label = f"{client} {year} 年度审计" if year else f"{client} 审计项目"

    fingerprint = _fingerprint_dir(str(primary))
    updated = ""
    try:
        stamps = [path.stat().st_mtime for path in ledgers]
        from datetime import datetime

        updated = datetime.fromtimestamp(max(stamps)).strftime("%Y-%m-%d %H:%M")
    except OSError:
        updated = ""

    warnings: list[str] = []
    if not any(kind == "eadt" for kind in kinds.values()):
        warnings.append("项目内无 .eadt 底稿库，底稿树可能为空")

    return {
        "id": key,
        "label": label,
        "client": client,
        "year": year,
        "period": period,
        "source": str(primary),
        "source_name": primary.name,
        "kind": kinds.get(primary, ""),
        "kind_label": _kind_label(kinds.get(primary, "")),
        "project_dir": str(project_dir) if project_dir.is_dir() else "",
        "audit_unit_root": str(audit_unit_root) if audit_unit_root.is_dir() else "",
        "has_workpapers": any(kind == "eadt" for kind in kinds.values()),
        "years": years,
        "generated_papers": _generated_papers(str(primary)),
        "fingerprint": fingerprint.name if fingerprint else "",
        "updated_at": updated,
        "scope": scope,
        "warnings": warnings,
    }


def discover_projects(roots: Optional[list[Path]] = None,
                      *, force: bool = False) -> list[dict[str, Any]]:
    """列出可切换的审计项目。

    项目 = 被审计单位 × 审计年度；同单位的多年账套（历史年度/期后）是
    该项目的数据输入，不是项目。两类来源合并：

    - ``scope="project"``：``06_test/NN.NN_客户`` 项目目录（含多年度账套）；
    - ``scope="ledger"`` ：``corpus/01_ecpa/ecpa_账套`` 等账套仓库，**按单位聚合**
      （同单位 2006–2023 逐年备份 → 一条记录，主数据源=底稿库优先>最新年度）。

    同客户同时存在项目目录与仓库账套时，项目目录为准，仓库中目录没有的
    年度并入其 ``years``（目录内文件是权威）。
    """
    roots = list(roots or _roots())
    # 性能（2026-12-04）：discover 会遍历扫描根（实测 0.9–1.0s／次，审计5部目录很大），
    # 而 ``record_for`` / ``project_out_root`` 在每次取底稿时都会调它——
    # 于是“看一张底稿”白等 2 秒以上。这里加短 TTL 缓存（默认 30s）；
    # 新建/移动项目目录后最多 30s 可见，或调用方传 ``force=True`` 立即重建。
    cache_key = tuple(str(p) for p in roots)
    now = time.monotonic()
    hit = _DISCOVER_CACHE.get(cache_key)
    if hit is not None and not force and (now - hit[0]) < DISCOVER_TTL:
        return hit[1]
    groups: dict[str, tuple[list[Path], Path, str]] = {}
    for root in roots:
        for ledger in _iter_ledgers(root):
            project_dir = _project_dir(ledger, root)
            in_project = bool(_PROJECT_DIR_RE.match(project_dir.name))
            if in_project:
                key = f"project::{project_dir}"
                scope = "project"
            else:
                # 账套仓库：按「单位」聚合——同单位多年账套是同一项目的
                # 历史年度输入，不得逐年裂变为多个项目（实测示例企业
                # 2006–2023 曾裂出 18 个项目）。
                client = _client_of(ledger.stem)
                key = f"unit::{client}"
                scope = "ledger"
            groups.setdefault(key, ([], root, scope))[0].append(ledger)

    records: list[dict[str, Any]] = []
    for key, (ledgers, root, scope) in groups.items():
        record = _project_from_group(key, ledgers, root, scope=scope)
        if record:
            records.append(record)

    # 项目目录优先；同客户的仓库聚合记录并入项目目录（吸收其独有年度）
    project_records = sorted(
        (r for r in records if r["scope"] == "project"),
        key=lambda item: -item["generated_papers"],
    )
    unit_records = {r["client"]: r for r in records if r["scope"] != "project"}
    projects: list[dict[str, Any]] = []
    for record in project_records:
        repo = unit_records.pop(record["client"], None)
        if repo is not None:
            record = _absorb_warehouse_years(record, repo)
        projects.append(record)
    projects.extend(unit_records.values())
    projects.sort(key=lambda item: (item["scope"] != "project", item["client"],
                                    -(item["year"] or 0)))
    _DISCOVER_CACHE[cache_key] = (now, projects)
    return projects


def _absorb_warehouse_years(project: dict[str, Any], repo: dict[str, Any]) -> dict[str, Any]:
    """把账套仓库记录中项目目录没有的年度并入项目 ``years``（目录文件权威）。"""
    existing_years = {int(item["year"]) for item in project.get("years") or []}
    absorbed = []
    for item in repo.get("years") or []:
        if int(item["year"]) in existing_years:
            continue
        absorbed.append(item)
    if not absorbed:
        return project
    years = sorted([*(project.get("years") or []), *absorbed],
                   key=lambda item: item["year"])
    updated = dict(project)
    updated["years"] = years
    notes = list(project.get("notes") or [])
    notes.append(
        "账套仓库历史年度已并入："
        + "、".join(str(item["year"]) for item in absorbed)
        + "（原件位于账套仓库，未复制）"
    )
    updated["notes"] = notes
    return updated


def project_for_source(projects: list[dict[str, Any]], source: str) -> Optional[dict[str, Any]]:
    """返回 ``source`` 所属的项目（用于下拉框回显当前项目）。"""
    text = str(source or "").strip()
    if not text:
        return None
    try:
        target = Path(text).resolve()
    except OSError:
        target = Path(text)
    for project in projects:
        try:
            if Path(project["source"]).resolve() == target:
                return project
        except OSError:
            if project["source"] == text:
                return project
        for item in project.get("years") or []:
            try:
                if Path(item["path"]).resolve() == target:
                    return project
            except OSError:
                if item["path"] == text:
                    return project
        folder = project.get("project_dir")
        # 只有项目目录（NN.NN_客户）才能按目录归属；账套仓库的 project_dir 是共享目录，
        # 按目录匹配会把同目录下任意账套都认成第一个项目（实测选欧盟却回显宏讯）。
        if folder and project.get("scope") == "project":
            try:
                Path(target).relative_to(Path(folder))
                return project
            except (ValueError, OSError):
                continue
    return None


def find_project(source: str, *, force: bool = False) -> Optional[dict[str, Any]]:
    """按账套路径反查项目记录（``project_for_source`` 的便捷封装）。"""
    return project_for_source(discover_projects(force=force), source)


def suggest_workpaper_source(source: str) -> Optional[Path]:
    """为「无底稿模块」的入口找同客户可用的 ``.eadt`` 底稿库。

    典型场景：下拉里选到 ``.ecpa`` 查证账套（只有科目/凭证，没有 Workpaper 表），
    底稿页会空白。此时优先返回**同年度的 .eadt**，其次同项目目录内的 .eadt。
    """
    text = str(source or "").strip()
    if not text:
        return None
    path = Path(text)
    if not path.exists():
        return None
    client = _client_of(path.stem)
    year = _year_of(path.stem)

    candidates: list[Path] = []
    bases = [path.parent]
    for parent in path.parents:
        if parent.name == "2_电子账套":
            bases.append(parent.parent)
            break
    for base in bases:
        if base.is_dir():
            candidates.extend(sorted(base.rglob("*.eadt")))

    same_client = [item for item in candidates if _client_of(item.stem) == client]
    if not same_client:
        return None
    if year is not None:
        same_year = [item for item in same_client if _year_of(item.stem) == year]
        if same_year:
            return same_year[0]
    return same_client[0]


def no_workpaper_reason(source: str) -> str:
    """「底稿注册表为空」时给出可执行的原因说明（区分入口形态与可替代底稿库）。"""
    text = str(source or "").strip()
    if not text:
        return "Workpaper 底稿注册表缺失或为空（该入口未提供底稿模块），底稿索引无数据"
    path = Path(text)
    kind = _detect_kind(path) if path.exists() else path.suffix.lower().lstrip(".")
    if kind == "eadt":
        return ("该 .eadt 底稿库的 Workpaper 注册表为空（底稿尚未初始化或已被清空）；"
                "请在原版中新建/导入底稿后重试")
    label = _kind_label(kind)
    reason = (f"当前入口是{label}（{path.suffix or '目录'}），"
              "只有科目余额与凭证，不含底稿模块（Workpaper/WorkPaperData 表）")
    alternative = suggest_workpaper_source(text)
    if alternative is not None:
        reason += f"；同客户底稿库可切换至：{alternative.name}"
    else:
        reason += "；该客户暂无 .eadt 底稿库，导入底稿后才能显示底稿树"
    return reason


# ---------------------------------------------------------------------------
# 项目工作区说明（ZCode 模式：项目目录即工作区，权限与材料位置 AI 可读）
# ---------------------------------------------------------------------------

_WORKSPACE_READONLY_DIRS = ("2_电子账套", "3_抽凭及索引文件", "5_客户提供资料")
#: 引擎唯一可写区（落在审计工作单元目录，而非客户根）
_WORKSPACE_WRITABLE_DIR = ".auditpine"
_WORKSPACE_MANIFEST_NAME = "AUDITPINE_WORKSPACE.md"
_ENGINE_MANIFEST_NAME = "auditpine-manifest.json"
#: 引擎版本号（从 workbench.__init__.py 读取）
try:
    from workbench import __version__ as _ENGINE_VERSION
except Exception:  # noqa: BLE001
    _ENGINE_VERSION = "unknown"


def _workspace_role_of_dir(name: str) -> str:
    if name == _WORKSPACE_WRITABLE_DIR:
        return "auditpine 引擎产物（唯一可写，勿手动编辑）"
    if name == ".workbuddy":
        return "workbuddy 会话记忆（workbuddy 管理，auditpine 不碰、不清理）"
    if any(hint in name for hint in _WORKSPACE_READONLY_DIRS) or "原件" in name:
        return "只读源区（审计取证原件，严禁改动/移动/删除）"
    return "其他（只读）"


def workspace_manifest(project: dict[str, Any]) -> dict[str, Any]:
    """项目工作区说明：身份、目录角色权限、年度角色、AI 使用约束（只读扫描）。"""
    project_dir = Path(str(project.get("project_dir") or ""))
    audit_unit_root_str = str(project.get("audit_unit_root") or "")
    audit_unit_root = Path(audit_unit_root_str) if audit_unit_root_str else project_dir
    # 扫描审计工作单元目录（而非客户根）的子目录角色
    scan_root = audit_unit_root if audit_unit_root.is_dir() else project_dir
    roles: list[dict[str, Any]] = []
    if scan_root.is_dir():
        for child in sorted(scan_root.iterdir()):
            if not child.is_dir() or child.name.startswith(".") or child.name in _SKIP_NAMES:
                continue
            file_count = sum(1 for item in child.rglob("*") if item.is_file())
            roles.append({
                "dir": child.name,
                "role": _workspace_role_of_dir(child.name),
                "files": file_count,
            })
    years = [
        {
            "year": item.get("year"),
            "kind": item.get("kind_label") or item.get("kind"),
            "file": item.get("name"),
            "role": (
                "主数据源" if Path(str(item.get("path") or "")).name
                == str(project.get("source_name") or "")
                else "历史年度（比较/账龄）"
            ),
        }
        for item in project.get("years") or []
    ]
    return {
        "identity": {
            "client": project.get("client"),
            "year": project.get("year"),
            "label": project.get("label"),
            "project_boundary": (
                "项目 = 被审计单位 × 审计年度；同单位历史年度账套是本项目的"
                "数据输入（比较期/账龄），不是项目"
            ),
        },
        "root": str(project_dir) if project_dir.is_dir() else "",
        "audit_unit_root": str(audit_unit_root) if audit_unit_root.is_dir() else "",
        "audit_unit_is_client_root": audit_unit_root == project_dir,
        "primary_source": project.get("source"),
        "roles": roles,
        "years": years,
        "ai_rules": (
            "源账套只读：不写 .eadt/.ecpa/.exl/.exl.version，不改动/移动/删除"
            "客户资料原件；底稿与产物仅写入 .auditpine/ 唯一可写区；"
            "金额全部来自确定性引擎，证据缺失如实标注不填充。"
            ".workbuddy 目录由 workbuddy Agent 管理，auditpine 不碰、不清理、不写入。"
        ),
        "constraints_text": project.get("constraints_text") if isinstance(
            project.get("constraints_text"), str,
        ) else "",
    }


def render_workspace_manifest(project: dict[str, Any]) -> str:
    """把 ``workspace_manifest`` 渲染为 markdown（对标 AGENTS.md）。"""
    payload = workspace_manifest(project)
    identity = payload["identity"]
    lines: list[str] = [
        "# AUDITPINE_WORKSPACE",
        "",
        "> 由年审智能工作台生成。任何 AI 工具打开本项目工作区，先读本文件"
        "即可了解项目约束、目录权限与账套年度分布。",
        "",
        "## 项目身份",
        "",
        f"- 被审计单位：{identity['client']}",
        f"- 审计年度：{identity['year']}",
        f"- 项目边界：{identity['project_boundary']}",
        "",
        "## 目录角色与权限",
        "",
    ]
    if payload["roles"]:
        lines.append("| 目录 | 角色 | 文件数 |")
        lines.append("|---|---|---|")
        for role in payload["roles"]:
            lines.append(f"| {role['dir']} | {role['role']} | {role['files']} |")
    else:
        lines.append("（未识别到子目录）")
    lines.append("")
    lines.append("## 账套年度分布")
    lines.append("")
    if payload["years"]:
        lines.append("| 年度 | 形态 | 角色 | 文件 |")
        lines.append("|---|---|---|---|")
        for item in payload["years"]:
            lines.append(
                f"| {item['year']} | {item['kind']} | {item['role']} | `{item['file']}` |"
            )
    else:
        lines.append("（未识别到带年度的账套文件）")
    lines.append("")
    lines.append("## AI 使用约束")
    lines.append("")
    lines.append(payload["ai_rules"])
    lines.append("")
    if payload["constraints_text"]:
        lines.append("## 项目自写约束")
        lines.append("")
        lines.append(payload["constraints_text"])
        lines.append("")
    return "\n".join(lines)


def write_workspace_manifest(project: dict[str, Any]) -> Optional[Path]:
    """把工作区说明写入审计工作单元目录下的 ``.auditpine/engine/``（引擎唯一可写区）。

    生成两个文件：
    - ``AUDITPINE_WORKSPACE.md`` — 人类可读的项目约束说明（供 AI Agent 参考）
    - ``auditpine-manifest.json`` — 机器可读的引擎状态快照（含路径、版本、约束）

    返回 engine manifest 路径；无有效审计工作单元目录时返回 None。
    """
    audit_unit_root_str = str(project.get("audit_unit_root") or "")
    project_dir = Path(str(project.get("project_dir") or ""))
    audit_unit_root = (
        Path(audit_unit_root_str) if audit_unit_root_str and Path(audit_unit_root_str).is_dir()
        else (project_dir if project_dir.is_dir() else None)
    )
    if audit_unit_root is None:
        return None

    engine_dir = audit_unit_root / _WORKSPACE_WRITABLE_DIR / "engine"
    engine_dir.mkdir(parents=True, exist_ok=True)

    # 1. 人类可读的工作区说明（markdown）
    md_target = engine_dir / _WORKSPACE_MANIFEST_NAME
    md_target.write_text(render_workspace_manifest(project), encoding="utf-8")

    # 2. 机器可读的引擎 manifest（JSON）
    manifest_payload = {
        "engine": {
            "name": "auditpine",
            "version": _ENGINE_VERSION,
            "schema": "auditpine.engine_manifest/1",
        },
        "project": {
            "id": project.get("id"),
            "label": project.get("label"),
            "client": project.get("client"),
            "year": project.get("year"),
            "period": project.get("period"),
        },
        "paths": {
            "project_dir": str(project_dir),
            "audit_unit_root": str(audit_unit_root),
            "primary_source": project.get("source"),
            "writable_dir": str(engine_dir),
            "workspace_md": str(md_target),
        },
        "constraints": {
            "workbuddy_coexists": True,
            "workbuddy_dir_note": (
                ".workbuddy 目录由 workbuddy Agent 管理，"
                "auditpine 不碰、不清理、不写入"
            ),
            "source_ledger_readonly": True,
            "source_note": (
                "不写 .eadt/.ecpa/.exl/.exl.version/.eDat/.mdb 及一切客户原件"
            ),
        },
        "generated_at": __import__("datetime").datetime.now().astimezone().isoformat(
            timespec="seconds"
        ),
    }
    json_target = engine_dir / _ENGINE_MANIFEST_NAME
    json_target.write_text(
        json.dumps(manifest_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return json_target
