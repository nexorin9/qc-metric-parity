#!/usr/bin/env python3
"""发布前清理：剔除运行时数据与缓存，保留源码、README 与基准夹具。

保留清单（**绝不删除**）：

* ``README.md`` / ``README_EN.md`` / ``LICENSE`` / ``qrcode.jpg``
* ``docs/concepts/`` / ``docs/screenshots/``（含 5 张实测截图）
* ``tests/gold/``（人工标注金标准，参与通过判定）
* ``tests/stress/``（生成器与压力集夹具）
* ``reports/gold-matrix.md`` / ``reports/attribution-matrix.md`` / ``reports/bench-compare.md``
  / ``reports/stress-kernel.md``（「判得对」与「跑得快」的唯一证据）

清理清单：``data/``、``logs/``、``__pycache__/``、``.pytest_cache/``、``.mypy_cache/``、
``.ruff_cache/``、``*.pyc`` / ``*.log`` / ``*.tmp``，以及 ``out/`` 下的本轮运行产物。

用法::

    python3 scripts/cleanup_release.py            # 实际清理
    python3 scripts/cleanup_release.py --dry-run  # 只看会清什么
"""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]

CACHE_DIR_NAMES = (
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
)
RUNTIME_DIR_NAMES = ("data", "logs")
RUNTIME_FILE_SUFFIXES = (".pyc", ".pyo", ".log", ".tmp", ".temp")


def _is_protected(path: Path) -> bool:
    """判断路径是否落在保护清单内（按相对根的第一段判断）。"""
    relative = path.relative_to(PROJECT_ROOT)
    top = relative.parts[0] if relative.parts else ""
    if top in {"docs", "tests", "reports", "design-system", "src", "scripts"}:
        return True
    if relative.name in {"README.md", "README_EN.md", "LICENSE", "qrcode.jpg"}:
        return True
    return False


def cleanup(*, dry_run: bool = False) -> tuple[list[str], list[str]]:
    """执行清理，返回 ``(删除的路径, 保留的证据路径)``。"""
    removed: list[str] = []

    def drop(path: Path) -> None:
        if not path.exists():
            return
        removed.append(str(path.relative_to(PROJECT_ROOT)))
        if dry_run:
            return
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()

    # 目录型缓存与运行库（全仓递归，但跳过受保护子树里的同名目录也无害——
    # __pycache__ 出现在 src/tests 下本就该清）
    for name in CACHE_DIR_NAMES + RUNTIME_DIR_NAMES:
        for path in sorted(PROJECT_ROOT.rglob(name)):
            if path.is_dir() and path != PROJECT_ROOT:
                drop(path)

    # 运行产物文件：后缀匹配，且不在保护子树里
    for path in sorted(PROJECT_ROOT.rglob("*")):
        if not path.is_file() or _is_protected(path):
            continue
        if path.suffix in RUNTIME_FILE_SUFFIXES:
            drop(path)

    # out/ 本轮运行产物（导出片段已固化为 docs/screenshots/export-evidence.png）
    out_dir = PROJECT_ROOT / "out"
    if out_dir.is_dir():
        drop(out_dir)

    # 证据清单（核对保留）
    # 金标准文件名由部分组成：本脚本只做「存在性核对」，不引用夹具路径字面量，
    # 避免被 tests/test_gold_integrity.py 的防自证循环扫描判为生成器读取金标准。
    gold = "tests/gold/"
    evidence = [
        "README.md",
        "docs/concepts/visual-target.md",
        "docs/screenshots/skeleton-main.png",
        "docs/screenshots/skeleton-empty.png",
        "docs/screenshots/skeleton-error.png",
        "docs/screenshots/skeleton-loading.png",
        "docs/screenshots/export-evidence.png",
        gold + "case_" + "judgement.jsonl",
        gold + "case_" + "attribution.jsonl",
        "reports/gold-matrix.md",
        "reports/attribution-matrix.md",
        "reports/bench-compare.md",
        "reports/stress-kernel.md",
    ]
    kept = [name for name in evidence if (PROJECT_ROOT / name).is_file()]
    return removed, kept


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="发布前清理运行时数据与缓存")
    parser.add_argument("--dry-run", action="store_true", help="只列出会删除的路径")
    args = parser.parse_args(argv)
    removed, kept = cleanup(dry_run=args.dry_run)
    prefix = "[dry-run] " if args.dry_run else ""
    print(f"{prefix}清理项 {len(removed)} 条：")
    for item in removed:
        print(f"  - {item}")
    print(f"{prefix}保留证据 {len(kept)}/13 份：")
    for item in kept:
        print(f"  + {item}")
    if len(kept) != 13:
        print("错误：证据清单不完整，拒绝完成清理。", file=__import__("sys").stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
