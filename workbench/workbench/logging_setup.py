# -*- coding: utf-8 -*-
"""日志规范与统一配置。

约定
----
* 库代码（``workbench.*``）**只取 logger、不自行配置 handler**（避免 import 副作用）；
* 入口（CLI / 验收脚本 / 用户脚本）调用 :func:`configure_logging` 一次性初始化；
* 级别由 ``LOG_LEVEL`` 配置项（环境变量 / ``.env``）控制，默认 ``WARNING``；
* 大批量重复告警用 :func:`warn_once` 去重：同一"告警键"在一次进程内只输出一次。

为何要去重
----------
账套加载会按实体补齐缺失列，同一实体在多年度/多入口加载时会产生**完全相同**的告警，
逐次重放会让控制台被同一行刷屏（交付前实测：一次验收输出数百行重复告警），掩盖真正的
新问题。去重只抑制"内容完全相同的重复项"，不改变任何数据行为。
"""

from __future__ import annotations

import logging
import sys
from typing import Any, Optional

from workbench.config import get_settings

#: 统一的日志行格式（时间 / 级别 / logger 名 / 正文）
LOG_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"

#: 已告警过的键（进程级）；键为 ``(logger 名, 告警键)``
_warned_keys: set[tuple[str, Any]] = set()


def configure_logging(level: Optional[str] = None, *, stream: Any = None) -> int:
    """初始化 ``workbench`` 命名空间日志（幂等），返回生效的级别数值。

    ``level`` 缺省时取配置项 ``LOG_LEVEL``（默认 ``WARNING``）；非法级别回退 ``WARNING``。
    仅影响 ``workbench`` logger，不触碰根 logger，避免影响宿主应用的日志配置。
    """
    name = str(level or get_settings().LOG_LEVEL or "WARNING").upper()
    numeric = logging.getLevelName(name)
    if not isinstance(numeric, int):  # 非法级别名 -> 回退 WARNING
        numeric = logging.WARNING
    logger = logging.getLogger("workbench")
    handler = logging.StreamHandler(stream if stream is not None else sys.stderr)
    handler.setFormatter(logging.Formatter(LOG_FORMAT))
    logger.handlers[:] = [handler]
    logger.setLevel(numeric)
    logger.propagate = False  # 不向根 logger 冒泡，避免重复输出
    return numeric


def log_once(logger: logging.Logger, level: int, key: Any,
             message: str, *args: Any) -> bool:
    """同一 ``key`` 在本次进程内只按指定级别输出一次；返回是否真正输出。

    用于"同一条内容会被反复重放"的日志（如账套缺列补齐）。**只抑制重复**，
    首次仍如实输出，不会隐藏任何新问题。缺列属账套形态常态，调用方用 ``INFO``；
    真正的新问题仍应使用 ``WARNING``。
    """
    token = (logger.name, key)
    if token in _warned_keys:
        return False
    _warned_keys.add(token)
    logger.log(level, message, *args)
    return True


def warn_once(logger: logging.Logger, key: Any, message: str, *args: Any) -> bool:
    """同一 ``key`` 在本次进程内只告警一次；返回本次是否真正输出。"""
    return log_once(logger, logging.WARNING, key, message, *args)


def reset_warn_once() -> None:
    """清空去重记录（供测试在同一进程内验证"首次仍会告警"）。"""
    _warned_keys.clear()
