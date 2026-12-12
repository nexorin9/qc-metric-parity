"""T36 差异矩阵：逐格清单行数、差值自洽、csv/xlsx 导出、无差异汇总行。"""

from __future__ import annotations

import csv
import math
from pathlib import Path

from openpyxl import load_workbook

from qc_metric_parity.classify.attribution import AttributionEvidence
from qc_metric_parity.classify.classifier import CLASS_MISCALC, RULE_REFS, Verdict
from qc_metric_parity.engine.diff_matrix import (
    DIFF_MATRIX_COLUMNS,
    NO_DIFF_CLASS,
    DiffRow,
    no_diff_row,
    summarize,
    write_matrix_csv,
    write_matrix_xlsx,
)


def _diff_row(hospital: float, published: float, diff: float) -> DiffRow:
    """构造一条差异明细行。"""
    ratio = None if published == 0 else diff / abs(published)
    return DiffRow(
        metric_code="QC-001",
        metric_name="测试指标",
        caliber_version="hospital-2026",
        period="2026-09",
        dept="呼吸内科",
        dimension="enc_count",
        dimension_label="出院人次",
        hospital_value=hospital,
        platform_value=hospital - 1,
        published_value=published,
        diff=diff,
        diff_ratio=ratio,
        verdict=Verdict(CLASS_MISCALC, 0.8, RULE_REFS["R5"], "平台口径无法复现公布值"),
        attribution=AttributionEvidence(("exclude_rule",), "原文引句", 12, "业务校验", True),
    )


def test_csv_rows_equal_diff_cell_count_and_are_self_consistent(tmp_path: Path) -> None:
    """逐格清单行数等于差异格数，差值=两侧相减，差值率=self。"""
    rows = [_diff_row(103, 100, 3), _diff_row(107, 100, 7), _diff_row(121, 100, 21)]
    path = write_matrix_csv(rows, tmp_path / "matrix.csv")
    with path.open(encoding="utf-8-sig", newline="") as handle:
        exported = list(csv.DictReader(handle))

    assert len(exported) == len(rows) == 3
    assert list(exported[0]) == list(DIFF_MATRIX_COLUMNS)
    for source, item in zip(rows, exported):
        assert math.isclose(float(item["差值"]), source.hospital_value - source.published_value)
        assert math.isclose(float(item["差值率"]), source.diff_ratio)
        assert item["依据"] == source.verdict.rule_ref
        assert item["归因引句"] == source.attribution.quote
        assert item["分类"] == CLASS_MISCALC
    assert summarize(rows) == {CLASS_MISCALC: 3}


def test_xlsx_export_has_same_shape_and_values(tmp_path: Path) -> None:
    """xlsx 导出沿用固定列顺序，数据值与 CSV 一致。"""
    rows = [_diff_row(103, 100, 3), _diff_row(107, 100, 7)]
    path = write_matrix_xlsx(rows, tmp_path / "matrix.xlsx")
    workbook = load_workbook(path)
    sheet = workbook.active
    values = list(sheet.values)

    assert [str(value) for value in values[0]] == list(DIFF_MATRIX_COLUMNS)
    assert len(values) == len(rows) + 1
    for source, item in zip(rows, values[1:]):
        row = dict(zip(DIFF_MATRIX_COLUMNS, item))
        assert row["分类"] == source.verdict.classification
        assert row["依据"] == source.verdict.rule_ref
        assert float(row["差值"]) == source.diff


def test_no_diff_result_has_one_summary_row(tmp_path: Path) -> None:
    """两侧完全一致时不导出空文件，而是导出一行「无差异」汇总行。"""
    summary = no_diff_row()
    assert summary["分类"] == NO_DIFF_CLASS
    assert summary["置信度"] == "1.00"
    assert "汇总行" in summary["说明"]
    assert set(summary) == set(DIFF_MATRIX_COLUMNS)

    csv_path = write_matrix_csv([], tmp_path / "empty.csv")
    with csv_path.open(encoding="utf-8-sig", newline="") as handle:
        exported = list(csv.DictReader(handle))
    assert len(exported) == 1
    assert exported[0]["分类"] == NO_DIFF_CLASS

    xlsx_path = write_matrix_xlsx([], tmp_path / "empty.xlsx")
    values = list(load_workbook(xlsx_path).active.values)
    assert len(values) == 2
    assert values[1][DIFF_MATRIX_COLUMNS.index("分类")] == NO_DIFF_CLASS
    assert summarize([]) == {}
