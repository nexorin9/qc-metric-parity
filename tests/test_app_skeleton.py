"""界面骨架的自检（Phase 3 惊艳交付门槛第 3 条 + 七态齐备）。

覆盖：文案词典每条都带下一步动作、差异矩阵表的列契约与分页、
逐格底色取令牌、加载 / 空 / 错三态可切换、主窗口四个区域都在、
样式表覆盖新控件的七态、源码无裸色值 / 裸字号 / emoji。
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

# 无界面环境强制走 offscreen 平台（必须在建 QApplication 之前设好）
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from qc_metric_parity.app import copy as copy_module  # noqa: E402
from qc_metric_parity.app import skeleton_data  # noqa: E402
from qc_metric_parity.app.cell_delegate import TINT_BY_STATE  # noqa: E402
from qc_metric_parity.app.diff_table_model import (  # noqa: E402
    MATRIX_COLUMNS,
    PAGE_SIZE,
    PAGINATION_THRESHOLD,
    DiffMatrixModel,
    DiffStateRole,
    column_index,
)
from qc_metric_parity.app.icons import ICON_DIR, icon_names  # noqa: E402
from qc_metric_parity.classify.classifier import (  # noqa: E402
    CLASS_CONSISTENT,
    CLASS_LEGAL_DIFF,
    CLASS_MISCALC,
    CLASS_ROUNDING,
    CLASS_UNDECIDABLE,
)
from qc_metric_parity.engine.diff_matrix import DIFF_MATRIX_COLUMNS  # noqa: E402
from qc_metric_parity.theme import TOKENS  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_NOTE = PROJECT_ROOT / "tests" / "samples" / "caliber_note.txt"
TEMPLATE_PATH = PROJECT_ROOT / "theme.qss"
APP_DIR = PROJECT_ROOT / "src" / "qc_metric_parity" / "app"

HEX_RE = re.compile(r"#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b")
PX_RE = re.compile(r"(?<![\w.-])(\d+(?:\.\d+)?px)\b")
EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF\U00002B00-\U00002BFF]"
)
COMMENT_RE = re.compile(r"(?s)(\"\"\".*?\"\"\"|#.*?$)", re.M)


@pytest.fixture(scope="module")
def app():
    instance = QApplication.instance() or QApplication([])
    return instance


@pytest.fixture(scope="module")
def window(app):
    from qc_metric_parity.app.main_window import build_window

    _, win = build_window()
    win.resize(1440, 900)
    win.show()
    app.processEvents()  # 让布局真正算出来（列宽断言依赖真实视口宽度）
    return win


# ---------------------------------------------------------------- 文案词典


@pytest.mark.parametrize("group", ["empty", "error", "loading"])
def test_every_copy_entry_gives_next_action(group):
    """空态 / 错态 / 加载态每条文案都必须给出下一步动作。"""
    for key, entry in copy_module.COPY[group].items():
        assert entry.get("title"), f"{group}.{key} 缺标题"
        assert entry.get("body"), f"{group}.{key} 缺说明"
        assert copy_module.has_action(entry), f"{group}.{key} 没给下一步动作"
        assert "暂无数据" not in entry["body"], f"{group}.{key} 用了「暂无数据」这种空话"


def test_error_copies_cover_known_error_codes():
    """已登记的错误码都要有一条对应文案（未登记的落到通用条目）。"""
    from qc_metric_parity.common.errors import ERROR_CATALOG

    for code in ERROR_CATALOG:
        entry = copy_module.error_copy(code)
        assert entry.get("action"), f"{code} 没有对应文案"
        assert entry.get("action_label"), f"{code} 没有按钮文案"
    assert copy_module.error_copy("E_NOT_REGISTERED")["code"] == "E_UNKNOWN"


def test_status_copy_formats_fields():
    text = copy_module.status_copy("page", page=2, pages=3, total=260)
    assert "2" in text and "3" in text and "260" in text


# ---------------------------------------------------------------- 示例数据


def test_skeleton_rows_shape_and_classification_distribution():
    rows = skeleton_data.skeleton_rows()
    assert len(rows) == 30, "示例数据应是 5 科室 × 6 维度"
    assert len({row.dept for row in rows}) == 5
    assert len({row.dimension for row in rows}) == 6
    distribution = {}
    for row in rows:
        distribution[row.verdict.classification] = distribution.get(row.verdict.classification, 0) + 1
    assert distribution == {
        CLASS_LEGAL_DIFF: 13,
        CLASS_CONSISTENT: 9,
        CLASS_UNDECIDABLE: 6,
        CLASS_ROUNDING: 1,
        CLASS_MISCALC: 1,
    }


def test_skeleton_quotes_hit_the_source_note_byte_for_byte():
    """示例归因的引句与字符偏移必须能在口径说明原文里逐字切片命中。"""
    text = SAMPLE_NOTE.read_text(encoding="utf-8")
    checked = 0
    for row in skeleton_data.skeleton_rows():
        quote = row.attribution.quote
        if not quote:
            continue
        offset = row.attribution.offset
        assert offset is not None
        assert text[offset:offset + len(quote)] == quote, f"{row.dept} · {row.dimension} 的引句对不上原文"
        checked += 1
    assert checked >= 13, "带依据的示例行太少"


def test_undecidable_rows_carry_no_quote():
    """不可判定不得带依据引句（否则会误导主管）。"""
    for row in skeleton_data.skeleton_rows():
        if row.verdict.classification == CLASS_UNDECIDABLE:
            assert not row.attribution.quote
            assert row.verdict.confidence == 0.0


# ---------------------------------------------------------------- 表格模型


def test_matrix_columns_are_subset_of_export_columns():
    """界面列必须是导出列的子集，且键名一致（导出的和看到的不一样是不允许的）。"""
    export_keys = set(DIFF_MATRIX_COLUMNS)
    for spec in MATRIX_COLUMNS:
        assert spec.key in export_keys, f"界面列 {spec.key} 不在导出列里"


def test_numeric_columns_are_right_aligned_with_mono_font(app):
    model = DiffMatrixModel(skeleton_data.skeleton_rows())
    index = model.index(0, column_index("本院值"))
    alignment = model.data(index, Qt.ItemDataRole.TextAlignmentRole)
    assert alignment & int(Qt.AlignmentFlag.AlignRight)
    font = model.data(index, Qt.ItemDataRole.FontRole)
    assert font is not None, "数值列必须用等宽字形承载 tabular-nums"
    assert font.styleHint() == font.StyleHint.Monospace


def test_text_columns_are_left_aligned(app):
    model = DiffMatrixModel(skeleton_data.skeleton_rows())
    index = model.index(0, column_index("科室"))
    alignment = model.data(index, Qt.ItemDataRole.TextAlignmentRole)
    assert alignment & int(Qt.AlignmentFlag.AlignLeft)


def test_state_column_is_visible_without_scrolling(window):
    """分类列必须在一屏内看得见 —— 颜色不能单独承载状态。"""
    model = window.table.model()
    headers = [
        model.headerData(index, Qt.Orientation.Horizontal, Qt.ItemDataRole.DisplayRole)
        for index in range(model.columnCount())
    ]
    assert "分类" in headers
    fixed_width = sum(
        window.table.columnWidth(index) for index in range(model.columnCount() - 1)
    )
    visible_width = window.table.viewport().width()
    assert fixed_width <= visible_width, "固定列宽度已超过可视宽度，状态列会被挤出屏幕"
    assert headers[-1] == "差值率"


def test_model_exposes_diff_state_for_every_classification():
    model = DiffMatrixModel(skeleton_data.skeleton_rows())
    states = {model.data(model.index(row, 0), DiffStateRole) for row in range(model.rowCount())}
    assert states == {"consistent", "legal_diff", "mismatch", "rounding", "undecidable"}


def test_pagination_only_kicks_in_above_threshold():
    rows = skeleton_data.skeleton_rows()
    small = DiffMatrixModel(rows)
    assert small.page_count == 1
    assert small.rowCount() == len(rows)

    many = DiffMatrixModel(rows * 10)  # 300 行
    assert many.total_rows == 300
    assert many.page_count == 3
    assert many.rowCount() == PAGE_SIZE
    many.set_page(2)
    assert many.rowCount() == 300 - 2 * PAGE_SIZE
    many.set_page(99)
    assert many.current_page == many.page_count - 1


def test_filter_by_classification_and_keyword():
    model = DiffMatrixModel(skeleton_data.skeleton_rows())
    model.set_filter("", CLASS_LEGAL_DIFF)
    assert model.total_rows == 13
    model.set_filter("心血管内科", CLASS_LEGAL_DIFF)
    assert model.total_rows == 3
    model.set_filter("", "")
    assert model.total_rows == 30


def test_row_at_returns_current_page_row():
    model = DiffMatrixModel(skeleton_data.skeleton_rows())
    assert model.row_at(0).dept == "心血管内科"
    assert model.row_at(999) is None


# ---------------------------------------------------------------- 令牌纪律


def test_delegate_tints_come_from_tokens():
    """逐格底色必须来自令牌表，不能在代码里另写色值。"""
    for state, token_name in TINT_BY_STATE.items():
        assert token_name in TOKENS["color"], f"{state} 的底色令牌不存在"


def test_app_source_has_no_bare_values_or_emoji():
    """新写的界面代码不得出现裸色值 / 裸字号 / emoji。"""
    offenders = []
    for path in sorted(APP_DIR.glob("*.py")):
        text = COMMENT_RE.sub("", path.read_text(encoding="utf-8"))
        hexes = HEX_RE.findall(text)
        sizes = [m for m in PX_RE.findall(text) if m not in {"0", "1px", "100%"}]
        emoji = EMOJI_RE.findall(text)
        if hexes or sizes or emoji:
            offenders.append(
                f"{path.name}: 色值{len(hexes)} 尺寸{sizes} emoji{len(emoji)}"
            )
    assert not offenders, "；".join(offenders)


def test_icons_are_offline_svg_and_not_emoji():
    names = icon_names()
    assert len(names) >= 10, "图标数量不足以覆盖界面用到的动作"
    for path in ICON_DIR.glob("*.svg"):
        text = path.read_text(encoding="utf-8")
        assert "<svg" in text and "stroke" in text
        assert not EMOJI_RE.findall(text)
        assert "currentColor" not in text, "Qt 的 SVG 渲染不解析 currentColor，会画不出来"


# ---------------------------------------------------------------- 样式表状态


def _qss_blocks() -> dict:
    text = re.sub(r"/\*.*?\*/", "", TEMPLATE_PATH.read_text(encoding="utf-8"), flags=re.S)
    blocks = re.findall(r"(?m)^([A-Za-z0-9_:#\-\.\[\]=\"' ]+)\s*\{", text)
    result: dict = {}
    for selector in blocks:
        base = re.split(r"::|:|\[", selector.split(",")[0].strip())[0].strip()
        result.setdefault(base, set()).update(re.findall(r":[a-z-]+", selector))
    return result


def test_new_widgets_have_four_interaction_states():
    """新引入的控件（指标树、进度条）也要有悬停 / 按下 / 焦点 / 禁用四态。"""
    states = _qss_blocks()
    assert "QTreeWidget" in states, "样式表没覆盖指标树"
    for pseudo in (":hover", ":pressed", ":focus", ":disabled"):
        assert pseudo in states["QTreeWidget"], f"QTreeWidget 缺 {pseudo} 态"
    for pseudo in (":disabled", ":focus"):
        assert pseudo in states["QProgressBar"], f"QProgressBar 缺 {pseudo} 态"


def test_every_interactive_widget_has_focus_visible():
    """每个可交互元素都要有焦点可见态（禁用态也要留描边逻辑）。"""
    states = _qss_blocks()
    for widget in (
        "QPushButton", "QToolButton", "QLineEdit", "QComboBox", "QTextEdit",
        "QTableView", "QHeaderView", "QTreeWidget", "QTabBar", "QCheckBox",
    ):
        assert ":focus" in states.get(widget, set()), f"{widget} 缺焦点可见态"


# ---------------------------------------------------------------- 主窗口


def test_window_has_four_regions(window):
    """左侧指标树 · 中部差异矩阵 · 右侧归因抽屉 · 底部状态栏。"""
    assert window.tree.objectName() == "metricTree"
    assert window.table.objectName() == "diffMatrix"
    assert window.splitter.widget(1).objectName() == "drawerPane"
    assert window.statusBar().objectName() == "appStatusBar"
    assert window.table.model().rowCount() == 30


def test_window_uses_tokens_for_structure(window):
    assert window.tree.width() == int(TOKENS["size"]["sidebar_width"].removesuffix("px"))
    assert window.splitter.widget(1).width() <= int(
        TOKENS["size"]["drawer_width"].removesuffix("px")
    ) + 8


def test_three_states_switch_and_carry_actions(window):
    """加载 / 空 / 错三态都能切过去，且文案带下一步动作。"""
    window.show_loading("compare")
    assert window.stack.currentWidget() is window.loading_panel
    assert copy_module.has_action(copy_module.loading_copy("compare"))

    window.show_empty("no_material")
    assert window.stack.currentWidget() is window.empty_panel
    assert window.empty_panel.action_button.text() != ""
    assert copy_module.has_action(copy_module.empty_copy("no_material"))

    window.show_error("E_INPUT_ENCODING")
    assert window.stack.currentWidget() is window.error_panel
    assert window.error_panel.code_label.text() == "E_INPUT_ENCODING"
    assert copy_module.has_action(copy_module.error_copy("E_INPUT_ENCODING"))

    window._show_matrix()  # noqa: SLF001 - 自检内部回退
    assert window.stack.currentWidget() is window.table


def test_submit_button_is_disabled_while_attributions_pending(window):
    """提交按钮在归因未确认时呈禁用态（禁用态本身是七态之一）。"""
    assert window.submit_button.isEnabled() is False
    assert "未确认" in window.submit_button.toolTip()
    assert window.submit_button.property("variant") == "primary"


def test_tree_selection_filters_the_matrix(window):
    """左侧指标树点科室，矩阵跟着筛。"""
    root = window.tree.topLevelItem(0)
    child = root.child(0)
    window.tree.setCurrentItem(child)
    assert window.search_box.text() == child.text(0)
    assert window.table.model().rowCount() == 6
    window.search_box.clear()


def test_export_matrix_writes_real_csv(window, tmp_path, monkeypatch):
    """导出走引擎既有落盘函数，导出内容与界面所见一致。"""
    monkeypatch.chdir(tmp_path)
    window.export_matrix()
    path = tmp_path / "out" / "diff-matrix.csv"
    assert path.is_file()
    lines = path.read_text(encoding="utf-8-sig").strip().splitlines()
    assert len(lines) == 31, "表头 + 30 行"
    assert lines[0].startswith("指标编号")
    assert "口径合法差异" in path.read_text(encoding="utf-8-sig")


def test_cli_gui_entry_point_is_wired():
    """`python -m qc_metric_parity` 起桌面窗口；无图形会话时给清楚提示。"""
    from qc_metric_parity import cli

    assert hasattr(cli, "_run_gui")
    assert callable(cli._gui_available)  # noqa: SLF001 - 自检内部
