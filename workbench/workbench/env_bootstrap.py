# -*- coding: utf-8 -*-
"""运行环境自愈：定位 Tcl/Tk 并注入环境变量。

为什么需要
----------
本项目 ``.venv`` 由 uv 托管的 CPython 3.12.13 创建，该解释器后来被删除，
导致 ``sys.base_prefix`` 回退到工作区根，Python 找不到自带 ``tcl`` 数据目录：

    TclError: Can't find a usable init.tcl in the following directories: ...

后果是**所有 tkinter 图形入口**（``desktop.py`` / ``launcher`` 菜单 / ``ecpa_gui.py``）
一启动就崩。实测系统里另有一个完整 Python 3.12.10（含 tcl8.6 / tk8.6），
只要把 ``TCL_LIBRARY`` / ``TK_LIBRARY`` 指向它，venv 内的 Tk 即可正常工作。

本模块只做三件事：
1. ``find_tcl()``    —— 按优先级在常见位置找 ``tcl8.6`` 与 ``tk8.6`` 数据目录；
2. ``ensure_tcl()``  —— 找到就写入 ``os.environ``（幂等，已可用则不动）；
3. ``describe()``    —— 返回结构化体检结果，供 ``scripts/doctor.py`` 与 GUI 使用。

不修改任何系统设置、不安装依赖、不动 venv 结构。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Iterable

__all__ = ["find_tcl", "ensure_tcl", "ensure_native_dlls", "describe", "TCL_ENV", "TK_ENV"]

TCL_ENV = "TCL_LIBRARY"
TK_ENV = "TK_LIBRARY"
#: 已加入的 DLL 搜索目录（避免重复 add_dll_directory）
_ADDED_DLL_DIRS: set[str] = set()


def _is_tcl_dir(p: Path) -> bool:
    try:
        return p.is_dir() and (p / "init.tcl").is_file()
    except OSError:
        return False


def _is_tk_dir(p: Path) -> bool:
    try:
        return p.is_dir() and (p / "tk.tcl").is_file()
    except OSError:
        return False


def _pair_from_root(root: Path) -> tuple[Path, Path] | None:
    """给定 Python 安装根，返回 (tcl8.6, tk8.6)。"""
    tcl_root = root / "tcl"
    if not tcl_root.is_dir():
        return None
    tcl = tcl_root / "tcl8.6"
    tk = tcl_root / "tk8.6"
    if _is_tcl_dir(tcl) and _is_tk_dir(tk):
        return tcl, tk
    # 兜底：tcl 目录下直接就是 tcl8.6 内容（少数发行版）
    if _is_tcl_dir(tcl_root) and _is_tk_dir(tcl_root):
        return tcl_root, tcl_root
    return None


def _candidate_roots() -> Iterable[Path]:
    """按优先级枚举可能的 Python 安装根目录。"""
    seen: set[str] = set()

    def push(p: str | Path | None) -> Iterable[Path]:
        if not p:
            return ()
        try:
            path = Path(p)
        except (TypeError, ValueError):
            return ()
        key = str(path).lower()
        if key in seen:
            return ()
        seen.add(key)
        return (path,)

    # 1) 当前解释器（正常安装时 Tcl 就在 base_prefix 下）
    yield from push(getattr(sys, "base_prefix", None))
    yield from push(getattr(sys, "prefix", None))
    # 2) sys.executable 的上级（venv 里 executable 在 .venv\Scripts）
    exe = Path(sys.executable)
    yield from push(exe.parent.parent if exe.parent.name.lower() == "scripts" else exe.parent)
    # 3) py 启动器登记的其它解释器
    for line in _py_launcher_paths():
        yield from push(line)
    # 4) 常见安装位置
    local = os.environ.get("LOCALAPPDATA")
    if local:
        base = Path(local) / "Programs" / "Python"
        if base.is_dir():
            for child in sorted(base.glob("Python3*"), reverse=True):
                yield from push(child)
    for base in (Path("C:/Python312"), Path("C:/Python311"), Path("C:/Python310"),
                 Path("C:/Program Files/Python312"), Path("C:/Program Files/Python311")):
        yield from push(base)
    # 5) 注册表（Windows 专用，失败静默）
    for p in _registry_install_paths():
        yield from push(p)


def _py_launcher_paths() -> list[str]:
    if os.name != "nt":
        return []
    try:
        out = subprocess.run(
            ["py", "-0p"], capture_output=True, text=True, timeout=8,
            encoding="utf-8", errors="replace",
        )
    except (OSError, subprocess.SubprocessError):
        return []
    paths: list[str] = []
    for line in (out.stdout or "").splitlines():
        # 形如:  -V:3.12 *        <python-dir>\python.exe
        parts = line.split()
        if not parts:
            continue
        cand = parts[-1]
        if cand.lower().endswith("python.exe"):
            paths.append(str(Path(cand).parent))
    return paths


def _registry_install_paths() -> list[str]:
    if os.name != "nt":
        return []
    try:
        import winreg  # type: ignore
    except ImportError:
        return []
    found: list[str] = []
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for key_name in (r"SOFTWARE\Python\PythonCore", r"SOFTWARE\WOW6432Node\Python\PythonCore"):
            try:
                with winreg.OpenKey(hive, key_name) as root:
                    i = 0
                    while True:
                        try:
                            ver = winreg.EnumKey(root, i)
                        except OSError:
                            break
                        i += 1
                        try:
                            with winreg.OpenKey(root, ver + r"\InstallPath") as ip:
                                val, _ = winreg.QueryValueEx(ip, "")
                                if val:
                                    found.append(str(val))
                        except OSError:
                            continue
            except OSError:
                continue
    return found


def find_tcl() -> tuple[Path, Path, str] | None:
    """返回 ``(tcl_dir, tk_dir, 来源说明)``；找不到返回 ``None``。"""
    # 已设置且有效 → 直接认账（幂等）
    env_tcl = os.environ.get(TCL_ENV)
    env_tk = os.environ.get(TK_ENV)
    if env_tcl and env_tk and _is_tcl_dir(Path(env_tcl)) and _is_tk_dir(Path(env_tk)):
        return Path(env_tcl), Path(env_tk), "env"

    for root in _candidate_roots():
        pair = _pair_from_root(root)
        if pair:
            return pair[0], pair[1], str(root)
    return None


#: Python 安装根的标志性 DLL（用于排除"只是个目录"的候选）
_PY_ROOT_MARKERS = ("python3.dll", "python312.dll", "python311.dll", "python310.dll")


def _dll_dirs_for(root: Path) -> list[str]:
    """给定候选根，返回真正可用的 DLL 目录。

    注意：**不能**把 ``root`` 无条件当作 DLL 目录——``sys.base_prefix`` 失效时会退化成
    工作区目录，把工作区塞进 DLL 搜索路径既无效也不安全。只接受：
    ① ``<root>/DLLs`` 存在；② ``<root>`` 内含 ``python3xx.dll``（真正的安装根）。
    """
    dirs: list[str] = []
    dlls = root / "DLLs"
    if dlls.is_dir():
        dirs.append(str(dlls))
    if any((root / marker).is_file() for marker in _PY_ROOT_MARKERS):
        dirs.append(str(root))
    return dirs


def find_native_dll_dirs() -> list[str]:
    """返回可用于扩展模块 DLL 解析的目录（Windows：``<root>\\DLLs`` 与含 python3xx.dll 的根）。"""
    if os.name != "nt":
        return []
    for root in _candidate_roots():
        try:
            dirs = _dll_dirs_for(root)
        except OSError:
            continue
        if dirs:
            return dirs
    return []


def ensure_native_dlls() -> dict[str, Any]:
    """把可用 Python 安装的 DLL 目录加入扩展模块搜索路径（幂等）。

    背景（本机实测）：venv 的基底 CPython 被删除后，``sys.base_prefix`` 失效，
    ``cv2`` 等 C 扩展在导入时报 ``DLL load failed while importing cv2: 找不到指定的模块``——
    OpenCV/RapidOCR 因此整体不可用。把系统 Python 的 ``DLLs`` 目录
    （以及安装根，内含 python3.dll）加入 ``os.add_dll_directory`` 后即可正常导入。
    """
    if os.name != "nt":
        return {"ok": True, "folders": [], "notes": ["非 Windows 平台，跳过"]}
    dirs = find_native_dll_dirs()
    added: list[str] = []
    for d in dirs:
        key = d.lower()
        if key in _ADDED_DLL_DIRS:
            continue
        try:
            os.add_dll_directory(d)
        except OSError:
            continue
        _ADDED_DLL_DIRS.add(key)
        added.append(d)
    ok = bool(_ADDED_DLL_DIRS)
    return {
        "ok": ok,
        "folders": sorted(_ADDED_DLL_DIRS),
        "added": added,
        "notes": [] if ok else ["未找到含 DLLs 目录的 Python 安装；C 扩展（cv2 等）可能无法导入"],
    }


def ensure_tcl() -> dict[str, Any]:
    """确保 Tcl/Tk 环境变量可用（幂等）。返回结构化结果。"""
    found = find_tcl()
    if not found:
        return {
            "ok": False,
            "tcl_library": os.environ.get(TCL_ENV, ""),
            "tk_library": os.environ.get(TK_ENV, ""),
            "source": "",
            "notes": [
                "未找到带 tcl8.6/tk8.6 的 Python 安装。",
                "修复：安装官方 Python 3.12（含 tcl/tk）后重跑本命令，",
                "或手动设置 TCL_LIBRARY=<...>\\tcl\\tcl8.6 与 TK_LIBRARY=<...>\\tcl\\tk8.6。",
            ],
        }
    tcl_dir, tk_dir, source = found
    os.environ[TCL_ENV] = str(tcl_dir)
    os.environ[TK_ENV] = str(tk_dir)
    ensure_native_dlls()  # 同一份 Python 安装的 DLLs 目录，cv2 等扩展也依赖它
    return {
        "ok": True,
        "tcl_library": str(tcl_dir),
        "tk_library": str(tk_dir),
        "source": source,
        "notes": [],
    }


def tkinter_works() -> tuple[bool, str]:
    """真实创建一次 Tcl 解释器与 Tk 根窗口，验证可用性（会先尝试注入 Tcl 路径）。"""
    ensure_tcl()
    try:
        import tkinter

        interp = tkinter.Tcl()
        version = str(interp.eval("info patchlevel"))
        try:
            root = tkinter.Tk()
            root.withdraw()
            root.update_idletasks()
            root.destroy()
        except Exception as exc:  # noqa: BLE001 - Tcl 可用但 Tk 不可用时如实报出
            return False, f"Tcl {version} 可用，但 Tk 不可用：{type(exc).__name__}: {exc}"
        return True, f"Tcl/Tk {version}"
    except Exception as exc:  # noqa: BLE001 - 需要把真实原因报给用户
        return False, f"{type(exc).__name__}: {exc}"


def describe() -> dict[str, Any]:
    """体检结果：venv 是否孤儿、Tcl 是否可用、修复建议。"""
    base_prefix = str(getattr(sys, "base_prefix", ""))
    prefix = str(getattr(sys, "prefix", ""))
    orphan = bool(base_prefix) and Path(base_prefix).resolve() == Path(prefix).resolve().parent
    info = ensure_tcl()
    dll = ensure_native_dlls()
    ok, detail = tkinter_works()
    return {
        "python": sys.version.split()[0],
        "executable": sys.executable,
        "prefix": prefix,
        "base_prefix": base_prefix,
        "venv_orphan": orphan,
        **info,
        "tkinter_works": ok,
        "tkinter_detail": detail,
        "native_dll_dirs": dll["folders"],
        "native_dll_ok": dll["ok"],
    }


def main(argv: list[str] | None = None) -> int:
    import argparse
    import json

    ap = argparse.ArgumentParser(description="定位 Tcl/Tk 并注入环境变量（供 GUI 与 .bat 复用）")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--export", choices=["bat", "ps1", "sh"], help="输出可直接执行的 export 语句")
    args = ap.parse_args(argv)

    info = ensure_tcl()
    if args.export:
        if not info["ok"]:
            print("[bootstrap] 未找到 Tcl/Tk，无法导出环境变量")
            return 1
        if args.export == "bat":
            print(f'set {TCL_ENV}={info["tcl_library"]}')
            print(f'set {TK_ENV}={info["tk_library"]}')
        elif args.export == "ps1":
            print(f'$env:{TCL_ENV}="{info["tcl_library"]}"')
            print(f'$env:{TK_ENV}="{info["tk_library"]}"')
        else:
            print(f'export {TCL_ENV}="{info["tcl_library"]}"')
            print(f'export {TK_ENV}="{info["tk_library"]}"')
        return 0
    if args.json:
        print(json.dumps(info, ensure_ascii=False, indent=2))
    else:
        if info["ok"]:
            print(f"[bootstrap] Tcl/Tk 就绪：{info['tcl_library']}（来源 {info['source']}）")
        else:
            print("[bootstrap] 未找到 Tcl/Tk：")
            for note in info["notes"]:
                print("  " + note)
    return 0 if info["ok"] else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
