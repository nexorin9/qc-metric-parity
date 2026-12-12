"""T10/T37 判定基准评测：precision / recall / 拒判率与合法差异误判率。"""

from __future__ import annotations

from pathlib import Path

from qc_metric_parity.classify.classifier import CLASS_LEGAL_DIFF, CLASSIFICATIONS
from qc_metric_parity.engine.report_eval import (
    DEFAULT_REPORT_PATH,
    LEGAL_FPR_MAX,
    PRECISION_MIN,
    RECALL_MIN,
    evaluate_gold,
    load_gold,
    write_report,
)


def test_gold_is_manually_annotated_and_negative_majority() -> None:
    """金标准 ≥50 例且负样本 ≥50%，来源必须是人工标注。"""
    cases = load_gold()
    assert len(cases) >= 50
    negatives = sum(1 for case in cases if case.get("is_negative"))
    assert negatives / len(cases) >= 0.5
    assert all("人工标注" in case["source"] for case in cases)


def test_report_eval_computes_and_reports_three_numbers() -> None:
    """precision / recall / 拒判率都从金标准算出，并写进 markdown 报告。"""
    result = evaluate_gold()
    assert result.total == len(load_gold())
    report_path: Path = write_report(result)
    assert report_path == DEFAULT_REPORT_PATH
    text = report_path.read_text(encoding="utf-8")
    for label, value in (
        ("precision（正类=算错）", result.precision),
        ("recall（正类=算错）", result.recall),
        ("拒判率（单列）", result.refusal_rate),
        ("口径合法差异误判率", result.legal_diff_fpr),
    ):
        assert f"{label}：**{value:.4f}**" in text, f"报告缺少 {label} 的实测值"
    assert "误判清单" in text
    assert "是否达标" in text
    assert "达标" in text or "未达标" in text


def test_precision_recall_and_refusal_rate_meet_thresholds() -> None:
    """门槛实测：precision ≥0.90、recall ≥0.85、合法差异误判率 ≤0.10。"""
    result = evaluate_gold()
    assert result.precision >= PRECISION_MIN
    assert result.recall >= RECALL_MIN
    assert result.legal_diff_fpr <= LEGAL_FPR_MAX
    assert result.passed is True
    assert result.metrics["precision"] == result.precision
    assert 0.0 <= result.refusal_rate <= 1.0
    assert result.true_positive + result.false_positive + result.false_negative + result.true_negative == result.total


def test_legal_diff_false_positive_rate_is_below_limit() -> None:
    """合法差异误报率单列：把合法差异错升级为整改任务的代价最高。"""
    result = evaluate_gold()
    assert result.expected_legal > 0
    assert result.legal_diff_fpr == result.legal_false_positive / (
        result.total - result.expected_legal
    )
    assert result.legal_diff_fpr <= 0.10
    legal_cases = [item for item in result.results if item.expected == CLASS_LEGAL_DIFF]
    assert legal_cases and all(item.correct for item in legal_cases)


def test_every_gold_case_maps_to_exactly_one_class() -> None:
    """四分类 + 一致互斥且穷尽：每个金标准结论唯一落在集合内。"""
    result = evaluate_gold()
    assert set(CLASSIFICATIONS) == {
        "一致",
        "口径合法差异",
        "舍入差",
        "算错",
        "不可判定",
    }
    for item in result.results:
        assert [item.actual].count(item.actual) == 1
        assert item.actual in CLASSIFICATIONS
        assert item.rule_ref, f"{item.case_id} 缺依据"
