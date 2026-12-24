"""SEC-01（2026-11-19）：启动期检测 .env 明文模型密钥是否处于共享位置。

商业化方案 §4.6：共享盘上的 ``.env`` 等于全员共享一把 LLM Key 且无法追责。
``check_env_location`` 在服务启动时调用：共享位置且含密钥 → 抛 ``SharedKeyError``
阻断启动；无法确认是否共享时按红线**宁可误拦**。
"""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path


class SharedKeyError(RuntimeError):
    """`.env` 明文密钥处于共享位置（或无法确认安全），按红线阻断启动。"""


def _is_unc(path: Path) -> bool:
    text = str(path)
    return text.startswith(("\\\\", "//"))


def _default_is_shared(path: Path) -> bool | None:
    """Windows 语义判定：UNC=True；盘符经 ``net use`` 查映射；无盘符=None（未知）。"""
    if _is_unc(path):
        return True
    import re
    import subprocess

    m = re.match(r"([A-Za-z]):", str(path))
    if not m:
        return None  # 非标准 Windows 路径 → 无法确认
    drive = m.group(1).upper()
    try:
        proc = subprocess.run(["net", "use"], capture_output=True, text=True,
                              encoding="gbk", errors="replace", timeout=10,
                              check=False)
    except (OSError, subprocess.TimeoutExpired):
        return True  # 无法确认 → 疑似共享
    for line in proc.stdout.splitlines():
        upper = line.upper()
        if drive + ":" in upper and ("\\\\" in line or "MICROSOFT WINDOWS NETWORK" in upper):
            return True
    return False


def check_env_location(env_path: Path, *,
                       required_keys: tuple[str, ...] = ("LLM_API_KEY",),
                       is_shared: Callable[[Path], bool | None] | None = None) -> dict:
    """检测 ``.env`` 位置与密钥；共享位置（或无法确认安全）且含密钥 → 抛错。

    返回诊断 dict（location/shared/keys_present），供启动日志与安装检查使用。
    """
    is_shared_fn: Callable[[Path], bool | None] = is_shared or _default_is_shared
    env_path = Path(env_path)
    if not env_path.is_file():
        return {"location": str(env_path), "shared": False,
                "keys_present": [], "note": ".env 不存在（未配置模型，跳过检测）"}
    shared = is_shared_fn(env_path)
    keys_present = []
    try:
        for line in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key = line.split("=", 1)[0].strip()
            value = line.split("=", 1)[1].strip()
            if key in required_keys and value:
                keys_present.append(key)
    except OSError as exc:
        raise SharedKeyError(f".env 不可读：{exc}") from exc
    if shared and keys_present:
        raise SharedKeyError(
            f"SEC-01 红线：.env（含 {', '.join(keys_present)} 明文密钥）位于共享位置 "
            f"{env_path}。共享盘分发等于全员共享一把 Key 且无法追责——请把 .env 移到"
            "每人本机目录，并在安装脚本中各自录入密钥。")
    if shared is None and keys_present:
        raise SharedKeyError(f"SEC-01 红线：无法确认 .env 位置是否共享（{env_path}）——"
                             "红线宁可误拦，请移到本地盘后重试。")
    return {"location": str(env_path), "shared": bool(shared),
            "keys_present": keys_present}
