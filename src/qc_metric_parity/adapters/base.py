"""统一内部结构与适配器协议。

所有取数形态（数据库只读视图 / 文件投递 / 正式接口 / 本机靶场）产出的东西，
一律收敛成 ``MetricCellRow``：一行 = 一个「指标 × 口径版本 × 期间 × 科室 × 维度」格。

收敛成统一结构的目的只有一个：让**口径差异**与**取数噪声**分得开。
两侧取数形态若产出结构不同的行，对拍出来的差异就分不清是口径不同还是取数没取全。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, Sequence, runtime_checkable


@dataclass(frozen=True)
class MetricCellRow:
    """一个指标格。

    ``value`` 为 ``None`` 表示该侧确实没有这个格（缺列 / 缺行），
    **不表示值为 0** —— 这两件事在口径对拍里含义完全不同。
    """

    metric_code: str
    caliber_version: str
    period: str
    dept: str
    dimension: str
    value: float | None
    source_side: str

    @property
    def key(self) -> tuple[str, str, str, str]:
        """实体键四元组：指标编号 × 口径版本 × 统计期间 × 科室。"""
        return (self.metric_code, self.caliber_version, self.period, self.dept)


@runtime_checkable
class MetricAdapter(Protocol):
    """取数适配器协议。

    成功返回统一内部结构；失败抛分类异常，**绝不返回半截数据**。
    """

    name: str

    def fetch(self) -> Sequence[MetricCellRow]:  # pragma: no cover - 协议声明
        ...
