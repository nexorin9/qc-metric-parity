"""T9 存在性先检：键集并集比对，缺侧格子进待判定集合。"""

from __future__ import annotations

import random

from qc_metric_parity.adapters.base import MetricCellRow
from qc_metric_parity.engine.existence import existence_check, existence_key


def _row(dept: str, dimension: str, value: float, side: str, version: str) -> MetricCellRow:
    """构造一个三侧之一的行。"""
    return MetricCellRow("QC-001", version, "2026-09", dept, dimension, value, side)


def _sides() -> tuple[list[MetricCellRow], list[MetricCellRow], list[MetricCellRow]]:
    """两侧各两科室三维度，公布侧同形。"""
    left = [_row(dept, dim, 1, "院方口径", "hv") for dept in ("A", "B") for dim in ("d1", "d2", "d3")]
    right = [_row(dept, dim, 1, "平台口径", "pv") for dept in ("A", "B") for dim in ("d1", "d2", "d3")]
    published = [_row(dept, dim, 1, "平台公布值", "pv") for dept in ("A", "B") for dim in ("d1", "d2", "d3")]
    return left, right, published


def test_missing_key_goes_to_pending_and_refuses() -> None:
    """一侧缺键 → 待判定集合含该键，拒判原因说明不取最近邻。"""
    left, right, published = _sides()
    right = [row for row in right if not (row.dept == "B" and row.dimension == "d2")]
    published = [row for row in published if not (row.dept == "B" and row.dimension == "d2")]

    report = existence_check(left, right, published)
    key = ("QC-001", "2026-09", "B", "d2")
    assert key in report.pending
    assert report.ok is False
    issue = report.issue_for(key)
    assert issue is not None and issue.kind == "missing"
    assert "平台口径" in issue.sides
    assert issue.code == "E_ENGINE_MISSING_KEY" and issue.hint
    assert "不取最近邻" in report.refusal_reason(key)


def test_union_of_three_sides_is_reported() -> None:
    """并集包含仅一侧出现的键，而不是取交集后静默丢弃。"""
    left, right, published = _sides()
    left.append(_row("C", "d1", 9, "院方口径", "hv"))
    report = existence_check(left, right, published)
    assert ("QC-001", "2026-09", "C", "d1") in report.union
    assert ("QC-001", "2026-09", "C", "d1") in report.pending


def test_ambiguous_key_lists_candidates() -> None:
    """同键多行冲突 → 歧义问题携带候选列表，不静默取一行。"""
    left, right, published = _sides()
    left.append(_row("A", "d1", 99, "院方口径（重复行）", "hv"))
    report = existence_check(left, right, published)
    key = ("QC-001", "2026-09", "A", "d1")
    issue = report.issue_for(key)
    assert issue is not None and issue.kind == "ambiguous"
    assert {candidate["value"] for candidate in issue.candidates} == {1, 99}
    assert issue.code == "E_ENGINE_AMBIGUOUS_KEY" and issue.hint
    assert "人工裁决" in report.refusal_reason(key)


def test_row_and_dimension_order_do_not_change_existence_result() -> None:
    """打乱行序与维度列序，存在性结论逐项不变。"""
    left, right, published = _sides()
    report = existence_check(left, right, published)
    rng = random.Random(7)
    for rows in (left, right, published):
        rng.shuffle(rows)
    shuffled = existence_check(left, right, published)
    assert shuffled.union == report.union
    assert shuffled.pending == report.pending
    assert [issue.reason for issue in shuffled.issues] == [issue.reason for issue in report.issues]
    assert {existence_key(row) for row in left} == set(report.present["院方口径"])
