"""事务所模板基线（M1–M4，商业化方案 §2.6.2，2026-11-19）。

- M1 ``load_baseline``：``rules/special/firm_baseline.json``（baseline_id + 版本 +
  允许套件清单 + 母版 sha256 + 事务所签名）；文件缺失/损坏时显式报错，
  不静默放行（基线是门禁，不是装饰）。
- M2 ``validate_master``：生成底稿时校验 master_id 与母版内容哈希都在基线内。
- M3 ``deviation_report``：项目实际用过的 master 列表与基线比对，输出非标准项清单。
- M4 ``archive_stamp``：归档 manifest 追加 baseline_id 与母版哈希（导出留痕）。

约束语义（方案 §2.6）：这类要求必须 100% 发生在服务端代码，不能靠提示词。
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path
from typing import Any

RULES_DIR = Path(__file__).resolve().parent.parent / "rules" / "special"
BASELINE_PATH = RULES_DIR / "firm_baseline.json"
SUITE_DIR = Path(__file__).resolve().parent.parent / "rules" / "wp_library" / "suites"
GENERATION_LEDGER_NAME = "生成台账.jsonl"


class BaselineError(RuntimeError):
    """基线缺失/损坏/签名校验失败/母版越界——一律阻断，不静默。"""


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_baseline(path: Path | None = None) -> dict[str, Any]:
    target = Path(path) if path else BASELINE_PATH
    if not target.is_file():
        raise BaselineError(
            f"事务所模板基线不存在：{target}——按商业化方案 M1，基线是生成/导出的硬门禁，"
            "缺文件时必须先签发基线（firm_baseline.json），不得静默放行")
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BaselineError(f"事务所模板基线损坏（{target}）：{exc}") from exc
    for key in ("baseline_id", "version", "suites", "masters", "signature"):
        if key not in data:
            raise BaselineError(f"基线缺少必填字段：{key}")
    if not isinstance(data["masters"], dict) or not data["masters"]:
        raise BaselineError("基线 masters 必须是非空 {master_id: sha256} 映射")
    return data


def sign_baseline(path: Path) -> str:
    """签发：基线正文（除 signature 外）的 sha256，写入 signature 字段并回存。"""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    body = {k: v for k, v in data.items() if k != "signature"}
    digest = hashlib.sha256(
        json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
    data["signature"] = digest
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n",
                          encoding="utf-8")
    return digest


def verify_signature(baseline: dict[str, Any]) -> bool:
    body = {k: v for k, v in baseline.items() if k != "signature"}
    expected = hashlib.sha256(
        json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
    return baseline.get("signature") == expected


def _master_file(master_id: str) -> Path | None:
    """定位母版 JSON 文件（wp_templates/base 的生成产物）。"""
    rules_root = Path(__file__).resolve().parent.parent / "rules" / "wp_templates" / "base"
    candidates = [
        rules_root / f"master__{master_id}.json",
        rules_root / f"{master_id}.json",
    ]
    for path in candidates:
        if path.is_file():
            return path
    return None


def _norm_master_id(value: str) -> str:
    """母版 ID 归一化：索引用括号、基线用下划线，生成入口两种都接受。"""
    text = str(value or "").strip()
    for ch in ("(", ")", "（", "）", "_", "-", " "):
        text = text.replace(ch, "")
    return text.casefold()


def validate_master(master_id: str, baseline: dict[str, Any] | None = None) -> dict[str, Any]:
    """M2：生成底稿前校验 master_id 在基线内，且母版文件 sha256 与基线一致。"""
    base = baseline if baseline is not None else load_baseline()
    masters = base["masters"]
    if master_id not in masters:
        target = _norm_master_id(master_id)
        matched = next((key for key in masters if _norm_master_id(key) == target), None)
        if matched is None:
            raise BaselineError(
                f"母版 {master_id} 不在事务所基线 {base.get('baseline_id')} 内"
                "（M2 套件锁定：换套件需管理员令牌）")
        master_id = matched
    entry = masters[master_id]
    expected = entry.get("sha256") if isinstance(entry, dict) else str(entry)
    path = _master_file(master_id)
    if path is None:
        raise BaselineError(
            f"母版 {master_id} 的本地文件缺失（基线要求 sha256={str(expected)[:12]}…）")
    actual = sha256_file(path)
    if expected and actual != expected:
        raise BaselineError(
            f"母版 {master_id} 内容与基线不一致：actual={actual[:12]}… expected={str(expected)[:12]}…"
            "（模板文件被改动，须质控重新签发基线）")
    return {"master_id": master_id, "sha256": actual,
            "baseline_id": base.get("baseline_id"),
            "baseline_version": base.get("version")}


def deviation_report(used_masters: list[str],
                     baseline: dict[str, Any] | None = None) -> dict[str, Any]:
    """M3：项目实际 master 列表 vs 基线，输出非标准项清单（只读对账）。"""
    base = baseline if baseline is not None else load_baseline()
    masters = base["masters"]
    standard, non_standard = [], []
    for master_id in sorted(set(used_masters)):
        if master_id in masters:
            standard.append(master_id)
        else:
            non_standard.append(master_id)
    return {"baseline_id": base.get("baseline_id"), "baseline_version": base.get("version"),
            "standard": standard, "non_standard": non_standard,
            "is_clean": not non_standard}


def archive_stamp(used_masters: list[str],
                  baseline: dict[str, Any] | None = None) -> dict[str, Any]:
    """M4：归档 manifest 追加段（baseline_id + 母版哈希快照）。"""
    base = baseline if baseline is not None else load_baseline()
    masters = base["masters"]
    stamps = {}
    for master_id in sorted(set(used_masters)):
        entry = masters.get(master_id)
        if isinstance(entry, dict):
            stamps[master_id] = entry.get("sha256")
        elif isinstance(entry, str):
            stamps[master_id] = entry
        else:
            path = _master_file(master_id)
            stamps[master_id] = sha256_file(path) if path else None
    report = deviation_report(used_masters, base)
    return {"baseline_id": base.get("baseline_id"), "baseline_version": base.get("version"),
            "master_sha256": stamps, "deviation": report}


# --------------------------------------------------------------------------- #
# M1 扩展（2026-11-22 模板固定收口）：套件清单哈希层 + 生成台账
# --------------------------------------------------------------------------- #
def suite_file_records() -> list[dict[str, Any]]:
    """扫描 ``wp_library/suites`` 下全部母版清单（套件锁定的哈希层）。

    每个套件目录的 ``masters.json`` 固化该档案全部母版的 exl_sha256；
    对清单文件本身做 sha256，即可把整套模板目录（含未进 base/ 的母版）钉进基线。
    """
    records: list[dict[str, Any]] = []
    if not SUITE_DIR.is_dir():
        return records
    for suite_dir in sorted(SUITE_DIR.iterdir()):
        masters_json = suite_dir / "masters.json"
        if not suite_dir.is_dir() or not masters_json.is_file():
            continue
        try:
            meta = json.loads(masters_json.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        records.append({
            "key": suite_dir.name,
            "suite": str(meta.get("suite") or ""),
            "archive": str(meta.get("archive") or ""),
            "master_count": int(meta.get("master_count") or 0),
            "sha256": sha256_file(masters_json),
        })
    return records


def verify_suite_files(baseline: dict[str, Any]) -> dict[str, Any]:
    """基线 ``suite_files`` 与磁盘 masters.json 逐一比对（模板目录防篡改）。

    基线未含 suite_files（v1.0 旧基线）时返回空结果且 all_match=True——
    旧基线只是"未覆盖套件层"，不能误报成"模板被改"。
    """
    current = {rec["key"]: rec["sha256"] for rec in suite_file_records()}
    results = []
    for entry in baseline.get("suite_files") or []:
        key = str(entry.get("key") or "")
        results.append({
            "key": key,
            "archive": str(entry.get("archive") or ""),
            "match": current.get(key) == str(entry.get("sha256") or ""),
            "missing": key not in current,
        })
    return {
        "suite_total": len(results),
        "match_total": sum(1 for item in results if item["match"]),
        "all_match": all(item["match"] for item in results),
        "suites": results,
    }


def record_generation(master_id: str, master_sha256: str, baseline_id: str,
                      *, account: str = "", index_no: str | None = None,
                      fingerprint: str = "", out_path: str = "",
                      ledger_dir: Path | None = None) -> Path:
    """生成台账（append-only JSONL）：M3 偏离检测的可靠数据源。

    只写引擎自己的输出区（``out_dir("底稿生成")``），不碰账套源文件；
    ``WORKBENCH_OUT_DIR`` 隔离打开时天然按项目分账。动态取 ``paths.out_dir``
    （测试以 monkeypatch 替换该属性时台账跟着走，不写真实输出区）。
    """
    from workbench import paths

    ledger_dir = Path(ledger_dir) if ledger_dir is not None else paths.out_dir("底稿生成")
    ledger_dir.mkdir(parents=True, exist_ok=True)
    path = ledger_dir / GENERATION_LEDGER_NAME
    line = json.dumps({
        "at": datetime.now().isoformat(timespec="seconds"),
        "master_id": master_id,
        "master_sha256": master_sha256,
        "baseline_id": baseline_id,
        "account": account,
        "index_no": index_no,
        "fingerprint": fingerprint,
        "out": out_path,
    }, ensure_ascii=False)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")
    return path


def used_masters_from_ledger(ledger_dir: Path | None = None) -> list[str]:
    """读取生成台账里用过的母版 ID（去重、保持首现顺序）。"""
    from workbench import paths

    base = Path(ledger_dir) if ledger_dir is not None else paths.out_dir("底稿生成")
    path = base / GENERATION_LEDGER_NAME
    if not path.is_file():
        return []
    seen: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        master_id = str(entry.get("master_id") or "").strip()
        if master_id and master_id not in seen:
            seen.append(master_id)
    return seen
