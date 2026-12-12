"""三路取数 conformance（T17）。

同一份 20 科室 × 8 维度的脱敏黄金样例，分别经 PostgreSQL / Oracle / 文件投递
产出 ``MetricCellRow``，逐字段相等；三类失败路径（缺必需列 / 编码异常 / 无权限）
的错误类别一致。PG / Oracle 用本地假连接，不连生产库。

同时生成本目录的 ``conformance-report.md``（字段相等结论 + 各自耗时）。
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from openpyxl import Workbook

from qc_metric_parity.adapters.base import MetricCellRow
from qc_metric_parity.adapters.file_drop import (
    FileDropAdapter,
    read_platform_values,
    read_platform_values_xlsx,
)
from qc_metric_parity.adapters.oracle_view import EXPECTED_COLUMNS as ORA_COLUMNS
from qc_metric_parity.adapters.oracle_view import fetch_rows as fetch_oracle
from qc_metric_parity.adapters.pg_view import EXPECTED_COLUMNS as PG_COLUMNS
from qc_metric_parity.adapters.pg_view import fetch_rows as fetch_pg
from qc_metric_parity.common.config import Config
from qc_metric_parity.common.errors import (
    EncodingError,
    FieldMissingError,
    PermissionError,
    QcMetricParityError,
)

SAMPLES = Path(__file__).resolve().parent / "samples"
REPORT = Path(__file__).resolve().parent / "conformance-report.md"
GOLDEN_PATH = SAMPLES / "conformance_golden.json"
FIELD_NAMES = (
    "metric_code",
    "caliber_version",
    "period",
    "dept",
    "dimension",
    "value",
    "source_side",
)

DSN_PG = "postgresql://qc_ro:secret@db.internal:5432/qc"
DSN_ORACLE = "qc_ro:secret@his.internal:1521/his"
CONFIG = Config(pg_dsn=DSN_PG, oracle_dsn=DSN_ORACLE, query_timeout=5.0)


@pytest.fixture(scope="module")
def golden():
    return json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))


def canonical_rows(golden):
    """黄金样例展开成唯一期望序列：科室外层、维度内层。"""
    return [
        MetricCellRow(
            golden["metric_code"],
            golden["caliber_version"],
            golden["period"],
            dept,
            dimension,
            golden["values"][dept_index][dim_index],
            golden["source_side"],
        )
        for dept_index, dept in enumerate(golden["departments"])
        for dim_index, dimension in enumerate(golden["dimensions"])
    ]


def as_db_tuples(rows):
    """把统一结构还原成假游标返回的原始元组（数据库返回的不是 dataclass）。"""
    return [
        (
            row.metric_code,
            row.caliber_version,
            row.period,
            row.dept,
            row.dimension,
            row.value,
            row.source_side,
        )
        for row in rows
    ]


class FakeCursor:
    def __init__(self, rows, columns, error=None):
        self.rows = rows
        self.description = [(name,) for name in columns]
        self.error = error
        self.closed = False

    def execute(self, sql):
        if self.error is not None:
            raise self.error

    def fetchall(self):
        return self.rows

    def close(self):
        self.closed = True


class FakeConnection:
    """DB-API 风格假连接；PG / Oracle 共用，仅列名大小写与错误文案不同。"""

    def __init__(self, rows, columns, error=None, read_only_error=None):
        self.rows = rows
        self.columns = tuple(columns)
        self.error = error
        self.read_only_error = read_only_error
        self.closed = False

    def execute(self, sql):
        if self.read_only_error is not None:
            raise self.read_only_error

    def cursor(self):
        return FakeCursor(self.rows, self.columns, self.error)

    def close(self):
        self.closed = True


def factory_for(connection):
    def factory(dsn):
        return connection

    return factory


def pg_rows(golden, *, columns=None, rows=None, error=None, read_only_error=None):
    return fetch_pg(
        connection_factory=factory_for(
            FakeConnection(
                as_db_tuples(canonical_rows(golden)) if rows is None else rows,
                PG_COLUMNS if columns is None else columns,
                error=error,
                read_only_error=read_only_error,
            )
        ),
        dsn=DSN_PG,
        config=CONFIG,
    )


def oracle_rows(golden, *, columns=None, rows=None, error=None):
    default_columns = tuple(name.upper() for name in ORA_COLUMNS)
    return fetch_oracle(
        connection_factory=factory_for(
            FakeConnection(
                as_db_tuples(canonical_rows(golden)) if rows is None else rows,
                default_columns if columns is None else columns,
                error=error,
            )
        ),
        dsn=DSN_ORACLE,
        config=CONFIG,
    )


def golden_xlsx(golden, tmp_path, *, omit_dept=False):
    aliases = {name: name for name in golden["dimensions"]}
    header = ["指标编号", "统计期间"]
    if not omit_dept:
        header.append("科室")
    header.extend(golden["dimensions"])
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(header)
    for dept_index, dept in enumerate(golden["departments"]):
        row = [golden["metric_code"], golden["period"]]
        if not omit_dept:
            row.append(dept)
        row.extend(golden["values"][dept_index])
        sheet.append(row)
    path = tmp_path / "conformance_golden.xlsx"
    workbook.save(path)
    workbook.close()
    return path, aliases


def file_rows(golden, tmp_path):
    path, aliases = golden_xlsx(golden, tmp_path)
    return FileDropAdapter(
        path,
        aliases,
        caliber_version=golden["caliber_version"],
        source_side=golden["source_side"],
    ).fetch()


def test_golden_sample_has_expected_shape(golden):
    assert len(golden["departments"]) == 20
    assert len(golden["dimensions"]) == 8
    assert len(golden["values"]) == 20
    assert all(len(row) == 8 for row in golden["values"])
    assert len(canonical_rows(golden)) == 160


def test_three_paths_produce_field_by_field_equal_rows(golden, tmp_path):
    """任一字段不等即失败，并打印差异行定位到具体字段。"""
    expected = canonical_rows(golden)
    paths = {
        "pg": pg_rows(golden),
        "oracle": oracle_rows(golden),
        "file_drop": file_rows(golden, tmp_path),
    }
    for name, actual in paths.items():
        assert len(actual) == len(expected), f"{name} 行数不等：{len(actual)} != {len(expected)}"
        for index, (want, got) in enumerate(zip(expected, actual)):
            for field in FIELD_NAMES:
                assert getattr(got, field) == getattr(want, field), (
                    f"{name} 第 {index} 行字段 {field} 不等：期望 {getattr(want, field)!r}，实际 {getattr(got, field)!r}"
                )

    # 再按字段整体比一次：三路之间的每一个字段序列都必须完全相同。
    for field in FIELD_NAMES:
        sequences = [[getattr(row, field) for row in rows] for rows in paths.values()]
        assert sequences[0] == sequences[1] == sequences[2], f"字段 {field} 三路不一致"


def test_failure_path_missing_required_column_is_consistent(golden, tmp_path):
    """缺必需列：三路都报 E_FIELD_MISSING。"""
    bad_pg = [name if name != "dept" else "dept_name" for name in PG_COLUMNS]
    bad_ora = [name.upper() if name != "dept" else "DEPT_NAME" for name in ORA_COLUMNS]
    path, aliases = golden_xlsx(golden, tmp_path, omit_dept=True)

    def capture(fn):
        with pytest.raises(QcMetricParityError) as caught:
            fn()
        return caught.value

    errors = [
        capture(lambda: pg_rows(golden, columns=bad_pg)),
        capture(lambda: oracle_rows(golden, columns=bad_ora)),
        capture(lambda: read_platform_values_xlsx(path, aliases)),
    ]
    assert [error.code for error in errors] == ["E_FIELD_MISSING"] * 3
    assert all(isinstance(error, FieldMissingError) for error in errors)
    assert all(error.hint for error in errors)
    assert "dept_name" in errors[0].hint
    assert "dept_name" in errors[1].hint.lower()


def test_failure_path_encoding_is_consistent(golden, tmp_path):
    """编码异常：三路都报 E_ENCODING。"""
    # 用 bytes 值触发驱动层非 UTF-8 解码分支（MetricCellRow 只接受 float，
    # 因此这里构造等长的原始元组直接喂给假游标）。
    raw = []
    for index, row in enumerate(canonical_rows(golden)):
        value = b"\xff\xfe" if index == 0 else row.value
        raw.append(
            (row.metric_code, row.caliber_version, row.period, row.dept, row.dimension, value, row.source_side)
        )

    def capture(fn):
        with pytest.raises(QcMetricParityError) as caught:
            fn()
        return caught.value

    errors = [
        capture(lambda: pg_rows(golden, rows=raw)),
        capture(lambda: oracle_rows(golden, rows=raw)),
    ]
    broken = tmp_path / "broken.csv"
    broken.write_bytes(b"\xff\xfe\x80\x81")
    errors.append(capture(lambda: read_platform_values(broken, {name: name for name in golden["dimensions"]})))

    assert [error.code for error in errors] == ["E_ENCODING"] * 3
    assert all(isinstance(error, EncodingError) for error in errors)
    assert all("UTF-8" in error.hint for error in errors)


def test_failure_path_permission_is_consistent(golden, tmp_path, monkeypatch):
    """无权限：三路都报 E_PERMISSION_DENIED。"""
    path, aliases = golden_xlsx(golden, tmp_path)

    def capture(fn):
        with pytest.raises(QcMetricParityError) as caught:
            fn()
        return caught.value

    errors = [
        capture(
            lambda: pg_rows(
                golden,
                read_only_error=RuntimeError("permission denied for table qc_metric_cell_view"),
            )
        ),
        capture(
            lambda: fetch_oracle(
                connection_factory=factory_for(
                    FakeConnection(
                        as_db_tuples(canonical_rows(golden)),
                        tuple(name.upper() for name in ORA_COLUMNS),
                        read_only_error=RuntimeError("ORA-01031: insufficient privileges"),
                    )
                ),
                dsn=DSN_ORACLE,
                config=CONFIG,
            )
        ),
    ]
    monkeypatch.setattr(
        "qc_metric_parity.adapters.file_drop.os.access", lambda *_args: False
    )
    errors.append(capture(lambda: read_platform_values_xlsx(path, aliases)))

    assert [error.code for error in errors] == ["E_PERMISSION_DENIED"] * 3
    assert all(isinstance(error, PermissionError) for error in errors)
    assert all("SELECT" in error.hint or "读取权限" in error.hint for error in errors)


def test_write_conformance_report(golden, tmp_path):
    """测量三路耗时并把字段相等结论落到 tests/conformance-report.md。"""
    timings: dict[str, float] = {}
    results: dict[str, list[MetricCellRow]] = {}
    for name, runner in (
        ("PostgreSQL 只读视图", lambda: pg_rows(golden)),
        ("Oracle 只读视图", lambda: oracle_rows(golden)),
        ("文件投递 xlsx", lambda: file_rows(golden, tmp_path)),
    ):
        start = time.perf_counter()
        results[name] = runner()
        timings[name] = (time.perf_counter() - start) * 1000

    expected = canonical_rows(golden)
    equality = all(rows == expected for rows in results.values())
    assert equality, "三路未能逐字段相等，报告不得写「通过」"

    lines = [
        "# 三路取数一致性报告（T17）",
        "",
        "## 结论",
        "",
        f"- 黄金样例：`tests/samples/conformance_golden.json`，{len(golden['departments'])} 科室 × "
        f"{len(golden['dimensions'])} 维度 = {len(expected)} 行。",
        "- PostgreSQL 只读视图、Oracle 只读视图、文件投递 xlsx 三路产出的 `MetricCellRow` "
        "在 7 个字段（指标编号 / 口径版本 / 统计期间 / 科室 / 维度 / 值 / 来源侧）上逐字段相等。",
        "- 失败路径一致性：缺必需列 → `E_FIELD_MISSING`；编码异常 → `E_ENCODING`；"
        "无权限 → `E_PERMISSION_DENIED`，三路错误类别一致，且每条错误都带建议动作。",
        "- PG / Oracle 使用本地假连接（与黄金样例同源）注入，不连生产库；耗时为本次 pytest 运行实测。",
        "",
        "## 各路耗时",
        "",
        "| 取数形态 | 行数 | 耗时（ms） |",
        "|---|---:|---:|",
    ]
    for name, rows in results.items():
        lines.append(f"| {name} | {len(rows)} | {timings[name]:.3f} |")
    lines.extend(
        [
            "",
            "## 逐字段比对",
            "",
            "| 字段 | 三路是否相等 |",
            "|---|---|",
        ]
    )
    for field in FIELD_NAMES:
        sequences = [[getattr(row, field) for row in rows] for rows in results.values()]
        lines.append(f"| {field} | {'是' if sequences[0] == sequences[1] == sequences[2] else '否'} |")
    lines.append("")

    REPORT.write_text("\n".join(lines), encoding="utf-8")
    assert REPORT.is_file()
    assert "逐字段相等" in REPORT.read_text(encoding="utf-8")
