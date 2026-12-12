"""T25：静态扫描断言写法映射内容不在源码字面量中。"""

from __future__ import annotations

import ast
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT / "src" / "qc_metric_parity" / "ingest"
MAPPING_PATH = SRC_DIR / "label_variants.v1.json"
NORMALIZER_PATH = SRC_DIR / "label_normalizer.py"


def test_mapping_variants_are_not_source_literals() -> None:
    mapping = json.loads(MAPPING_PATH.read_text(encoding="utf-8"))
    variants = {variant for values in mapping["dimensions"].values() for variant in values}
    assert len(variants) > 20

    source = NORMALIZER_PATH.read_text(encoding="utf-8")
    tree = ast.parse(source)
    literals: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            literals.add(node.value)
        elif isinstance(node, (ast.Dict, ast.List, ast.Tuple)):
            continue

    dict_literals: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            for child in ast.walk(node):
                if isinstance(child, ast.Constant) and isinstance(child.value, str):
                    dict_literals.add(child.value)

    assert {variant for variant in variants if variant in literals} == set()
    assert {variant for variant in variants if variant in dict_literals} == set()


def test_mapping_is_loaded_from_versioned_data_file() -> None:
    source = NORMALIZER_PATH.read_text(encoding="utf-8")
    tree = ast.parse(source)
    has_json_load = any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "loads"
        for node in ast.walk(tree)
    )
    assert has_json_load
    assert MAPPING_PATH.exists()
    assert json.loads(MAPPING_PATH.read_text(encoding="utf-8"))["version"] == "v1"
