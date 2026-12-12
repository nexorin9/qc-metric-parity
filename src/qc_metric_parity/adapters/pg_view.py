"""PostgreSQL 只读视图适配器（T5）。

职责只有一件：把院内 PostgreSQL 只读视图里的取数结果收敛成 ``MetricCellRow``。
所有失败路径都必须落到带错误码与建议动作的异常上，**绝不返回半截数据**：

============================ ============================
失败形态                     异常 / 错误码
============================ ============================
连不上（服务未起 / 网络不通） ``ConnectionError`` / E_CONN_FAILED
列名被改（字段缺失）         ``FieldMissingError`` / E_FIELD_MISSING
只读账号无权限               ``PermissionError`` / E_PERMISSION_DENIED
非 UTF-8 字段值              ``EncodingError`` / E_ENCODING
查询超时                     ``TimeoutError`` / E_TIMEOUT
============================ ============================

凭据只从 ``QC_METRIC_PG_DSN`` 读；日志里一律写 ``mask_dsn`` 的结果，
不把明文 DSN 或令牌放进异常文案 —— 异常文案会进日志与界面。

模块级 ``fetch_rows`` 是唯一的执行入口，``connection_factory`` / ``dsn`` /
``sql`` / ``config`` / ``timeout`` 都是可注入 keyword-only 参数，
测试用假连接覆盖失败路径，**不连生产库**。
"""

from __future__ import annotations

import difflib
import logging
import re
from decimal import Decimal
from typing import Any, Callable, Mapping, Sequence

from ..common.config import Config, load_config, mask_dsn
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

#: 只读视图必须提供的列（与 MetricCellRow 一一对应）。
EXPECTED_COLUMNS: tuple[str, ...] = (
    "metric_code",
    "caliber_version",
    "period",
    "dept",
    "dimension",
    "value",
    "source_side",
)

DEFAULT_VIEW = "qc_metric_cell_view"
DEFAULT_SQL = f"SELECT {', '.join(EXPECTED_COLUMNS)} FROM {DEFAULT_VIEW}"

_SQLSTATE_FIELD = frozenset({"42703", "42883", "42P01"})
_SQLSTATE_PERMISSION = frozenset({"42501", "42000"})
_SQLSTATE_TIMEOUT = frozenset({"57014", "57015"})
_SQLSTATE_CONNECT = frozenset({"08000", "08001", "08003", "08006", "08007", "28P01", "57P01"})

_FIELD_TEXT = re.compile(r"column .*?does not exist|undefined column|no such column", re.I)
_PERMISSION_TEXT = re.compile(
    r"permission denied|insufficient privilege|access denied|read.only|must be owner", re.I
)
_TIMEOUT_TEXT = re.compile(r"timeout|timed out|canceling statement|statement too long", re.I)
_CONNECT_TEXT = re.compile(
    r"could not connect|connection refused|authentication failed|password authentication|"
    r"could not translate host|network is unreachable|connection is closed|server closed|"
    r"interface error|operational error",
    re.I,
)


def _sqlstate(exc: BaseException) -> str:
    """从 psycopg 异常里取 SQLSTATE；假连接没带也能从 args 里兜住。"""
    for attr in ("sqlstate", "pgcode"):
        value = getattr(exc, attr, None)
        if value:
            return str(value)
    for arg in getattr(exc, "args", ()):
        if isinstance(arg, str) and re.fullmatch(r"\d{5}", arg):
            return arg
    return ""


def _classify_db_error(exc: Exception, dsn_masked: str) -> QcMetricParityError:
    """把驱动异常翻译成产品异常。

    只带异常类型名与 SQLSTATE，不把 ``str(exc)`` 拼进文案：
    驱动错误信息里偶尔会回显连接串，拼进去就等于把凭据写进日志。
    """
    if isinstance(exc, QcMetricParityError):
        return exc
    if isinstance(exc, UnicodeDecodeError):
        return EncodingError(
            "只读视图返回了非 UTF-8 字段值",
            code="E_ENCODING",
            hint="请确认视图列字符集为 UTF-8，或联系信息科统一客户端编码；不做猜测解码",
        )

    state = _sqlstate(exc)
    name = type(exc).__name__
    text = str(exc)

    if state in _SQLSTATE_FIELD or "UndefinedColumn" in name or _FIELD_TEXT.search(text):
        return FieldMissingError(
            f"只读视图字段不存在（{name}，SQLSTATE={state or '-'}）",
            hint="列名可能已变更，请信息科确认最新列名并更新取数映射",
        )
    if state in _SQLSTATE_PERMISSION or "InsufficientPrivilege" in name or _PERMISSION_TEXT.search(text):
        return PermissionError(
            f"只读账号无访问权限（{name}，SQLSTATE={state or '-'}）",
            hint="需要该视图的 SELECT 授权；请信息科为只读账号补充 GRANT SELECT",
        )
    if state in _SQLSTATE_TIMEOUT or "QueryCanceled" in name or "StatementTimeout" in name or _TIMEOUT_TEXT.search(text):
        return TimeoutError(
            f"查询超过超时上限（{name}，SQLSTATE={state or '-'}）",
            hint="可调大 QC_METRIC_QUERY_TIMEOUT，或请信息科为视图建立索引",
        )
    if state in _SQLSTATE_CONNECT or "OperationalError" in name or "InterfaceError" in name or _CONNECT_TEXT.search(text):
        return ConnectionError(
            f"无法连接 PostgreSQL 只读视图（{name}，DSN={dsn_masked}）",
            hint="请检查 QC_METRIC_PG_DSN 的主机名与端口、服务是否启动、内网是否可达",
        )
    return ConnectionError(
        f"读取 PostgreSQL 视图失败（{name}，SQLSTATE={state or '-'}）",
        hint="请查看结构化日志的事件码 pg.fetch.fail 定位驱动异常类型",
    )


def _default_connect(dsn: str) -> Any:
    """默认连接工厂；延迟 import 便于无驱动环境做纯逻辑测试。"""
    import psycopg

    return psycopg.connect(dsn)


def _close(resource: Any) -> None:
    """关闭游标/连接；假连接可能没有 close，忽略即可。"""
    close = getattr(resource, "close", None)
    if callable(close):
        try:
            close()
        except Exception:  # noqa: BLE001 - 清理失败不应覆盖原始取数失败
            pass


def _prepare_read_only(connection: Any, timeout: float) -> None:
    """前置只读事务与语句超时上限；timeout 由配置注入，不吃全局默认值。"""
    execute = getattr(connection, "execute", None)
    if not callable(execute):
        return
    milliseconds = max(1, int(timeout * 1000))
    execute(f"SET statement_timeout TO {milliseconds}")
    execute("SET TRANSACTION READ ONLY")


def _column_names(description: Any) -> list[str]:
    """DB-API description 是 (name, type_code, ...) 序列；假连接可直接给字符串。"""
    names: list[str] = []
    for item in description or ():
        if isinstance(item, str):
            names.append(item)
        elif isinstance(item, (tuple, list)) and item:
            names.append(str(item[0]))
    return names or list(EXPECTED_COLUMNS)


def _suggest_columns(missing: str, available: Sequence[str]) -> str:
    """给信息科一个最接近的列名，避免只报「字段不存在」让人猜。"""
    candidates = difflib.get_close_matches(missing, list(available), n=1, cutoff=0.4)
    return f"（最相近的可用列：{candidates[0]}）" if candidates else ""


def _coerce_value(value: Any, dsn_masked: str) -> float | None:
    """把驱动返回值转成统一结构的 float；bytes 必须按 UTF-8 严格解码。"""
    if value is None:
        return None
    if isinstance(value, bytes):
        try:
            value = value.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise EncodingError(
                "只读视图字段值不是 UTF-8 编码",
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
                "只读视图的值列不是合法数值",
                hint="请检查视图 value 列；空值请用 NULL 而不是非数字文本",
            ) from exc
    if isinstance(value, (int, float, Decimal)):
        return float(value)
    raise ExecutionError(
        f"只读视图的值列类型无法转换（{type(value).__name__}）",
        hint="请确认 value 列为数值类型；DSN=" + dsn_masked,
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
            f"只读视图缺少字段 {column}，当前列：{list(columns)}",
            hint=f"请信息科确认列名是否改名{_suggest_columns(column, columns)}；DSN={dsn_masked}",
        )

    rows: list[MetricCellRow] = []
    for raw in raw_rows:
        if isinstance(raw, Mapping):
            data: dict[str, Any] = {name: raw.get(name) for name in EXPECTED_COLUMNS}
        else:
            data = dict(zip(columns, raw))
        if any(name not in data for name in EXPECTED_COLUMNS):
            raise FieldMissingError(
                "只读视图返回的行字段数与列名行不一致",
                hint="请信息科确认视图列定义未被部分修改；DSN=" + dsn_masked,
            )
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
    source_side: str = "pg",
    metric_code: str | None = None,
    period: str | None = None,
) -> list[MetricCellRow]:
    """从 PostgreSQL 只读视图取数；成功返回完整行集，失败抛分类异常。

    ``connection_factory`` 接收 DSN 并返回 DB-API 风格连接对象；
    测试注入假连接即可覆盖全部失败路径，无需真实数据库。
    """
    cfg = config if config is not None else load_config()
    resolved_dsn = dsn if dsn is not None else cfg.require("pg_dsn")
    resolved_timeout = float(timeout) if timeout is not None else float(cfg.query_timeout)
    statement = sql or DEFAULT_SQL
    masked = mask_dsn(resolved_dsn)

    # 只读旁路：不允许任何写语句混进取数 SQL。
    if not re.match(r"^\s*(select|with)\b", statement, re.I):
        raise PermissionError(
            "PostgreSQL 取数只接受 SELECT / WITH 语句",
            hint="只读旁路不允许 DML；如确需写入请走院内任务系统出站接口",
        )

    log_event(
        "pg.fetch.start",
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
            "pg.fetch.fail",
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
            "pg.fetch.fail",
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
        "pg.fetch.ok",
        row_count=len(rows),
        dsn_masked=masked,
        metric_code=metric_code,
        period=period,
    )
    return rows


class PgViewAdapter:
    """PostgreSQL 只读视图适配器，实现 ``MetricAdapter`` 协议。"""

    name = "pg_view"

    def __init__(
        self,
        *,
        dsn: str | None = None,
        sql: str | None = None,
        config: Config | None = None,
        timeout: float | None = None,
        source_side: str = "pg",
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
