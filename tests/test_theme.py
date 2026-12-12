"""设计令牌层的自检（`uis/UI_BASELINE.md` 第一节「令牌先行」）。

覆盖：模板零裸值、占位符可解析、控件与状态覆盖、渲染快照与令牌一致、
导出 JSON 与唯一真源一致、关键配色对比度达标、无 emoji 当图标。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from qc_metric_parity import theme as theme_module

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_PATH = PROJECT_ROOT / "theme.qss"
SNAPSHOT_PATH = PROJECT_ROOT / "design-system" / "default" / "theme.qss"
TOKENS_JSON_PATH = PROJECT_ROOT / "design-system" / "default" / "tokens.json"

HEX_RE = re.compile(r"#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b")
PX_RE = re.compile(r"(?<![\w.-])(\d+(?:\.\d+)?px)\b")
COMMENT_RE = re.compile(r"/\*.*?\*/", re.S)
EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF\U00002B00-\U00002BFF]"
)
ALLOWED_BARE = {"0", "1px", "100%"}

REQUIRED_WIDGETS = [
    "QMainWindow", "QMenuBar", "QToolBar", "QTableView", "QHeaderView",
    "QPushButton", "QLineEdit", "QComboBox", "QTextEdit", "QSplitter",
    "QTabWidget", "QStatusBar", "QToolTip", "QScrollBar", "QMenu",
]


def _template_text() -> str:
    return COMMENT_RE.sub("", TEMPLATE_PATH.read_text(encoding="utf-8"))


def test_template_has_no_bare_colors():
    assert HEX_RE.findall(_template_text()) == [], "theme.qss 模板不得出现裸色值"


def test_template_has_no_bare_font_sizes():
    bare = [m for m in PX_RE.findall(_template_text()) if m not in ALLOWED_BARE]
    assert bare == [], f"theme.qss 模板不得出现裸字号/裸尺寸：{sorted(set(bare))}"


def test_template_contains_no_emoji():
    assert EMOJI_RE.findall(_template_text()) == [], "界面样式不得用 emoji 当图标"


def test_all_placeholders_resolve():
    rendered = theme_module.render_qss(theme_module.load_template())
    assert theme_module.PLACEHOLDER_RE.search(rendered) is None
    assert len(rendered) > 5000, "渲染后的 QSS 过短，覆盖不到主要控件"


def test_unknown_token_raises():
    with pytest.raises(theme_module.UnknownTokenError):
        theme_module.render_qss("QWidget { color: {{color.not_exists}}; }")


def test_required_widgets_covered():
    text = _template_text()
    for widget in REQUIRED_WIDGETS:
        assert re.search(rf"(?m)^{widget}\b", text), f"theme.qss 未覆盖 {widget}"


def test_interactive_widgets_have_hover_pressed_focus_disabled():
    """交互类控件的状态齐备性。

    QSS 语义差异：输入类控件（QLineEdit / QComboBox / QTextEdit）没有
    「按下」态，按钮与标签页才有；菜单项的悬停高亮走 ``:selected``。
    """
    expectations = {
        "QPushButton": (":hover", ":pressed", ":focus", ":disabled"),
        "QLineEdit": (":hover", ":focus", ":disabled"),
        "QComboBox": (":hover", ":focus", ":disabled"),
        "QTextEdit": (":hover", ":focus", ":disabled"),
        "QTabBar": (":hover", ":pressed", ":selected", ":focus", ":disabled"),
        "QTableView": (":hover", ":pressed", ":selected", ":focus", ":disabled"),
        "QHeaderView": (":hover", ":pressed", ":focus", ":disabled"),
        "QMenuBar": (":hover", ":pressed", ":focus", ":disabled"),
        "QMenu": (":selected", ":pressed", ":focus", ":disabled"),
        "QCheckBox": (":hover", ":focus", ":disabled"),
        "QScrollBar": (":hover", ":pressed"),
        "QSplitter": (":hover", ":pressed"),
    }
    text = _template_text()
    blocks = re.findall(r"(?m)^([A-Za-z0-9_:#\-\.\[\]=\"' ]+)\s*\{", text)
    for widget, states in expectations.items():
        selectors = [s for s in blocks if s.split("::")[0].split(":")[0].strip() == widget]
        joined = " ".join(selectors)
        for state in states:
            assert state in joined, f"{widget} 缺状态 {state}"


def test_snapshot_matches_template():
    assert SNAPSHOT_PATH.is_file(), "缺渲染快照，跑 python3 -m qc_metric_parity.theme --dump"
    snapshot = SNAPSHOT_PATH.read_text(encoding="utf-8")
    assert theme_module.build_stylesheet().strip() in snapshot, "快照与模板 + 令牌不一致"


def test_tokens_json_matches_single_source():
    assert TOKENS_JSON_PATH.is_file()
    payload = json.loads(TOKENS_JSON_PATH.read_text(encoding="utf-8"))
    for key, value in theme_module.TOKENS["color"].items():
        assert payload["color"][key]["$value"] == value, f"令牌导出与唯一真源不一致：{key}"


def test_font_stack_is_offline_chinese_system_stack():
    family = theme_module.TOKENS["font"]["family_sans"]
    assert "Microsoft YaHei" in family and "PingFang SC" in family
    assert "http" not in family and "@import" not in family


def test_motion_has_four_durations():
    durations = {k: v for k, v in theme_module.TOKENS["motion"].items() if k.startswith("dur_")}
    assert durations == {
        "dur_1": "120ms", "dur_2": "180ms", "dur_3": "240ms", "dur_4": "320ms",
    }


def _luminance(hex_color: str) -> float:
    value = hex_color.lstrip("#")
    if len(value) == 3:
        value = "".join(ch * 2 for ch in value)
    channels = [int(value[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast(fg: str, bg: str) -> float:
    l1, l2 = _luminance(fg), _luminance(bg)
    return (max(l1, l2) + 0.05) / (min(l1, l2) + 0.05)


@pytest.mark.parametrize(
    "fg_key,bg_key,threshold",
    [
        ("text_primary", "bg_card", 4.5),
        ("text_primary", "bg_page", 4.5),
        ("text_secondary", "bg_card", 4.5),
        ("text_on_primary", "primary", 4.5),
        ("danger", "danger_tint", 4.5),
        ("warning", "warning_tint", 4.5),
        ("ring", "bg_card", 3.0),
    ],
)
def test_contrast_ratios(fg_key, bg_key, threshold):
    colors = theme_module.TOKENS["color"]
    ratio = _contrast(colors[fg_key], colors[bg_key])
    assert ratio >= threshold, f"{fg_key} on {bg_key} = {ratio:.2f}:1，低于 {threshold}:1"
