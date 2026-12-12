"""朴素按坐标逐格比的基线实现（仅用于对照，不作为判定结论）。

基线故意**不做实体键对齐**：第 i 行配第 i 行、第 j 列配第 j 列。
两侧行序或列序一旦不同，它就会把不同科室/不同维度的值配到一起，
因此它的「不一致格数」只能用来证明对齐内核的价值，不能用来声称准确率。

容差仍取自口径版本（``rounding_tolerance``），不吃全局 rtol/atol，
这样基线与正式内核的唯一差别就是「按坐标 vs 按实体键」。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from ..adapters.base import MetricCellRow
from .cellwise import compare_cell


@dataclass(frozen=True)
class NaiveCell:
    """一次按坐标配对的比较结果。"""

    position: int
    left_key: tuple[str, str, str, str] | None
    published_key: tuple[str, str, str, str] | None
    left_value: float | None
    published_value: float | None
    matched: bool
    reason: str


@dataclass(frozen=True)
class NaiveResult:
    """朴素基线的汇总。"""

    cells: tuple[NaiveCell, ...]

    @property
    def mismatch_count(self) -> int:
        return sum(1 for cell in self.cells if not cell.matched)

    @property
    def total_positions(self) -> int:
        return len(self.cells)

    @property
    def mismatch_rate(self) -> float:
        if not self.cells:
            return 0.0
        return self.mismatch_count / self.total_positions


def naive_compare(
    left_rows: Iterable[MetricCellRow],
    published_rows: Iterable[MetricCellRow],
    tolerance: float = 0.0,
) -> NaiveResult:
    """按输入坐标比较院方值与平台公布值。

    行的先后、列的先后全部按输入顺序处理——这正是它脆弱的原因。
    """
    left = list(left_rows)
    published = list(published_rows)
    cells: list[NaiveCell] = []
    for position in range(max(len(left), len(published))):
        left_row = left[position] if position < len(left) else None
        published_row = published[position] if position < len(published) else None
        if left_row is None or published_row is None:
            cells.append(
                NaiveCell(
                    position,
                    left_row.key if left_row else None,
                    published_row.key if published_row else None,
                    left_row.value if left_row else None,
                    published_row.value if published_row else None,
                    False,
                    "一侧没有该坐标的行，朴素基线无法配对",
                )
            )
            continue
        comparison = compare_cell(left_row.value, published_row.value, tolerance)
        cells.append(
            NaiveCell(
                position,
                left_row.key,
                published_row.key,
                comparison.left_value,
                comparison.right_value,
                comparison.is_comparable and comparison.within_tolerance,
                "按坐标比较" if comparison.within_tolerance else "坐标对齐后取值超出容差",
            )
        )
    return NaiveResult(tuple(cells))
