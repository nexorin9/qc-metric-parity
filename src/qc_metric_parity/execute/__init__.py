"""双侧执行层：转译 → 单侧取数 → 双侧编排 → 并发锁。

对外只暴露稳定的入口与数据结构；内部模块（精度补丁、超时线程）不进公开 API。
"""

from __future__ import annotations

from .dual_runner import DualRunResult, run_dual
from .lock import MetricLock
from .runner import MetricCellRow, rows_from_frame, run_single
from .transpiler import TranspileError, transpile

__all__ = [
    "DualRunResult",
    "MetricCellRow",
    "MetricLock",
    "TranspileError",
    "rows_from_frame",
    "run_dual",
    "run_single",
    "transpile",
]
