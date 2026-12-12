"""Lucide 离线 SVG 图标加载与着色。

图标随包分发在 ``assets/icons/``（Lucide，ISC 许可），**禁止 emoji 当图标**
（`uis/UI_BASELINE.md` §8；机检 ``scripts/check_tokens.py`` 会扫 emoji）。

着色方式：SVG 里描边是单一颜色，运行时用 ``CompositionMode_SourceIn``
整体着色一次，**色值只从令牌表取**（`theme.TOKENS["color"]`），
因此换主题不需要换图标资源。
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from ..theme import TOKENS, token_px

__all__ = ["ICON_DIR", "icon", "icon_names", "clear_cache"]

ICON_DIR = Path(__file__).resolve().parent.parent / "assets" / "icons"


@lru_cache(maxsize=64)
def _svg_bytes(name: str) -> bytes:
    path = ICON_DIR / f"{name}.svg"
    if not path.is_file():
        raise FileNotFoundError(f"缺少图标 {name}.svg（应在 {ICON_DIR}）")
    return path.read_bytes()


@lru_cache(maxsize=256)
def _pixmap(name: str, size: int, color: str) -> QPixmap:
    """渲染一个图标位图，并把描边整体染成 ``color``。"""
    renderer = QSvgRenderer(QByteArray(_svg_bytes(name)))
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)

    painter = QPainter(image)
    renderer.render(painter)
    painter.end()

    tint = QPainter(image)
    tint.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    tint.fillRect(image.rect(), QColor(color))
    tint.end()
    return QPixmap.fromImage(image)


def icon(name: str, color_key: str = "text_secondary", size_key: str = "icon_md") -> QIcon:
    """按令牌色返回一个图标。

    参数
    ----
    name      图标名（对应 ``assets/icons/<name>.svg``）
    color_key 令牌里的色名（``text_secondary`` / ``primary`` / ``danger`` …）
    size_key  令牌里的尺寸名（``icon_sm`` / ``icon_md`` / ``icon_lg``）
    """
    color = TOKENS["color"].get(color_key, TOKENS["color"]["text_secondary"])
    size = token_px("size", size_key)
    return QIcon(_pixmap(name, size, color))


def icon_names() -> list[str]:
    """列出随包分发的图标名（供自检脚本核对完整性）。"""
    return sorted(path.stem for path in ICON_DIR.glob("*.svg"))


def clear_cache() -> None:
    """清空图标缓存（改色后重新着色）。"""
    _pixmap.cache_clear()
