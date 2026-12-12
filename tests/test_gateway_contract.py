"""T47：本地协议替身覆盖成功 / 超时 / 5xx / 4xx / 解析失败 / schema 失败，并验证可替换性。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import requests

from qc_metric_parity.common.config import Config
from qc_metric_parity.gateway import (
    Gateway4xxError,
    Gateway5xxError,
    GatewayParseError,
    GatewaySchemaError,
    GatewayTimeoutError,
    ModelGateway,
)
from qc_metric_parity.ingest.mapper import map_sections
from qc_metric_parity.ingest.schema_guard import candidate_schema
from qc_metric_parity.ingest.sectioner import split_sections
from qc_metric_parity.storage.db import in_memory
from qc_metric_parity.storage.mapping_store import MappingStore

NOTE_PATH = Path(__file__).resolve().parents[1] / "tests" / "samples" / "caliber_note.txt"
API_KEY = "sk-contract-secret-9876"


def config_for(base_url: str) -> Config:
    return Config(
        model_base_url=base_url,
        model_api_key=API_KEY,
        model_name="contract-model",
        model_timeout=1.0,
        max_retries=2,
    )


def ok_body(payload: object) -> dict:
    return {
        "choices": [{"message": {"content": json.dumps(payload, ensure_ascii=False)}}],
        "usage": {"prompt_tokens": 3, "completion_tokens": 5, "total_tokens": 8},
    }


def valid_payload(text: str) -> dict:
    quote = "比率类指标保留两位小数，人数类指标按整数上报。"
    return {
        "candidates": [
            {
                "dimension": "round_digits",
                "value": "比率两位小数",
                "quote": quote,
                "offset": text.find(quote),
                "confidence": 0.88,
                "reason": "舍入位数口径",
            }
        ]
    }


def test_two_base_urls_same_business_code() -> None:
    text = NOTE_PATH.read_text(encoding="utf-8")
    calls: list[dict] = []

    def transport(request: dict) -> tuple[int, dict]:
        calls.append(request)
        return 200, ok_body(valid_payload(text))

    results = []
    for base_url in ("https://hospital-llm.internal/v1", "https://local-model.lan:8000/v1"):
        gateway = ModelGateway(config_for(base_url), transport=transport, sleep=lambda _: None)
        results.append(gateway.complete_structured("映射段落", candidate_schema()))

    assert len(calls) == 2
    assert calls[0]["model"] == calls[1]["model"] == "contract-model"
    assert calls[0]["messages"] == calls[1]["messages"]
    assert results[0].candidates == results[1].candidates
    assert results[0].audit.masked_base_url != results[1].audit.masked_base_url
    assert "hospital-llm.internal" in results[0].audit.masked_base_url
    assert "local-model.lan" in results[1].audit.masked_base_url
    assert API_KEY not in json.dumps(results[0].audit.as_audit_dict(), ensure_ascii=False)


def test_timeout_retries_with_exponential_backoff() -> None:
    text = NOTE_PATH.read_text(encoding="utf-8")
    delays: list[float] = []
    attempts = {"n": 0}

    def transport(request: dict) -> tuple[int, dict]:
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise requests.exceptions.Timeout("read timeout")
        return 200, ok_body(valid_payload(text))

    gateway = ModelGateway(config_for("https://llm-a.internal/v1"), transport=transport, sleep=delays.append)
    response = gateway.complete_structured("映射段落", candidate_schema())

    assert attempts["n"] == 2
    assert delays == [0.5]
    assert response.audit.retry_count == 1
    assert response.audit.degraded is False


def test_5xx_retries_twice_then_fails() -> None:
    delays: list[float] = []
    attempts = {"n": 0}

    def transport(request: dict) -> tuple[int, dict]:
        attempts["n"] += 1
        return 503, {"error": "temporarily unavailable"}

    gateway = ModelGateway(config_for("https://llm-b.internal/v1"), transport=transport, sleep=delays.append)
    with pytest.raises(Gateway5xxError) as excinfo:
        gateway.complete_structured("映射段落", candidate_schema())

    assert attempts["n"] == 3
    assert delays == [0.5, 1.0]
    assert excinfo.value.code == "E_MODEL_5XX"
    assert excinfo.value.audit.retry_count == 2
    assert excinfo.value.audit.degraded is True
    assert excinfo.value.audit.final_decision == "rejected"


def test_4xx_and_schema_failure_are_not_retried() -> None:
    attempts = {"n": 0}

    def client_error(request: dict) -> tuple[int, dict]:
        attempts["n"] += 1
        return 401, {"error": "bad key"}

    gateway = ModelGateway(config_for("https://llm-c.internal/v1"), transport=client_error, sleep=lambda _: None)
    with pytest.raises(Gateway4xxError) as exc4:
        gateway.complete_structured("映射段落", candidate_schema())
    assert exc4.value.code == "E_MODEL_4XX"
    assert attempts["n"] == 1

    def schema_error(request: dict) -> tuple[int, dict]:
        attempts["n"] += 1
        return 200, ok_body({"candidates": [{"dimension": "unknown_dim"}]})

    gateway2 = ModelGateway(config_for("https://llm-d.internal/v1"), transport=schema_error, sleep=lambda _: None)
    with pytest.raises(GatewaySchemaError) as excs:
        gateway2.complete_structured("映射段落", candidate_schema())
    assert excs.value.code == "E_SCHEMA_INVALID"
    assert attempts["n"] == 2


def test_unparseable_json_is_classified_and_retried() -> None:
    def broken(request: dict) -> tuple[int, dict]:
        return 200, {"choices": [{"message": {"content": "not-json"}}]}

    gateway = ModelGateway(
        config_for("https://llm-e.internal/v1"), transport=broken, sleep=lambda _: None
    )
    with pytest.raises(GatewayParseError) as excinfo:
        gateway.complete_structured("映射段落", candidate_schema())
    assert excinfo.value.code == "E_MODEL_UNPARSEABLE"
    assert excinfo.value.audit.retry_count == 2


def test_degraded_contract_no_attribution_and_no_state_advance() -> None:
    text = NOTE_PATH.read_text(encoding="utf-8")

    def unreachable(request: dict) -> tuple[int, dict]:
        raise requests.exceptions.Timeout("down")

    gateway = ModelGateway(
        config_for("https://llm-down.internal/v1"), transport=unreachable, sleep=lambda _: None
    )
    with pytest.raises(GatewayTimeoutError) as excinfo:
        gateway.complete_structured("映射段落", candidate_schema())
    assert excinfo.value.audit.degraded is True

    store = MappingStore(in_memory())
    store.upsert_candidate("QCC-01", "2026-09", "S000", "numerator_event_def",
                           "分段引句", text.find("分段引句"))
    batch = map_sections(split_sections(text), gateway, text=text, prompt_version="p1")
    assert batch.candidates == []
    assert store.is_all_confirmed("QCC-01", "2026-09") is False
    gate = store.gate("QCC-01", "2026-09")
    assert gate.allowed is False
    result = store.run_if_confirmed("QCC-01", "2026-09", lambda: {"verdict": "口径合法差异"})
    assert result["executed"] is False
    assert result["diff_conclusion"] is None
    assert store.audit_events("QCC-01", "2026-09") == []
