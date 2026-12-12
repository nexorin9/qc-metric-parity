"""投递目录监听与托盘常驻自检（T49）。

验收口径：半写文件延后处理、稳定后才处理；新增与修改两类事件都能识别；
托盘菜单显示状态/待确认/最近对拍，关闭窗口只是收进托盘，三类气泡齐备。
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

from qc_metric_parity.app.inbox_watcher import (  # noqa: E402
    EVENT_ADD,
    EVENT_MODIFY,
    InboxWatcher,
)
from qc_metric_parity.app.tray import BUBBLE_TYPES, TrayController  # noqa: E402
from qc_metric_parity.common.errors import QcMetricParityError  # noqa: E402


@pytest.fixture()
def app():
    return QApplication.instance() or QApplication([])


def _write(path: Path, content: str, mtime_ns: int) -> None:
    path.write_text(content, encoding="utf-8")
    os.utime(path, ns=(mtime_ns, mtime_ns))


def test_half_written_file_is_deferred_until_stable(tmp_path):
    path = tmp_path / "snapshot.csv"
    _write(path, "abc", 1_000_000_000)
    watcher = InboxWatcher(tmp_path, interval=1.0)

    assert watcher.poll(now=0.0) == []
    assert watcher.deferred_count == 1
    assert path in watcher.deferred_paths

    # 又长了一点：签名变了，重新计时，绝不把半截内容交出去
    _write(path, "abcdef", 2_000_000_000)
    assert watcher.poll(now=0.5) == []
    assert watcher.deferred_count == 1
    assert watcher.poll(now=1.0) == []  # 距上次变化只有 0.5 个间隔

    events = watcher.poll(now=2.0)
    assert len(events) == 1
    assert events[0].event == EVENT_ADD
    assert events[0].size == 6
    assert watcher.deferred_count == 0
    assert path in watcher.processed_paths


def test_add_and_modify_events_are_both_detected(tmp_path):
    path = tmp_path / "values.csv"
    seen: list = []
    watcher = InboxWatcher(tmp_path, callback=seen.append, interval=1.0)

    _write(path, "first", 1_000_000_000)
    assert watcher.poll(now=0.0) == []
    first = watcher.poll(now=2.0)
    assert [event.event for event in first] == [EVENT_ADD]

    _write(path, "LAST", 3_000_000_000)  # 修改：内容变了
    assert watcher.poll(now=3.0) == []
    second = watcher.poll(now=5.0)
    assert [event.event for event in second] == [EVENT_MODIFY]
    assert all(event.path == path for event in first + second)
    assert seen == first + second, "回调应收到全部已稳定的事件"


def test_hidden_and_missing_inbox_are_ignored(tmp_path):
    (tmp_path / ".tmp").write_text("半截", encoding="utf-8")
    watcher = InboxWatcher(tmp_path / "not-created", interval=1.0)
    assert watcher.poll(now=0.0) == []
    assert watcher.deferred_count == 0
    watcher = InboxWatcher(tmp_path, interval=1.0)
    assert watcher.poll(now=0.0) == []


def test_tray_menu_shows_status_pending_and_last_compare(app):
    tray = TrayController()
    tray.set_status("已对拍")
    tray.set_pending(7)
    stamp = tray.mark_compared()
    assert "已对拍" in tray.status_action.text()
    assert "7" in tray.pending_action.text()
    assert stamp in tray.last_compare_action.text()


def test_tray_minimize_hides_window_but_does_not_quit(app):
    tray = TrayController()
    window = QWidget()
    window.show()
    tray.set_window(window)
    assert window.isVisible()

    assert tray.minimize_to_tray() is True
    assert window.isVisible() is False
    assert tray.quitting is False
    assert tray.restore_window() is True
    assert window.isVisible() is True

    tray.request_quit()
    assert tray.quitting is True


def test_tray_has_three_bubble_types(app):
    tray = TrayController()
    seen: list[tuple[str, str]] = []
    tray.bubble_shown.connect(lambda kind, message: seen.append((kind, message)))

    assert set(BUBBLE_TYPES) == {"material", "pending", "failed"}
    tray.notify_material_arrived("platform_values.csv")
    tray.notify_pending_confirm(3)
    tray.notify_submit_failed("任务系统返回 500")
    assert [kind for kind, _ in seen] == ["material", "pending", "failed"]
    assert "500" in seen[-1][1]

    with pytest.raises(QcMetricParityError) as exc:
        tray.notify("unknown", "x")
    assert exc.value.code and exc.value.hint
