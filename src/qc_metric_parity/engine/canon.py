"""规范化：让「同值不同形」的两侧可比。

规范化参数**来自口径版本**（舍入位数），不吃全局 rtol/atol ——
两侧精度不同时，用一个全局阈值会把「只是舍入」误判成「算错了」。

三条语义：

* 数值按口径给定的舍入位数推小数位后取整（消除浮点尾差）
* 日期归一到同一精度
* **NULL 与空串分别定义，不互相折叠** —— 医院口径里「空串」与「未填」含义不同
"""

from __future__ import annotations

import datetime as _dt
from typing import Any

from .column_kinds import KIND_DT, KIND_NUM


def decimals_for(round_digits: int) -> int:
    """由口径的舍入位数推出规范化用的小数位数。"""
    return max(0, int(round_digits))


def numeric_value(value: Any) -> float | None:
    """把取值转成浮点数；空值与不可转的文本返回 ``None``。"""
    if value is None:
        return None
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def canonical_datetime(value: Any) -> _dt.datetime | Any:
    """把多种日期写法归一到同一精度（秒，无时区）。

    支持 ``YYYY-MM-DD`` / ``YYYY/MM/DD`` / ``YYYY-MM-DD HH:MM:SS`` /
    ISO 8601 的 ``T`` 与 ``Z`` / 带 ``+08:00`` 的时区表达；
    带时区的取值统一折算到 UTC 后去掉时区标记，避免同一时刻被当成两个值。
    解析不出来的文本原样返回，由调用方拒判，不猜测。
    """
    if isinstance(value, _dt.datetime):
        parsed = value
    elif isinstance(value, _dt.date):
        parsed = _dt.datetime(value.year, value.month, value.day)
    else:
        text = str(value).strip()
        if text.endswith(("Z", "z")):
            text = f"{text[:-1]}+00:00"
        try:
            parsed = _dt.datetime.fromisoformat(text)
        except ValueError:
            for pattern in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%Y/%m/%d", "%Y/%m/%d %H:%M:%S"):
                try:
                    parsed = _dt.datetime.strptime(text, pattern)
                    break
                except ValueError:
                    continue
            else:
                return value
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(_dt.timezone.utc).replace(tzinfo=None)
    return parsed.replace(microsecond=0)


def canonicalize(value: Any, kind: str, decimals: int) -> Any:
    """把一个取值规范化。

    ``decimals`` 来自口径版本的舍入位数；``None`` 保持 ``None``，
    空串保持空串 —— 两者不被折叠。
    """
    if value is None:
        return None
    if kind == KIND_NUM:
        number = numeric_value(value)
        if number is None:
            return value
        return round(number, decimals)
    if kind == KIND_DT:
        return canonical_datetime(value)
    if isinstance(value, str):
        return value.strip()
    return value


def canonicalize_row(
    row: dict[str, Any], kinds: dict[str, str], decimals: int
) -> dict[str, Any]:
    """规范化一行的所有列。"""
    return {name: canonicalize(value, kinds.get(name, "str"), decimals) for name, value in row.items()}
