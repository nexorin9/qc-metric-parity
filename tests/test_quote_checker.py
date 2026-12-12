"""T27：逐字切片比对；改写引句、越界等候选被丢弃并计入统计，全半角留痕。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from qc_metric_parity.ingest.quote_checker import (
    EMPTY_QUOTE,
    MISMATCH,
    OUT_OF_RANGE,
    WHITESPACE_DIFF,
    WIDTH_NORMALIZED_HIT,
    check_batch,
    check_quote,
)

ROOT = Path(__file__).resolve().parents[1]
NOTE_PATH = ROOT / "tests" / "samples" / "caliber_note.txt"
GOLD_PATH = ROOT / "tests" / "gold" / "case_attribution.jsonl"


def test_verbatim_hit_at_offset() -> None:
    text = NOTE_PATH.read_text(encoding="utf-8")
    quote = "比率类指标保留两位小数，人数类指标按整数上报。"
    offset = text.find(quote)
    result = check_quote(text, quote, offset)
    assert result.ok is True
    assert result.reason == "hit"
    assert result.normalized is False
    assert result.actual == quote


def test_rewritten_quote_and_out_of_range_are_dropped_and_counted() -> None:
    text = NOTE_PATH.read_text(encoding="utf-8")
    quote = "比率类指标保留两位小数，人数类指标按整数上报。"
    offset = text.find(quote)
    rewritten = quote.replace("两位小数", "三位小数")
    assert rewritten != quote

    rewritten_result = check_quote(text, rewritten, offset)
    assert rewritten_result.ok is False
    assert rewritten_result.reason == MISMATCH
    assert rewritten_result.code == "E_QUOTE_MISMATCH"
    assert "verbatim_mismatch" in rewritten_result.trace

    out_of_range = check_quote(text, quote, len(text) + 10)
    assert out_of_range.ok is False
    assert out_of_range.reason == OUT_OF_RANGE

    items = [
        {"dimension": "round_digits", "value": "两位", "quote": quote, "offset": offset},
        {"dimension": "round_digits", "value": "三位", "quote": rewritten, "offset": offset},
        {"dimension": "round_digits", "value": "越界", "quote": quote, "offset": len(text) + 10},
    ]
    stats = check_batch(items, text)
    assert (stats.candidates, stats.hits, stats.drops) == (3, 1, 2)
    assert stats.reasons == {"hit": 1, "mismatch": 1, "out_of_range": 1}
    assert len(stats.dropped) == 2
    assert all(item["code"] == "E_QUOTE_MISMATCH" for item in stats.dropped)


def test_empty_quote_and_whitespace_diff_have_distinct_reasons() -> None:
    text = "统计主体\t为全部出院病例。"
    empty = check_quote(text, "", 0)
    assert empty.ok is False and empty.reason == EMPTY_QUOTE

    spaced = check_quote(text, "统计主体 为全部出院病例。", 0)
    assert spaced.ok is False
    assert spaced.reason == WHITESPACE_DIFF
    assert "verbatim_mismatch" in spaced.trace


def test_full_width_normalization_is_allowed_only_with_trace() -> None:
    text = "比率保留２位小数。"
    half_width = "比率保留2位小数。"
    offset = text.find("比率")
    strict = check_quote(text, half_width, offset)
    assert strict.ok is False

    normalized = check_quote(text, half_width, offset, normalize_width=True)
    assert normalized.ok is True
    assert normalized.reason == WIDTH_NORMALIZED_HIT
    assert normalized.normalized is True
    assert "nfkc_normalized" in normalized.trace


def test_gold_positive_cases_slice_verbatim() -> None:
    text = NOTE_PATH.read_text(encoding="utf-8")
    rows = [json.loads(line) for line in GOLD_PATH.read_text(encoding="utf-8").splitlines() if line.strip()]
    positives = [row for row in rows if not row.get("is_negative")]
    assert len(positives) >= 30
    for row in positives:
        result = check_quote(text, row["quote"], row["offset"])
        assert result.ok is True, row["case_id"]
        assert result.reason == "hit"
