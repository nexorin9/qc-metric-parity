"""界面三态、导出与令牌纪律自检（T50 + T12 接线缝）。

验收口径：加载 / 空 / 错三态各有可执行动作；导出真实 xlsx / csv（UTF-8 BOM）
且列 = 矩阵视图列子集 + 降级标记列；令牌先行（无裸色值 / 裸字号 / emoji）；
动效只三处且 reduced-motion 全为 0；主窗口四步主路径的接线缝齐备。
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from qc_metric_parity.app import copy as copy_module  # noqa: E402
from qc_metric_parity.app import skeleton_data  # noqa: E402
from qc_metric_parity.app.attribution_drawer import reduced_motion_ms  # noqa: E402
from qc_metric_parity.app.exporter import (  # noqa: E402
    DEGRADED_COLUMN,
    EXPORT_COLUMNS,
    degraded_marker,
    export,
)
from qc_metric_parity.app.main_window import CompareWorker, build_window  # noqa: E402
from qc_metric_parity.common.errors import OutputError  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_PATH = PROJECT_ROOT / "theme.qss"
APP_DIR = PROJECT_ROOT / "src" / "qc_metric_parity" / "app"

HEX_RE = re.compile(r"#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b")
PX_RE = re.compile(r"(?<![\w.-])(\d+(?:\.\d+)?px)\b")
EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF\U00002B00-\U00002BFF]"
)
COMMENT_RE = re.compile(r"(?s)(\"\"\".*?\"\"\"|#.*?$)", re.M)
ALLOWED_BARE = {"0", "1px", "100%"}


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def window(app):
    _, win = build_window()
    win.show()
    app.processEvents()
    return win


# ---------------------------------------------------------------- 三态
@pytest.mark.parametrize("group", ["empty", "error", "loading"])
def test_three_states_each_have_an_action(group):
    for key, entry in copy_module.COPY[group].items():
        assert copy_module.has_action(entry), f"{group}.{key} 缺下一步动作"
        assert entry["title"] and entry["body"]
        assert "暂无数据" not in entry["body"]


def test_state_panels_render_action_button_from_copy(window):
    window.empty_panel.set_state("no_material")
    window.loading_panel.set_phase("compare")
    window.error_panel.set_error("E_MODEL_UNREACHABLE")
    for panel, entry in (
        (window.empty_panel, copy_module.empty_copy("no_material")),
        (window.loading_panel, copy_module.loading_copy("compare")),
        (window.error_panel, copy_module.error_copy("E_MODEL_UNREACHABLE")),
    ):
        assert panel.action_button.text() == entry["action_label"]
        assert panel.action_label.text() == entry["action"]


def test_window_switches_all_three_states(window):
    window.show_loading("compare")
    assert window.stack.currentWidget() is window.loading_panel
    window.show_empty("no_attribution")
    assert window.stack.currentWidget() is window.empty_panel
    window.show_error("E_MODEL_UNREACHABLE")
    assert window.stack.currentWidget() is window.error_panel
    assert "E_MODEL_UNREACHABLE" in window.error_panel.code_label.text()
    window._show_matrix()  # noqa: SLF001 - 自检回到主视图


# ---------------------------------------------------------------- 导出
def test_export_columns_match_view_plus_degraded_marker():
    from qc_metric_parity.app.diff_table_model import MATRIX_COLUMNS

    assert EXPORT_COLUMNS == tuple(spec.title for spec in MATRIX_COLUMNS) + (DEGRADED_COLUMN,)
    assert degraded_marker(True) == "模型不可达，本批归因待人工补"
    assert degraded_marker("自定义降级原因") == "自定义降级原因"
    assert degraded_marker(False) == ""


def test_export_writes_real_csv_and_xlsx(tmp_path):
    rows = skeleton_data.skeleton_rows()
    csv_path = export(rows, tmp_path / "matrix.csv", degraded=True)
    xlsx_path = export(rows, tmp_path / "matrix.xlsx", degraded=True)

    assert csv_path.read_bytes().startswith(b"\xef\xbb\xbf"), "CSV 必须带 UTF-8 BOM"
    lines = csv_path.read_text(encoding="utf-8-sig").splitlines()
    assert lines[0].split(",") == list(EXPORT_COLUMNS)
    assert len(lines) == len(rows) + 1
    assert "模型不可达，本批归因待人工补" in csv_path.read_text(encoding="utf-8-sig")

    from openpyxl import load_workbook

    sheet = load_workbook(xlsx_path).active
    assert [cell.value for cell in sheet[1]] == list(EXPORT_COLUMNS)
    assert sheet.max_row == len(rows) + 1
    assert sheet.cell(row=2, column=1).value == rows[0].dept
    assert sheet.cell(row=2, column=len(EXPORT_COLUMNS)).value

    # 内容取自同一份 DiffRow，界面列与导出列逐格一致
    assert sheet.cell(row=2, column=1).value == rows[0].to_row()["科室"]
    assert sheet.cell(row=2, column=3).value == rows[0].to_row()["分类"]


def test_export_empty_rows_still_has_header(tmp_path):
    path = export([], tmp_path / "empty.csv")
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    assert lines == [",".join(EXPORT_COLUMNS)]


def test_export_unknown_suffix_reports_code_and_hint(tmp_path):
    with pytest.raises(OutputError) as exc:
        export([], tmp_path / "matrix.txt")
    assert exc.value.code == "E_OUTPUT_WRITE"
    assert exc.value.hint


def test_window_export_view_writes_file(window, tmp_path):
    path = window.export_view(degraded=True, path=tmp_path / "view.csv")
    assert path.is_file()
    assert path.read_text(encoding="utf-8-sig").splitlines()[0].split(",") == list(EXPORT_COLUMNS)


# ---------------------------------------------------------------- 令牌纪律
def _code_without_comments(path: Path) -> str:
    return COMMENT_RE.sub("", path.read_text(encoding="utf-8"))


def test_app_sources_have_no_bare_color_font_or_emoji():
    offenders: list[str] = []
    for path in sorted(APP_DIR.glob("*.py")):
        source = _code_without_comments(path)
        hexes = HEX_RE.findall(source)
        sizes = [value for value in PX_RE.findall(source) if value not in ALLOWED_BARE]
        emoji = EMOJI_RE.findall(source)
        if hexes or sizes or emoji:
            offenders.append(f"{path.name}: 色值{hexes} 尺寸{sizes} emoji{emoji}")
    assert not offenders, "；".join(offenders)


def test_theme_template_has_no_bare_values():
    text = re.sub(r"/\*.*?\*/", "", TEMPLATE_PATH.read_text(encoding="utf-8"), flags=re.S)
    assert not HEX_RE.findall(text)
    assert [value for value in PX_RE.findall(text) if value not in ALLOWED_BARE] == []
    for match in re.finditer(r"font-size\s*:\s*([^;]+);", text):
        assert "{{" in match.group(1) or match.group(1).strip() in ALLOWED_BARE


def test_icons_are_offline_svg_without_emoji():
    from qc_metric_parity.app.icons import ICON_DIR

    for path in ICON_DIR.glob("*.svg"):
        text = path.read_text(encoding="utf-8")
        assert "<svg" in text and "stroke" in text
        assert not EMOJI_RE.findall(text)


def test_motion_only_three_places_and_reduced_motion_is_zero():
    sources = "\n".join(_code_without_comments(path) for path in APP_DIR.glob("*.py"))
    assert sources.count("QPropertyAnimation(") == 3
    assert reduced_motion_ms() == {"drawer": 0, "button": 0, "row": 0}


# ---------------------------------------------------------------- T12 接线
def test_main_window_exposes_four_step_seams(window):
    for name in (
        "load_skeleton", "load_snapshot", "run_compare", "cancel_compare",
        "_on_compare_finished", "_fill_matrix", "set_progress",
    ):
        assert callable(getattr(window, name)), f"主窗口缺四步主路径接线缝：{name}"
    for signal in ("result_ready", "failed", "progress"):
        assert hasattr(CompareWorker, signal)
    assert window.status_caliber.objectName() == "statusCaliber"
    assert window.status_progress.objectName() == "statusProgress"
    assert hasattr(window, "tray") and hasattr(window, "inbox_watcher")


def test_load_steps_update_status_bar(window):
    assert window.load_skeleton() is True
    assert window.load_snapshot() is True
    assert "口径版本" in window.status_caliber.text()
    assert "骨架已载入" not in window.status_progress.text()
    assert "公布值快照已载入" in window.status_progress.text()


def test_compare_result_fills_matrix_without_event_loop(app):
    """用假结果验证 worker → 模型这条缝，不启动线程也不进事件循环。"""
    _, win = build_window()
    rows = skeleton_data.skeleton_rows()[:4]

    class _Result:
        total_cells = len(rows)

    _Result.rows = rows
    win._on_compare_finished(_Result())  # noqa: SLF001 - 验证接线缝
    assert win.table.model().rowCount() == 4
    assert "差异矩阵已填充" in win.status_progress.text()


def test_matrix_keeps_numeric_alignment_and_pagination(window):
    from PySide6.QtCore import Qt

    from qc_metric_parity.app.diff_table_model import MATRIX_COLUMNS, column_index

    idx = window.model.index(0, column_index("本院值"))
    assert window.model.data(idx, Qt.ItemDataRole.TextAlignmentRole) & int(
        Qt.AlignmentFlag.AlignRight
    )
    assert MATRIX_COLUMNS[column_index("差值率")].numeric
    assert window.table.horizontalHeader().objectName() != ""
