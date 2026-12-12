"""口径版本注册表回放自检（T21）。

验收口径：写入第二版口径后，第一版仍在库里、可按当期回放；回放出来的
7 维取值与当时逐格相等；变更点能列出改了哪几维；注册表没有 UPDATE / DELETE 入口。
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from qc_metric_parity.caliber.definition import render_sql
from qc_metric_parity.caliber.dimensions import DIMENSION_KEYS, DIMENSION_LABELS
from qc_metric_parity.common.errors import AppendOnlyError, CaliberError
from qc_metric_parity.storage.db import in_memory
from qc_metric_parity.storage.registry_store import (
    RegistryStore,
    content_hash,
    diff_versions,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_JSON = PROJECT_ROOT / "tests" / "samples" / "metric_one.json"
SAMPLE_SQL = PROJECT_ROOT / "tests" / "samples" / "metric_one.sql"
METRIC = "QC-MR-DIAG-01"


def _vectors() -> tuple[dict, dict]:
    meta = json.loads(SAMPLE_JSON.read_text(encoding="utf-8"))
    return meta["caliber_vectors"]["院方口径"], meta["caliber_vectors"]["平台口径"]


@pytest.fixture()
def store():
    """内存库：每个用例一套干净的注册表。"""
    return RegistryStore(in_memory())


def _seed_two_versions(store: RegistryStore):
    hospital, _ = _vectors()
    first = copy.deepcopy(hospital)
    second = copy.deepcopy(first)
    second["numerator_event_def"] = "住院首诊"
    second["round_digits"] = "2"
    v1 = store.append(METRIC, "2026.01", "2026-01", first)
    v2 = store.append(METRIC, "2026.07", "2026-07", second)
    return v1, v2, first, second


def test_second_version_does_not_overwrite_first(store):
    """第二版追加为新行，第一版内容与哈希原封不动。"""
    v1, v2, first, second = _seed_two_versions(store)
    assert v1.id != v2.id
    assert v1.version == "2026.01" and v2.version == "2026.07"
    assert v1.payload == first
    assert v2.payload == second
    assert v1.hash == content_hash(first)
    assert v1.hash != v2.hash

    rows = store._conn.execute(  # noqa: SLF001 - 自检直接查库确认没有覆盖
        "SELECT version, payload FROM caliber_registry WHERE metric_code=? ORDER BY id", (METRIC,)
    ).fetchall()
    assert [row["version"] for row in rows] == ["2026.01", "2026.07"]
    assert json.loads(rows[0]["payload"]) == first


def test_replay_old_period_is_cell_by_cell_equal_to_original(store):
    """回放 2026-03 仍取到第一版；逐维取值与当时一致，渲染结果逐格相等。"""
    v1, v2, first, second = _seed_two_versions(store)
    assert store.version_at(METRIC, "2026-03").id == v1.id
    assert store.version_at(METRIC, "2026-09").id == v2.id

    replayed = store.replay(METRIC, "2026-03")
    assert replayed.full_version == v1.full_version
    for key in DIMENSION_KEYS:  # 7 维逐格（逐维取值）比对
        assert replayed.payload[key] == first[key], f"{key} 回放后与首版不等"

    sql_text = SAMPLE_SQL.read_text(encoding="utf-8")
    fields = {"period": "2026-03"}
    rendered_old = render_sql(sql_text, replayed.payload, fields)
    rendered_original = render_sql(sql_text, first, fields)
    assert rendered_old == rendered_original

    # 新口径重渲染确有不同 —— 证明回放取的是旧版而不是被第二版掉包
    assert render_sql(sql_text, second, fields) != rendered_original


def test_diff_versions_lists_changed_dimensions(store):
    """变更点只列真正变了的维度，并带中文标签。"""
    v1, v2, _, _ = _seed_two_versions(store)
    changes = diff_versions(v1.payload, v2.payload)
    assert {item["dimension"] for item in changes} == {"numerator_event_def", "round_digits"}
    for item in changes:
        assert item["label"] == DIMENSION_LABELS[item["dimension"]]
        assert item["old"] != item["new"]
    assert diff_versions(v1.payload, v1.payload) == []


def test_history_lists_all_versions_in_effective_order(store):
    v1, v2, _, _ = _seed_two_versions(store)
    assert [item.id for item in store.history(METRIC)] == [v1.id, v2.id]


def test_replay_without_version_reports_error_with_hint(store):
    with pytest.raises(CaliberError) as exc:
        store.replay(METRIC, "2025-01")
    assert exc.value.code == "E_CALIBER_MISSING_VALUE"
    assert exc.value.hint


@pytest.mark.parametrize("method", ["update", "delete"])
def test_registry_has_no_mutation_entry(store, method):
    """注册表为 append-only：更新与删除入口都直接报错。"""
    with pytest.raises(AppendOnlyError) as exc:
        getattr(store, method)(METRIC, "2026.01", {})
    assert exc.value.code == "E_APPEND_ONLY"
