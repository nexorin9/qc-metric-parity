"""T40 边界用例：舍入位数 0、跨容差、缺字段、口径冲突、边界合法差异。"""

from __future__ import annotations

from qc_metric_parity.classify.classifier import (
    CLASS_CONSISTENT,
    CLASS_LEGAL_DIFF,
    CLASS_MISCALC,
    CLASS_ROUNDING,
    CLASS_UNDECIDABLE,
    RULE_REFS,
    classify_cell,
)
from qc_metric_parity.classify.refuse import RULE_REF, refusal_reason
from qc_metric_parity.classify.rounding import is_rounding_difference
from qc_metric_parity.engine.cellwise import rounding_tolerance
from qc_metric_parity.engine.report_eval import load_gold

_FIELDS = (
    "hospital_value",
    "platform_value",
    "published_value",
    "tolerance",
    "closure_dims",
    "closure_error",
    "undecidable_reason",
)


def _case(case_id: str) -> dict:
    """按 case_id 取金标准边界子集用例。"""
    cases = [case for case in load_gold() if case["case_id"] == case_id]
    assert cases, f"金标准缺边界用例 {case_id}"
    return cases[0]


def _verdict(case_id: str):
    """跑一条边界用例的分类结论。"""
    inputs = _case(case_id)["input"]
    return classify_cell(**{name: inputs[name] for name in _FIELDS if name in inputs})


def test_boundary_cases_are_tagged_in_gold() -> None:
    """边界子集在金标准里带 J-B-* 标签，共覆盖五类边界。"""
    boundary_ids = [case["case_id"] for case in load_gold() if case["case_id"].startswith("J-B-")]
    assert len(boundary_ids) >= 6
    prefixes = {case_id.split("-")[2] for case_id in boundary_ids}
    assert {"ROUND0", "CROSS", "MISSING", "COLLIDE", "LEGAL"} <= prefixes


def test_round_digits_zero_never_produces_rounding_verdict() -> None:
    """舍入位数为 0：差值必须为 0 才一致，非 0 差值判算错。"""
    non_zero = _verdict("J-B-ROUND0-01")
    zero = _verdict("J-B-ROUND0-02")
    assert rounding_tolerance(0) == 0.0
    assert is_rounding_difference(1, 0) is False
    assert is_rounding_difference(0, 0) is False
    assert non_zero.classification == CLASS_MISCALC
    assert non_zero.classification != CLASS_ROUNDING
    assert zero.classification == CLASS_CONSISTENT
    assert abs(_case("J-B-ROUND0-01")["input"]["hospital_value"]) > 0


def test_crossing_tolerance_is_miscalc_with_explicit_numbers() -> None:
    """跨容差边界：给出实际差值与容差值，判算错。"""
    verdict = _verdict("J-B-CROSS-01")
    inputs = _case("J-B-CROSS-01")["input"]
    assert verdict.classification == CLASS_MISCALC
    assert abs(inputs["hospital_value"] - inputs["published_value"]) > inputs["tolerance"]
    assert "容差" in verdict.reason
    assert verdict.rule_ref == RULE_REFS["R5"]


def test_missing_field_refuses_without_producing_diff_conclusion() -> None:
    """缺必需列 → 口径不可解析，判不可判定且不产出差异结论。"""
    verdict = _verdict("J-B-MISSING-01")
    assert verdict.classification == CLASS_UNDECIDABLE
    assert verdict.rule_ref == RULE_REF
    assert "缺必需列" in verdict.reason
    seam = refusal_reason(missing_field="科室")
    assert "口径不可解析" in seam
    assert "不产出差异结论" in seam


def test_caliber_collision_refuses_with_both_values() -> None:
    """两侧同维度取值互斥 → 不可判定，并列出两侧取值。"""
    case = _case("J-B-COLLIDE-01")
    verdict = _verdict("J-B-COLLIDE-01")
    assert case["input"]["undecidable_reason"]
    assert "互斥" in case["input"]["undecidable_reason"]
    assert "两侧取值" in case["input"]["undecidable_reason"]
    assert verdict.classification == CLASS_UNDECIDABLE
    assert verdict.reason == case["input"]["undecidable_reason"]
    assert verdict.rule_ref == RULE_REFS["R7"]


def test_boundary_legal_diff_is_backed_by_r1() -> None:
    """边界合法差异：分子事件定义可闭合，依据 R1 而非经验推断。"""
    verdict = _verdict("J-B-LEGAL-01")
    case = _case("J-B-LEGAL-01")
    assert verdict.classification == CLASS_LEGAL_DIFF
    assert verdict.rule_ref == RULE_REFS["R1"]
    assert case["input"]["closure_dims"] == ["numerator_event_def"]
    assert case["input"]["closure_error"] == 0.0
    assert "经验推断" not in verdict.rule_ref
