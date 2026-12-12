"""命令行入口。

子命令族与包入口形态保持一致：``python -m qc_metric_parity <子命令>``。

* 无子命令 —— 启动桌面主窗口（本产品的交付形态是常驻窗口，不是跑一次就退的脚本）
* ``slice`` —— 最小竖切：一条指标定义按两套口径各跑一遍，逐格对拍后落盘差异矩阵
* ``gui``   —— 显式启动桌面主窗口（与无子命令同一入口）

凭据一律从环境变量读，命令行只传材料路径，不传口令。
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from .common.errors import QcMetricParityError
from .pipeline import run_slice

PROGRAM = "qc-metric-parity"

#: 无图形会话时不要硬起窗口（避免无界面环境下进程卡住或直接崩）
_HEADLESS_PLATFORMS = {"offscreen", "minimal", "vnc"}


def _gui_available() -> bool:
    """判断当前会话能不能起图形界面。

    ``QT_QPA_PLATFORM`` 已被显式指定时以它为准（``offscreen`` 也能正常渲染，
    只是不显示在屏幕上）；否则 Linux 上要求有显示服务，macOS / Windows 默认可用。
    """
    platform = os.environ.get("QT_QPA_PLATFORM", "").strip().lower()
    if platform:
        return platform not in _HEADLESS_PLATFORMS
    if sys.platform.startswith("linux") and not (
        os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
    ):
        return False
    return True


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=PROGRAM,
        description="质控指标口径比对系统 —— 一条指标定义按两套口径各跑一遍，逐格比出差异与依据",
    )
    subparsers = parser.add_subparsers(dest="command")

    slice_parser = subparsers.add_parser(
        "slice",
        help="最小竖切：两套口径各跑一遍 → 逐格差异 → 落盘差异矩阵",
    )
    slice_parser.add_argument("--metric", required=True, help="指标骨架 .sql 路径（同名 .json 放口径向量）")
    slice_parser.add_argument("--caliber-note", required=True, help="口径说明文档路径（txt）")
    slice_parser.add_argument("--platform-values", required=True, help="平台公布值快照路径（csv/xlsx）")
    slice_parser.add_argument("--out", default="out/", help="产物输出目录（默认 out/）")
    slice_parser.add_argument(
        "--arena-dir",
        default=None,
        help="本机靶场样例目录（默认取指标骨架所在目录，需含 encounters.csv / diagnoses.csv）",
    )

    gui_parser = subparsers.add_parser("gui", help="启动桌面主窗口（本产品的常驻形态）")
    gui_parser.add_argument(
        "--screenshot",
        default=None,
        help="只渲染一帧窗口并落盘后退出（无界面环境的自检通道，不进事件循环）",
    )
    return parser


def _run_gui() -> int:
    """启动桌面主窗口。"""
    if not _gui_available():
        print("当前会话没有图形界面，桌面主窗口起不来。", file=sys.stderr)
        print(
            "在有桌面的院内办公机上直接运行即可；无界面环境请改用 `slice` 子命令跑最小竖切。",
            file=sys.stderr,
        )
        return 2
    from .app.main_window import run_gui

    return run_gui()


def _capture_gui(path: str) -> int:
    """真起一次窗口、渲染一帧、落盘后退出（自检通道，不进事件循环）。

    走的是与 ``run_gui`` 完全相同的建窗路径，因此能证明桌面壳真的起得来。
    """
    from .app.main_window import build_window

    app, window = build_window()
    window.show()
    app.processEvents()
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    pixmap = window.grab()
    if not pixmap.save(str(out_path), "PNG"):
        print(f"窗口截图落盘失败：{out_path}", file=sys.stderr)
        return 2
    print(f"桌面主窗口已启动并渲染一帧：{out_path}（{pixmap.width()}x{pixmap.height()}）")
    return 0


def _run_slice(args: argparse.Namespace) -> int:
    result = run_slice(
        metric_path=args.metric,
        caliber_note_path=args.caliber_note,
        platform_values_path=args.platform_values,
        out_dir=args.out,
        arena_dir=args.arena_dir,
    )

    print(f"差异矩阵已生成：{result.csv_path}")
    print(
        f"共 {result.total_cells} 格；"
        f"公布值快照编码 {result.encoding}；列名行第 {result.header_row + 1} 行；"
        f"脏行 {result.snapshot.dirty_row_count} 条；"
        f"未识别列 {len(result.snapshot.unmapped_columns)} 个；"
        f"口径消融执行 {result.ablation_runs} 次"
    )
    print("按分类统计：" + "，".join(f"{name} {count} 格" for name, count in result.summary.items()))

    quoted = [row for row in result.rows if row.attribution.matched]
    if quoted:
        print(f"带口径原句的归因 {len(quoted)} 条，示例：")
        row = quoted[0]
        print(f"  {row.dept} · {row.dimension_label} → {row.verdict.classification}")
        print(f"  依据：{row.attribution.quote}")
        print(f"  偏移：{row.attribution.offset}")
    else:
        print("本次未产出带口径原句的归因（检查口径说明是否覆盖了差异涉及的维度）")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command is None:
        if _gui_available():
            return _run_gui()
        parser.print_help()
        return 0
    if args.command == "gui":
        if getattr(args, "screenshot", None):
            return _capture_gui(args.screenshot)
        return _run_gui()
    if args.command == "slice":
        try:
            return _run_slice(args)
        except QcMetricParityError as exc:
            print(f"对拍失败：{exc}", file=sys.stderr)
            return 2
        except FileNotFoundError as exc:
            print(f"对拍失败：找不到材料 {exc.filename}", file=sys.stderr)
            return 2

    parser.print_help()
    return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
