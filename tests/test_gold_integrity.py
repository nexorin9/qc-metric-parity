"""金标准防自证循环守卫（T20）。

生成器只能写 ``tests/stress/``；``scripts/`` 与 ``tests/stress/`` 中的生成器脚本
不得以任何形式引用金标准文件名，更不得写入夹具。评测脚本 ``eval_attribution.py``
是只读白名单，允许读取金标准，但同样不得写入。

同时校验夹具规模与引句逐字命中性：每条正样本的 quote 必须在
``tests/samples/caliber_note.txt`` 的 offset 处逐字切片相等。
"""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GOLD_DIR = ROOT / "tests" / "gold"
JUDGEMENT_FILE = GOLD_DIR / "case_judgement.jsonl"
ATTRIBUTION_FILE = GOLD_DIR / "case_attribution.jsonl"
NOTE_FILE = ROOT / "tests" / "samples" / "caliber_note.txt"
SCAN_DIRS = (ROOT / "scripts", ROOT / "tests" / "stress")
READER_ALLOWLIST = {"eval_attribution.py"}
GOLD_FILENAMES = ("case_judgement.jsonl", "case_attribution.jsonl")

WRITE_NAMES = {
    "open",
    "write",
    "writelines",
    "write_text",
    "write_bytes",
    "dump",
    "dumps",
    "writerow",
    "writerows",
    "copy",
    "copy2",
    "copyfile",
    "move",
    "rename",
    "replace",
    "unlink",
    "rmtree",
    "mkdir",
    "touch",
}


def _python_files() -> list[Path]:
    """列出受检目录中的全部 Python 脚本（按路径排序，结果可复现）。"""
    files: list[Path] = []
    for directory in SCAN_DIRS:
        if directory.is_dir():
            files.extend(sorted(directory.rglob("*.py")))
    return files


def _gold_symbols(tree: ast.Module, source: str) -> set[str]:
    """找出被赋值为「金标准路径」的本地变量名，用于识别间接写入。"""
    symbols: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        segment = ast.get_source_segment(source, node.value) or ""
        if not any(name in segment for name in GOLD_FILENAMES):
            continue
        for target in node.targets:
            if isinstance(target, ast.Name):
                symbols.add(target.id)
    return symbols


def _write_violations(path: Path) -> list[str]:
    """静态检测「写入金标准」的调用点（含变量间接引用）。"""
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(path))
    symbols = _gold_symbols(tree, source)
    violations: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if isinstance(node.func, ast.Name):
            callee = node.func.id
            receiver = None
        elif isinstance(node.func, ast.Attribute):
            callee = node.func.attr
            receiver = node.func.value
        else:
            continue
        if callee not in WRITE_NAMES:
            continue
        literal_hit = any(
            isinstance(arg, ast.Constant)
            and isinstance(arg.value, str)
            and any(name in arg.value for name in GOLD_FILENAMES)
            for arg in node.args
        )
        symbol_hit = (
            isinstance(receiver, ast.Name) and receiver.id in symbols
        )
        if literal_hit or symbol_hit:
            violations.append(f"{path.relative_to(ROOT)}:{node.lineno} {callee}()")
    return violations


def _code_string_constants(tree: ast.Module) -> list[str]:
    """取代码中真正参与执行的字符串常量，排除注释与文档字符串。

    ``tests/stress/generator.py`` 的文档字符串会提到金标准文件名以声明
    「不得用于准确率」，那是禁令而非引用，不应判为自证循环。
    """
    docstring_ids: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if not node.body:
            continue
        first = node.body[0]
        if (
            isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)
        ):
            docstring_ids.add(id(first.value))
    values: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if id(node) not in docstring_ids:
                values.append(node.value)
    return values


def test_generators_never_reference_gold_filenames() -> None:
    """除只读评测脚本外，生成器代码不得引用金标准文件名。"""
    offenders: list[str] = []
    for path in _python_files():
        if path.name in READER_ALLOWLIST:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for value in _code_string_constants(tree):
            for name in GOLD_FILENAMES:
                if name in value:
                    offenders.append(f"{path.relative_to(ROOT)} → {name}")
    assert not offenders, (
        "生成器脚本引用了人工金标准，存在自证循环风险：" + "、".join(offenders)
    )


def test_no_script_writes_gold_fixtures() -> None:
    """所有脚本（含只读评测脚本）中都不得出现对金标准的写入调用。"""
    violations: list[str] = []
    for path in _python_files():
        violations.extend(_write_violations(path))
    assert not violations, "检测到金标准写入调用：" + "、".join(violations)


def _load_jsonl(path: Path) -> list[dict[str, object]]:
    """逐行读取 jsonl，空行忽略。"""
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def test_gold_case_counts_and_negative_rates() -> None:
    """判定 ≥50 例且负样本 ≥25；归因 ≥50 例且负样本 ≥25。"""
    judgement = _load_jsonl(JUDGEMENT_FILE)
    attribution = _load_jsonl(ATTRIBUTION_FILE)
    judgement_negatives = sum(1 for case in judgement if case.get("is_negative"))
    attribution_negatives = sum(1 for case in attribution if case.get("is_negative"))
    assert len(judgement) >= 50, f"判定夹具仅 {len(judgement)} 例"
    assert judgement_negatives >= 25, f"判定负样本仅 {judgement_negatives} 例"
    assert len(attribution) >= 50, f"归因夹具仅 {len(attribution)} 例"
    assert attribution_negatives >= 25, f"归因负样本仅 {attribution_negatives} 例"


def test_positive_attribution_quotes_are_verbatim_at_offset() -> None:
    """正样本的引句必须在口径说明原文 offset 处逐字切片相等。"""
    note = NOTE_FILE.read_text(encoding="utf-8")
    positives = [
        case
        for case in _load_jsonl(ATTRIBUTION_FILE)
        if not case.get("is_negative")
    ]
    assert positives, "归因夹具没有正样本"
    broken: list[str] = []
    for case in positives:
        quote = str(case["quote"])
        offset = int(case["offset"])
        if offset < 0 or offset + len(quote) > len(note) or note[offset : offset + len(quote)] != quote:
            broken.append(str(case["case_id"]))
    assert not broken, f"正样本引句未在 offset 处逐字命中：{broken}"


def test_gold_readme_documents_review_and_hit_conditions() -> None:
    """README 必须写明双岗位标注、仲裁、三项命中条件与评测公式。"""
    readme = (GOLD_DIR / "README.md").read_text(encoding="utf-8")
    required = (
        "质控岗",
        "信息科数据岗",
        "仲裁",
        "2026-11-18",
        "逐字",
        "偏移",
        "维度一致",
        "precision",
        "recall",
        "拒判率",
    )
    missing = [term for term in required if term not in readme]
    assert not missing, f"tests/gold/README.md 缺少说明项：{missing}"


def test_synthetic_dataset_passes_validator() -> None:
    """T18 合成数据集须通过 schema / 非空率 / 外键 / 规模校验。"""
    scripts = ROOT / "scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    from validate_dataset import validate_dataset  # 局部导入，避免测试收集期副作用

    report = validate_dataset()
    assert report.passed, report.errors
    assert report.encounters >= 2000
    assert report.departments >= 20
    assert report.avg_diagnoses >= 2.0


def test_synthetic_generator_is_byte_deterministic(tmp_path: Path) -> None:
    """T18 同种子两次生成须逐字节一致（校验和相等）。"""
    scripts = ROOT / "scripts"
    if str(scripts) not in sys.path:
        sys.path.insert(0, str(scripts))
    from fetch_dataset import checksum, generate_synthetic

    first, second = tmp_path / "first", tmp_path / "second"
    generate_synthetic(7, first)
    generate_synthetic(7, second)
    assert checksum(first) == checksum(second)
