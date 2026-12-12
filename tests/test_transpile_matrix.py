"""转译矩阵自检（T29）：同一骨架在两个目标库上的差异可预期。"""

from __future__ import annotations

import pytest

from qc_metric_parity.execute.transpiler import _DESTINATION_DIALECTS, TranspileError, transpile

MATRIX_SQL = """SELECT e.dept_name,
       REGEXP_EXTRACT(e.name, '(\\d+)', 1) AS seq,
       CAST(e.updated_at AS TIMESTAMP WITH TIME ZONE) AS ts
FROM warehouse.qc.enc e
WHERE e.name = ''"""


def test_destination_dialects_are_exactly_two():
    assert _DESTINATION_DIALECTS == ("oracle", "postgresql")


def test_two_targets_produce_different_regexp_dialect():
    """捕获组语义：Oracle 用 REGEXP_SUBSTR，PostgreSQL 用 REGEXP_MATCH 数组。"""
    oracle = transpile(MATRIX_SQL, "oracle")
    postgres = transpile(MATRIX_SQL, "postgresql")
    assert "REGEXP_SUBSTR" in oracle
    assert "REGEXP_MATCH" not in oracle
    assert "REGEXP_MATCH" in postgres
    assert "REGEXP_SUBSTR" not in postgres
    assert "[2]" in postgres  # 捕获组下标按 PostgreSQL 数组语义 +1


def test_two_targets_share_catalog_timezone_and_empty_string_rewrites():
    """差异之外的三项改写对两个目标库一致。"""
    outputs = {target: transpile(MATRIX_SQL, target) for target in _DESTINATION_DIALECTS}
    for out in outputs.values():
        assert "warehouse." not in out
        assert "TIMESTAMP WITH TIME ZONE" not in out
        assert "''" not in out
        assert "NULL" in out
    # PostgreSQL 的别名带 AS，Oracle 不带 —— 两个目标确实走了不同生成器。
    assert "AS e" in outputs["postgresql"]
    assert "AS e" not in outputs["oracle"]


@pytest.mark.parametrize("statement", ["CREATE TABLE t (a INT)", "DELETE FROM t", "UPDATE t SET a = 1"])
def test_untranslatable_statement_is_rejected(statement):
    """不可转译语句明确报错并给位置，不静默生成可执行 SQL。"""
    with pytest.raises(TranspileError) as caught:
        transpile(statement, "oracle")
    assert "不支持跨库执行" in str(caught.value)
    assert caught.value.position is not None
