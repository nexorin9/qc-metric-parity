"""口径维度固定标签集（7 维，封闭）。

一条口径向量只能有这 7 个键，且每个键都必须有值；域外取值一律报错拒绝执行，
**不做「就近归类」** —— 静默修正会让口径依据失真，归因就指不回原文了。

7 维含义（与口径说明文档的小节一一对应）：

===================  ========================================================
键                    含义
===================  ========================================================
subject              统计主体：哪些病例算在内
numerator_event_def  分子事件定义：哪条诊断 / 哪类事件计入分子
denominator_window   分母窗口：时间窗口与门槛
exclude_rule         排除规则：哪些病例被排除
round_digits         舍入位数：比率与人数的上报精度
catalog_version      目录版本：编码目录与章节范围
data_source          数据源限定：取数来源与范围
===================  ========================================================
"""

from __future__ import annotations

from ..common.errors import CaliberError

DIMENSION_KEYS: tuple[str, ...] = (
    "subject",
    "numerator_event_def",
    "denominator_window",
    "exclude_rule",
    "round_digits",
    "catalog_version",
    "data_source",
)

DIMENSION_LABELS: dict[str, str] = {
    "subject": "统计主体",
    "numerator_event_def": "分子事件定义",
    "denominator_window": "分母窗口",
    "exclude_rule": "排除规则",
    "round_digits": "舍入位数",
    "catalog_version": "目录版本",
    "data_source": "数据源限定",
}

LABEL_TO_KEY: dict[str, str] = {label: key for key, label in DIMENSION_LABELS.items()}


def label_of(key: str) -> str:
    """返回维度键的中文标签；未知键返回键本身（便于排查，不静默吞掉）。"""
    return DIMENSION_LABELS.get(key, key)


def validate_vector(vector: dict[str, str], context: str = "口径向量") -> None:
    """校验一条口径向量：键必须落在 7 维标签集内，且不得缺项。

    机制沿用参考实现的「映射表解析 + 非法项直接报错」做法：
    解析阶段就把非法项挑出来，而不是等到执行时才炸。
    """
    if not isinstance(vector, dict):
        raise CaliberError(f"{context} 必须是键值对", code="E_CALIBER_UNKNOWN_DIMENSION")

    unknown = sorted(set(vector) - set(DIMENSION_KEYS))
    if unknown:
        raise CaliberError(
            f"{context} 含标签集外的维度键 {unknown}；允许的维度为 {list(DIMENSION_KEYS)}",
            code="E_CALIBER_UNKNOWN_DIMENSION",
            hint="口径维度是封闭的 7 维；请改正维度键，或先扩充标签集定义",
        )

    missing = [key for key in DIMENSION_KEYS if key not in vector]
    if missing:
        raise CaliberError(
            f"{context} 缺维度 {missing}；口径向量必须覆盖全部 7 维",
            code="E_CALIBER_MISSING_VALUE",
            hint="缺项会让该维度的口径无法比较，请补齐或显式给出取值",
        )

    for key, value in vector.items():
        if value is None or str(value).strip() == "":
            raise CaliberError(
                f"{context} 的维度「{label_of(key)}」取值为空",
                code="E_CALIBER_MISSING_VALUE",
                hint="空口径无法比较，请给出明确取值",
            )


def round_digits_of(vector: dict[str, str]) -> int:
    """从口径向量取舍入位数（用于规范化与容差计算）。"""
    raw = vector.get("round_digits", "0")
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError) as exc:
        raise CaliberError(
            f"舍入位数取值 {raw!r} 不是整数",
            code="E_CALIBER_UNKNOWN_DIMENSION",
            hint="舍入位数必须是整数（如 0 / 1 / 2）",
        ) from exc


def differing_dimensions(
    hospital_vector: dict[str, str], platform_vector: dict[str, str]
) -> list[str]:
    """列出两套口径取值不同的维度（按标签集固定顺序，便于结果可复现）。"""
    return [key for key in DIMENSION_KEYS if hospital_vector.get(key) != platform_vector.get(key)]
