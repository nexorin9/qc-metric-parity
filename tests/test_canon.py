"""T33 规范化：口径小数位、日期归一、NULL 与空串分离、字符串 trim。"""

from __future__ import annotations

import datetime as dt

from qc_metric_parity.engine.canon import (
    canonical_datetime,
    canonicalize,
    canonicalize_row,
    decimals_for,
    numeric_value,
)
from qc_metric_parity.engine.column_kinds import KIND_DT, KIND_NUM, KIND_STR


def test_numeric_decimals_come_from_caliber_not_global_tolerance() -> None:
    """数值按口径舍入位数推小数位（不同口径得到不同规范化结果）。"""
    assert decimals_for(0) == 0
    assert decimals_for(2) == 2
    assert decimals_for(-3) == 0
    assert canonicalize(1.23456, KIND_NUM, decimals_for(2)) == 1.23
    assert canonicalize(1.6, KIND_NUM, decimals_for(0)) == 2.0
    assert canonicalize(" 0.875 ", KIND_NUM, decimals_for(2)) == 0.88
    assert canonicalize("不可转数值", KIND_NUM, decimals_for(2)) == "不可转数值"


def test_date_normalization_merges_formats_and_timezones() -> None:
    """斜杠日期、ISO 时区表达与 date 对象归一到同一精度和同一时刻。"""
    expected = dt.datetime(2026, 9, 1, 0, 0, 0)
    assert canonicalize("2026-09-01", KIND_DT, 0) == expected
    assert canonicalize("2026/09/01", KIND_DT, 0) == expected
    assert canonicalize(dt.date(2026, 9, 1), KIND_DT, 0) == expected
    assert canonicalize("2026-09-01T08:00:00+08:00", KIND_DT, 0) == expected
    assert canonical_datetime("2026-09-01 00:00:00") == expected
    # 解析不出来的文本原样返回，不猜测、不折叠。
    assert canonicalize("九月一日", KIND_DT, 0) == "九月一日"


def test_null_and_empty_string_are_not_folded() -> None:
    """NULL 与空串在字符串口径里含义不同，规范化后仍不相等。"""
    assert canonicalize(None, KIND_STR, 2) is None
    assert canonicalize("", KIND_STR, 2) == ""
    assert canonicalize(None, KIND_STR, 2) != canonicalize("", KIND_STR, 2)
    assert canonicalize("   ", KIND_STR, 2) == ""
    assert numeric_value(None) is None
    assert numeric_value("") is None


def test_string_strip_preserves_internal_whitespace() -> None:
    """只去首尾空白，保留内部空格差异。"""
    assert canonicalize("  出院 人次 \t", KIND_STR, 2) == "出院 人次"
    assert canonicalize("出院 人次", KIND_STR, 2) != canonicalize("出院人次", KIND_STR, 2)


def test_canonicalize_row_uses_kind_map() -> None:
    """按列类型映射逐列规范化，未声明的列按字符串处理。"""
    row = canonicalize_row(
        {"value": "1.236", "day": "2026/09/01", "note": "  备注  "},
        {"value": KIND_NUM, "day": KIND_DT, "note": KIND_STR},
        2,
    )
    assert row["value"] == 1.24
    assert row["day"] == dt.datetime(2026, 9, 1)
    assert row["note"] == "备注"
