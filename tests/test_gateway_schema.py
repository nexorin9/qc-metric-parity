"""T6：结构化输出成功 / 域外维度失败，以及 src/ 无厂商 SDK 引用。"""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from qc_metric_parity.common.config import Config
from qc_metric_parity.gateway import (
    AuditMetadata,
    GatewayResponse,
    GatewaySchemaError,
    ModelGateway,
)
from qc_metric_parity.ingest.mapper import map_sections
from qc_metric_parity.ingest.schema_guard import candidate_schema
from qc_metric_parity.ingest.sectioner import split_sections
from qc_metric_parity.storage.db import in_memory
from qc_metric_parity.storage.mapping_store import MappingStore

ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT / "src" / "qc_metric_parity"
NOTE_PATH = ROOT / "tests" / "samples" / "caliber_note.txt"
API_KEY = "sk-very-secret-key-1234"


def make_config(base_url: str = "https://llm.internal/v1") -> Config:
    return Config(
        model_base_url=base_url,
        model_api_key=API_KEY,
        model_name="qc-model",
        model_timeout=2.0,
        max_retries=2,
    )


def make_transport(payload: object, status: int = 200):
    seen: list[dict] = []

    def transport(request: dict) -> tuple[int, dict]:
        seen.append(request)
        return status, {
            "choices": [{"message": {"content": json.dumps(payload, ensure_ascii=False)}}],
            "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
        }

    return transport, seen


def valid_candidate(text: str) -> dict:
    quote = "主诊断按住院诊疗过程选择，即以住院期间首个明确诊断计入分子"
    return {
        "dimension": "numerator_event_def",
        "value": "住院诊疗过程首个明确诊断",
        "quote": quote,
        "offset": text.find(quote),
        "confidence": 0.91,
        "reason": "分子事件定义取自口径说明",
    }


def fake_audit() -> AuditMetadata:
    return AuditMetadata(
        model="qc-model",
        masked_base_url="https://llm.internal/v1",
        fingerprints={"request": "req", "response": "res"},
        latency_ms=1.0,
        token_usage={},
        retry_count=0,
        degraded=False,
        final_decision="pending_confirmation",
    )


class FakeGateway:
    """只返回固定候选的网关替身；用来验证网关之外的校验链路。"""

    def __init__(self, payload: object) -> None:
        self.payload = payload
        self.config = make_config()

    def complete_structured(self, messages, schema, **kwargs) -> GatewayResponse:
        return GatewayResponse(data=self.payload, audit=fake_audit())


def test_structured_success_includes_json_schema_and_candidates() -> None:
    text = NOTE_PATH.read_text(encoding="utf-8")
    payload = {"candidates": [valid_candidate(text)]}
    transport, seen = make_transport(payload)
    gateway = ModelGateway(make_config(), transport=transport)

    response = gateway.complete_structured("请映射口径段落", candidate_schema())

    assert [item["dimension"] for item in response.candidates] == ["numerator_event_def"]
    assert seen[0]["response_format"]["type"] == "json_schema"
    schema = seen[0]["response_format"]["json_schema"]["schema"]
    assert set(schema["properties"]) == {
        "dimension", "value", "quote", "offset", "confidence", "reason"
    }
    assert response.audit.degraded is False
    assert response.audit.final_decision == "pending_confirmation"
    assert API_KEY not in json.dumps(seen[0], ensure_ascii=False)


def test_out_of_domain_dimension_fails_and_produces_no_attribution_rows() -> None:
    text = NOTE_PATH.read_text(encoding="utf-8")
    payload = {"candidates": [dict(valid_candidate(text), dimension="totally_unknown_dim")]}
    transport, _ = make_transport(payload)
    gateway = ModelGateway(make_config(), transport=transport)

    with pytest.raises(GatewaySchemaError) as excinfo:
        gateway.complete_structured("请映射口径段落", candidate_schema())
    assert excinfo.value.code == "E_SCHEMA_INVALID"

    sections = split_sections(text)
    batch = map_sections(
        sections,
        FakeGateway(payload),
        text=text,
        prompt_version="prompt-v1",
    )
    assert batch.candidates == []
    assert batch.schema_fail_count == len(sections)
    assert batch.schema_fail_count >= 1
    assert all(item["reason"] == "dimension_out_of_domain" for item in batch.dropped)

    store = MappingStore(in_memory())
    for candidate in batch.candidates:
        store.upsert_candidate("QCC-01", "2026-09", candidate["section_id"], candidate["dimension"])
    assert store.rows("QCC-01", "2026-09") == []
    assert store.audit_events("QCC-01", "2026-09") == []


def test_src_has_no_openai_or_anthropic_sdk_imports() -> None:
    offenders: list[str] = []
    for path in SRC_DIR.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                modules = [node.module or ""]
            else:
                continue
            for module in modules:
                if module.split(".")[0] in {"openai", "anthropic"}:
                    offenders.append(f"{path.name}:{getattr(node, 'lineno', 0)}:{module}")
    assert offenders == []
