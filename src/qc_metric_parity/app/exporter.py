"""差异矩阵导出：xlsx 与 csv（UTF-8 BOM）。

导出列 = 矩阵视图列子集 + 降级标记列，列顺序与 ``diff_table_model.MATRIX_COLUMNS``
完全一致；单元格值来自 ``DiffRow.to_row()``，与界面所见同源，不另造一套字段。

降级标记列在模型不可达时写明原因（「模型不可达，本批归因待人工补」），
差异矩阵本身照常导出 —— 差异是确定性事实，不因模型挂掉而消失。
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Iterable, Sequence

from ..common.errors import OutputError
from ..engine.diff_matrix import DiffRow
from . import copy as copy_module
from .diff_table_model import MATRIX_COLUMNS

__all__ = [
    "DEGRADED_COLUMN",
    "EXPORT_COLUMNS",
    "degraded_marker",
    "export_csv",
    "export_xlsx",
    "export",
]

DEGRADED_COLUMN = "降级标记"
EXPORT_COLUMNS: tuple[str, ...] = tuple(spec.title for spec in MATRIX_COLUMNS) + (
    DEGRADED_COLUMN,
)


def degraded_marker(degraded: bool | str) -> str:
    """把降级开关转成导出列里的可读原因（不是布尔值）。"""
    if degraded is True:
        return copy_module.status_copy("degraded")
    if isinstance(degraded, str):
        return degraded
    return ""


def _export_rows(
    rows: Iterable[DiffRow], degraded: bool | str
) -> list[dict[str, object]]:
    marker = degraded_marker(degraded)
    view_keys = tuple(spec.key for spec in MATRIX_COLUMNS)
    return [
        {spec.title: row.to_row().get(key, "") for spec, key in zip(MATRIX_COLUMNS, view_keys)}
        | {DEGRADED_COLUMN: marker}
        for row in rows
    ]


def _validate_path(path: str | Path) -> Path:
    out_path = Path(path)
    if out_path.suffix.lower() not in {".csv", ".xlsx"}:
        raise OutputError(
            f"不支持的导出格式：{out_path.suffix}",
            code="E_OUTPUT_WRITE",
            hint="请指定 .csv 或 .xlsx 结尾的文件名",
        )
    return out_path


def export_csv(rows: Sequence[DiffRow], path: str | Path, degraded: bool | str = False) -> Path:
    """导出 CSV（UTF-8 BOM，Excel 双击不乱码）。"""
    out_path = _validate_path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with out_path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(EXPORT_COLUMNS))
            writer.writeheader()
            writer.writerows(_export_rows(rows, degraded))
    except OSError as exc:
        raise OutputError(
            f"差异矩阵 CSV 落盘失败：{out_path}（{exc}）",
            code="E_OUTPUT_WRITE",
            hint="请检查导出目录是否可写、文件是否正被 Excel 占用",
        ) from exc
    return out_path


def export_xlsx(rows: Sequence[DiffRow], path: str | Path, degraded: bool | str = False) -> Path:
    """导出 xlsx（列顺序与 CSV、与界面完全一致）。"""
    from openpyxl import Workbook

    out_path = _validate_path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "差异矩阵"
    sheet.append(list(EXPORT_COLUMNS))
    for data in _export_rows(rows, degraded):
        sheet.append([data[name] for name in EXPORT_COLUMNS])
    try:
        workbook.save(out_path)
    except OSError as exc:
        raise OutputError(
            f"差异矩阵 xlsx 落盘失败：{out_path}（{exc}）",
            code="E_OUTPUT_WRITE",
            hint="请检查导出目录是否可写、文件是否正被 Excel 占用",
        ) from exc
    return out_path


def export(rows: Sequence[DiffRow], path: str | Path, degraded: bool | str = False) -> Path:
    """按文件后缀分发导出。"""
    out_path = _validate_path(path)
    if out_path.suffix.lower() == ".csv":
        return export_csv(rows, out_path, degraded)
    return export_xlsx(rows, out_path, degraded)
