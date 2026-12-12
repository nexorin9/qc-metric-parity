"""单侧只读执行：adapter 协议 + 查询超时 + 统一内部结构。

两侧执行必须走同一条路径，否则「差在哪一格」会混进「哪边取数实现不同」的噪声。
本模块只做三件事：

1. 用 adapter 协议执行一条 SQL（``fetch()`` 或靶场的 ``run(sql)``）；
2. 用看门狗线程施加**查询超时上限**——超时即抛 ``E_TIMEOUT``，
   **绝不把半截数据交出去**；
3. 把任意结果收敛成 ``MetricCellRow`` 列表。

看门狗用 daemon 线程 + 队列实现：超时后调用方立即拿到异常，后台线程即使还没结束
也不会阻塞进程退出，更不会被误当作成功结果。
"""

from __future__ import annotations

import logging
import math
import queue
import threading
from typing import Any, Iterable, Sequence

import pandas as pd

from ..adapters.base import MetricCellRow
from ..common.errors import (
    ExecutionError,
    QcMetricParityError,
    TimeoutError as QueryTimeoutError,
)
from ..common.logging import log_event

DEFAULT_TIMEOUT = 15.0


def _invoke(adapter: Any, sql: str) -> Any:
    """调用适配器：优先走协议的 ``fetch()``，靶场类走 ``run(sql)``。"""
    fetch = getattr(adapter, "fetch", None)
    if callable(fetch):
        return fetch()
    run = getattr(adapter, "run", None)
    if callable(run):
        return run(sql)
    raise ExecutionError(
        f"适配器 {type(adapter).__name__} 未实现 fetch() 或 run(sql)",
        code="E_EXEC_FAILED",
        hint="取数必须实现 MetricAdapter 协议；不允许直接拼 SQL 绕过 adapter",
    )


def rows_from_frame(
    frame: pd.DataFrame,
    *,
    metric_code: str = "",
    caliber_version: str = "",
    period: str = "",
    source_side: str = "",
    dimensions: Iterable[str] = (),
) -> list[MetricCellRow]:
    """把结果表收敛成统一结构（缺列 → value=None，不猜最近邻、不填 0）。"""
    rows: list[MetricCellRow] = []
    if frame is None or frame.empty:
        return rows
    dept_column = "dept_name" if "dept_name" in frame.columns else frame.columns[0]
    wanted = [name for name in dimensions if name in frame.columns]
    for _, frame_row in frame.iterrows():
        dept = str(frame_row[dept_column])
        for dimension in wanted:
            value = frame_row[dimension]
            if value is None or (isinstance(value, float) and math.isnan(value)):
                normalized = None
            elif isinstance(value, str) and value.strip() == "":
                normalized = None  # 空串与 NULL 统一，避免假差异
            else:
                try:
                    normalized = float(value)
                except (TypeError, ValueError):
                    normalized = None
            rows.append(
                MetricCellRow(
                    metric_code=metric_code,
                    caliber_version=caliber_version,
                    period=period,
                    dept=dept,
                    dimension=dimension,
                    value=normalized,
                    source_side=source_side,
                )
            )
    return rows


def _coerce_rows(
    raw: Any,
    *,
    metric_code: str,
    caliber_version: str,
    period: str,
    source_side: str,
    dimensions: Iterable[str],
) -> list[MetricCellRow]:
    """把适配器返回值收敛成 MetricCellRow；类型不符即失败，不返回半截数据。"""
    if isinstance(raw, pd.DataFrame):
        return rows_from_frame(
            raw,
            metric_code=metric_code,
            caliber_version=caliber_version,
            period=period,
            source_side=source_side,
            dimensions=dimensions,
        )
    if isinstance(raw, MetricCellRow):
        return [raw]
    if isinstance(raw, Sequence) and not isinstance(raw, (str, bytes)):
        rows = list(raw)
        if all(isinstance(row, MetricCellRow) for row in rows):
            return rows
    raise ExecutionError(
        f"适配器返回了无法收敛的结果类型：{type(raw).__name__}",
        code="E_EXEC_FAILED",
        hint="适配器必须返回 MetricCellRow 序列或 DataFrame；不返回半截数据",
    )


def _normalize_error(exc: BaseException) -> QcMetricParityError:
    """把工作线程里的异常翻译成带错误码的产品异常。"""
    if isinstance(exc, QcMetricParityError):
        return exc
    if isinstance(exc, (TimeoutError,)):  # builtins.TimeoutError
        return QueryTimeoutError(
            f"查询超时（{type(exc).__name__}）：未返回半截数据",
            hint="可调大 timeout 或请信息科为只读视图建立索引",
        )
    return ExecutionError(
        f"指标骨架执行失败：{type(exc).__name__}: {exc}",
        code="E_EXEC_FAILED",
        hint="请检查骨架 SQL 与口径向量渲染结果；失败不返回半截数据",
    )


def run_single(
    sql: str,
    adapter: Any,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    metric_code: str = "",
    caliber_version: str = "",
    period: str = "",
    source_side: str = "",
    dimensions: Iterable[str] = (),
) -> list[MetricCellRow]:
    """执行一条只读指标骨架；超时或失败均抛异常，绝不返回半截数据。"""
    limit = float(timeout)
    if limit <= 0:
        raise QueryTimeoutError(
            f"查询超时上限必须为正数（当前 {limit}）",
            hint="请传入正数 timeout（秒）；不执行无上限的查询",
        )

    result: queue.Queue[tuple[bool, Any]] = queue.Queue(maxsize=1)

    def worker() -> None:
        try:
            raw = _invoke(adapter, sql)
            rows = _coerce_rows(
                raw,
                metric_code=metric_code,
                caliber_version=caliber_version,
                period=period,
                source_side=source_side,
                dimensions=dimensions,
            )
            result.put((True, rows))
        except BaseException as exc:  # noqa: BLE001 - 全部转成带码异常交给调用方
            result.put((False, exc))

    threading.Thread(target=worker, daemon=True, name="qc-metric-run-single").start()
    try:
        ok, payload = result.get(timeout=limit)
    except queue.Empty as exc:
        log_event(
            "exec.single.timeout",
            level=logging.ERROR,
            metric_code=metric_code,
            period=period,
            timeout=limit,
        )
        raise QueryTimeoutError(
            f"查询超过超时上限 {limit:g}s，未返回半截数据",
            hint="可调大 timeout，或请信息科为只读视图建立索引；失败侧不产生任何行",
        ) from exc

    if not ok:
        error = _normalize_error(payload)
        log_event(
            "exec.single.fail",
            level=logging.ERROR,
            error_code=error.code,
            metric_code=metric_code,
            period=period,
        )
        raise error
    return payload
