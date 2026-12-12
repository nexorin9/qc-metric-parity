"""T28：未确认映射跳过指标且不产出差异结论；确认后进入正常链路。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from qc_metric_parity.common.errors import QcMetricParityError
from qc_metric_parity.storage.db import in_memory
from qc_metric_parity.storage.mapping_store import MappingStore

NOTE_PATH = Path(__file__).resolve().parents[1] / "tests" / "samples" / "caliber_note.txt"


def make_store() -> MappingStore:
    text = NOTE_PATH.read_text(encoding="utf-8")
    store = MappingStore(in_memory())
    q1 = "本期统计范围为全部出院病例"
    q2 = "比率类指标保留两位小数"
    store.upsert_candidate("QCC-01", "2026-09", "S000", "subject", q1, text.find(q1))
    store.upsert_candidate("QCC-01", "2026-09", "S001", "round_digits", q2, text.find(q2))
    return store


def test_unconfirmed_mapping_skips_metric_without_diff_conclusion() -> None:
    store = make_store()
    assert store.is_all_confirmed("QCC-01", "2026-09") is False
    decision = store.gate("QCC-01", "2026-09")
    assert decision.allowed is False
    assert "口径待确认" in decision.reason
    assert decision.code == "E_ILLEGAL_STATE"

    calls = {"n": 0}

    def execute():
        calls["n"] += 1
        return {"verdict": "口径合法差异"}

    result = store.run_if_confirmed("QCC-01", "2026-09", execute)
    assert calls["n"] == 0
    assert result["executed"] is False
    assert result["diff_conclusion"] is None
    assert "result" not in result


def test_confirmed_mapping_passes_gate_and_keeps_before_after() -> None:
    store = make_store()
    first = store.confirm("QCC-01", "2026-09", "S000", actor_role="医务部质控岗")
    assert first["before"]["confirmed"] is False
    assert first["after"]["confirmed"] is True
    assert store.is_all_confirmed("QCC-01", "2026-09") is False

    second = store.confirm(
        "QCC-01", "2026-09", "S001",
        actor_role="质控科主管",
        dimension="round_digits",
        quote="比率类指标保留两位小数，人数类指标按整数上报。",
        caliber_version="v2026-09",
    )
    assert second["audit_payload"]["rewritten"] is True
    assert second["before"]["quote"] != second["after"]["quote"]
    assert store.is_all_confirmed("QCC-01", "2026-09") is True
    assert store.gate("QCC-01", "2026-09").allowed is True
    result = store.run_if_confirmed("QCC-01", "2026-09", lambda: {"verdict": "口径合法差异"})
    assert result["executed"] is True
    assert result["result"]["verdict"] == "口径合法差异"

    events = store.audit_events("QCC-01", "2026-09")
    assert len(events) == 2
    assert all(set(event) >= {"before", "after", "actor_role"} for event in events)
    assert json.loads(json.dumps(events[1]))["after"]["dimension"] == "round_digits"
    assert not hasattr(store, "delete") and not hasattr(store, "update")


def test_re_upsert_does_not_reset_confirmation() -> None:
    store = make_store()
    store.confirm("QCC-01", "2026-09", "S000")
    store.upsert_candidate("QCC-01", "2026-09", "S000", "guessed_dimension")
    rows = {row.segment_id: row for row in store.rows("QCC-01", "2026-09")}
    assert rows["S000"].confirmed is True
    assert rows["S000"].dimension == "subject"


def test_confirm_missing_candidate_reports_field_missing() -> None:
    store = make_store()
    with pytest.raises(QcMetricParityError) as excinfo:
        store.confirm("QCC-01", "2026-09", "S999")
    assert excinfo.value.code == "E_FIELD_MISSING"
    assert excinfo.value.hint
    assert store.audit_events("QCC-01", "2026-09") == []
