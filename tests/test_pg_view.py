"""PG 只读视图适配器的失败路径自检（T5）。

全程用本地假连接替代 psycopg，不连生产库；断言错误码、建议动作与日志脱敏。
"""

from __future__ import annotations

import pytest

from qc_metric_parity.adapters.base import MetricAdapter, MetricCellRow
from qc_metric_parity.adapters.pg_view import (
    EXPECTED_COLUMNS,
    PgViewAdapter,
    fetch_rows,
)
from qc_metric_parity.common.config import Config, load_config, mask_dsn
from qc_metric_parity.common.errors import (
    ConnectionError,
    EncodingError,
    FieldMissingError,
    PermissionError,
    QcMetricParityError,
    TimeoutError,
)
from qc_metric_parity.common.logging import configure

DSN = "postgresql://qc_ro:p3gsecret@db.internal:5432/qc"
TOKEN = "itsm-token-9f8e7d6c"
CONFIG = Config(
    pg_dsn=DSN,
    itsm_token=TOKEN,
    query_timeout=2.5,
)


def sample_rows() -> list[tuple[str, str, str, str, str, float, str]]:
    return [
        ("QC-MR-DIAG-01", "v2026.09", "2026-09", "重症医学科", "出院人次", 4.0, "platform"),
        ("QC-MR-DIAG-01", "v2026.09", "2026-09", "心内科", "出院人次", 7.0, "platform"),
    ]


class FakeCursor:
    """DB-API 风格假游标。"""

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
    """DB-API 风格假连接：连接层与游标层都能注入失败。"""

    def __init__(self, rows=None, columns=None, cursor_error=None, execute_error=None):
        self.rows = sample_rows() if rows is None else rows
        self.columns = tuple(EXPECTED_COLUMNS) if columns is None else tuple(columns)
        self.cursor_error = cursor_error
        self.execute_error = execute_error
        self.executed: list[str] = []
        self.cursors: list[FakeCursor] = []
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
        assert dsn == DSN  # 确认真连接串被传入工厂，但日志里不能出现它
        return connection

    return factory


def test_fetch_rows_returns_complete_rows():
    connection = FakeConnection()
    rows = fetch_rows(
        connection_factory=factory_for(connection),
        dsn=DSN,
        config=CONFIG,
        timeout=1.0,
    )
    assert rows == [
        MetricCellRow(
            "QC-MR-DIAG-01", "v2026.09", "2026-09", "重症医学科", "出院人次", 4.0, "platform"
        ),
        MetricCellRow(
            "QC-MR-DIAG-01", "v2026.09", "2026-09", "心内科", "出院人次", 7.0, "platform"
        ),
    ]
    assert connection.closed is True
    assert all(cursor.closed for cursor in connection.cursors)
    assert "SET TRANSACTION READ ONLY" in connection.executed
    assert any("statement_timeout" in sql for sql in connection.executed)


def test_adapter_implements_protocol():
    adapter = PgViewAdapter(dsn=DSN, config=CONFIG, connection_factory=factory_for(FakeConnection()))
    assert isinstance(adapter, MetricAdapter)
    assert adapter.name == "pg_view"
    assert len(adapter.fetch()) == 2


def test_connect_failure_maps_connection_error(tmp_path):
    configure(log_dir=tmp_path, to_stderr=False)

    def broken_factory(dsn: str):
        raise RuntimeError("could not connect to server: Connection refused")

    with pytest.raises(ConnectionError) as caught:
        fetch_rows(connection_factory=broken_factory, dsn=DSN, config=CONFIG)
    assert caught.value.code == "E_CONN_FAILED"
    assert "主机" in caught.value.hint or "主机名" in caught.value.hint


def test_renamed_column_maps_field_missing_with_suggestion():
    columns = [name if name != "dept" else "dept_name" for name in EXPECTED_COLUMNS]
    with pytest.raises(FieldMissingError) as caught:
        fetch_rows(
            connection_factory=factory_for(FakeConnection(columns=columns)),
            dsn=DSN,
            config=CONFIG,
        )
    error = caught.value
    assert error.code == "E_FIELD_MISSING"
    assert "dept" in str(error)
    assert "dept_name" in error.hint  # 最相近的可用列名，供信息科确认
    assert "信息科" in error.hint


def test_permission_denied_maps_permission_error():
    connection = FakeConnection(cursor_error=RuntimeError("permission denied for table qc_metric_cell_view"))
    with pytest.raises(PermissionError) as caught:
        fetch_rows(connection_factory=factory_for(connection), dsn=DSN, config=CONFIG)
    assert caught.value.code == "E_PERMISSION_DENIED"
    assert "SELECT" in caught.value.hint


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


def test_query_timeout_maps_timeout_error():
    connection = FakeConnection(cursor_error=RuntimeError("canceling statement due to statement timeout"))
    with pytest.raises(TimeoutError) as caught:
        fetch_rows(connection_factory=factory_for(connection), dsn=DSN, config=CONFIG)
    assert caught.value.code == "E_TIMEOUT"
    assert caught.value.hint


def test_failure_never_returns_partial_rows():
    """游标拿到两行后才在下一行遇到坏值：必须整批失败，不返回半截数据。"""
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
        raise RuntimeError("could not connect to server")

    with pytest.raises(ConnectionError):
        fetch_rows(connection_factory=broken_factory, dsn=DSN, config=CONFIG)

    text = path.read_text(encoding="utf-8")
    for secret in ("p3gsecret", "qc_ro", "db.internal:5432/qc", TOKEN):
        assert secret not in text
    assert mask_dsn(DSN) in text
    assert "E_CONN_FAILED" in text
    assert '"event": "pg.fetch.fail"' in text


def test_write_statement_is_rejected_before_connect():
    """只读旁路不允许 DML，且拒绝发生在建连之前。"""
    calls: list[str] = []

    def factory(dsn: str):
        calls.append(dsn)
        return FakeConnection()

    with pytest.raises(PermissionError) as caught:
        fetch_rows(
            connection_factory=factory,
            dsn=DSN,
            sql="DELETE FROM qc_metric_cell_view",
            config=CONFIG,
        )
    assert caught.value.code == "E_PERMISSION_DENIED"
    assert calls == []


def test_dsn_comes_from_env_when_not_injected(monkeypatch):
    """生产路径从 QC_METRIC_PG_DSN 读，测试用假连接仍不触网。"""
    monkeypatch.setenv("QC_METRIC_PG_DSN", DSN)
    captured: list[str] = []

    def factory(dsn: str):
        captured.append(dsn)
        return FakeConnection()

    rows = fetch_rows(connection_factory=factory)
    assert captured == [DSN]
    assert len(rows) == 2
