#!/usr/bin/env python3
"""界面骨架渲染采集脚本（真实运行截图，不是设计稿）。

用 ``QWidget.grab()`` 把**真实运行中的窗口**抓成 PNG：主屏满数据、空态、错态、
加载态各一张。截图来自真实渲染（同样的 `theme.qss` 令牌、同样的表格模型），
不是示意图。

用法::

    python3 scripts/capture_skeleton.py --out out/ui-skeleton
    python3 scripts/capture_skeleton.py --out out/ui-skeleton --state empty

无图形会话时自动走 offscreen 平台，保证在任何机器上都能出图。
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

# 无图形会话也要能出图（离屏渲染）
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from qc_metric_parity.app.main_window import build_window  # noqa: E402

STATES = ("main", "empty", "error", "loading")


def _apply_state(window, state: str) -> None:
    if state == "empty":
        window.show_empty("no_material")
    elif state == "error":
        window.show_error("E_INPUT_ENCODING")
    elif state == "loading":
        window.show_loading("compare")
    else:
        window._show_matrix()  # noqa: SLF001 - 采集脚本内部回退到矩阵


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="采集界面骨架的真实渲染截图")
    parser.add_argument("--out", default="out/ui-skeleton", help="输出目录")
    parser.add_argument("--state", default="main", choices=STATES, help="要采集的状态")
    parser.add_argument("--width", type=int, default=1440, help="窗口宽")
    parser.add_argument("--height", type=int, default=900, help="窗口高")
    args = parser.parse_args(argv)

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    app, window = build_window()
    window.resize(args.width, args.height)
    window.show()
    app.processEvents()
    _apply_state(window, args.state)
    app.processEvents()

    path = out_dir / f"skeleton-{args.state}.png"
    pixmap = window.grab()
    pixmap.save(str(path), "PNG")
    print(f"已保存：{path}（{pixmap.width()}x{pixmap.height()}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
