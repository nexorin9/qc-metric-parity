"""转译器自检（T8）：目录前缀、时区类型、空串语义与失败定位。"""

from __future__ import annotations

import pytest

from qc_metric_parity.execute.transpiler import TranspileError, transpile

SKELETON = """SELECT e.dept_name,
       CAST(e.amount AS NUMERIC) AS amount,
       CAST(e.updated_at AS TIMESTAMP WITH TIME ZONE) AS updated_at,
       REGEXP_EXTRACT(e.name, '(\\d+)', 1) AS seq
FROM his.schema.enc e
WHERE e.dept_name = ''"""


def test_catalog_prefix_is_stripped():
    """跨库限定前缀剥离：his.schema.enc → enc，两侧目标都不留前缀。"""
    for target in ("oracle", "postgresql"):
        out = transpile(SKELETON, target)
        assert "his." not in out
        assert "schema." not in out
        assert "enc e" in out or "enc AS e" in out


def test_timezone_type_is_stripped():
    """带时区类型在另一侧库会语法报错，转译后统一为无时区 TIMESTAMP。"""
    out = transpile(SKELETON, "oracle")
    assert "TIMESTAMP WITH TIME ZONE" not in out
    assert "TIMESTAMPTZ" not in out
    assert "TIMESTAMP" in out


def test_empty_string_becomes_null():
    """空串 → NULL：两侧对空值与空串的语义必须一致。"""
    for target in ("oracle", "postgresql"):
        out = transpile(SKELETON, target)
        assert "''" not in out
        assert "NULL" in out


def test_transpile_does_not_modify_original_skeleton():
    """骨架原文入库留痕：转译只生成新文本，不改传入字符串。"""
    original = SKELETON
    transpile(original, "oracle")
    assert original == SKELETON
    assert "his.schema.enc" in original
    assert "TIMESTAMP WITH TIME ZONE" in original


def test_illegal_dialect_reports_failure_position():
    """非法方言不能静默猜近似库，报错要指出实参位置。"""
    with pytest.raises(TranspileError) as caught:
        transpile(SKELETON, "mysql")
    assert caught.value.code == "E_EXEC_FAILED"
    assert "mysql" in str(caught.value)
    assert "失败位置" in str(caught.value)
    assert caught.value.position == (1, 2)


def test_untranslatable_statement_reports_position():
    """写语句不支持跨库执行，指出失败位置且不改写语义。"""
    with pytest.raises(TranspileError) as caught:
        transpile("-- 头部注释\nINSERT INTO enc VALUES (1)", "postgresql")
    assert "不支持跨库执行" in str(caught.value)
    assert caught.value.position is not None
    assert caught.value.position[0] >= 1


def test_parse_error_reports_line_and_column():
    with pytest.raises(TranspileError) as caught:
        transpile("SELECT (((( FROM enc", "oracle")
    assert caught.value.position is not None
    assert caught.value.position[0] >= 1
    assert caught.value.position[1] >= 1
