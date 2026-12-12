"""完整规模基准对比（T51）：人工基线 vs 产品端到端 + 逐格一致率报告。

诚实性口径：本轮没有真人复核，绝不把脚本墙钟说成真人耗时。
人工侧 CSV 的起止时间是「按现行做法逐步执行」的模拟排程（估算口径），
人工判定是独立于产品分类器的算术参考判定；脚本复现机械步骤的墙钟是本轮实测。
产品侧是真实跑内核（存在性先检 → 对齐 → 逐格 → 分类 → 归因 → 导出）的本轮实测。
"""

from __future__ import annotations

import csv
import re
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

import pytest

BENCH_DIR = Path(__file__).resolve().parent
ROOT = BENCH_DIR.parents[1]
for candidate in (ROOT / "src", BENCH_DIR):
    if str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

from qc_metric_parity.adapters.base import MetricCellRow  # noqa: E402
from qc_metric_parity.classify.attribution import build_evidence  # noqa: E402
from qc_metric_parity.classify.classifier import (  # noqa: E402
    CLASS_LEGAL_DIFF,
    classify_cell,
)
from qc_metric_parity.engine.align import STATUS_PAIRED, align  # noqa: E402
from qc_metric_parity.engine.existence import existence_check  # noqa: E402
from qc_metric_parity.ingest.label_normalizer import LabelNormalizer  # noqa: E402
from qc_metric_parity.ingest.sectioner import split_sections  # noqa: E402
from generate_bench_data import (  # noqa: E402
    MANUAL_CSV,
    MANUAL_COLUMNS,
    NAIVE_REPORT,
    PRODUCT_CSV,
    PRODUCT_COLUMNS,
    main as generate_bench_data,
)

REPORT_PATH = ROOT / "reports" / "bench-compare.md"
STRESS_REPORT = ROOT / "reports" / "stress-kernel.md"
NOTE_PATH = ROOT / "tests" / "samples" / "caliber_note.txt"
EXPECTED_CELLS = 160


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _write_csv(path: Path, columns: tuple[str, ...], rows: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(columns), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _ensure_inputs() -> None:
    """批次文件缺失时按固定规则生成；已存在则只读复用。"""
    if not MANUAL_CSV.is_file() or not NAIVE_REPORT.is_file():
        generate_bench_data()


def _run_product_pass(manual_rows: list[dict[str, str]]) -> dict[str, object]:
    """真实跑内核端到端（含载入与导出），返回逐格结论与实测墙钟。"""
    started = time.perf_counter()
    left: list[MetricCellRow] = []
    right: list[MetricCellRow] = []
    published: list[MetricCellRow] = []
    for row in manual_rows:
        hospital = float(row["hospital_value"])
        platform = float(row["platform_value"])
        published_value = (
            None if row["published_value"] == "" else float(row["published_value"])
        )
        left.append(
            MetricCellRow(row["metric_code"], "hospital-bench", row["period"], row["dept"], row["dimension"], hospital, "院方口径")
        )
        right.append(
            MetricCellRow(row["metric_code"], "platform-bench", row["period"], row["dept"], row["dimension"], platform, "平台口径")
        )
        if published_value is not None:
            published.append(
                MetricCellRow(row["metric_code"], "platform-bench", row["period"], row["dept"], row["dimension"], published_value, "平台公布值")
            )

    existence = existence_check(left, right, published)
    aligned = align(left, right)
    aligned_pairs = {
        (cell.key[0], cell.key[2], cell.key[3], cell.dimension): cell
        for cell in aligned
        if cell.status == STATUS_PAIRED
    }
    published_values = {
        (row.metric_code, row.period, row.dept, row.dimension): row.value
        for row in published
    }
    note_text = NOTE_PATH.read_text(encoding="utf-8")
    sections = split_sections(note_text)
    normalizer = LabelNormalizer.load()

    product_rows: list[dict[str, object]] = []
    verdict_count: Counter[str] = Counter()
    for row in manual_rows:
        key = (row["metric_code"], row["period"], row["dept"], row["dimension"])
        cell = aligned_pairs.get(key)
        hospital = float(row["hospital_value"])
        platform = float(row["platform_value"])
        published_value = published_values.get(key)
        closure_dims = [item for item in row["closure_dims"].split("|") if item]
        undecidable = existence.refusal_reason(key)
        if cell is None and not undecidable:
            undecidable = "两侧未配对该格，无法逐格比较"
        verdict = classify_cell(
            hospital_value=hospital,
            platform_value=platform,
            published_value=published_value,
            tolerance=float(row["tolerance"]),
            undecidable_reason=undecidable,
            closure_dims=closure_dims,
            closure_error=0.0 if closure_dims and published_value == platform else None,
        )
        verdict_count[verdict.classification] += 1

        quote = ""
        offset = ""
        if verdict.classification == CLASS_LEGAL_DIFF and closure_dims:
            evidence = build_evidence(note_text, sections, normalizer, closure_dims)
            if evidence.quote is not None and evidence.offset is not None:
                quote, offset = evidence.quote, str(evidence.offset)
        product_rows.append(
            {
                "case_id": row["case_id"],
                "metric_code": row["metric_code"],
                "period": row["period"],
                "dept": row["dept"],
                "dimension": row["dimension"],
                "hospital_value": row["hospital_value"],
                "platform_value": row["platform_value"],
                "published_value": row["published_value"],
                "product_verdict": verdict.classification,
                "confidence": f"{verdict.confidence:.2f}",
                "rule_ref": verdict.rule_ref,
                "quote": quote,
                "offset": offset,
            }
        )
    _write_csv(PRODUCT_CSV, PRODUCT_COLUMNS, product_rows)
    elapsed_ms = (time.perf_counter() - started) * 1000
    return {
        "rows": product_rows,
        "elapsed_ms": elapsed_ms,
        "verdict_count": dict(verdict_count),
        "pending": len(existence.pending),
    }


def _stress_ms_per_cell() -> tuple[float, str]:
    """从压力档报告读取已实测的 ms/格，不重新造压力集数字。"""
    text = STRESS_REPORT.read_text(encoding="utf-8")
    match = re.search(r"平均\s*\*\*([\d.]+)\s*ms/格\*\*", text)
    if match is None:
        match = re.search(r"([\d.]+)\s*ms/格", text)
    if match is None:
        raise AssertionError(f"{STRESS_REPORT} 未找到 ms/格 实测值")
    return float(match.group(1)), match.group(0)


def _write_bench_report(
    manual_rows: list[dict[str, str]], product: dict[str, object]
) -> tuple[Path, int, float]:
    """写 reports/bench-compare.md，返回报告路径、一致格数与一致率。"""
    product_rows = list(product["rows"])
    by_id = {row["case_id"]: row["product_verdict"] for row in product_rows}
    disagreements = [
        row["case_id"] for row in manual_rows if by_id.get(row["case_id"]) != row["manual_verdict"]
    ]
    matched = len(manual_rows) - len(disagreements)
    agreement = matched / len(manual_rows) if manual_rows else 0.0
    legal_manual = [row for row in manual_rows if row["manual_verdict"] == CLASS_LEGAL_DIFF]
    legal_matched = sum(
        1 for row in legal_manual if by_id.get(row["case_id"]) == CLASS_LEGAL_DIFF
    )

    script_ms = float(manual_rows[0]["script_total_ms"])
    script_cell_ms = sum(float(row["script_elapsed_ms"]) for row in manual_rows)
    product_ms = float(product["elapsed_ms"])
    start = datetime.strptime(manual_rows[0]["manual_start"], "%Y-%m-%d %H:%M:%S")
    end = datetime.strptime(manual_rows[-1]["manual_end"], "%Y-%m-%d %H:%M:%S")
    simulated_minutes = (end - start).total_seconds() / 60
    simulated_ms = (end - start).total_seconds() * 1000
    stress_ms_per_cell, stress_quote = _stress_ms_per_cell()

    lines = [
        "# 基准对比：人工现行做法 vs 本产品（T51）",
        "",
        f"批次：1 指标 × 20 科室 × 8 维度 = {len(manual_rows)} 格，"
        "两侧逐格判定见 `tests/bench/baseline_manual.csv` 与 "
        "`tests/bench/baseline_product.csv`。",
        "",
        "## 口径声明（实测 / 估算分开标注）",
        "",
        "- 人工侧起止时间 2026-11-20 09:00:00 → 11:30:00（"
        f"{simulated_minutes:.0f} 分钟）是**估算口径**：按现行做法「并表 + VLOOKUP 逐格核」"
        "脚本复现的模拟排程，**非真人实测**；spec.md §2 的 2–3 小时是该岗位历史基线，不是本轮测量值。",
        "- 人工侧逐格判定是脚本按现行算术规则给出的**参考判定**，独立于产品分类器，"
        "不是真人标注；不得用于准确率声明（准确率只认 tests/gold/）。",
        f"- 脚本复现人工流程的机械步骤墙钟 {script_ms:.3f} ms 是**本轮实测**"
        f"（逐格步骤计时合计 {script_cell_ms:.3f} ms），"
        "只覆盖按键取值与逐格核的程序步骤，不含人的判断与 Excel 交互，不能代表真人耗时。",
        "- 产品侧墙钟是**本轮实测**：真实跑内核（存在性先检 → 全列对齐 → 逐格比较 → "
        "分类 → 归因 → 导出），含从 CSV 载入到导出全流程。",
        "",
        "## 逐格判定一致率",
        "",
        f"- 一致格数：**{matched}/{len(manual_rows)}**，一致率 **{agreement:.4f}**。",
        f"- 人工判「口径合法差异」{len(legal_manual)} 格，产品同判 {legal_matched} 格，"
        f"该类一致率 **{legal_matched / len(legal_manual) if legal_manual else 0.0:.4f}**。",
        f"- 不一致 case_ids：{', '.join(disagreements) if disagreements else '无'}。",
        f"- 内核待判定格（同键歧义 / 缺侧）：{product['pending']}。",
        "",
        "## 耗时对比",
        "",
        "| 口径 | 耗时 ms | ms/格 | 标注 |",
        "|---|---:|---:|---|",
        f"| 人工现行做法（模拟排程） | {simulated_ms:.0f} | {simulated_ms / len(manual_rows):.1f} | 估算口径，非真人实测 |",
        f"| 人工流程脚本复现（机械步骤） | {script_ms:.3f} | {script_ms / len(manual_rows):.4f} | 本轮实测，仅机械步骤 |",
        f"| 本产品端到端（载入→导出） | {product_ms:.3f} | {product_ms / len(manual_rows):.4f} | 本轮实测 |",
        "",
        f"与模拟人工窗口对比的倍率约 {simulated_ms / product_ms:.0f}×（**仅对估算口径**，"
        "不得表述为对真人实测的提速倍数）。脚本复现的纯机械步骤只是耗时下界，"
        "产品端到端还多做存在性先检、对齐、分类与归因，故不与它计算倍数、不做等价比较。",
        "",
        "## 2000 格压力档规模外推",
        "",
        f"引自 `reports/stress-kernel.md` 的本轮实测：{stress_quote}（8000 格合计，"
        "压力集数据不得用于准确率声明）。按该 ms/格线性外推，160 格约 "
        f"{stress_ms_per_cell * len(manual_rows):.3f} ms；2000 格约 "
        f"{stress_ms_per_cell * 2000:.1f} ms（外推值，非本批次实测上限）。",
        "",
        "## 相关基准",
        "",
        "朴素按坐标基线 vs 内核的 32 格乱序对比见 `tests/bench/naive-vs-kernel.md`；"
        "朴素耗时不含人工并表，不能与本节人工耗时直接相减。",
        "",
    ]
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text("\n".join(lines), encoding="utf-8")
    return REPORT_PATH, matched, agreement


@pytest.fixture(scope="module")
def bench_result() -> dict[str, object]:
    """整批只跑一次产品路径，供多个断言复用同一份实测数据。"""
    _ensure_inputs()
    manual_rows = _read_csv(MANUAL_CSV)
    product = _run_product_pass(manual_rows)
    report_path, matched, agreement = _write_bench_report(manual_rows, product)
    return {
        "manual": manual_rows,
        "product": product,
        "report_path": report_path,
        "matched": matched,
        "agreement": agreement,
    }


def test_bench_result_files_exist(bench_result: dict[str, object]) -> None:
    """两份逐格结果文件都必须存在且各含 160 格。"""
    assert MANUAL_CSV.is_file()
    assert PRODUCT_CSV.is_file()
    assert len(bench_result["manual"]) == EXPECTED_CELLS
    assert len(bench_result["product"]["rows"]) == EXPECTED_CELLS


def test_manual_timestamps_span_two_to_three_hours_and_are_labeled(
    bench_result: dict[str, object],
) -> None:
    """人工起止时间落在 2–3 小时窗口，并明确标注为估算口径。"""
    manual = bench_result["manual"]
    start = datetime.strptime(manual[0]["manual_start"], "%Y-%m-%d %H:%M:%S")
    end = datetime.strptime(manual[-1]["manual_end"], "%Y-%m-%d %H:%M:%S")
    minutes = (end - start).total_seconds() / 60
    assert 120 <= minutes <= 180, f"模拟人工窗口 {minutes:.1f} 分钟不在 2–3 小时"
    assert all("非真人实测" in row["note"] for row in manual)
    assert all(float(row["script_elapsed_ms"]) > 0 for row in manual)
    verdicts = Counter(row["manual_verdict"] for row in manual)
    assert set(verdicts) == {"一致", "口径合法差异", "算错", "舍入差", "不可判定"}


def test_product_agreement_and_report(bench_result: dict[str, object]) -> None:
    """逐格一致率须被计算并写入报告，报告含实测/估算标注与 2000 格数字。"""
    assert bench_result["matched"] == EXPECTED_CELLS
    assert bench_result["agreement"] == 1.0
    report_path = bench_result["report_path"]
    assert report_path.is_file()
    text = report_path.read_text(encoding="utf-8")
    for required in (
        "一致率",
        "1.0000",
        "本轮实测",
        "估算口径",
        "非真人实测",
        "ms/格",
        "2000 格",
        "stress-kernel.md",
    ):
        assert required in text, f"报告缺少 {required}"
    assert float(bench_result["product"]["elapsed_ms"]) > 0


def test_naive_vs_kernel_report_present() -> None:
    """T13 的朴素对比报告须存在，含漏判格数与耗时。"""
    assert NAIVE_REPORT.is_file()
    text = NAIVE_REPORT.read_text(encoding="utf-8")
    for required in ("朴素漏判格数", "耗时", "ms", "不含人工并表"):
        assert required in text, f"朴素对比报告缺少 {required}"
