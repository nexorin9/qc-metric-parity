"""T25：写法变体归一到 7 维标签集；未识别写法进入待确认并计数。"""

from __future__ import annotations

from pathlib import Path

from qc_metric_parity.ingest.label_normalizer import UNKNOWN_LABEL, LabelNormalizer
from qc_metric_parity.storage.db import in_memory
from qc_metric_parity.storage.mapping_store import MappingStore

MAPPING_PATH = (
    Path(__file__).resolve().parents[1]
    / "src" / "qc_metric_parity" / "ingest" / "label_variants.v1.json"
)


def test_variants_normalize_to_seven_dimensions() -> None:
    normalizer = LabelNormalizer.load()
    assert normalizer.version == "v1"
    assert len(normalizer.known_dimensions) == 7

    assert normalizer.normalize("诊断选择依据") == "numerator_event_def"
    assert normalizer.normalize("主诊断选择依据") == "numerator_event_def"
    assert normalizer.normalize("主要诊断选择依据") == "numerator_event_def"
    assert normalizer.normalize("住院日门槛") == "denominator_window"
    assert normalizer.normalize("剔除规则") == "exclude_rule"
    assert normalizer.normalize("上报精度") == "round_digits"
    assert normalizer.normalize("疾病分类目录") == "catalog_version"
    assert normalizer.normalize("取数范围") == "data_source"
    assert normalizer.unmatched_count == 0


def test_unknown_variant_goes_to_pending_and_is_counted() -> None:
    normalizer = LabelNormalizer.load(MAPPING_PATH)
    unknown = "诊断选取原则"
    assert normalizer.normalize(unknown) is None
    assert normalizer.normalize_or_unknown(unknown) == UNKNOWN_LABEL
    assert normalizer.unmatched_count == 2

    store = MappingStore(in_memory())
    store.upsert_candidate("QCC-01", "2026-09", "S001", UNKNOWN_LABEL, unknown, 0)
    pending = store.pending("QCC-01", "2026-09")
    assert len(pending) == 1
    assert pending[0].dimension == UNKNOWN_LABEL
    assert store.is_all_confirmed("QCC-01", "2026-09") is False
    assert "口径待确认" in store.gate("QCC-01", "2026-09").reason

    # 人工补选后才能进入执行链路
    store.confirm("QCC-01", "2026-09", "S001", dimension="numerator_event_def")
    assert store.is_all_confirmed("QCC-01", "2026-09") is True
    assert store.rows("QCC-01", "2026-09")[0].dimension == "numerator_event_def"


def test_known_variants_do_not_inflate_unmatched_count() -> None:
    normalizer = LabelNormalizer.load()
    for variant in ("统计范围", "分子定义", "时间窗口", "不计入范围", "小数位", "编码版本", "来源限定"):
        assert normalizer.normalize(variant) is not None
    assert normalizer.unmatched_count == 0
