"""差异矩阵：矩阵级逐格差异清单。

参考实现的产物是一句「N 处不一致」；医院侧需要的是**逐格清单** ——
差在哪一格、差多少、依据哪句。两者并存：既有汇总行，也有逐格明细为主体。

列顺序固定（导出方与界面共用同一份列定义，避免「导出的和看到的不一样」）。
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path

from ..classify.attribution import AttributionEvidence
from ..classify.classifier import Verdict

DIFF_MATRIX_COLUMNS: tuple[str, ...] = (
    "指标编号",
    "指标名称",
    "口径版本",
    "统计期间",
    "科室",
    "维度",
    "维度名称",
    "本院值",
    "平台口径值",
    "平台公布值",
    "差值",
    "差值率",
    "分类",
    "置信度",
    "归因维度",
    "归因层级",
    "归因引句",
    "归因偏移",
    "依据",
    "说明",
)


@dataclass
class DiffRow:
    """差异矩阵的一行 = 一个「指标 × 维度 × 科室」格。"""

    metric_code: str
    metric_name: str
    caliber_version: str
    period: str
    dept: str
    dimension: str
    dimension_label: str
    hospital_value: float | None
    platform_value: float | None
    published_value: float | None
    diff: float | None
    diff_ratio: float | None
    verdict: Verdict
    attribution: AttributionEvidence = field(
        default_factory=lambda: AttributionEvidence((), None, None, "", False)
    )

    def to_row(self) -> dict[str, object]:
        """转成导出行（列顺序与 ``DIFF_MATRIX_COLUMNS`` 一致）。"""
        return {
            "指标编号": self.metric_code,
            "指标名称": self.metric_name,
            "口径版本": self.caliber_version,
            "统计期间": self.period,
            "科室": self.dept,
            "维度": self.dimension,
            "维度名称": self.dimension_label,
            "本院值": _fmt(self.hospital_value),
            "平台口径值": _fmt(self.platform_value),
            "平台公布值": _fmt(self.published_value),
            "差值": _fmt(self.diff),
            "差值率": _fmt(self.diff_ratio, digits=6),
            "分类": self.verdict.classification,
            "置信度": f"{self.verdict.confidence:.2f}",
            "归因维度": self.attribution.dimension_labels,
            "归因层级": self.attribution.layer,
            "归因引句": self.attribution.quote or "",
            "归因偏移": "" if self.attribution.offset is None else self.attribution.offset,
            "依据": self.verdict.rule_ref,
            "说明": self.verdict.reason,
        }


NO_DIFF_CLASS = "无差异"


def no_diff_row() -> dict[str, object]:
    """两侧完全一致时的汇总行：空结果也要有形状，不导出空文件。"""
    row: dict[str, object] = {name: "" for name in DIFF_MATRIX_COLUMNS}
    row["分类"] = NO_DIFF_CLASS
    row["置信度"] = "1.00"
    row["说明"] = "两侧逐格完全一致，无差异格；该行为汇总行而非差异明细"
    return row


def _fmt(value: float | None, digits: int = 4) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return f"{value:.{digits}f}".rstrip("0").rstrip(".")


def write_matrix_csv(rows: list[DiffRow], path: str | Path) -> Path:
    """落盘差异矩阵（UTF-8 BOM，Excel 直接双击不乱码）。"""
    from ..common.errors import OutputError

    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with out_path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(DIFF_MATRIX_COLUMNS))
            writer.writeheader()
            data_rows = [row.to_row() for row in rows] if rows else [no_diff_row()]
            for data_row in data_rows:
                writer.writerow(data_row)
    except OSError as exc:
        raise OutputError(
            f"差异矩阵落盘失败：{out_path}（{exc}）",
            code="E_OUTPUT_WRITE",
            hint="请检查 --out 指向的目录是否可写",
        ) from exc
    return out_path


def write_matrix_xlsx(rows: list[DiffRow], path: str | Path) -> Path:
    """落盘差异矩阵 xlsx（列顺序与 CSV 完全一致）。

    数字列写原生数值而非格式化字符串，主管在 Excel 里可直接排序与筛选。
    落盘失败同样带错误码与处置提示，不静默吞掉。
    """
    from openpyxl import Workbook

    from ..common.errors import OutputError

    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "差异矩阵"
    sheet.append(list(DIFF_MATRIX_COLUMNS))
    data_rows = [item.to_row() for item in rows] if rows else [no_diff_row()]
    for row in data_rows:
        sheet.append([row[name] for name in DIFF_MATRIX_COLUMNS])
    try:
        workbook.save(out_path)
    except OSError as exc:
        raise OutputError(
            f"差异矩阵 xlsx 落盘失败：{out_path}（{exc}）",
            code="E_OUTPUT_WRITE",
            hint="请检查 --out 指向的目录是否可写、文件是否正被 Excel 占用",
        ) from exc
    return out_path


def summarize(rows: list[DiffRow]) -> dict[str, int]:
    """按分类统计格数。"""
    summary: dict[str, int] = {}
    for row in rows:
        summary[row.verdict.classification] = summary.get(row.verdict.classification, 0) + 1
    return summary
