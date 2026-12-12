"""确定性生成 2000 格压力输入（4 个变体）。

**使用边界**：这里的数据由生成器自产，**只能**用于内核正确性、对齐鲁棒性与耗时容量
验证，**不得**用于 precision / recall / 误判率等准确率声明——那类数字只认
``tests/gold/case_judgement.jsonl`` 的人工标注样本（见 spec.md §5）。

固定 ``SEED`` 保证同一变体每次生成的格子值、行序与列序完全一致，便于复现失败。
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Iterable

from qc_metric_parity.adapters.base import MetricCellRow
from qc_metric_parity.engine.existence import ExistenceKey

SEED = 20261121
METRIC_CODE = "QC-STRESS-01"
HOSPITAL_VERSION = "hospital-stress"
PLATFORM_VERSION = "platform-stress"
PERIODS: tuple[str, ...] = tuple(f"2026-{month:02d}" for month in range(1, 11))
DEPARTMENTS: tuple[str, ...] = tuple(f"压力科室{index:02d}" for index in range(1, 26))
DIMENSIONS: tuple[str, ...] = (
    "enc_count",
    "primary_diag_cnt",
    "diag_ratio",
    "long_stay_cnt",
    "avg_stay_days",
    "transfer_in_cnt",
    "readmit_cnt",
    "death_cnt",
)
CELL_COUNT = len(PERIODS) * len(DEPARTMENTS) * len(DIMENSIONS)  # 10 × 25 × 8 = 2000

VARIANT_SHUFFLED = "shuffled_rows_cols"
VARIANT_MULTIROW = "same_key_multirow"
VARIANT_MISSING_COLUMNS = "missing_columns"
VARIANT_MISSING_ROWS = "one_side_missing_rows"
ALL_VARIANTS: tuple[str, ...] = (
    VARIANT_SHUFFLED,
    VARIANT_MULTIROW,
    VARIANT_MISSING_COLUMNS,
    VARIANT_MISSING_ROWS,
)


@dataclass(frozen=True)
class StressCase:
    """一个压力变体：三侧行 + 每格期望值 + 应拒判的键集合。"""

    variant: str
    left_rows: tuple[MetricCellRow, ...]
    right_rows: tuple[MetricCellRow, ...]
    published_rows: tuple[MetricCellRow, ...]
    expected_values: dict[ExistenceKey, float]
    expected_pending: frozenset[ExistenceKey]
    column_orders: dict[str, tuple[str, ...]]

    @property
    def cell_count(self) -> int:
        return len(self.expected_values)


def _value(rng: random.Random, period: str, dept: str, dimension: str) -> float:
    """生成一个稳定、无歧义的格值（各侧相同，便于逐格全等断言）。"""
    return float(rng.randint(1, 100000))


def _base_values() -> tuple[dict[ExistenceKey, float], random.Random]:
    rng = random.Random(SEED)
    values: dict[ExistenceKey, float] = {}
    for period in PERIODS:
        for dept in DEPARTMENTS:
            for dimension in DIMENSIONS:
                values[(METRIC_CODE, period, dept, dimension)] = _value(rng, period, dept, dimension)
    return values, rng


def _rows_for_side(
    values: dict[ExistenceKey, float],
    caliber_version: str,
    source_side: str,
    order: Iterable[str],
) -> list[MetricCellRow]:
    """按给定的维度列顺序展开一侧的行。"""
    rows: list[MetricCellRow] = []
    for dimension in order:
        for (metric, period, dept, cell_dimension), value in values.items():
            if cell_dimension != dimension:
                continue
            rows.append(
                MetricCellRow(
                    metric_code=metric,
                    caliber_version=caliber_version,
                    period=period,
                    dept=dept,
                    dimension=dimension,
                    value=value,
                    source_side=source_side,
                )
            )
    return rows


def build_case(variant: str) -> StressCase:
    """按变体生成一个 2000 格压力输入；未知变体直接报错，不静默退化。"""
    if variant not in ALL_VARIANTS:
        raise ValueError(
            f"未知压力变体 {variant!r}；可选 {list(ALL_VARIANTS)}"
        )
    values, rng = _base_values()
    base_order = DIMENSIONS
    column_orders = {
        "left": base_order,
        "right": base_order,
        "published": base_order,
    }
    left = _rows_for_side(values, HOSPITAL_VERSION, "院方口径", base_order)
    right = _rows_for_side(values, PLATFORM_VERSION, "平台口径", base_order)
    published = _rows_for_side(values, PLATFORM_VERSION, "平台公布值", base_order)
    pending: set[ExistenceKey] = set()

    if variant == VARIANT_SHUFFLED:
        # 行序与列序都打乱；期望值不变，正确内核应逐格全等。
        for name in ("left", "right", "published"):
            order = list(base_order)
            rng.shuffle(order)
            column_orders[name] = tuple(order)
        left = _rows_for_side(values, HOSPITAL_VERSION, "院方口径", column_orders["left"])
        right = _rows_for_side(values, PLATFORM_VERSION, "平台口径", column_orders["right"])
        published = _rows_for_side(values, PLATFORM_VERSION, "平台公布值", column_orders["published"])
        rng.shuffle(left)
        rng.shuffle(right)
        rng.shuffle(published)

    elif variant == VARIANT_MULTIROW:
        # 同键多行且取值冲突：必须拒判并列出候选，不静默取一行。
        candidates = rng.sample(list(values), 8)
        for key in candidates:
            metric, period, dept, dimension = key
            left.append(
                MetricCellRow(
                    metric_code=metric,
                    caliber_version=HOSPITAL_VERSION,
                    period=period,
                    dept=dept,
                    dimension=dimension,
                    value=values[key] + 1,
                    source_side="院方口径（重复候选）",
                )
            )
            pending.add(key)

    elif variant == VARIANT_MISSING_COLUMNS:
        # 公布快照缺两列：这些格直接进待判定集合，不参与逐格比较。
        dropped = ("diag_ratio", "death_cnt")
        column_orders["published"] = tuple(dim for dim in base_order if dim not in dropped)
        published = _rows_for_side(values, PLATFORM_VERSION, "平台公布值", column_orders["published"])
        pending.update(key for key in values if key[3] in dropped)

    elif variant == VARIANT_MISSING_ROWS:
        # 平台口径侧缺两个科室的全部行：单侧不可用，进待判定集合。
        missing_depts = DEPARTMENTS[:2]
        right = [
            row for row in right if row.dept not in missing_depts
        ]
        pending.update(key for key in values if key[2] in missing_depts)

    return StressCase(
        variant=variant,
        left_rows=tuple(left),
        right_rows=tuple(right),
        published_rows=tuple(published),
        expected_values=values,
        expected_pending=frozenset(pending),
        column_orders={name: tuple(order) for name, order in column_orders.items()},
    )


def build_cases() -> tuple[StressCase, ...]:
    """生成全部 4 个变体。"""
    return tuple(build_case(variant) for variant in ALL_VARIANTS)
