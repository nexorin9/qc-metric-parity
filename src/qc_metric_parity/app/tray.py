"""系统托盘常驻：状态可见、最小化不退出、三类气泡提示。

托盘菜单常驻显示当前状态、待确认条数与最近一次对拍时间；关闭窗口只是
收进托盘，程序继续监听投递目录。三类气泡：材料到达 / 待确认 / 提交失败
（提交失败必须提示，``pending_writeback`` 不静默丢弃）。

不进入事件循环：桌面壳把自己的 ``QTimer`` 接过来轮询；测试只检查菜单、
信号与最小化行为，不 ``app.exec()``。
"""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from ..common.errors import QcMetricParityError
from .icons import icon

__all__ = ["TrayController", "BUBBLE_TYPES", "TOAST_MS"]

#: 气泡时长（毫秒）。托盘提示不是动效，不受 reduced-motion 时长令牌约束。
TOAST_MS = 4000

#: 气泡类型 → (系统图标, 标题)
BUBBLE_TYPES = {
    "material": (QSystemTrayIcon.MessageIcon.Information, "新材料到达"),
    "pending": (QSystemTrayIcon.MessageIcon.Warning, "归因待确认"),
    "failed": (QSystemTrayIcon.MessageIcon.Critical, "提交失败"),
}


class TrayController(QObject):
    """托盘图标与菜单的控制器。"""

    bubble_shown = Signal(str, str)
    minimized = Signal()
    quit_requested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        tray_icon: QIcon = icon("clipboard-list", "primary")
        self.tray = QSystemTrayIcon(tray_icon, self)
        self.menu = QMenu()

        self.status_action = self.menu.addAction("状态：尚未对拍")
        self.status_action.setEnabled(False)
        self.pending_action = self.menu.addAction("待确认：0 条")
        self.pending_action.setEnabled(False)
        self.last_compare_action = self.menu.addAction("最近对拍：尚未对拍")
        self.last_compare_action.setEnabled(False)
        self.menu.addSeparator()
        self.restore_action = self.menu.addAction("打开主窗口")
        self.quit_action = self.menu.addAction("退出")
        self.tray.setContextMenu(self.menu)

        self._window = None
        self._quitting = False
        self.restore_action.triggered.connect(self.restore_window)
        self.quit_action.triggered.connect(self.request_quit)

    # ---- 菜单状态 --------------------------------------------------------
    def set_window(self, window) -> None:
        """绑定主窗口（最小化到托盘时隐藏它而不是退出）。"""
        self._window = window

    def set_status(self, text: str) -> None:
        self.status_action.setText(f"状态：{text}")

    def set_pending(self, count: int) -> None:
        self.pending_action.setText(f"待确认：{int(count)} 条")

    def set_last_compare(self, text: str) -> None:
        self.last_compare_action.setText(f"最近对拍：{text}")

    def mark_compared(self, when: datetime | None = None) -> str:
        """把最近对拍时间记到菜单上，返回写进去的时间串。"""
        stamp = (when or datetime.now()).strftime("%Y-%m-%d %H:%M")
        self.set_last_compare(stamp)
        return stamp

    # ---- 窗口行为 --------------------------------------------------------
    def minimize_to_tray(self) -> bool:
        """隐藏窗口、程序不退；返回是否真的收进了托盘。"""
        if self._window is None:
            return False
        self._window.hide()
        self.minimized.emit()
        return True

    def restore_window(self) -> bool:
        if self._window is None:
            return False
        self._window.show()
        self._window.raise_()
        return True

    def on_close_event(self, event=None) -> bool:
        """主窗口 closeEvent 钩子：改写为收进托盘并返回 True。"""
        self.minimize_to_tray()
        if event is not None:
            event.ignore()
        return True

    def request_quit(self) -> None:
        """只有菜单里的「退出」才真正退出。"""
        self._quitting = True
        self.quit_requested.emit()

    @property
    def quitting(self) -> bool:
        return self._quitting

    # ---- 气泡 ------------------------------------------------------------
    def notify(self, kind: str, message: str) -> None:
        """按类型弹一条气泡；未知类型报明确错误码与建议。"""
        if kind not in BUBBLE_TYPES:
            raise QcMetricParityError(
                f"未知托盘提示类型：{kind}",
                code="E_UNKNOWN",
                hint=f"仅支持 {' / '.join(BUBBLE_TYPES)}",
            )
        message_icon, title = BUBBLE_TYPES[kind]
        self.tray.showMessage(title, message, message_icon, TOAST_MS)
        self.bubble_shown.emit(kind, message)

    def notify_material_arrived(self, filename: str) -> None:
        self.notify("material", f"投递目录收到新材料：{filename}")

    def notify_pending_confirm(self, count: int) -> None:
        self.notify("pending", f"本批还有 {int(count)} 条归因待确认")

    def notify_submit_failed(self, reason: str) -> None:
        self.notify("failed", f"{reason}；已保留为待提交，不会静默丢弃")
