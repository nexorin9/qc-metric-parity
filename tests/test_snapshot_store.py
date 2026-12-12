"""差异快照增量入库自检（T22）。

验收口径：同一期重跑两次，两批都能按批次号取回、互不覆盖；旧批次打
``superseded`` 标记而非删除；归档导出可重复执行且已有归档不丢。
"""

from __future__ import annotations

import copy
import json

import pytest

from qc_metric_parity.app import skeleton_data
from qc_metric_parity.common.errors import QcMetricParityError
from qc_metric_parity.engine.diff_matrix import DiffRow
from qc_metric_parity.storage.db import in_memory
from qc_metric_parity.storage.snapshot_store import (
    SnapshotStore,
    append_snapshot,
    archive_old_batches,
    content_hash,
    get_batch,
    get_matrix,
    list_batches,
    make_batch_id,
)

METRIC = "QC-MR-DIAG-01"
PERIOD = "2026-09"
VERSION = "hospital-2026.09 / platform-2026.09"


def _rows() -> list[DiffRow]:
    return skeleton_data.skeleton_rows()[:6]


def _second_run(rows: list[DiffRow]) -> list[DiffRow]:
    changed = copy.deepcopy(rows)
    changed[0].published_value = 999.0
    return changed


def test_two_runs_on_same_period_are_both_retrievable():
    """同期两次运行：旧批次没被覆盖，也没有被删除。"""
    conn = in_memory()
    first_rows = _rows()
    second_rows = _second_run(first_rows)
    first = append_snapshot(conn, METRIC, PERIOD, VERSION, "batch-1", first_rows)
    second = append_snapshot(conn, METRIC, PERIOD, VERSION, "batch-2", second_rows)

    assert get_batch(conn, "batch-1").rows == first_rows
    assert get_batch(conn, "batch-2").rows == second_rows
    assert first.content_digest == content_hash(first_rows)
    assert second.content_digest == content_hash(second_rows)
    assert first.content_digest != second.content_digest
    assert conn.execute("SELECT COUNT(*) FROM diff_snapshot").fetchone()[0] == 2


def test_old_batch_is_superseded_not_deleted():
    conn = in_memory()
    append_snapshot(conn, METRIC, PERIOD, VERSION, "batch-1", _rows())
    second = append_snapshot(conn, METRIC, PERIOD, VERSION, "batch-2", _rows())
    first = get_batch(conn, "batch-1")
    assert first.superseded is True
    assert second.superseded is False
    assert first.archived is False
    assert [item.batch_id for item in list_batches(conn, METRIC, PERIOD, VERSION)] == [
        "batch-1", "batch-2"
    ]


def test_batch_id_carries_timestamp_and_content_hash():
    rows = _rows()
    batch_id = make_batch_id(METRIC, PERIOD, VERSION, rows)
    assert batch_id.startswith(f"{METRIC}-{PERIOD}-")
    assert content_hash(rows)[:12] in batch_id
    assert len(batch_id.split("-")) >= 6
    assert content_hash(rows) == content_hash(copy.deepcopy(rows))


def test_get_matrix_matches_view_row_contract():
    conn = in_memory()
    rows = _rows()
    append_snapshot(conn, METRIC, PERIOD, VERSION, "batch-1", rows)
    matrix = get_matrix(conn, "batch-1")
    assert matrix == [row.to_row() for row in rows]
    assert "分类" in matrix[0] and "差值" in matrix[0]


def test_archive_exports_then_marks_and_is_repeatable(tmp_path):
    conn = in_memory()
    append_snapshot(conn, METRIC, PERIOD, VERSION, "batch-1", _rows())
    append_snapshot(conn, METRIC, PERIOD, VERSION, "batch-2", _rows())
    # 测试里把落库时间调到截止线之前，模拟「老批次」（模块本身不提供改写入口）
    conn.execute("UPDATE diff_snapshot SET created_at='2025-01-01T00:00:00'")
    conn.commit()

    archive_path = tmp_path / "archive" / "snapshots.json"
    result = archive_old_batches(conn, "2026-01-01T00:00:00", archive_path)
    assert result.count == 2 and result.total == 2
    payload = json.loads(archive_path.read_text(encoding="utf-8"))
    assert {item["batch_id"] for item in payload} == {"batch-1", "batch-2"}
    assert all(item["rows"] for item in payload)
    assert all(item["content_hash"] for item in payload)
    assert get_batch(conn, "batch-1").archived is True

    repeat = archive_old_batches(conn, "2026-01-01T00:00:00", archive_path)
    assert repeat.count == 0 and repeat.total == 2
    assert len(json.loads(archive_path.read_text(encoding="utf-8"))) == 2


def test_missing_batch_reports_code_and_hint():
    conn = in_memory()
    with pytest.raises(QcMetricParityError) as exc:
        get_batch(conn, "not-a-batch")
    assert exc.value.code
    assert exc.value.hint


def test_store_facade_round_trip():
    store = SnapshotStore(in_memory())
    rows = _rows()
    batch = store.append(METRIC, PERIOD, VERSION, "batch-1", rows)
    assert store.get(batch.batch_id).rows == rows
    assert store.list(metric=METRIC)[0].batch_id == "batch-1"
