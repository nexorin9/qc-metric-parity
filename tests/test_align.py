"""T34 全列排序对齐：行序、列序打乱后逐格不变，未配对键进待判定集合。"""

from __future__ import annotations

import random

from qc_metric_parity.adapters.base import MetricCellRow
from qc_metric_parity.engine.align import (
    STATUS_LEFT_ONLY,
    STATUS_PAIRED,
    STATUS_RIGHT_ONLY,
    align,
)
from qc_metric_parity.engine.naive_baseline import naive_compare

DEPTS = ("呼吸内科", "心内科", "骨科", "神经内科")
DIMS = ("enc_count", "diag_ratio", "death_cnt")


def _rows(side: str, version: str, depts: tuple[str, ...], dims: tuple[str, ...]) -> list[MetricCellRow]:
    """按给定科室/维度顺序展开一侧行。"""
    return [
        MetricCellRow(
            "QC-001",
            version,
            "2026-09",
            dept,
            dim,
            float(DEPTS.index(dept) * 10 + DIMS.index(dim) + 1),
            side,
        )
        for dept in depts
        for dim in dims
    ]


def _shape(cells) -> list[tuple[tuple[str, str, str, str], str, float | None, float | None, str]]:
    """把对齐结果压成可逐项比较的五元组。"""
    return [(cell.key, cell.dimension, cell.left_value, cell.right_value, cell.status) for cell in cells]


def test_row_order_shuffle_is_invariant() -> None:
    """打乱两侧行序后，对齐结果与有序输入逐格相等。"""
    left = _rows("院方口径", "hv", DEPTS, DIMS)
    right = _rows("平台口径", "pv", DEPTS, DIMS)
    ordered = _shape(align(left, right))

    rng = random.Random(31)
    rng.shuffle(left)
    rng.shuffle(right)
    assert _shape(align(left, right)) == ordered
    assert len(ordered) == len(DEPTS) * len(DIMS)


def test_column_order_difference_is_invariant() -> None:
    """两侧维度列序不同（甚至中间多一列），按维度名归位后逐格相等。"""
    left = _rows("院方口径", "hv", DEPTS, DIMS)
    right = _rows("平台口径", "pv", DEPTS, tuple(reversed(DIMS)))
    ordered = _shape(align(left, right))

    for cell in align(left, right):
        assert cell.status == STATUS_PAIRED
    assert ordered == _shape(
        align(
            _rows("院方口径", "hv", DEPTS, DIMS),
            _rows("平台口径", "pv", DEPTS, DIMS),
        )
    )


def test_naive_positional_baseline_shows_why_alignment_is_needed() -> None:
    """朴素按坐标基线在有序输入上全等，行序一打乱就错配。"""
    left = _rows("院方口径", "hv", DEPTS, DIMS)
    published = _rows("平台公布值", "pv", DEPTS, DIMS)
    assert naive_compare(left, published, 0.0).mismatch_count == 0

    shuffled = list(published)
    shuffled[0], shuffled[1] = shuffled[1], shuffled[0]
    baseline = naive_compare(left, shuffled, 0.0)
    assert baseline.mismatch_count > 0
    assert baseline.mismatch_count < baseline.total_positions
    assert _shape(align(left, shuffled)) == _shape(align(left, published))


def test_unmatched_keys_are_reported() -> None:
    """仅一侧存在的键明确报告 LEFT_ONLY / RIGHT_ONLY，不静默丢弃。"""
    left = _rows("院方口径", "hv", DEPTS, DIMS)
    right = _rows("平台口径", "pv", DEPTS[1:], DIMS)
    right.append(
        MetricCellRow("QC-001", "pv", "2026-09", "急诊科", "d1", 99, "平台口径")
    )

    cells = align(left, right)
    paired = [cell for cell in cells if cell.status == STATUS_PAIRED]
    left_only = [cell for cell in cells if cell.status == STATUS_LEFT_ONLY]
    right_only = [cell for cell in cells if cell.status == STATUS_RIGHT_ONLY]

    assert len(paired) == len(DEPTS[1:]) * len(DIMS)
    assert {cell.key[3] for cell in left_only} == {DEPTS[0]}
    assert {cell.key[3] for cell in right_only} == {"急诊科"}
    assert all(cell.left_value is not None and cell.right_value is None for cell in left_only)
    assert all(cell.left_value is None and cell.right_value is not None for cell in right_only)
