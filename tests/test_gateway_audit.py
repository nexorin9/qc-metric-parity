"""T47：八项审计字段齐全、凭据脱敏、降级不产生归因也不推进状态。"""

from __future__ import annotations

import json
from dataclasses import fields
from pathlib import Path

import pytest
import requests

from qc_metric_parity.common import logging as qlog
from qc_metric_parity.common.config import Config
from qc_metric_parity.common.errors import QcMetricParityError
from qc_metric_parity.gateway import (
    AUDIT_CATEGORY_KEYS,
    Gateway5xxError,
    ModelGateway,
)
from qc_metric_parity.ingest.schema_guard import candidate_schema
from qc_metric_parity.storage.db import in_memory
from qc_metric_parity.storage.mapping_store import MappingStore

API_KEY = "sk-audit-secret-5555"
NOTE_PATH = Path(__file__).resolve().parents[1] / "tests" / "samples" / "caliber_note.txt"


def config() -> Config:
    return Config(
        model_base_url="https://audit.llm.internal/v1?token=should-not-appear",
        model_api_key=API_KEY,
        model_name="audit-model",
        model_timeout=1.0,
        max_retries=2,
    )


def test_eight_audit_categories_and_nine_traceable_attributes() -> None:
    def transport(request: dict) -> tuple[int, dict]:
        return 200, {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "candidates": [
                                    {
                                        "dimension": "subject",
                                        "value": "全部出院病例",
                                        "quote": "本期统计范围为全部出院病例",
                                        "offset": 0,
                                        "confidence": 0.8,
                                        "reason": "统计主体",
                                    }
                                ]
                            }
                        )
                    }
                }
            ],
            "usage": {"prompt_tokens": 4, "completion_tokens": 6, "total_tokens": 10},
        }

    gateway = ModelGateway(config(), transport=transport)
    response = gateway.complete_structured("映射段落", candidate_schema())
    record = response.audit.as_audit_dict()

    assert AUDIT_CATEGORY_KEYS == (
        "model", "masked_base_url", "fingerprints", "latency_ms",
        "token_usage", "retry_count", "degraded", "final_decision",
    )
    assert tuple(record) == AUDIT_CATEGORY_KEYS
    assert len(fields(response.audit)) == 8
    assert set(record["fingerprints"]) == {"request", "response"}
    for name in (
        "model", "masked_base_url", "request_fingerprint", "response_fingerprint",
        "latency_ms", "token_usage", "retry_count", "degraded", "final_decision",
    ):
        assert hasattr(response.audit, name)
    assert response.audit.token_usage == {
        "prompt_tokens": 4, "completion_tokens": 6, "total_tokens": 10
    }
    assert response.audit.latency_ms >= 0
    assert response.audit.request_fingerprint != response.audit.response_fingerprint
    assert len(response.audit.request_fingerprint) == 16
    assert len(response.audit.response_fingerprint) == 16


def test_no_plaintext_api_key_in_logs_or_audit(tmp_path: Path) -> None:
    log_path = qlog.configure(log_dir=tmp_path, to_stderr=False)

    def failure(request: dict) -> tuple[int, dict]:
        return 502, {"error": "bad gateway"}

    gateway = ModelGateway(config(), transport=failure, sleep=lambda _: None)
    with pytest.raises(Gateway5xxError) as excinfo:
        gateway.complete_structured("映射段落", candidate_schema())

    audit_text = json.dumps(excinfo.value.audit.as_audit_dict(), ensure_ascii=False)
    log_text = log_path.read_text(encoding="utf-8")
    assert API_KEY not in audit_text
    assert API_KEY not in log_text
    assert "token=should-not-appear" not in audit_text
    assert "token=should-not-appear" not in log_text
    assert "audit.llm.internal" in excinfo.value.audit.masked_base_url
    assert "model_gateway_failure" in log_text


def test_record_decision_is_explicit_and_never_auto_applies() -> None:
    def transport(request: dict) -> tuple[int, dict]:
        return 200, {
            "choices": [{"message": {"content": json.dumps({"candidates": []})}}],
            "usage": {},
        }

    gateway = ModelGateway(config(), transport=transport)
    response = gateway.complete_structured("映射段落", candidate_schema())
    assert response.audit.final_decision == "pending_confirmation"
    accepted = response.record_decision("accepted")
    assert accepted.audit.final_decision == "accepted"
    assert response.audit.final_decision == "pending_confirmation"
    with pytest.raises(QcMetricParityError) as bad:
        response.record_decision("auto")
    assert bad.value.code == "E_ILLEGAL_STATE"


def test_degraded_does_not_write_attribution_or_advance_state() -> None:
    def down(request: dict) -> tuple[int, dict]:
        raise requests.exceptions.Timeout("offline")

    gateway = ModelGateway(config(), transport=down, sleep=lambda _: None)
    with pytest.raises(Exception) as excinfo:
        gateway.complete_structured("映射段落", candidate_schema())
    assert excinfo.value.audit.degraded is True

    store = MappingStore(in_memory())
    quote = "本期统计范围为全部出院病例"
    text = NOTE_PATH.read_text(encoding="utf-8")
    store.upsert_candidate("QCC-02", "2026-10", "S000", "subject", quote, text.find(quote))
    assert store.is_all_confirmed("QCC-02", "2026-10") is False
    assert store.gate("QCC-02", "2026-10").allowed is False
    assert store.audit_events("QCC-02", "2026-10") == []
    skipped = store.run_if_confirmed("QCC-02", "2026-10", lambda: "不应执行")
    assert skipped["executed"] is False
    assert skipped["diff_conclusion"] is None
