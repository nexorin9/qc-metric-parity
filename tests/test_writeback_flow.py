"""确认与写回联动自检（T46）：四条路径在同一条链路上跑通。

对拍 → 确认 → 幂等提交 → 回执入账 → 状态推进，全程用本地假传输与内存库，
不联网、不连生产库。
"""

from __future__ import annotations

import pytest

from qc_metric_parity.adapters.itsm_client import HttpResponse, ItsmClient
from qc_metric_parity.common.errors import FieldMissingError
from qc_metric_parity.confirm.receipt import ReceiptBook
from qc_metric_parity.confirm.state_machine import StateMachine
from qc_metric_parity.confirm.submitter import Submitter
from qc_metric_parity.storage import db

BASE_URL = "https://itsm.internal/api"
TOKEN = "itsm-token-flow"
BATCH = "BATCH-FLOW-001"


class FakeTransport:
    """本地假传输：脚本化响应，按幂等键模拟服务端去重。"""

    def __init__(self, responses=()) -> None:
        self.responses = list(responses)
        self.calls: list[dict] = []
        self.by_key: dict[str, str] = {}

    def post(self, url, *, headers, json, timeout):
        self.calls.append({"url": url, "headers": dict(headers), "json": dict(json)})
        key = headers["Idempotency-Key"]
        if key in self.by_key:
            return HttpResponse(200, {"task_no": self.by_key[key]})
        item = self.responses.pop(0) if self.responses else HttpResponse(200, {"task_no": "TASK-DEFAULT"})
        if 200 <= item.status_code < 300 and item.body.get("task_no"):
            self.by_key[key] = item.body["task_no"]
        return item


def make_payload(**overrides):
    payload = {
        "task_no": "TASK-FLOW-001",
        "metric_code": "QC-MR-DIAG-01",
        "caliber_version": "hospital-2026.09",
        "period": "2026-09",
        "scope": "全院",
        "diff_summary": {"cell_count": 2, "max_abs_diff": 1.25, "columns": ["出院人次"]},
        "attribution": [
            {
                "dimension": "分子事件定义",
                "value": "主要诊断选择依据不同",
                "clause": "结算清单填写规范 §4",
                "quote": "住院诊疗过程",
                "offset": 12,
                "action": "采纳",
                "confirmed": True,
            }
        ],
        "owner_dept": "医务部",
        "due_date": "2026-10-15",
        "evidence_uri": "data/qc_metric_parity.sqlite3#snapshot=1",
    }
    payload.update(overrides)
    return payload


def make_submitter(transport, tmp_path, audit=None, conn=None):
    client = ItsmClient(
        base_url=BASE_URL,
        token=TOKEN,
        transport=transport,
        sleep=lambda _: None,
        backoff_base=0.01,
    )
    return Submitter(
        client=client,
        conn=conn if conn is not None else db.in_memory(),
        lock_dir=tmp_path,
        audit=audit,
    )


def confirmed_machine():
    machine = StateMachine("待跑")
    machine.apply("对拍")
    machine.apply("确认")
    return machine


def test_missing_field_blocks_request_and_state_stays(tmp_path):
    """缺字段：发送前拦截，无外发请求、无锁文件，状态停在待确认。"""
    machine = confirmed_machine()
    transport = FakeTransport([HttpResponse(400, {"error": "missing field"})])
    submitter = make_submitter(transport, tmp_path)
    payload = make_payload()
    payload.pop("owner_dept")

    with pytest.raises(FieldMissingError) as caught:
        submitter.submit(payload, batch_id=BATCH, def_hash="hash-v1")
    assert caught.value.code == "E_FIELD_MISSING"
    assert "owner_dept" in str(caught.value)
    assert transport.calls == []
    assert machine.state == "待确认"
    assert list(tmp_path.glob("*.lock")) == []


def test_500_then_success_single_task_with_retry_in_audit(tmp_path):
    """500 → 成功：只产生一条任务，重投次数进审计，状态推进到已签收。"""
    machine = confirmed_machine()
    notes: list[dict] = []
    transport = FakeTransport(
        [
            HttpResponse(500, {"error": "db down"}),
            HttpResponse(200, {"task_no": "TASK-RETRY-OK"}),
        ]
    )
    submitter = make_submitter(transport, tmp_path, audit=notes.append)
    receipt = submitter.submit(make_payload(), batch_id=BATCH, def_hash="hash-v1")

    assert receipt.task_no == "TASK-RETRY-OK"
    assert receipt.attempts == 2
    assert len(transport.calls) == 2
    ok_notes = [item for item in notes if item["event"] == "itsm.submit.ok"]
    assert ok_notes and ok_notes[0]["attempts"] == 2

    assert machine.apply("提交") == "已提交"
    book = ReceiptBook(audit=notes.append)
    entry = book.record(receipt, metric_code="QC-MR-DIAG-01", period="2026-09", caliber_version="hospital-2026.09")
    book.sign_off(entry)
    assert machine.apply("签收") == "已签收"
    assert book.history()[0].task_no == receipt.task_no


def test_idempotent_replay_returns_same_task_no(tmp_path):
    """幂等重投：同键再提交返回原任务号，不新建任务、不重复 POST。"""
    machine = confirmed_machine()
    transport = FakeTransport([HttpResponse(200, {"task_no": "TASK-IDEM"})])
    submitter = make_submitter(transport, tmp_path)
    first = submitter.submit(make_payload(), batch_id=BATCH, def_hash="hash-v1")
    second = submitter.submit(make_payload(), batch_id=BATCH, def_hash="hash-v1")

    assert first.task_no == second.task_no == "TASK-IDEM"
    assert first.idempotency_key == second.idempotency_key
    assert second.replayed is True
    assert len(transport.calls) == 1
    assert machine.apply("提交") == "已提交"
    assert submitter.receipt_for(first.idempotency_key).task_no == "TASK-IDEM"


def test_partial_failure_is_visible_per_row(tmp_path):
    """部分失败：逐条结果可见，不合并成一次整体失败。"""
    machine = confirmed_machine()
    transport = FakeTransport(
        [
            HttpResponse(
                207,
                {
                    "task_no": "TASK-PARTIAL",
                    "results": [
                        {"dept": "呼吸内科", "ok": True},
                        {"dept": "心内科", "ok": False},
                    ],
                },
            )
        ]
    )
    submitter = make_submitter(transport, tmp_path)
    receipt = submitter.submit(make_payload(), batch_id=BATCH, def_hash="hash-v1")

    assert receipt.partial is True
    assert len(receipt.items) == 2
    assert receipt.items[0]["ok"] is True
    assert receipt.items[1]["ok"] is False
    book = ReceiptBook()
    entry = book.record(receipt, metric_code="QC-MR-DIAG-01", period="2026-09", caliber_version="hospital-2026.09")
    assert entry.partial is True
    assert entry.items[1] == {"dept": "心内科", "ok": False}
    machine.apply("提交")
    assert machine.state == "已提交"
