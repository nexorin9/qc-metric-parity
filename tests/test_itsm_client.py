"""ITSM 出站适配器的协议与失败路径自检（T16）。

本地假传输覆盖：400 缺字段不发请求、500 后重投成功、幂等重投同一任务号、
5xx 耗尽、超时分类、脱敏日志；全程不联网、不真睡。
"""

from __future__ import annotations

import builtins
import hashlib

import pytest

from qc_metric_parity.adapters.itsm_client import (
    BODY_FIELDS,
    TASK_PATH,
    HttpResponse,
    ItsmClient,
    Transport,
    idempotency_key,
    validate_payload,
)
from qc_metric_parity.common.config import mask_secret
from qc_metric_parity.common.errors import FieldMissingError, Non2xxError, TimeoutError
from qc_metric_parity.common.logging import configure

BASE_URL = "https://itsm.internal/api"
TOKEN = "itsm-token-9f8e7d6c"


def make_payload(**overrides):
    payload = {
        "task_no": "TASK-2026-001",
        "metric_code": "QC-MR-DIAG-01",
        "caliber_version": "v2026.09",
        "period": "2026-09",
        "scope": "住院",
        "diff_summary": {"cell_count": 3, "max_abs_diff": 1.25, "columns": ["出院人次", "手术人次"]},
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


class FakeTransport:
    """本地假传输：记录请求、脚本化响应、按幂等键模拟服务端去重。"""

    def __init__(self, responses=()):
        self.responses = list(responses)
        self.calls: list[dict] = []
        self.by_key: dict[str, str] = {}

    def post(self, url, *, headers, json, timeout):
        self.calls.append(
            {"url": url, "headers": dict(headers), "json": dict(json), "timeout": timeout}
        )
        key = headers["Idempotency-Key"]
        if key in self.by_key:
            return HttpResponse(200, {"task_no": self.by_key[key]})
        item = self.responses.pop(0) if self.responses else HttpResponse(200, {"task_no": "TASK-DEFAULT"})
        if isinstance(item, Exception):
            raise item
        if 200 <= item.status_code < 300 and item.body.get("task_no"):
            self.by_key[key] = item.body["task_no"]
        return item


def make_client(transport, sleeps):
    return ItsmClient(
        base_url=BASE_URL,
        token=TOKEN,
        transport=transport,
        sleep=sleeps.append,
        backoff_base=0.01,
    )


def test_transport_protocol_and_body_contract():
    """假传输满足协议；成功请求的路径、头与 body 字段严格按规范。"""
    transport = FakeTransport([HttpResponse(200, {"task_no": "TASK-OK"})])
    sleeps: list[float] = []
    client = make_client(transport, sleeps)

    assert isinstance(transport, Transport)
    result = client.submit(make_payload())
    assert result.task_no == "TASK-OK"
    assert result.attempts == 1
    call = transport.calls[0]
    assert call["url"] == BASE_URL + TASK_PATH
    assert call["headers"]["Authorization"] == f"Bearer {TOKEN}"
    assert call["headers"]["Content-Type"] == "application/json"
    assert call["headers"]["Idempotency-Key"] == client.idempotency_key(make_payload())
    assert tuple(call["json"].keys()) == BODY_FIELDS
    assert sleeps == []


def test_idempotency_key_matches_sha256_formula():
    payload = make_payload()
    key = idempotency_key(payload)
    expected = hashlib.sha256("QC-MR-DIAG-01|2026-09|v2026.09|住院".encode("utf-8")).hexdigest()
    assert key == expected
    assert "def_hash" not in payload  # def_hash 只参与哈希，不进入 body


def test_missing_field_is_rejected_before_request():
    """400 缺字段场景：发送前拦截，不发请求、不推进状态。"""
    transport = FakeTransport([HttpResponse(400, {"error": "missing field"})])
    sleeps: list[float] = []
    client = make_client(transport, sleeps)
    payload = make_payload()
    del payload["owner_dept"]

    with pytest.raises(FieldMissingError) as caught:
        client.submit(payload)
    assert caught.value.code == "E_FIELD_MISSING"
    assert "owner_dept" in str(caught.value)
    assert "不发请求" in caught.value.hint or "不推进状态" in caught.value.hint
    assert transport.calls == []
    assert sleeps == []
    assert client._receipts == {}


@pytest.mark.parametrize(
    "mutate",
    [
        lambda p: p["diff_summary"].pop("cell_count"),
        lambda p: p["attribution"][0].pop("quote"),
        lambda p: p["diff_summary"].__setitem__("columns", "not-a-list"),
    ],
)
def test_nested_missing_fields_also_block_request(mutate):
    transport = FakeTransport()
    sleeps: list[float] = []
    payload = make_payload()
    mutate(payload)
    with pytest.raises(FieldMissingError):
        make_client(transport, sleeps).submit(payload)
    assert transport.calls == []


def test_500_then_success_with_exponential_backoff():
    transport = FakeTransport(
        [
            HttpResponse(500, {"error": "db down"}),
            HttpResponse(200, {"task_no": "TASK-RETRY-OK"}),
        ]
    )
    sleeps: list[float] = []
    result = make_client(transport, sleeps).submit(make_payload())
    assert result.task_no == "TASK-RETRY-OK"
    assert result.attempts == 2
    assert len(transport.calls) == 2
    assert sleeps == [0.01]


def test_5xx_exhausts_at_two_retries():
    transport = FakeTransport(
        [
            HttpResponse(503, {}),
            HttpResponse(502, {}),
            HttpResponse(500, {}),
            HttpResponse(200, {"task_no": "SHOULD-NOT-HAPPEN"}),
        ]
    )
    sleeps: list[float] = []
    with pytest.raises(Non2xxError) as caught:
        make_client(transport, sleeps).submit(make_payload())
    assert caught.value.code == "E_NON_2XX"
    assert getattr(caught.value, "kind", None) == "system"
    assert "pending_writeback" in caught.value.hint
    assert len(transport.calls) == 3
    assert sleeps == [0.01, 0.02]  # 指数退避 ≤2 次


def test_400_business_reject_is_not_retried():
    transport = FakeTransport([HttpResponse(400, {"error": "业务拒绝"})])
    sleeps: list[float] = []
    with pytest.raises(Non2xxError) as caught:
        make_client(transport, sleeps).submit(make_payload())
    assert getattr(caught.value, "kind", None) == "business"
    assert len(transport.calls) == 1
    assert sleeps == []


def test_idempotent_replay_returns_same_task_no():
    """同一幂等键再次提交返回原回执，不产生第二份任务请求。"""
    transport = FakeTransport([HttpResponse(200, {"task_no": "TASK-IDEM"})])
    sleeps: list[float] = []
    client = make_client(transport, sleeps)
    first = client.submit(make_payload())
    second = client.submit(make_payload())
    assert first.task_no == second.task_no == "TASK-IDEM"
    assert first.idempotency_key == second.idempotency_key
    assert len(transport.calls) == 1


def test_server_side_idempotency_across_client_instances():
    """客户端重启后幂等键仍相同：服务端按 Idempotency-Key 返回原任务号。"""
    transport = FakeTransport([HttpResponse(200, {"task_no": "TASK-SHARED"})])
    sleeps: list[float] = []
    first = make_client(transport, sleeps).submit(make_payload())
    second = make_client(transport, sleeps).submit(make_payload())
    assert second.task_no == first.task_no == "TASK-SHARED"
    assert len(transport.calls) == 2
    assert transport.calls[0]["headers"]["Idempotency-Key"] == transport.calls[1]["headers"]["Idempotency-Key"]


def test_timeout_is_classified_and_retried():
    transport = FakeTransport(
        [builtins.TimeoutError("read timeout"), HttpResponse(200, {"task_no": "TASK-TIMEOUT"})]
    )
    sleeps: list[float] = []
    result = make_client(transport, sleeps).submit(make_payload())
    assert result.task_no == "TASK-TIMEOUT"
    assert sleeps == [0.01]

    exhausted = FakeTransport([builtins.TimeoutError("read timeout")] * 3)
    with pytest.raises(TimeoutError) as caught:
        make_client(exhausted, []).submit(make_payload())
    assert caught.value.code == "E_TIMEOUT"


def test_partial_success_keeps_per_item_results():
    transport = FakeTransport(
        [HttpResponse(207, {"task_no": "TASK-PARTIAL", "results": [{"ok": True}, {"ok": False}]})]
    )
    result = make_client(transport, []).submit(make_payload())
    assert result.partial is True
    assert len(result.items) == 2
    assert result.items[1]["ok"] is False


def test_missing_receipt_number_is_reported():
    transport = FakeTransport([HttpResponse(200, {"status": "accepted"})])
    with pytest.raises(Non2xxError) as caught:
        make_client(transport, []).submit(make_payload())
    assert "task_no" in str(caught.value)


def test_logs_contain_no_plaintext_token(tmp_path):
    path = configure(log_dir=tmp_path, to_stderr=False)
    transport = FakeTransport([HttpResponse(200, {"task_no": "TASK-LOG"})])
    make_client(transport, []).submit(make_payload())
    text = path.read_text(encoding="utf-8")
    assert TOKEN not in text
    assert mask_secret(TOKEN) in text
    assert TASK_PATH in text
