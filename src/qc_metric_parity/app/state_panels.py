"""加载态 / 空态 / 错态三个容器面板。

「七态齐备」里的最后两态（加载、空·错）是**控件级**行为，样式表管不了，
必须由专门的容器 + 文案词典承载（见 ``docs/DESIGN.md`` §6）。

三态守同一条规矩：**给出下一步动作**，不写「暂无数据」「操作失败」，
文案全部来自 ``app.copy``，改文案不碰界面代码。
"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..theme import token_px
from . import copy as copy_module
from .icons import icon

__all__ = ["StatePanel", "EmptyPanel", "ErrorPanel", "LoadingPanel"]


class StatePanel(QWidget):
    """三态面板的公共骨架：图标 + 标题 + 说明 + 下一步动作。"""

    action_triggered = Signal(str)

    def __init__(self, object_name: str, icon_name: str, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName(object_name)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        self._icon_name = icon_name
        self._copy: dict = {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(
            token_px("space", "6"), token_px("space", "6"),
            token_px("space", "6"), token_px("space", "6"),
        )
        outer.setSpacing(token_px("space", "3"))
        outer.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.icon_label = QLabel(self)
        self.icon_label.setObjectName("panelIcon")
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.icon_label.setPixmap(icon(icon_name, "text_placeholder", "icon_lg").pixmap(
            token_px("size", "icon_lg"), token_px("size", "icon_lg")
        ))
        outer.addWidget(self.icon_label)

        self.title_label = QLabel(self)
        self.title_label.setObjectName("panelTitle")
        self.title_label.setProperty("role", "sectionTitle")
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title_label.setWordWrap(True)
        outer.addWidget(self.title_label)

        self.body_label = QLabel(self)
        self.body_label.setObjectName("panelBody")
        self.body_label.setProperty("role", "caption")
        self.body_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.body_label.setWordWrap(True)
        outer.addWidget(self.body_label)

        self.action_label = QLabel(self)
        self.action_label.setObjectName("panelAction")
        self.action_label.setProperty("role", "caption")
        self.action_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.action_label.setWordWrap(True)
        outer.addWidget(self.action_label)

        self.button_row = QHBoxLayout()
        self.button_row.setSpacing(token_px("space", "2"))
        self.button_row.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.action_button = QPushButton(self)
        self.action_button.setObjectName("panelActionButton")
        self.action_button.clicked.connect(self._emit_action)
        self.button_row.addWidget(self.action_button)
        outer.addLayout(self.button_row)

    # ---- 文案 ------------------------------------------------------------
    def apply_copy(self, entry: dict) -> None:
        self._copy = dict(entry)
        self.title_label.setText(self._copy.get("title", ""))
        self.body_label.setText(self._copy.get("body", ""))
        self.action_label.setText(self._copy.get("action", ""))
        self.action_button.setText(self._copy.get("action_label", ""))

    def _emit_action(self) -> None:
        self.action_triggered.emit(self._copy.get("action_label", ""))


class EmptyPanel(StatePanel):
    """空态：还没有可看的东西，**必须给出下一步动作**。"""

    def __init__(self, parent=None) -> None:
        super().__init__("emptyPanel", "inbox", parent)

    def set_state(self, key: str = "no_material") -> None:
        self.apply_copy(copy_module.empty_copy(key))
        self.icon_label.setPixmap(icon("inbox", "text_placeholder", "icon_lg").pixmap(
            token_px("size", "icon_lg"), token_px("size", "icon_lg")
        ))


class ErrorPanel(StatePanel):
    """错态：错误码 + 说明 + 建议动作，错误码可一键复制。"""

    def __init__(self, parent=None) -> None:
        super().__init__("errorPanel", "alert-triangle", parent)

        self.code_label = QLabel(self)
        self.code_label.setObjectName("errorCode")
        self.code_label.setProperty("role", "numeric")
        self.code_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.code_label.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.layout().insertWidget(1, self.code_label)

        self.copy_button = QPushButton("复制错误码", self)
        self.copy_button.setObjectName("copyCodeButton")
        self.copy_button.clicked.connect(self._copy_code)
        self.button_row.addWidget(self.copy_button)

    def set_error(self, code: str, message: Optional[str] = None) -> None:
        entry = copy_module.error_copy(code)
        self.apply_copy(entry)
        self.code_label.setText(entry.get("code", code))
        body = entry.get("body", "")
        if message:
            body = f"{body}\n（{message}）"
        self.body_label.setText(body)
        self.icon_label.setPixmap(icon("alert-triangle", "danger", "icon_lg").pixmap(
            token_px("size", "icon_lg"), token_px("size", "icon_lg")
        ))

    def _copy_code(self) -> None:
        from PySide6.QtWidgets import QApplication

        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(self.code_label.text())


class LoadingPanel(StatePanel):
    """加载态：长任务要看得见当前阶段，且可取消。"""

    def __init__(self, parent=None) -> None:
        super().__init__("loadingPanel", "loader", parent)

        self.progress = QProgressBar(self)
        self.progress.setObjectName("phaseProgress")
        self.progress.setRange(0, 0)  # 不确定态
        self.progress.setTextVisible(False)
        self.layout().insertWidget(1, self.progress)

        self.action_button.setProperty("variant", "default")

    def set_phase(self, key: str = "compare") -> None:
        entry = copy_module.loading_copy(key)
        self.apply_copy(entry)
        self.icon_label.setPixmap(icon("loader", "primary", "icon_lg").pixmap(
            token_px("size", "icon_lg"), token_px("size", "icon_lg")
        ))
