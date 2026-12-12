"""逐格容差比较：容差来自口径版本，不吃全局 rtol/atol。

两侧精度不同时必须按各自口径的容差比，否则「只是舍入」会被误判成「算错了」。

容差口径（R6，**经验推断**，无官方条款）：

    容差 = 舍入位数 × 2 × 10^(-舍入位数)

舍入位数为 0 时容差为 0 —— 只有完全相等才算一致。
"""

from __future__ import annotations

from dataclasses import dataclass

from .canon import numeric_value

STATUS_EQUAL = "equal"
STATUS_DIFFERENT = "different"
STATUS_ONE_SIDE_EMPTY = "one_side_empty"
STATUS_BOTH_EMPTY = "both_empty"


def rounding_tolerance(round_digits: int) -> float:
    """由口径的舍入位数推出逐格容差（R6 · 经验推断）。"""
    digits = max(0, int(round_digits))
    if digits == 0:
        return 0.0
    return digits * 2 * (10 ** -digits)


@dataclass(frozen=True)
class CellComparison:
    """一次逐格比较的结论。"""

    left_value: float | None
    right_value: float | None
    diff: float | None
    diff_ratio: float | None
    within_tolerance: bool
    status: str

    @property
    def is_comparable(self) -> bool:
        """是否可比较（两侧都有值）。"""
        return self.status in (STATUS_EQUAL, STATUS_DIFFERENT)


def compare_cell(
    left_value: float | None, right_value: float | None, tolerance: float
) -> CellComparison:
    """比较两格。

    * 两侧都为空 → 视为一致（都是「无此格」）
    * 一侧空一侧有值 → **不可判定**，不产出差异结论
    * 差值率以右侧（平台公布值）为分母；分母为 0 时置空并标注
    """
    left = numeric_value(left_value)
    right = numeric_value(right_value)

    if left is None and right is None:
        return CellComparison(None, None, None, None, True, STATUS_BOTH_EMPTY)
    if left is None or right is None:
        return CellComparison(left, right, None, None, False, STATUS_ONE_SIDE_EMPTY)

    diff = left - right
    diff_ratio = None if right == 0 else diff / abs(right)
    within = abs(diff) <= tolerance
    return CellComparison(
        left_value=left,
        right_value=right,
        diff=diff,
        diff_ratio=diff_ratio,
        within_tolerance=within,
        status=STATUS_EQUAL if within else STATUS_DIFFERENT,
    )
