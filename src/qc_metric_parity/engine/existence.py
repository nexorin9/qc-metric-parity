"""存在性先检：先比键集并集，缺侧的格子直接进待判定集合。

参照参考实现「取两侧表名并集，缺一侧即 FAIL」的语义，本模块把检查粒度下沉到
「指标 × 期间 × 科室 × 维度」这一格：**任何一侧缺格都不进入逐格比较**，
也不静默取最近邻填充。

跨口径配对键**不含口径版本**：院方与平台本来就是两套口径版本，版本号不同是常态；
同一侧内部的四元组绑定与歧义拒绝仍由 ``engine/keys.py`` 负责。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence

from ..adapters.base import MetricCellRow

SIDE_LEFT = "院方口径"
SIDE_RIGHT = "平台口径"
SIDE_PUBLISHED = "平台公布值"
SIDE_NAMES: tuple[str, ...] = (SIDE_LEFT, SIDE_RIGHT, SIDE_PUBLISHED)

ExistenceKey = tuple[str, str, str, str]


def existence_key(row: MetricCellRow) -> ExistenceKey:
    """跨口径的存在性配对键：指标编号 × 统计期间 × 科室 × 维度。"""
    return (row.metric_code, row.period, row.dept, row.dimension)


@dataclass(frozen=True)
class ExistenceIssue:
    """一个格子的存在性问题：缺侧或同侧歧义。"""

    key: ExistenceKey
    kind: str
    sides: tuple[str, ...]
    candidates: tuple[dict[str, object], ...] = ()

    @property
    def code(self) -> str:
        """可观测错误码：失败不靠人肉读文本定位。"""
        return "E_ENGINE_MISSING_KEY" if self.kind == "missing" else "E_ENGINE_AMBIGUOUS_KEY"

    @property
    def hint(self) -> str:
        if self.kind == "missing":
            return "请补齐缺失一侧的该格，或人工确认后将其判为不可判定"
        return "请由质控科主管逐条裁决候选行，内核不静默择一"

    @property
    def reason(self) -> str:
        if self.kind == "missing":
            return (
                f"[{self.code}] 实体键缺失：{'/'.join(self.sides)}无该格（{_key_text(self.key)}），"
                f"不取最近邻替代，进入待判定集合（{self.hint}）"
            )
        return (
            f"[{self.code}] 实体键歧义：{'/'.join(self.sides)}同键多行且取值冲突"
            f"（{_key_text(self.key)}），已列出候选待人工裁决（{self.hint}）"
        )


@dataclass(frozen=True)
class ExistenceReport:
    """一次三侧存在性先检的结论。"""

    union: tuple[ExistenceKey, ...]
    present: dict[str, frozenset[ExistenceKey]]
    issues: tuple[ExistenceIssue, ...]

    @property
    def pending(self) -> frozenset[ExistenceKey]:
        """缺侧或歧义的格子集合：这些格子不参与逐格比较。"""
        return frozenset(issue.key for issue in self.issues)

    @property
    def ok(self) -> bool:
        return not self.issues

    def issue_for(self, key: ExistenceKey) -> ExistenceIssue | None:
        return next((issue for issue in self.issues if issue.key == key), None)

    def refusal_reason(self, key: ExistenceKey) -> str | None:
        """给一个格子取拒判原因；存在性问题不存在时返回 ``None``。"""
        issue = self.issue_for(key)
        return issue.reason if issue else None


def _key_text(key: ExistenceKey) -> str:
    metric, period, dept, dimension = key
    return f"{metric}×{period}×{dept}×{dimension}"


def _index_by_side(rows: Iterable[MetricCellRow]) -> dict[ExistenceKey, list[MetricCellRow]]:
    """按跨口径键分组，保留输入行号以便歧义时列出候选。"""
    grouped: dict[ExistenceKey, list[MetricCellRow]] = {}
    for row in rows:
        grouped.setdefault(existence_key(row), []).append(row)
    return grouped


def _ambiguous_candidates(rows: Sequence[MetricCellRow]) -> tuple[dict[str, object], ...]:
    """列出互相冲突的候选行（同一维度不同取值），不任取一行。"""
    by_dimension: dict[str, set[object]] = {}
    for row in rows:
        by_dimension.setdefault(row.dimension, set()).add(row.value)
    ambiguous_dims = {dim for dim, values in by_dimension.items() if len(values) > 1}
    return tuple(
        {
            "dimension": row.dimension,
            "value": row.value,
            "source_side": row.source_side,
            "row_index": index,
        }
        for index, row in enumerate(rows)
        if row.dimension in ambiguous_dims
    )


def existence_check(
    left_rows: Iterable[MetricCellRow],
    right_rows: Iterable[MetricCellRow],
    published_rows: Iterable[MetricCellRow],
) -> ExistenceReport:
    """比对三侧键集并集，产出缺侧/歧义的待判定集合。

    输入行的先后顺序与列（维度）顺序都不影响结论：一切按配对键归位。
    """
    grouped = {
        SIDE_LEFT: _index_by_side(left_rows),
        SIDE_RIGHT: _index_by_side(right_rows),
        SIDE_PUBLISHED: _index_by_side(published_rows),
    }
    present = {side: frozenset(rows) for side, rows in grouped.items()}
    union = sorted(set().union(*present.values()))

    issues: list[ExistenceIssue] = []
    for key in union:
        missing_sides = tuple(side for side in SIDE_NAMES if key not in present[side])
        if missing_sides:
            issues.append(ExistenceIssue(key, "missing", missing_sides))
        for side in SIDE_NAMES:
            candidates = _ambiguous_candidates(grouped[side].get(key, ()))
            if candidates:
                issues.append(ExistenceIssue(key, "ambiguous", (side,), candidates))
                break
    return ExistenceReport(tuple(union), present, tuple(issues))
