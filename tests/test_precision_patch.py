"""精度补丁自检（T30）：三项补丁前后文本 + 原骨架不变。"""

from __future__ import annotations

from qc_metric_parity.execute.precision_patch import (
    apply_precision_patches,
    patch_empty_string_null,
    patch_numeric,
    patch_regexp_extract,
    regexp_group_index,
)


def test_numeric_to_decimal_38_9():
    """裸 NUMERIC / DECIMAL 都归一到 DECIMAL(38,9)，避免默认 3 位截断。"""
    original = "SELECT CAST(v AS NUMERIC) AS n FROM t"
    out = patch_numeric(original)
    assert out == "SELECT CAST(v AS DECIMAL(38, 9)) AS n FROM t"
    assert original == "SELECT CAST(v AS NUMERIC) AS n FROM t"


def test_empty_string_to_null():
    """空串 → NULL；非空字面量保持原样。"""
    original = "SELECT CASE WHEN v = '' THEN 'ok' ELSE v END FROM t"
    out = patch_empty_string_null(original)
    assert out == "SELECT CASE WHEN v = NULL THEN 'ok' ELSE v END FROM t"
    assert "'ok'" in out
    assert original == "SELECT CASE WHEN v = '' THEN 'ok' ELSE v END FROM t"


def test_regexp_capture_group_oracle():
    """Oracle：REGEXP_SUBSTR 的第 5 个参数是子表达式序号，下标原样保留。"""
    original = "SELECT REGEXP_EXTRACT(name, '(\\d+)', 1) AS g FROM t"
    out = patch_regexp_extract(original, target="oracle")
    assert out == "SELECT REGEXP_SUBSTR(name, '(\\d+)', 1, 1, 1) AS g FROM t"
    assert original == "SELECT REGEXP_EXTRACT(name, '(\\d+)', 1) AS g FROM t"


def test_regexp_capture_group_postgresql():
    """PostgreSQL：REGEXP_MATCH 数组下标从 1 起，捕获组下标 +1。"""
    out = patch_regexp_extract(
        "SELECT REGEXP_EXTRACT(name, '(\\d+)', 1) AS g FROM t", target="postgresql"
    )
    assert out == "SELECT (REGEXP_MATCH(name, '(\\d+)'))[2] AS g FROM t"
    assert regexp_group_index("postgresql", 1) == 2
    assert regexp_group_index("oracle", 1) == 1


def test_all_patches_apply_together_without_touching_source():
    """转译层一次施加三项补丁；源文本完全不动。"""
    sql = "SELECT CAST(v AS NUMERIC) AS n, REGEXP_EXTRACT(name, '(\\d+)', 1) g FROM t WHERE v = ''"
    out = apply_precision_patches(sql, "postgresql")
    assert "DECIMAL(38, 9)" in out
    assert "REGEXP_MATCH" in out
    assert "''" not in out
    assert sql == "SELECT CAST(v AS NUMERIC) AS n, REGEXP_EXTRACT(name, '(\\d+)', 1) g FROM t WHERE v = ''"
