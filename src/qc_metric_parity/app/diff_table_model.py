"""差异矩阵表格模型（``QAbstractTableModel``）。

一屏一个主角 = 中部差异矩阵。本模型是这张表的**数据与呈现契约**：

* 列顺序写死在这里；导出用的完整列集见 ``engine.diff_matrix.DIFF_MATRIX_COLUMNS``。
  界面只显示核查要用的子集，导出仍是全列 —— **两者共用同一份行数据**，
  避免「导出的和看到的不一样」。
* 数值列右对齐 + 等宽字形。Qt 没有 ``font-variant-numeric``，用等宽字体族
  等价承载 ``tabular-nums``（见 ``docs/DESIGN.md`` §3.1），逐列比大小才不会跳字。
* 超过 200 行分页（每页 100 行），页码与总数在页脚和状态栏同步显示。
* 排序：按列排序（数值列按数值排，文本列按文本排）。

骨架阶段只承载内存中的固定示例数据；真实数据接线在「桌面壳接线」任务完成。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Sequence

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt
from PySide6.QtGui import QFont

from ..classify.classifier import (
    CLASS_CONSISTENT,
    CLASS_LEGAL_DIFF,
    CLASS_MISCALC,
    CLASS_ROUNDING,
    CLASS_UNDECIDABLE,
)
from ..engine.diff_matrix import DiffRow
from ..theme import TOKENS, first_family

__all__ = [
    "ColumnSpec",
    "MATRIX_COLUMNS",
    "column_index",
    "DiffMatrixModel",
    "DiffStateRole",
    "ColumnKeyRole",
    "STATE_BY_CLASS",
    "PAGE_SIZE",
    "PAGINATION_THRESHOLD",
]

#: 自定义角色：分类状态（给委托逐格取色）与列键（给委托判断是不是分类列）
DiffStateRole = int(Qt.ItemDataRole.UserRole) + 1
ColumnKeyRole = int(Qt.ItemDataRole.UserRole) + 2

#: 分类 → 界面状态键（与 theme.qss 里的 diffState 取值同名）
STATE_BY_CLASS = {
    CLASS_CONSISTENT: "consistent",
    CLASS_LEGAL_DIFF: "legal_diff",
    CLASS_MISCALC: "mismatch",
    CLASS_ROUNDING: "rounding",
    CLASS_UNDECIDABLE: "undecidable",
}

#: 超过该行数才分页（每页 PAGE_SIZE 行）
PAGINATION_THRESHOLD = 200
PAGE_SIZE = 100


@dataclass(frozen=True)
class ColumnSpec:
    """一列的呈现契约。``key`` 与 ``DiffRow.to_row()`` 的键一致。"""

    key: str
    title: str
    numeric: bool = False


MATRIX_COLUMNS: tuple[ColumnSpec, ...] = (
    ColumnSpec("科室", "科室"),
    ColumnSpec("维度", "维度"),
    ColumnSpec("分类", "分类"),
    ColumnSpec("本院值", "本院值", numeric=True),
    ColumnSpec("平台口径值", "平台口径值", numeric=True),
    ColumnSpec("平台公布值", "平台公布值", numeric=True),
    ColumnSpec("差值", "差值", numeric=True),
    ColumnSpec("差值率", "差值率", numeric=True),
)


def column_index(key: str) -> int:
    """按列键取列序号；未知列返回 -1。"""
    for index, spec in enumerate(MATRIX_COLUMNS):
        if spec.key == key:
            return index
    return -1



def _mono_font() -> QFont:
    """数值列的等宽字形（承载 tabular-nums 语义）。"""
    font = QFont(first_family(TOKENS["font"]["family_mono"]))
    font.setStyleHint(QFont.StyleHint.Monospace)
    try:  # Qt ≥ 6.7 支持 OpenType 特性标签
        font.setFeature(QFont.Tag("tnum"), 1)
    except (AttributeError, TypeError):  # pragma: no cover - 老版本 Qt 走等宽字形兜底
        pass
    font.setPixelSize(int(TOKENS["font"]["size_sm"].removesuffix("px")))
    return font


class DiffMatrixModel(QAbstractTableModel):
    """承载差异矩阵行（指标 × 维度 × 科室）。"""

    def __init__(self, rows: Optional[Sequence[DiffRow]] = None, parent=None) -> None:
        super().__init__(parent)
        self._all_rows: List[DiffRow] = list(rows or [])
        self._filtered: List[DiffRow] = list(self._all_rows)
        self._page = 0
        self._mono = _mono_font()

    # ---- 基本契约 --------------------------------------------------------
    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802 - Qt 命名
        if parent.isValid():
            return 0
        return len(self._page_rows())

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802 - Qt 命名
        if parent.isValid():
            return 0
        return len(MATRIX_COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        if orientation == Qt.Orientation.Horizontal:
            if 0 <= section < len(MATRIX_COLUMNS):
                return MATRIX_COLUMNS[section].title
            return None
        return str(section + 1)

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row = self._page_rows()[index.row()]
        spec = MATRIX_COLUMNS[index.column()]

        if role == Qt.ItemDataRole.DisplayRole:
            return row.to_row().get(spec.key, "")
        if role == Qt.ItemDataRole.TextAlignmentRole:
            if spec.numeric:
                return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.FontRole:
            return self._mono if spec.numeric else None
        if role == DiffStateRole:
            return STATE_BY_CLASS.get(row.verdict.classification, "consistent")
        if role == ColumnKeyRole:
            return spec.key
        if role == Qt.ItemDataRole.ToolTipRole:
            return self._tooltip(row, spec)
        return None

    # ---- 数据装载与筛选 --------------------------------------------------
    def set_rows(self, rows: Sequence[DiffRow]) -> None:
        self.beginResetModel()
        self._all_rows = list(rows)
        self._filtered = list(self._all_rows)
        self._page = 0
        self.endResetModel()

    def set_filter(self, keyword: str = "", classification: str = "") -> None:
        """按关键词（科室 / 维度 / 引句）与分类筛选；空值表示不筛。"""
        needle = keyword.strip()
        self.beginResetModel()
        kept: List[DiffRow] = []
        for row in self._all_rows:
            if classification and row.verdict.classification != classification:
                continue
            if needle:
                haystack = " ".join(
                    (row.dept, row.dimension, row.verdict.classification, row.attribution.quote or "")
                )
                if needle not in haystack:
                    continue
            kept.append(row)
        self._filtered = kept
        self._page = 0
        self.endResetModel()

    # ---- 分页 ------------------------------------------------------------
    def _page_rows(self) -> List[DiffRow]:
        if len(self._filtered) <= PAGINATION_THRESHOLD:
            return self._filtered
        start = self._page * PAGE_SIZE
        return self._filtered[start:start + PAGE_SIZE]

    @property
    def total_rows(self) -> int:
        """筛选后的总行数（分页前）。"""
        return len(self._filtered)

    @property
    def all_rows(self) -> List[DiffRow]:
        return list(self._all_rows)

    @property
    def page_count(self) -> int:
        if len(self._filtered) <= PAGINATION_THRESHOLD:
            return 1
        return (len(self._filtered) + PAGE_SIZE - 1) // PAGE_SIZE

    @property
    def current_page(self) -> int:
        return self._page

    def set_page(self, page: int) -> None:
        page = max(0, min(page, self.page_count - 1))
        if page == self._page:
            return
        self.beginResetModel()
        self._page = page
        self.endResetModel()

    def next_page(self) -> None:
        self.set_page(self._page + 1)

    def prev_page(self) -> None:
        self.set_page(self._page - 1)

    def row_at(self, row_index: int) -> Optional[DiffRow]:
        """取当前页第 N 行（供界面联动使用）。"""
        rows = self._page_rows()
        if 0 <= row_index < len(rows):
            return rows[row_index]
        return None

    # ---- 辅助 ------------------------------------------------------------
    @staticmethod
    def _tooltip(row: DiffRow, spec: ColumnSpec) -> str:
        if spec.key == "分类":
            head = (
                f"{row.verdict.classification}（置信度 {row.verdict.confidence:.2f}）\n"
                f"{row.verdict.reason}\n依据：{row.verdict.rule_ref}"
            )
            if row.attribution.quote:
                offset = "未知" if row.attribution.offset is None else str(row.attribution.offset)
                head += f"\n原句：{row.attribution.quote}\n字符偏移：{offset}"
            return head
        return f"{row.verdict.reason}\n依据：{row.verdict.rule_ref}"


class DiffMatrixProxy(QSortFilterProxyModel):
    """按列排序的代理：数值列按数值排，文本列按文本排。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setSortRole(Qt.ItemDataRole.DisplayRole)

    def lessThan(self, left: QModelIndex, right: QModelIndex) -> bool:  # noqa: N802 - Qt 命名
        spec = MATRIX_COLUMNS[left.column()] if left.column() < len(MATRIX_COLUMNS) else None
        if spec is not None and spec.numeric:
            left_value = _as_float(left.data(Qt.ItemDataRole.DisplayRole))
            right_value = _as_float(right.data(Qt.ItemDataRole.DisplayRole))
            if left_value is None and right_value is None:
                return False
            if left_value is None:
                return True
            if right_value is None:
                return False
            return left_value < right_value
        return str(left.data(Qt.ItemDataRole.DisplayRole) or "") < str(
            right.data(Qt.ItemDataRole.DisplayRole) or ""
        )


def _as_float(value) -> Optional[float]:
    try:
        return float(str(value))
    except (TypeError, ValueError):
        return None
