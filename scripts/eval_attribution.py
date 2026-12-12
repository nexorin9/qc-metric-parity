#!/usr/bin/env python3
"""归因金标准评测（T43）：三项命中条件 + precision / recall / 拒判率。

三项命中条件（同时成立才算命中，见 tests/gold/README.md）：

1. quote 在 note 的 offset 处逐字切片相等；
2. offset 落在原文范围内且切片不越界；
3. dimension 落在 7 维封闭标签集内，并与该偏移所属口径说明小节一致。

采纳门槛另计：confidence >= 0.5。只有命中且过门槛的候选才判出；
其余一律拒判（不可判定是合法结论）。评测只读金标准，不改写夹具。
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_PATH = PROJECT_ROOT / "src"
if str(SRC_PATH) not in sys.path:
    sys.path.insert(0, str(SRC_PATH))

from qc_metric_parity.caliber.dimensions import DIMENSION_KEYS  # noqa: E402
from qc_metric_parity.common.errors import QcMetricParityError  # noqa: E402
from qc_metric_parity.ingest.label_normalizer import LabelNormalizer  # noqa: E402
from qc_metric_parity.ingest.sectioner import split_sections  # noqa: E402

DEFAULT_GOLD_PATH = PROJECT_ROOT / "tests" / "gold" / "case_attribution.jsonl"
DEFAULT_NOTE_PATH = PROJECT_ROOT / "tests" / "samples" / "caliber_note.txt"
DEFAULT_REPORT_PATH = PROJECT_ROOT / "reports" / "attribution-matrix.md"

MIN_CONFIDENCE = 0.5
PRECISION_MIN = 0.90
RECALL_MIN = 0.85
LEGAL_FPR_MAX = 0.10


@dataclass(frozen=True)
class CaseResult:
    """一条归因用例的判定结果。"""

    case_id: str
    is_negative: bool
    dimension: str
    offset: int
    confidence: float
    quote_ok: bool
    offset_ok: bool
    dimension_ok: bool
    confidence_ok: bool
    emitted: bool

    @property
    def hit(self) -> bool:
        """三项命中条件同时成立。"""
        return self.quote_ok and self.offset_ok and self.dimension_ok

    @property
    def gap(self) -> str:
        """差在哪一环：按 quote → offset → dimension → confidence 的优先级。"""
        gaps: list[str] = []
        if not self.quote_ok:
            gaps.append("引句非原文逐字片段")
        if not self.offset_ok:
            gaps.append("偏移越界")
        if not self.dimension_ok:
            gaps.append("维度域外或与偏移所在小节不一致")
        if not self.confidence_ok:
            gaps.append("置信度低于 0.5 应拒判")
        return "、".join(gaps) or "三项命中且置信度达标"


@dataclass
class Evaluation:
    """全量评测结果。"""

    results: tuple[CaseResult, ...]
    note: str
    true_positive: int = 0
    false_positive: int = 0
    true_negative: int = 0
    false_negative: int = 0
    legal_total: int = 0
    legal_misjudged: int = 0
    clause_count: dict[str, int] = field(default_factory=dict)

    @property
    def total(self) -> int:
        return len(self.results)

    @property
    def negatives(self) -> int:
        return sum(1 for item in self.results if item.is_negative)

    @property
    def refused(self) -> int:
        return sum(1 for item in self.results if not item.emitted)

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
        return self.legal_misjudged / self.legal_total if self.legal_total else 0.0

    @property
    def passed(self) -> bool:
        return (
            self.precision >= PRECISION_MIN
            and self.recall >= RECALL_MIN
            and self.legal_diff_fpr <= LEGAL_FPR_MAX
        )

    @property
    def false_positives(self) -> tuple[CaseResult, ...]:
        """应拒判却被判出（FP）。"""
        return tuple(
            item for item in self.results if item.is_negative and item.emitted
        )

    @property
    def false_negatives(self) -> tuple[CaseResult, ...]:
        """应产出却被拒判（FN）。"""
        return tuple(
            item for item in self.results if not item.is_negative and not item.emitted
        )


def load_cases(path: str | Path) -> list[dict[str, object]]:
    """读取人工标注的归因 jsonl；缺文件带错误码与提示。"""
    gold_path = Path(path)
    if not gold_path.is_file():
        raise QcMetricParityError(
            f"归因金标准不存在：{gold_path}",
            code="E_INPUT_EMPTY",
            hint="请检查 tests/gold/case_attribution.jsonl 是否存在，勿由生成器自造",
        )
    return [
        json.loads(line)
        for line in gold_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _section_dimension(note: str, offset: int, normalizer: LabelNormalizer) -> str | None:
    """返回该偏移所在口径说明小节的维度键；前言或越界返回 None。"""
    for section in split_sections(note):
        if section.heading_start <= offset < section.body_end:
            return normalizer.normalize(section.title) if section.title else None
    return None


def evaluate(
    gold_path: str | Path | None = None,
    note_path: str | Path | None = None,
) -> Evaluation:
    """对归因金标准全量跑三项命中条件 + 置信度门槛。"""
    cases = load_cases(gold_path or DEFAULT_GOLD_PATH)
    note = Path(note_path or DEFAULT_NOTE_PATH).read_text(encoding="utf-8")
    normalizer = LabelNormalizer.load()
    result = Evaluation(results=(), note=note)

    for case in cases:
        quote = str(case["quote"])
        offset = int(case["offset"])
        confidence = float(case["confidence"])
        dimension = str(case["dimension"])
        is_negative = bool(case["is_negative"])

        quote_ok = offset >= 0 and note[offset : offset + len(quote)] == quote
        offset_ok = 0 <= offset <= len(note) and offset + len(quote) <= len(note)
        dimension_ok = (
            dimension in DIMENSION_KEYS
            and _section_dimension(note, offset, normalizer) == dimension
        )
        confidence_ok = confidence >= MIN_CONFIDENCE
        emitted = quote_ok and offset_ok and dimension_ok and confidence_ok

        item = CaseResult(
            case_id=str(case["case_id"]),
            is_negative=is_negative,
            dimension=dimension,
            offset=offset,
            confidence=confidence,
            quote_ok=quote_ok,
            offset_ok=offset_ok,
            dimension_ok=dimension_ok,
            confidence_ok=confidence_ok,
            emitted=emitted,
        )
        result.results = result.results + (item,)

        if is_negative and emitted:
            result.false_positive += 1
        elif is_negative and not emitted:
            result.true_negative += 1
        elif not is_negative and emitted:
            result.true_positive += 1
        else:
            result.false_negative += 1

        clause = str(case.get("expected_clause", "未标注"))
        result.clause_count[clause] = result.clause_count.get(clause, 0) + 1
        if "R1" in clause or "R5" in clause:
            result.legal_total += 1
            if (not is_negative) != emitted:
                result.legal_misjudged += 1

    return result


def _fmt(value: float) -> str:
    return f"{value:.4f}"


def render_report(result: Evaluation) -> str:
    """渲染报告：三个数、混淆矩阵、误判清单与达标结论。"""
    lines: list[str] = [
        "# 归因金标准评测（T43）",
        "",
        f"样本来源：`tests/gold/case_attribution.jsonl`（人工标注，共 {result.total} 例；"
        f"负样本 {result.negatives} 例）。压力集生成器数据不参与本评测。",
        "",
        "命中条件 = 引句逐字命中 offset + 偏移在原文范围内 + 维度属 7 维且与偏移所在小节一致，"
        f"三者同时成立；另设采纳门槛 confidence ≥ {MIN_CONFIDENCE:.2f}。",
        "",
        "## 三个数",
        "",
        f"- precision（正类=应产出归因）：**{_fmt(result.precision)}**"
        f"（TP={result.true_positive}，FP={result.false_positive}）",
        f"- recall（正类=应产出归因）：**{_fmt(result.recall)}**"
        f"（TP={result.true_positive}，FN={result.false_negative}）",
        f"- 拒判率（单列）：**{_fmt(result.refusal_rate)}**"
        f"（拒判 {result.refused}/{result.total}）",
        f"- 口径合法差异误判率：**{_fmt(result.legal_diff_fpr)}**"
        f"（{result.legal_misjudged}/{result.legal_total} 合法差异类用例误判）",
        "",
        "## 混淆矩阵",
        "",
        "| 实际 \\ 判定 | 判出归因 | 拒判 |",
        "|---|---:|---:|",
        f"| 应产出（正样本） | {result.true_positive} | {result.false_negative} |",
        f"| 应拒判（负样本） | {result.false_positive} | {result.true_negative} |",
        "",
        "## 误判清单",
        "",
        f"- 假阳（FP，应拒判却被判出）case_ids："
        f"{', '.join(item.case_id for item in result.false_positives) or '无（0 例）'}",
        f"- 假阴（FN，应产出却被拒判）case_ids："
        f"{', '.join(item.case_id for item in result.false_negatives) or '无（0 例）'}",
        f"- 应拒判却被判出（should-refuse-but-emitted）case_ids："
        f"{', '.join(item.case_id for item in result.false_positives) or '无（0 例）'}"
        "（与假阳同集：本评测中 FP 的定义就是负样本被判出）",
        "",
    ]
    misjudged = (*result.false_positives, *result.false_negatives)
    if misjudged:
        lines.extend(
            [
                "| case_id | 类型 | 期望 | 实际 | 差在哪一环 |",
                "|---|---|---|---|---|",
                *(
                    f"| {item.case_id} | {'FP/应拒判却被判出' if item.is_negative else 'FN'} | "
                    f"{'拒判' if item.is_negative else '判出'} | "
                    f"{'判出' if item.emitted else '拒判'} | {item.gap} |"
                    for item in misjudged
                ),
            ]
        )
    else:
        lines.append(f"无误判：全部 {result.total} 例判定与人工标注一致。")

    gate_counts = {
        "引句不逐字": sum(1 for item in result.results if not item.quote_ok),
        "偏移越界": sum(1 for item in result.results if not item.offset_ok),
        "维度不命中": sum(1 for item in result.results if not item.dimension_ok),
        "置信度不足": sum(1 for item in result.results if not item.confidence_ok),
    }
    lines.extend(
        [
            "",
            "## 拒判环节分布（全量，可重叠）",
            "",
            "、".join(f"{name} {count} 例" for name, count in gate_counts.items()),
            "",
            "## 是否达标",
            "",
        ]
    )
    checks = (
        (f"precision ≥ {PRECISION_MIN:.2f}", result.precision >= PRECISION_MIN),
        (f"recall ≥ {RECALL_MIN:.2f}", result.recall >= RECALL_MIN),
        (f"口径合法差异误判率 ≤ {LEGAL_FPR_MAX:.2f}", result.legal_diff_fpr <= LEGAL_FPR_MAX),
    )
    lines.extend(f"- {'达标' if ok else '未达标'}：{label}" for label, ok in checks)
    lines.extend(
        [
            f"- 结论：**{'达标' if result.passed else '未达标'}**",
            "",
            "> 拒判率单列，不设门槛；「不可判定」是合法结论而非失败。",
            "",
        ]
    )
    return "\n".join(lines)


def write_report(result: Evaluation, path: str | Path | None = None) -> Path:
    """落盘评测报告，返回路径。"""
    report_path = Path(path) if path else DEFAULT_REPORT_PATH
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(render_report(result), encoding="utf-8")
    return report_path


def main(argv: Sequence[str] | None = None) -> Evaluation:
    """命令行入口：评测全量并落盘报告。"""
    parser = argparse.ArgumentParser(description="归因金标准评测（T43）")
    parser.add_argument("--gold", type=Path, default=DEFAULT_GOLD_PATH)
    parser.add_argument("--note", type=Path, default=DEFAULT_NOTE_PATH)
    parser.add_argument("--out", type=Path, default=DEFAULT_REPORT_PATH)
    args = parser.parse_args(argv)
    result = evaluate(args.gold, args.note)
    report_path = write_report(result, args.out)
    print(
        f"precision={result.precision:.4f} recall={result.recall:.4f} "
        f"refusal_rate={result.refusal_rate:.4f} legal_diff_fpr={result.legal_diff_fpr:.4f}"
    )
    print(f"报告：{report_path}")
    return result


if __name__ == "__main__":  # pragma: no cover - 命令行入口
    main()
