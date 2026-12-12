#!/usr/bin/env python3
"""合成临床事件数据集校验（T18）：schema / 类型 / 非空率 / 外键 / 覆盖率。

校验只读数据、不修改数据；任何一项失败都打印错误码与处置提示，退出码非 0。
通过时打印覆盖率报告，供生成脚本的两次运行比对与验收核查。
"""

from __future__ import annotations

import argparse
import csv
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_PATH = PROJECT_ROOT / "scripts"
if str(SCRIPTS_PATH) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_PATH))

from fetch_dataset import (  # noqa: E402
    CSV_FILENAMES,
    DEFAULT_OUTPUT_DIR,
    ENCOUNTER_COUNT,
    EXPECTED_COLUMNS,
)

MIN_ENCOUNTERS = 2000
MIN_DEPARTMENTS = 20
MIN_AVG_DIAGNOSES = 2.0
MIN_NON_NULL_RATE = 1.0
INT_COLUMNS: dict[str, tuple[str, ...]] = {
    "patients": ("birth_year",),
    "encounters": ("days_in_hospital", "needs_supplement", "transfer_in"),
    "diagnoses": ("diag_seq",),
    "orders": (),
}
KEY_COLUMNS: dict[str, str] = {
    "patients": "patient_id",
    "encounters": "enc_id",
    "diagnoses": "diag_id",
    "orders": "order_id",
}


@dataclass
class TableReport:
    """一张表的覆盖率统计。"""

    name: str
    row_count: int
    columns: tuple[str, ...]
    non_null_rate: float
    weak_column: str


@dataclass
class CoverageReport:
    """全量校验结果：通过时含覆盖率，失败时含逐条错误。"""

    directory: Path
    tables: list[TableReport] = field(default_factory=list)
    encounters: int = 0
    departments: int = 0
    diagnoses: int = 0
    avg_diagnoses: float = 0.0
    orders: int = 0
    linked_patients: int = 0
    linked_encounters: int = 0
    errors: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.errors


def _fail(report: CoverageReport, code: str, message: str, hint: str) -> None:
    """收集一条失败（带错误码与提示），不提前中断以便一次报全。"""
    report.errors.append(f"[E_{code}] {message}；提示: {hint}")


def _load_table(directory: Path, name: str, report: CoverageReport) -> list[dict[str, str]]:
    """读取一张表；文件缺失、表头不符、空表都记为失败并返回空列表。"""
    path = directory / CSV_FILENAMES[name]
    if not path.is_file():
        _fail(report, "DATA_FILE_MISSING", f"缺少 {path.name}", "请先运行 scripts/fetch_dataset.py")
        return []
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            columns = tuple(reader.fieldnames or ())
            rows = list(reader)
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        _fail(report, "DATA_ENCODING", f"{path.name} 读取失败：{exc}", "请另存为 UTF-8 编码的 CSV")
        return []
    expected = EXPECTED_COLUMNS[name]
    if columns != expected:
        _fail(
            report,
            "DATA_SCHEMA",
            f"{path.name} 列不符：实际 {list(columns)}，期望 {list(expected)}",
            "列名与列序须与 fetch_dataset.EXPECTED_COLUMNS 一致",
        )
        return []
    if not rows:
        _fail(report, "DATA_EMPTY", f"{path.name} 为空表", "请重新生成数据集")
    report.tables.append(
        TableReport(name, len(rows), columns, _non_null_rate(rows, expected), "")
    )
    return rows


def _non_null_rate(rows: list[dict[str, str]], columns: Sequence[str]) -> float:
    """全部单元格的非空率（空串也算空）。"""
    if not rows or not columns:
        return 0.0
    filled = sum(1 for row in rows for column in columns if (row.get(column) or "").strip())
    return filled / (len(rows) * len(columns))


def _check_types(rows: list[dict[str, str]], name: str, report: CoverageReport) -> None:
    """整数字段必须可解析；主键必须唯一且非空。"""
    for column in INT_COLUMNS[name]:
        bad = sum(1 for row in rows if not _is_int(row.get(column, "")))
        if bad:
            _fail(
                report,
                "DATA_TYPE",
                f"{CSV_FILENAMES[name]}.{column} 有 {bad} 行不是整数",
                "该列须为整数字符串（如 7）",
            )
    key = KEY_COLUMNS[name]
    values = [row.get(key, "") for row in rows]
    if any(not value.strip() for value in values):
        _fail(report, "DATA_SCHEMA", f"{CSV_FILENAMES[name]}.{key} 存在空值", "去标识化主键不得为空")
    duplicated = [value for value, count in Counter(values).items() if count > 1]
    if duplicated:
        _fail(
            report,
            "DATA_SCHEMA",
            f"{CSV_FILENAMES[name]}.{key} 有 {len(duplicated)} 个重复主键",
            "主键须唯一，否则外键无法连接",
        )


def _is_int(value: object) -> bool:
    try:
        int(str(value).strip())
        return True
    except (TypeError, ValueError):
        return False


def _check_foreign_keys(
    patients: list[dict[str, str]],
    encounters: list[dict[str, str]],
    diagnoses: list[dict[str, str]],
    orders: list[dict[str, str]],
    report: CoverageReport,
) -> None:
    """外键可连：就诊→患者、诊断/医嘱→就诊。"""
    patient_ids = {row["patient_id"] for row in patients}
    encounter_ids = {row["enc_id"] for row in encounters}
    unlinked_patients = sum(1 for row in encounters if row["patient_id"] not in patient_ids)
    if unlinked_patients:
        _fail(
            report,
            "DATA_FOREIGN_KEY",
            f"encounters.patient_id 有 {unlinked_patients} 行连不到 patients",
            "请补齐患者表或修正就诊表外键",
        )
    for name, rows in (("diagnoses", diagnoses), ("orders", orders)):
        unlinked = sum(1 for row in rows if row["enc_id"] not in encounter_ids)
        if unlinked:
            _fail(
                report,
                "DATA_FOREIGN_KEY",
                f"{name}.enc_id 有 {unlinked} 行连不到 encounters",
                "请补齐就诊表或修正外键",
            )
    report.linked_patients = len(patient_ids & {row["patient_id"] for row in encounters})
    report.linked_encounters = sum(
        1 for row in diagnoses + orders if row["enc_id"] in encounter_ids
    )


def validate_dataset(directory: str | Path | None = None) -> CoverageReport:
    """校验一个合成数据集目录，返回覆盖率报告（不抛异常，错误写进报告）。"""
    root = Path(directory) if directory else DEFAULT_OUTPUT_DIR
    report = CoverageReport(directory=root)
    tables = {
        name: _load_table(root, name, report)
        for name in EXPECTED_COLUMNS
    }
    for name, rows in tables.items():
        if rows:
            _check_types(rows, name, report)

    for table in report.tables:
        if table.non_null_rate + 1e-12 < MIN_NON_NULL_RATE:
            _fail(
                report,
                "DATA_NULL",
                f"{CSV_FILENAMES[table.name]} 非空率 {table.non_null_rate:.4f} < {MIN_NON_NULL_RATE:.2f}",
                "主键与口径字段不得为空",
            )
        table.weak_column = min(
            table.columns,
            key=lambda column: sum(
                1 for row in tables[table.name] if (row.get(column) or "").strip()
            ),
        )

    encounters = tables["encounters"]
    diagnoses = tables["diagnoses"]
    report.encounters = len(encounters)
    report.departments = len({row["dept_name"] for row in encounters})
    report.diagnoses = len(diagnoses)
    report.avg_diagnoses = len(diagnoses) / len(encounters) if encounters else 0.0
    report.orders = len(tables["orders"])
    if report.encounters < MIN_ENCOUNTERS:
        _fail(
            report,
            "DATA_SCALE",
            f"就诊数 {report.encounters} < {MIN_ENCOUNTERS}",
            "请提高生成规模后重跑",
        )
    if report.departments < MIN_DEPARTMENTS:
        _fail(
            report,
            "DATA_SCALE",
            f"科室数 {report.departments} < {MIN_DEPARTMENTS}",
            "请扩充科室列表后重跑",
        )
    if report.avg_diagnoses + 1e-12 < MIN_AVG_DIAGNOSES:
        _fail(
            report,
            "DATA_SCALE",
            f"平均每诊诊断数 {report.avg_diagnoses:.2f} < {MIN_AVG_DIAGNOSES}",
            "请保证每诊至少 2 条诊断",
        )
    _check_foreign_keys(
        tables["patients"], encounters, diagnoses, tables["orders"], report
    )
    return report


def render_report(report: CoverageReport) -> str:
    """渲染人类可读的覆盖率报告。"""
    lines = [
        f"# 数据集覆盖率报告：{report.directory}",
        "",
        "| 表 | 行数 | 列数 | 非空率 | 最弱列 |",
        "|---|---:|---:|---:|---|",
    ]
    for table in report.tables:
        lines.append(
            f"| {CSV_FILENAMES[table.name]} | {table.row_count} | {len(table.columns)} | "
            f"{table.non_null_rate:.4f} | {table.weak_column} |"
        )
    lines.extend(
        [
            "",
            f"就诊数 {report.encounters}（门槛 {MIN_ENCOUNTERS}）；"
            f"科室数 {report.departments}（门槛 {MIN_DEPARTMENTS}）；"
            f"诊断 {report.diagnoses} 条，平均每诊 {report.avg_diagnoses:.2f} 条"
            f"（门槛 {MIN_AVG_DIAGNOSES}）；医嘱 {report.orders} 条。",
            f"外键可连：就诊→患者 {report.linked_patients} 个患者；"
            f"诊断/医嘱→就诊 {report.linked_encounters} 行。",
        ]
    )
    if report.passed:
        lines.extend(["", f"结论：**通过**（验收下限 {ENCOUNTER_COUNT} 就诊量级已覆盖）。", ""])
    else:
        lines.extend(["", "结论：**失败**（逐条错误见下）。", ""])
        lines.extend(f"- {error}" for error in report.errors)
        lines.append("")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    """命令行入口：校验并打印覆盖率，失败返回 1。"""
    parser = argparse.ArgumentParser(description="校验合成临床事件数据集（T18）")
    parser.add_argument(
        "--dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help=f"数据集目录，默认 {DEFAULT_OUTPUT_DIR}",
    )
    args = parser.parse_args(argv)
    report = validate_dataset(args.dir)
    print(render_report(report))
    return 0 if report.passed else 1


if __name__ == "__main__":  # pragma: no cover - 命令行入口
    raise SystemExit(main())
