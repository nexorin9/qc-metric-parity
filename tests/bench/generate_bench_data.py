#!/usr/bin/env python3
"""基准对比数据生成（T13 + T51）：乱序小批次与人工基线批次。

本脚本只生成**可复现的批次与脚本复现的人工流程耗时**，不产出准确率证据：
准确率只认人工标注金标准（tests/gold/）。人工起止时间是按现行做法
「并表 + VLOOKUP 逐格核」脚本复现的**估算口径**，不是真人实测耗时；
脚本墙钟是本轮实测的程序执行耗时，两者在报告中分开标注。
"""

from __future__ import annotations

import csv
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Sequence

BENCH_DIR = Path(__file__).resolve().parent
ROOT = BENCH_DIR.parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from qc_metric_parity.adapters.base import MetricCellRow  # noqa: E402
from qc_metric_parity.engine.align import STATUS_PAIRED, align  # noqa: E402
from qc_metric_parity.engine.cellwise import compare_cell  # noqa: E402
from qc_metric_parity.engine.existence import ExistenceKey, existence_check  # noqa: E402
from qc_metric_parity.engine.naive_baseline import naive_compare  # noqa: E402

NAIVE_REPORT = BENCH_DIR / "naive-vs-kernel.md"
MANUAL_CSV = BENCH_DIR / "baseline_manual.csv"
PRODUCT_CSV = BENCH_DIR / "baseline_product.csv"

BENCH_METRIC = "QC-BENCH-01"
BENCH_PERIOD = "2026-09"
NAIVE_DEPTS = tuple(f"D{i:02d}" for i in range(1, 9))
NAIVE_DIMS = ("m1", "m2", "m3", "m4")
NAIVE_LEFT_COL_ORDER = ("m2", "m4", "m1", "m3")
NAIVE_PUBLISHED_COL_ORDER = ("m1", "m4", "m2")  # m3 整列缺失
NAIVE_LEFT_DEPT_ORDER = ("D08", "D07", "D06", "D05", "D04", "D03", "D02", "D01")
NAIVE_PUBLISHED_DEPT_ORDER = ("D05", "D06", "D07", "D08", "D03", "D04", "D02", "D01")
NAIVE_TOLERANCE = 0.0

MANUAL_DEPTS = tuple(f"科室{i:02d}" for i in range(1, 21))
MANUAL_DIMS = tuple(f"dim{i}" for i in range(1, 9))
MANUAL_TOLERANCE = 0.01
MANUAL_START = datetime(2026, 11, 20, 9, 0, 0)
MANUAL_END = datetime(2026, 11, 20, 11, 30, 0)  # 模拟耗时 2.5 小时，估算口径

MANUAL_COLUMNS: tuple[str, ...] = (
    "case_id",
    "metric_code",
    "period",
    "dept",
    "dimension",
    "hospital_value",
    "platform_value",
    "published_value",
    "tolerance",
    "closure_dims",
    "manual_verdict",
    "manual_start",
    "manual_end",
    "script_elapsed_ms",
    "script_total_ms",
    "note",
)
PRODUCT_COLUMNS: tuple[str, ...] = (
    "case_id",
    "metric_code",
    "period",
    "dept",
    "dimension",
    "hospital_value",
    "platform_value",
    "published_value",
    "product_verdict",
    "confidence",
    "rule_ref",
    "quote",
    "offset",
)


@dataclass(frozen=True)
class NaiveBatch:
    """32 格乱序小批次：两侧行序列序不同，含同键多行与缺列。"""

    left: tuple[MetricCellRow, ...]
    right: tuple[MetricCellRow, ...]
    published: tuple[MetricCellRow, ...]
    pending: frozenset[ExistenceKey]


def _naive_value(dept: str, dimension: str) -> float:
    return float(100 + int(dept[1:]) * 10 + int(dimension[1:]))


def build_naive_batch() -> NaiveBatch:
    """构造乱序批次：1 指标 × 8 科室 × 4 维度 = 32 格。

    刻意制造两处真实差异并让朴素按坐标配对刚好把它们配到同值上，
    从而能测出「朴素漏判格数」；另加 1 组同键多行与 1 个整列缺失。
    """
    base = {
        (dept, dim): _naive_value(dept, dim)
        for dept in NAIVE_DEPTS
        for dim in NAIVE_DIMS
    }
    published_values = dict(base)
    published_values[("D03", "m2")] += 1  # 真实差异
    left_values = dict(base)
    left_values[("D04", "m1")] = published_values[("D03", "m2")]  # 让朴素误配成同值

    left = [
        MetricCellRow(BENCH_METRIC, "hospital-bench", BENCH_PERIOD, dept, dim, left_values[(dept, dim)], "院方口径")
        for dim in NAIVE_LEFT_COL_ORDER
        for dept in NAIVE_LEFT_DEPT_ORDER
    ]
    right = [
        MetricCellRow(BENCH_METRIC, "platform-bench", BENCH_PERIOD, dept, dim, base[(dept, dim)], "平台口径")
        for dim in NAIVE_LEFT_COL_ORDER
        for dept in NAIVE_LEFT_DEPT_ORDER
    ]
    published = [
        MetricCellRow(BENCH_METRIC, "platform-bench", BENCH_PERIOD, dept, dim, published_values[(dept, dim)], "平台公布值")
        for dim in NAIVE_PUBLISHED_COL_ORDER
        for dept in NAIVE_PUBLISHED_DEPT_ORDER
    ]
    # 同键多行且取值冲突：内核必须拒判，不静默取一行。
    left.append(
        MetricCellRow(
            BENCH_METRIC, "hospital-bench", BENCH_PERIOD, "D06", "m1",
            left_values[("D06", "m1")] + 7, "院方口径（重复候选）",
        )
    )
    pending = existence_check(left, right, published).pending
    return NaiveBatch(tuple(left), tuple(right), tuple(published), pending)


def _fmt_ms(value: float) -> str:
    return f"{value:.4f}"


def measure_naive_vs_kernel(repeats: int = 50) -> dict[str, object]:
    """实测朴素与内核在同一 32 格批次上的结论与耗时。"""
    batch = build_naive_batch()

    started = time.perf_counter()
    for _ in range(repeats):
        naive = naive_compare(batch.left, batch.published, NAIVE_TOLERANCE)
    naive_ms = (time.perf_counter() - started) * 1000 / repeats

    started = time.perf_counter()
    for _ in range(repeats):
        existence = existence_check(batch.left, batch.right, batch.published)
        aligned = align(batch.left, batch.right)
    kernel_ms = (time.perf_counter() - started) * 1000 / repeats

    published_values = {
        (row.metric_code, row.period, row.dept, row.dimension): row.value
        for row in batch.published
    }
    true_different: set[ExistenceKey] = set()
    for cell in aligned:
        key = (cell.key[0], cell.key[2], cell.key[3], cell.dimension)
        if key in existence.pending:
            continue
        if not compare_cell(cell.left_value, published_values[key], NAIVE_TOLERANCE).within_tolerance:
            true_different.add(key)

    # 朴素按位置配对的结论映射回左侧实体键，才能与内核逐格对照。
    naive_by_left: dict[ExistenceKey, bool] = {}
    for index, cell in enumerate(naive.cells):
        if index >= len(batch.left):
            break
        row = batch.left[index]
        naive_by_left[(row.metric_code, row.period, row.dept, row.dimension)] = cell.matched

    missed = sorted(key for key in true_different if naive_by_left.get(key, False))
    false_alarms = sorted(
        key for key, matched in naive_by_left.items()
        if key not in true_different and key not in existence.pending and not matched
    )
    return {
        "cells": len(NAIVE_DEPTS) * len(NAIVE_DIMS),
        "pending": len(existence.pending),
        "true_different": len(true_different),
        "missed": missed,
        "false_alarms": false_alarms,
        "naive_mismatch": naive.mismatch_count,
        "naive_ms": naive_ms,
        "kernel_ms": kernel_ms,
        "repeats": repeats,
    }


def write_naive_report(data: dict[str, object]) -> Path:
    """把朴素/内核对比结果落盘，标注耗时口径。"""
    missed = list(data["missed"])
    alarms = list(data["false_alarms"])
    lines = [
        "# 朴素按坐标基线 vs 对拍内核（T13）",
        "",
        f"批次：1 指标 × {len(NAIVE_DEPTS)} 科室 × {len(NAIVE_DIMS)} 维度 = "
        f"{data['cells']} 格；两侧行序与列序均打乱，含 1 组同键多行歧义与 1 个整列缺失。",
        "数据由本目录脚本按固定顺序构造，只用于正确性对照与耗时，**不作为准确率证据**。",
        "",
        "## 逐格结论",
        "",
        "| 项目 | 数量 |",
        "|---|---:|",
        f"| 内核判为真实差异的格 | {data['true_different']} |",
        f"| 朴素漏判格数（真实差异被朴素判为一致） | {len(missed)} |",
        f"| 朴素误报格数（一致格被朴素判为差异） | {len(alarms)} |",
        f"| 朴素不一致格数（含错位配对） | {data['naive_mismatch']} |",
        f"| 内核待判定格（同键多行 + 缺列） | {data['pending']} |",
        "",
        "朴素漏判 case（实体键）：" + ("、".join("×".join(item) for item in missed) or "无"),
        "",
        "## 耗时（本轮实测）",
        "",
        f"重复 {data['repeats']} 次取单次均值：朴素 {_fmt_ms(float(data['naive_ms']))} ms，"
        f"内核 {_fmt_ms(float(data['kernel_ms']))} ms。",
        "",
        "| 实现 | 包含环节 | 单次均值 ms |",
        "|---|---|---:|",
        f"| 朴素按坐标 | 加载两侧行 + 按位置逐格比 | {_fmt_ms(float(data['naive_ms']))} |",
        f"| 对拍内核 | 存在性先检 + 全列排序对齐 + 逐格比 | {_fmt_ms(float(data['kernel_ms']))} |",
        "",
        "## 对比口径与注意事项",
        "",
        "- 朴素耗时**不含人工并表与手工排序**：现场 VLOOKUP 流程的耗时见 "
        "`reports/bench-compare.md`，两者不可直接相减。",
        "- 朴素实现按坐标配对，两侧行序/列序一乱就会把不同科室、不同维度的值配到一起；"
        "本批次中它既漏判真实差异，又把一致格误报为差异。",
        "- 以上毫秒数为本轮脚本实测；数据集与判定均由脚本复现，不声称真人耗时或准确率。",
        "",
    ]
    NAIVE_REPORT.write_text("\n".join(lines), encoding="utf-8")
    return NAIVE_REPORT


def _reference_verdict(
    hospital: float | None,
    platform: float | None,
    published: float | None,
    tolerance: float,
    closure_dims: str,
) -> str:
    """按现行人工做法的算术规则独立判定，不调用产品分类器。"""
    if published is None or hospital is None:
        return "不可判定"
    diff = abs(hospital - published)
    if diff <= tolerance:
        return "一致" if diff == 0 else "舍入差"
    if platform is not None and abs(platform - published) <= tolerance and closure_dims:
        return "口径合法差异"
    return "算错"


def build_manual_batch() -> list[dict[str, object]]:
    """构造 160 格批次（1 指标 × 20 科室 × 8 维度），含四类判定。"""
    rows: list[dict[str, object]] = []
    index = 0
    for dept_pos, dept in enumerate(MANUAL_DEPTS):
        for dim_pos, dim in enumerate(MANUAL_DIMS):
            index += 1
            hospital = float(100 + (dept_pos + 1) * 10 + dim_pos + 1)
            platform = hospital
            published = hospital
            closure_dims = ""
            slot = (dept_pos * len(MANUAL_DIMS) + dim_pos) % 40
            if slot == 0:
                published = hospital - 5.0  # 平台口径能复现 → 口径合法差异
                platform = published
                closure_dims = "denominator_window"
            elif slot == 1:
                published = hospital - 7.0  # 平台口径也复现不了 → 算错
            elif slot == 2:
                published = hospital + MANUAL_TOLERANCE / 2  # 舍入差
            elif slot == 3:
                published = None  # 单侧不可用 → 不可判定
            rows.append(
                {
                    "case_id": f"B{index:04d}",
                    "metric_code": BENCH_METRIC,
                    "period": BENCH_PERIOD,
                    "dept": dept,
                    "dimension": dim,
                    "hospital_value": hospital,
                    "platform_value": platform,
                    "published_value": published,
                    "tolerance": MANUAL_TOLERANCE,
                    "closure_dims": closure_dims,
                    "manual_verdict": _reference_verdict(
                        hospital, platform, published, MANUAL_TOLERANCE, closure_dims
                    ),
                }
            )
    return rows


def simulate_manual_pass(rows: list[dict[str, object]]) -> tuple[list[dict[str, object]], float]:
    """脚本复现「并表 + VLOOKUP 逐格核」流程，实测机械步骤墙钟。

    起止时间按现行做法的 2.5 小时窗口线性分配，是**估算口径的模拟时间戳**，
    不是真人操作记录；返回的墙钟只覆盖脚本机械步骤，不含人的判断与 Excel 交互。
    """
    total_seconds = (MANUAL_END - MANUAL_START).total_seconds()
    step = total_seconds / len(rows)
    by_dept: dict[str, dict[str, dict[str, object]]] = {}
    for row in rows:
        by_dept.setdefault(str(row["dept"]), {})[str(row["dimension"])] = row

    started = time.perf_counter()
    enriched: list[dict[str, object]] = []
    for index, row in enumerate(rows):
        begin = time.perf_counter()
        table = by_dept[str(row["dept"])]
        left = table[str(row["dimension"])]
        # VLOOKUP 式按键取两侧值并逐格核，判定已在 build_manual_batch 中独立给出。
        _ = (left["hospital_value"], left["published_value"], left["manual_verdict"])
        elapsed_ms = (time.perf_counter() - begin) * 1000
        start_at = MANUAL_START + timedelta(seconds=index * step)
        end_at = start_at + timedelta(seconds=step)
        enriched.append(
            {
                **row,
                "manual_start": start_at.strftime("%Y-%m-%d %H:%M:%S"),
                "manual_end": end_at.strftime("%Y-%m-%d %H:%M:%S"),
                "script_elapsed_ms": elapsed_ms,
                "note": "脚本复现行做法的估算口径；起止时间为模拟排程，非真人实测",
            }
        )
    wall_ms = (time.perf_counter() - started) * 1000
    for row in enriched:
        row["script_total_ms"] = wall_ms
    return enriched, wall_ms


def _fmt_value(value: object) -> str:
    return "" if value is None else str(value)


def write_manual_csv(rows: Sequence[dict[str, object]]) -> Path:
    """落盘 160 格人工基线 CSV。"""
    with MANUAL_CSV.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(MANUAL_COLUMNS), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({name: _fmt_value(row[name]) for name in MANUAL_COLUMNS})
    return MANUAL_CSV


def main() -> None:
    """生成 T13 对比报告与 T51 人工基线 CSV。"""
    write_naive_report(measure_naive_vs_kernel())
    rows, wall_ms = simulate_manual_pass(build_manual_batch())
    write_manual_csv(rows)
    print(f"已生成：{NAIVE_REPORT}")
    print(f"已生成：{MANUAL_CSV}（{len(rows)} 格，脚本复现墙钟 {wall_ms:.3f} ms）")


if __name__ == "__main__":  # pragma: no cover - 命令行入口
    main()
