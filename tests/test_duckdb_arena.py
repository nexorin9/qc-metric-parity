"""本机靶场自检（T8）：靶场路径与直连路径逐字段相等。

同一条指标骨架分别经 ``DuckdbArena``（adapter 协议）与裸 DuckDB 连接执行，
再用同一个 ``rows_from_frame`` 收敛。两条路径产出的 ``MetricCellRow`` 必须
逐字段相等，否则「差异」会混进取数实现的噪声。
"""

from __future__ import annotations

from pathlib import Path

import duckdb

from qc_metric_parity.adapters.duckdb_arena import DuckdbArena
from qc_metric_parity.caliber.definition import load_definition, render_sql
from qc_metric_parity.execute.runner import rows_from_frame, run_single

SAMPLES = Path(__file__).parent / "samples"


def _definition_and_sql():
    definition = load_definition(SAMPLES / "metric_one.sql")
    sql = render_sql(definition.sql_text, definition.vector("院方口径"), definition.metric_fields)
    return definition, sql


def _direct_frame(sql: str):
    """直连路径：不经过靶场包装，直接建表执行同一条 SQL。"""
    connection = duckdb.connect(":memory:")
    try:
        for csv_name, table in (("encounters.csv", "enc"), ("diagnoses.csv", "diag")):
            path = str(SAMPLES / csv_name).replace("'", "''")
            connection.execute(
                f"CREATE TABLE {table} AS SELECT * FROM read_csv_auto('{path}', header=true)"
            )
        return connection.execute(sql).df()
    finally:
        connection.close()


def test_arena_and_direct_path_are_field_by_field_equal():
    definition, sql = _definition_and_sql()
    kwargs = dict(
        metric_code=definition.metric_code,
        caliber_version=definition.caliber_version,
        period=definition.period,
        source_side="院方口径",
        dimensions=list(definition.dimensions),
    )
    with DuckdbArena(SAMPLES / "encounters.csv", SAMPLES / "diagnoses.csv") as arena:
        arena_rows = run_single(sql, arena, timeout=5.0, **kwargs)
    direct_rows = rows_from_frame(_direct_frame(sql), **kwargs)

    assert arena_rows
    assert len(arena_rows) == len(direct_rows)
    for left, right in zip(arena_rows, direct_rows):
        assert left == right  # dataclass 逐字段比较：值、口径版本、期间、科室、维度、来源侧


def test_sample_patients_and_orders_are_loadable():
    """T8 靶场样例扩充：patients / orders 各 10 行可离线装载。"""
    connection = duckdb.connect(":memory:")
    try:
        for csv_name, table in (
            ("patients_sample.csv", "patients"),
            ("orders_sample.csv", "orders"),
        ):
            path = str(SAMPLES / csv_name).replace("'", "''")
            connection.execute(
                f"CREATE TABLE {table} AS SELECT * FROM read_csv_auto('{path}', header=true)"
            )
            assert connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 10
    finally:
        connection.close()


def test_arena_failure_has_no_half_data():
    """骨架执行失败：抛带码异常，绝不返回半截行。"""
    with DuckdbArena(SAMPLES / "encounters.csv", SAMPLES / "diagnoses.csv") as arena:
        try:
            run_single("SELECT * FROM not_existing_table", arena, timeout=5.0)
        except Exception as exc:  # noqa: BLE001 - 断言错误码与文案
            assert getattr(exc, "code", None) == "E_EXEC_FAILED"
            assert "失败" in str(exc)
        else:
            raise AssertionError("坏 SQL 应当失败，不应返回半截数据")
