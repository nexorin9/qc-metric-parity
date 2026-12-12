"""审计链自检（T23）。

验收口径：只有追加入口；两端口径原句与偏移、模型元数据、人工动作（含驳回
原因与改写前后）全部进链；导出归档包含全部证据字段且不泄漏凭据。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from qc_metric_parity.common.errors import AppendOnlyError, FieldMissingError
from qc_metric_parity.storage.audit_chain import (
    AuditChain,
    BASIS,
    HUMAN_ACTION,
    MODEL_CALL,
    fingerprint,
    mask_base_url,
)
from qc_metric_parity.storage.db import in_memory

METRIC = "QC-MR-DIAG-01"
PERIOD = "2026-09"
VERSION = "hospital-2026.09 / platform-2026.09"
MODULE_PATH = (
    Path(__file__).resolve().parents[1]
    / "src" / "qc_metric_parity" / "storage" / "audit_chain.py"
)


@pytest.fixture()
def chain():
    return AuditChain(in_memory())


def _seed_basis(chain: AuditChain) -> int:
    return chain.record_attribution_basis(
        actor_role="信息科数据岗",
        metric_code=METRIC,
        period=PERIOD,
        caliber_version=VERSION,
        dimension="分子事件定义",
        value="住院首诊",
        hospital_quote="主诊断按住院诊疗过程选择",
        hospital_offset=176,
        platform_quote="以住院期间首个明确诊断计入分子",
        platform_offset=200,
        clause="R1 · 医保结算清单字段规范.md §4",
        cell="心血管内科 · 主诊断命中例数",
        evidence_uri="evidence://caliber_note.txt#176",
    )


def test_attribution_basis_stores_two_sides_offsets_and_clause(chain):
    event_id = _seed_basis(chain)
    payload = chain.events(METRIC)[0]["payload"]
    assert event_id > 0
    assert payload["hospital"]["quote"] == "主诊断按住院诊疗过程选择"
    assert payload["hospital"]["offset"] == 176
    assert payload["platform"]["quote"] == "以住院期间首个明确诊断计入分子"
    assert payload["platform"]["offset"] == 200
    assert "§4" in payload["clause"]


def test_model_call_stores_metadata_and_masks_url(chain):
    chain.record_model_call(
        actor_role="模型网关",
        metric_code=METRIC,
        period=PERIOD,
        caliber_version=VERSION,
        model="hospital-llm-v2",
        base_url="https://svc:Pa55@model.internal:8443/v1/chat?key=secret",
        request_fingerprint=fingerprint({"q": "差异归因"}),
        response_fingerprint=fingerprint({"a": "分子事件定义"}),
        latency_ms=812,
        token_usage={"prompt": 120, "completion": 48},
        retries=2,
        degraded=False,
        accepted=True,
    )
    payload = chain.events(METRIC, event_type=MODEL_CALL)[0]["payload"]
    for key in (
        "model", "base_url", "request_fingerprint", "response_fingerprint",
        "latency_ms", "token_usage", "retries", "degraded", "accepted",
    ):
        assert key in payload
    assert payload["base_url"] == "https://model.internal:8443/***"
    assert "Pa55" not in json.dumps(payload, ensure_ascii=False)
    assert "secret" not in json.dumps(payload, ensure_ascii=False)
    assert mask_base_url("not-a-url") == "***"


def test_reject_requires_reason_and_does_not_append(chain):
    with pytest.raises(FieldMissingError) as exc:
        chain.record_human_action(
            actor_role="质控主管",
            metric_code=METRIC,
            period=PERIOD,
            caliber_version=VERSION,
            action="reject",
            item_id="a-1",
            reason="   ",
        )
    assert exc.value.code == "E_FIELD_MISSING"
    assert exc.value.hint
    assert chain.events(METRIC) == []

    chain.record_human_action(
        actor_role="质控主管",
        metric_code=METRIC,
        period=PERIOD,
        caliber_version=VERSION,
        action="reject",
        item_id="a-1",
        reason="引句与原文偏移对不上",
    )
    assert chain.events(METRIC, event_type=HUMAN_ACTION)[0]["payload"]["reason"]


def test_rewrite_keeps_before_and_after(chain):
    before = {"quote": "错误原句", "dimension": "统计主体", "offset": 10}
    after = {"quote": "正确原句", "dimension": "分子事件定义", "offset": 176}
    chain.record_human_action(
        actor_role="质控主管",
        metric_code=METRIC,
        period=PERIOD,
        caliber_version=VERSION,
        action="rewrite",
        item_id="a-2",
        before=before,
        after=after,
    )
    payload = chain.events(METRIC, event_type=HUMAN_ACTION)[0]["payload"]
    assert payload["before"] == before
    assert payload["after"] == after
    assert payload["before"] is not payload["after"]

    with pytest.raises(FieldMissingError):
        chain.record_human_action(
            actor_role="质控主管",
            metric_code=METRIC,
            period=PERIOD,
            caliber_version=VERSION,
            action="rewrite",
            after=after,
        )


def test_export_archive_contains_all_evidence(chain, tmp_path):
    _seed_basis(chain)
    chain.record_model_call(
        actor_role="模型网关",
        metric_code=METRIC,
        period=PERIOD,
        caliber_version=VERSION,
        model="hospital-llm-v2",
        base_url="https://model.internal/v1",
        request_fingerprint="req-1",
        response_fingerprint="resp-1",
        latency_ms=500,
        token_usage={"prompt": 10},
        retries=1,
        degraded=True,
    )
    chain.record_human_action(
        actor_role="质控主管",
        metric_code=METRIC,
        period=PERIOD,
        caliber_version=VERSION,
        action="rewrite",
        before={"quote": "旧"},
        after={"quote": "新"},
    )
    path = chain.export_archive(METRIC, PERIOD, tmp_path / "archive.json")
    data = json.loads(path.read_text(encoding="utf-8"))

    assert data["metric_code"] == METRIC and data["period"] == PERIOD
    assert data["evidence_uri"]
    assert {event["event_type"] for event in data["events"]} == {
        BASIS, MODEL_CALL, HUMAN_ACTION
    }
    basis = data["evidence"][BASIS][0]
    assert basis["hospital"]["quote"] and basis["hospital"]["offset"] is not None
    assert basis["platform"]["quote"] and basis["platform"]["offset"] is not None
    assert basis["clause"]
    call = data["evidence"][MODEL_CALL][0]
    for key in (
        "model", "base_url", "request_fingerprint", "response_fingerprint",
        "latency_ms", "token_usage", "retries", "degraded",
    ):
        assert key in call
    action = data["evidence"][HUMAN_ACTION][0]
    assert action["before"] == {"quote": "旧"} and action["after"] == {"quote": "新"}


def test_no_mutation_entry_point(chain):
    """类没有改 / 删单条事件的方法；源码里也没有对应 SQL。"""
    for method in ("update", "delete"):
        with pytest.raises(AppendOnlyError):
            getattr(chain, method)("event", 1)

    text = MODULE_PATH.read_text(encoding="utf-8")
    code_lines: list[str] = []
    in_doc = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith('"""'):
            if stripped.count('"""') == 1:  # 多行文档串的开头或结尾
                in_doc = not in_doc
            continue
        if in_doc or stripped.startswith("#"):
            continue
        code_lines.append(line)
    source = "\n".join(code_lines)
    assert not re.search(r"\b(UPDATE|DELETE)\s+FROM\b", source, re.IGNORECASE)
    assert not re.search(r"\b(UPDATE|DELETE)\s+audit_event\b", source, re.IGNORECASE)
