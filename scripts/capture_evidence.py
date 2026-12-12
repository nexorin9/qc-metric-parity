#!/usr/bin/env python3
"""采集发布证据：四张 UI 状态截图 + 一张真实导出片段截图。

所有图片都来自**真实运行**：
- UI 截图用 ``QWidget.grab()`` 抓真实渲染的桌面窗口（走与 ``gui`` 子命令相同的建窗路径）；
- 导出片段直接读 ``out/diff-matrix.csv``（最小竖切命令的产物）后渲染成图，
  不是手工拼的示意表格。

用法::

    python3 scripts/capture_skeleton.py --out docs/screenshots --state main
    python3 scripts/capture_skeleton.py --out docs/screenshots --state empty
    python3 scripts/capture_skeleton.py --out docs/screenshots --state error
    python3 scripts/capture_skeleton.py --out docs/screenshots --state loading
    python3 scripts/capture_evidence.py --out docs/screenshots --csv out/diff-matrix.csv
"""

from __future__ import annotations

import argparse
import csv
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QFont  # noqa: E402
from PySide6.QtWidgets import QApplication, QPlainTextEdit  # noqa: E402

#: 从导出矩阵里挑的列（指标 / 口径版本 / 科室 / 维度 / 分类 / 归因偏移 / 依据）
_EVIDENCE_COLUMNS = (0, 2, 4, 5, 12, 17, 18)


def render_export_evidence(csv_path: Path, out_path: Path, *, max_rows: int = 5) -> Path:
    """把真实导出的差异矩阵前几行渲染成 PNG。"""
    if not csv_path.is_file():
        raise SystemExit(
            f"找不到导出产物 {csv_path}；请先跑最小竖切命令生成 out/diff-matrix.csv"
        )
    rows = list(csv.reader(csv_path.open(encoding="utf-8-sig")))
    if not rows:
        raise SystemExit(f"导出产物为空：{csv_path}")

    header = rows[0]
    lines = [
        "真实导出的差异矩阵片段（UTF-8 BOM，Excel 双击不乱码）",
        "",
        " | ".join(_cell(header, index) for index in _EVIDENCE_COLUMNS),
    ]
    for row in rows[1 : max_rows + 1]:
        lines.append(" | ".join(_cell(row, index) for index in _EVIDENCE_COLUMNS))

    app = QApplication.instance() or QApplication([])
    editor = QPlainTextEdit()
    editor.setPlainText("\n".join(lines))
    editor.setReadOnly(True)
    editor.resize(1120, 300)
    editor.document().setDefaultFont(QFont("Menlo", 11))
    editor.setStyleSheet(
        "QPlainTextEdit{background:#FFFFFF;color:#1A1A1A;"
        "border:1px solid #D0D5DD;padding:12px;}"
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    pixmap = editor.grab()
    if not pixmap.save(str(out_path), "PNG"):
        raise SystemExit(f"导出证据截图落盘失败：{out_path}")
    print(f"已保存：{out_path}（{pixmap.width()}x{pixmap.height()}）")
    return out_path


def _cell(row: list[str], index: int) -> str:
    return row[index][:22] if index < len(row) else ""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="采集真实导出的差异矩阵片段证据")
    parser.add_argument("--out", default="docs/screenshots/export-evidence.png")
    parser.add_argument("--csv", default="out/diff-matrix.csv")
    args = parser.parse_args(argv)
    render_export_evidence(Path(args.csv), Path(args.out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
