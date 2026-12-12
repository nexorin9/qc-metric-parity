#!/usr/bin/env python3
"""设计令牌静态体检（`uis/UI_BASELINE.md` 第一节「令牌先行」的机器化检查）。

检查项：

1. **裸色值**：`src/` 下除令牌层（`theme.py`）外不得出现十六进制色值；根目录
   `theme.qss` 模板同样不得出现（它只允许占位符）。
2. **裸字号 / 裸尺寸**：`src/`（令牌层除外）与 `theme.qss` 中不得出现
   `NNpx` 形式的字面量，例外只有 `0` / `1px` / `100%`。
3. **emoji 当图标**：`src/` 与 `theme.qss` 不得含装饰性 emoji 区段。
4. **控件覆盖**：`theme.qss` 至少覆盖 10 类控件，且每个受检控件都给出
   悬停 / 按下 / 焦点可见 / 禁用四态。
5. **模板可渲染**：模板里的占位符必须全部能在 `TOKENS` 中解析；渲染快照
   `design-system/default/theme.qss` 必须与当前模板 + 令牌一致（防止改了
   模板忘了刷新快照）。
6. **对比度抽检**：正文 / 主按钮 / 焦点环 / 状态文字的关键配色达到 WCAG
   4.5:1（正文）与 3:1（焦点环、图形）。

用法::

    python3 scripts/check_tokens.py            # 打印逐项结论，退出码非 0 即不合格
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from qc_metric_parity import theme as theme_module  # noqa: E402

HEX_RE = re.compile(r"#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b")
PX_RE = re.compile(r"(?<![\w.-])(\d+(?:\.\d+)?px)\b")
EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF\U00002B00-\U00002BFF]"
)
ALLOWED_BARE = {"0", "1px", "100%"}
TOKEN_LAYER = Path("qc_metric_parity/theme.py")

COMMENT_RE = re.compile(r"/\*.*?\*/", re.S)

#: 必须覆盖的控件（基线 §8 桌面端专项第 1 条要求十类以上）
REQUIRED_WIDGETS = [
    "QMainWindow", "QMenuBar", "QToolBar", "QTableView", "QHeaderView",
    "QPushButton", "QLineEdit", "QComboBox", "QTextEdit", "QSplitter",
    "QTabWidget", "QStatusBar", "QToolTip", "QScrollBar", "QMenu",
]

#: 交互类控件应给出的状态伪类（容器类控件本身不可交互，只要求有基础规则）。
#: 注意 QSS 差异：菜单项的悬停高亮走 `:selected`（QMenu 无 `:hover` 语义）。
STATE_EXPECT: dict[str, list[str]] = {
    "QPushButton": [":hover", ":pressed", ":focus", ":disabled"],
    "QToolButton": [":hover", ":pressed", ":focus", ":disabled", ":checked"],
    "QLineEdit": [":hover", ":focus", ":disabled"],
    "QComboBox": [":hover", ":focus", ":disabled"],
    "QTextEdit": [":hover", ":focus", ":disabled"],
    "QCheckBox": [":hover", ":focus", ":disabled"],
    "QMenuBar": [":hover", ":pressed", ":focus", ":disabled"],
    "QMenu": [":selected", ":pressed", ":focus", ":disabled"],
    "QTabBar": [":hover", ":pressed", ":selected", ":focus", ":disabled"],
    "QTableView": [":hover", ":pressed", ":selected", ":focus", ":disabled"],
    "QHeaderView": [":hover", ":pressed", ":focus", ":disabled"],
    "QScrollBar": [":hover", ":pressed"],
    "QSplitter": [":hover", ":pressed"],
}


def strip_comments(text: str) -> str:
    """去掉 QSS/CSS 注释后再扫裸值（注释里的说明文字不算样式取值）。"""
    return COMMENT_RE.sub("", text)


class Check:
    def __init__(self) -> None:
        self.errors: list[str] = []
        self.notes: list[str] = []

    def fail(self, message: str) -> None:
        self.errors.append(message)

    def note(self, message: str) -> None:
        self.notes.append(message)

    def report(self) -> int:
        for note in self.notes:
            print(f"[ok]   {note}")
        for error in self.errors:
            print(f"[FAIL] {error}")
        print(f"\n结论：{len(self.errors)} 项不合格 / {len(self.notes)} 项通过")
        return 1 if self.errors else 0


def source_files() -> list[Path]:
    src_dir = PROJECT_ROOT / "src"
    return sorted(p for p in src_dir.rglob("*.py") if p.is_file())


def check_bare_colors(check: Check) -> None:
    """色值只允许出现在令牌层 theme.py。"""
    offenders = []
    for path in source_files():
        if path.relative_to(PROJECT_ROOT / "src").as_posix() == TOKEN_LAYER.as_posix():
            continue
        count = len(HEX_RE.findall(strip_comments(path.read_text(encoding="utf-8"))))
        if count:
            offenders.append(f"{path.relative_to(PROJECT_ROOT).as_posix()}({count})")

    template = PROJECT_ROOT / "theme.qss"
    template_hex = len(HEX_RE.findall(strip_comments(template.read_text(encoding="utf-8"))))
    if template_hex:
        offenders.append(f"theme.qss({template_hex})")

    if offenders:
        check.fail(f"令牌层之外出现裸色值：{'；'.join(offenders)}")
    else:
        check.note("裸色值：0 处（令牌层 src/qc_metric_parity/theme.py 之外）")


def check_bare_sizes(check: Check) -> None:
    """字号与尺寸只允许走令牌；例外 0 / 1px / 100%。"""
    offenders = []
    for path in source_files():
        if path.relative_to(PROJECT_ROOT / "src").as_posix() == TOKEN_LAYER.as_posix():
            continue
        text = strip_comments(path.read_text(encoding="utf-8"))
        bad = [m for m in PX_RE.findall(text) if m not in ALLOWED_BARE]
        if bad:
            offenders.append(f"{path.relative_to(PROJECT_ROOT).as_posix()}({','.join(sorted(set(bad)))})")

    template = PROJECT_ROOT / "theme.qss"
    bad_template = [
        m for m in PX_RE.findall(strip_comments(template.read_text(encoding="utf-8")))
        if m not in ALLOWED_BARE
    ]
    if bad_template:
        offenders.append(f"theme.qss({','.join(sorted(set(bad_template)))})")

    if offenders:
        check.fail(f"令牌层之外出现裸字号/裸尺寸：{'；'.join(offenders)}")
    else:
        check.note("裸字号/裸尺寸：0 处（例外 0 / 1px / 100%）")


def check_emoji(check: Check) -> None:
    hits = []
    targets = source_files() + [PROJECT_ROOT / "theme.qss"]
    for path in targets:
        count = len(EMOJI_RE.findall(path.read_text(encoding="utf-8")))
        if count:
            hits.append(f"{path.relative_to(PROJECT_ROOT).as_posix()}({count})")
    if hits:
        check.fail(f"检出 emoji 当图标：{'；'.join(hits)}")
    else:
        check.note("emoji：0 处")


def check_widget_coverage(check: Check) -> None:
    """控件覆盖与状态齐备：按规则块解析，把子控件状态归到基础控件名下。"""
    template = strip_comments((PROJECT_ROOT / "theme.qss").read_text(encoding="utf-8"))

    states_by_widget: dict[str, set[str]] = {}
    seen_widgets: set[str] = set()
    for match in re.finditer(r"([A-Za-z0-9_:#\-\.\[\]=\"' ]+)\s*\{", template):
        selector = match.group(1).strip()
        if not selector:
            continue
        first = selector.split(",")[0].strip()
        base = re.split(r"::|:|\[", first)[0].strip()
        if not base.startswith("Q"):
            continue
        seen_widgets.add(base)
        for pseudo in re.findall(r":[a-z-]+", first):
            states_by_widget.setdefault(base, set()).add(pseudo)

    missing_widgets = [w for w in REQUIRED_WIDGETS if w not in seen_widgets]
    if missing_widgets:
        check.fail(f"theme.qss 未覆盖控件：{'、'.join(missing_widgets)}")

    for widget, expected in STATE_EXPECT.items():
        got = states_by_widget.get(widget, set())
        missing = [state for state in expected if state not in got]
        if missing:
            check.fail(f"{widget} 缺状态：{'、'.join(missing)}")

    if len(seen_widgets) >= 10 and not missing_widgets:
        check.note(
            f"控件覆盖：{len(seen_widgets)} 类控件（受检 {len(REQUIRED_WIDGETS)} 类齐备），"
            f"交互类控件七态中的悬停/按下/焦点/禁用已逐个覆盖"
        )


def check_template_renders(check: Check) -> None:
    template = theme_module.load_template()
    try:
        rendered = theme_module.render_qss(template)
    except theme_module.UnknownTokenError as exc:
        check.fail(f"模板存在无法解析的占位符：{exc}")
        return
    if PLACEHOLDER_RE.search(rendered):
        check.fail("渲染后仍有未替换的占位符")
        return
    check.note(f"模板可渲染：{len(template.splitlines())} 行 → {len(rendered.splitlines())} 行，无残留占位符")

    snapshot = PROJECT_ROOT / "design-system" / "default" / "theme.qss"
    if not snapshot.is_file():
        check.fail("缺少 design-system/default/theme.qss 快照（跑 python3 -m qc_metric_parity.theme --dump）")
        return
    expected = theme_module.build_stylesheet()
    if expected.strip() not in snapshot.read_text(encoding="utf-8"):
        check.fail("design-system/default/theme.qss 与当前模板 + 令牌不一致（改了样式没刷新快照）")
    else:
        check.note("渲染快照与模板 + 令牌一致")


PLACEHOLDER_RE = theme_module.PLACEHOLDER_RE


def _relative_luminance(hex_color: str) -> float:
    value = hex_color.lstrip("#")
    if len(value) == 3:
        value = "".join(ch * 2 for ch in value)
    channels = [int(value[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast_ratio(fg: str, bg: str) -> float:
    l1, l2 = _relative_luminance(fg), _relative_luminance(bg)
    lighter, darker = max(l1, l2), min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


def check_contrast(check: Check) -> None:
    colors = theme_module.TOKENS["color"]
    pairs = [
        ("正文 / 卡片底", colors["text_primary"], colors["bg_card"], 4.5),
        ("正文 / 页面底", colors["text_primary"], colors["bg_page"], 4.5),
        ("次要文字 / 卡片底", colors["text_secondary"], colors["bg_card"], 4.5),
        ("主按钮文字 / 主色", colors["text_on_primary"], colors["primary"], 4.5),
        ("错误文字 / 错误淡染", colors["danger"], colors["danger_tint"], 4.5),
        ("待确认文字 / 待确认淡染", colors["warning"], colors["warning_tint"], 4.5),
        ("焦点环 / 卡片底", colors["ring"], colors["bg_card"], 3.0),
        ("焦点环 / 页面底", colors["ring"], colors["bg_page"], 3.0),
    ]
    for name, fg, bg, threshold in pairs:
        ratio = contrast_ratio(fg, bg)
        if ratio + 1e-9 < threshold:
            check.fail(f"对比度不足：{name} = {ratio:.2f}:1，低于 {threshold}:1")
        else:
            check.note(f"对比度：{name} = {ratio:.2f}:1（门槛 {threshold}:1）")


def main() -> int:
    check = Check()
    check_bare_colors(check)
    check_bare_sizes(check)
    check_emoji(check)
    check_widget_coverage(check)
    check_template_renders(check)
    check_contrast(check)
    return check.report()


if __name__ == "__main__":
    raise SystemExit(main())
