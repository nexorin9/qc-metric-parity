"""舍入差判定（R6 · 经验推断）。

**本规则无官方条款**，代码与文档同样标「经验推断」，不与有官方依据的硬规则混用。

判定算子：``|Δ| ≤ 舍入位数 × 2 × 10^(-p)`` 且不跨容差 → 判「舍入差」。

舍入位数为 0 时容差为 0：此时任何非零差值都不得判舍入差。
"""

from __future__ import annotations

from ..engine.cellwise import rounding_tolerance

__all__ = ["rounding_tolerance", "is_rounding_difference", "RULE_ID", "RULE_BASIS"]

RULE_ID = "R6"
RULE_BASIS = "经验推断（无官方条款）：|Δ| ≤ 舍入位数 × 2 × 10^-p"


def is_rounding_difference(diff: float | None, round_digits: int) -> bool:
    """差值是否落在舍入容差内（差值非零才有意义）。"""
    if diff is None:
        return False
    if diff == 0:
        return False
    return abs(diff) <= rounding_tolerance(round_digits)
