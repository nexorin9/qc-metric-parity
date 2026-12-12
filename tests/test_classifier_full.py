"""T39/T10 四类分类完整实现：互斥穷尽、每条带依据、R7 拒判接缝。"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from qc_metric_parity.classify import classifier as classifier_module
from qc_metric_parity.classify.classifier import (
    CLASS_CONSISTENT,
    CLASS_LEGAL_DIFF,
    CLASS_MISCALC,
    CLASS_ROUNDING,
    CLASS_UNDECIDABLE,
    CLASSIFICATIONS,
    NO_RULE,
    RULE_REFS,
    classify_cell,
)
from qc_metric_parity.classify.refuse import RULE_REF, refusal_reason, refusal_verdict
from qc_metric_parity.engine.report_eval import evaluate_gold, load_gold

DIFFERENCE_CLASSES = (CLASS_LEGAL_DIFF, CLASS_MISCALC, CLASS_ROUNDING, CLASS_UNDECIDABLE)


def _feed(case: dict) -> object:
    """把金标准用例的 input 字段喂给分类器。"""
    inputs = case["input"]
    fields = (
        "hospital_value",
        "platform_value",
        "published_value",
        "tolerance",
        "closure_dims",
        "closure_error",
        "undecidable_reason",
    )
    return classify_cell(**{name: inputs[name] for name in fields if name in inputs})


def test_four_classes_are_mutually_exclusive_and_exhaustive() -> None:
    """四类差异分类互斥且穷尽；连同「一致」覆盖全部金标准结论。"""
    cases = load_gold()
    groups: dict[str, list[str]] = {name: [] for name in CLASSIFICATIONS}
    for case in cases:
        verdict = _feed(case)
        assert verdict.classification in groups
        groups[verdict.classification].append(case["case_id"])

    assert sum(len(ids) for ids in groups.values()) == len(cases)
    assert set().union(*(set(ids) for ids in groups.values())) == {case["case_id"] for case in cases}
    for name in DIFFERENCE_CLASSES:
        assert len(groups[name]) >= 5, f"{name} 用例不足"
    assert groups[CLASS_CONSISTENT]


def test_every_verdict_carries_traceable_rule_ref() -> None:
    """每条结论都有依据：硬规则引文件/文号，经验推断单列标 R6/R7。"""
    expected_ref = {
        CLASS_CONSISTENT: NO_RULE,
        CLASS_LEGAL_DIFF: RULE_REFS["R1"],
        CLASS_ROUNDING: RULE_REFS["R6"],
        CLASS_MISCALC: RULE_REFS["R5"],
        CLASS_UNDECIDABLE: RULE_REFS["R7"],
    }
    for case in load_gold():
        verdict = _feed(case)
        assert verdict.rule_ref == expected_ref[verdict.classification]
        assert verdict.reason
        assert 0.0 <= verdict.confidence <= 1.0


def test_legal_diff_points_to_dimension_and_clause() -> None:
    """口径合法差异能指到具体维度与 R1 条款，不能只说「有差异」。"""
    legal = [
        case for case in load_gold()
        if case["expected_verdict"] == CLASS_LEGAL_DIFF
    ]
    assert legal
    for case in legal:
        verdict = _feed(case)
        assert verdict.classification == CLASS_LEGAL_DIFF
        assert "numerator_event_def" in case["input"]["closure_dims"]
        assert "医保结算清单字段规范" in verdict.rule_ref
        assert case["expected_basis"]["source"] == verdict.rule_ref
        assert case["expected_basis"]["quote"]


def test_miscalculation_points_to_reviewable_gap() -> None:
    """算错分支说明平台口径跑不出公布值或闭合不了差距。"""
    miscalc = [case for case in load_gold() if case["expected_verdict"] == CLASS_MISCALC]
    assert miscalc
    for case in miscalc:
        verdict = _feed(case)
        assert verdict.classification == CLASS_MISCALC
        assert any(word in verdict.reason for word in ("相差", "无法闭合"))
        assert verdict.rule_ref == RULE_REFS["R5"]


def test_rules_table_has_file_number_clause_and_empirical_section() -> None:
    """规则表落盘：R1-R5 带文件+文号，R6/R7 明确标经验推断。"""
    rules_path = Path(classifier_module.__file__).with_name("rules.md")
    text = rules_path.read_text(encoding="utf-8")
    for rule in ("R1", "R2", "R3", "R4", "R5"):
        assert rule in text
    assert "医保发〔2019〕55 号" in text
    assert "国卫办医函〔2021〕28 号" in text
    assert "经验推断" in text and "待确认规则" in text
    assert all(rule in text for rule in RULE_REFS)


def test_refusal_seam_covers_four_conditions() -> None:
    """R7 接缝覆盖缺键 / 歧义 / 缺字段 / 维度不可映射 / 单侧不可用。"""
    cases = (
        {"missing_key": "QC-001×2026-09×呼吸内科"},
        {"ambiguous_key": ["行3: 10", "行7: 12"]},
        {"missing_field": "科室"},
        {"unmapped_dimension": "自定义诊断来源"},
        {"one_side_unavailable": "Oracle 只读视图超时"},
    )
    for kwargs in cases:
        reason = refusal_reason(**kwargs)
        assert reason
        verdict = refusal_verdict(reason)
        assert verdict is not None
        assert verdict.classification == CLASS_UNDECIDABLE
        assert verdict.rule_ref == RULE_REF
        assert verdict.reason == reason
    assert refusal_reason() is None
    assert refusal_verdict(None) is None
    assert refusal_reason(missing_key="A", missing_field="B").startswith("实体键缺失")
    assert "行7: 12" in refusal_reason(ambiguous_key=["行3: 10", "行7: 12"])


def test_evaluation_history_is_exhaustive_against_gold() -> None:
    """评测逐例结果与分类集合一致，没有漏判或额外分类。"""
    result = evaluate_gold()
    assert Counter(item.actual for item in result.results).keys() <= set(CLASSIFICATIONS)
    assert all(item.correct for item in result.results)
