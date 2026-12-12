"""双侧编排自检（T31）：单侧失败保留另一侧、双侧失败不产空表、摘要可审计。"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from qc_metric_parity.adapters.base import MetricCellRow
from qc_metric_parity.caliber.definition import load_definition
from qc_metric_parity.common.errors import (
    ExecutionError,
    PermissionError as QcPermissionError,
    TimeoutError as QcTimeoutError,
)
from qc_metric_parity.execute.dual_runner import HOSPITAL_SIDE, PLATFORM_SIDE, run_dual

SAMPLES = Path(__file__).parent / "samples"
DEFINITION = load_definition(SAMPLES / "metric_one.sql")


def make_row(side: str) -> MetricCellRow:
    return MetricCellRow(
        metric_code=DEFINITION.metric_code,
        caliber_version=DEFINITION.caliber_version,
        period=DEFINITION.period,
        dept="呼吸内科",
        dimension="enc_count",
        value=1.0,
        source_side=side,
    )


class SideAwareAdapter:
    """本地假适配器：按调用顺序分别脚本化院方/平台侧，不连任何库。"""

    name = "side-aware"

    def __init__(self, hospital=None, platform=None) -> None:
        self.configs = [dict(hospital or {}), dict(platform or {})]
        self.calls: list[dict] = []

    def fetch(self):
        index = min(len(self.calls), 1)  # 双侧编排固定先院方、后平台
        config = self.configs[index]
        self.calls.append(config)
        if config.get("delay"):
            time.sleep(config["delay"])
        if config.get("error") is not None:
            raise config["error"]
        return list(config.get("rows", []))


def run_with(adapter, *, audit=None, hospital_vector=None, platform_vector=None, timeout=5.0):
    return run_dual(
        DEFINITION,
        hospital_vector or DEFINITION.vector("院方口径"),
        platform_vector or DEFINITION.vector("平台口径"),
        adapter,
        audit=audit,
        timeout=timeout,
    )


def test_both_sides_ok_produce_matrix_and_summary():
    """两侧都成功：矩阵含两侧行，摘要两条 ok。"""
    audits: list[dict] = []
    adapter = SideAwareAdapter(
        {"rows": [make_row(HOSPITAL_SIDE)]},
        {"rows": [make_row(PLATFORM_SIDE)]},
    )
    result = run_with(adapter, audit=audits.append)
    assert result.ok
    assert result.pending == set()
    assert len(result.matrix) == 2
    assert audits[0]["status"] == "ok"
    assert audits[0]["hospital"]["status"] == "ok"
    assert audits[0]["platform"]["status"] == "ok"
    assert "seconds" in audits[0]["hospital"]


def test_one_side_timeout_keeps_other_side():
    """单侧超时：保留另一侧、标「单侧不可用」进 pending、矩阵照常产出。"""
    audits: list[dict] = []
    adapter = SideAwareAdapter(
        {"error": QcTimeoutError("查询超时")},
        {"rows": [make_row(PLATFORM_SIDE)]},
    )
    result = run_with(adapter, audit=audits.append)
    assert result.hospital_rows == []
    assert len(result.platform_rows) == 1
    assert any("单侧不可用" in item for item in result.pending)
    assert HOSPITAL_SIDE in result.failed_sides
    assert result.matrix == result.platform_rows  # 不造空表、不补 0
    assert result.unavailable[HOSPITAL_SIDE].endswith("单侧不可用")
    assert result.pending_cells and result.pending_cells[0][-1] == "单侧不可用"
    assert audits[0]["hospital"]["reason_code"] == "E_TIMEOUT"


def test_one_side_permission_keeps_other_side():
    """单侧只读账号无权限：另一侧结果不受影响。"""
    audits: list[dict] = []
    adapter = SideAwareAdapter(
        {"rows": [make_row(HOSPITAL_SIDE)]},
        {"error": QcPermissionError("无 SELECT 权限")},
    )
    result = run_with(adapter, audit=audits.append)
    assert len(result.hospital_rows) == 1
    assert PLATFORM_SIDE in result.failed_sides
    assert audits[0]["platform"]["reason_code"] == "E_PERMISSION_DENIED"


def test_missing_caliber_vector_is_one_side_failure():
    """口径向量缺项：该侧渲染即失败，另一侧仍产出，不产出空表。"""
    vector = dict(DEFINITION.vector("平台口径"))
    vector.pop("exclude_rule")
    adapter = SideAwareAdapter({"rows": [make_row(HOSPITAL_SIDE)]})
    result = run_with(adapter, platform_vector=vector)
    assert PLATFORM_SIDE in result.failed_sides
    assert any("单侧不可用" in item for item in result.pending)
    assert len(result.matrix) == 1
    assert len(adapter.calls) == 1  # 平台侧在渲染阶段就失败，没有执行请求


def test_real_watchdog_timeout_marks_side():
    """真实超时：慢侧被看门狗切断，快侧保留，不阻塞测试进程。"""
    adapter = SideAwareAdapter(
        {"delay": 0.3, "rows": [make_row(HOSPITAL_SIDE)]},
        {"rows": [make_row(PLATFORM_SIDE)]},
    )
    started = time.monotonic()
    result = run_with(adapter, timeout=0.01)
    assert time.monotonic() - started < 0.2
    assert HOSPITAL_SIDE in result.failed_sides
    assert len(result.platform_rows) == 1
    assert result.matrix


def test_both_sides_fail_raises_explicit_error():
    audits: list[dict] = []
    adapter = SideAwareAdapter(
        {"error": QcTimeoutError("查询超时")},
        {"error": QcTimeoutError("查询超时")},
    )
    with pytest.raises(ExecutionError) as caught:
        run_with(adapter, audit=audits.append)
    assert caught.value.code == "E_EXEC_FAILED"
    assert "不产出空差异表" in str(caught.value)
    assert audits and audits[0]["status"] == "partial"
