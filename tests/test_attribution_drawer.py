"""归因抽屉自检（T48）。

验收口径：逐条展示六项证据；驳回必填原因；改写引句或维度后重跑逐字切片
比对，对不上拒绝保存；未确认计数与提交按钮禁用态一致；降级态有人工补录。
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from qc_metric_parity.app import skeleton_data  # noqa: E402
from qc_metric_parity.app.attribution_drawer import (  # noqa: E402
    AttributionDrawer,
    AttributionItem,
    motion_ms,
    reduced_motion_ms,
)
from qc_metric_parity.common.errors import QcMetricParityError  # noqa: E402
from qc_metric_parity.theme import TOKENS  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parents[1]
NOTE = (PROJECT_ROOT / "tests" / "samples" / "caliber_note.txt").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _item(index: int = 1) -> AttributionItem:
    return AttributionItem(
        item_id=f"item-{index}",
        dimension="统计主体",
        value="全部出院病例",
        quote=skeleton_data.QUOTE_EXCLUDE,
        offset=skeleton_data.OFFSET_EXCLUDE,
        confidence=0.9,
        cell="心血管内科 · 出院人次",
        source_text=NOTE,
    )


def _drawer(count: int = 1) -> AttributionDrawer:
    drawer = AttributionDrawer(NOTE)
    drawer.set_items([_item(index) for index in range(1, count + 1)])
    return drawer


def test_each_item_shows_six_evidence_fields(app):
    drawer = _drawer()
    row = next(iter(drawer._rows.values()))  # noqa: SLF001 - 自检展示字段
    labels = [label.text() for label in row.findChildren(type(row.status_label))]
    joined = "\n".join(labels)
    for field in ("维度", "取值", "原句", "偏移", "置信度", "所属差异格"):
        assert field in joined
    assert skeleton_data.QUOTE_EXCLUDE in joined


def test_click_row_jumps_back_to_matching_cell(app):
    drawer = _drawer()
    jumped: list[str] = []
    drawer.jump_to_cell.connect(jumped.append)
    row = next(iter(drawer._rows.values()))  # noqa: SLF001
    row.jump_button.click()
    assert jumped == ["心血管内科 · 出院人次"]


def test_reject_requires_reason_and_keeps_item_pending(app):
    drawer = _drawer()
    with pytest.raises(QcMetricParityError) as exc:
        drawer.reject("item-1", "   ")
    assert exc.value.code == "E_FIELD_MISSING"
    assert exc.value.hint
    assert drawer.items[0].status == "pending"
    assert drawer.unconfirmed_count == 1
    assert drawer.submit_button.isEnabled() is False

    drawer.reject("item-1", "引句与原文偏移对不上")
    assert drawer.items[0].status == "rejected"
    assert drawer.items[0].reason == "引句与原文偏移对不上"
    assert drawer.unconfirmed_count == 0


def test_rewrite_rechecks_quote_and_refuses_mismatch(app):
    drawer = _drawer()
    original = drawer.items[0].quote

    # 只改引句、沿用旧偏移 → 逐字比对不命中，拒绝保存
    with pytest.raises(QcMetricParityError) as exc:
        drawer.rewrite("item-1", quote=skeleton_data.QUOTE_ROUND)
    assert exc.value.code == "E_QUOTE_MISMATCH"
    assert drawer.items[0].quote == original
    assert drawer.items[0].before is None

    # 引句 + 正确偏移一起改 → 重新切片命中，保留前后两版
    drawer.rewrite(
        "item-1", quote=skeleton_data.QUOTE_ROUND, offset=skeleton_data.OFFSET_ROUND
    )
    assert drawer.items[0].quote == skeleton_data.QUOTE_ROUND
    assert drawer.items[0].before["quote"] == original
    assert drawer.items[0].after["offset"] == skeleton_data.OFFSET_ROUND


def test_dimension_only_rewrite_also_rechecks(app):
    drawer = _drawer()
    with pytest.raises(QcMetricParityError) as exc:
        drawer.rewrite("item-1", dimension="not_a_dimension")
    assert exc.value.code == "E_CLASSIFY_UNMAPPED_DIMENSION"

    drawer.rewrite("item-1", dimension="分子事件定义")
    assert drawer.items[0].dimension == "分子事件定义"
    assert drawer.items[0].after["quote"] == skeleton_data.QUOTE_EXCLUDE


def test_unconfirmed_count_drives_submit_button(app):
    drawer = _drawer(3)
    submitted: list[int] = []
    drawer.submitted.connect(lambda: submitted.append(1))

    assert drawer.unconfirmed_count == 3
    assert drawer.submit_button.isEnabled() is False
    assert "未确认 3 条" in drawer.pending_label.text()

    drawer.accept("item-1")
    drawer.reject("item-2", "维度贴错了")
    assert drawer.unconfirmed_count == 1
    assert drawer.submit_button.isEnabled() is False

    drawer.accept("item-3")
    assert drawer.unconfirmed_count == 0
    assert drawer.submit_button.isEnabled() is True
    drawer.submit()
    assert submitted == [1]


def test_submit_with_pending_items_is_refused(app):
    drawer = _drawer(2)
    with pytest.raises(QcMetricParityError) as exc:
        drawer.submit()
    assert exc.value.code == "E_ILLEGAL_STATE"


def test_disabled_submit_keeps_focus_outline(app):
    drawer = _drawer()
    assert drawer.submit_button.focusPolicy() == Qt.FocusPolicy.StrongFocus
    style = drawer.submit_button.styleSheet()
    assert TOKENS["color"]["ring"] in style
    assert TOKENS["size"]["focus_ring"] in style
    assert drawer.submit_button.isEnabled() is False


def test_degraded_state_exposes_manual_entry(app):
    drawer = _drawer()
    assert drawer.degraded_label.isHidden()
    drawer.set_degraded(True)
    assert not drawer.degraded_label.isHidden()
    assert "模型不可达，本批归因待人工补" in drawer.degraded_label.text()
    assert not drawer.manual_box.isHidden()

    with pytest.raises(QcMetricParityError):
        drawer.manual_add("统计主体", "原文里没有这句", 0)
    added = drawer.manual_add(
        "统计主体", skeleton_data.QUOTE_ROUND, skeleton_data.OFFSET_ROUND
    )
    assert added in [item for item in drawer.items]
    assert drawer.unconfirmed_count == 2


def test_motion_has_three_places_and_zero_when_reduced(monkeypatch):
    assert {key: motion_ms(key) for key in ("drawer", "button", "row")} == {
        "drawer": 240, "button": 120, "row": 180
    }
    assert reduced_motion_ms() == {"drawer": 0, "button": 0, "row": 0}
    monkeypatch.setenv("QC_METRIC_REDUCED_MOTION", "1")
    assert motion_ms("drawer") == 0
    with pytest.raises(QcMetricParityError):
        motion_ms("unknown")
