"""文件投递适配器：读平台公布值快照（xlsx / csv）。

上级质控中心下发的快照**版式每次都变**，这是现场最常见的取数形态，也是最脏的输入。
本适配器处理四类现场坑：

1. **多表头** —— 前若干行是标题与期次说明，不是列名；列名行需自动识别
2. **合并单元格** —— 值只出现在左上角，需向下向右填充（xlsx 按合并区域展开）
3. **编码** —— UTF-8 BOM 与 GB18030 生僻字都要能读
4. **脏行** —— 缺列、空值、空列名、重复行、超长字段；逐行记原因，**脏行不静默丢弃**

必需列（指标编号 / 统计期间 / 科室）在**列名行**缺失时是整份文件的版式错误，
抛 ``FieldMissingError``；在**某一行**缺值时只把该指标标「口径不可解析」，
记录到 ``PlatformSnapshot.unresolvable_metrics`` 并继续处理其余指标 —— 不猜、也不整表失败。

列名 → 口径维度的映射按**列名**匹配，映射不上的数值列归入「未识别列」并计数。
公开入口：

* ``read_platform_values``        csv / 文本快照
* ``read_platform_values_xlsx``   xlsx 快照（可注入 seam）
* ``FileDropAdapter``             实现 ``MetricAdapter`` 协议的统一取数口
"""

from __future__ import annotations

import csv
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

from ..common.errors import (
    EncodingError,
    FieldMissingError,
    InputError,
    PermissionError,
)
from ..common.logging import log_event
from .base import MetricCellRow

REQUIRED_COLUMNS: tuple[str, ...] = ("指标编号", "统计期间", "科室")
KEY_COLUMNS: tuple[str, ...] = ("指标编号", "统计期间")
HEADER_SEARCH_LIMIT = 12
MAX_FIELD_LENGTH = 200
MAX_ROWS = 100_000


@dataclass(frozen=True)
class PlatformRecord:
    """平台公布值的一行（指标 × 期间 × 科室 + 各维度取值）。"""

    metric_code: str
    period: str
    dept: str
    values: dict[str, float | None]
    row_no: int


@dataclass(frozen=True)
class InputIssue:
    """一行脏数据的原因记录（脏行不静默丢弃）。"""

    row_no: int
    reason: str
    detail: str


@dataclass
class PlatformSnapshot:
    """一次文件投递读取的完整结果。"""

    records: list[PlatformRecord] = field(default_factory=list)
    issues: list[InputIssue] = field(default_factory=list)
    encoding: str = ""
    header_row: int = 0
    unmapped_columns: list[str] = field(default_factory=list)
    merged_filled: int = 0
    #: 行级缺必需列时，只把该指标标「口径不可解析」，不阻断其余指标。
    unresolvable_metrics: list[dict[str, str]] = field(default_factory=list)

    @property
    def dirty_row_count(self) -> int:
        return len(self.issues)

    @property
    def unrecognized_column_count(self) -> int:
        """映射不上的数值列计数（含空列名）。"""
        return len(self.unmapped_columns)

    def by_dept(self) -> dict[tuple[str, str, str], PlatformRecord]:
        return {(r.metric_code, r.period, r.dept): r for r in self.records}


def _check_readable(path: Path) -> None:
    """权限失败也是可观测的一类：不能把「读不到」伪装成「文件为空」。"""
    if not os.access(path, os.R_OK):
        raise PermissionError(
            f"投递文件不可读：{path.name}",
            hint="请检查文件权限与所属用户；只读账号至少需要该投递目录的读取权限",
        )


def read_text(path: str | Path) -> tuple[str, str]:
    """读文本文件并识别编码（UTF-8 BOM / GB18030）。"""
    file_path = Path(path)
    if not file_path.is_file():
        raise InputError(
            f"文件不存在：{file_path}",
            code="E_INPUT_EMPTY",
            hint="请检查投递目录下的文件名与路径",
        )
    _check_readable(file_path)
    raw = file_path.read_bytes()
    if not raw.strip():
        raise InputError(
            f"文件为空：{file_path}",
            code="E_INPUT_EMPTY",
            hint="平台公布的快照可能是空文件，请确认下发版本",
        )
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return raw.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    raise EncodingError(
        f"文件编码无法识别：{file_path.name}（已尝试 utf-8-sig / gb18030）",
        hint="已归入编码错误，不做猜测解码；请将文件另存为 UTF-8 或 GB18030 后重新投递",
    )


def detect_header_row(rows: Sequence[Sequence[str]]) -> int:
    """自动识别列名行。

    规则：在前若干行里，找到**同时含有全部必需列名**的那一行；
    找不到就退回第 0 行（并由调用方按「缺必需列」处理）。
    """
    for index, row in enumerate(rows[:HEADER_SEARCH_LIMIT]):
        cells = [str(cell).strip() for cell in row if cell is not None]
        if all(any(required in cell for cell in cells) for required in REQUIRED_COLUMNS):
            return index
    return 0


def _to_number(raw: Any) -> float | None:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _find_column(header: Sequence[str], *aliases: str) -> int | None:
    """按列名找列；先精确匹配，再退到包含匹配（兼容「指标编号（或指标名）」）。"""
    for index, cell in enumerate(header):
        if cell in aliases:
            return index
    for index, cell in enumerate(header):
        if any(alias in cell for alias in aliases):
            return index
    return None


def _snapshot_from_rows(
    rows: Sequence[Sequence[Any]],
    alias_map: Mapping[str, str],
    required_columns: tuple[str, ...] = REQUIRED_COLUMNS,
    *,
    encoding: str,
) -> PlatformSnapshot:
    """CSV 与 xlsx 共用的解析内核：多表头 → 列名映射 → 逐行脏数据登记。"""
    snapshot = PlatformSnapshot(encoding=encoding)
    if not rows:
        raise InputError("文件没有可读内容", code="E_INPUT_EMPTY")

    header_index = detect_header_row(rows)
    snapshot.header_row = header_index
    header = ["" if cell is None else str(cell).strip() for cell in rows[header_index]]

    missing_required = [name for name in required_columns if not any(name in cell for cell in header)]
    if missing_required:
        # 列名行缺必需列是整份文件的版式错误，必须与「某一行缺值」区分开。
        raise FieldMissingError(
            f"列名行缺少必需列 {missing_required}（第 {header_index + 1} 行列名为 {header}）",
            hint="平台快照版式可能已变更，请与信息科确认列名或更新列名映射表",
        )

    metric_idx = _find_column(header, "指标编号", "指标名")
    period_idx = _find_column(header, "统计期间", "期间")
    dept_idx = _find_column(header, "科室")
    key_column_indexes = {
        name: index
        for name, index in (
            ("指标编号", metric_idx),
            ("统计期间", period_idx),
        )
        if index is not None
    }

    # 列名 → 维度键；映射不上的记为未识别列（含空列名）
    key_indexes = set(key_column_indexes.values()) | ({dept_idx} if dept_idx is not None else set())
    column_map: dict[int, str] = {}
    for index, cell in enumerate(header):
        if index in key_indexes:
            continue  # 键列不是数值列，不参与维度映射
        if not cell:
            snapshot.unmapped_columns.append(f"（空列名，第 {index + 1} 列）")
            continue
        dimension = alias_map.get(cell)
        if dimension is None:
            for alias, candidate in alias_map.items():
                if alias in cell:
                    dimension = candidate
                    break
        if dimension is None:
            snapshot.unmapped_columns.append(cell)
            continue
        column_map[index] = dimension

    carried: dict[str, str] = {}
    seen: set[tuple[str, str, str]] = set()
    for row_number, row in enumerate(rows[header_index + 1 :], start=header_index + 2):
        if row_number > MAX_ROWS:
            break
        cells = ["" if cell is None else str(cell) for cell in row]
        if not any(cell.strip() for cell in cells):
            continue
        overlong = [(index + 1, len(cell)) for index, cell in enumerate(cells) if len(cell) > MAX_FIELD_LENGTH]
        if overlong:
            snapshot.issues.append(
                InputIssue(row_no=row_number, reason="字段超长", detail=f"超限列与长度：{overlong}")
            )
            continue
        # 字段数不足（尾列整段缺失）的残缺行：记原因后**整行跳过**。
        # 不能补空串后当成一个「全维度为空」的正常行 —— 那会让一个根本没有值
        # 的脏行变成 6 个「不可判定」格，污染差异矩阵的科室集合与格数。
        # 字段数**超出**列名行同样是版式错误，一并跳过。
        if len(cells) != len(header):
            snapshot.issues.append(
                InputIssue(
                    row_no=row_number,
                    reason="字段数与列名行不一致",
                    detail=f"实际 {len(cells)} 个字段，列名行 {len(header)} 个（残缺行已跳过，不补空值）",
                )
            )
            continue

        # 合并单元格：键列空则沿用上一行的值（值只写在左上角）
        merged_filled = False
        for key, index in key_column_indexes.items():
            if not cells[index].strip():
                if key in carried:
                    cells[index] = carried[key]
                    merged_filled = True
                else:
                    snapshot.issues.append(
                        InputIssue(
                            row_no=row_number,
                            reason=f"行级缺必需列「{key}」→ 口径不可解析",
                            detail="该行无法归属到指标与期间；只标记该指标，不阻断其余行",
                        )
                    )
                    snapshot.unresolvable_metrics.append(
                        {
                            "metric_code": cells[metric_idx].strip() if metric_idx is not None else "",
                            "period": cells[period_idx].strip() if period_idx is not None else "",
                            "reason": f"行级缺必需列「{key}」",
                        }
                    )
                    cells = []
                    break
        if not cells:
            continue
        if merged_filled:
            snapshot.merged_filled += 1
        for key, index in key_column_indexes.items():
            carried[key] = cells[index].strip()

        metric_code = cells[metric_idx].strip() if metric_idx is not None else ""
        period = cells[period_idx].strip() if period_idx is not None else ""
        dept = cells[dept_idx].strip() if dept_idx is not None else ""
        if not dept:
            reason = "行级缺必需列「科室」→ 口径不可解析"
            snapshot.issues.append(
                InputIssue(row_no=row_number, reason=reason, detail="该行无法定位到科室")
            )
            snapshot.unresolvable_metrics.append(
                {"metric_code": metric_code, "period": period, "reason": "行级缺必需列「科室」"}
            )
            continue

        identity = (metric_code, period, dept)
        if identity in seen:
            snapshot.issues.append(
                InputIssue(row_no=row_number, reason="重复行", detail=f"重复键：{identity}")
            )
            continue
        seen.add(identity)

        values: dict[str, float | None] = {}
        for index, dimension in column_map.items():
            raw_value = cells[index].strip()
            if not raw_value:
                snapshot.issues.append(
                    InputIssue(
                        row_no=row_number,
                        reason=f"维度「{dimension}」为空值",
                        detail="值列为空，保留该行但值记为 None，不与 0 折叠",
                    )
                )
            values[dimension] = _to_number(raw_value)

        snapshot.records.append(
            PlatformRecord(
                metric_code=metric_code,
                period=period,
                dept=dept,
                values=values,
                row_no=row_number,
            )
        )
    return snapshot


def read_platform_values(
    path: str | Path,
    alias_map: dict[str, str],
    required_columns: tuple[str, ...] = REQUIRED_COLUMNS,
) -> PlatformSnapshot:
    """读 CSV 平台公布值快照；``alias_map`` 为平台列名 → 指标维度键。"""
    text, encoding = read_text(path)
    rows = [list(row) for row in csv.reader(text.splitlines())]
    return _snapshot_from_rows(rows, alias_map, required_columns, encoding=encoding)


def _expand_merged_cells(ws: Any) -> tuple[list[list[Any]], int]:
    """把 xlsx 合并区域展开：值只在左上角，向下向右填充。"""
    matrix = [list(row) for row in ws.iter_rows(values_only=True)]
    filled = 0
    merged_ranges = getattr(getattr(ws, "merged_cells", None), "ranges", ())
    for merged in merged_ranges:
        top = matrix[merged.min_row - 1][merged.min_col - 1]
        for row_index in range(merged.min_row - 1, merged.max_row):
            for col_index in range(merged.min_col - 1, merged.max_col):
                if row_index == merged.min_row - 1 and col_index == merged.min_col - 1:
                    continue
                if matrix[row_index][col_index] in (None, ""):
                    matrix[row_index][col_index] = top
                    filled += 1
    return matrix, filled


def read_platform_values_xlsx(
    path: str | Path,
    aliases: Mapping[str, str],
    required_columns: tuple[str, ...] = REQUIRED_COLUMNS,
) -> PlatformSnapshot:
    """读 xlsx 平台公布值快照（``aliases`` 为列名 → 维度键的映射）。

    这是供 conformance 与测试注入的 seam：入参只有路径与映射表，
    内部用 openpyxl 展开合并单元格后走与 CSV 完全相同的解析内核。
    """
    from openpyxl import load_workbook

    file_path = Path(path)
    if not file_path.is_file():
        raise InputError(f"文件不存在：{file_path}", code="E_INPUT_EMPTY")
    _check_readable(file_path)
    workbook = load_workbook(file_path, data_only=True, read_only=False)
    try:
        worksheet = workbook.worksheets[0]
        matrix, filled = _expand_merged_cells(worksheet)
    finally:
        workbook.close()

    snapshot = _snapshot_from_rows(matrix, aliases, required_columns, encoding="xlsx")
    snapshot.merged_filled += filled
    return snapshot


class FileDropAdapter:
    """文件投递适配器，实现 ``MetricAdapter`` 协议。"""

    name = "file_drop"

    def __init__(
        self,
        path: str | Path,
        aliases: Mapping[str, str],
        *,
        caliber_version: str = "",
        source_side: str = "platform",
        required_columns: tuple[str, ...] = REQUIRED_COLUMNS,
    ) -> None:
        self.path = Path(path)
        self.aliases = dict(aliases)
        self.caliber_version = caliber_version
        self.source_side = source_side
        self.required_columns = required_columns
        self.snapshot: PlatformSnapshot | None = None

    def fetch(self) -> list[MetricCellRow]:
        """读取快照并产出统一结构行；失败抛分类异常，不返回半截数据。"""
        if self.path.suffix.lower() in (".xlsx", ".xlsm"):
            snapshot = read_platform_values_xlsx(self.path, self.aliases, self.required_columns)
        else:
            snapshot = read_platform_values(self.path, self.aliases, self.required_columns)
        self.snapshot = snapshot

        rows: list[MetricCellRow] = []
        for record in snapshot.records:
            for dimension, value in record.values.items():
                rows.append(
                    MetricCellRow(
                        metric_code=record.metric_code,
                        caliber_version=self.caliber_version,
                        period=record.period,
                        dept=record.dept,
                        dimension=dimension,
                        value=value,
                        source_side=self.source_side,
                    )
                )
        log_event(
            "file_drop.fetch.ok",
            file_name=self.path.name,
            row_count=len(rows),
            encoding=snapshot.encoding,
            unrecognized_columns=snapshot.unrecognized_column_count,
            unresolvable_metrics=len(snapshot.unresolvable_metrics),
        )
        return rows
