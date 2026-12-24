"""SEC-05 发布检查单 + ENV-01 环境前置检测（2026-11-20 决策落地）。

- SEC-05：企业智能体/技能发布前检查单——提示词禁止客户名/账套路径/内部地址、
  不勾选公开分享、AI 边界声明在场；
- ENV-01：运行前置检测（ACE OLEDB 12.0 + PowerShell），缺失给出可行动提示。
"""
from __future__ import annotations

import re

#: SEC-05 发布检查单（逐项 must-pass；任何一项不满足 → 拒绝发布）
RELEASE_CHECKLIST = (
    "提示词/技能描述不含客户名、账套文件名或路径片段",
    "提示词/技能描述不含内部地址（127.0.0.1 之外的 IP/域名、内网主机名）",
    "未勾选「公开分享」（发布范围=企业内指定成员）",
    "AI 边界声明在场（金额/结论确定性计算，AI 仅判断类）",
    "写入闸门说明在场（REA_WB_WRITE_TOOLS 默认关闭）",
    "数据留存说明在场（SEC-04 项目结清即删；SEC-06 保留 10 年）",
)

#: 禁止出现在发布件里的敏感模式（特征 token 直接匹配，避免路径反斜杠转义脆弱性）
_FORBIDDEN_TOKENS = (
    "01_ecpa", "06_test", "06.01_", "05_客户提供资料", "4_项目承做",
    "9.3_REA", "huatai_full",
)
_FORBIDDEN_PATTERNS = (
    re.compile(r"\b(192\.168|10\.\d+|172\.(1[6-9]|2\d|3[01]))\."),
    re.compile(r"(deepseek-|sk-)[A-Za-z0-9]{8,}", re.IGNORECASE),
)

#: ENV-01 前置依赖（缺失时的可行动提示）
ENV_REQUIREMENTS = (
    ("ACE OLEDB 12.0", "access", "下载并安装 Microsoft Access Database Engine 2016 Redistributable（与本机 Office 位数一致）"),
    ("PowerShell 5.1+", "powershell", "Windows 10/11 自带；如被策略禁用请放开执行策略（RemoteSigned）"),
)


def check_release_text(text: str) -> dict[str, object]:
    """SEC-05：扫描发布件文本，返回 {pass, violations}。任何违规 → 拒绝发布。"""
    violations: list[str] = []
    if not text or not text.strip():
        return {"pass": False, "violations": ["发布件为空"]}
    for token in _FORBIDDEN_TOKENS:
        if token.lower() in text.lower():
            violations.append(f"发布件含敏感路径/工程名：{token}")
    for pattern in _FORBIDDEN_PATTERNS:
        hit = pattern.search(text)
        if hit:
            violations.append(f"发布件含敏感模式：{hit.group(0)[:40]}…")
    return {"pass": not violations, "violations": violations}


def check_runtime_prerequisites() -> dict[str, object]:
    """ENV-01：ACE OLEDB 与 PowerShell 前置检测（不装 ACE 不阻断——仅 .ecpa 需要）。"""
    results: list[dict[str, object]] = []
    try:
        import winreg  # noqa: F401
        access_ok = False
        try:
            import winreg as wr
            for root in (wr.HKEY_CLASSES_ROOT,):
                try:
                    wr.OpenKey(root, r"ACE.OLEDB.12.0")
                    access_ok = True
                    break
                except OSError:
                    continue
        except ImportError:
            pass
        results.append({"name": "ACE OLEDB 12.0", "ok": access_ok,
                        "fix": "安装 Microsoft Access Database Engine 2016 Redistributable（影响 .ecpa 读取；.eadt/.xlsx 不受影响）"})
    except Exception as exc:  # noqa: BLE001 - 检测失败不阻断
        results.append({"name": "ACE OLEDB 12.0", "ok": None, "fix": f"检测失败：{exc}"})
    try:
        import subprocess

        proc = subprocess.run(["powershell", "-NoProfile", "-Command", "$PSVersionTable.PSVersion.Major"],
                              capture_output=True, text=True, timeout=15, check=False)
        ps_ok = proc.returncode == 0
        results.append({"name": "PowerShell", "ok": ps_ok,
                        "fix": "" if ps_ok else "PowerShell 不可用；.eadt 导出依赖 PowerShell"})
    except (OSError, subprocess.TimeoutExpired) as exc:
        results.append({"name": "PowerShell", "ok": False, "fix": f"检测失败：{exc}"})
    return {"kind": "env_prerequisites", "results": results,
            "all_ok": all(r["ok"] for r in results)}
