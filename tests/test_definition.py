"""指标骨架解析自检（T7 S6）。

验收口径：合法骨架能解析并按两套口径渲染；非法映射项 / 域外维度取值直接
报错拒绝执行，不就近归类、不渲染成空串。
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from qc_metric_parity.caliber.definition import (
    PLACEHOLDER_RE,
    load_definition,
    placeholders_of,
    render_sql,
)
from qc_metric_parity.caliber.dimensions import DIMENSION_KEYS, validate_vector
from qc_metric_parity.common.errors import CaliberError

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_SQL = PROJECT_ROOT / "tests" / "samples" / "metric_one.sql"
SAMPLE_JSON = PROJECT_ROOT / "tests" / "samples" / "metric_one.json"


@pytest.fixture()
def sample_meta():
    return json.loads(SAMPLE_JSON.read_text(encoding="utf-8"))


def test_load_real_definition_and_render_both_vectors(sample_meta):
    definition = load_definition(SAMPLE_SQL, SAMPLE_JSON)
    assert definition.metric_code == sample_meta["metric_code"]
    assert len(definition.dimensions) == 6
    assert set(definition.caliber_vectors) == {"院方口径", "平台口径"}
    assert placeholders_of(definition.sql_text)

    hospital = definition.vector("院方口径")
    rendered = render_sql(definition.sql_text, hospital, definition.metric_fields)
    assert not PLACEHOLDER_RE.search(rendered), "可执行占位符必须全部渲染掉"
    assert hospital["numerator_event_def"] in rendered
    assert definition.period in rendered


def test_unknown_dimension_in_mapping_is_rejected(tmp_path, sample_meta):
    """非法映射项（标签集外的维度键）在解析阶段就报错，不进入执行。"""
    bad = copy.deepcopy(sample_meta)
    bad["caliber_vectors"]["院方口径"]["not_a_dimension"] = "随便写"
    json_path = tmp_path / "metric_bad.json"
    sql_path = tmp_path / "metric_bad.sql"
    json_path.write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")
    sql_path.write_text(SAMPLE_SQL.read_text(encoding="utf-8"), encoding="utf-8")

    with pytest.raises(CaliberError) as exc:
        load_definition(sql_path, json_path)
    assert exc.value.code == "E_CALIBER_UNKNOWN_DIMENSION"
    assert exc.value.hint


def test_missing_dimension_in_mapping_is_rejected(tmp_path, sample_meta):
    bad = copy.deepcopy(sample_meta)
    del bad["caliber_vectors"]["平台口径"]["data_source"]
    json_path = tmp_path / "metric_bad.json"
    sql_path = tmp_path / "metric_bad.sql"
    json_path.write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")
    sql_path.write_text(SAMPLE_SQL.read_text(encoding="utf-8"), encoding="utf-8")

    with pytest.raises(CaliberError) as exc:
        load_definition(sql_path, json_path)
    assert exc.value.code == "E_CALIBER_MISSING_VALUE"


def test_render_without_placeholder_value_is_rejected(sample_meta):
    """占位符没有取值直接报错，绝不渲染成空串。"""
    vector = copy.deepcopy(sample_meta["caliber_vectors"]["院方口径"])
    del vector["exclude_rule"]
    with pytest.raises(CaliberError) as exc:
        render_sql(SAMPLE_SQL.read_text(encoding="utf-8"), vector, {"period": "2026-09"})
    assert exc.value.code == "E_CALIBER_MISSING_VALUE"


def test_domain_outside_label_set_is_rejected():
    vector = {key: "值" for key in DIMENSION_KEYS}
    with pytest.raises(CaliberError) as exc:
        validate_vector({**vector, "diagnosis_choice": "首页主诊断"})
    assert exc.value.code == "E_CALIBER_UNKNOWN_DIMENSION"


def test_missing_sql_or_metadata_reports_error(tmp_path):
    with pytest.raises(CaliberError) as exc:
        load_definition(tmp_path / "nope.sql")
    assert exc.value.code == "E_CALIBER_MISSING_VALUE"
    assert exc.value.hint
