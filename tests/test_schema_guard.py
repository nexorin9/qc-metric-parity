"""T42：两层校验（JSON Schema + 7 维值域），域外、缺证据、类型错均失败并计数。"""

from __future__ import annotations

import pytest

from qc_metric_parity.common.errors import QcMetricParityError, SchemaError
from qc_metric_parity.ingest.schema_guard import (
    EVIDENCE_DROP,
    SCHEMA_FAIL,
    ValidationContext,
    candidate_schema,
    ensure_dimension_domain,
    validate_batch,
    validate_candidate,
    validate_json_schema,
)


def base_candidate(**overrides: object) -> dict:
    candidate = {
        "dimension": "denominator_window",
        "value": "入院满七日",
        "quote": "住院日门槛以入院满七日为准",
        "offset": 12,
        "confidence": 0.87,
        "reason": "分母窗口口径",
    }
    candidate.update(overrides)
    return candidate


def context() -> ValidationContext:
    return ValidationContext(prompt_version="prompt-v3", model_version="model-v2")


def test_valid_candidate_passes_both_layers() -> None:
    result = validate_candidate(base_candidate(), context=context())
    assert result.valid is True
    assert result.reason == "ok"
    assert result.context.as_dict() == {
        "prompt_version": "prompt-v3",
        "model_version": "model-v2",
        "schema_version": "v1",
    }


def test_out_of_domain_dimension_fails_whole_candidate() -> None:
    candidate = base_candidate(dimension="nearest_guessed_dimension")
    result = validate_candidate(candidate, context=context())
    assert result.valid is False
    assert result.category == SCHEMA_FAIL
    assert result.reason == "dimension_out_of_domain"
    assert result.code == "E_SCHEMA_INVALID"
    assert "不做就近归类" in result.hint

    with pytest.raises(SchemaError) as excinfo:
        ensure_dimension_domain({"candidates": [candidate]})
    assert excinfo.value.code == "E_SCHEMA_INVALID"
    assert "nearest_guessed_dimension" in excinfo.value.message


def test_missing_quote_or_offset_is_dropped_and_counted() -> None:
    no_quote = base_candidate()
    no_quote.pop("quote")
    no_offset = base_candidate()
    no_offset.pop("offset")

    report = validate_batch([no_quote, no_offset, base_candidate()], context=context())
    assert report.total == 3
    assert report.valid_count == 1
    assert report.dropped_count == 2
    assert report.schema_fail_count == 0
    assert report.reasons["missing_quote"] == 1
    assert report.reasons["missing_offset"] == 1
    assert all(item.category == EVIDENCE_DROP for item in report.failures)
    assert report.as_dict()["dropped"] == 2


def test_type_mismatch_fails_and_is_counted() -> None:
    report = validate_batch(
        [
            base_candidate(offset="12"),
            base_candidate(confidence=1.7),
            base_candidate(reason=""),
        ],
        context=context(),
    )
    assert report.schema_fail_count == 3
    assert report.valid_count == 0
    assert set(report.reasons) == {"type_mismatch", "schema_invalid"}


def test_json_schema_requires_all_six_fields() -> None:
    errors = validate_json_schema({"dimension": "subject"}, candidate_schema())
    assert any("缺少必填字段 'quote'" in error for error in errors)
    assert any("缺少必填字段 'offset'" in error for error in errors)
    assert validate_json_schema(base_candidate(), candidate_schema()) == []


def test_error_carries_code_and_hint() -> None:
    try:
        ensure_dimension_domain({"candidates": [base_candidate(dimension="x")]})
    except QcMetricParityError as exc:
        assert exc.code == "E_SCHEMA_INVALID"
        assert exc.hint
    else:  # pragma: no cover - 必须抛错
        raise AssertionError("域外维度未被拒绝")
