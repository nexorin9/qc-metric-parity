"""T35 逐格容差比较：容差来自口径版本，空值与除零语义明确。"""

from __future__ import annotations

import math

from qc_metric_parity.engine.cellwise import (
    STATUS_BOTH_EMPTY,
    STATUS_DIFFERENT,
    STATUS_EQUAL,
    STATUS_ONE_SIDE_EMPTY,
    compare_cell,
    rounding_tolerance,
)
from qc_metric_parity.classify.rounding import RULE_BASIS, RULE_ID, is_rounding_difference


def test_tolerance_comes_from_caliber_round_digits() -> None:
    """舍入位数 2 → 容差 0.04；同一对值在不同容差下结论不同。"""
    assert RULE_ID == "R6" and "经验推断" in RULE_BASIS
    assert math.isclose(rounding_tolerance(2), 0.04)
    assert rounding_tolerance(0) == 0.0

    tol_two = rounding_tolerance(2)
    assert compare_cell(1.234, 1.23, tol_two).status == STATUS_EQUAL
    assert compare_cell(1.234, 1.23, 0.0).status == STATUS_DIFFERENT
    assert is_rounding_difference(0.03, 2) is True
    assert is_rounding_difference(0.05, 2) is False


def test_both_empty_is_equal_but_not_numeric_zero() -> None:
    """两侧都空视为一致；空不等于数值 0。"""
    both = compare_cell(None, None, 0.0)
    assert both.status == STATUS_BOTH_EMPTY
    assert both.is_comparable is False  # 两侧无数值可比，但结论仍是一致
    assert both.within_tolerance is True
    assert both.diff is None and both.diff_ratio is None
    assert compare_cell(None, 0, 0.0).status == STATUS_ONE_SIDE_EMPTY


def test_one_side_empty_is_undecidable() -> None:
    """一侧空一侧有值 → 不可判定，不产出差值结论。"""
    for left, right in ((None, 5), (5, None), ("", 5)):
        result = compare_cell(left, right, 0.0)
        assert result.status == STATUS_ONE_SIDE_EMPTY
        assert result.is_comparable is False
        assert result.within_tolerance is False
        assert result.diff is None


def test_division_by_zero_leaves_diff_ratio_none() -> None:
    """差值率以平台值为分母；分母为 0 时置空，但绝对差仍然有效。"""
    result = compare_cell(5, 0, 0.0)
    assert result.status == STATUS_DIFFERENT
    assert result.diff == 5
    assert result.diff_ratio is None
    assert result.within_tolerance is False

    ratio = compare_cell(3, 2, 0.0)
    assert math.isclose(ratio.diff_ratio, 0.5)
    assert ratio.diff == 1
