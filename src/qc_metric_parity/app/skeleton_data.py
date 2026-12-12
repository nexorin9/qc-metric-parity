"""骨架阶段的固定示例数据。

**内存里的常量**：不读盘、不接业务逻辑。这一条任务只负责把界面骨架立起来，
让后续每个功能任务都有容器可填；真实数据接线在「桌面壳接线」任务完成。

示例数据按产品的真实形状构造（5 个科室 × 6 个指标维度 = 30 格），
分类分布与真实竖切一致：口径合法差异 13 / 一致 9 / 不可判定 6 / 舍入差 1 / 算错 1。

口径引句与字符偏移取自 ``tests/samples/caliber_note.txt``（脱敏样例），
偏移是**原文的字符位置**，与 ``ingest.sectioner`` 的偏移语义一致（解码后字符位置）。
"""

from __future__ import annotations

from typing import List, Sequence, Tuple

from ..caliber.dimensions import DIMENSION_LABELS
from ..classify.attribution import AttributionEvidence
from ..classify.classifier import (
    CLASS_CONSISTENT,
    CLASS_LEGAL_DIFF,
    CLASS_MISCALC,
    CLASS_ROUNDING,
    CLASS_UNDECIDABLE,
    NO_RULE,
    RULE_REFS,
    Verdict,
)
from ..engine.diff_matrix import DiffRow

__all__ = ["skeleton_rows", "METRIC_CODE", "METRIC_NAME", "CALIBER_VERSION", "PERIOD"]

METRIC_CODE = "QC-MR-DIAG-01"
METRIC_NAME = "出院病人主诊断构成指标"
CALIBER_VERSION = "hospital-2026.09 / platform-2026.09"
PERIOD = "2026-09"

#: 口径说明原文里的六句（偏移为字符位置，可逐字切片命中）
QUOTE_SUBJECT = "本期统计范围为全部出院病例，含门诊转住院与外院转入病例，按出院日期归属统计期间"
QUOTE_NUMERATOR = (
    "主诊断按住院诊疗过程选择，即以住院期间首个明确诊断计入分子，不采用病案首页按病情最复杂"
    "或资源消耗最多确定的主要诊断，两者可以不同"
)
QUOTE_DENOMINATOR = "住院日门槛以入院满七日为准，统计期内住院日不足七日的病例不计入超期住院例数"
QUOTE_EXCLUDE = "待补充诊断的病例予以排除，不计入出院人次与相关比率"
QUOTE_ROUND = "比率类指标保留两位小数，人数类指标按整数上报"
QUOTE_CATALOG = "编码校验的第一层是结构校验，第二层是字典映射校验，第三层是业务校验"

OFFSET_SUBJECT = 125
OFFSET_NUMERATOR = 176
OFFSET_DENOMINATOR = 305
OFFSET_EXCLUDE = 352
OFFSET_ROUND = 387
OFFSET_CATALOG = 419

#: 指标的六个维度（与 tests/samples/metric_one.json 的 dimensions 对齐）
METRIC_DIMENSIONS: Tuple[Tuple[str, str], ...] = (
    ("出院人次", "enc_count"),
    ("主诊断命中例数", "primary_diag_cnt"),
    ("主诊断占比", "diag_ratio"),
    ("超期住院例数", "long_stay_cnt"),
    ("平均住院日", "avg_stay_days"),
    ("转入病例数", "transfer_in_cnt"),
)

#: 样本行：(科室, 维度名, 本院值, 平台口径值, 平台公布值, 分类, 说明, 口径维度, 引句, 偏移)
_SAMPLE: Tuple[Tuple[str, str, float | None, float | None, float | None, str, str, str, str, int], ...] = (
    # —— 心血管内科 ——
    ("心血管内科", "出院人次", 1240.0, 1206.0, 1206.0, CLASS_LEGAL_DIFF,
     "本院未排除待补充诊断病例，平台口径排除", "exclude_rule", QUOTE_EXCLUDE, OFFSET_EXCLUDE),
    ("心血管内科", "主诊断命中例数", 1180.0, 1104.0, 1104.0, CLASS_LEGAL_DIFF,
     "主诊断选择依据不同：院方取首页主诊断，平台取住院首诊", "numerator_event_def",
     QUOTE_NUMERATOR, OFFSET_NUMERATOR),
    ("心血管内科", "主诊断占比", 95.2, 91.5, 91.5, CLASS_LEGAL_DIFF,
     "分子口径不同导致的占比差", "numerator_event_def", QUOTE_NUMERATOR, OFFSET_NUMERATOR),
    ("心血管内科", "超期住院例数", 96.0, None, None, CLASS_UNDECIDABLE,
     "平台侧没有这一格的公布值，暂不下结论", "denominator_window", "", 0),
    ("心血管内科", "平均住院日", 8.4, 8.4, 8.4, CLASS_CONSISTENT,
     "两侧一致，无需归因依据", "", "", 0),
    ("心血管内科", "转入病例数", 42.0, 42.0, 42.0, CLASS_CONSISTENT,
     "两侧一致，无需归因依据", "", "", 0),
    # —— 呼吸内科 ——
    ("呼吸内科", "出院人次", 986.0, 986.0, 986.0, CLASS_CONSISTENT,
     "两侧一致，无需归因依据", "", "", 0),
    ("呼吸内科", "主诊断命中例数", 902.0, 861.0, 861.0, CLASS_LEGAL_DIFF,
     "主诊断选择依据不同：院方取首页主诊断，平台取住院首诊", "numerator_event_def",
     QUOTE_NUMERATOR, OFFSET_NUMERATOR),
    ("呼吸内科", "主诊断占比", 91.5, 91.5, 91.5, CLASS_CONSISTENT,
     "两侧一致，无需归因依据", "", "", 0),
    ("呼吸内科", "超期住院例数", 74.0, 88.0, 88.0, CLASS_LEGAL_DIFF,
     "住院日门槛不同：院方按七日，平台按三日", "denominator_window",
     QUOTE_DENOMINATOR, OFFSET_DENOMINATOR),
    ("呼吸内科", "平均住院日", 9.54, 9.5, 9.5, CLASS_ROUNDING,
     "差值在舍入容差内，仅上报精度不同", "round_digits", QUOTE_ROUND, OFFSET_ROUND),
    ("呼吸内科", "转入病例数", None, 18.0, 18.0, CLASS_UNDECIDABLE,
     "本院侧没有这一格的取值，暂不下结论", "subject", "", 0),
    # —— 消化内科 ——
    ("消化内科", "出院人次", 1108.0, 1108.0, 1108.0, CLASS_CONSISTENT,
     "两侧一致，无需归因依据", "", "", 0),
    ("消化内科", "主诊断命中例数", 1042.0, 1001.0, 1001.0, CLASS_LEGAL_DIFF,
     "主诊断选择依据不同：院方取首页主诊断，平台取住院首诊", "numerator_event_def",
     QUOTE_NUMERATOR, OFFSET_NUMERATOR),
    ("消化内科", "主诊断占比", 94.0, None, None, CLASS_UNDECIDABLE,
     "平台侧没有公布值，暂不下结论", "numerator_event_def", "", 0),
    ("消化内科", "超期住院例数", 88.0, 104.0, 104.0, CLASS_LEGAL_DIFF,
     "住院日门槛不同：院方按七日，平台按三日", "denominator_window",
     QUOTE_DENOMINATOR, OFFSET_DENOMINATOR),
    ("消化内科", "平均住院日", 7.6, 7.6, 7.6, CLASS_CONSISTENT,
     "两侧一致，无需归因依据", "", "", 0),
    ("消化内科", "转入病例数", 25.0, 25.0, 25.0, CLASS_CONSISTENT,
     "两侧一致，无需归因依据", "", "", 0),
    # —— 神经内科 ——
    ("神经内科", "出院人次", 864.0, 833.0, 833.0, CLASS_LEGAL_DIFF,
     "本院未排除待补充诊断病例，平台口径排除", "exclude_rule", QUOTE_EXCLUDE, OFFSET_EXCLUDE),
    ("神经内科", "主诊断命中例数", 812.0, 780.0, 780.0, CLASS_LEGAL_DIFF,
     "主诊断选择依据不同：院方取首页主诊断，平台取住院首诊", "numerator_event_def",
     QUOTE_NUMERATOR, OFFSET_NUMERATOR),
    ("神经内科", "主诊断占比", 94.0, 93.6, 93.6, CLASS_LEGAL_DIFF,
     "分子口径不同导致的占比差", "numerator_event_def", QUOTE_NUMERATOR, OFFSET_NUMERATOR),
    ("神经内科", "超期住院例数", None, 61.0, 61.0, CLASS_UNDECIDABLE,
     "本院侧没有这一格的取值，暂不下结论", "denominator_window", "", 0),
    ("神经内科", "平均住院日", 11.2, 11.2, 11.2, CLASS_CONSISTENT,
     "两侧一致，无需归因依据", "", "", 0),
    ("神经内科", "转入病例数", 12.0, None, None, CLASS_UNDECIDABLE,
     "平台侧没有这一格的取值，暂不下结论", "subject", "", 0),
    # —— 普外科 ——
    ("普外科", "出院人次", 1420.0, None, None, CLASS_UNDECIDABLE,
     "平台侧没有这一格的取值，暂不下结论", "exclude_rule", "", 0),
    ("普外科", "主诊断命中例数", 1336.0, 1290.0, 1290.0, CLASS_LEGAL_DIFF,
     "主诊断选择依据不同：院方取首页主诊断，平台取住院首诊", "numerator_event_def",
     QUOTE_NUMERATOR, OFFSET_NUMERATOR),
    ("普外科", "主诊断占比", 94.1, 93.3, 93.3, CLASS_LEGAL_DIFF,
     "分子口径不同导致的占比差", "numerator_event_def", QUOTE_NUMERATOR, OFFSET_NUMERATOR),
    ("普外科", "超期住院例数", 112.0, 131.0, 131.0, CLASS_LEGAL_DIFF,
     "住院日门槛不同：院方按七日，平台按三日", "denominator_window",
     QUOTE_DENOMINATOR, OFFSET_DENOMINATOR),
    ("普外科", "平均住院日", 8.9, 8.4, 8.6, CLASS_MISCALC,
     "平台口径复现不出公布值，差异无法用口径解释", "round_digits", QUOTE_ROUND, OFFSET_ROUND),
    ("普外科", "转入病例数", 36.0, 36.0, 36.0, CLASS_CONSISTENT,
     "两侧一致，无需归因依据", "", "", 0),
)

_CONFIDENCE = {
    CLASS_CONSISTENT: 0.99,
    CLASS_LEGAL_DIFF: 0.90,
    CLASS_ROUNDING: 0.85,
    CLASS_MISCALC: 0.92,
    CLASS_UNDECIDABLE: 0.0,
}


def _rule_ref(classification: str, caliber_dim: str) -> str:
    if classification == CLASS_CONSISTENT:
        return NO_RULE
    if classification == CLASS_ROUNDING:
        return RULE_REFS["R6"]
    if classification == CLASS_UNDECIDABLE:
        return RULE_REFS["R7"]
    if classification == CLASS_LEGAL_DIFF and caliber_dim == "numerator_event_def":
        return RULE_REFS["R1"]
    return RULE_REFS["R5"]


def _build_rows() -> List[DiffRow]:
    rows: List[DiffRow] = []
    for dept, dim_label, hospital, platform, published, classification, reason, caliber_dim, quote, offset in _SAMPLE:
        diff: float | None = None
        diff_ratio: float | None = None
        if hospital is not None and published is not None:
            diff = round(hospital - published, 6)
            if published:
                diff_ratio = round(diff / published, 6)
        verdict = Verdict(
            classification=classification,
            confidence=_CONFIDENCE[classification],
            rule_ref=_rule_ref(classification, caliber_dim),
            reason=reason,
        )
        attribution = AttributionEvidence(
            dimensions=(caliber_dim,) if caliber_dim else (),
            quote=quote or None,
            offset=offset if quote else None,
            layer="口径消融" if quote else "",
            matched=bool(quote),
        )
        rows.append(
            DiffRow(
                metric_code=METRIC_CODE,
                metric_name=METRIC_NAME,
                caliber_version=CALIBER_VERSION,
                period=PERIOD,
                dept=dept,
                dimension=dim_label,
                dimension_label=DIMENSION_LABELS.get(caliber_dim, dim_label) if caliber_dim else dim_label,
                hospital_value=hospital,
                platform_value=platform,
                published_value=published,
                diff=diff,
                diff_ratio=diff_ratio,
                verdict=verdict,
                attribution=attribution,
            )
        )
    return rows


def skeleton_rows() -> List[DiffRow]:
    """返回骨架用的固定示例行（每次调用返回新的列表，避免界面改动污染数据源）。"""
    return _build_rows()


def departments(rows: Sequence[DiffRow]) -> List[str]:
    """按出现顺序取科室列表。"""
    seen: List[str] = []
    for row in rows:
        if row.dept not in seen:
            seen.append(row.dept)
    return seen
