"""质控指标口径比对系统 · 设计令牌唯一真源（single source of truth）。

设计约束（`uis/UI_BASELINE.md` 第一节「令牌先行」）：
色值、字号、间距、圆角、动效时长只允许出现在本文件的 ``TOKENS`` 字典里。
``theme.qss``（项目根）是 **QSS 模板**，只写 ``{{token}}`` 占位符，运行时由本模块
渲染后交给 ``QApplication.setStyleSheet``；渲染后的快照落在
``design-system/default/theme.qss``（令牌层目录，供评审与审计）。

改色只需改本文件一处；改样式只需改模板一处。

模块不导入 PySide6（除 ``apply_theme`` 内部延迟导入），因此在无 GUI 环境的
CI / 测试机上也能导入与自检。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Dict, Iterable

__all__ = [
    "TOKENS",
    "PALETTE_SOURCE",
    "render_qss",
    "load_template",
    "resolve_template_path",
    "flat_tokens",
    "apply_theme",
    "dump_snapshot",
    "main",
]

# ---------------------------------------------------------------------------
# 语义色与中性色的取值依据：uis/UI_BASELINE.md 第四节「色彩」+
# docs/ui-stack.md 决策二的色彩取值表（Phase 2 已评审通过）。
# 派生色（tint / hover / pressed / disabled）由基色推导并在此登记来源。
# ---------------------------------------------------------------------------
PALETTE_SOURCE: Dict[str, str] = {
    "bg_page": "UI_BASELINE §4 页面背景",
    "bg_card": "UI_BASELINE §4 卡片背景",
    "bg_subtle": "派生自 bg_page 提亮（表头 / 斑马纹行）",
    "bg_muted": "派生自 bg_page 加深（禁用态底 / 面板底）",
    "bg_hover": "派生自 bg_page 加深（行悬停 / 菜单选中）",
    "bg_selected": "派生自 primary 8% 淡染（行选中 / 焦点区）",
    "border": "UI_BASELINE §4 分隔线",
    "border_strong": "派生自 border 加深（输入框边框）",
    "text_primary": "UI_BASELINE §4 主文字",
    "text_secondary": "UI_BASELINE §4 次要文字",
    "text_placeholder": "UI_BASELINE §4 占位文字",
    "text_on_primary": "主色底上的文字色",
    "primary": "ui-stack 决策二 主色（深蓝，替代自动生成的默认深蓝）",
    "primary_hover": "派生自 primary 加深",
    "primary_pressed": "派生自 primary 再加深",
    "primary_disabled": "派生自 primary 淡化",
    "ring": "焦点环（与 primary 同值，单独留位便于改）",
    "danger": "UI_BASELINE §4 danger（计算错误）",
    "danger_tint": "派生自 danger 6% 淡染（单元格底色）",
    "warning": "UI_BASELINE §4 warning（舍入差 / 待确认）",
    "warning_tint": "派生自 warning 8% 淡染（单元格底色）",
    "success": "UI_BASELINE §4 success（一致 / 已闭环）",
    "success_tint": "派生自 success 7% 淡染（单元格底色）",
    "info": "UI_BASELINE §4 info（口径合法差异：差异但不是错）",
    "info_tint": "派生自 info 8% 淡染（单元格底色）",
    "neutral_tint": "派生自 bg_page 加深（不可判定格底色）",
    "overlay": "派生自 text_primary 45%（模态遮罩）",
}

TOKENS: Dict[str, Dict[str, str]] = {
    # --- 色 -------------------------------------------------------------
    "color": {
        "bg_page": "#F7F8F8",
        "bg_card": "#FFFFFF",
        "bg_subtle": "#FAFBFB",
        "bg_muted": "#EEF1F3",
        "bg_hover": "#F1F4F6",
        "bg_selected": "#E8F0FD",
        "border": "#E3E7EA",
        "border_strong": "#C9D1D8",
        "text_primary": "#1A1F24",
        "text_secondary": "#5B6670",
        "text_placeholder": "#98A2AC",
        "text_on_primary": "#FFFFFF",
        "primary": "#175CD3",
        "primary_hover": "#1249B0",
        "primary_pressed": "#0F3C91",
        "primary_disabled": "#A9C0E8",
        "ring": "#175CD3",
        "danger": "#B42318",
        "danger_tint": "#FDE7E4",
        "warning": "#B54708",
        "warning_tint": "#FDF0E3",
        "success": "#067647",
        "success_tint": "#E7F6EF",
        "info": "#175CD3",
        "info_tint": "#E8F0FD",
        "neutral_tint": "#F0F2F4",
        "overlay": "rgba(26, 31, 36, 0.45)",
    },
    # --- 字体 ------------------------------------------------------------
    # 中文系统字体栈，不联网加载（UI_BASELINE §2）；Windows 落到微软雅黑，
    # macOS 落到苹方。数值列另给等宽栈承载 tabular-nums。
    "font": {
        "family_sans": '"Microsoft YaHei", "PingFang SC", "Source Han Sans SC", '
                       '"Noto Sans CJK SC", "WenQuanYi Micro Hei", system-ui, sans-serif',
        "family_mono": '"Cascadia Mono", Consolas, "SF Mono", Menlo, ui-monospace, monospace',
        "size_2xs": "11px",
        "size_xs": "12px",
        "size_sm": "13px",
        "size_base": "14px",
        "size_lg": "16px",
        "size_xl": "20px",
        "size_2xl": "26px",
        "size_3xl": "32px",
        "weight_regular": "400",
        "weight_medium": "500",
        "weight_semibold": "600",
        "line_height_title": "1.25",
        "line_height_body": "1.5",
        "line_height_table": "1.35",
    },
    # --- 间距（8px 主栅格，4px 基数；UI_BASELINE §3）--------------------
    "space": {
        "1": "4px",
        "2": "8px",
        "3": "12px",
        "4": "16px",
        "5": "20px",
        "6": "24px",
        "8": "32px",
        "10": "40px",
    },
    # --- 圆角 ------------------------------------------------------------
    "radius": {
        "sm": "4px",
        "md": "6px",
        "lg": "8px",
        "pill": "999px",
    },
    # --- 动效（四档，只允许在三处使用；UI_BASELINE §6）------------------
    "motion": {
        "dur_1": "120ms",
        "dur_2": "180ms",
        "dur_3": "240ms",
        "dur_4": "320ms",
        "easing_enter": "cubic-bezier(.2,.8,.2,1)",
        "easing_exit": "cubic-bezier(.4,0,1,1)",
        "easing_move": "ease-in-out",
    },
    # --- 尺寸（控件几何、表格密度、布局骨架）----------------------------
    "size": {
        "hairline": "1px",
        "focus_ring": "2px",
        "control_height_sm": "28px",
        "control_height_md": "32px",
        "control_height_lg": "36px",
        "control_height_xl": "44px",
        "row_height_sm": "32px",
        "row_height_md": "36px",
        "row_height_clickable": "44px",
        "header_height": "40px",
        "icon_sm": "14px",
        "icon_md": "16px",
        "icon_lg": "20px",
        "checkbox": "16px",
        "progressbar_height": "16px",
        "scrollbar_thin": "10px",
        "scrollbar_handle_min": "24px",
        "sidebar_width": "240px",
        "drawer_width": "380px",
        "content_max_width": "1280px",
    },
    # --- 阴影（QSS 无 box-shadow，桌面侧以 hairline 分层；此处登记语义）--
    "shadow": {
        "sm": "0 1px 2px rgba(26, 31, 36, 0.05)",
        "md": "0 4px 6px rgba(26, 31, 36, 0.10)",
        "lg": "0 10px 15px rgba(26, 31, 36, 0.12)",
    },
}

#: 模板占位符：`{{color.primary}}` / `{{font.size_base}}` / `{{space.4}}`
PLACEHOLDER_RE = re.compile(r"\{\{\s*([A-Za-z0-9_]+)\.([A-Za-z0-9_]+)\s*\}\}")

#: 允许出现在 QSS / 源码里的裸值（UI_BASELINE 第一节例外条款）
ALLOWED_BARE = {"0", "1px", "100%"}


class UnknownTokenError(KeyError):
    """模板里出现令牌表以外的占位符。宁可启动失败，也不要静默填错色。"""


def flat_tokens() -> Dict[str, str]:
    """把嵌套令牌摊平成 ``section.key -> value``，供导出与自检使用。"""
    out: Dict[str, str] = {}
    for section, values in TOKENS.items():
        for key, value in values.items():
            out[f"{section}.{key}"] = value
    return out


def lookup(token: str) -> str:
    """按 ``section.key`` 取令牌值。"""
    if "." not in token:
        raise UnknownTokenError(token)
    section, key = token.split(".", 1)
    try:
        return TOKENS[section][key]
    except KeyError as exc:  # pragma: no cover - 由测试覆盖
        raise UnknownTokenError(token) from exc


def token_px(section: str, key: str) -> int:
    """把尺寸类令牌换算成整数像素。

    QSS 里尺寸写占位符，Python 侧要整数（``setFixedHeight`` 之类），
    这里做**唯一一处**换算，源码里就不必出现裸 ``NNpx``（令牌先行，见
    ``uis/UI_BASELINE.md`` 第一节）。
    """
    raw = lookup(f"{section}.{key}")
    return int(raw.removesuffix("px"))


def first_family(stack: str) -> str:
    """从 CSS 风格字体栈里取第一个可用字族名。

    ``QFont`` 只认单个字族名，不解析 ``font-family`` 列表；
    令牌里存的是完整栈，运行时取第一个即可（Windows → 微软雅黑，
    macOS → 苹方），其余字族由系统回退。
    """
    for part in stack.split(","):
        name = part.strip().strip('"').strip("'")
        if name:
            return name
    return "sans-serif"


def render_qss(template: str) -> str:
    """把模板里的 ``{{section.key}}`` 占位符替换成令牌值。

    出现未知占位符时抛 ``UnknownTokenError``，不保留原文。
    """
    def _sub(match: "re.Match[str]") -> str:
        return lookup(f"{match.group(1)}.{match.group(2)}")

    rendered = PLACEHOLDER_RE.sub(_sub, template)
    leftover = PLACEHOLDER_RE.search(rendered)
    if leftover:  # pragma: no cover - 防御性
        raise UnknownTokenError(leftover.group(0))
    return rendered


def resolve_template_path() -> Path:
    """定位项目根的 ``theme.qss`` 模板。

    查找顺序：环境变量 ``QC_METRIC_THEME_QSS`` → 包目录的上级（源码树项目根）
    → 包内同名文件。
    """
    env_path = os.environ.get("QC_METRIC_THEME_QSS")
    if env_path:
        return Path(env_path).expanduser().resolve()

    here = Path(__file__).resolve()
    candidates: Iterable[Path] = [parent / "theme.qss" for parent in here.parents]
    candidates = list(candidates) + [here.parent / "theme.qss"]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(
        "找不到 theme.qss 模板；请在项目根放置该文件，或设置 QC_METRIC_THEME_QSS 指向它"
    )


def load_template(path: "Path | None" = None) -> str:
    """读取 QSS 模板原文。"""
    template_path = Path(path) if path else resolve_template_path()
    return template_path.read_text(encoding="utf-8")


def build_stylesheet(template_path: "Path | None" = None) -> str:
    """读取模板并渲染为可直接交给 ``setStyleSheet`` 的字符串。"""
    return render_qss(load_template(template_path))


def apply_theme(app, template_path: "Path | None" = None) -> str:
    """把渲染后的样式装到 QApplication，并同步全局字体。

    只做浅色主题（偏离已在 docs/DESIGN.md 登记：月频 20–40 分钟核查会话 +
    托盘常驻，深色模式收益低而令牌翻倍成本高）。
    """
    from PySide6.QtGui import QFont  # 延迟导入：无 GUI 环境也能 import 本模块

    stylesheet = build_stylesheet(template_path)
    app.setStyleSheet(stylesheet)

    # 全局字体：字号用像素直接设置，避免不同 DPI 下点值换算的歧义；
    # 字体族取中文系统栈第一个可解析项（Windows → 微软雅黑，macOS → 苹方）。
    font = QFont()
    font.setFamilies(["Microsoft YaHei", "PingFang SC", "Source Han Sans SC", "Noto Sans CJK SC"])
    font.setPixelSize(int(TOKENS["font"]["size_base"].rstrip("px")))
    app.setFont(font)
    return stylesheet


def dump_snapshot(out_path: "Path | None" = None) -> Path:
    """把渲染后的 QSS 快照写到令牌层目录（供评审 / 审计 / 交付核对）。"""
    if out_path is None:
        here = Path(__file__).resolve()
        project_root = here.parents[2]
        out_path = project_root / "design-system" / "default" / "theme.qss"
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    header = (
        "/* 由 src/qc_metric_parity/theme.py 渲染生成的令牌快照 —— 请勿手改。\n"
        "   源模板：项目根 theme.qss（仅含双花括号占位符）。\n"
        "   改色请改 theme.py 的 TOKENS 字典。 */\n\n"
    )
    out_path.write_text(header + build_stylesheet(), encoding="utf-8")
    return out_path


def export_tokens_json(out_path: "Path | None" = None) -> Path:
    """把令牌导出为 W3C design-tokens 格式（供 design-system/default/tokens.json 对照）。"""
    if out_path is None:
        here = Path(__file__).resolve()
        out_path = here.parents[2] / "design-system" / "default" / "tokens.json"
    out_path = Path(out_path)
    tokens = flat_tokens()
    payload = {
        "$schema": "https://design-tokens.org/schema.json",
        "$description": "质控指标口径比对系统 · 设计令牌（唯一真源 src/qc_metric_parity/theme.py）",
        "color": {
            key.split(".", 1)[1]: {"$value": value, "$type": "color"}
            for key, value in tokens.items()
            if key.startswith("color.")
        },
        "font": {
            **{key.split(".", 1)[1]: {"$value": value, "$type": "fontSize"}
               for key, value in tokens.items() if key.startswith("font.size_")},
            **{key.split(".", 1)[1]: {"$value": value, "$type": "fontFamily"}
               for key, value in tokens.items() if key.startswith("font.family_")},
            **{key.split(".", 1)[1]: {"$value": value, "$type": "fontWeight"}
               for key, value in tokens.items() if key.startswith("font.weight_")},
            **{key.split(".", 1)[1]: {"$value": value, "$type": "number"}
               for key, value in tokens.items() if key.startswith("font.line_height_")},
        },
        "space": {
            key.split(".", 1)[1]: {"$value": value, "$type": "dimension"}
            for key, value in tokens.items()
            if key.startswith("space.")
        },
        "radius": {
            key.split(".", 1)[1]: {"$value": value, "$type": "dimension"}
            for key, value in tokens.items()
            if key.startswith("radius.")
        },
        "motion": {
            key.split(".", 1)[1]: {"$value": value, "$type": "duration"}
            for key, value in tokens.items()
            if key.startswith("motion.dur_")
        },
        "size": {
            key.split(".", 1)[1]: {"$value": value, "$type": "dimension"}
            for key, value in tokens.items()
            if key.startswith("size.")
        },
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return out_path


def main(argv: "list[str] | None" = None) -> int:
    parser = argparse.ArgumentParser(description="渲染并导出设计令牌")
    parser.add_argument("--dump", action="store_true", help="写出 design-system/default/theme.qss 快照")
    parser.add_argument("--tokens-json", action="store_true", help="写出 design-system/default/tokens.json")
    parser.add_argument("--print", dest="print_css", action="store_true", help="把渲染后的 QSS 打到标准输出")
    args = parser.parse_args(argv)

    if args.dump:
        print(dump_snapshot())
    if args.tokens_json:
        print(export_tokens_json())
    if args.print_css:
        sys.stdout.write(build_stylesheet())
    if not (args.dump or args.tokens_json or args.print_css):
        parser.print_help()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
