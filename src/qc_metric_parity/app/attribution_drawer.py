"""归因抽屉：逐条采纳 / 驳回 / 改写，驳回必填原因，改写重校验。

主管的工作界面：每条归因一眼看到 维度 / 取值 / 原句 / 偏移 / 置信度 /
所属差异格，点「定位到该格」跳回矩阵对应行。模型给出的只是草稿：
未确认计数常驻显示，还有未确认时提交按钮保持禁用（禁用态仍保留焦点描边）。

改写引句或维度后**重跑** ``ingest.quote_checker.check_quote`` 逐字切片比对，
对不上即拒绝保存；降级态显示「模型不可达，本批归因待人工补」并给出人工补录入口。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from PySide6.QtCore import QPropertyAnimation, Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..caliber.dimensions import DIMENSION_LABELS, LABEL_TO_KEY
from ..common.errors import ERROR_CATALOG, QcMetricParityError
from ..engine.diff_matrix import DiffRow
from ..ingest.quote_checker import check_quote
from ..theme import TOKENS, token_px
from . import copy as copy_module

__all__ = [
    "AttributionItem",
    "AttributionDrawer",
    "MOTION_KEYS",
    "motion_ms",
    "reduced_motion_ms",
]

STATUS_PENDING = "pending"
STATUS_ACCEPTED = "accepted"
STATUS_REJECTED = "rejected"
_STATUS_TEXT = {
    STATUS_PENDING: "待确认",
    STATUS_ACCEPTED: "已采纳",
    STATUS_REJECTED: "已驳回",
}

#: 动效只三处：抽屉 240ms / 按钮按下 120ms / 行悬停 180ms（均取自令牌）。
MOTION_KEYS = {"drawer": "motion.dur_3", "button": "motion.dur_1", "row": "motion.dur_2"}


def motion_ms(place: str, reduced: bool | None = None) -> int:
    """按令牌取动效时长；reduced-motion 时一律为 0。"""
    if place not in MOTION_KEYS:
        raise QcMetricParityError(
            f"未登记的动效位置：{place}",
            code="E_UNKNOWN",
            hint=f"仅允许三处：{', '.join(MOTION_KEYS)}",
        )
    if reduced is None:
        reduced = os.environ.get("QC_METRIC_REDUCED_MOTION") == "1"
    raw = TOKENS["motion"][MOTION_KEYS[place].split(".", 1)[1]]
    return 0 if reduced else int(raw.removesuffix("ms"))


def reduced_motion_ms() -> dict[str, int]:
    """reduced-motion 降级：三处时长全为 0。"""
    return {place: motion_ms(place, reduced=True) for place in MOTION_KEYS}


@dataclass
class AttributionItem:
    """一条待确认的归因（界面状态 + 证据）。"""

    item_id: str
    dimension: str
    value: str
    quote: str
    offset: int | None
    confidence: float
    cell: str
    source_text: str = ""
    status: str = STATUS_PENDING
    reason: str = ""
    before: dict[str, Any] | None = field(default=None)
    after: dict[str, Any] | None = field(default=None)

    @classmethod
    def from_diff_row(cls, row: DiffRow, source_text: str = "") -> "AttributionItem":
        """从差异矩阵行取一条归因草稿（未确认，不写库）。"""
        attribution = row.attribution
        return cls(
            item_id=f"{row.metric_code}|{row.period}|{row.dept}|{row.dimension}",
            dimension=attribution.dimension_labels or row.dimension_label,
            value=attribution.layer or row.verdict.classification,
            quote=attribution.quote or "",
            offset=attribution.offset,
            confidence=row.verdict.confidence,
            cell=f"{row.dept} · {row.dimension}",
            source_text=source_text,
        )

    @property
    def pending(self) -> bool:
        return self.status == STATUS_PENDING


class _AttributionRow(QWidget):
    """一条归因的六项证据 + 定位按钮。"""

    jump_clicked = Signal(str)

    def __init__(self, item: AttributionItem, parent=None) -> None:
        super().__init__(parent)
        self.item = item
        self.setObjectName("attributionRow")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(
            token_px("space", "3"), token_px("space", "2"),
            token_px("space", "3"), token_px("space", "2"),
        )
        layout.setSpacing(token_px("space", "1"))

        self.status_label = QLabel(self)
        self.status_label.setObjectName("attributionStatus")
        layout.addWidget(self.status_label)

        for label, value in (
            ("维度", item.dimension),
            ("取值", item.value),
            ("原句", item.quote),
            ("偏移", "未知" if item.offset is None else str(item.offset)),
            ("置信度", f"{item.confidence:.2f}"),
            ("所属差异格", item.cell),
        ):
            line = QLabel(f"{label}：{value}", self)
            line.setObjectName("attributionField")
            line.setWordWrap(True)
            layout.addWidget(line)

        self.jump_button = QPushButton("定位到该格", self)
        self.jump_button.setObjectName("jumpToCellButton")
        self.jump_button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.jump_button.clicked.connect(lambda: self.jump_clicked.emit(item.item_id))
        layout.addWidget(self.jump_button)
        self.refresh()

    def refresh(self) -> None:
        self.status_label.setText(_STATUS_TEXT.get(self.item.status, STATUS_PENDING))
        labels = self.findChildren(QLabel, "attributionField")
        values = (
            self.item.dimension,
            self.item.value,
            self.item.quote,
            "未知" if self.item.offset is None else str(self.item.offset),
            f"{self.item.confidence:.2f}",
            self.item.cell,
        )
        names = ("维度", "取值", "原句", "偏移", "置信度", "所属差异格")
        for label, name, value in zip(labels, names, values):
            label.setText(f"{name}：{value}")


class AttributionDrawer(QWidget):
    """右侧归因抽屉容器（可单独用，也可嵌进主窗口）。"""

    item_accepted = Signal(str)
    item_rejected = Signal(str, str)
    item_rewritten = Signal(str, object, object)
    jump_to_cell = Signal(str)
    submitted = Signal()

    def __init__(self, source_text: str = "", parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("drawerPane")
        self._source_text = source_text
        self._items: list[AttributionItem] = []
        self._rows: dict[str, _AttributionRow] = {}
        self._selected_id: str | None = None
        self._degraded = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(
            token_px("space", "4"), token_px("space", "4"),
            token_px("space", "4"), token_px("space", "4"),
        )
        layout.setSpacing(token_px("space", "3"))

        title = QLabel("归因待确认", self)
        title.setObjectName("drawerTitle")
        title.setProperty("role", "sectionTitle")
        layout.addWidget(title)

        self.pending_label = QLabel("未确认 0 条 · 共 0 条", self)
        self.pending_label.setObjectName("unconfirmedCount")
        self.pending_label.setProperty("role", "caption")
        layout.addWidget(self.pending_label)

        self.error_label = QLabel(self)
        self.error_label.setObjectName("drawerError")
        self.error_label.setProperty("role", "error")
        self.error_label.setWordWrap(True)
        layout.addWidget(self.error_label)

        self.degraded_label = QLabel(copy_module.status_copy("degraded"), self)
        self.degraded_label.setObjectName("degradedNotice")
        self.degraded_label.setWordWrap(True)
        self.degraded_label.hide()
        layout.addWidget(self.degraded_label)

        self.list_area = QScrollArea(self)
        self.list_area.setObjectName("attributionList")
        self.list_area.setWidgetResizable(True)
        self.list_widget = QWidget(self.list_area)
        self.list_widget.setObjectName("attributionListContent")
        self._list_layout = QVBoxLayout(self.list_widget)
        self._list_layout.setContentsMargins(0, 0, 0, 0)
        self._list_layout.setSpacing(token_px("space", "2"))
        self._list_layout.addStretch(1)
        self.list_area.setWidget(self.list_widget)
        layout.addWidget(self.list_area, 1)

        # 详情框：保留与原骨架相同的对象名，主窗口选中格子时往这里写依据
        self.detail_box = QLabel(self)
        self.detail_box.setObjectName("quoteBox")
        self.detail_box.setText("选中一条归因，这里显示依据与字符偏移")
        self.detail_box.setWordWrap(True)
        layout.addWidget(self.detail_box)

        self.reason_edit = QLineEdit(self)
        self.reason_edit.setObjectName("rejectReason")
        self.reason_edit.setPlaceholderText("驳回原因（必填，原样进审计链）")
        layout.addWidget(self.reason_edit)

        self.rewrite_quote_edit = QLineEdit(self)
        self.rewrite_quote_edit.setObjectName("rewriteQuote")
        self.rewrite_quote_edit.setPlaceholderText("改写后的原句（改写后重新逐字校验）")
        layout.addWidget(self.rewrite_quote_edit)

        self.rewrite_dimension_edit = QLineEdit(self)
        self.rewrite_dimension_edit.setObjectName("rewriteDimension")
        self.rewrite_dimension_edit.setPlaceholderText("改写后的维度键")
        layout.addWidget(self.rewrite_dimension_edit)

        buttons = QHBoxLayout()
        buttons.setSpacing(token_px("space", "2"))
        self.accept_button = QPushButton("采纳", self)
        self.accept_button.setObjectName("acceptButton")
        self.reject_button = QPushButton("驳回", self)
        self.reject_button.setObjectName("rejectButton")
        self.rewrite_button = QPushButton("改写", self)
        self.rewrite_button.setObjectName("editButton")
        self.save_rewrite_button = QPushButton("保存改写", self)
        self.save_rewrite_button.setObjectName("saveRewriteButton")
        for button in (
            self.accept_button, self.reject_button, self.rewrite_button, self.save_rewrite_button
        ):
            buttons.addWidget(button)
        layout.addLayout(buttons)

        self.accept_button.clicked.connect(self._on_accept)
        self.reject_button.clicked.connect(self._on_reject)
        self.rewrite_button.clicked.connect(self._on_rewrite_start)
        self.save_rewrite_button.clicked.connect(self._on_rewrite_save)

        self.submit_button = QPushButton("提交整改任务", self)
        self.submit_button.setObjectName("submitButton")
        self.submit_button.setProperty("variant", "primary")
        self.submit_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        # 禁用态仍保留焦点描边：描边色与宽度都取令牌，不写裸值。
        ring = TOKENS["color"]["ring"]
        width = token_px("size", "focus_ring")
        self.submit_button.setStyleSheet(
            f"QPushButton:disabled {{ border: {width}px solid {ring}; }}"
        )
        self.submit_button.clicked.connect(self.submit)
        layout.addWidget(self.submit_button)

        self.manual_box = QWidget(self)
        self.manual_box.setObjectName("manualEntryBox")
        manual_layout = QVBoxLayout(self.manual_box)
        manual_layout.setContentsMargins(0, 0, 0, 0)
        manual_layout.setSpacing(token_px("space", "1"))
        self.manual_dimension_edit = QLineEdit(self.manual_box)
        self.manual_dimension_edit.setObjectName("manualDimension")
        self.manual_dimension_edit.setPlaceholderText("人工补录：维度键")
        self.manual_quote_edit = QLineEdit(self.manual_box)
        self.manual_quote_edit.setObjectName("manualQuote")
        self.manual_quote_edit.setPlaceholderText("人工补录：依据原句")
        self.manual_offset_edit = QLineEdit(self.manual_box)
        self.manual_offset_edit.setObjectName("manualOffset")
        self.manual_offset_edit.setPlaceholderText("人工补录：字符偏移")
        self.manual_add_button = QPushButton("人工补录归因", self.manual_box)
        self.manual_add_button.setObjectName("manualAddButton")
        manual_layout.addWidget(self.manual_dimension_edit)
        manual_layout.addWidget(self.manual_quote_edit)
        manual_layout.addWidget(self.manual_offset_edit)
        manual_layout.addWidget(self.manual_add_button)
        self.manual_add_button.clicked.connect(self._on_manual_add)
        self.manual_box.hide()
        layout.addWidget(self.manual_box)

        self._refresh()

    # ---- 数据装载 --------------------------------------------------------
    def set_source_text(self, text: str) -> None:
        """设置口径说明原文（改写后逐字切片比对的基准）。"""
        self._source_text = text
        for item in self._items:
            if not item.source_text:
                item.source_text = text

    def set_items(self, items: Sequence[AttributionItem]) -> None:
        """装入归因草稿；全部从未确认态开始。"""
        self._items = list(items)
        self._rows.clear()
        self._selected_id = None
        while self._list_layout.count() > 1:
            child = self._list_layout.takeAt(0)
            widget = child.widget()
            if widget is not None:
                widget.deleteLater()
        for item in self._items:
            row = _AttributionRow(item, self.list_widget)
            row.jump_clicked.connect(self._on_jump)
            self._rows[item.item_id] = row
            self._list_layout.insertWidget(self._list_layout.count() - 1, row)
        if self._items:
            self._selected_id = self._items[0].item_id
        self._refresh()

    def set_rows(self, rows: Sequence[DiffRow], source_text: str = "") -> None:
        """从差异矩阵行装入带依据的归因（无引句的行不进抽屉）。"""
        text = source_text or self._source_text
        self.set_items(
            [
                AttributionItem.from_diff_row(row, text)
                for row in rows
                if row.attribution.quote
            ]
        )

    @property
    def items(self) -> list[AttributionItem]:
        return list(self._items)

    @property
    def unconfirmed_count(self) -> int:
        return sum(1 for item in self._items if item.pending)

    def _item(self, item_id: str) -> AttributionItem:
        for item in self._items:
            if item.item_id == item_id:
                return item
        raise QcMetricParityError(
            f"归因条目不存在：{item_id}",
            code="E_ILLEGAL_STATE",
            hint="请先在抽屉里选中一条归因",
        )

    def _select(self, item_id: str) -> None:
        self._selected_id = item_id
        item = self._item(item_id)
        self.detail_box.setText(
            f"维度：{item.dimension}\n原句：{item.quote}\n"
            f"字符偏移：{'未知' if item.offset is None else item.offset}"
        )

    # ---- 三态动作 --------------------------------------------------------
    def accept(self, item_id: str) -> None:
        """采纳一条归因（不改原文）。"""
        item = self._item(item_id)
        item.status = STATUS_ACCEPTED
        self._rows[item_id].refresh()
        self._refresh()
        self.item_accepted.emit(item_id)

    def reject(self, item_id: str, reason: str) -> None:
        """驳回一条归因；原因必填且进审计链，空原因拒绝写入。"""
        if not (reason or "").strip():
            raise QcMetricParityError(
                "驳回归因必须填写原因",
                code="E_FIELD_MISSING",
                hint="请在驳回原因框写清依据；原因会原样进审计链",
            )
        item = self._item(item_id)
        item.status = STATUS_REJECTED
        item.reason = reason.strip()
        self._rows[item_id].refresh()
        self._refresh()
        self.item_rejected.emit(item_id, item.reason)

    def rewrite(
        self,
        item_id: str,
        *,
        quote: str | None = None,
        dimension: str | None = None,
        offset: int | None = None,
    ) -> None:
        """改写引句或维度；改完重跑逐字切片比对，不命中即拒绝保存。"""
        item = self._item(item_id)
        new_quote = item.quote if quote is None else quote
        new_offset = item.offset if offset is None else offset
        new_dimension = item.dimension if dimension is None else dimension

        if dimension is not None:
            key = LABEL_TO_KEY.get(dimension, dimension)
            if key not in DIMENSION_LABELS:
                raise QcMetricParityError(
                    f"维度取值域外：{dimension}",
                    code="E_CLASSIFY_UNMAPPED_DIMENSION",
                    hint="维度必须落在 7 维封闭标签集内，不做就近归类",
                )
        if new_offset is None:
            raise QcMetricParityError(
                "改写后的引句缺字符偏移",
                code="E_QUOTE_MISMATCH",
                hint="请给出引句在口径说明原文中的字符位置",
            )

        result = check_quote(item.source_text or self._source_text, new_quote, new_offset)
        if not result.ok:
            raise QcMetricParityError(
                f"改写后的引句未通过逐字切片比对：{result.reason}",
                code=result.code or "E_QUOTE_MISMATCH",
                hint=ERROR_CATALOG.get(result.code or "", "请改写为原文对应偏移处的逐字片段"),
            )

        before = {"quote": item.quote, "dimension": item.dimension, "offset": item.offset}
        after = {"quote": new_quote, "dimension": new_dimension, "offset": new_offset}
        item.before, item.after = before, after
        item.quote, item.offset, item.dimension = new_quote, new_offset, new_dimension
        self._rows[item_id].refresh()
        self._refresh()
        self.item_rewritten.emit(item_id, before, after)

    def submit(self) -> None:
        """全部确认后才可提交；仍有未确认时直接拒绝并给原因。"""
        pending = self.unconfirmed_count
        if pending:
            raise QcMetricParityError(
                f"仍有 {pending} 条归因未确认，不能提交",
                code="E_ILLEGAL_STATE",
                hint="请逐条采纳或驳回（驳回填原因）后再提交",
            )
        self.submitted.emit()

    # ---- 降级与人工补录 --------------------------------------------------
    def set_degraded(self, degraded: bool) -> None:
        """模型不可达降级：显示提示与人工补录入口，差异仍可逐条确认。"""
        self._degraded = bool(degraded)
        self.degraded_label.setVisible(self._degraded)
        self.manual_box.setVisible(self._degraded)

    def manual_add(
        self, dimension: str, quote: str, offset: int, value: str = "", cell: str = "人工补录"
    ) -> AttributionItem:
        """降级态人工补录一条归因，同样要做逐字切片比对。"""
        key = LABEL_TO_KEY.get(dimension, dimension)
        if key not in DIMENSION_LABELS:
            raise QcMetricParityError(
                f"维度取值域外：{dimension}",
                code="E_CLASSIFY_UNMAPPED_DIMENSION",
                hint="维度必须落在 7 维封闭标签集内",
            )
        result = check_quote(self._source_text, quote, offset)
        if not result.ok:
            raise QcMetricParityError(
                f"人工补录的引句未通过逐字比对：{result.reason}",
                code=result.code or "E_QUOTE_MISMATCH",
                hint=ERROR_CATALOG.get(result.code or "", "请逐字填写原文对应偏移处的句子"),
            )
        item = AttributionItem(
            item_id=f"manual-{len(self._items) + 1}",
            dimension=DIMENSION_LABELS[key],
            value=value or "人工补录",
            quote=quote,
            offset=offset,
            confidence=1.0,
            cell=cell,
            source_text=self._source_text,
        )
        self.set_items([*self._items, item])
        return item

    # ---- 界面事件 --------------------------------------------------------
    def _current_id(self) -> str | None:
        return self._selected_id

    def _show_error(self, exc: QcMetricParityError) -> None:
        self.error_label.setText(f"[{exc.code}] {exc.message}（{exc.hint}）")

    def _on_accept(self) -> None:
        if self._current_id():
            self.accept(self._current_id())

    def _on_reject(self) -> None:
        if not self._current_id():
            return
        try:
            self.reject(self._current_id(), self.reason_edit.text())
            self.error_label.clear()
        except QcMetricParityError as exc:
            self._show_error(exc)

    def _on_rewrite_start(self) -> None:
        if not self._current_id():
            return
        item = self._item(self._current_id())
        self.rewrite_quote_edit.setText(item.quote)
        self.rewrite_dimension_edit.setText(item.dimension)

    def _on_rewrite_save(self) -> None:
        if not self._current_id():
            return
        try:
            self.rewrite(
                self._current_id(),
                quote=self.rewrite_quote_edit.text(),
                dimension=self.rewrite_dimension_edit.text(),
            )
            self.error_label.clear()
        except QcMetricParityError as exc:
            self._show_error(exc)

    def _on_manual_add(self) -> None:
        try:
            offset = int(self.manual_offset_edit.text().strip())
        except ValueError:
            offset = -1
        try:
            self.manual_add(
                self.manual_dimension_edit.text(),
                self.manual_quote_edit.text(),
                offset,
            )
            self.error_label.clear()
        except QcMetricParityError as exc:
            self._show_error(exc)

    def _on_jump(self, item_id: str) -> None:
        self._select(item_id)
        self.jump_to_cell.emit(self._item(item_id).cell)

    # ---- 动效（只三处，测试里不启动事件循环）----------------------------
    def animate_drawer(self):
        animation = QPropertyAnimation(self, b"pos")
        animation.setDuration(motion_ms("drawer"))
        return animation

    def animate_button_press(self, button: QPushButton):
        animation = QPropertyAnimation(button, b"pos")
        animation.setDuration(motion_ms("button"))
        return animation

    def animate_row_hover(self, row: _AttributionRow):
        animation = QPropertyAnimation(row, b"pos")
        animation.setDuration(motion_ms("row"))
        return animation

    # ---- 状态刷新 --------------------------------------------------------
    def _refresh(self) -> None:
        pending = self.unconfirmed_count
        self.pending_label.setText(f"未确认 {pending} 条 · 共 {len(self._items)} 条")
        self.submit_button.setEnabled(pending == 0 and bool(self._items))
        if pending:
            self.submit_button.setToolTip("仍有归因未确认，提交按钮暂不可用")
        elif not self._items:
            self.submit_button.setToolTip("还没有归因草稿，请先载入差异矩阵")
        else:
            self.submit_button.setToolTip("全部归因已确认，可以提交整改任务")
