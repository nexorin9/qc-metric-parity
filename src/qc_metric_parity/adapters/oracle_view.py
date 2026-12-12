"""Oracle 只读视图适配器（T14）。

本院 HIS 侧多为 Oracle，平台侧公布值走文件投递 —— 两侧引擎不同正是
「同一份定义在两个引擎上各跑一次」的现场依据。本适配器把 Oracle 视图
收敛成与 PG / 文件投递完全相同的 ``MetricCellRow``。

失败路径（全部带错误码与建议动作，绝不返回半截数据）：

============================ ============================
失败形态                     异常 / 错误码
============================ ============================
连不上（服务未起 / 网络不通） ``ConnectionError`` / E_CONN_FAILED
字段改名（列不存在）         ``FieldMissingError`` / E_FIELD_MISSING
只读账号无权限               ``PermissionError`` / E_PERMISSION_DENIED
非 UTF-8 字段值              ``EncodingError`` / E_ENCODING
查询超时                     ``TimeoutError`` / E_TIMEOUT
============================ ============================

执行前显式 ``SET TRANSACTION READ ONLY`` 并设置 ``call_timeout``，
不允许 DML；列名大小写不敏感（Oracle 未加引号的标识符返回大写）。

模块级 ``fetch_rows`` 提供可注入的 ``connection_factory``，测试用本地协议
替身覆盖失败路径，不连生产库。
"""

from __future__ import annotations

import difflib
import logging
import re
from decimal import Decimal
from typing import Any, Callable, Mapping, Sequence

from ..common.config import Config, load_config, mask_secret
from ..common.errors import (
    ConnectionError,
    EncodingError,
    ExecutionError,
    FieldMissingError,
    PermissionError,
    QcMetricParityError,
    TimeoutError,
)
from ..common.logging import log_event
from .base import MetricCellRow

EXPECTED_COLUMNS: tuple[str, ...] = (
    "metric_code",
    "caliber_version",
    "period",
    "dept",
    "dimension",
    "value",
    "source_side",
)

DEFAULT_VIEW = "QC_METRIC_CELL_VIEW"
DEFAULT_SQL = f"SELECT {', '.join(EXPECTED_COLUMNS)} FROM {DEFAULT_VIEW}"

_ORA_FIELD = re.compile(r"ORA-00904|invalid identifier|column .*?does not exist", re.I)
_ORA_PERMISSION = re.compile(r"ORA-01031|insufficient privileges|access denied|not authorized", re.I)
_ORA_TIMEOUT = re.compile(r"DPI-1067|ORA-01013|timeout|timed out|call timeout", re.I)
_ORA_CONNECT = re.compile(
    r"ORA-01017|ORA-12154|ORA-12514|ORA-12541|ORA-12545|DPI-1050|"
    r"could not connect|connection refused|network is unreachable|invalid username|"
    r"tns:could not resolve|listener",
    re.I,
)


def mask_oracle_dsn(dsn: str | None) -> str:
    """Oracle DSN 脱敏：抹掉 user/password，保留主机名供排障。"""
    if not dsn:
        return ""
    if "@" in dsn:
        _, host = dsn.rsplit("@", 1)
        return f"***@{host}"
    return mask_secret(dsn)


def _classify_db_error(exc: Exception, dsn_masked: str) -> QcMetricParityError:
    """把 oracledb 异常翻译成产品异常；不回显原始异常文案，避免凭据回显。"""
    if isinstance(exc, QcMetricParityError):
        return exc
    if isinstance(exc, UnicodeDecodeError):
        return EncodingError(
            "Oracle 只读视图返回了非 UTF-8 字段值",
            hint="已归入编码错误，不做猜测解码；请信息科将视图列字符集统一为 UTF-8",
        )

    name = type(exc).__name__
    text = str(exc)
    if _ORA_FIELD.search(text):
        return FieldMissingError(
            f"Oracle 只读视图字段不存在（{name}）",
            hint="列名可能已改名，请信息科对照视图列名确认",
        )
    if _ORA_PERMISSION.search(text):
        return PermissionError(
            f"Oracle 只读账号无访问权限（{name}）",
            hint="需要该视图的 SELECT 授权（必要时含同义词与目录视图的 SELECT）",
        )
    if _ORA_TIMEOUT.search(text):
        return TimeoutError(
            f"Oracle 查询超过超时上限（{name}）",
            hint="可调大 QC_METRIC_QUERY_TIMEOUT，或请信息科为视图建立索引",
        )
    if _ORA_CONNECT.search(text) or "OperationalError" in name or "InterfaceError" in name:
        return ConnectionError(
            f"无法连接 Oracle 只读视图（{name}，DSN={dsn_masked}）",
            hint="请检查 QC_METRIC_ORACLE_DSN 的主机名/端口/服务名、监听是否启动、内网是否可达",
        )
    if "ProgrammingError" in name or "DatabaseError" in name:
        return FieldMissingError(
            f"Oracle 视图查询被拒绝（{name}）",
            hint="请确认视图存在、列名未变且账号有 SELECT 授权",
        )
    return ConnectionError(
        f"读取 Oracle 视图失败（{name}，DSN={dsn_masked}）",
        hint="请查看结构化日志的事件码 oracle.fetch.fail 定位驱动异常类型",
    )


def _default_connect(dsn: str) -> Any:
    """默认连接工厂；延迟 import 便于无驱动环境做纯逻辑测试。"""
    import oracledb

    return oracledb.connect(dsn=dsn)


def _close(resource: Any) -> None:
    close = getattr(resource, "close", None)
    if callable(close):
        try:
            close()
        except Exception:  # noqa: BLE001 - 清理失败不应覆盖原始取数失败
            pass


def _prepare_read_only(connection: Any, timeout: float) -> None:
    """前置只读事务与调用超时上限；不允许 DML。"""
    execute = getattr(connection, "execute", None)
    if callable(execute):
        execute("SET TRANSACTION READ ONLY")
    # oracledb 的 call_timeout 单位是毫秒；假连接可能没有该属性。
    try:
        connection.call_timeout = max(1, int(timeout * 1000))
    except (AttributeError, TypeError):
        pass


def _column_names(description: Any) -> list[str]:
    """DB-API description → 列名；Oracle 未加引号的标识符是大写，统一转小写。"""
    names: list[str] = []
    for item in description or ():
        if isinstance(item, str):
            names.append(item.lower())
        elif isinstance(item, (tuple, list)) and item:
            names.append(str(item[0]).lower())
    return names or list(EXPECTED_COLUMNS)


def _suggest_columns(missing: str, available: Sequence[str]) -> str:
    """给信息科一个最接近的可用列名，避免只报「字段不存在」让人猜。"""
    candidates = difflib.get_close_matches(missing, list(available), n=1, cutoff=0.4)
    return f"（最相近的可用列：{candidates[0]}）" if candidates else ""


def _coerce_value(value: Any, dsn_masked: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bytes):
        try:
            value = value.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise EncodingError(
                "Oracle 只读视图字段值不是 UTF-8 编码",
                hint="已归入编码错误，不做猜测解码；请信息科将视图列字符集统一为 UTF-8",
            ) from exc
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return float(text)
        except ValueError as exc:
            raise ExecutionError(
                "Oracle 只读视图的值列不是合法数值",
                hint="请检查视图 VALUE 列；空值请用 NULL 而不是非数字文本",
            ) from exc
    if isinstance(value, (int, float, Decimal)):
        return float(value)
    raise ExecutionError(
        f"Oracle 只读视图的值列类型无法转换（{type(value).__name__}）",
        hint="请确认 VALUE 列为数值类型；DSN=" + dsn_masked,
    )


def _build_rows(
    raw_rows: Sequence[Any],
    columns: Sequence[str],
    *,
    source_side: str,
    dsn_masked: str,
) -> list[MetricCellRow]:
    missing = [name for name in EXPECTED_COLUMNS if name not in columns]
    if missing:
        column = missing[0]
        raise FieldMissingError(
            f"Oracle 只读视图缺少字段 {column}，当前列：{list(columns)}",
            hint=f"请信息科确认列名是否改名{_suggest_columns(column, columns)}；DSN={dsn_masked}",
        )

    rows: list[MetricCellRow] = []
    for raw in raw_rows:
        if isinstance(raw, Mapping):
            data = {str(key).lower(): value for key, value in raw.items()}
            data = {name: data.get(name) for name in EXPECTED_COLUMNS}
        else:
            data = dict(zip(columns, raw))
        rows.append(
            MetricCellRow(
                metric_code=str(data["metric_code"]),
                caliber_version=str(data["caliber_version"]),
                period=str(data["period"]),
                dept=str(data["dept"]),
                dimension=str(data["dimension"]),
                value=_coerce_value(data["value"], dsn_masked),
                source_side=str(data["source_side"]) if data["source_side"] is not None else source_side,
            )
        )
    return rows


def fetch_rows(
    *,
    connection_factory: Callable[[str], Any] | None = None,
    dsn: str | None = None,
    sql: str | None = None,
    config: Config | None = None,
    timeout: float | None = None,
    source_side: str = "oracle",
    metric_code: str | None = None,
    period: str | None = None,
) -> list[MetricCellRow]:
    """从 Oracle 只读视图取数；成功返回完整行集，失败抛分类异常。"""
    cfg = config if config is not None else load_config()
    resolved_dsn = dsn if dsn is not None else cfg.require("oracle_dsn")
    resolved_timeout = float(timeout) if timeout is not None else float(cfg.query_timeout)
    statement = sql or DEFAULT_SQL
    masked = mask_oracle_dsn(resolved_dsn)

    if not re.match(r"^\s*(select|with)\b", statement, re.I):
        raise PermissionError(
            "Oracle 取数只接受 SELECT / WITH 语句",
            hint="只读事务不允许 DML；如确需写入请走院内任务系统出站接口",
        )

    log_event(
        "oracle.fetch.start",
        dsn_masked=masked,
        metric_code=metric_code,
        period=period,
        timeout=resolved_timeout,
    )

    factory = connection_factory or _default_connect
    try:
        connection = factory(resolved_dsn)
    except Exception as exc:
        error = _classify_db_error(exc, masked)
        log_event(
            "oracle.fetch.fail",
            level=logging.ERROR,
            error_code=error.code,
            dsn_masked=masked,
            metric_code=metric_code,
            period=period,
        )
        raise error from exc

    cursor: Any = None
    try:
        _prepare_read_only(connection, resolved_timeout)
        cursor = connection.cursor()
        cursor.execute(statement)
        columns = _column_names(getattr(cursor, "description", None))
        raw_rows = cursor.fetchall() or []
        rows = _build_rows(raw_rows, columns, source_side=source_side, dsn_masked=masked)
    except Exception as exc:
        error = _classify_db_error(exc, masked)
        log_event(
            "oracle.fetch.fail",
            level=logging.ERROR,
            error_code=error.code,
            dsn_masked=masked,
            metric_code=metric_code,
            period=period,
        )
        raise error from exc
    finally:
        _close(cursor)
        _close(connection)

    log_event(
        "oracle.fetch.ok",
        row_count=len(rows),
        dsn_masked=masked,
        metric_code=metric_code,
        period=period,
    )
    return rows


class OracleViewAdapter:
    """Oracle 只读视图适配器，实现 ``MetricAdapter`` 协议。"""

    name = "oracle_view"

    def __init__(
        self,
        *,
        dsn: str | None = None,
        sql: str | None = None,
        config: Config | None = None,
        timeout: float | None = None,
        source_side: str = "oracle",
        connection_factory: Callable[[str], Any] | None = None,
    ) -> None:
        self.dsn = dsn
        self.sql = sql
        self.config = config
        self.timeout = timeout
        self.source_side = source_side
        self.connection_factory = connection_factory

    def fetch(self) -> list[MetricCellRow]:
        """取数；失败抛分类异常，绝不返回半截数据。"""
        return fetch_rows(
            connection_factory=self.connection_factory,
            dsn=self.dsn,
            sql=self.sql,
            config=self.config,
            timeout=self.timeout,
            source_side=self.source_side,
        )
