"""全列排序对齐：容忍两侧行序与列序不同。

两侧取数的行序与列序几乎不会一致。对齐必须按**实体键 + 维度**排序，而不是按坐标 ——
按坐标比正是朴素基线实现会漏判的地方（行序一打乱，结论就整片错位）。

**配对键不含口径版本**：院方口径与平台口径本来就是两版口径，
把口径版本算进配对键会让两侧永远配不上（同一家科室在两侧的口径版本号本来就不同）。
口径版本在**每一侧内部**仍然参与实体键绑定与歧义拒绝（见 ``engine/keys.py``），
两侧内部的「同一个键对上了两个值」照样会被拒判。

配不上的键（仅一侧存在）进入待判定集合，**不参与逐格比较**。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from ..adapters.base import MetricCellRow

STATUS_PAIRED = "paired"
STATUS_LEFT_ONLY = "left_only"
STATUS_RIGHT_ONLY = "right_only"

MatchKey = tuple[str, str, str, str]


@dataclass(frozen=True)
class AlignedCell:
    """一对对齐后的格。"""

    key: tuple[str, str, str, str]
    dimension: str
    left_value: float | None
    right_value: float | None
    status: str


def match_key(row: MetricCellRow) -> MatchKey:
    """跨口径的配对键：指标编号 × 统计期间 × 科室 × 维度。"""
    return (row.metric_code, row.period, row.dept, row.dimension)


def align(
    left_rows: Iterable[MetricCellRow], right_rows: Iterable[MetricCellRow]
) -> list[AlignedCell]:
    """把左右两侧按配对键稳定排序后配对。

    ``key`` 取左侧（院方口径）的完整实体键，便于回指到本院这一侧的行。
    """
    left_index: dict[MatchKey, MetricCellRow] = {}
    for row in sorted(left_rows, key=lambda item: (match_key(item), item.caliber_version)):
        left_index[match_key(row)] = row
    right_index: dict[MatchKey, MetricCellRow] = {}
    for row in sorted(right_rows, key=lambda item: (match_key(item), item.caliber_version)):
        right_index[match_key(row)] = row

    aligned: list[AlignedCell] = []
    for composite in sorted(set(left_index) | set(right_index)):
        left = left_index.get(composite)
        right = right_index.get(composite)
        if left is not None and right is not None:
            status = STATUS_PAIRED
        elif left is not None:
            status = STATUS_LEFT_ONLY
        else:
            status = STATUS_RIGHT_ONLY
        metric_code, period, dept, dimension = composite
        aligned.append(
            AlignedCell(
                key=(metric_code, left.caliber_version if left else right.caliber_version, period, dept),
                dimension=dimension,
                left_value=left.value if left is not None else None,
                right_value=right.value if right is not None else None,
                status=status,
            )
        )
    return aligned
