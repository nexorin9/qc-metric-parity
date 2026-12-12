"""2000 格压力档：逐格正确性 + 分段耗时（T38）。

数据来自 ``tests/stress/generator.py``，只验证内核行为，**不作为准确率证据**。
"""

from __future__ import annotations

import time
import tracemalloc
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import pytest

from qc_metric_parity.engine.align import align
from qc_metric_parity.engine.cellwise import compare_cell, rounding_tolerance
from qc_metric_parity.engine.existence import ExistenceKey, existence_check
from qc_metric_parity.engine.report_eval import PROJECT_ROOT
from stress.generator import ALL_VARIANTS, CELL_COUNT, StressCase, build_case

# 慢机器上也留足余量；真正约束是逐格全等，耗时只做可复核的数量级闸门。
MAX_MS_PER_CELL = 5.0
TOLERANCE = rounding_tolerance(1)


@dataclass
class VariantRun:
    """一个变体的逐格结果与三段计时。"""

    case: StressCase
    checks: list[tuple[ExistenceKey, str, str, bool]]
    timings: dict[str, float]

    @property
    def correct_count(self) -> int:
        return sum(1 for _, _, _, ok in self.checks if ok)

    @property
    def incorrect(self) -> list[tuple[ExistenceKey, str, str, bool]]:
        return [item for item in self.checks if not item[3]]


def _existence_key_of(cell) -> ExistenceKey:
    metric, version, period, dept = cell.key
    return (metric, period, dept, cell.dimension)


def run_variant(case: StressCase) -> VariantRun:
    """跑完整对拍：存在性先检 → 对齐 → 逐格比较 → 汇总。"""
    timings: dict[str, float] = {}

    start = time.perf_counter()
    existence = existence_check(case.left_rows, case.right_rows, case.published_rows)
    timings["existence"] = (time.perf_counter() - start) * 1000

    start = time.perf_counter()
    aligned = align(case.left_rows, case.right_rows)
    timings["align"] = (time.perf_counter() - start) * 1000

    published_values = {
        (row.metric_code, row.period, row.dept, row.dimension): row.value
        for row in case.published_rows
    }

    start = time.perf_counter()
    checks: list[tuple[ExistenceKey, str, str, bool]] = []
    for cell in aligned:
        key = _existence_key_of(cell)
        expected = (
            "不可判定" if key in existence.pending else "一致"
        )
        if key in existence.pending:
            actual = "不可判定"
        else:
            actual = (
                "一致"
                if compare_cell(cell.left_value, published_values[key], TOLERANCE).within_tolerance
                else "算错"
            )
        checks.append((key, expected, actual, expected == actual))
    timings["compare"] = (time.perf_counter() - start) * 1000

    start = time.perf_counter()
    counts = Counter(actual for _, _, actual, _ in checks)
    timings["summary"] = (time.perf_counter() - start) * 1000
    assert sum(counts.values()) == case.cell_count, "汇总格数必须等于压力集格数"
    return VariantRun(case, checks, timings)


@pytest.fixture(scope="module")
def stress_runs() -> tuple[VariantRun, ...]:
    """四个变体只跑一次，正确性用例与报告用例共用同一批实测数据。"""
    tracemalloc.start()
    runs = tuple(run_variant(build_case(variant)) for variant in ALL_VARIANTS)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    for run in runs:
        run.timings["peak_bytes"] = peak
    return runs


@pytest.mark.parametrize("variant", ALL_VARIANTS)
def test_stress_2000_cells_correct(stress_runs: tuple[VariantRun, ...], variant: str) -> None:
    """每个变体 2000 格逐格相等；列序行序与缺侧都不能造成静默错配。"""
    run = next(item for item in stress_runs if item.case.variant == variant)
    assert run.case.cell_count == CELL_COUNT == 2000
    assert len(run.checks) == CELL_COUNT
    assert not run.incorrect, f"{variant} 存在错配格：{run.incorrect[:5]}"


def test_stress_pending_sets_match_generated_boundary(stress_runs: tuple[VariantRun, ...]) -> None:
    """缺列 / 缺行 / 同键多行的边界必须被存在性先检捕获。"""
    for run in stress_runs:
        case = run.case
        existence = existence_check(case.left_rows, case.right_rows, case.published_rows)
        assert existence.pending == case.expected_pending, (
            f"{case.variant} 待判定集合不符："
            f"多={sorted(existence.pending - case.expected_pending)[:3]} "
            f"少={sorted(case.expected_pending - existence.pending)[:3]}"
        )


def test_stress_timing_written_to_report(stress_runs: tuple[VariantRun, ...]) -> None:
    """把实测耗时与峰值内存写进 reports/stress-kernel.md。"""
    total_cells = sum(run.case.cell_count for run in stress_runs)
    segment_ms = {
        name: sum(run.timings[name] for run in stress_runs)
        for name in ("existence", "align", "compare", "summary")
    }
    total_ms = sum(segment_ms.values())
    ms_per_cell = total_ms / total_cells
    assert ms_per_cell < MAX_MS_PER_CELL, (
        f"耗时 {ms_per_cell:.4f} ms/格 超过上限 {MAX_MS_PER_CELL} ms/格"
    )

    peak_bytes = max(run.timings["peak_bytes"] for run in stress_runs)
    bytes_per_cell = peak_bytes / total_cells
    extrapolated = int(100 * 1024 * 1024 / bytes_per_cell) if bytes_per_cell else 0

    lines = [
        "# 对拍内核压力档（T38）",
        "",
        "数据来源：`tests/stress/generator.py`，固定种子 20261121，"
        "4 变体 × 2000 格。**生成器数据不得用于准确率声明**；"
        "准确率只在人工标注金标准上评测（见 `reports/gold-matrix.md`）。",
        "",
        "## 正确性",
        "",
        "| 变体 | 格数 | 逐格相等 | 待判定格 | 结论 |",
        "|---|---:|---:|---:|---|",
    ]
    for run in stress_runs:
        case = run.case
        existence = existence_check(case.left_rows, case.right_rows, case.published_rows)
        lines.append(
            f"| {case.variant} | {case.cell_count} | {run.correct_count} | "
            f"{len(existence.pending)} | {'全等' if not run.incorrect else '存在错配'} |"
        )
    lines.extend(
        [
            "",
            "## 耗时（4 变体合计）",
            "",
            f"合计 {total_cells} 格，总耗时 {total_ms:.3f} ms，"
            f"平均 **{ms_per_cell:.4f} ms/格**（上限 {MAX_MS_PER_CELL:.1f} ms/格）。",
            "",
            "| 阶段 | 耗时 ms | ms/格 |",
            "|---|---:|---:|",
        ]
    )
    for name, label in (
        ("existence", "存在性先检"),
        ("align", "全列对齐"),
        ("compare", "逐格比较"),
        ("summary", "汇总"),
    ):
        lines.append(f"| {label} | {segment_ms[name]:.3f} | {segment_ms[name] / total_cells:.4f} |")
    lines.extend(
        [
            "",
            f"峰值内存 {peak_bytes / 1024:.1f} KiB（tracemalloc，四变体累计运行期峰值），"
            f"折合 {bytes_per_cell:.1f} B/格。按 100 MiB 预算线性外推约 {extrapolated} 格"
            "（外推值，非实测上限）。",
            "",
        ]
    )
    report_path = PROJECT_ROOT / "reports" / "stress-kernel.md"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text("\n".join(lines), encoding="utf-8")
    assert "ms/格" in report_path.read_text(encoding="utf-8")
