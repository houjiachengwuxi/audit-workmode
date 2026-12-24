"""账套加载器（Task 3.2）：双源加载。

A) 紧凑 JSONL 数据集：``load_from_jsonl(dir) -> LedgerData``
   直接读取 compact 导出目录（UTF-8，每行一个 JSON 对象），无 Windows/ACE 依赖，CI 友好。
B) Jet4 家族账套库直连：``load_from_eadt(path, db_password=None) -> LedgerData``
   Windows 下经 subprocess 调用随包 ``dump_query.ps1``（ACE OLEDB 12.0，只读 SELECT），
   将指定表导出为临时目录 JSONL 后复用 A 路径解析，不引入 pywin32。
   密码策略：显式传入 > 空密码（.ecpa 场景）> 厂商默认值（workbench.config 的
   ``ECPA_DB_PASSWORD``，ps1 内以码点拼接同一默认值以保持 ASCII-only）。
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

import pandas as pd

from workbench.config import get_settings
from workbench.data.models import ENTITY_MODELS, LedgerData
from workbench.logging_setup import log_once

logger = logging.getLogger(__name__)

# 实体属性 -> 数据集文件名（文件名同时是 .eadt 中的表名，dump_query.ps1 按此导出）
ENTITY_FILES: dict[str, str] = {
    "accounts": "AccountCode.jsonl",
    "balances": "AccountBalance.jsonl",
    "vouchers": "AuditVoucher.jsonl",
    "trial_balance": "TrialBalance.jsonl",
    "adjustments": "Adjustment.jsonl",
    "workpapers": "Workpaper.jsonl",
    "workpaper_data_names": "WorkPaperDataName.jsonl",
    "workpaper_data": "WorkPaperData.jsonl",
}

# .eadt/.ecpa 直连时默认导出的表清单（与 ENTITY_FILES 的表名一致）
DEFAULT_TABLES: tuple[str, ...] = tuple(Path(name).stem for name in ENTITY_FILES.values())

#: 旧命名兼容别名：历史 ``workbench import`` 曾按**实体 attr** 写文件名
#: （``accounts.jsonl`` / ``balances.jsonl`` / ``vouchers.jsonl`` …）。
#: 由 :data:`ENTITY_FILES` 的 attr 反推；仅在正式文件名缺失时启用，命中事实写入取数留痕。
LEGACY_ENTITY_FILES: dict[str, str] = {attr: f"{attr}.jsonl" for attr in ENTITY_FILES}

#: 核心三表（科目/余额/凭证）：全部为空即视为"读错了文件"而非"空账套"。
CORE_ENTITY_ATTRS: tuple[str, ...] = ("accounts", "balances", "vouchers")

#: 正式名与旧名覆盖的**全部**表主名（用于把别名文件从 extras 中排除，避免重复入账）。
_KNOWN_TABLE_STEMS: frozenset[str] = frozenset(
    Path(name).stem for name in (*ENTITY_FILES.values(), *LEGACY_ENTITY_FILES.values())
)

#: ``K_<底稿ID>_<区域>`` 明细表名前缀（**底稿明细数据主权方**）。
#:
#: 早期版本为避免"中文表名命令行编码风险"**未导出**这批表；后经实测（PowerShell
#: 通过参数数组接收，Unicode 完整保留、含中文名文件正常落盘、读回正常）确认**可用**，
#: 故纳入导出（34 张）。K_ 表名由数据库目录枚举而来，非用户输入，无注入面。
K_TABLE_PREFIX = "K_"

#: K_ 明细表在 ``extras`` 中的键前缀（``wp_detail::<表名>``）
K_DETAIL_KEY_PREFIX = "wp_detail::"

#: 底稿库附加表在 ``extras`` 中的键名前缀（未在 :data:`_EDT_EXTRA_KEYS` 显式命名的表用）
EDT_EXTRA_KEY_PREFIX = "edt::"

#: ``.eadt`` 底稿库中**必须排除**的表（安全红线）。
#:
#: - ``Operator``：含 ``Password`` 字段——**绝不读入口令**，整表不读；
#:
#: **``tb_Login`` 不在此列**：它是普通业务表（登录记录），按"所有存量表都要解析"的要求
#: 照常导出/读取；本项目样本为 0 行，解析结论是「已解析（空表，0 行）」而非"跳过"。
#: 逐表解析留痕见 ``extras['wp_table_manifest']``。
EDT_EXCLUDED_TABLES: tuple[str, ...] = ("Operator",)

#: 逐表解析台账的 extras 键（覆盖 **全部** 表，含 0 行空表与安全排除表）。
#:
#: 为什么需要：``extras`` 不塞空表（空表无数据），但"空表"仍需证明**已被读取并解析**
#: （0 行是结论，不是遗漏）。台账逐表记录归属/行数/列数/状态，供覆盖报告与验收断言。
WP_TABLE_MANIFEST_KEY = "wp_table_manifest"

#: 底稿库附加表的**语义键名**（其余表自动用 ``edt::<表名>``）
_EDT_EXTRA_KEYS: dict[str, str] = {
    "Folder": "wp_folders",
    "AccountBalanceItem": "wp_aux_balances",
    "ExternalTable": "wp_external_tables",
    "CheckFormula": "wp_check_formulas",
    "AuditItem": "wp_audit_items",
    "CheckList": "wp_check_lists",
}

# 需要做 /Date(NNNN)/ 解析的日期列（跨实体按列名识别）
DATE_COLUMNS = frozenset({"Date", "CheckDate", "ReCheckDate", "LastModifyDate"})

_PS1_PATH = Path(__file__).with_name("dump_query.ps1")

#: ACE 导出锁的等待上限（秒）。取 30 分钟：正常单库导出 < 1 分钟，
#: 但同一台机器上可能排队多个账套/多个测试进程。
_ACE_LOCK_TIMEOUT = 1800

#: .eadt/.ecpa 导出结果的磁盘缓存根（跨进程复用，命中即不再取导出锁）
_EADT_CACHE_ROOT = Path(tempfile.gettempdir()) / "workbench_eadt_cache"
#: 缓存保留份数（按写入时间淘汰最旧）
_EADT_CACHE_KEEP = 6
#: 关闭缓存的开关：WORKBENCH_EADT_CACHE=0
_EADT_CACHE_ENV = "WORKBENCH_EADT_CACHE"


def _eadt_cache_enabled() -> bool:
    return os.environ.get(_EADT_CACHE_ENV, "1").strip() not in ("0", "false", "False")


def _eadt_stamp(db_path: Path) -> str:
    """账套版本戳：mtime(ns) + size。源文件一变，缓存自然失效。"""
    st = db_path.stat()
    return f"{int(st.st_mtime_ns)}-{int(st.st_size)}"


def _eadt_cache_key(db_path: Path, password: str) -> str:
    """缓存键：路径 + 版本戳 + 密码指纹（都只取哈希，不落明文）。

    **不把表清单纳入键**：导出哪几张表是"库文件里有什么表"的确定性函数，已由版本戳
    （mtime+size）覆盖。早期版本把 `DEFAULT_TABLES`（查找）与"全量表清单"（发布）
    混用，导致写入与查找算出不同键、缓存**永远命中不了**（实测第二次仍 23 秒）。
    """
    digest = hashlib.sha256()
    digest.update(str(db_path).lower().encode("utf-8"))
    digest.update(b"|")
    digest.update(_eadt_stamp(db_path).encode("ascii"))
    digest.update(b"|")
    digest.update(hashlib.sha256(password.encode("utf-8")).hexdigest()[:16].encode("ascii"))
    return digest.hexdigest()[:24]


def _eadt_cache_ready(cache_dir: Path, stamp: str) -> bool:
    """缓存可用 = 有 manifest、stamp 一致、且记录的文件都在。"""
    manifest = cache_dir / "cache.json"
    if not manifest.is_file():
        return False
    try:
        meta = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if str(meta.get("stamp") or "") != stamp:
        return False
    files = meta.get("files") or []
    if not files:
        return False
    return all((cache_dir / name).is_file() for name in files)


def _eadt_cache_publish(src_dir: Path, key: str, stamp: str, tables: list[str],
                        all_tables: Optional[list[str]] = None) -> Path:
    """把导出目录发布成缓存目录（先写临时名，成功后再改名，避免半成品被读到）。"""
    cache_root = _EADT_CACHE_ROOT
    cache_root.mkdir(parents=True, exist_ok=True)
    target = cache_root / key
    staging = cache_root / f".{key}.staging"
    if staging.exists():
        shutil.rmtree(staging, ignore_errors=True)
    shutil.copytree(src_dir, staging)
    (staging / "cache.json").write_text(
        json.dumps({"stamp": stamp, "tables": sorted(tables),
                    "all_tables": sorted(all_tables or tables),
                    "files": sorted(p.name for p in staging.iterdir() if p.name != "cache.json"),
                    "created_at": datetime.now().isoformat(timespec="seconds")},
                   ensure_ascii=False),
        encoding="utf-8",
    )
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
    staging.rename(target)
    _eadt_cache_prune()
    return target


def _eadt_cache_prune() -> None:
    """只保留最近 N 份缓存，避免临时目录无限膨胀。"""
    try:
        entries = [p for p in _EADT_CACHE_ROOT.iterdir() if p.is_dir() and not p.name.startswith(".")]
    except OSError:
        return
    if len(entries) <= _EADT_CACHE_KEEP:
        return
    entries.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    for stale in entries[_EADT_CACHE_KEEP:]:
        shutil.rmtree(stale, ignore_errors=True)


# eCPA 的 /Date(<ms>)/ 存的是 UTC 瞬时毫秒；账面日期是中国墙钟（UTC+8 无夏令时），
# 固定 +8 小时还原为本地朴素 datetime，保证跨机器解析结果一致。
_BEIJING_OFFSET = timedelta(hours=8)
_EPOCH = datetime(1970, 1, 1)
_ECPA_DATE_RE = re.compile(r"^/Date\((-?\d+)\)/$")


class EadtReadError(RuntimeError):
    """账套库直连失败（ACE 未安装 / 密码错误 / 文件不可读等）。"""


class UnsupportedInputError(RuntimeError):
    """输入既非紧凑 JSONL 数据集、也非受支持的账套库/接口账，或缺少必需文件。

    历史上 ``load_from_jsonl`` 对缺文件的目录按空表处理，会把"读错格式"伪装成
    读取成功并返回全 0 数据——对审计场景属高危静默失败。现改为显式报错。
    """


class EncryptedInputError(UnsupportedInputError):
    """输入是**加密容器**，需外部口令才能打开——属加密屏障，非解析缺陷。

    继承 :class:`UnsupportedInputError` 以保持既有调用方兼容（``except`` 仍能捕获），
    同时让调用方可精确区分"格式不支持"与"有数据但被加密"。
    """


class DataSchemaError(UnsupportedInputError):
    """已知数值列存在无法转换为数值的取值（加载期即报，避免深层求值才裸抛 ValueError）。

    消息包含 **实体名 + 列名 + 行索引 + 原值**，使报错位置贴近病因（导出/源数据问题）。
    """

    def __init__(self, entity: str, column: str, row: Any, value: Any) -> None:
        self.entity = entity
        self.column = column
        self.row = row
        self.value = value
        super().__init__(
            f"实体 {entity} 的列 {column} 行索引 {row} 取值为 {value!r}，无法转换为数值"
        )


def parse_ecpa_date(value: Any) -> Optional[datetime]:
    """解析 eCPA JSON 日期："``/Date(<epoch_ms>)/``" -> 北京时间朴素 datetime。

    兼容 None（-> None）与 datetime 直通；ISO 字符串回退解析；无法识别返回 None。
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    text = str(value).strip()
    matched = _ECPA_DATE_RE.match(text)
    if matched:
        return _EPOCH + timedelta(milliseconds=int(matched.group(1))) + _BEIJING_OFFSET
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _read_jsonl(path: Path) -> list[dict]:
    """逐行读取 JSONL 文件（UTF-8），跳过空行。"""
    records: list[dict] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                records.append(json.loads(line))
    return records


def _numeric_columns(model_cls: type) -> list[str]:
    """按模型字段类型**动态推断**数值列（float/int）。

    刻意不硬编码列名清单：以 ``models.py`` 的类型声明为准，模型演进时自动同步。
    用 ``is`` 身份判断排除 ``bool``（Python 中 ``bool`` 是 ``int`` 子类，但语义为标志位，
    不可当金额处理），亦排除 ``Optional[...]``/``datetime``/``str``。
    """
    columns: list[str] = []
    for name, info in model_cls.model_fields.items():
        annotation = info.annotation
        if annotation is float or annotation is int:
            columns.append(name)
    return columns


def _is_missing_value(value: Any) -> bool:
    """空串 / None / NaN / pd.NA / NaT 视为缺失（缺失 -> NaN，**不算**转换失败，也**不填 0**）。"""
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip() == ""
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):  # pragma: no cover - 非标量罕例
        return False


def _coerce_numeric_columns(frame: pd.DataFrame, model_cls: type, entity_name: str) -> None:
    """对已知数值列做**尽力转换**；转换失败即抛 DataSchemaError（含实体/列/行/原值）。

    - 已是数值 dtype 的列原样保留（类型无风险，避免无谓的 dtype 漂移）。
    - 文本/混合类型列：缺失值（空串/None/NaN）-> NaN；其余尝试转数值，失败则报错。
    """
    for column in _numeric_columns(model_cls):
        if column not in frame.columns:
            continue
        series = frame[column]
        if pd.api.types.is_numeric_dtype(series) and not pd.api.types.is_bool_dtype(series):
            continue
        missing = series.map(_is_missing_value)
        converted = pd.to_numeric(series.where(~missing), errors="coerce")
        failed = converted.isna() & ~missing
        if bool(failed.any()):
            bad_index = converted.index[failed][0]
            raise DataSchemaError(entity_name, column, bad_index, series.loc[bad_index])
        frame[column] = converted


def _to_frame(
    records: list[dict],
    model_cls: type,
    entity_name: Optional[str] = None,
) -> pd.DataFrame:
    """记录列表 -> DataFrame。

    正常路径（列齐全）：行为与历史一致。加固点：
    1. **按模型字段补齐全列**——缺列以 NaN 填充（绝不填 0：0 是合法取值，填充会伪造结论），
       并记入日志便于排障；避免下游 ``df["JF"]`` 直接 KeyError。
    2. 已知数值列按模型动态推断后**尽力转换**，失败抛 ``DataSchemaError``（报错贴近病因）。
    3. 日期列解析为 datetime64（不变）。
    """
    entity = entity_name or model_cls.__name__
    if records:
        frame = pd.DataFrame.from_records(records)
    else:
        frame = pd.DataFrame(columns=list(model_cls.model_fields))

    # 1) 按模型字段补齐全列（缺失 -> NaN）
    missing_columns = [c for c in model_cls.model_fields if c not in frame.columns]
    if missing_columns:
        for column in missing_columns:
            frame[column] = float("nan")
        # 去重 + 降级：同一实体 + 同一缺列集合在一次进程内只提示一次（多年度/多入口加载
        # 会反复命中），且缺失列是该账套形态的常态，按 INFO 输出；真正的新问题仍走 WARNING。
        log_once(
            logger,
            logging.INFO,
            (entity, tuple(missing_columns)),
            "[Loader] 实体 %s 缺少列 %s，已按模型补 NaN 占位（不填 0）；"
            "请核查源导出是否遗漏列。",
            entity,
            missing_columns,
        )

    # 2) 已知数值列尽力转换
    _coerce_numeric_columns(frame, model_cls, entity)

    # 3) 日期列解析
    for column in DATE_COLUMNS.intersection(frame.columns):
        frame[column] = pd.to_datetime(frame[column].map(parse_ecpa_date), errors="coerce")
    return frame


def _record_alias_notes(extras: dict, notes: list[str]) -> None:
    """把旧命名兼容事实记入 ``extras['provenance_notes']``（已有该键时不覆盖）。"""
    if not notes:
        return
    from workbench.data.provenance import PROVENANCE_NOTES_KEY

    if PROVENANCE_NOTES_KEY not in extras:
        extras[PROVENANCE_NOTES_KEY] = list(notes)
        return
    # 该键已被其他留痕占用（如降级事实）：另存旁路键，绝不覆盖已有事实。
    alias_key = f"{PROVENANCE_NOTES_KEY}_aliases"
    bucket = extras.get(alias_key)
    if not isinstance(bucket, list):
        bucket = []
        extras[alias_key] = bucket
    for note in notes:
        if note not in bucket:
            bucket.append(note)


def load_from_jsonl(dataset_dir: str | Path, *, require_core: bool = True) -> LedgerData:
    """加载紧凑 JSONL 数据集目录为 LedgerData（A 路径）。

    目录中缺失的**部分**实体文件按空表处理（列取自对应 pydantic 模型），
    但以下两种情况显式报错（``UnsupportedInputError``），避免把"喂错格式"静默
    当成"读到空账套"：

    1. 目录中一个 ``.jsonl`` 都没有；
    2. 目录中有 ``.jsonl``，但核心三表（科目/余额/凭证）**全部为空**——历史
       ``workbench import`` 产物按旧名落盘（``accounts.jsonl`` 等）时正是此症状，
       报错会同时列出现期望文件名与实际文件名。

    ``require_core=False`` 用于**纯底稿库**（账套与底稿分库的项目，底稿库的
    AccountCode/AccountBalance/AuditVoucher 本就为空，见 PRD-56）：跳过核心三表
    非空校验，仍正常读入 TrialBalance/Workpaper/extras。

    旧名文件（``accounts.jsonl`` / ``balances.jsonl`` / ``vouchers.jsonl`` …）在正式名
    缺失时按别名读入，命中事实写入 ``extras['provenance_notes']`` 以保留取数留痕。
    """
    directory = Path(dataset_dir)
    if not directory.is_dir():
        raise FileNotFoundError(f"数据集目录不存在: {directory}")
    jsonl_files = sorted(p for p in directory.glob("*.jsonl") if p.is_file())
    if not jsonl_files:
        raise UnsupportedInputError(
            f"目录中未找到任何 .jsonl 数据集文件: {directory}\n"
            f"  期望至少包含以下之一: {', '.join(sorted(ENTITY_FILES.values()))}\n"
            "  如需自动识别格式（总能处理 JSONL / 国标 XML 接口账 / .eadt / .ecpa），请改用 load_auto()。"
        )
    frames = {}
    alias_notes: list[str] = []
    for attr, filename in ENTITY_FILES.items():
        path = directory / filename
        if not path.exists():
            legacy = directory / LEGACY_ENTITY_FILES[attr]
            if legacy.is_file():
                alias_notes.append(f"旧命名兼容：{legacy.name} → {Path(filename).stem}")
                path = legacy
        records = _read_jsonl(path) if path.exists() else []
        frames[attr] = _to_frame(records, ENTITY_MODELS[attr], entity_name=attr)

    if require_core and all(len(frames[attr]) == 0 for attr in CORE_ENTITY_ATTRS):
        expected = "、".join(ENTITY_FILES[attr] for attr in CORE_ENTITY_ATTRS)
        actual = "、".join(p.name for p in jsonl_files)
        raise UnsupportedInputError(
            f"目录中的 .jsonl 未包含核心账套数据（科目/余额/凭证均为 0 行）: {directory}\n"
            f"  期望文件名: {expected}\n"
            f"  实际文件名: {actual}\n"
            "  请用 `workbench import` 重新导出，或改名为期望文件名。"
        )

    ledger = LedgerData(source=str(directory), **frames)

    # 非核心 ``.jsonl``（CheckFormula / AuditNote / ProfitData / K_* …）与 ``.eadt`` 入口
    # **同口径**入 ``extras``：语义键 / ``edt::<表>`` / ``wp_detail::<表>``。
    # 这样同一账套走紧凑数据集时，勾稽/程序表/损益等消费方无需两套取键逻辑。
    # **安全红线**：``Operator``（含 Password）与 ``tb_Login`` 照旧排除。
    # 旧名核心文件已按别名读入核心实体，不再重复塞进 extras。
    existing = sorted(p.stem for p in jsonl_files)
    excluded = set(EDT_EXCLUDED_TABLES)
    extra_tables = [t for t in existing
                    if t not in _KNOWN_TABLE_STEMS and t not in excluded
                    and not t.startswith(K_TABLE_PREFIX)]
    k_tables = [t for t in existing if t.startswith(K_TABLE_PREFIX)]
    extras: dict = {}
    if extra_tables or k_tables:
        extras = _load_edt_extras(directory, k_tables, extra_tables)
        extras[WP_TABLE_MANIFEST_KEY] = _build_table_manifest(
            existing, ledger, extras)
    _record_alias_notes(extras, alias_notes)
    if extras:
        ledger.extras = extras
    return ledger


# ---------------------------------------------------------------------------
# B 路径：.eadt/.ecpa/.mdb ACE 直连（仅 Windows）
# ---------------------------------------------------------------------------


def _ace_dump_lock():
    """跨进程串行化 ACE 导出（Windows 文件锁）。

    为什么需要：ACE OLEDB 对同一 ``.eadt/.ecpa`` 的**并发多进程读取**会偶发
    ``0xC0000005``（ACCESS_VIOLATION），实测表现为"某张表导出到一半进程崩掉"。
    同一工作台可能同时跑验收/测试/其他代理，故在调用 ``dump_query.ps1`` 前
    取一个**全局导出锁**，把跨进程导出排成队列；拿不到锁时等待并给出上限，
    绝不死等。
    """
    from contextlib import contextmanager

    @contextmanager
    def _locked():
        if sys.platform != "win32":  # pragma: no cover - 非 Windows 不走 ACE
            yield
            return
        import msvcrt

        lock_path = Path(tempfile.gettempdir()) / "workbench_ace_dump.lock"
        handle = lock_path.open("a+b")
        started = time.monotonic()
        deadline = started + _ACE_LOCK_TIMEOUT
        next_note = started + 5.0
        try:
            while True:
                try:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    now = time.monotonic()
                    if now >= deadline:
                        raise EadtReadError(
                            "等待 ACE 导出锁超时（另一进程正在导出账套，请稍后重试）")
                    if now >= next_note:
                        logger.warning(
                            "[Loader] 等待账套导出锁…已等 %.0f 秒（另一进程正在读取同一账套）",
                            now - started)
                        next_note = now + 5.0
                    time.sleep(0.2)
            try:
                yield
            finally:
                try:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError:  # pragma: no cover - 释放失败不掩盖原异常
                    logger.warning("[Loader] 释放 ACE 导出锁失败（进程退出时会自动释放）")
        finally:
            handle.close()

    return _locked()


def _run_ps(args: list[str]) -> tuple[int, str, str]:
    """调用 dump_query.ps1，返回 (returncode, stdout, stderr)。"""
    if sys.platform != "win32":
        raise EadtReadError("账套库直连仅支持 Windows（依赖 ACE OLEDB 与 PowerShell）")
    if not _PS1_PATH.exists():
        raise EadtReadError(f"缺少随包脚本: {_PS1_PATH}")
    command = [
        "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
        "-File", str(_PS1_PATH), *args,
    ]
    with _ace_dump_lock():
        proc = subprocess.run(command, capture_output=True)
    return (
        proc.returncode,
        proc.stdout.decode("utf-8", errors="replace"),
        proc.stderr.decode("utf-8", errors="replace"),
    )


def _password_args(password: str) -> list[str]:
    """密码转命令行参数：空密码用开关，非空密码走 base64（命令行保持 ASCII 安全）。"""
    if password == "":
        return ["-UseEmptyPassword"]
    encoded = base64.b64encode(password.encode("utf-8")).decode("ascii")
    return ["-PasswordB64", encoded]


def _iter_passwords(db_password: Optional[str]) -> list[str]:
    """密码尝试顺序：显式传入 > 空密码（.ecpa 场景）> 厂商默认值（config 可覆盖）。"""
    if db_password is not None:
        return [db_password]
    return ["", get_settings().ECPA_DB_PASSWORD]


def list_eadt_tables(db_path: str | Path, db_password: Optional[str] = None) -> list[str]:
    """枚举账套库全部用户表名（只读）。"""
    last_error: Optional[EadtReadError] = None
    for password in _iter_passwords(db_password):
        code, out, err = _run_ps(["-DbPath", str(db_path), "-ListTables", *_password_args(password)])
        if code == 0:
            return [line.strip() for line in out.splitlines() if line.strip()]
        detail = (err.strip() or out.strip()).splitlines()
        last_error = EadtReadError(f"枚举表失败(rc={code}): {detail[0] if detail else '无输出'}")
    raise last_error  # type: ignore[misc]


def _remove_tree(path: str | Path) -> None:
    """**确定性**删除临时目录（替代 ``TemporaryDirectory`` 的延迟回收）。

    Windows 下 ``shutil.rmtree`` 偶发因句柄释放延迟（ACE/PS 子进程刚退出、杀软/索引器
    短暂占用）失败，``TemporaryDirectory`` 会改由弱引用终结器"稍后"回收，表现为
    "返回后残留空目录、随后自动清理"。这里改为有限次重试，尽量在返回前清干净，
    使清理**确定性**（迟到的引擎回收不再必要）。
    """
    target = Path(path)
    for _ in range(10):
        if not target.exists():
            return
        try:
            shutil.rmtree(target)
            return
        except OSError:
            time.sleep(0.05)
    shutil.rmtree(target, ignore_errors=True)


def _load_edt_extras(tmp_dir: Path, k_tables: list[str] | None = None,
                     extra_tables: list[str] | None = None) -> dict[str, pd.DataFrame]:
    """读取底稿库附加表与 ``K_*`` 明细表为 ``extras``。

    附加表是**开放 schema**（不套 pydantic 模型），直接 ``DataFrame.from_records``；
    **0 行表不产生键**（空表无信息，避免 extras 里塞满空 DataFrame）。

    键名：``Folder``/``CheckFormula`` 等 6 张用**语义键**（见 ``_EDT_EXTRA_KEYS``），
    其余表自动用 ``edt::<表名>``；``K_<ID>_<区域>`` 用 ``wp_detail::<表名>``
    （另汇总一份 ``wp_detail_index``）。
    """
    extras: dict[str, pd.DataFrame] = {}
    for table in (extra_tables or []):
        path = tmp_dir / f"{table}.jsonl"
        if not path.exists():
            continue
        records = _read_jsonl(path)
        if not records:
            continue
        frame = pd.DataFrame.from_records(records)
        for column in DATE_COLUMNS.intersection(frame.columns):
            frame[column] = pd.to_datetime(frame[column].map(parse_ecpa_date), errors="coerce")
        extras[_EDT_EXTRA_KEYS.get(table, f"{EDT_EXTRA_KEY_PREFIX}{table}")] = frame

    index_rows: list[dict[str, Any]] = []
    for table in (k_tables or []):
        path = tmp_dir / f"{table}.jsonl"
        if not path.exists():
            continue
        records = _read_jsonl(path)
        frame = pd.DataFrame.from_records(records)
        extras[f"{K_DETAIL_KEY_PREFIX}{table}"] = frame
        parts = table.split("_", 2)
        index_rows.append({
            "表名": table,
            "底稿ID": parts[1] if len(parts) > 1 else "",
            "区域": parts[2] if len(parts) > 2 else "",
            "行数": len(frame),
            "列数": len(frame.columns),
        })
    if index_rows:
        extras["wp_detail_index"] = pd.DataFrame(index_rows)
    return extras


def _build_table_manifest(tables: list[str], ledger: Any,
                          extras: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """为**每一张**表生成解析台账（含 0 行空表与安全排除表）。

    状态闭集：``已解析（核心实体）`` / ``已解析（非核心表）`` / ``已解析（K_ 明细表）`` /
    ``已解析（空表，0 行）`` / ``排除（安全红线…）``。
    """
    core = {Path(name).stem: attr for attr, name in ENTITY_FILES.items()}
    # 旧名核心文件同属核心实体（否则台账会把已读入的科目/余额/凭证误记为"非核心表"）。
    core |= {Path(name).stem: attr for attr, name in LEGACY_ENTITY_FILES.items()}
    detail_rows: dict[str, tuple[int, int]] = {}
    detail = extras.get("wp_detail_index")
    if isinstance(detail, pd.DataFrame) and len(detail):
        for rec in detail.to_dict("records"):
            try:
                detail_rows[str(rec["表名"])] = (int(rec["行数"]), int(rec["列数"]))
            except (KeyError, TypeError, ValueError):
                continue

    rows: list[dict[str, Any]] = []
    for table in tables:
        if table in EDT_EXCLUDED_TABLES:
            rows.append({"表名": table, "归属": "安全排除", "行数": None, "列数": None,
                         "状态": "排除（安全红线：含 Password，未读取）",
                         "extras 键": "", "说明": "硬约束：绝不读取 Operator 表"})
            continue
        attr = core.get(table)
        if attr:
            frame = getattr(ledger, attr, None)
            count = len(frame) if isinstance(frame, pd.DataFrame) else 0
            cols = len(frame.columns) if isinstance(frame, pd.DataFrame) else 0
            rows.append({"表名": table, "归属": "核心实体", "行数": count, "列数": cols,
                         "状态": "已解析（核心实体）", "extras 键": f"ledger.{attr}",
                         "说明": ""})
            continue
        if table.startswith(K_TABLE_PREFIX):
            key = f"{K_DETAIL_KEY_PREFIX}{table}"
            frame = extras.get(key)
            count, cols = ((len(frame), len(frame.columns))
                           if isinstance(frame, pd.DataFrame) else detail_rows.get(table, (0, 0)))
            rows.append({"表名": table, "归属": "K_ 明细表", "行数": count, "列数": cols,
                         "状态": "已解析（K_ 明细表）" if count else "已解析（空表，0 行）",
                         "extras 键": key if count else "",
                         "说明": "" if count else "导出后读取 0 行"})
            continue
        key = _EDT_EXTRA_KEYS.get(table, f"{EDT_EXTRA_KEY_PREFIX}{table}")
        frame = extras.get(key)
        count = len(frame) if isinstance(frame, pd.DataFrame) else 0
        cols = len(frame.columns) if isinstance(frame, pd.DataFrame) else 0
        rows.append({"表名": table, "归属": "非核心表", "行数": count, "列数": cols,
                     "状态": "已解析（非核心表）" if count else "已解析（空表，0 行）",
                     "extras 键": key if count else "",
                     "说明": "" if count else "导出后读取 0 行"})
    return pd.DataFrame(rows, columns=["表名", "归属", "行数", "列数", "状态", "extras 键", "说明"])


def load_from_eadt(db_path: str | Path, db_password: Optional[str] = None) -> LedgerData:
    """ACE 直连 .eadt/.ecpa/.mdb 并加载为 LedgerData（B 路径）。

    经 dump_query.ps1 只读 SELECT 导出到临时目录 JSONL，再复用 A 路径解析；
    密码错误时按 ``_iter_passwords`` 顺序自动重试。临时目录在 ``finally`` 中
    经 :func:`_remove_tree` 确定性清理（避免瞬态残留）。

    额外加载**底稿库全部非核心表**与 ``K_*`` 明细表到 ``LedgerData.extras``：
    仅 :data:`EDT_EXCLUDED_TABLES`（``Operator`` 含口令）**整表不读**，其余**表级全量**
    （实测华泰底稿库 92 张表 → 91 张全部读取，含 0 行空表；``tb_Login`` 亦照常解析）；
    逐表结果写入 ``extras[WP_TABLE_MANIFEST_KEY]``。**按账套实有表裁剪**
    （请求不存在的表会让整批导出失败）。
    """
    db_path_obj = Path(db_path)
    last_error: Optional[EadtReadError] = None
    for password in _iter_passwords(db_password):
        # 0) 磁盘缓存命中：直接读，**不取导出锁**（这是多进程同时打开同一账套的关键优化）
        cache_dir: Optional[Path] = None
        if _eadt_cache_enabled():
            candidate: Optional[Path] = None
            try:
                stamp = _eadt_stamp(db_path_obj)
                key = _eadt_cache_key(db_path_obj, password)
                candidate = _EADT_CACHE_ROOT / key
                if _eadt_cache_ready(candidate, stamp):
                    ledger = load_from_jsonl(candidate)
                    # 缓存命中路径**必须同样加载 extras**（K_* 明细表、表清单）：
                    # 否则底稿单元格/覆盖报告会静默缺数据——`/workpapers` 看似正常，
                    # 但编辑区与自检拿不到 extras 里的表。表清单取自缓存 manifest。
                    meta = json.loads((candidate / "cache.json").read_text(encoding="utf-8"))
                    cached_tables = list(meta.get("tables") or [])
                    core = set(DEFAULT_TABLES)
                    excluded = set(EDT_EXCLUDED_TABLES)
                    k_cached = [t for t in cached_tables if t.startswith(K_TABLE_PREFIX)]
                    extra_cached = [t for t in cached_tables
                                    if t not in core and t not in excluded
                                    and not t.startswith(K_TABLE_PREFIX)]
                    ledger.extras = _load_edt_extras(candidate, k_cached, extra_cached)
                    all_cached = list(meta.get("all_tables") or cached_tables)
                    ledger.extras[WP_TABLE_MANIFEST_KEY] = _build_table_manifest(
                        sorted(all_cached), ledger, ledger.extras)
                    ledger.source = str(db_path)
                    return ledger
            except (OSError, ValueError):
                # OSError：源文件不可 stat / 缓存读失败；
                # ValueError：缓存内容损坏（截断 JSONL、非法 UTF-8、cache.json 坏 JSON）。
                # 两种情况都不能让单个账套加载持续失败——驱逐损坏条目后回退正常导出。
                try:
                    if candidate is not None:
                        shutil.rmtree(candidate, ignore_errors=True)
                except Exception:  # noqa: BLE001
                    pass
                pass  # 退回正常导出
        tmp_dir = tempfile.mkdtemp(prefix="workbench_eadt_")
        try:
            try:
                existing = set(list_eadt_tables(db_path, password))
            except EadtReadError:
                existing = set()
            tables = list(DEFAULT_TABLES)
            k_tables: list[str] = []
            extra_tables: list[str] = []
            if existing:
                core = set(DEFAULT_TABLES)
                excluded = set(EDT_EXCLUDED_TABLES)
                extra_tables = sorted(
                    t for t in existing
                    if t not in core and t not in excluded
                    and not t.startswith(K_TABLE_PREFIX)
                )
                k_tables = sorted(t for t in existing if t.startswith(K_TABLE_PREFIX))
                tables += [t for t in (*extra_tables, *k_tables) if t not in tables]
            code, out, err = _run_ps([
                "-DbPath", str(db_path),
                "-OutDir", tmp_dir,
                "-Tables", ",".join(tables),
                *_password_args(password),
            ])
            if code != 0:
                detail = (err.strip() or out.strip()).splitlines()
                raise EadtReadError(
                    f"导出失败(rc={code}): {detail[0] if detail else '无输出'}"
                )
            ledger = load_from_jsonl(tmp_dir)
            if _eadt_cache_enabled():
                try:
                    _eadt_cache_publish(Path(tmp_dir), _eadt_cache_key(
                        db_path_obj, password), _eadt_stamp(db_path_obj), tables,
                        sorted(existing) if existing else None)
                except OSError:  # 缓存写失败不影响本次加载
                    pass
            if existing:
                ledger.extras = _load_edt_extras(Path(tmp_dir), k_tables, extra_tables)
                # 逐表解析台账：覆盖全部实有表（含 0 行空表与安全排除表），供覆盖报告/验收断言
                ledger.extras[WP_TABLE_MANIFEST_KEY] = _build_table_manifest(
                    sorted(existing), ledger, ledger.extras)
        except EadtReadError as exc:
            last_error = exc
            continue
        finally:
            _remove_tree(tmp_dir)
        ledger.source = str(db_path)
        return ledger
    raise last_error  # type: ignore[misc]


# ---------------------------------------------------------------------------
# 纯底稿库加载 + 跨文件数据源合并（PRD-56 / PRD-57）
# ---------------------------------------------------------------------------

#: 合并时从底稿库采纳的**核心实体**（仅当账套侧为空时采纳，避免覆盖真实账套数据）
_MERGEABLE_ENTITIES: tuple[str, ...] = (
    "trial_balance", "adjustments", "workpapers",
    "workpaper_data_names", "workpaper_data",
)


def load_workpaper_library(db_path: str | Path,
                           db_password: Optional[str] = None) -> LedgerData:
    """加载**纯底稿库** ``.eadt``（账套与底稿分库的项目，PRD-56）。

    与 :func:`load_from_eadt` 的区别：底稿库的 AccountCode/AccountBalance/AuditVoucher
    本就为空（真实账套在另一个 ``.ecpa``），故走 ``require_core=False``，不报
    "核心账套数据为空"。仍持 ACE 导出锁、仍整表排除 ``Operator``。

    返回的 LedgerData：核心账套实体为空，``trial_balance``/``workpapers``/``extras``
    （``edt::CheckListItem`` 等）来自底稿库。供 :func:`merge_workpaper_library` 并入账套。
    """
    db_path_obj = Path(db_path)
    last_error: Optional[EadtReadError] = None
    for password in _iter_passwords(db_password):
        try:
            existing = set(list_eadt_tables(db_path_obj, password))
        except EadtReadError as exc:
            last_error = exc
            continue
        if not existing:
            last_error = EadtReadError(f"底稿库无可读表: {db_path_obj}")
            continue
        excluded = set(EDT_EXCLUDED_TABLES)
        tables = sorted(t for t in existing if t not in excluded)
        tmp_dir = tempfile.mkdtemp(prefix="workbench_wplib_")
        try:
            code, out, err = _run_ps([
                "-DbPath", str(db_path_obj), "-OutDir", tmp_dir,
                "-Tables", ",".join(tables), *_password_args(password),
            ])
            if code != 0:
                detail = (err.strip() or out.strip()).splitlines()
                raise EadtReadError(
                    f"底稿库导出失败(rc={code}): {detail[0] if detail else '无输出'}")
            ledger = load_from_jsonl(tmp_dir, require_core=False)
        except EadtReadError as exc:
            last_error = exc
            continue
        finally:
            _remove_tree(tmp_dir)
        ledger.source = str(db_path)
        return ledger
    raise last_error  # type: ignore[misc]


def merge_workpaper_library(ledger: LedgerData, wp: LedgerData) -> LedgerData:
    """把底稿库（:func:`load_workpaper_library` 产物）**并入**账套，形成完整数据源（PRD-57）。

    合并规则（**账套主权优先**，只补不改）：
    * ``extras``：底稿库的键**仅当账套侧没有时**才加入（账套自带的 aging_result/
      profit_data 等不被覆盖）；
    * 核心实体（trial_balance/adjustments/workpapers/workpaper_data*）：**仅当账套侧
      为空**时采纳底稿库的（账套已有真实数据则不动）；
    * accounts/balances/vouchers：**永不**从底稿库采纳（底稿库这三表为空，账套才是主权）。

    原地修改并返回 ``ledger``。合并后 ``generate_workpaper`` 即可命中底稿库 TB
    （审定表）与 ``edt::CheckListItem``（程序表）。
    """
    if not isinstance(wp, LedgerData):
        raise TypeError("merge_workpaper_library 需要 LedgerData 底稿库对象")
    # extras：只补不改
    for key, frame in (wp.extras or {}).items():
        if key not in ledger.extras:
            ledger.extras[key] = frame
    # 核心实体：账套侧为空才采纳
    for attr in _MERGEABLE_ENTITIES:
        cur = getattr(ledger, attr, None)
        incoming = getattr(wp, attr, None)
        if (cur is None or len(cur) == 0) and incoming is not None and len(incoming) > 0:
            setattr(ledger, attr, incoming)
    return ledger


# ---------------------------------------------------------------------------
# 统一入口：按输入形态自动分派
# ---------------------------------------------------------------------------

#: 支持的输入形态
INPUT_KINDS = ("jsonl", "gbxml", "gbtxt", "eadt", "ecpa", "edat", "ecpa_std", "xlsx", "excel_dir")

#: 加密"接口取数"容器的扩展名。``.eDat`` 实为 ZIP 包（内部是 SHCT.txt / KM.TXT / PZ.txt /
#: YE.TXT 等 13–29 个文本条目），**成员置 ZipCrypto 标志位**，无口令不可读；现已由
#: :mod:`workbench.data.edat` 接管（提供口令即可读，缺口令给出含成员清单的报错）。
#: ``.ais`` 仍是未覆盖的加密容器（金蝶 KIS 备份）。
_ENCRYPTED_SUFFIXES = (".ais",)

#: 加密容器的**可读替代**扩展名（同账套常另存为这些形态，且本项目入口均支持）
_READABLE_ALTERNATIVES = (".ecpa", ".xlsx", ".xlsm", ".xls", ".mdb", ".accdb", ".eadt")


def find_readable_alternative(path: Path) -> list[Path]:
    """为加密容器查找**同账套的可读副本**（同名不同扩展名）。

    搜索范围限于 ``path`` 的父目录与祖父目录（含其下一层子目录）——**有界**，不遍历全盘。
    实测价值：本项目 36 个 ``.eDat`` 与同名 ``.ecpa`` 成对存放（``1. eDat`` / ``2. ecpa``
    平行），而 ``.ecpa`` 入口可完整读取；报错时直接指出它，用户无需自行摸索。
    """
    stem = path.stem
    found: list[Path] = []
    seen: set[Path] = set()
    roots = [path.parent, path.parent.parent]
    for root in roots:
        if not root.is_dir():
            continue
        folders = [root] + sorted(p for p in root.iterdir() if p.is_dir())
        for folder in folders:
            for candidate in sorted(folder.glob(f"{stem}.*")):
                if (candidate.is_file() and candidate != path
                        and candidate.suffix.lower() in _READABLE_ALTERNATIVES
                        and candidate not in seen):
                    seen.add(candidate)
                    found.append(candidate)
    return found


#: 不同扩展名的**真实加密机制**（报错文案必须与事实相符，不得一律说成 ZipCrypto）。
#: 实测依据：
#: * ``.ais`` = 金蝶 KIS 备份，文件头 ``00 01 00 00 "Standard Jet DB"`` → **Jet3（Access 97）**；
#:   用 32 位 ``Microsoft.Jet.OLEDB.4.0`` 打开报 ``Not a valid password`` /
#:   ``You do not have the necessary permissions``（Access 97 的 workgroup 安全），
#:   属**数据库密码 + 可选工作组文件（system.mdw）**，与 ZIP 无关。
#: * ``.nsf`` = Lotus Notes 库（未纳入本工作台）。
_ENCRYPTION_KIND: dict[str, str] = {
    ".ais": ("Jet3（Access 97）数据库密码或工作组（system.mdw）",
             "金蝶 KIS 账套备份；请在金蝶中「账套管理 → 备份」时不设密码，"
             "或提供该账套的数据库口令与同名 .mdw 文件"),
    ".nsf": ("Lotus Notes 数据库", "需 LiveNotes/Notes 客户端导出为 Excel 或 CSV"),
}


def _encrypted_input_error(path: Path) -> EncryptedInputError:
    """构造**可行动**的加密容器报错（加密机制 + 替代入口，逐扩展名核实）。"""
    alternatives = find_readable_alternative(path)
    if alternatives:
        hint = "同账套的**可读副本**已找到，请直接用它（本工作台支持这些入口）：\n" + \
               "\n".join(f"        {item}" for item in alternatives)
    else:
        hint = ("未找到同账套的可读副本。请向出具该文件的会计师事务所索取口令，"
                "或改用该账套的 .ecpa / .eDat / .xlsx / .mdb 形态。")
    kind, how = _ENCRYPTION_KIND.get(
        path.suffix.lower(),
        ("未知加密容器", "请确认该文件的导出方式，或提供其可读副本"))
    return EncryptedInputError(
        f"{path.name} 是**受口令保护的数据文件**（扩展名 {path.suffix}），"
        f"加密机制为：{kind}；**没有口令无法读取**——这是加密屏障，不是解析缺陷。\n"
        f"    解除方式：{how}。\n"
        f"    {hint}"
    )


#: eCPA 接口声明文件的候选名（散装接口目录用 SHCZ.DEF；``.eDat`` 内用 SHCT.txt）
_INTERFACE_SPEC_NAMES: tuple[str, ...] = ("SHCZ.DEF", "SHCT.txt", "SHCZ.def")


def _find_interface_spec(directory: Path) -> Optional[Path]:
    """目录是否为 eCPA 接口目录（含 ``SHCZ.DEF`` 声明文件）→ 返回该声明文件。"""
    for name in _INTERFACE_SPEC_NAMES:
        candidate = directory / name
        if candidate.is_file():
            return candidate
    return None


#: "余额表 + 序时账" Excel 账套目录的文件名关键词（财务软件常见"余额表/序时账"导出对）
_EXCEL_DIR_BALANCE_TOKEN = "余额表"
_EXCEL_DIR_VOUCHER_TOKEN = "序时账"
_EXCEL_SUFFIXES = (".xls", ".xlsx", ".xlsm")


def find_excel_pair(directory: str | Path) -> tuple[Path, Path] | None:
    """在目录中定位"余额表 + 序时账"Excel 对，返回 ``(余额表文件, 序时账文件)``。

    两者缺一即返回 ``None``（调用方据此给出"缺哪个文件"的可行动报错）。
    """
    path = Path(directory)
    excels = [p for p in path.iterdir()
              if p.is_file() and p.suffix.lower() in _EXCEL_SUFFIXES]
    balance = next((p for p in excels if _EXCEL_DIR_BALANCE_TOKEN in p.name), None)
    voucher = next((p for p in excels if _EXCEL_DIR_VOUCHER_TOKEN in p.name), None)
    if balance is not None and voucher is not None and balance != voucher:
        return balance, voucher
    return None


def detect_input_kind(source: str | Path) -> str:
    """识别输入形态，返回 ``INPUT_KINDS`` 之一；无法识别时抛 ``UnsupportedInputError``。"""
    path = Path(source)
    if path.is_dir():
        if any(p.is_file() for p in path.glob("*.jsonl")):
            return "jsonl"
        if any(p.is_file() for p in path.glob("*.xml")):
            return "gbxml"
        # GB/T 19581 国标文本接口（GSSM.txt + KJKM/KMYE/JZPZ）
        if (path / "GSSM.txt").is_file() and any(
                (path / name).is_file() for name in ("KJKM.TXT", "JZPZ.TXT")):
            return "gbtxt"
        # eCPA「上海标准 SH2.1」接口目录（含 SHCZ.DEF 声明文件）：可能是散装 txt 表
        if _find_interface_spec(path) is not None:
            return "ecpa_std"
        if any(p.is_file() and p.suffix.lower() in _EXCEL_SUFFIXES for p in path.iterdir()):
            # 目录内含 Excel（多为"余额表 + 序时账"导出对）：交由 excel_dir 读取器
            # 校验配对；缺文件由读取器报"缺哪个"，比在此处泛化报错更可行动。
            return "excel_dir"
        raise UnsupportedInputError(
            f"目录既不含 .jsonl 数据集、也不含 .xml 接口账、也不含 .xls/.xlsx 账套导出、"
            f"也不是国标文本接口（缺 GSSM.txt）、也不是 eCPA 接口目录（缺 SHCZ.DEF/SHCT.txt）: {path}"
        )
    if not path.exists():
        raise FileNotFoundError(f"输入不存在: {path}")
    suffix = path.suffix.lower()
    if suffix == ".eadt":
        return "eadt"
    if suffix == ".ecpa":
        return "ecpa"
    if suffix == ".edat":
        return "edat"
    if suffix in (".xml",):
        return "gbxml"
    if suffix in (".xlsx", ".xlsm", ".xls"):
        # `.xls`（BIFF 旧格式）也归入 xlsx 形态：由 xlsx_adapter 给出**可行动**的
        # "请另存为 .xlsx" 提示，而不是在此抛出泛化的"无法识别格式"。
        return "xlsx"
    if suffix in (".mdb", ".accdb"):
        return "eadt"
    if suffix in _ENCRYPTED_SUFFIXES:
        # 加密容器：给出**可行动**的报错（说明加密事实 + 指出同账套可读副本），
        # 而不是与"格式不认识"混为一谈——后者会让人误以为是解析器没写。
        raise _encrypted_input_error(path)
    raise UnsupportedInputError(
        f"无法识别的输入格式: {path}（suffix={suffix or '无'}）；"
        f"支持: 含 .jsonl 的目录、含 .xml 的国标接口账目录、含 .xls/.xlsx 的"
        f"余额表+序时账目录、eCPA 接口目录（含 SHCZ.DEF）、"
        f".eadt / .ecpa / .edat / .mdb / .xlsx / .xls"
    )


def load_auto(source: str | Path, db_password: Optional[str] = None,
              allow_fallback: bool = True) -> LedgerData:
    """按输入形态自动分派到对应读取器（推荐入口）。

    - 含 ``*.jsonl`` 的目录        -> :func:`load_from_jsonl`（紧凑数据集）
    - 含 ``*.xml`` 的目录 / .xml   -> ``gbxml_parser.load_from_gbxml``（GB/T 24589 接口账）
    - 含 ``GSSM.txt`` 的目录       -> ``gbtxt.load_from_gbtxt``（GB/T 19581 国标文本接口）
    - 含 ``SHCZ.DEF`` 的目录       -> ``ecpa_std.load_from_ecpa_std``（eCPA 上海标准 SH2.1 接口）
    - 含 ``.xls``/``.xlsx`` 的目录 -> ``xlsx_adapter.load_from_excel_dir``（余额表+序时账对）
    - ``.eadt`` / ``.mdb``         -> :func:`load_from_eadt`（底稿侧 Jet4 账套库）
    - ``.ecpa``                    -> ``ecpa_adapter.load_from_ecpa``（查证侧 Jet4 账套库）
    - ``.eDat``                    -> ``edat.load_from_edat``（独立接口导出的账套数据包；
      加密包需口令，缺口令时抛 ``EncryptedInputError`` 并列出成员清单）
    - ``.xlsx``                    -> ``xlsx_adapter.load_from_xlsx``（财务软件 Excel 备份账套）

    后两者的适配模块按需惰性导入；模块缺失时给出明确的实现提示而非隐式跳过。
    """
    kind = detect_input_kind(source)
    if kind == "jsonl":
        return load_from_jsonl(source)
    if kind == "eadt":
        return load_from_eadt(source, db_password=db_password)
    if kind == "ecpa_std":
        from workbench.data.ecpa_std import load_from_ecpa_std

        return load_from_ecpa_std(source)
    if kind == "gbtxt":
        from workbench.data.gbtxt import load_from_gbtxt

        return load_from_gbtxt(source)
    if kind == "edat":
        from workbench.data.edat import find_readable_sibling, load_from_edat

        try:
            return load_from_edat(source, password=db_password)
        except EncryptedInputError:
            sibling = find_readable_sibling(source) if allow_fallback else None
            if sibling is None:
                raise
            # 自动降级：同目录同名可读副本（.ecpa/.eadt）。降级事实**必须留痕**，
            # 否则审计上会被误认为"读的就是 .eDat 本身"。
            logger.warning("[读取] %s 加密不可读，自动改读同账套副本 %s", source, sibling)
            ledger = load_auto(sibling, db_password, allow_fallback=False)
            ledger.source = f"{source} → {sibling}（自动降级）"
            from workbench.data.provenance import (
                PROVENANCE_NOTES_KEY,
                provenance_notes_frame,
            )

            ledger.extras[PROVENANCE_NOTES_KEY] = provenance_notes_frame(
                str(source), "ZipCrypto 加密且未提供口令，改读同名可读副本")
            return ledger
    if kind == "excel_dir":
        from workbench.data.xlsx_adapter import load_from_excel_dir

        return load_from_excel_dir(source)
    if kind == "xlsx":
        try:
            from workbench.data.xlsx_adapter import load_from_xlsx
        except ImportError as exc:  # pragma: no cover - 取决于是否已实现
            raise UnsupportedInputError(
                "Excel 备份账套读取器尚未实现（workbench.data.xlsx_adapter）。"
                f"原始错误: {exc}"
            ) from exc
        return load_from_xlsx(source)
    if kind == "gbxml":
        try:
            from workbench.data.gbxml_parser import load_from_gbxml
        except ImportError as exc:  # pragma: no cover - 取决于是否已实现
            raise UnsupportedInputError(
                "国标 XML 接口账读取器尚未实现（workbench.data.gbxml_parser）。"
                f"原始错误: {exc}"
            ) from exc
        return load_from_gbxml(source)
    # kind == "ecpa"
    try:
        from workbench.data.ecpa_adapter import load_from_ecpa
    except ImportError as exc:  # pragma: no cover - 取决于是否已实现
        raise UnsupportedInputError(
            ".ecpa 查证账套读取器尚未实现（workbench.data.ecpa_adapter）。"
            "注意：.ecpa 的表结构与 .eadt 不同，不能用 load_from_eadt 读取。"
            f"原始错误: {exc}"
        ) from exc
    return load_from_ecpa(source, db_password=db_password)
