"""双侧编排：同一骨架按两套口径各跑一次，失败可观测。

一侧库超时或无权限不应该让整批白跑。本模块把两侧执行**完全隔离**：
一侧失败只把它自己的格子标「单侧不可用」并放入待判定集合，另一侧结果照常保留，
差异矩阵照常产出；只有两侧都失败才显式报错，**绝不产出空差异表**。

每次执行都产出摘要（两侧状态、各自耗时、失败原因码），写进审计回调，
便于事后回答「这一批哪侧没跑成、为什么」。
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from ..adapters.base import MetricCellRow
from ..caliber.definition import MetricDefinition, render_sql
from ..common.errors import ExecutionError, QcMetricParityError
from ..common.logging import log_event
from .runner import DEFAULT_TIMEOUT, run_single

HOSPITAL_SIDE = "院方口径"
PLATFORM_SIDE = "平台口径"
UNAVAILABLE = "单侧不可用"

AuditCallback = Callable[[dict[str, Any]], None]


@dataclass(frozen=True)
class SideExecution:
    """一侧的执行记录（成功/失败都留痕）。"""

    side: str
    status: str
    seconds: float
    reason_code: str | None = None
    reason: str | None = None
    row_count: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "side": self.side,
            "status": self.status,
            "seconds": round(self.seconds, 6),
            "reason_code": self.reason_code,
            "reason": self.reason,
            "row_count": self.row_count,
        }


@dataclass
class DualRunResult:
    """一次双跑的结果与待判定集合。"""

    hospital_rows: list[MetricCellRow] = field(default_factory=list)
    platform_rows: list[MetricCellRow] = field(default_factory=list)
    #: 待判定集合里的标记，形如「院方口径：单侧不可用」。
    pending: set[str] = field(default_factory=set)
    #: 原始失败侧名（便于调用方按侧索引）。
    failed_sides: set[str] = field(default_factory=set)
    #: 失败侧 → 标记文案，供逐格标注「单侧不可用」。
    unavailable: dict[str, str] = field(default_factory=dict)
    summary: dict[str, Any] = field(default_factory=dict)
    sides: dict[str, SideExecution] = field(default_factory=dict)

    @property
    def pending_cells(self) -> list[tuple[tuple[str, str, str, str], str, str, str]]:
        """待判定格子：借用成功侧的键，把失败侧对应格标为不可用（不补 0）。"""
        if not self.failed_sides:
            return []
        failed_side = next(iter(self.failed_sides))
        available = self.platform_rows if failed_side == HOSPITAL_SIDE else self.hospital_rows
        return [(row.key, row.dimension, failed_side, UNAVAILABLE) for row in available]

    @property
    def rows(self) -> list[MetricCellRow]:
        """可用侧合并后的矩阵行（失败侧不补 0、不造行）。"""
        return [*self.hospital_rows, *self.platform_rows]

    @property
    def matrix(self) -> list[MetricCellRow]:
        return self.rows

    @property
    def ok(self) -> bool:
        return not self.failed_sides


def _run_side(
    definition: MetricDefinition,
    vector: dict[str, str],
    side: str,
    arena: Any,
    *,
    timeout: float,
) -> tuple[list[MetricCellRow], SideExecution]:
    """执行一侧；失败不抛出，转为带原因码的执行记录。"""
    started = time.perf_counter()

    def failed(error: QcMetricParityError) -> tuple[list[MetricCellRow], SideExecution]:
        record = SideExecution(
            side=side,
            status=UNAVAILABLE,
            seconds=time.perf_counter() - started,
            reason_code=error.code,
            reason=error.message,
        )
        log_event(
            "dual.side.unavailable",
            level=logging.ERROR,
            metric_code=definition.metric_code,
            period=definition.period,
            side=side,
            error_code=error.code,
        )
        return [], record

    try:
        caliber_version = (
            definition.caliber_version if side == HOSPITAL_SIDE else definition.platform_caliber_version
        )
        sql = render_sql(
            definition.sql_text,
            vector,
            definition.metric_fields,
            context=f"口径「{side}」",
        )
        rows = run_single(
            sql,
            arena,
            timeout=timeout,
            metric_code=definition.metric_code,
            caliber_version=caliber_version,
            period=definition.period,
            source_side=side,
            dimensions=list(definition.dimensions),
        )
    except QcMetricParityError as exc:
        return failed(exc)
    except Exception as exc:  # noqa: BLE001 - 未分类异常也按该侧失败处理，不污染另一侧
        return failed(
            ExecutionError(
                f"{side}执行失败：{type(exc).__name__}: {exc}",
                hint="请查看结构化日志定位该侧异常；另一侧结果不受影响",
            )
        )

    record = SideExecution(
        side=side,
        status="ok",
        seconds=time.perf_counter() - started,
        row_count=len(rows),
    )
    return rows, record


def run_dual(
    definition: MetricDefinition,
    hospital_vector: dict[str, str],
    platform_vector: dict[str, str],
    arena: Any,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    audit: AuditCallback | None = None,
    audit_callback: AuditCallback | None = None,
) -> DualRunResult:
    """两套口径各跑一次；单侧失败保留另一侧，双侧失败显式报错。

    ``audit`` / ``audit_callback`` 是同一个审计回调的两个别名，收到一份含
    两侧状态、耗时与失败原因码的执行摘要。
    """
    callback = audit if audit is not None else audit_callback
    hospital_rows, hospital_exec = _run_side(
        definition, hospital_vector, HOSPITAL_SIDE, arena, timeout=timeout
    )
    platform_rows, platform_exec = _run_side(
        definition, platform_vector, PLATFORM_SIDE, arena, timeout=timeout
    )

    result = DualRunResult(
        hospital_rows=hospital_rows,
        platform_rows=platform_rows,
        sides={HOSPITAL_SIDE: hospital_exec, platform_exec.side: platform_exec},
    )
    for execution in (hospital_exec, platform_exec):
        if execution.status == UNAVAILABLE:
            result.failed_sides.add(execution.side)
            result.pending.add(f"{execution.side}：{UNAVAILABLE}")
            result.unavailable[execution.side] = f"{execution.side}：{UNAVAILABLE}"
    result.summary = {
        "event": "dual.exec.summary",
        "metric_code": definition.metric_code,
        "period": definition.period,
        "hospital": hospital_exec.as_dict(),
        "platform": platform_exec.as_dict(),
        "failed_sides": sorted(result.failed_sides),
        "total_rows": len(result.rows),
        "status": "partial" if result.failed_sides else "ok",
    }
    if callback is not None:
        callback(dict(result.summary))
    log_event(
        "dual.exec.summary",
        metric_code=definition.metric_code,
        period=definition.period,
        status=result.summary["status"],
        failed_sides=sorted(result.failed_sides),
        total_rows=len(result.rows),
    )

    if len(result.failed_sides) == 2:
        reasons = "; ".join(
            f"{side}: {result.sides[side].reason_code} {result.sides[side].reason}"
            for side in (HOSPITAL_SIDE, PLATFORM_SIDE)
        )
        raise ExecutionError(
            f"双侧执行均失败，不产出空差异表：{reasons}",
            code="E_EXEC_FAILED",
            hint="请分别修复两侧取数失败（超时/权限/口径向量缺项）后重跑；本次未生成差异矩阵",
        )
    return result
