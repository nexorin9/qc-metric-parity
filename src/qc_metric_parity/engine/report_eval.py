"""判定内核金标准评测：逐例对照 → 混淆矩阵 → 可复核的 markdown 报告。

评测**只读取人工标注的 tests/gold/case_judgement.jsonl**，不改写夹具；
阈值不达标时如实写「未达标」并列出误判，不用压力集或生成器数据充数。

正类定义：``算错``（is_negative=false 的用例，误报会把合法差异错升级为整改任务）。
拒判率单列，不计入 precision/recall 的分子分母。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..classify.classifier import (
    CLASS_LEGAL_DIFF,
    CLASS_MISCALC,
    CLASS_UNDECIDABLE,
    CLASSIFICATIONS,
    classify_cell,
)

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_GOLD_PATH = PROJECT_ROOT / "tests" / "gold" / "case_judgement.jsonl"
DEFAULT_REPORT_PATH = PROJECT_ROOT / "reports" / "gold-matrix.md"

PRECISION_MIN = 0.90
RECALL_MIN = 0.85
LEGAL_FPR_MAX = 0.10

_INPUT_FIELDS = (
    "hospital_value",
    "platform_value",
    "published_value",
    "tolerance",
    "closure_dims",
    "closure_error",
    "undecidable_reason",
)


@dataclass(frozen=True)
class CaseResult:
    """一条金标准用例的期望 vs 实际。"""

    case_id: str
    expected: str
    actual: str
    rule_ref: str
    reason: str
    is_negative: bool
    dimension_diff: tuple[str, ...]
    undecidable_reason: str | None

    @property
    def correct(self) -> bool:
        return self.expected == self.actual

    @property
    def false_positive(self) -> bool:
        return self.expected != CLASS_MISCALC and self.actual == CLASS_MISCALC

    @property
    def false_negative(self) -> bool:
        return self.expected == CLASS_MISCALC and self.actual != CLASS_MISCALC

    @property
    def legal_false_positive(self) -> bool:
        return self.expected != CLASS_LEGAL_DIFF and self.actual == CLASS_LEGAL_DIFF

    @property
    def gap(self) -> str:
        """差在哪一维：优先看口径消融维度，再看拒判原因。"""
        if self.dimension_diff:
            return "、".join(self.dimension_diff)
        if self.undecidable_reason:
            return self.undecidable_reason
        return "取值/容差"


@dataclass(frozen=True)
class Evaluation:
    """全量评测结果。"""

    results: tuple[CaseResult, ...]
    true_positive: int
    false_positive: int
    true_negative: int
    false_negative: int
    refused: int
    legal_false_positive: int
    expected_legal: int

    @property
    def total(self) -> int:
        return len(self.results)

    @property
    def correct(self) -> int:
        return sum(1 for item in self.results if item.correct)

    @property
    def precision(self) -> float:
        denominator = self.true_positive + self.false_positive
        return self.true_positive / denominator if denominator else 0.0

    @property
    def recall(self) -> float:
        denominator = self.true_positive + self.false_negative
        return self.true_positive / denominator if denominator else 0.0

    @property
    def refusal_rate(self) -> float:
        return self.refused / self.total if self.total else 0.0

    @property
    def legal_diff_fpr(self) -> float:
        denominator = self.total - self.expected_legal
        return self.legal_false_positive / denominator if denominator else 0.0

    @property
    def metrics(self) -> dict[str, float]:
        return {
            "precision": self.precision,
            "recall": self.recall,
            "refusal_rate": self.refusal_rate,
            "legal_diff_fpr": self.legal_diff_fpr,
        }

    @property
    def passed(self) -> bool:
        return (
            self.precision >= PRECISION_MIN
            and self.recall >= RECALL_MIN
            and self.legal_diff_fpr <= LEGAL_FPR_MAX
        )

    @property
    def misjudgments(self) -> tuple[CaseResult, ...]:
        return tuple(item for item in self.results if not item.correct)


def load_gold(path: str | Path | None = None) -> list[dict[str, Any]]:
    """读取人工标注的金标准 jsonl。"""
    gold_path = Path(path) if path else DEFAULT_GOLD_PATH
    if not gold_path.is_file():
        raise FileNotFoundError(f"金标准夹具不存在：{gold_path}（请检查 tests/gold/case_judgement.jsonl）")
    return [json.loads(line) for line in gold_path.read_text(encoding="utf-8").splitlines() if line.strip()]


def evaluate_gold(path: str | Path | None = None) -> Evaluation:
    """对金标准全量跑 classifier.classify_cell，产出混淆矩阵所需计数。"""
    results: list[CaseResult] = []
    tp = fp = fn = tn = refused = legal_fp = expected_legal = 0

    for case in load_gold(path):
        inputs = case["input"]
        verdict = classify_cell(**{name: inputs[name] for name in _INPUT_FIELDS if name in inputs})
        expected = case["expected_verdict"]
        actual = verdict.classification
        expected_positive = expected == CLASS_MISCALC
        actual_positive = actual == CLASS_MISCALC
        if expected_positive and actual_positive:
            tp += 1
        elif expected_positive and not actual_positive:
            fn += 1
        elif not expected_positive and actual_positive:
            fp += 1
        else:
            tn += 1
        if actual == CLASS_UNDECIDABLE:
            refused += 1
        if expected == CLASS_LEGAL_DIFF:
            expected_legal += 1
        if expected != CLASS_LEGAL_DIFF and actual == CLASS_LEGAL_DIFF:
            legal_fp += 1
        results.append(
            CaseResult(
                case_id=case["case_id"],
                expected=expected,
                actual=actual,
                rule_ref=verdict.rule_ref,
                reason=verdict.reason,
                is_negative=bool(case.get("is_negative")),
                dimension_diff=tuple(inputs.get("dimension_diff") or ()),
                undecidable_reason=inputs.get("undecidable_reason"),
            )
        )

    return Evaluation(
        tuple(results), tp, fp, tn, fn, refused, legal_fp, expected_legal
    )


def _fmt_rate(value: float) -> str:
    return f"{value:.4f}"


def render_report(result: Evaluation) -> str:
    """把评测结果渲染成 markdown（含三个数、误判清单与达标结论）。"""
    lines: list[str] = [
        "# 判定内核金标准评测（T37）",
        "",
        f"样本来源：`tests/gold/case_judgement.jsonl`（人工标注，共 {result.total} 例；"
        f"负样本 {sum(1 for item in result.results if item.is_negative)} 例）。"
        "压力集生成器的数据不参与本评测。",
        "",
        "## 三个数",
        "",
        f"- precision（正类=算错）：**{_fmt_rate(result.precision)}**"
        f"（TP={result.true_positive}，FP={result.false_positive}）",
        f"- recall（正类=算错）：**{_fmt_rate(result.recall)}**"
        f"（TP={result.true_positive}，FN={result.false_negative}）",
        f"- 拒判率（单列）：**{_fmt_rate(result.refusal_rate)}**"
        f"（不可判定 {result.refused}/{result.total}）",
        f"- 口径合法差异误判率：**{_fmt_rate(result.legal_diff_fpr)}**"
        f"（{result.legal_false_positive}/{result.total - result.expected_legal} 非合法差异被误判为合法差异）",
        "",
        "## 混淆矩阵",
        "",
        "| 实际 \\ 预测 | 算错 | 非算错 |",
        "|---|---:|---:|",
        f"| 算错 | {result.true_positive} | {result.false_negative} |",
        f"| 非算错 | {result.false_positive} | {result.true_negative} |",
        "",
        f"逐例一致 {result.correct}/{result.total}；"
        f"四分类全集 {', '.join(CLASSIFICATIONS)}。",
        "",
        "## 误判清单",
        "",
    ]
    if result.misjudgments:
        lines.extend(
            [
                "| case_id | 期望 | 实际 | 差在哪一维 | 实际原因 |",
                "|---|---|---|---|---|",
                *(
                    f"| {item.case_id} | {item.expected} | {item.actual} | {item.gap} | {item.reason} |"
                    for item in result.misjudgments
                ),
            ]
        )
    else:
        lines.append(f"无误判：全部 {result.total} 例期望与实际一致。")

    passed_items: list[str] = []
    failed_items: list[str] = []
    for label, ok in (
        (f"precision ≥ {PRECISION_MIN:.2f}", result.precision >= PRECISION_MIN),
        (f"recall ≥ {RECALL_MIN:.2f}", result.recall >= RECALL_MIN),
        (f"口径合法差异误判率 ≤ {LEGAL_FPR_MAX:.2f}", result.legal_diff_fpr <= LEGAL_FPR_MAX),
    ):
        (passed_items if ok else failed_items).append(label)
    lines.extend(
        [
            "",
            "## 是否达标",
            "",
            f"- 达标项：{'、'.join(passed_items) if passed_items else '无'}",
            f"- 未达标项：{'、'.join(failed_items) if failed_items else '无'}",
            f"- 结论：**{'达标' if result.passed else '未达标'}**",
            "",
            "> 拒判率单列，不设阈值门槛；「不可判定」是合法结论而非失败。",
            "",
        ]
    )
    return "\n".join(lines)


def write_report(result: Evaluation, path: str | Path | None = None) -> Path:
    """落盘评测报告，返回实际路径。"""
    report_path = Path(path) if path else DEFAULT_REPORT_PATH
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(render_report(result), encoding="utf-8")
    return report_path


def main() -> Evaluation:
    """命令行入口：评测并落盘报告。"""
    result = evaluate_gold()
    path = write_report(result)
    print(f"precision={result.precision:.4f} recall={result.recall:.4f} "
          f"refusal_rate={result.refusal_rate:.4f} legal_fpr={result.legal_diff_fpr:.4f}")
    print(f"报告：{path}")
    return result


if __name__ == "__main__":  # pragma: no cover - 命令行入口
    main()
