"""投递目录增量监听：文件写稳后再处理。

平台公布值快照可能很大，写到一半就解析会得到半截内容。这里按
``(文件大小, 修改时间)`` 双重签名判定稳定：**签名在一个轮询间隔内不再变化**
才交给回调；未稳定的文件延后处理并计入 ``deferred_count``，绝不解析半截文件。

轮询由调用方驱动（``poll(now=...)``），内部不开线程、不建 ``QTimer`` ——
桌面壳把 ``poll`` 挂到自己的定时器上，测试用假时间直接驱动。
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

__all__ = ["FileSignature", "InboxEvent", "InboxWatcher", "EVENT_ADD", "EVENT_MODIFY"]

EVENT_ADD = "add"
EVENT_MODIFY = "modify"


@dataclass(frozen=True)
class FileSignature:
    """判断文件是否写稳的双重签名。"""

    size: int
    mtime_ns: int


@dataclass(frozen=True)
class InboxEvent:
    """一次可处理的投递事件。"""

    path: Path
    event: str
    size: int
    mtime_ns: int


class InboxWatcher:
    """轮询投递目录、去重、延后半写文件。"""

    def __init__(
        self,
        inbox: str | Path,
        callback: Callable[[InboxEvent], None] | None = None,
        *,
        interval: float = 1.0,
    ) -> None:
        self.inbox = Path(inbox)
        self.callback = callback
        self.interval = float(interval)
        self._pending: dict[Path, tuple[FileSignature, float, str]] = {}
        self._processed: dict[Path, FileSignature] = {}
        self.deferred_count = 0

    @property
    def deferred_paths(self) -> list[Path]:
        """仍在等待写稳的文件（按路径排序，便于界面展示）。"""
        return sorted(self._pending)

    @property
    def processed_paths(self) -> list[Path]:
        return sorted(self._processed)

    @staticmethod
    def _signature(path: Path) -> FileSignature | None:
        try:
            stat = path.stat()
        except OSError:  # 文件在扫描瞬间被移走，跳过这一轮
            return None
        return FileSignature(stat.st_size, stat.st_mtime_ns)

    def _files(self) -> Iterable[Path]:
        if not self.inbox.is_dir():
            return []
        return sorted(
            path for path in self.inbox.iterdir()
            if path.is_file() and not path.name.startswith(".")
        )

    def poll(self, *, now: float | None = None) -> list[InboxEvent]:
        """扫描一次投递目录；返回本轮确认稳定的事件列表。"""
        current_time = time.monotonic() if now is None else float(now)
        paths = list(self._files())
        present = set(paths)

        # 文件被移走：清掉它的待处理与已处理记录，下次再出现按新增算。
        for path in list(self._pending):
            if path not in present:
                del self._pending[path]
        for path in list(self._processed):
            if path not in present:
                del self._processed[path]

        events: list[InboxEvent] = []
        for path in paths:
            signature = self._signature(path)
            if signature is None:
                continue
            pending = self._pending.get(path)
            if pending is None:
                event_type = EVENT_ADD if path not in self._processed else EVENT_MODIFY
                self._pending[path] = (signature, current_time, event_type)
                continue

            previous, first_seen, event_type = pending
            if signature != previous:
                # 半写文件：大小或时间又变了，重新计时，绝不解析这一版。
                self._pending[path] = (signature, current_time, event_type)
                continue
            if current_time - first_seen < self.interval:
                continue

            del self._pending[path]
            self._processed[path] = signature
            event = InboxEvent(path, event_type, signature.size, signature.mtime_ns)
            events.append(event)
            if self.callback is not None:
                self.callback(event)

        self.deferred_count = len(self._pending)
        return events
