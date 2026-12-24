# -*- coding: utf-8 -*-
"""Excel 公式重算（COM 真算，不是 openpyxl 估算）。

为什么需要本模块
----------------
openpyxl 只写公式文本、不产生缓存值：``load_workbook(data_only=True)`` 读回是
``None``，下游按值聚合或门禁会把「未计算」误判成「零/空」。本模块驱动本机
Excel（COM）执行 ``Application.CalculateFullRebuild()`` 全量重算后保存，让
Excel 自己写入缓存值；**公式与格式不变**，只是补上缓存值。

约束
----
- 用 ``DispatchEx("Excel.Application")`` 启动独立实例，``DisplayAlerts=False``、
  ``Visible=False``，不抢占用户正在编辑的 Excel；
- 无论成功失败都在 ``finally`` 中 ``Close`` / ``Quit``，不留后台进程；
- Excel 不可用或 COM 抛异常一律 **fail-closed**：抛 :class:`ExcelRecalcError`，
  绝不返回假的 ``recalculated=True``；
- 可用性检测结果在进程内缓存，避免每次调用都启动 Excel。
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

__all__ = [
    "ExcelRecalcError",
    "excel_available",
    "recalculate_workbook",
    "recalculate_workbooks",
    "recalculate_if_available",
]

#: Excel 不可用时的统一原因文本（渲染流程原样记录，便于排查）
UNAVAILABLE_REASON = "Excel COM 不可用"

#: ``xlCalculationAutomatic``
_XL_CALCULATION_AUTOMATIC = -4105

#: 可用性缓存（``None`` = 尚未检测）
_available: bool | None = None


class ExcelRecalcError(RuntimeError):
    """Excel 不可用 / COM 调用失败 / 重算超时。"""


def _load_client() -> Any:
    """导入 ``win32com.client``；pywin32 缺失时返回 ``None``。"""
    try:
        import win32com.client  # noqa: PLC0415 - 可选依赖，按需导入
    except Exception:  # noqa: BLE001 - 缺依赖按不可用处理
        return None
    return win32com.client


def excel_available(force: bool = False) -> bool:
    """本机 Excel COM 是否可用（结果缓存，不每次启动 Excel）。

    ``force=True`` 强制重新探测（例如用户刚修好 Office 之后）。
    """
    global _available
    if _available is not None and not force:
        return _available
    client = _load_client()
    if client is None:
        _available = False
        return False
    app = None
    try:
        app = client.DispatchEx("Excel.Application")
        app.Visible = False
        app.DisplayAlerts = False
        _available = True
    except Exception:  # noqa: BLE001 - 任何 COM 异常都视为不可用
        _available = False
    finally:
        if app is not None:
            try:
                app.Quit()
            except Exception:  # noqa: BLE001 - 释放失败不覆盖探测结论
                pass
    return bool(_available)


def _close_quietly(workbook: Any) -> None:
    if workbook is None:
        return
    try:
        workbook.Close(SaveChanges=False)
    except Exception:  # noqa: BLE001 - 已关闭/已释放
        pass


def _quit_quietly(app: Any) -> None:
    if app is None:
        return
    try:
        app.Quit()
    except Exception:  # noqa: BLE001 - 已退出/已释放
        pass


def _recalculate_once(path: Path) -> dict:
    """在一个独立的 Excel 实例中打开 → 全量重算 → 保存 → 关闭。"""
    client = _load_client()
    if client is None:
        raise ExcelRecalcError(UNAVAILABLE_REASON)
    app = None
    workbook = None
    started = time.perf_counter()
    try:
        app = client.DispatchEx("Excel.Application")
        app.Visible = False
        app.DisplayAlerts = False
        app.ScreenUpdating = False
        app.EnableEvents = False
        try:
            app.Calculation = _XL_CALCULATION_AUTOMATIC
        except Exception:  # noqa: BLE001 - 部分版本只读，不影响显式重算
            pass
        workbook = app.Workbooks.Open(str(path), UpdateLinks=0, ReadOnly=False)
        app.CalculateFullRebuild()
        workbook.Save()
        sheets = int(workbook.Sheets.Count)
    except ExcelRecalcError:
        raise
    except Exception as exc:  # noqa: BLE001 - 统一转换为领域异常（fail-closed）
        raise ExcelRecalcError(f"Excel 重算失败：{type(exc).__name__}: {exc}") from exc
    finally:
        _close_quietly(workbook)
        _quit_quietly(app)
    return {
        "recalculated": True,
        "path": str(path),
        "sheets": sheets,
        "elapsed_ms": int(round((time.perf_counter() - started) * 1000)),
    }


def recalculate_workbook(path: str | Path, *, timeout: float | None = 120) -> dict:
    """用 Excel 全量重算工作簿并保存，返回重算报告。

    :param path: 已存在的 ``.xlsx`` / ``.xlsm`` 路径。
    :param timeout: 等待重算完成的上限（秒）；``None`` 表示不限。超时抛
        :class:`ExcelRecalcError`（后台线程会自行收尾并退出 Excel）。
    :raises ExcelRecalcError: 文件不存在、Excel 不可用、COM 异常或超时。

    返回 ``{"recalculated": True, "path": str, "sheets": n, "elapsed_ms": int}``。
    """
    target = Path(path)
    if not target.is_file():
        raise ExcelRecalcError(f"工作簿不存在：{target}")
    if timeout is not None and float(timeout) <= 0:
        raise ExcelRecalcError(f"重算超时参数非法：timeout={timeout}")

    # COM 必须在有 COM 初始化的线程里创建；用工作线程包一层才能落实 timeout。
    box: dict[str, Any] = {}

    def worker() -> None:
        try:
            import pythoncom  # noqa: PLC0415 - 仅重算时需要

            pythoncom.CoInitialize()
        except Exception:  # noqa: BLE001 - 无 pythoncom 时仍尝试调用，失败会转异常
            pythoncom = None  # type: ignore[assignment]
        try:
            box["report"] = _recalculate_once(target)
        except BaseException as exc:  # noqa: BLE001 - 交回主线程统一抛出
            box["error"] = exc
        finally:
            if pythoncom is not None:
                try:
                    pythoncom.CoUninitialize()
                except Exception:  # noqa: BLE001
                    pass

    thread = threading.Thread(target=worker, name="excel-recalc", daemon=True)
    thread.start()
    thread.join(None if timeout is None else float(timeout))
    if thread.is_alive():
        raise ExcelRecalcError(f"Excel 重算超时（{timeout}s）：{target}")

    error = box.get("error")
    if error is not None:
        if isinstance(error, ExcelRecalcError):
            raise error
        raise ExcelRecalcError(f"Excel 重算失败：{type(error).__name__}: {error}") from error
    return dict(box["report"])


def recalculate_if_available(path: str | Path) -> dict:
    """可用则重算并返回报告；不可用返回 ``{"recalculated": False, "reason": ...}``。

    供渲染流程显式记录「有没有真算」——不抛错、也不假装成功。
    """
    if not excel_available():
        return {"recalculated": False, "reason": UNAVAILABLE_REASON}
    try:
        return recalculate_workbook(path)
    except ExcelRecalcError as exc:
        return {"recalculated": False, "reason": str(exc)}


def _recalculate_many_once(paths: list[Path]) -> dict:
    """一个 Excel 实例内批量打开/重算/保存，避免 280 次启动 Excel。"""
    client = _load_client()
    if client is None:
        raise ExcelRecalcError(UNAVAILABLE_REASON)
    app = None
    started = time.perf_counter()
    failed: list[dict] = []
    done = 0
    try:
        app = client.DispatchEx("Excel.Application")
        app.Visible = False
        app.DisplayAlerts = False
        app.ScreenUpdating = False
        app.EnableEvents = False
        try:
            app.Calculation = _XL_CALCULATION_AUTOMATIC
        except Exception:  # noqa: BLE001
            pass
        for path in paths:
            workbook = None
            try:
                workbook = app.Workbooks.Open(str(path), UpdateLinks=0, ReadOnly=False)
                app.CalculateFullRebuild()
                workbook.Save()
                done += 1
            except Exception as exc:  # noqa: BLE001 - 单个文件失败不拖垮整批
                failed.append({"path": str(path), "error": f"{type(exc).__name__}: {exc}"})
            finally:
                _close_quietly(workbook)
    except ExcelRecalcError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ExcelRecalcError(f"Excel 批量重算失败：{type(exc).__name__}: {exc}") from exc
    finally:
        _quit_quietly(app)
    return {
        "recalculated": not failed,
        "count": done,
        "failed": failed,
        "elapsed_ms": int(round((time.perf_counter() - started) * 1000)),
    }


def recalculate_workbooks(paths: list[str | Path], *, timeout: float | None = 600) -> dict:
    """批量重算并保存；单个文件失败会记入 ``failed``，不伪造全部成功。"""
    targets = [Path(path) for path in paths]
    missing = [str(path) for path in targets if not path.is_file()]
    if missing:
        raise ExcelRecalcError(f"工作簿不存在：{missing[:3]}")
    if not targets:
        return {"recalculated": True, "count": 0, "failed": [], "elapsed_ms": 0}

    box: dict[str, Any] = {}

    def worker() -> None:
        try:
            import pythoncom  # noqa: PLC0415

            pythoncom.CoInitialize()
        except Exception:  # noqa: BLE001
            pythoncom = None  # type: ignore[assignment]
        try:
            box["report"] = _recalculate_many_once(targets)
        except BaseException as exc:  # noqa: BLE001
            box["error"] = exc
        finally:
            if pythoncom is not None:
                try:
                    pythoncom.CoUninitialize()
                except Exception:  # noqa: BLE001
                    pass

    thread = threading.Thread(target=worker, name="excel-recalc-batch", daemon=True)
    thread.start()
    thread.join(None if timeout is None else float(timeout))
    if thread.is_alive():
        raise ExcelRecalcError(f"Excel 批量重算超时（{timeout}s）")
    error = box.get("error")
    if error is not None:
        if isinstance(error, ExcelRecalcError):
            raise error
        raise ExcelRecalcError(f"Excel 批量重算失败：{type(error).__name__}: {error}") from error
    return dict(box["report"])
