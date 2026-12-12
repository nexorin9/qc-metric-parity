"""程序入口：``python -m qc_metric_parity <子命令>``。

无参数时打印用法；有子命令时交给 CLI 分发。
"""

from __future__ import annotations

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
