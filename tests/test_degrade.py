"""模型降级自检（T45）：差异仍可确认提交，归因/责任人/状态不被自动改动。"""

from __future__ import annotations

import pytest

from qc_metric_parity.confirm.degrade import (
    DEGRADED_ATTRIBUTION,
    classify_model_failure,
    degrade_batch,
)
from qc_metric_parity.gateway.model_gateway import (
    Gateway4xxError,
    Gateway5xxError,
    GatewayParseError,
    GatewaySchemaError,
    GatewayTimeoutError,
)

DIFF_ROWS = [
    {"指标编号": "QC-MR-DIAG-01", "科室": "呼吸内科", "维度": "出院人次", "差值": 2},
    {"指标编号": "QC-MR-DIAG-01", "科室": "心内科", "维度": "出院人次", "差值": 1},
]


@pytest.mark.parametrize(
    "error, expected",
    [
        (GatewayTimeoutError("超时"), "E_MODEL_TIMEOUT"),
        (Gateway4xxError("401"), "E_MODEL_4XX"),
        (Gateway5xxError("503"), "E_MODEL_5XX"),
        (GatewayParseError("不是 JSON"), "E_MODEL_UNPARSEABLE"),
        (GatewaySchemaError("维度域外"), "E_SCHEMA_INVALID"),
    ],
)
def test_failure_classification(error, expected):
    """模型超时 / 4xx / 5xx / 解析 / schema 分别归类。"""
    assert classify_model_failure(error) == expected


def test_degraded_batch_is_still_confirmable_and_submittable():
    """差异是确定性事实：降级后仍可逐条确认与提交。"""
    batch = degrade_batch(DIFF_ROWS, failure=Gateway5xxError("503"), state="待确认")
    assert batch.confirmable is True
    assert batch.submittable is True
    assert len(batch.rows) == 2


def test_no_auto_attribution_owner_submit_or_state_advance():
    """禁止行为：不自动填归因、不指派责任人、不自动提交、不推进状态。"""
    notes: list[dict] = []
    batch = degrade_batch(
        DIFF_ROWS,
        failure=GatewayTimeoutError("超时"),
        state="待确认",
        audit=notes.append,
    )
    assert batch.attribution_column() == DEGRADED_ATTRIBUTION
    assert batch.attribution_rows == ()  # 没有自动生成的归因行
    assert batch.owner_dept is None
    assert batch.submitted is False
    assert batch.state == "待确认"  # 状态快照原样，无人工确认不推进
    audit = notes[0]
    assert audit["attribution_rows"] == 0
    assert audit["auto_submitted"] is False
    assert audit["auto_owner_assigned"] is False


def test_degrade_is_visible_in_export():
    """降级状态在导出里显式可见：逐行写明归因占位与降级原因。"""
    batch = degrade_batch(DIFF_ROWS, reason_code="E_MODEL_UNREACHABLE")
    exported = batch.as_export()
    assert exported["degraded"] is True
    assert exported["reason_code"] == "E_MODEL_UNREACHABLE"
    assert exported["attribution_column"] == DEGRADED_ATTRIBUTION
    assert len(exported["rows"]) == 2
    for row in exported["rows"]:
        assert row["归因"] == DEGRADED_ATTRIBUTION
        assert row["降级标记"] == "是"
        assert "E_MODEL_UNREACHABLE" in row["降级原因"]


def test_degrade_does_not_mutate_input_rows():
    """降级只生成新视图，不改调用方传入的差异行。"""
    rows = [dict(item) for item in DIFF_ROWS]
    snapshot = [dict(item) for item in rows]
    degrade_batch(rows, failure=GatewayParseError("坏 JSON"))
    assert rows == snapshot
