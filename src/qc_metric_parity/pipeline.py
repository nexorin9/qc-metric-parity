"""竖切主路径：一条指标定义 → 两套口径各跑一遍 → 逐格差异 → 带口径原句的差异矩阵。

调用链（与源产品的「包入口 + 子命令」形态同构）::

    python -m qc_metric_parity slice --metric ... --caliber-note ... --platform-values ... --out ...

数据流::

    指标骨架(SQL) + 口径向量  ─┐
    口径说明(txt)             ─┼→ 渲染两套口径 SQL → 本机靶场各跑一遍 ─┐
    平台公布值快照(csv)       ─┘                                     ├→ 六步对拍 → 差异矩阵(csv)
    口径消融（定位归因维度）    ─────────────────────────────────────┘

**关键顺序**：先算清楚「差在哪一格、差多少」，再判「这是口径差还是算错」，
最后才去找依据原句。反过来做（先找依据再找差异）会把「合法差异」讲成「有问题」。
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

import pandas as pd

from .adapters.base import MetricCellRow
from .adapters.duckdb_arena import DuckdbArena
from .adapters.file_drop import PlatformSnapshot, read_platform_values
from .caliber.definition import MetricDefinition, load_definition, render_sql
from .caliber.dimensions import differing_dimensions, round_digits_of
from .classify.attribution import AttributionEvidence, build_evidence
from .classify.classifier import Verdict, classify_cell
from .engine.align import STATUS_PAIRED, align
from .engine.canon import canonicalize, decimals_for
from .engine.cellwise import compare_cell, rounding_tolerance
from .engine.column_kinds import classify_columns
from .engine.diff_matrix import DiffRow, summarize, write_matrix_csv
from .engine.keys import STATUS_AMBIGUOUS, STATUS_MISSING, KeyIndex
from .ingest.label_normalizer import LabelNormalizer
from .ingest.sectioner import split_sections

HOSPITAL_SIDE = "院方口径"
PLATFORM_SIDE = "平台口径"
PUBLISHED_SIDE = "平台公布值"

# 消融搜索的最大维度组合数（够覆盖「分子 + 排除规则」这类常见组合）
MAX_ABLATION_COMBO = 3


@dataclass
class SliceResult:
    """一次竖切的结果。"""

    rows: list[DiffRow]
    csv_path: Path
    summary: dict[str, int]
    snapshot: PlatformSnapshot
    encoding: str
    header_row: int
    ablation_runs: int
    column_kinds: dict[str, str]

    @property
    def total_cells(self) -> int:
        return len(self.rows)


def pick_vectors(definition: MetricDefinition) -> tuple[str, str]:
    """挑出院方口径与平台口径两套向量。

    按命名约定优先（「院方」/「医院」/「hospital」为院方侧，
    「平台」/「platform」为平台侧），识别不出时按声明顺序取前两套。
    """
    names = list(definition.caliber_vectors)
    hospital = next(
        (name for name in names if any(tag in name.lower() for tag in ("院方", "医院", "hospital"))),
        None,
    )
    platform = next(
        (name for name in names if any(tag in name.lower() for tag in ("平台", "上级", "platform"))),
        None,
    )
    if hospital is None or platform is None or hospital == platform:
        if len(names) < 2:
            raise ValueError("指标元数据至少需要两套口径取值向量")
        hospital = hospital or names[0]
        platform = platform or names[1]
    return hospital, platform


def _frame_to_rows(
    frame: pd.DataFrame,
    definition: MetricDefinition,
    caliber_version: str,
    source_side: str,
    dimensions: Iterable[str],
) -> list[MetricCellRow]:
    """把靶场结果表转成统一内部结构行。"""
    rows: list[MetricCellRow] = []
    if frame.empty:
        return rows
    dept_column = "dept_name" if "dept_name" in frame.columns else frame.columns[0]
    for _, frame_row in frame.iterrows():
        dept = str(frame_row[dept_column])
        for dimension in dimensions:
            value = frame_row[dimension] if dimension in frame.columns else None
            rows.append(
                MetricCellRow(
                    metric_code=definition.metric_code,
                    caliber_version=caliber_version,
                    period=definition.period,
                    dept=dept,
                    dimension=dimension,
                    value=None if value is None else float(value),
                    source_side=source_side,
                )
            )
    return rows


def _snapshot_to_rows(
    snapshot: PlatformSnapshot,
    definition: MetricDefinition,
    dimensions: Sequence[str],
) -> list[MetricCellRow]:
    """把平台公布值快照转成统一内部结构行。"""
    rows: list[MetricCellRow] = []
    for record in snapshot.records:
        for dimension in dimensions:
            rows.append(
                MetricCellRow(
                    metric_code=record.metric_code,
                    caliber_version=definition.platform_caliber_version,
                    period=record.period,
                    dept=record.dept,
                    dimension=dimension,
                    value=record.values.get(dimension),
                    source_side=PUBLISHED_SIDE,
                )
            )
    return rows


def _canonicalize_rows(
    rows: Sequence[MetricCellRow], kinds: dict[str, str], decimals: int
) -> list[MetricCellRow]:
    """按联合分类与口径精度规范化一侧的取值。"""
    canonical: list[MetricCellRow] = []
    for row in rows:
        canonical.append(
            MetricCellRow(
                metric_code=row.metric_code,
                caliber_version=row.caliber_version,
                period=row.period,
                dept=row.dept,
                dimension=row.dimension,
                value=canonicalize(row.value, kinds.get(row.dimension, "str"), decimals),
                source_side=row.source_side,
            )
        )
    return canonical


class _Ablation:
    """口径消融：把院方口径里若干维度换成平台口径取值后重跑，取该格的值。"""

    def __init__(
        self,
        arena: DuckdbArena,
        definition: MetricDefinition,
        hospital_vector: dict[str, str],
        platform_vector: dict[str, str],
    ) -> None:
        self._arena = arena
        self._definition = definition
        self._hospital_vector = hospital_vector
        self._platform_vector = platform_vector
        self._cache: dict[frozenset[str], pd.DataFrame] = {}
        self.runs = 0

    def value(self, dims: tuple[str, ...], dept: str, dimension: str) -> float | None:
        frame = self._frame(dims)
        if frame is None or frame.empty:
            return None
        if "dept_name" not in frame.columns or dimension not in frame.columns:
            return None
        matched = frame[frame["dept_name"] == dept]
        if matched.empty:
            return None
        value = matched.iloc[0][dimension]
        return None if value is None else float(value)

    def _frame(self, dims: tuple[str, ...]) -> pd.DataFrame | None:
        cache_key = frozenset(dims)
        if cache_key in self._cache:
            return self._cache[cache_key]
        vector = dict(self._hospital_vector)
        for key in dims:
            vector[key] = self._platform_vector[key]
        sql = render_sql(
            self._definition.sql_text,
            vector,
            self._definition.metric_fields,
            context="消融口径向量",
        )
        frame = self._arena.run(sql)
        self._cache[cache_key] = frame
        self.runs += 1
        return frame


def _find_closing_dims(
    ablation: _Ablation,
    differing: list[str],
    dept: str,
    dimension: str,
    published_value: float,
    tolerance: float,
) -> tuple[tuple[str, ...], float | None, float | None]:
    """找能闭合差距的最小口径维度组合。

    返回 ``(维度组合, 消融后的值, 残差)``；残差为 ``None`` 表示取不到值。
    """
    best_dims: tuple[str, ...] = ()
    best_value: float | None = None
    best_error: float | None = None

    for size in range(1, min(MAX_ABLATION_COMBO, len(differing)) + 1):
        for combo in itertools.combinations(differing, size):
            value = ablation.value(combo, dept, dimension)
            if value is None:
                continue
            error = abs(value - published_value)
            if best_error is None or error < best_error:
                best_dims, best_value, best_error = combo, value, error
            if error <= tolerance:
                return combo, value, error
    return best_dims, best_value, best_error


def run_slice(
    *,
    metric_path: str | Path,
    caliber_note_path: str | Path,
    platform_values_path: str | Path,
    out_dir: str | Path,
    arena_dir: str | Path | None = None,
) -> SliceResult:
    """跑通最小竖切：两套口径各跑一遍 → 六步逐格对拍 → 落盘差异矩阵。"""
    definition = load_definition(metric_path)
    hospital_name, platform_name = pick_vectors(definition)
    hospital_vector = definition.vector(hospital_name)
    platform_vector = definition.vector(platform_name)

    sample_dir = Path(arena_dir) if arena_dir else Path(metric_path).parent
    arena = DuckdbArena(
        sample_dir / "encounters.csv",
        sample_dir / "diagnoses.csv",
    )

    dimensions = list(definition.dimensions)
    hospital_sql = render_sql(
        definition.sql_text, hospital_vector, definition.metric_fields, context=f"口径「{hospital_name}」"
    )
    platform_sql = render_sql(
        definition.sql_text, platform_vector, definition.metric_fields, context=f"口径「{platform_name}」"
    )

    hospital_frame = arena.run(hospital_sql)
    platform_frame = arena.run(platform_sql)

    hospital_rows = _frame_to_rows(
        hospital_frame, definition, definition.caliber_version, HOSPITAL_SIDE, dimensions
    )
    platform_rows = _frame_to_rows(
        platform_frame, definition, definition.platform_caliber_version, PLATFORM_SIDE, dimensions
    )

    snapshot = read_platform_values(platform_values_path, definition.platform_column_aliases)
    published_rows = _snapshot_to_rows(snapshot, definition, dimensions)

    # ── 第 1 步：存在性先检 + 实体键绑定 ────────────────────────────────
    # 缺键即拒判、同键多值即歧义拒绝；两侧的键集在这里第一次对齐。
    hospital_index = KeyIndex(hospital_rows)
    platform_index = KeyIndex(platform_rows)
    published_index = KeyIndex(published_rows)

    # ── 第 2 步：逐列联合分类 ─────────────────────────────────────────
    # 两侧（加公布值侧）同一维度必须同时可转数值，才按数值比较。
    sides: dict[str, dict[str, list[object]]] = {
        HOSPITAL_SIDE: _side_columns(hospital_rows, dimensions),
        PLATFORM_SIDE: _side_columns(platform_rows, dimensions),
        PUBLISHED_SIDE: _side_columns(published_rows, dimensions),
    }
    kinds = classify_columns(sides)

    # ── 第 3 步：规范化（精度来自各自口径版本） ────────────────────────
    hospital_decimals = decimals_for(round_digits_of(hospital_vector))
    platform_decimals = decimals_for(round_digits_of(platform_vector))
    hospital_canonical = _canonicalize_rows(hospital_rows, kinds, hospital_decimals)
    platform_canonical = _canonicalize_rows(platform_rows, kinds, platform_decimals)
    published_canonical = _canonicalize_rows(published_rows, kinds, platform_decimals)

    # ── 第 4 步：全列排序对齐（容忍两侧行序与列序不同） ────────────────
    aligned = align(hospital_canonical, platform_canonical)
    aligned_pairs = {
        (cell.key, cell.dimension): cell for cell in aligned if cell.status == STATUS_PAIRED
    }
    aligned_departments = {cell.key[3] for cell in aligned}

    note_text = Path(caliber_note_path).read_text(encoding="utf-8")
    sections = split_sections(note_text)
    normalizer = LabelNormalizer.load()

    hospital_round = round_digits_of(hospital_vector)
    platform_round = round_digits_of(platform_vector)
    tolerance = max(rounding_tolerance(hospital_round), rounding_tolerance(platform_round))

    ablation = _Ablation(arena, definition, hospital_vector, platform_vector)
    differing = differing_dimensions(hospital_vector, platform_vector)

    published_departments = {record.dept for record in snapshot.records}
    depts = sorted(aligned_departments | published_departments)

    rows: list[DiffRow] = []
    for dept in depts:
        key = (definition.metric_code, definition.caliber_version, definition.period, dept)
        platform_key = (
            definition.metric_code,
            definition.platform_caliber_version,
            definition.period,
            dept,
        )
        hospital_resolution = hospital_index.resolve(key)
        platform_resolution = platform_index.resolve(platform_key)
        published_resolution = published_index.resolve(platform_key)

        for dimension in dimensions:
            hospital_value = _canonical_value(hospital_canonical, key, dimension)
            platform_value = _canonical_value(platform_canonical, platform_key, dimension)
            published_value = _canonical_value(published_canonical, platform_key, dimension)

            undecidable_reason = _undecidable_reason(
                hospital_resolution, platform_resolution, published_resolution, dimension
            )
            if undecidable_reason is None and (key, dimension) not in aligned_pairs:
                undecidable_reason = "两侧未配对该格，无法逐格比较"

            closure_dims: tuple[str, ...] = ()
            closure_error: float | None = None
            attribution = AttributionEvidence((), None, None, "", False)

            if undecidable_reason is None:
                comparison = compare_cell(hospital_value, published_value, tolerance)
                if not comparison.is_comparable:
                    undecidable_reason = "两侧该格有一侧为空，无法判定"
                elif not comparison.within_tolerance and platform_value is not None:
                    # 差值超容差 → 定位是口径差还是算错（口径消融）
                    if abs(platform_value - published_value) <= tolerance:
                        closure_dims, _, closure_error = _find_closing_dims(
                            ablation, differing, dept, dimension, published_value, tolerance
                        )
                        if closure_dims:
                            attribution = build_evidence(
                                note_text, sections, normalizer, list(closure_dims)
                            )

            verdict: Verdict = classify_cell(
                hospital_value=hospital_value,
                platform_value=platform_value,
                published_value=published_value,
                tolerance=tolerance,
                undecidable_reason=undecidable_reason,
                closure_error=closure_error,
                closure_dims=list(closure_dims),
            )

            comparison = compare_cell(hospital_value, published_value, tolerance)
            rows.append(
                DiffRow(
                    metric_code=definition.metric_code,
                    metric_name=definition.metric_name,
                    caliber_version=definition.caliber_version,
                    period=definition.period,
                    dept=dept,
                    dimension=dimension,
                    dimension_label=definition.dimension_label(dimension),
                    hospital_value=hospital_value,
                    platform_value=platform_value,
                    published_value=published_value,
                    diff=comparison.diff,
                    diff_ratio=comparison.diff_ratio,
                    verdict=verdict,
                    attribution=attribution,
                )
            )

    arena.close()

    out_path = Path(out_dir) / "diff-matrix.csv"
    write_matrix_csv(rows, out_path)

    return SliceResult(
        rows=rows,
        csv_path=out_path,
        summary=summarize(rows),
        snapshot=snapshot,
        encoding=snapshot.encoding,
        header_row=snapshot.header_row,
        ablation_runs=ablation.runs,
        column_kinds=kinds,
    )


def _side_columns(
    rows: Sequence[MetricCellRow], dimensions: Sequence[str]
) -> dict[str, list[object]]:
    """把一侧的行按维度摊成「维度 → 取值列表」，供联合分类使用。"""
    columns: dict[str, list[object]] = {dimension: [] for dimension in dimensions}
    for row in rows:
        columns.setdefault(row.dimension, []).append(row.value)
    return columns


def _canonical_value(
    rows: Sequence[MetricCellRow], key: tuple[str, str, str, str], dimension: str
) -> float | None:
    """取一侧规范化后某格的值。"""
    for row in rows:
        if row.key == key and row.dimension == dimension:
            return row.value
    return None


def _undecidable_reason(
    hospital_resolution,
    platform_resolution,
    published_resolution,
    dimension: str,
) -> str | None:
    """存在性与歧义检查：任何一侧对不上就拒判，不静默取最近邻。"""
    if published_resolution.status == STATUS_MISSING:
        return "平台侧无该科室的公布值，无法判定"
    if published_resolution.status == STATUS_AMBIGUOUS:
        return "平台侧该科室存在多条冲突记录，已列出候选待人工裁决"
    if hospital_resolution.status == STATUS_AMBIGUOUS:
        return "本院侧该科室存在多条冲突记录，已列出候选待人工裁决"
    if platform_resolution.status == STATUS_AMBIGUOUS:
        return "平台口径侧该科室存在多条冲突记录，已列出候选待人工裁决"
    if hospital_resolution.status == STATUS_MISSING:
        return "本院侧无该科室的取值，无法判定"
    if dimension not in published_resolution.values:
        return "平台公布值快照缺该维度列，无法判定"
    if dimension not in hospital_resolution.values:
        return "本院侧无该维度取值，无法判定"
    return None
