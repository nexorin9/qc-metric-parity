"""文件投递适配器的版式鲁棒性自检（T15）。

覆盖多表头、合并单元格、UTF-8 BOM、GB18030、脏行原因、
缺列只影响该指标、未识别列计数；样例在 tmp_path 现造，不污染 tests/samples。
"""

from __future__ import annotations

import csv
import io

import pytest
from openpyxl import Workbook

from qc_metric_parity.adapters import file_drop as fd
from qc_metric_parity.adapters.base import MetricAdapter, MetricCellRow
from qc_metric_parity.adapters.file_drop import (
    FileDropAdapter,
    read_platform_values,
    read_platform_values_xlsx,
)
from qc_metric_parity.common.errors import EncodingError, FieldMissingError, PermissionError

ALIASES = {"出院人次": "出院人次", "手术人次": "手术人次", "平均住院日": "平均住院日"}


def write_xlsx(tmp_path, name, rows, merges=()):
    workbook = Workbook()
    sheet = workbook.active
    for row in rows:
        sheet.append(row)
    for cell_range in merges:
        sheet.merge_cells(cell_range)
    path = tmp_path / name
    workbook.save(path)
    return path


def write_csv(tmp_path, name, rows, encoding="utf-8-sig"):
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerows(rows)
    path = tmp_path / name
    path.write_bytes(buffer.getvalue().encode(encoding))
    return path


def test_multi_header_xlsx_finds_real_header(tmp_path):
    path = write_xlsx(
        tmp_path,
        "multi.xlsx",
        [
            ["2026年9月省级质控指标公布值（脱敏）"],
            ["供各医疗机构核对，非本院数据"],
            ["指标编号", "统计期间", "科室", "出院人次", "手术人次"],
            ["QC-MR-01", "2026-09", "内科", 4, 2],
            ["QC-MR-01", "2026-09", "外科", 7, 3],
        ],
    )
    snapshot = read_platform_values_xlsx(path, ALIASES)
    assert snapshot.header_row == 2
    assert snapshot.encoding == "xlsx"
    assert [record.dept for record in snapshot.records] == ["内科", "外科"]
    assert snapshot.records[0].values == {"出院人次": 4.0, "手术人次": 2.0}


def test_merged_cells_are_filled_down_and_right(tmp_path):
    path = write_xlsx(
        tmp_path,
        "merged.xlsx",
        [
            ["指标编号", "统计期间", "科室", "出院人次", "手术人次"],
            ["QC-MR-01", "2026-09", "内科", 4, 2],
            [None, "2026-09", "外科", 7, 3],
        ],
        merges=("A2:A3",),
    )
    snapshot = read_platform_values_xlsx(path, ALIASES)
    assert [record.dept for record in snapshot.records] == ["内科", "外科"]
    assert {record.metric_code for record in snapshot.records} == {"QC-MR-01"}
    assert snapshot.merged_filled >= 1


def test_gb18030_csv_reads_rare_character_without_mojibake(tmp_path):
    path = write_csv(
        tmp_path,
        "gb.csv",
        [
            ["指标编号", "统计期间", "科室", "出院人次"],
            ["QC-MR-01", "2026-09", "中医科（禤）", "6.25"],
        ],
        encoding="gb18030",
    )
    snapshot = read_platform_values(path, ALIASES)
    assert snapshot.encoding == "gb18030"
    assert snapshot.records[0].dept == "中医科（禤）"
    assert snapshot.records[0].values["出院人次"] == 6.25


def test_utf8_bom_is_stripped(tmp_path):
    path = write_csv(
        tmp_path,
        "bom.csv",
        [["指标编号", "统计期间", "科室", "出院人次"], ["QC-MR-01", "2026-09", "内科", "4"]],
        encoding="utf-8-sig",
    )
    snapshot = read_platform_values(path, ALIASES)
    assert snapshot.encoding == "utf-8-sig"
    assert snapshot.header_row == 0
    assert snapshot.records[0].metric_code == "QC-MR-01"


def test_missing_header_column_raises_field_missing(tmp_path):
    path = write_xlsx(
        tmp_path,
        "no_dept.xlsx",
        [
            ["指标编号", "统计期间", "出院人次"],
            ["QC-MR-01", "2026-09", 4],
        ],
    )
    with pytest.raises(FieldMissingError) as caught:
        read_platform_values_xlsx(path, ALIASES)
    assert caught.value.code == "E_FIELD_MISSING"
    assert "科室" in str(caught.value)
    assert caught.value.hint


def test_row_level_missing_column_only_marks_that_metric(tmp_path):
    """某行缺科室只把该指标标「口径不可解析」，其余指标照常产出。"""
    path = write_xlsx(
        tmp_path,
        "partial.xlsx",
        [
            ["指标编号", "统计期间", "科室", "出院人次"],
            ["QC-MR-01", "2026-09", "", 4],
            ["QC-MR-02", "2026-09", "外科", 7],
        ],
    )
    adapter = FileDropAdapter(path, ALIASES, caliber_version="v2026.09")
    rows = adapter.fetch()
    snapshot = adapter.snapshot
    assert snapshot is not None
    assert {row.metric_code for row in rows} == {"QC-MR-02"}
    assert len(snapshot.unresolvable_metrics) == 1
    assert snapshot.unresolvable_metrics[0]["metric_code"] == "QC-MR-01"
    assert "口径不可解析" in snapshot.issues[0].reason


def test_unrecognized_columns_are_counted(tmp_path):
    path = write_xlsx(
        tmp_path,
        "extra.xlsx",
        [
            ["指标编号", "统计期间", "科室", "出院人次", "备注说明", ""],
            ["QC-MR-01", "2026-09", "内科", 4, "手工补记", ""],
        ],
    )
    snapshot = read_platform_values_xlsx(path, ALIASES)
    assert snapshot.unrecognized_column_count == 2
    assert "备注说明" in snapshot.unmapped_columns
    assert any("空列名" in name for name in snapshot.unmapped_columns)


def test_dirty_rows_record_reasons_without_silent_drop(tmp_path):
    path = write_xlsx(
        tmp_path,
        "dirty.xlsx",
        [
            ["指标编号", "统计期间", "科室", "出院人次"],
            ["QC-MR-01", "2026-09", "内科", 4],
            ["QC-MR-01", "2026-09", "内科", 5],  # 重复行
            ["QC-MR-02", "2026-09", "外科", ""],  # 空值
            ["QC-MR-03", "2026-09", "x" * 300, 1],  # 超长
        ],
    )
    snapshot = read_platform_values_xlsx(path, ALIASES)
    reasons = [issue.reason for issue in snapshot.issues]
    assert any("重复行" in reason for reason in reasons)
    assert any("空值" in reason for reason in reasons)
    assert any("超长" in reason for reason in reasons)
    assert snapshot.dirty_row_count >= 3
    assert any(record.metric_code == "QC-MR-02" and record.values["出院人次"] is None for record in snapshot.records)


def test_undecodable_file_maps_encoding_error(tmp_path):
    path = tmp_path / "broken.csv"
    path.write_bytes(b"\xff\xfe\x80\x81\x82")
    with pytest.raises(EncodingError) as caught:
        read_platform_values(path, ALIASES)
    assert caught.value.code == "E_ENCODING"
    assert "UTF-8" in caught.value.hint


def test_unreadable_file_maps_permission_error(tmp_path, monkeypatch):
    path = write_csv(tmp_path, "locked.csv", [["指标编号", "统计期间", "科室"]])
    monkeypatch.setattr(fd.os, "access", lambda *_args: False)
    with pytest.raises(PermissionError) as caught:
        read_platform_values(path, ALIASES)
    assert caught.value.code == "E_PERMISSION_DENIED"
    assert "读取权限" in caught.value.hint


def test_adapter_implements_protocol_and_preserves_none(tmp_path):
    path = write_csv(
        tmp_path,
        "rows.csv",
        [
            ["指标编号", "统计期间", "科室", "出院人次", "手术人次"],
            ["QC-MR-01", "2026-09", "内科", "4", ""],
        ],
        encoding="utf-8",
    )
    adapter = FileDropAdapter(path, ALIASES, caliber_version="v2026.09", source_side="platform")
    assert isinstance(adapter, MetricAdapter)
    assert adapter.name == "file_drop"
    rows = adapter.fetch()
    assert rows == [
        MetricCellRow("QC-MR-01", "v2026.09", "2026-09", "内科", "出院人次", 4.0, "platform"),
        MetricCellRow("QC-MR-01", "v2026.09", "2026-09", "内科", "手术人次", None, "platform"),
    ]
