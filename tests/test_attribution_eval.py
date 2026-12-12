"""归因评测报告测试（T43）：从测试触发评测并核对三个数与误判清单。"""

from __future__ import annotations

import hashlib
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_PATH = ROOT / "scripts"
if str(SCRIPTS_PATH) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_PATH))

import eval_attribution as attribution_eval  # noqa: E402


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_eval_writes_report_with_three_numbers() -> None:
    """从测试实际运行评测，报告须生成且含 precision/recall/拒判率三个数。"""
    gold_before = _digest(attribution_eval.DEFAULT_GOLD_PATH)
    evaluation = attribution_eval.main([])
    gold_after = _digest(attribution_eval.DEFAULT_GOLD_PATH)
    assert gold_before == gold_after, "评测不得改写人工金标准夹具"

    report = attribution_eval.DEFAULT_REPORT_PATH
    assert report.is_file(), f"报告未生成：{report}"
    text = report.read_text(encoding="utf-8")
    for label in ("precision", "recall", "拒判率", "口径合法差异误判率", "误判清单"):
        assert label in text, f"报告缺少 {label}"
    numbers = re.findall(r"\*\*(\d+\.\d{4})\*\*", text)
    assert len(numbers) >= 3, f"报告三个数不齐：{numbers}"
    assert "**1.0000**" in text or "**0.0000**" in text


def test_metrics_meet_gate_and_confusion_matrix_consistent() -> None:
    """评测指标须达标，且混淆矩阵计数与用例数自洽。"""
    result = attribution_eval.evaluate()
    assert result.total == 60
    assert result.negatives == 28
    assert (result.true_positive, result.false_positive) == (32, 0)
    assert (result.false_negative, result.true_negative) == (0, 28)
    assert result.precision == 1.0
    assert result.recall == 1.0
    assert result.refusal_rate == 28 / 60
    assert result.legal_diff_fpr <= attribution_eval.LEGAL_FPR_MAX
    assert result.passed
