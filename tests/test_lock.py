"""并发锁自检（T32）：后到者跳过、跨进程有效、陈旧锁可回收。"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from qc_metric_parity.common.errors import LockBusyError
from qc_metric_parity.execute.lock import MetricLock

KEY = ("QC-MR-DIAG-01", "2026-09", "hospital-2026.09")
SRC = Path(__file__).parent.parent / "src"


def test_second_holder_is_skipped_with_busy_message(tmp_path):
    """第二个持有者被跳过：提示「已在跑」，不排队也不并发。"""
    notes: list[dict] = []
    first = MetricLock(KEY, lock_dir=tmp_path, audit=notes.append)
    with first:
        second = MetricLock(KEY, lock_dir=tmp_path)
        with pytest.raises(LockBusyError) as caught:
            second.acquire()
        assert caught.value.code == "E_LOCK_BUSY"
        assert "已在跑" in str(caught.value)
        assert "不排队" in caught.value.hint
    assert any(item["event"] == "lock.acquired" for item in notes)


def test_release_allows_next_holder(tmp_path):
    """释放后可再次抢占；锁文件按 (指标, 期间, 口径版本) 命名。"""
    first = MetricLock(KEY, lock_dir=tmp_path)
    first.acquire()
    assert first.path.is_file()
    first.release()
    assert not first.path.exists()
    second = MetricLock(KEY, lock_dir=tmp_path)
    second.acquire()
    try:
        assert second.held
    finally:
        second.release()


def test_stale_lock_is_reclaimed_with_audit_note(tmp_path):
    """崩溃遗留的锁按超时阈值回收，回收事件写审计。"""
    notes: list[dict] = []
    lock = MetricLock(KEY, lock_dir=tmp_path, stale_timeout=1.0, audit=notes.append)
    lock.lock_dir.mkdir(parents=True, exist_ok=True)
    lock.path.write_text(
        json.dumps({"pid": -1, "ts": time.time() - 100, "token": "crashed"}),
        encoding="utf-8",
    )
    with lock:
        assert lock.held
    reclaims = [item for item in notes if item["event"] == "lock.stale.reclaimed"]
    assert reclaims and reclaims[0]["code"] == "E_LOCK_STALE"


def test_cross_process_second_holder_is_skipped(tmp_path):
    """跨进程：父进程持锁时，子进程同样拿到「已在跑」，不排队。"""
    code = f"""
import sys
sys.path.insert(0, {str(SRC)!r})
from qc_metric_parity.execute.lock import MetricLock
from qc_metric_parity.common.errors import LockBusyError
try:
    MetricLock({KEY!r}, lock_dir={str(tmp_path)!r}).acquire()
except LockBusyError as exc:
    print(str(exc))
else:
    raise SystemExit("unexpectedly acquired")
"""
    with MetricLock(KEY, lock_dir=tmp_path):
        completed = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True, timeout=20
        )
    assert completed.returncode == 0, completed.stderr
    assert "已在跑" in completed.stdout
