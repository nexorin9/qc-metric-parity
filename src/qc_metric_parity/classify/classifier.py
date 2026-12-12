"""差异分类器：四类互斥且穷尽 + 不可判定。

分类结论只依赖两件**确定性事实**：

1. 平台口径跑出来的值，能不能复现平台公布值
2. 两侧口径的差异，能不能闭合「本院值 → 平台公布值」这个差距

判定阶梯：

.. code-block:: text

    键缺失 / 字段缺失 / 单侧不可用      → 不可判定（R7 · 经验推断）
    |本院值 − 平台公布值| ≤ 容差
        且差值为 0                       → 一致
        且差值非 0                       → 舍入差（R6 · 经验推断）
    |本院值 − 平台公布值| > 容差
        平台口径复现不出公布值           → 算错
        平台口径复现得出公布值，但口径差异闭合不了差距 → 算错
        平台口径复现得出公布值，且口径差异能闭合差距   → 口径合法差异（R1 / R5）

**差异 ≠ bug**：医院侧两端口径有差是常态，把合法差异错升级成整改任务代价最高，
因此「口径合法差异」这一类必须能说清「依据哪句口径、差在哪一维」。
"""

from __future__ import annotations

from dataclasses import dataclass

CLASS_CONSISTENT = "一致"
CLASS_LEGAL_DIFF = "口径合法差异"
CLASS_ROUNDING = "舍入差"
CLASS_MISCALC = "算错"
CLASS_UNDECIDABLE = "不可判定"

CLASSIFICATIONS: tuple[str, ...] = (
    CLASS_CONSISTENT,
    CLASS_LEGAL_DIFF,
    CLASS_ROUNDING,
    CLASS_MISCALC,
    CLASS_UNDECIDABLE,
)

# 规则依据（文件 + 文号 + 条款）。无官方条款的一律标「经验推断」，与硬规则分列。
RULE_REFS: dict[str, str] = {
    "R1": "R1 · 医保结算清单字段规范.md §4（国家医保局《医疗保障基金结算清单填写规范》）",
    "R2": "R2 · 医保编码规则_ICD与药品.md §5（医保发〔2019〕55 号附件）",
    "R3": "R3 · 医保编码规则_ICD与药品.md §5（字典表外置可更新）",
    "R4": "R4 · 国卫办医函〔2021〕28 号（指标须信息化收集、分析与反馈）",
    "R5": "R5 · 国卫办医函〔2021〕28 号（同一套指标由质控中心与医疗机构各自实施）",
    "R6": "R6 · 经验推断（舍入差判定，无官方条款）",
    "R7": "R7 · 经验推断（拒判条件，无官方条款）",
}

NO_RULE = "两侧一致，无需归因依据"


@dataclass(frozen=True)
class Verdict:
    """一格的分类结论。"""

    classification: str
    confidence: float
    rule_ref: str
    reason: str


def _legal_confidence(closure_error: float | None, closure_dims: list[str]) -> float:
    """口径合法差异的置信度。

    闭合得越干净、涉及的口径维度越少，置信度越高；多维共同作用时降一档。
    """
    confidence = 0.90 if closure_error is not None and closure_error == 0 else 0.75
    if len(closure_dims) > 1:
        confidence -= 0.10
    return round(max(0.40, min(0.95, confidence)), 2)


def classify_cell(
    *,
    hospital_value: float | None,
    platform_value: float | None,
    published_value: float | None,
    tolerance: float,
    undecidable_reason: str | None = None,
    closure_error: float | None = None,
    closure_dims: list[str] | None = None,
) -> Verdict:
    """给一格差异定性。

    ``closure_error`` / ``closure_dims`` 由口径消融给出：把院方口径里被切换成
    平台口径的那几个维度换过去之后，与平台公布值的残差以及涉及的维度列表。
    """
    closure_dims = closure_dims or []

    if undecidable_reason:
        return Verdict(CLASS_UNDECIDABLE, 0.0, RULE_REFS["R7"], undecidable_reason)
    if published_value is None:
        return Verdict(
            CLASS_UNDECIDABLE, 0.0, RULE_REFS["R7"], "平台侧无该格的公布值，无法判定"
        )
    if hospital_value is None:
        return Verdict(
            CLASS_UNDECIDABLE, 0.0, RULE_REFS["R7"], "本院侧无该格的取值，无法判定"
        )

    diff = hospital_value - published_value
    if abs(diff) <= tolerance:
        if diff == 0:
            return Verdict(
                CLASS_CONSISTENT,
                0.99,
                NO_RULE,
                "本院值与平台公布值一致",
            )
        return Verdict(
            CLASS_ROUNDING,
            0.90,
            RULE_REFS["R6"],
            f"差值 {diff:g} 落在舍入容差 {tolerance:g} 内，属精度差异",
        )

    if platform_value is None:
        return Verdict(
            CLASS_UNDECIDABLE,
            0.0,
            RULE_REFS["R7"],
            "平台口径侧无该格取值，无法判定差异成因",
        )

    platform_gap = platform_value - published_value
    if abs(platform_gap) > tolerance:
        return Verdict(
            CLASS_MISCALC,
            0.80,
            RULE_REFS["R5"],
            f"平台口径跑出的值与公布值相差 {platform_gap:g}（超出容差 {tolerance:g}），"
            "差异无法用口径解释",
        )

    if closure_dims and closure_error is not None and closure_error <= tolerance:
        rule = RULE_REFS["R1"] if "numerator_event_def" in closure_dims else RULE_REFS["R5"]
        return Verdict(
            CLASS_LEGAL_DIFF,
            _legal_confidence(closure_error, closure_dims),
            rule,
            "平台口径能复现公布值，差距由两侧口径差异解释",
        )

    return Verdict(
        CLASS_MISCALC,
        0.60,
        RULE_REFS["R5"],
        "平台口径能复现公布值，但两侧口径差异无法闭合该差距",
    )
