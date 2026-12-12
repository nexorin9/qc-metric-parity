"""实体键四元组绑定与歧义拒绝。

唯一实体键 = **指标编号 × 口径版本 × 统计期间 × 科室**。

三条硬规则：

* 两侧缺键 → 判「不可判定」，**不静默取最近邻**
* 同键同维度出现多个不同取值 → **歧义拒绝**，并列候选行交人工裁决
* 歧义与缺键都**不产出差异结论** —— 差异结论只在两侧键都唯一确定时才成立
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence

from ..adapters.base import MetricCellRow

STATUS_OK = "ok"
STATUS_MISSING = "missing"
STATUS_AMBIGUOUS = "ambiguous"

EntityKey = tuple[str, str, str, str]


@dataclass(frozen=True)
class KeyResolution:
    """一次实体键解析的结果。"""

    key: EntityKey
    status: str
    values: dict[str, float | None]
    candidates: list[dict[str, object]]

    @property
    def is_resolved(self) -> bool:
        return self.status == STATUS_OK

    @property
    def reason(self) -> str:
        if self.status == STATUS_MISSING:
            return "实体键缺失：该格在某一侧不存在，不取最近邻替代"
        if self.status == STATUS_AMBIGUOUS:
            return "实体键歧义：同键存在多个取值，已列出候选待人工裁决"
        return ""


def key_of(row: MetricCellRow) -> EntityKey:
    return (row.metric_code, row.caliber_version, row.period, row.dept)


class KeyIndex:
    """按实体键索引一侧的指标格。"""

    def __init__(self, rows: Iterable[MetricCellRow]) -> None:
        self._by_key: dict[EntityKey, list[MetricCellRow]] = {}
        for row in rows:
            self._by_key.setdefault(row.key, []).append(row)

    def keys(self) -> list[EntityKey]:
        return sorted(self._by_key)

    def resolve(self, key: EntityKey) -> KeyResolution:
        """解析一个实体键。

        同一维度出现多个**不同**取值即判歧义；取值完全相同的多行不算歧义
        （同一格的重复导出不构成口径歧义）。
        """
        rows = self._by_key.get(key)
        if not rows:
            return KeyResolution(key=key, status=STATUS_MISSING, values={}, candidates=[])

        values: dict[str, float | None] = {}
        ambiguous_dims: list[str] = []
        for row in rows:
            if row.dimension in values and values[row.dimension] != row.value:
                ambiguous_dims.append(row.dimension)
            values[row.dimension] = row.value

        if ambiguous_dims:
            candidates = [
                {
                    "dimension": row.dimension,
                    "value": row.value,
                    "source_side": row.source_side,
                }
                for row in rows
                if row.dimension in ambiguous_dims
            ]
            return KeyResolution(
                key=key, status=STATUS_AMBIGUOUS, values=values, candidates=candidates
            )

        return KeyResolution(key=key, status=STATUS_OK, values=values, candidates=[])


def build_rows(
    metric_code: str,
    caliber_version: str,
    period: str,
    dept: str,
    values: dict[str, float | None],
    source_side: str,
) -> Sequence[MetricCellRow]:
    """把一个实体的各维度取值展开成内部结构行。"""
    return [
        MetricCellRow(
            metric_code=metric_code,
            caliber_version=caliber_version,
            period=period,
            dept=dept,
            dimension=dimension,
            value=value,
            source_side=source_side,
        )
        for dimension, value in values.items()
    ]
