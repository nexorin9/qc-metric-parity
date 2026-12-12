"""pytest 全局配置：把 ``src/`` 挂到 import 路径上。

项目采用 src 布局（``src/qc_metric_parity``），测试不依赖「已 pip install」，
在干净克隆里直接 ``python -m pytest`` 就能跑。
"""

from __future__ import annotations

import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
