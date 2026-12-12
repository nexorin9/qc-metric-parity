"""差异矩阵逐格委托（``QStyledItemDelegate``）。

职责：

* **逐格底色按分类取令牌** —— 口径合法差异 = info 淡染 / 算错 = danger 淡染 /
  舍入差 = warning 淡染 / 不可判定 = 中性 / 一致 = 卡片底。
* **颜色不单独承载状态** —— 同一行同时给「分类」文字与依据说明，
  色盲用户与黑白打印件都能读（``docs/DESIGN.md`` §2.3）。
* 数值列右对齐 + 等宽字形（承载 ``tabular-nums`` 语义）。
* **焦点可见**：选中格画令牌宽度的主色描边（``size.focus_ring``），等价 Web 侧的
  ``:focus-visible``。
* 悬停：鼠标所在行换悬停底色（180ms 一档动效的落点之一）。

所有色值、字号、间距都从令牌表取，源码里不出现裸值。
"""

from __future__ import annotations

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QStyle, QStyleOptionViewItem, QStyledItemDelegate

from ..theme import TOKENS, token_px
from .diff_table_model import ColumnKeyRole, DiffStateRole

__all__ = ["DiffCellDelegate", "TINT_BY_STATE", "TEXT_BY_STATE"]

#: 状态键 → 底色令牌名
TINT_BY_STATE = {
    "consistent": "bg_subtle",
    "legal_diff": "info_tint",
    "mismatch": "danger_tint",
    "rounding": "warning_tint",
    "undecidable": "neutral_tint",
}

#: 状态键 → 分类文字色令牌名
TEXT_BY_STATE = {
    "consistent": "text_secondary",
    "legal_diff": "text_primary",
    "mismatch": "danger",
    "rounding": "warning",
    "undecidable": "text_secondary",
}

_CLASSIFICATION_COLUMN = "分类"


def _color(token_name: str) -> QColor:
    return QColor(TOKENS["color"][token_name])


class DiffCellDelegate(QStyledItemDelegate):
    """差异矩阵的逐格绘制。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._padding = token_px("space", "2")
        self._hairline = token_px("size", "hairline")
        self._ring = token_px("size", "focus_ring")

    # ---- 绘制 ------------------------------------------------------------
    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)

        state = str(index.data(DiffStateRole) or "consistent")
        column_key = str(index.data(ColumnKeyRole) or "")
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)

        painter.save()
        painter.fillRect(opt.rect, self._background(state, hovered))

        # 底部 hairline 分隔（QSS 无 box-shadow，桌面端靠 hairline 分层）
        painter.setPen(_color("border"))
        painter.drawLine(opt.rect.bottomLeft(), opt.rect.bottomRight())

        font = opt.font
        painter.setFont(font)
        painter.setPen(_color(self._text_color(state, column_key)))

        text = str(opt.text or "")
        rect = opt.rect.adjusted(self._padding, 0, -self._padding, 0)
        metrics = QFontMetrics(font)
        elided = metrics.elidedText(text, Qt.TextElideMode.ElideRight, max(rect.width(), 1))
        painter.drawText(rect, int(opt.displayAlignment), elided)

        # 焦点可见描边
        if option.state & QStyle.StateFlag.State_HasFocus:
            pen = QPen(_color("ring"))
            pen.setWidth(self._ring)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(QRect(opt.rect).adjusted(1, 1, -1, -1))

        painter.restore()

    # ---- 尺寸 ------------------------------------------------------------
    def sizeHint(self, option: QStyleOptionViewItem, index) -> QSize:  # noqa: N802 - Qt 命名
        size = super().sizeHint(option, index)
        return QSize(size.width(), token_px("size", "row_height_md"))

    # ---- 取色 ------------------------------------------------------------
    def _background(self, state: str, hovered: bool) -> QColor:
        if hovered:
            return _color("bg_hover")
        return _color(TINT_BY_STATE.get(state, "bg_card"))

    def _text_color(self, state: str, column_key: str) -> str:
        if column_key == _CLASSIFICATION_COLUMN:
            return TEXT_BY_STATE.get(state, "text_primary")
        return "text_primary"
