"""T9 实体键四元组绑定：缺键拒判、同键多行歧义、两侧列序不同。"""

from __future__ import annotations

from qc_metric_parity.adapters.base import MetricCellRow
from qc_metric_parity.engine.keys import (
    STATUS_AMBIGUOUS,
    STATUS_MISSING,
    STATUS_OK,
    KeyIndex,
    build_rows,
    key_of,
)

KEY = ("QC-001", "hospital-2026", "2026-09", "呼吸内科")


def _row(dimension: str, value: float | None, side: str = "院方口径") -> MetricCellRow:
    """构造一个指标格。"""
    metric, version, period, dept = KEY
    return MetricCellRow(metric, version, period, dept, dimension, value, side)


def test_missing_key_refuses_instead_of_nearest_neighbor() -> None:
    """缺键必须拒判，不能静默取其他键的行补上。"""
    index = KeyIndex([_row("enc_count", 10)])
    resolution = index.resolve(("QC-001", "hospital-2026", "2026-09", "心内科"))
    assert resolution.status == STATUS_MISSING
    assert resolution.is_resolved is False
    assert resolution.values == {}
    assert resolution.candidates == []
    assert "不取最近邻" in resolution.reason


def test_same_key_multirow_returns_candidates_not_silent_pick() -> None:
    """同键同维度多个不同取值 → 歧义拒绝，并列出全部候选行。"""
    index = KeyIndex(
        [
            _row("enc_count", 10),
            _row("enc_count", 12, "院方口径（重复行）"),
            _row("diag_ratio", 0.5),
        ]
    )
    resolution = index.resolve(KEY)
    assert resolution.status == STATUS_AMBIGUOUS
    assert resolution.is_resolved is False
    values = [candidate["value"] for candidate in resolution.candidates]
    assert set(values) == {10, 12}, "候选必须逐条列出，不得只留一行"
    assert len(resolution.candidates) == 2
    assert "人工裁决" in resolution.reason


def test_identical_duplicate_rows_are_not_ambiguous() -> None:
    """同一格重复导出且取值相同，不构成口径歧义。"""
    index = KeyIndex([_row("enc_count", 10), _row("enc_count", 10)])
    resolution = index.resolve(KEY)
    assert resolution.status == STATUS_OK
    assert resolution.is_resolved is True
    assert resolution.candidates == []


def test_two_sides_column_order_difference_is_invariant() -> None:
    """两侧同一实体的维度列顺序不同，解析结果按维度名归位后逐格相等。"""
    values_left = {"enc_count": 10, "diag_ratio": 0.5, "death_cnt": 1}
    values_right = {"death_cnt": 1, "enc_count": 10, "diag_ratio": 0.5}
    left = KeyIndex(build_rows(*KEY, values_left, "院方口径"))
    right = KeyIndex(build_rows(*KEY, values_right, "平台口径"))

    assert list(values_left) != list(values_right)
    assert key_of(build_rows(*KEY, values_left, "院方口径")[0]) == KEY
    assert left.resolve(KEY).values == right.resolve(KEY).values
    assert left.resolve(KEY).status == right.resolve(KEY).status == STATUS_OK
