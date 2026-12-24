# -*- coding: utf-8 -*-
"""Excel COM 结构操作：插行 / 删列 / 向下填充公式。

为什么用 Excel COM
------------------
openpyxl 的 ``insert_rows/delete_rows`` 不会同步调整公式、合并单元格、条件格式、
数据验证、打印区域和图表；审计底稿一旦删列，公式很容易变成 ``#REF!``。
本模块让 Excel 自己执行结构操作，再用 ``CalculateFullRebuild`` 重算并保存。

约束
----
- ``DispatchEx`` 独立实例，``Visible=False``、``DisplayAlerts=False``，不抢占用户 Excel；
- 所有操作失败都抛 :class:`ExcelStructureError`，不返回假的成功；
- ``dry_run=True`` 时在临时副本上执行，原文件不动；调用方负责删除临时文件；
- 结构操作后是否允许 ``#REF!`` 等公式错误，由调用方决定（本模块只执行和重算）。
"""

from __future__ import annotations

import shutil
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from openpyxl.utils import column_index_from_string, get_column_letter

__all__ = ["ExcelStructureError", "apply_structure", "excel_structure_available"]


class ExcelStructureError(RuntimeError):
    """Excel 不可用 / 结构操作非法 / COM 调用失败。"""


def excel_structure_available() -> bool:
    """复用重算模块的可用性探测（结果缓存，不重复启动 Excel）。"""
    from workbench.engine.excel_recalc import excel_available

    return excel_available()


def _load_client() -> Any:
    try:
        import win32com.client  # noqa: PLC0415 - 可选依赖，按需导入
    except Exception:  # noqa: BLE001 - 缺依赖按不可用处理
        return None
    return win32com.client


def _col_letter(value: Any) -> str:
    """列号归一：``8`` / ``"8"`` / ``"H"`` → ``"H"``。"""
    if isinstance(value, int):
        return get_column_letter(value)
    text = str(value or "").strip().upper()
    if not text:
        raise ExcelStructureError("列号不能为空")
    if text.isdigit():
        return get_column_letter(int(text))
    column_index_from_string(text)  # 非法列号在这里抛错
    return text


def _positive_int(value: Any, name: str, default: int | None = None) -> int:
    if value is None or str(value).strip() == "":
        if default is None:
            raise ExcelStructureError(f"缺少 {name}")
        return default
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        raise ExcelStructureError(f"{name} 必须是整数：{value!r}") from None
    if number <= 0:
        raise ExcelStructureError(f"{name} 必须大于 0：{number}")
    return number


def _worksheet(workbook: Any, op: dict[str, Any]) -> Any:
    name = str(op.get("sheet") or "").strip()
    try:
        return workbook.Worksheets(name) if name else workbook.ActiveSheet
    except Exception as exc:  # noqa: BLE001 - 工作表不存在
        raise ExcelStructureError(f"工作表不存在：{name or '(活动表)'}") from exc


def _apply_ops(workbook: Any, ops: list[dict[str, Any]]) -> None:
    for op in ops:
        kind = str(op.get("op") or "").strip()
        sheet = _worksheet(workbook, op)
        if kind == "insert_rows":
            before = _positive_int(op.get("before"), "before")
            count = _positive_int(op.get("count"), "count", 1)
            sheet.Rows(f"{before}:{before + count - 1}").Insert()
        elif kind == "delete_rows":
            start = _positive_int(op.get("start"), "start")
            count = _positive_int(op.get("count"), "count", 1)
            sheet.Rows(f"{start}:{start + count - 1}").Delete()
        elif kind == "insert_cols":
            start = _col_letter(op.get("start"))
            count = _positive_int(op.get("count"), "count", 1)
            start_index = column_index_from_string(start)
            end = get_column_letter(start_index + count - 1)
            sheet.Columns(f"{start}:{end}").Insert()
        elif kind == "delete_cols":
            start = _col_letter(op.get("start"))
            count = _positive_int(op.get("count"), "count", 1)
            start_index = column_index_from_string(start)
            end = get_column_letter(start_index + count - 1)
            sheet.Columns(f"{start}:{end}").Delete()
        elif kind == "fill_formula_down":
            cell_range = str(op.get("range") or "").strip().upper()
            formula = str(op.get("formula") or "").strip()
            if not cell_range:
                raise ExcelStructureError("fill_formula_down 缺少 range")
            if not formula.startswith("="):
                raise ExcelStructureError("fill_formula_down 的 formula 必须以 = 开头")
            first = cell_range.split(":", 1)[0]
            sheet.Range(first).Formula = formula
            if ":" in cell_range:
                sheet.Range(cell_range).FillDown()
        elif kind == "set_active_sheet":
            sheet.Activate()
        else:
            raise ExcelStructureError(f"不支持的结构操作：{kind!r}")
        time.sleep(0.05)  # 给 Excel 一点时间完成 UI 队列


def _apply_once(path: Path, ops: list[dict[str, Any]], *, save: bool) -> dict[str, Any]:
    client = _load_client()
    if client is None:
        raise ExcelStructureError("Excel COM 不可用")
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
            app.Calculation = -4105  # xlCalculationAutomatic
        except Exception:  # noqa: BLE001 - 部分版本只读
            pass
        workbook = app.Workbooks.Open(str(path), UpdateLinks=0, ReadOnly=False)
        _apply_ops(workbook, ops)
        app.CalculateFullRebuild()
        if save:
            workbook.Save()
        sheet_names = [workbook.Worksheets(i).Name for i in range(1, workbook.Sheets.Count + 1)]
    except ExcelStructureError:
        raise
    except Exception as exc:  # noqa: BLE001 - 统一转换为领域异常
        raise ExcelStructureError(
            f"Excel 结构操作失败：{type(exc).__name__}: {exc}") from exc
    finally:
        if workbook is not None:
            try:
                workbook.Close(SaveChanges=False)
            except Exception:  # noqa: BLE001
                pass
        if app is not None:
            try:
                app.Quit()
            except Exception:  # noqa: BLE001
                pass
    return {
        "applied": True,
        "ops": len(ops),
        "sheets": sheet_names,
        "elapsed_ms": int(round((time.perf_counter() - started) * 1000)),
    }


def _run_with_timeout(path: Path, ops: list[dict[str, Any]], *,
                      save: bool, timeout: float | None) -> dict[str, Any]:
    box: dict[str, Any] = {}

    def worker() -> None:
        try:
            import pythoncom  # noqa: PLC0415 - 仅 COM 时需要

            pythoncom.CoInitialize()
        except Exception:  # noqa: BLE001
            pythoncom = None  # type: ignore[assignment]
        try:
            box["report"] = _apply_once(path, ops, save=save)
        except BaseException as exc:  # noqa: BLE001 - 交回主线程统一抛出
            box["error"] = exc
        finally:
            if pythoncom is not None:
                try:
                    pythoncom.CoUninitialize()
                except Exception:  # noqa: BLE001
                    pass

    thread = threading.Thread(target=worker, name="excel-structure", daemon=True)
    thread.start()
    thread.join(None if timeout is None else float(timeout))
    if thread.is_alive():
        raise ExcelStructureError(f"Excel 结构操作超时（{timeout}s）：{path}")
    error = box.get("error")
    if error is not None:
        if isinstance(error, ExcelStructureError):
            raise error
        raise ExcelStructureError(
            f"Excel 结构操作失败：{type(error).__name__}: {error}") from error
    return dict(box["report"])


def apply_structure(path: str | Path, ops: list[dict[str, Any]], *,
                    dry_run: bool = False, timeout: float | None = 180) -> dict[str, Any]:
    """执行结构操作。

    ``dry_run=True``：复制到临时文件上执行并保存，返回 ``path`` 指向临时副本；
    调用方读完结构摘要后应删除该文件。原文件始终保持不变。
    """
    target = Path(path)
    if not target.is_file():
        raise ExcelStructureError(f"工作簿不存在：{target}")
    if not isinstance(ops, list) or not ops:
        raise ExcelStructureError("ops 必须是非空数组")

    if dry_run:
        handle, temp_name = tempfile.mkstemp(suffix=".xlsx", prefix="structure-dry-")
        temp_path = Path(temp_name)
        try:
            import os
            os.close(handle)
            shutil.copy2(target, temp_path)
            report = _run_with_timeout(temp_path, ops, save=True, timeout=timeout)
            report["dry_run"] = True
            report["temp_path"] = str(temp_path)
            report["path"] = str(temp_path)
            return report
        except Exception:
            temp_path.unlink(missing_ok=True)
            raise

    report = _run_with_timeout(target, ops, save=True, timeout=timeout)
    report["dry_run"] = False
    report["path"] = str(target)
    return report
