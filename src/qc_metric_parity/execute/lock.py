"""本地文件锁：同一指标的同批次只跑一次、只提交一次。

锁键 = (指标编号, 统计期间, 口径版本)，跨进程用原子 ``O_CREAT|O_EXCL`` 抢占，
不排队也不并发：后到者立刻抛 ``LockBusyError``（「已在跑」）并跳过本指标。

崩溃遗留的锁由锁文件里的 ``pid + 时间戳`` 判定：超过阈值或原进程已不存在即回收，
回收事件写审计（``E_LOCK_STALE``），不静默抹掉别人正在跑的锁。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Iterable

from ..common.errors import LockBusyError
from ..common.logging import log_event

DEFAULT_STALE_TIMEOUT = 60.0
AuditCallback = Callable[[dict[str, Any]], None]


def _pid_alive(pid: int) -> bool:
    """判断锁文件里记录的进程是否还活着。"""
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # 权限不足说明进程存在
    return True


class MetricLock:
    """按 (指标, 期间, 口径版本) 加的跨进程文件锁。"""

    def __init__(
        self,
        key: str | Iterable[str],
        *,
        lock_dir: str | Path | None = None,
        stale_timeout: float = DEFAULT_STALE_TIMEOUT,
        audit: AuditCallback | None = None,
    ) -> None:
        parts = [str(key)] if isinstance(key, str) else [str(part) for part in key]
        self.key = tuple(parts)
        self.digest = hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()
        self.lock_dir = Path(lock_dir) if lock_dir is not None else Path("data/locks")
        self.path = self.lock_dir / f"{self.digest}.lock"
        self.stale_timeout = float(stale_timeout)
        self.audit = audit
        self._token = f"{os.getpid()}-{uuid.uuid4().hex}"
        self._owns = False

    @property
    def held(self) -> bool:
        return self._owns

    def _note(self, event: str, **payload: Any) -> None:
        record = {"event": event, "key": list(self.key), **payload}
        if self.audit is not None:
            self.audit(record)
        log_event(event, **{key: value for key, value in record.items() if key != "event"})

    def _reclaim_if_stale(self) -> bool:
        """陈旧锁回收；返回是否确实清掉了锁文件。"""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            data = {}
        try:
            stamp = float(data.get("ts", 0))
        except (TypeError, ValueError):
            stamp = 0.0
        try:
            pid = int(data.get("pid", -1))
        except (TypeError, ValueError):
            pid = -1
        age = time.time() - stamp
        stale = age > self.stale_timeout or not _pid_alive(pid)
        if not stale:
            return False
        try:
            self.path.unlink()
        except FileNotFoundError:
            return False
        self._note(
            "lock.stale.reclaimed",
            code="E_LOCK_STALE",
            age_seconds=round(age, 3),
            previous_pid=pid,
            hint="进程崩溃遗留的锁已按超时阈值回收，原批次未产生的结果不复用",
        )
        return True

    def acquire(self) -> "MetricLock":
        """抢占锁；已被占用立即跳过（不排队），陈旧锁先回收再抢。"""
        if self._owns:
            return self
        self.lock_dir.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
            except FileExistsError:
                if self._reclaim_if_stale():
                    continue
                raise LockBusyError(
                    f"已在跑：同一指标的同批次正在处理（键={'|'.join(self.key)}）",
                    hint="后到者跳过本指标、不排队也不并发重跑；请等待当前批次结束后重试",
                ) from None
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(
                    {"pid": os.getpid(), "token": self._token, "ts": time.time(), "key": list(self.key)},
                    handle,
                    ensure_ascii=False,
                )
            self._owns = True
            self._note("lock.acquired", level=logging.INFO)
            return self
        raise LockBusyError(
            f"已在跑：锁文件被反复重建，跳过本指标（键={'|'.join(self.key)}）",
            hint="请检查是否有其他进程持续抢占同一指标锁",
        )

    def release(self) -> None:
        """释放自己持有的锁；不是自己的锁不碰。"""
        if not self._owns:
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            data = {}
        if data.get("token") == self._token:
            try:
                self.path.unlink()
            except FileNotFoundError:
                pass
        self._owns = False
        self._note("lock.released")

    def __enter__(self) -> "MetricLock":
        return self.acquire()

    def __exit__(self, *exc_info: object) -> None:
        self.release()
