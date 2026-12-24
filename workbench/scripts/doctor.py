# -*- coding: utf-8 -*-
"""环境体检（doctor）：一条命令看清「为什么这台机器上跑不起来」。

六项检查
--------
1. Python / venv     —— 版本、是否孤儿 venv（基底解释器被删）
2. Tcl/Tk            —— 是否可创建窗口（决定 desktop/launcher/查账 GUI 能否启动）
3. 关键依赖          —— pandas / openpyxl / xlrd / pypdf / pymupdf / langgraph / pydantic / openai
4. LLM 配置          —— real（有密钥）还是 mock（降级）
5. 账套发现          —— 本机可用账套数量
6. 规则包            —— workbench/rules 下关键 JSON 是否齐全

用法::

    .venv\\Scripts\\python.exe scripts\\doctor.py          # 人类可读，退出码 0=全通过
    .venv\\Scripts\\python.exe scripts\\doctor.py --json   # 结构化（供 GUI/CI 调用）
    .venv\\Scripts\\python.exe scripts\\doctor.py --fix-hint  # 只打印失败项的可执行修复命令
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from workbench.env_bootstrap import describe as describe_env  # noqa: E402

REQUIRED_MODULES = [
    ("pandas", "数据处理"),
    ("openpyxl", "xlsx 读写"),
    ("xlrd", "旧版 xls 读取"),
    ("pypdf", "PDF 文本层"),
    ("fitz", "扫描版 PDF 渲染（pymupdf）"),
    ("langgraph", "编排层"),
    ("pydantic", "模型层"),
    ("openai", "LLM 客户端"),
]
REQUIRED_RULES = [
    "mapping_config.json",
    "statement_template.json",
    "notes_templates.json",
    "recon_rules.json",
    "cashflow_rules.json",
    "attribution_rules.json",
    "dsl_functions.json",
]


def _check_modules() -> list[dict[str, Any]]:
    out = []
    for mod, use in REQUIRED_MODULES:
        try:
            m = __import__(mod)
            ver = getattr(m, "__version__", "?")
            ok, detail = True, f"{ver}"
        except Exception as exc:  # noqa: BLE001
            ok, detail = False, f"{type(exc).__name__}: {exc}"
        out.append({"name": mod, "use": use, "ok": ok, "detail": detail})
    return out


def _check_rules() -> list[dict[str, Any]]:
    rules_dir = ROOT / "workbench" / "rules"
    out = []
    for name in REQUIRED_RULES:
        p = rules_dir / name
        out.append({
            "name": name,
            "ok": p.is_file() and p.stat().st_size > 100,
            "detail": f"{p.stat().st_size} bytes" if p.is_file() else "缺失",
        })
    return out


def _check_llm() -> dict[str, Any]:
    """判断 LLM 配置，必须走 workbench.config（与应用运行时同口径）。

    只读 os.environ 会把「.env 里已配好密钥」误报成 MOCK，且应用只认 LLM_API_KEY，
    不识别 OPENAI_API_KEY / DEEPSEEK_API_KEY，因此不能用宽口径变量表判断。
    """
    env_file = ROOT / ".env"
    file_has = env_file.is_file()
    try:
        from workbench.config import get_settings

        s = get_settings()
    except Exception as exc:  # noqa: BLE001
        return {"ok": True, "mode": "mock",
                "detail": f"配置读取失败（按 MOCK 处理）：{type(exc).__name__}: {exc}",
                "env_file": str(env_file) if file_has else "",
                "env_file_has_key": False}
    key = (s.LLM_API_KEY or "").strip()
    if s.LLM_MOCK:
        mode, detail = "mock", "LLM_MOCK=true 强制占位模式（测试/演示配置）"
    elif key:
        mode, detail = (f"real",
                        f"已配置密钥（真实推理）base={s.LLM_BASE_URL} model={s.LLM_MODEL}")
    else:
        mode, detail = "mock", "未配置密钥 → 全流程 MOCK，结果不可采信"
    return {"ok": True, "mode": mode, "detail": detail,
            "env_file": str(env_file) if file_has else "",
            "env_file_has_key": file_has}


def _check_ocr() -> dict[str, Any]:
    """OCR 双通道：本地引擎是否可用 + 视觉通道指向哪个模型。"""
    try:
        from workbench import ocr

        local_ok = ocr.available()
        local = ocr.engine_name() if local_ok else "不可用（pip install rapidocr-onnxruntime）"
    except Exception as exc:  # noqa: BLE001
        local_ok, local = False, f"{type(exc).__name__}: {exc}"
    try:
        from workbench.config import get_settings

        s = get_settings()
        vision_model = (s.OCR_VISION_MODEL or s.LLM_MODEL or "").strip()
        vision_base = (s.OCR_VISION_BASE_URL or s.LLM_BASE_URL or "").strip()
        policy = (s.OCR_ENGINE or "auto").strip()
    except Exception:  # noqa: BLE001
        vision_model, vision_base, policy = "", "", "auto"
    return {
        "ok": True,  # OCR 属能力项：缺本地引擎时仍有视觉通道，不阻断
        "local": local,
        "local_ok": local_ok,
        "vision_model": vision_model,
        "vision_base": vision_base,
        "policy": policy,
        "detail": (f"本地 {local}；视觉 {vision_model or '未配置'} @ {vision_base or '-'}；"
                   f"策略 {policy}"),
    }


def _check_ledgers() -> dict[str, Any]:
    try:
        import launcher  # type: ignore

        accounts = launcher.discover_accounts()
        return {"ok": bool(accounts), "count": len(accounts),
                "detail": f"{len(accounts)} 个账套可发现"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "count": 0, "detail": f"{type(exc).__name__}: {exc}"}


def run() -> dict[str, Any]:
    env = describe_env()
    modules = _check_modules()
    rules = _check_rules()
    llm = _check_llm()
    ledgers = _check_ledgers()
    ocr = _check_ocr()
    checks = [
        {"name": "Python / venv", "ok": True,  # 孤儿 venv 属已知噪声：功能正常，只作警告
         "warning": bool(env.get("venv_orphan", False)),
         "detail": (f"Python {env['python']}；"
                    + ("venv 基底解释器已被删除（孤儿 venv），已用 Tcl 注入兜底；"
                       "功能实测正常，建议择机重建（先 scripts\\rebuild_venv.ps1 -DryRun 看计划）"
                       if env.get("venv_orphan") else "venv 正常"))},
        {"name": "Tcl/Tk（图形入口）", "ok": bool(env.get("tkinter_works")),
         "detail": env.get("tkinter_detail", "")},
        {"name": "关键依赖", "ok": all(m["ok"] for m in modules),
         "detail": ", ".join(f"{m['name']}{'' if m['ok'] else '✗'}" for m in modules)},
        {"name": "LLM 配置", "ok": True,  # 缺密钥属降级而非故障
         "detail": llm["detail"]},
        {"name": "账套发现", "ok": ledgers["ok"], "detail": ledgers["detail"]},
        {"name": "OCR 双通道", "ok": True, "detail": ocr["detail"]},
        {"name": "规则包", "ok": all(r["ok"] for r in rules),
         "detail": ", ".join(f"{r['name']}{'' if r['ok'] else '✗'}" for r in rules)},
    ]
    failed = [c for c in checks if not c["ok"]]
    warnings = [c["name"] for c in checks if c.get("warning")]
    return {
        "ok": not failed,
        "failed": [c["name"] for c in failed],
        "warnings": warnings,
        "env": env,
        "modules": modules,
        "rules": rules,
        "llm": llm,
        "ledgers": ledgers,
        "ocr": ocr,
        "checks": checks,
    }


def fix_hints(report: dict[str, Any]) -> dict[str, str]:
    """失败项 → 可直接执行的修复命令（不自动执行，只提示）。"""
    py = r".venv\Scripts\python.exe"
    return {
        "Tcl/Tk（图形入口）": f"{py} scripts\\bootstrap_env.py    # 定位并注入 TCL_LIBRARY/TK_LIBRARY",
        "关键依赖": f'{py} -m pip install -e ".[dev]"          # 重装项目依赖',
        "账套发现": "检查 corpus\\01_ecpa\\ecpa_账套 是否存在，或设置 WORKBENCH_DATA_DIR（或运行 scripts\\bootstrap_env.py / scripts\\doctor.py 重建环境）",
        "规则包": f"{py} scripts\\build_wp_library.py           # 重建 workbench/rules 资产",
        "Python / venv": ("powershell -ExecutionPolicy Bypass -File scripts\\rebuild_venv.ps1 -DryRun"
                          "   # 查看重建计划，确认后去掉 -DryRun 执行重建"),
        # OCR 检查目前恒为 ok（属能力项，缺本地引擎仍有视觉通道）；此处仍给建议，
        # 保证任何检查项一旦转为失败都有可执行出口（OCR 具体方案另开会话处理）。
        "OCR 双通道": (f"{py} -m pip install rapidocr-onnxruntime"
                       "（需先装 VC++ 运行库）；或改用视觉通道：.env 的 OCR_ENGINE=llm"),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="auditpine 环境体检")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--fix-hint", action="store_true", help="只打印失败项的修复命令")
    args = ap.parse_args(argv)

    report = run()
    if args.fix_hint:
        hints = fix_hints(report)
        if not report["failed"]:
            print("无失败项，无需修复。")
            print("复检：.venv\\Scripts\\python.exe scripts\\doctor.py --json")
        for name in report["failed"]:
            print(f"[{name}] {hints.get(name, '（无建议）')}")
        return 0 if report["ok"] else 1
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print("=" * 68)
        print("年审智能工作台 · 环境体检")
        print("=" * 68)
        for c in report["checks"]:
            mark = "✓" if c["ok"] else "✗"
            print(f"  {mark} {c['name']:<18} {c['detail']}")
        env = report["env"]
        if env.get("tkinter_works"):
            print(f"\n  Tcl: {env['tcl_library']}\n  Tk : {env['tk_library']}")
        print("=" * 68)
        if report["ok"]:
            print("结论：环境可用（LLM 为 mock 时请配置密钥后再采信 AI 结论）")
        else:
            print("结论：存在阻断项 → " + ", ".join(report["failed"]))
            print("修复：.venv\\Scripts\\python.exe scripts\\bootstrap_env.py   # 先注入 Tcl")
    return 0 if report["ok"] else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
