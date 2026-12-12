"""Oracle 只读视图适配器的失败路径自检（T14）。

用本地协议替身覆盖连不上 / 字段改名 / 无权限 / 编码 / 超时，
断言错误码、列名建议、只读事务与「失败不返回半截数据」。
"""

from __future__ import annotations

import pytest

from qc_metric_parity.adapters.base import MetricAdapter, MetricCellRow
from qc_metric_parity.adapters.oracle_view import (
    EXPECTED_COLUMNS,
    OracleViewAdapter,
    fetch_rows,
    mask_oracle_dsn,
)
from qc_metric_parity.common.config import Config
from qc_metric_parity.common.errors import (
    ConnectionError,
    EncodingError,
    FieldMissingError,
    PermissionError,
    QcMetricParityError,
    TimeoutError,
)
from qc_metric_parity.common.logging import configure

DSN = "qc_ro:ora_secret@his.internal:1521/his"
TOKEN = "itsm-token-9f8e7d6c"
CONFIG = Config(oracle_dsn=DSN, itsm_token=TOKEN, query_timeout=1.5)
ORACLE_COLUMNS = tuple(name.upper() for name in EXPECTED_COLUMNS)


def sample_rows() -> list[tuple[str, str, str, str, str, float, str]]:
    return [
        ("QC-MR-DIAG-01", "v2026.09", "2026-09", "重症医学科", "出院人次", 4.0, "platform"),
        ("QC-MR-DIAG-01", "v2026.09", "2026-09", "心内科", "出院人次", 7.0, "platform"),
    ]


class FakeCursor:
    def __init__(self, rows, columns, error=None):
        self._rows = rows
        self.description = [(name,) for name in columns]
        self._error = error
        self.executed: list[str] = []
        self.closed = False

    def execute(self, sql: str) -> None:
        self.executed.append(sql)
        if self._error is not None:
            raise self._error

    def fetchall(self):
        return self._rows

    def close(self) -> None:
        self.closed = True


class FakeConnection:
    def __init__(self, rows=None, columns=None, cursor_error=None, execute_error=None):
        self.rows = sample_rows() if rows is None else rows
        self.columns = ORACLE_COLUMNS if columns is None else tuple(columns)
        self.cursor_error = cursor_error
        self.execute_error = execute_error
        self.executed: list[str] = []
        self.cursors: list[FakeCursor] = []
        self.call_timeout = None
        self.closed = False

    def execute(self, sql: str) -> None:
        self.executed.append(sql)
        if self.execute_error is not None:
            raise self.execute_error

    def cursor(self) -> FakeCursor:
        cursor = FakeCursor(self.rows, self.columns, self.cursor_error)
        self.cursors.append(cursor)
        return cursor

    def close(self) -> None:
        self.closed = True


def factory_for(connection: FakeConnection):
    def factory(dsn: str) -> FakeConnection:
        assert dsn == DSN
        return connection

    return factory


def test_mask_oracle_dsn_keeps_host_but_hides_password():
    masked = mask_oracle_dsn(DSN)
    assert masked == "***@his.internal:1521/his"
    assert "ora_secret" not in masked
    assert "qc_ro" not in masked


def test_fetch_rows_returns_complete_rows_with_read_only_transaction():
    connection = FakeConnection()
    rows = fetch_rows(
        connection_factory=factory_for(connection),
        dsn=DSN,
        config=CONFIG,
        timeout=2.0,
        source_side="platform",
    )
    assert rows == [
        MetricCellRow(
            "QC-MR-DIAG-01", "v2026.09", "2026-09", "重症医学科", "出院人次", 4.0, "platform"
        ),
        MetricCellRow(
            "QC-MR-DIAG-01", "v2026.09", "2026-09", "心内科", "出院人次", 7.0, "platform"
        ),
    ]
    assert "SET TRANSACTION READ ONLY" in connection.executed
    assert connection.call_timeout == 2000
    assert connection.closed is True
    assert all(cursor.closed for cursor in connection.cursors)


def test_adapter_implements_protocol():
    adapter = OracleViewAdapter(
        dsn=DSN, config=CONFIG, connection_factory=factory_for(FakeConnection())
    )
    assert isinstance(adapter, MetricAdapter)
    assert adapter.name == "oracle_view"
    assert len(adapter.fetch()) == 2


def test_connect_failure_maps_connection_error_with_masked_host():
    def broken_factory(dsn: str):
        raise RuntimeError("ORA-12154: TNS:could not resolve the connect identifier specified")

    with pytest.raises(ConnectionError) as caught:
        fetch_rows(connection_factory=broken_factory, dsn=DSN, config=CONFIG)
    error = caught.value
    assert error.code == "E_CONN_FAILED"
    assert "his.internal" in str(error)
    assert "ora_secret" not in str(error)
    assert "主机名" in error.hint or "主机名" in str(error)


def test_renamed_column_maps_field_missing_with_closest_suggestion():
    columns = [name if name != "DEPT" else "DEPT_NAME" for name in ORACLE_COLUMNS]
    with pytest.raises(FieldMissingError) as caught:
        fetch_rows(
            connection_factory=factory_for(FakeConnection(columns=columns)),
            dsn=DSN,
            config=CONFIG,
        )
    error = caught.value
    assert error.code == "E_FIELD_MISSING"
    assert "dept" in str(error)
    assert "dept_name" in error.hint
    assert "信息科" in error.hint


def test_no_permission_maps_permission_error():
    connection = FakeConnection(cursor_error=RuntimeError("ORA-01031: insufficient privileges"))
    with pytest.raises(PermissionError) as caught:
        fetch_rows(connection_factory=factory_for(connection), dsn=DSN, config=CONFIG)
    error = caught.value
    assert error.code == "E_PERMISSION_DENIED"
    assert "SELECT" in error.hint


def test_non_utf8_value_maps_encoding_error():
    rows = list(sample_rows())
    rows[0] = rows[0][:5] + (b"\xff\xfe",) + rows[0][6:]
    with pytest.raises(EncodingError) as caught:
        fetch_rows(
            connection_factory=factory_for(FakeConnection(rows=rows)),
            dsn=DSN,
            config=CONFIG,
        )
    assert caught.value.code == "E_ENCODING"
    assert "UTF-8" in caught.value.hint


def test_call_timeout_maps_timeout_error():
    connection = FakeConnection(cursor_error=RuntimeError("DPI-1067: call timeout of 1500 ms exceeded"))
    with pytest.raises(TimeoutError) as caught:
        fetch_rows(connection_factory=factory_for(connection), dsn=DSN, config=CONFIG)
    assert caught.value.code == "E_TIMEOUT"
    assert caught.value.hint


def test_failure_never_returns_partial_rows():
    rows = list(sample_rows())
    rows.append(("QC-MR-DIAG-01", "v2026.09", "2026-09", "神经内科", "出院人次", b"\xff", "platform"))
    with pytest.raises(QcMetricParityError) as caught:
        fetch_rows(
            connection_factory=factory_for(FakeConnection(rows=rows)),
            dsn=DSN,
            config=CONFIG,
        )
    assert caught.value.code == "E_ENCODING"


def test_logs_contain_no_plaintext_dsn_or_token(tmp_path):
    path = configure(log_dir=tmp_path, to_stderr=False)

    def broken_factory(dsn: str):
        raise RuntimeError("ORA-12154: TNS:could not resolve")

    with pytest.raises(ConnectionError):
        fetch_rows(connection_factory=broken_factory, dsn=DSN, config=CONFIG)

    text = path.read_text(encoding="utf-8")
    for secret in ("ora_secret", "qc_ro", TOKEN):
        assert secret not in text
    assert mask_oracle_dsn(DSN) in text
    assert "E_CONN_FAILED" in text


def test_dml_is_rejected_before_connect():
    calls: list[str] = []

    def factory(dsn: str):
        calls.append(dsn)
        return FakeConnection()

    with pytest.raises(PermissionError) as caught:
        fetch_rows(
            connection_factory=factory,
            dsn=DSN,
            sql="UPDATE QC_METRIC_CELL_VIEW SET VALUE = 0",
            config=CONFIG,
        )
    assert caught.value.code == "E_PERMISSION_DENIED"
    assert calls == []
