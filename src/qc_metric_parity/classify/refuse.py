"""R7 拒判条件（经验推断，单列，不与硬规则混用）。

四类拒判：实体键缺失 / 同键歧义 / 字段缺失 / 口径维度不可映射 / 单侧不可用。
另有「两侧未配对」这一类——它是存在性先检的落地结果，同样不产出差异结论。

本模块只产出**拒判原因字符串与结论对象**，不修改 ``classifier.py`` 的既有判定阶梯；
调用方把原因传给 ``classify_cell(undecidable_reason=...)`` 即可。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Mapping

from .classifier import CLASS_UNDECIDABLE, Verdict

RULE_ID = "R7"
RULE_BASIS = "经验推断（工程规则，无官方条款）"
RULE_REF = "R7 · 经验推断（拒判条件，无官方条款）"

# 优先级从高到低：键的问题先于字段的问题，单侧不可用最后。
_REASON_ORDER: tuple[str, ...] = (
    "missing_key",
    "ambiguous_key",
    "missing_field",
    "unmapped_dimension",
    "one_side_unavailable",
    "unpaired_key",
)

_REASON_TEMPLATES: dict[str, str] = {
    "missing_key": "实体键缺失：{detail}，不取最近邻替代，判不可判定",
    "ambiguous_key": "实体键歧义：同键多行，已列出候选待人工裁决：{detail}",
    "missing_field": "字段缺失：{detail}，该指标标「口径不可解析」，不产出差异结论",
    "unmapped_dimension": "口径维度不可映射到固定标签集：{detail}，需人工确认映射后再判",
    "one_side_unavailable": "单侧不可用：{detail}，保留另一侧并标「单侧不可用」",
    "unpaired_key": "两侧未配对该格：{detail}，不参与逐格比较",
}


def _format_detail(value: object) -> str:
    """把各种形态的问题描述压成一行可读文本。"""
    if value is True:
        return "（未提供细节）"
    if isinstance(value, str):
        return value.strip() or "（未提供细节）"
    if isinstance(value, Mapping):
        return "、".join(f"{key}={item}" for key, item in value.items())
    if isinstance(value, Iterable):
        return "、".join(_format_detail(item) for item in value)
    return str(value)


def refusal_reason(
    *,
    missing_key: object | None = None,
    ambiguous_key: object | None = None,
    missing_field: object | None = None,
    unmapped_dimension: object | None = None,
    one_side_unavailable: object | None = None,
    unpaired_key: object | None = None,
) -> str | None:
    """按固定优先级返回第一条拒判原因；没有任何问题时返回 ``None``。

    每个参数可以是 ``True`` / 字符串 / 候选映射 / 可迭代对象：
    歧义场景传入候选列表时，候选会逐条出现在原因里，绝不静默择一。
    """
    supplied = {
        "missing_key": missing_key,
        "ambiguous_key": ambiguous_key,
        "missing_field": missing_field,
        "unmapped_dimension": unmapped_dimension,
        "one_side_unavailable": one_side_unavailable,
        "unpaired_key": unpaired_key,
    }
    for name in _REASON_ORDER:
        value = supplied[name]
        if value is None or value is False:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        if isinstance(value, (list, tuple)) and not value:
            continue
        return _REASON_TEMPLATES[name].format(detail=_format_detail(value))
    return None


@dataclass(frozen=True)
class Refusal:
    """一个拒判结论：不可判定 + R7 依据 + 可读原因。"""

    reason: str
    rule_ref: str = RULE_REF
    rule_basis: str = RULE_BASIS

    def to_verdict(self) -> Verdict:
        """转成分类器同型的结论，便于写进差异矩阵。"""
        return Verdict(CLASS_UNDECIDABLE, 0.0, self.rule_ref, self.reason)


def refusal_verdict(reason: str | None) -> Verdict | None:
    """有拒判原因则产出 R7 结论；没有则返回 ``None``。"""
    if not reason:
        return None
    return Refusal(reason).to_verdict()
