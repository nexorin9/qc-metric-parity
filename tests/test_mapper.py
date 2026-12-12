"""T26：段落批量映射；域外维度被拒、无引句被丢弃、单条失败不阻断整批。"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from qc_metric_parity.gateway import AuditMetadata, Gateway5xxError, GatewayResponse
from qc_metric_parity.ingest.mapper import map_sections
from qc_metric_parity.ingest.sectioner import split_sections

NOTE_PATH = Path(__file__).resolve().parents[1] / "tests" / "samples" / "caliber_note.txt"


def candidate(text: str, quote: str, **overrides: object) -> dict:
    offset = text.find(quote)
    assert offset >= 0
    result = {
        "dimension": "numerator_event_def",
        "value": "首个明确诊断",
        "quote": quote,
        "offset": offset,
        "confidence": 0.9,
        "reason": "分子事件定义口径",
    }
    result.update(overrides)
    return result


def audit() -> AuditMetadata:
    return AuditMetadata(
        model="fake-model-v4",
        masked_base_url="https://fake.internal/v1",
        fingerprints={"request": "req", "response": "res"},
        latency_ms=2.0,
        token_usage={"total_tokens": 20},
        retry_count=0,
        degraded=False,
        final_decision="pending_confirmation",
    )


class FakeGateway:
    """按小节编号返回固定候选；可指定某些小节失败。"""

    def __init__(self, payloads: dict[str, object], fail_sections: tuple[str, ...] = ()) -> None:
        self.payloads = payloads
        self.fail_sections = fail_sections
        self.config = SimpleNamespace(model_name="fake-model-v4")
        self.calls: list[list[dict]] = []

    def complete_structured(self, messages, schema, **kwargs) -> GatewayResponse:
        self.calls.append(messages)
        section_id = messages[-1]["content"].splitlines()[0].split()[-1]
        if section_id in self.fail_sections:
            raise Gateway5xxError("模型端点暂时不可用", audit=audit())
        return GatewayResponse(data=self.payloads.get(section_id, {"candidates": []}), audit=audit())


def test_normal_sections_produce_candidates_with_offsets() -> None:
    text = NOTE_PATH.read_text(encoding="utf-8")
    sections = split_sections(text)
    first = "主诊断按住院诊疗过程选择，即以住院期间首个明确诊断计入分子"
    second = "住院日门槛以入院满七日为准"
    fake = FakeGateway(
        {
            "S001": {"candidates": [candidate(text, first)]},
            "S002": {"candidates": [candidate(text, second, dimension="denominator_window")]},
        }
    )

    batch = map_sections(sections, fake, text=text, prompt_version="prompt-v8")

    assert len(batch.candidates) == 2
    assert {item["dimension"] for item in batch.candidates} == {
        "numerator_event_def", "denominator_window"
    }
    for item in batch.candidates:
        assert text[item["offset"] : item["offset"] + len(item["quote"])] == item["quote"]
        assert item["prompt_version"] == "prompt-v8"
        assert item["model_version"] == "fake-model-v4"
    assert batch.metadata["prompt_version"] == "prompt-v8"
    assert batch.metadata["model_version"] == "fake-model-v4"
    assert "prompt-v8" in fake.calls[0][0]["content"]
    assert batch.schema_fail_count == 0 and batch.drop_count == 0


def test_out_of_domain_and_missing_quote_are_rejected_and_counted() -> None:
    text = NOTE_PATH.read_text(encoding="utf-8")
    quote = "主诊断按住院诊疗过程选择，即以住院期间首个明确诊断计入分子"
    bad_dimension = candidate(text, quote, dimension="guessed_dimension")
    no_quote = candidate(text, quote)
    no_quote.pop("quote")
    fake = FakeGateway(
        {
            "S001": {"candidates": [bad_dimension]},
            "S002": {"candidates": [no_quote]},
        }
    )

    batch = map_sections(split_sections(text), fake, text=text, prompt_version="p1")

    assert batch.candidates == []
    assert batch.schema_fail_count == 1
    assert batch.drop_count == 1
    reasons = {item["reason"] for item in batch.dropped}
    assert reasons == {"dimension_out_of_domain", "missing_quote"}
    assert all(item["code"] == "E_SCHEMA_INVALID" for item in batch.dropped)


def test_rewritten_quote_is_dropped_after_verbatim_check() -> None:
    text = NOTE_PATH.read_text(encoding="utf-8")
    original = "住院日门槛以入院满七日为准"
    rewritten = original.replace("七日", "五日")
    item = candidate(text, original, dimension="denominator_window")
    item["quote"] = rewritten
    fake = FakeGateway({"S002": {"candidates": [item]}})

    batch = map_sections(split_sections(text), fake, text=text, prompt_version="p1")

    assert batch.candidates == []
    assert batch.drop_count == 1
    assert batch.dropped[0]["reason"] == "mismatch"
    assert batch.dropped[0]["code"] == "E_QUOTE_MISMATCH"


def test_single_gateway_failure_does_not_stop_batch() -> None:
    text = NOTE_PATH.read_text(encoding="utf-8")
    quote = "待补充诊断的病例予以排除"
    fake = FakeGateway(
        {"S003": {"candidates": [candidate(text, quote, dimension="exclude_rule")]}},
        fail_sections=("S001",),
    )

    batch = map_sections(split_sections(text), fake, text=text, prompt_version="p1")

    assert len(batch.candidates) == 1
    assert batch.candidates[0]["dimension"] == "exclude_rule"
    assert batch.metadata["gateway_fail_count"] == 1
    assert batch.metadata["section_failures"][0]["code"] == "E_MODEL_5XX"
    assert batch.metadata["section_failures"][0]["hint"]


def test_gateway_audits_are_carried_in_batch_metadata() -> None:
    text = NOTE_PATH.read_text(encoding="utf-8")
    fake = FakeGateway({})
    batch = map_sections(split_sections(text), fake, text=text, prompt_version="p1")
    assert len(batch.metadata["gateway_audits"]) == len(fake.calls)
    for record in batch.metadata["gateway_audits"]:
        assert set(record["fingerprints"]) == {"request", "response"}
        assert record["model"] == "fake-model-v4"
    assert json.dumps(batch.metadata, ensure_ascii=False).find("secret") == -1
