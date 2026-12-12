"""写法归一：几十种写法变体 → 7 维固定标签集。

口径说明里同一件事有很多种写法（「诊断选择依据」「主要诊断选择依据」「诊断选取原则」），
但产品内部只认 7 个封闭标签。归一是**规则层**的活，不交给模型 ——
模型只负责「句式完全不封闭」的那部分。

映射表外置为带版本号的数据文件（``label_variants.v1.json``），代码内不出现字典常量，
便于按上级口径文件的换版单独更新。

未识别的写法**不猜**：归入「未识别」并计数，由人工在确认环节补选。
"""

from __future__ import annotations

import json
from pathlib import Path

DEFAULT_MAPPING_PATH = Path(__file__).with_name("label_variants.v1.json")

UNKNOWN_LABEL = "未识别"


class LabelNormalizer:
    """把自由写法归一到 7 维固定标签集。"""

    def __init__(self, mapping: dict[str, list[str]], version: str = "unknown") -> None:
        self._mapping = {key: list(values) for key, values in mapping.items()}
        self.version = version
        self.unmatched_count = 0
        # 预先把变体摊平成「变体 → 维度键」，同名变体按最长优先
        self._flat: list[tuple[str, str]] = []
        for key, variants in self._mapping.items():
            for variant in variants:
                self._flat.append((variant, key))
        self._flat.sort(key=lambda item: len(item[0]), reverse=True)

    @classmethod
    def load(cls, path: str | Path | None = None) -> "LabelNormalizer":
        mapping_path = Path(path) if path else DEFAULT_MAPPING_PATH
        raw = json.loads(mapping_path.read_text(encoding="utf-8"))
        return cls(raw.get("dimensions", {}), version=raw.get("version", "unknown"))

    def normalize(self, text: str) -> str | None:
        """归一一个写法，返回维度键；识别不了返回 ``None``。"""
        if not text:
            return None
        candidate = text.strip()
        for variant, key in self._flat:
            if candidate == variant:
                return key
        for variant, key in self._flat:
            if variant in candidate:
                return key
        self.unmatched_count += 1
        return None

    def normalize_or_unknown(self, text: str) -> str:
        key = self.normalize(text)
        return key if key is not None else UNKNOWN_LABEL

    @property
    def known_dimensions(self) -> list[str]:
        return sorted(self._mapping)
