"""逐列联合分类：数值 / 日期 / 字符串。

**联合**分类是关键：只有两侧同一列都判为数值时，这列才按数值比较；
否则退回字符串比较，避免一侧是数值、另一侧是文本时被当成「差很多」。

数值优先于日期试判 —— 否则整数型编码（"I10" 之外的纯数字 ID）会被误判成日期。
"""

from __future__ import annotations

import datetime as _dt
from typing import Sequence

KIND_NUM = "num"
KIND_DT = "dt"
KIND_STR = "str"


def is_datetime_like(value: object) -> bool:
    if isinstance(value, (_dt.datetime, _dt.date)):
        return True
    return hasattr(value, "tzinfo")


def as_numeric(values: Sequence[object]) -> bool:
    """该列是否可整体转成数值（空值不算失败）。"""
    saw_value = False
    for value in values:
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        saw_value = True
        if isinstance(value, bool):
            return False
        if isinstance(value, (int, float)):
            continue
        try:
            float(str(value).strip())
        except (TypeError, ValueError):
            return False
    return saw_value


def as_datetime(values: Sequence[object]) -> bool:
    """该列是否可整体解析成日期。"""
    saw_value = False
    for value in values:
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        saw_value = True
        if is_datetime_like(value):
            continue
        text = str(value).strip()
        for pattern in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y/%m/%d"):
            try:
                _dt.datetime.strptime(text, pattern)
                break
            except ValueError:
                continue
        else:
            return False
    return saw_value


def classify_column(values: Sequence[object]) -> str:
    """单侧列分类。"""
    if as_numeric(values):
        return KIND_NUM
    if as_datetime(values):
        return KIND_DT
    return KIND_STR


def classify_columns(sides: dict[str, Sequence[object]]) -> dict[str, str]:
    """联合分类：把多侧（院方口径 / 平台口径）的同一列合成一个类型判断。

    只要有一侧不是数值，该列就整体按字符串处理 —— 宁可保守，也不要拿错误类型做容差比较。
    """
    names: list[str] = []
    for values in sides.values():
        for name in values:
            if name not in names:
                names.append(name)

    kinds: dict[str, str] = {}
    for name in names:
        column_sides = [values[name] for values in sides.values() if name in values]
        if column_sides and all(as_numeric(values) for values in column_sides):
            kinds[name] = KIND_NUM
        elif column_sides and all(as_datetime(values) for values in column_sides):
            kinds[name] = KIND_DT
        else:
            kinds[name] = KIND_STR
    return kinds
